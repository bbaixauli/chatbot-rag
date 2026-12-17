"""Originales en un almacenamiento compatible con S3: RustFS, MinIO, Garage, AWS… (#151).

Requiere `uv sync --extra s3`. boto3 es síncrono: cada llamada va a un hilo. Los errores se
convierten en `FileStoreError` con un mensaje para la administración.
"""

import asyncio
import errno
import os
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, TypeVar

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
)

from app.core.config import Settings
from app.services.files import DOWNLOAD_TEMP, READ_CHUNK_BYTES, FileStoreError, StoredFile

T = TypeVar("T")

_NOT_FOUND = frozenset({"404", "NoSuchKey", "NotFound"})
_NO_BUCKET = frozenset({"404", "NoSuchBucket", "NotFound"})


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


class S3FileStore:
    """Un objeto por original, con la clave `<prefijo><clave>` en el bucket."""

    def __init__(
        self,
        client: Any,
        bucket: str,
        prefix: str,
        staging_dir: Path,
        endpoint: str | None = None,
    ) -> None:
        """`staging_dir`: carpeta local de las copias que se analizan (`local_copy`)."""
        self._client = client
        self.bucket = bucket
        self.prefix = prefix
        self._staging = staging_dir
        self._where = endpoint or "AWS"

    @classmethod
    def from_settings(cls, settings: Settings) -> "S3FileStore":
        verify: str | bool = str(settings.s3_ca_cert_file) if settings.s3_ca_cert_file else True
        client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=(
                settings.s3_access_key.get_secret_value() if settings.s3_access_key else None
            ),
            aws_secret_access_key=(
                settings.s3_secret_key.get_secret_value() if settings.s3_secret_key else None
            ),
            verify=verify,
            config=Config(
                signature_version="s3v4",
                # RustFS, MinIO y Garage sirven el bucket en la ruta, no en un subdominio.
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
            ),
        )
        return cls(
            client,
            settings.s3_bucket,
            settings.s3_prefix,
            settings.staging_dir,
            settings.s3_endpoint_url,
        )

    def _object(self, key: str) -> str:
        if not key or "/" in key or key.startswith("."):
            raise ValueError(f"Clave no válida: {key!r}")
        return f"{self.prefix}{key}"

    def _error(self, action: str, exc: Exception) -> FileStoreError:
        if isinstance(exc, ClientError):
            code = _code(exc)
            if code in ("AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
                detail = f"credenciales o permisos no válidos ({code})"
            elif code in _NO_BUCKET:
                detail = f"no existe el bucket «{self.bucket}»"
            else:
                detail = code or str(exc)
        elif isinstance(exc, EndpointConnectionError):
            detail = f"no se pudo conectar con {self._where}"
        elif isinstance(exc, NoCredentialsError):
            detail = "faltan las credenciales (CHATBOT_S3_ACCESS_KEY y CHATBOT_S3_SECRET_KEY)"
        else:
            detail = str(exc)
        return FileStoreError(f"Almacenamiento S3: no se pudo {action}: {detail}")

    async def _call(self, action: str, function: Callable[..., T], /, **kwargs: Any) -> T:
        try:
            return await asyncio.to_thread(function, **kwargs)
        except (BotoCoreError, ClientError) as exc:
            raise self._error(action, exc) from exc

    def local_path(self, key: str) -> None:
        return None

    async def prepare(self) -> None:
        """Crea el bucket si no existe."""
        try:
            await asyncio.to_thread(self._client.head_bucket, Bucket=self.bucket)
        except ClientError as exc:
            if _code(exc) not in _NO_BUCKET:
                raise self._error("acceder al bucket", exc) from exc
            await self._call("crear el bucket", self._client.create_bucket, Bucket=self.bucket)
        except BotoCoreError as exc:
            raise self._error("acceder al bucket", exc) from exc

    async def put(self, key: str, source: Path) -> None:
        await self._call(
            "guardar el original",
            self._client.upload_file,
            Filename=str(source),
            Bucket=self.bucket,
            Key=self._object(key),
        )
        await asyncio.to_thread(source.unlink, missing_ok=True)

    async def stat(self, key: str) -> StoredFile | None:
        try:
            head = await asyncio.to_thread(
                self._client.head_object, Bucket=self.bucket, Key=self._object(key)
            )
        except ClientError as exc:
            if _code(exc) in _NOT_FOUND:
                return None
            raise self._error("consultar el original", exc) from exc
        except BotoCoreError as exc:
            raise self._error("consultar el original", exc) from exc
        return StoredFile(key, int(head["ContentLength"]), head["LastModified"].timestamp())

    async def exists(self, key: str) -> bool:
        return await self.stat(key) is not None

    async def delete(self, key: str) -> None:
        # S3 no da error al borrar un objeto que no existe.
        await self._call(
            "borrar el original",
            self._client.delete_object,
            Bucket=self.bucket,
            Key=self._object(key),
        )

    async def list(self) -> list[StoredFile]:
        def scan() -> list[StoredFile]:
            paginator = self._client.get_paginator("list_objects_v2")
            files = []
            for page in paginator.paginate(Bucket=self.bucket, Prefix=self.prefix):
                for item in page.get("Contents", []):
                    key = item["Key"][len(self.prefix) :]
                    # Lo que haya en «subcarpetas» del prefijo no es de la aplicación.
                    if key and "/" not in key:
                        files.append(
                            StoredFile(key, int(item["Size"]), item["LastModified"].timestamp())
                        )
            return sorted(files, key=lambda file: file.key)

        return await self._call("listar los originales", scan)

    async def iter_bytes(
        self, key: str, start: int = 0, end: int | None = None
    ) -> AsyncIterator[bytes]:
        request: dict[str, Any] = {"Bucket": self.bucket, "Key": self._object(key)}
        if start or end is not None:
            request["Range"] = f"bytes={start}-{'' if end is None else end}"
        try:
            response = await asyncio.to_thread(self._client.get_object, **request)
        except ClientError as exc:
            if _code(exc) in _NOT_FOUND:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), key) from exc
            raise self._error("leer el original", exc) from exc
        except BotoCoreError as exc:
            raise self._error("leer el original", exc) from exc
        body = response["Body"]
        try:
            while chunk := await asyncio.to_thread(body.read, READ_CHUNK_BYTES):
                yield chunk
        except BotoCoreError as exc:
            raise self._error("leer el original", exc) from exc
        finally:
            await asyncio.to_thread(body.close)

    @asynccontextmanager
    async def local_copy(self, key: str) -> AsyncIterator[Path]:
        await asyncio.to_thread(self._staging.mkdir, parents=True, exist_ok=True)
        target = self._staging / f"{DOWNLOAD_TEMP}{uuid.uuid4()}{Path(key).suffix}"
        try:
            try:
                await asyncio.to_thread(
                    self._client.download_file,
                    Bucket=self.bucket,
                    Key=self._object(key),
                    Filename=str(target),
                )
            except ClientError as exc:
                if _code(exc) in _NOT_FOUND:
                    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), key) from exc
                raise self._error("leer el original", exc) from exc
            except BotoCoreError as exc:
                raise self._error("leer el original", exc) from exc
            yield target
        finally:
            await asyncio.to_thread(target.unlink, missing_ok=True)
