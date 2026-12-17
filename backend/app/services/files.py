"""Almacenamiento de los originales de los documentos (#150).

Cada original se guarda con una clave (`document_key`: el id del documento y su extensión).
`LocalFileStore` los guarda en una carpeta (la de siempre, `uploads_dir`); otras
implementaciones (S3, #151) cumplen el mismo `FileStore`.

Las subidas se escriben primero en un temporal local (`Settings.staging_dir`) para calcular
su hash, aplicar el límite de tamaño y leer su título; `put` lo guarda después con su clave.
"""

import asyncio
import errno
import os
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Protocol

from app.db.models import Document, DocumentKind


class FileStoreError(Exception):
    """Error del almacenamiento con un mensaje comprensible para la administración."""


@dataclass(frozen=True, slots=True)
class StoredFile:
    """Un original guardado: su clave, su tamaño y cuándo se escribió (epoch, segundos)."""

    key: str
    size: int
    modified: float


def document_key(document: Document) -> str:
    """Clave del original de un documento: su id y la extensión del fichero (nombrado por id
    para evitar colisiones). De las páginas web se guarda su contenido limpio, en Markdown."""
    if document.kind == DocumentKind.WEB:
        suffix = ".md"
    else:
        suffix = PurePosixPath(document.filename.replace("\\", "/")).suffix
    return f"{document.id}{suffix.lower()}"


class FileStore(Protocol):
    """Operaciones sobre los originales. Una clave que no existe no es un error al borrar."""

    async def put(self, key: str, source: Path) -> None:
        """Guarda el fichero local `source` con la clave `key` (sustituye al que hubiera).
        `source` se consume: después no existe."""
        ...

    async def exists(self, key: str) -> bool: ...

    async def delete(self, key: str) -> None: ...

    async def list(self) -> list[StoredFile]:
        """Todos los originales guardados (sin los temporales)."""
        ...

    def local_path(self, key: str) -> Path | None:
        """Ruta en disco del original, si este almacenamiento los tiene en disco (para
        servirlos directamente); `None` si no."""
        ...

    def local_copy(self, key: str) -> AbstractAsyncContextManager[Path]:
        """Un fichero local con el original mientras dura el contexto (para analizarlo).
        `FileNotFoundError` si no existe."""
        ...


class LocalFileStore:
    """Originales en una carpeta del disco, un fichero por clave."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        name = PurePosixPath(key)
        # Las claves las genera la aplicación, pero nunca deben salir de la carpeta.
        if name.name != key or key.startswith("."):
            raise ValueError(f"Clave no válida: {key!r}")
        return self.root / key

    def local_path(self, key: str) -> Path:
        return self._path(key)

    async def put(self, key: str, source: Path) -> None:
        target = self._path(key)

        def move() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            # En la misma carpeta (o el mismo disco) es un renombrado atómico.
            source.replace(target)

        await asyncio.to_thread(move)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self._path(key).is_file)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    async def list(self) -> list[StoredFile]:
        def scan() -> list[StoredFile]:
            if not self.root.is_dir():
                return []
            files = []
            for path in self.root.iterdir():
                # Los temporales de las subidas empiezan por punto.
                if path.name.startswith("."):
                    continue
                try:
                    stat = path.stat()
                except FileNotFoundError:  # borrado mientras se listaba
                    continue
                if path.is_file():
                    files.append(StoredFile(path.name, stat.st_size, stat.st_mtime))
            return sorted(files, key=lambda file: file.key)

        return await asyncio.to_thread(scan)

    @asynccontextmanager
    async def local_copy(self, key: str) -> AsyncIterator[Path]:
        path = self._path(key)
        if not await asyncio.to_thread(path.is_file):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        # Ya está en disco: no hace falta copiarlo.
        yield path
