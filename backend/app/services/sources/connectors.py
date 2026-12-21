"""Acceso a los ficheros de un origen sincronizado (#179).

Cada tipo de origen lista sus ficheros (ruta relativa con «/», tamaño y fecha) y descarga
uno a un fichero temporal. Las librerías son síncronas: se usan en un hilo aparte.

- `local`: carpeta del contenedor (un recurso montado en el host), siempre dentro de
  `CHATBOT_SOURCES_LOCAL_ROOT`.
- `smb`: carpeta compartida de Windows o Samba (`\\\\servidor\\recurso\\ruta`), con usuario y
  contraseña (NTLM) o como invitado. Cada revisión usa sus propias conexiones.
"""

import asyncio
import errno
import os
import socket
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Any, Protocol

from app.services.archives import is_system_path

# Tiempo máximo para conectar con el servidor SMB.
SMB_TIMEOUT_SECONDS = 30
CHUNK_BYTES = 1024 * 1024
FILE_ATTRIBUTE_DIRECTORY = 0x10


class SourceError(Exception):
    """No se puede acceder al origen (o a un fichero suyo); el texto es para el usuario."""


class TooLargeError(SourceError):
    """El fichero supera el tamaño máximo de subida."""


@dataclass(frozen=True, slots=True)
class RemoteFile:
    # Ruta relativa a la carpeta del origen, con «/».
    path: str
    size: int
    modified: datetime | None
    # Etiqueta de la versión que da el servidor (WebDAV), si la da.
    etag: str | None = None

    @property
    def version(self) -> str:
        """Identifica la versión del fichero: si cambia, puede haber cambiado su contenido."""
        if self.etag:
            return f"etag:{self.etag}"[:255]
        stamp = self.modified.isoformat() if self.modified else "-"
        return f"{self.size}:{stamp}"


class Connector(Protocol):
    async def list_files(self, recursive: bool, limit: int) -> list[RemoteFile]:
        """Ficheros del origen (sin los de sistema), como mucho `limit`. Lanza
        `SourceError` si no se puede listar o si hay más."""
        ...

    async def download(self, path: str, target: Path, max_bytes: int) -> None:
        """Copia el fichero a `target`. Lanza `TooLargeError` si pasa de `max_bytes`."""
        ...

    async def close(self) -> None: ...


def _walk(
    scan: Callable[[str], Iterator[tuple[str, bool, int, float]]],
    recursive: bool,
    limit: int,
) -> list[RemoteFile]:
    """Recorre las carpetas con `scan(carpeta relativa)`, que da (nombre, es carpeta, tamaño,
    fecha) de cada entrada."""
    files: list[RemoteFile] = []
    pending = [""]
    while pending:
        folder = pending.pop()
        for name, is_dir, size, mtime in scan(folder):
            relative = f"{folder}/{name}" if folder else name
            if is_system_path(PurePosixPath(relative)):
                continue
            if is_dir:
                if recursive:
                    pending.append(relative)
                continue
            files.append(RemoteFile(relative, size, datetime.fromtimestamp(mtime, UTC)))
            if len(files) > limit:
                raise SourceError(
                    f"El origen tiene más de {limit} ficheros: elige una carpeta más concreta"
                )
    return sorted(files, key=lambda f: f.path)


def _copy(stream: IO[bytes], target: Path, max_bytes: int) -> None:
    written = 0
    with target.open("wb") as out:
        while chunk := stream.read(CHUNK_BYTES):
            written += len(chunk)
            if written > max_bytes:
                raise TooLargeError(
                    f"Supera el tamaño máximo de subida ({max_bytes // (1024 * 1024)} MB)"
                )
            out.write(chunk)


# --- Carpeta local -----------------------------------------------------------------------


def local_folder(location: str, root: Path | None) -> Path:
    """Carpeta de un origen local, comprobando que esté dentro de `root`."""
    if root is None:
        raise SourceError(
            "Las carpetas locales no están habilitadas: define CHATBOT_SOURCES_LOCAL_ROOT"
        )
    base = root.resolve()
    folder = Path(location)
    folder = (folder if folder.is_absolute() else base / folder).resolve()
    if not folder.is_relative_to(base):
        raise SourceError(f"La carpeta tiene que estar dentro de {base}")
    return folder


class LocalConnector:
    def __init__(self, location: str, root: Path | None) -> None:
        self._root = root.resolve() if root else None
        self._location = location

    def _folder(self) -> Path:
        folder = local_folder(self._location, self._root)
        if not folder.is_dir():
            raise SourceError(f"No existe la carpeta {folder}")
        return folder

    async def list_files(self, recursive: bool, limit: int) -> list[RemoteFile]:
        folder = await asyncio.to_thread(self._folder)

        def scan(relative: str) -> Iterator[tuple[str, bool, int, float]]:
            try:
                with os.scandir(folder / relative) as entries:
                    for entry in entries:
                        if entry.is_symlink():
                            continue  # No se siguen: podrían salir de la carpeta.
                        info = entry.stat()
                        directory = stat.S_ISDIR(info.st_mode)
                        if directory or stat.S_ISREG(info.st_mode):
                            yield entry.name, directory, info.st_size, info.st_mtime
            except OSError as exc:
                raise SourceError(
                    f"No se puede leer la carpeta «{relative or '.'}»: {exc}"
                ) from exc

        return await asyncio.to_thread(_walk, scan, recursive, limit)

    async def download(self, path: str, target: Path, max_bytes: int) -> None:
        def copy() -> None:
            source = (self._folder() / path).resolve()
            if not source.is_relative_to(self._folder()):
                raise SourceError("La ruta sale de la carpeta del origen")
            try:
                with source.open("rb") as stream:
                    _copy(stream, target, max_bytes)
            except OSError as exc:
                raise SourceError(f"No se puede leer el fichero: {exc}") from exc

        await asyncio.to_thread(copy)

    async def close(self) -> None:
        return None


# --- Carpeta compartida (SMB) ------------------------------------------------------------


def smb_parts(location: str) -> tuple[str, str]:
    """Servidor y ruta UNC completa (`\\\\servidor\\recurso\\ruta`) de una ubicación SMB, que
    también se puede escribir con «/» o como `smb://servidor/recurso/ruta`. El servidor puede
    llevar puerto (`servidor:1445`)."""
    text = location.strip()
    if text.lower().startswith("smb://"):
        text = "//" + text[len("smb://") :]
    text = text.replace("/", "\\").rstrip("\\")
    parts = [part for part in text.split("\\") if part]
    if not text.startswith("\\\\") or len(parts) < 2:
        raise SourceError(
            "Escribe la carpeta compartida como \\\\servidor\\recurso o \\\\servidor\\recurso\\ruta"
        )
    return parts[0], "\\\\" + "\\".join(parts)


def _smb_error(exc: Exception) -> str:
    from smbprotocol.exceptions import (
        AccessDenied,
        BadNetworkName,
        LogonFailure,
        ObjectNameNotFound,
        ObjectPathNotFound,
        SMBAuthenticationError,
        SMBResponseException,
    )

    cause = exc.__cause__
    if isinstance(cause, socket.gaierror):
        return "No se encuentra el servidor (revisa el nombre o el DNS)"
    if isinstance(cause, ConnectionRefusedError):
        return "El servidor no acepta conexiones en ese puerto"
    if isinstance(cause, TimeoutError | socket.timeout):
        return "El servidor no responde"
    if isinstance(exc, SMBAuthenticationError | LogonFailure):
        return "Usuario o contraseña incorrectos"
    if isinstance(exc, AccessDenied):
        return "Acceso denegado: el usuario no tiene permiso de lectura"
    if isinstance(exc, BadNetworkName):
        return "No existe ese recurso compartido en el servidor"
    if isinstance(exc, ObjectNameNotFound | ObjectPathNotFound | FileNotFoundError) or (
        isinstance(exc, OSError) and exc.errno == errno.ENOENT
    ):
        return "No existe esa carpeta o ese recurso compartido"
    if isinstance(exc, SMBResponseException):
        return str(exc.message)
    return str(exc) or type(exc).__name__


class SmbConnector:
    def __init__(self, location: str, username: str | None, password: str | None) -> None:
        server, root = smb_parts(location)
        host, _, port = server.partition(":")
        if port and not port.isdigit():
            raise SourceError(f"Puerto no válido: {port}")
        self._server, self._port = host, int(port or 445)
        # La ruta UNC no lleva el puerto: va aparte en la conexión.
        self._root = root.replace(server, host, 1)
        self._username = username or None
        self._password = password or None
        self._cache: dict[str, Any] = {}

    def _kwargs(self) -> dict[str, Any]:
        return {
            "username": self._username,
            "password": self._password,
            "connection_cache": self._cache,
            "port": self._port,
            "auth_protocol": "ntlm",
            "connection_timeout": SMB_TIMEOUT_SECONDS,
        }

    def _connect(self) -> None:
        import smbclient

        try:
            smbclient.register_session(self._server, **self._kwargs())
        except Exception as exc:
            raise SourceError(
                f"No se puede conectar con {self._server}: {_smb_error(exc)}"
            ) from exc

    def _path(self, relative: str) -> str:
        return "\\".join([self._root, *relative.split("/")]) if relative else self._root

    async def list_files(self, recursive: bool, limit: int) -> list[RemoteFile]:
        import smbclient

        def scan(relative: str) -> Iterator[tuple[str, bool, int, float]]:
            try:
                for entry in smbclient.scandir(self._path(relative), **self._kwargs()):
                    # Con los datos del listado: `entry.stat()` vuelve a conectar sin las
                    # credenciales ni el puerto.
                    info = entry.smb_info
                    directory = bool(info.file_attributes & FILE_ATTRIBUTE_DIRECTORY)
                    yield entry.name, directory, info.end_of_file, info.last_write_time.timestamp()
            except SourceError:
                raise
            except Exception as exc:
                where = self._path(relative)
                raise SourceError(f"No se puede leer {where}: {_smb_error(exc)}") from exc

        def run() -> list[RemoteFile]:
            self._connect()
            return _walk(scan, recursive, limit)

        return await asyncio.to_thread(run)

    async def download(self, path: str, target: Path, max_bytes: int) -> None:
        import smbclient

        def copy() -> None:
            try:
                with smbclient.open_file(self._path(path), mode="rb", **self._kwargs()) as stream:
                    _copy(stream, target, max_bytes)
            except SourceError:
                raise
            except Exception as exc:
                raise SourceError(f"No se puede leer el fichero: {_smb_error(exc)}") from exc

        await asyncio.to_thread(copy)

    async def close(self) -> None:
        import smbclient

        cache = self._cache
        await asyncio.to_thread(
            smbclient.reset_connection_cache, fail_on_error=False, connection_cache=cache
        )
