"""Revisión de los orígenes sincronizados de documentos (#179).

Cada revisión lista los ficheros del origen y los compara con sus documentos (por ruta):

- **Nuevo**: se descarga y se da de alta. Si su contenido ya es el de un documento de este
  origen cuya ruta ya no está, es que lo han **movido**: se anota la ruta nueva (y su
  categoría, si cambia). Si es el de otro documento, es un **duplicado** y se omite.
- **Cambiado** (otro tamaño o fecha): se descarga y, si el contenido es otro, se sustituye y
  se reindexa, como al actualizar un documento web.
- **Ya no está**: se cuenta; tras faltar en `web.not_found_limit` revisiones seguidas, se
  borra. Si el listado falla o sale vacío, no se borra nada.

La categoría de cada documento la decide el origen (por carpetas, fija o ninguna); si deja
de coincidir (se ha movido o ha cambiado la configuración del origen), se cambia y se
reindexa.

La API programa las revisiones (`schedule_due`) y las hace quien atienda la cola. Cada
origen se «reserva» antes de encolarlo (`sync_claimed_at`), así que no se revisa dos veces a
la vez; la reserva caduca a las `CLAIM_TTL` por si el proceso que la hacía se ha caído.
"""

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.runtime_config import ConfigSource, TlsConfig
from app.core.secrets import SecretCipher, SecretUnreadableError
from app.db.models import Document, DocumentSource, utcnow
from app.services.categories import find_or_create_category, folder_category_name
from app.services.documents import DocumentService, Origin, UploadError, safe_filename
from app.services.files import ORIGIN_TEMP
from app.services.ingestion.parsers import kind_for_filename
from app.services.runtime_config import as_utc
from app.services.sources.connectors import (
    Connector,
    LocalConnector,
    RemoteFile,
    SmbConnector,
    SourceError,
)
from app.services.sources.webdav import WebDavConnector
from app.services.tasks import SYNC_SOURCE, TaskRunner

logger = logging.getLogger(__name__)

CLAIM_TTL = timedelta(hours=2)
# Como mucho, ficheros por origen (más: hay que elegir una carpeta más concreta).
MAX_SOURCE_FILES = 5000
# Errores de ficheros que se guardan con las cifras de la revisión.
MAX_REPORTED = 20

KINDS = ("smb", "local", "webdav")
CATEGORY_MODES = ("folders", "fixed", "none")


@dataclass
class SyncStats:
    files: int = 0
    added: int = 0
    updated: int = 0
    moved: int = 0
    missing: int = 0
    removed: int = 0
    duplicates: int = 0
    # Ficheros que no son de un tipo admitido (no se descargan).
    unsupported: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)

    def error(self, path: str, detail: str) -> None:
        if len(self.errors) < MAX_REPORTED:
            self.errors.append({"path": path, "error": detail})

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def password_of(source: DocumentSource, cipher: SecretCipher) -> str | None:
    if not source.password:
        return None
    try:
        return cipher.decrypt(source.password)
    except SecretUnreadableError as exc:
        raise SourceError(
            "No se puede descifrar la contraseña guardada (¿ha cambiado "
            "CHATBOT_SESSION_SECRET?): vuelve a escribirla"
        ) from exc


def build_connector(
    kind: str,
    location: str,
    username: str | None,
    password: str | None,
    settings: Settings,
    tls: TlsConfig,
) -> Connector:
    if kind == "local":
        return LocalConnector(location, settings.sources_local_root)
    if kind == "smb":
        return SmbConnector(location, username, password)
    if kind == "webdav":
        return WebDavConnector(location, username, password, tls)
    raise SourceError(f"Tipo de origen desconocido: {kind}")


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            sha.update(chunk)
    return sha.hexdigest()


@dataclass(frozen=True, slots=True)
class _Tracked:
    id: str
    version: str | None
    sha256: str
    category_id: int | None
    not_found: int
    error: str | None


class _Categories:
    """Categoría de cada fichero según el modo del origen (las de las carpetas se buscan o
    crean una vez por nombre)."""

    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], source: DocumentSource
    ) -> None:
        self._sessionmaker = sessionmaker
        self._source = source
        self._ids: dict[str, int] = {}

    async def of(self, path: str) -> int | None:
        source = self._source
        if source.category_mode == "none":
            return None
        if source.category_mode == "fixed":
            return source.category_id
        name = folder_category_name(PurePosixPath(path).parent.parts)
        if name is None:
            return source.category_id
        if name not in self._ids:
            async with self._sessionmaker() as session:
                category, _ = await find_or_create_category(session, source.chatbot_id, name)
                await session.commit()
            self._ids[name] = category.id
        return self._ids[name]


class SourceSync:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        documents: DocumentService,
        config: ConfigSource,
        settings: Settings,
        tasks: TaskRunner,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._documents = documents
        self._config = config
        self._settings = settings
        self._tasks = tasks
        self.cipher = SecretCipher(settings.session_secret)
        tasks.register(SYNC_SOURCE, self._run)

    # --- Programación ---

    async def _claim(self, session: AsyncSession, source_id: int, now: datetime) -> bool:
        free = or_(
            DocumentSource.sync_claimed_at.is_(None),
            DocumentSource.sync_claimed_at <= now - CLAIM_TTL,
        )
        result = await session.execute(
            update(DocumentSource)
            .where(DocumentSource.id == source_id, free)
            .values(sync_claimed_at=now)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def request(self, source_id: int) -> bool:
        """Encola una revisión ahora («Revisar ahora»). `False` si ya hay una en curso."""
        now = utcnow()
        async with self._sessionmaker() as session:
            claimed = await self._claim(session, source_id, now)
            await session.commit()
        if claimed:
            await self._tasks.enqueue(SYNC_SOURCE, str(source_id), now.isoformat())
        return claimed

    async def schedule_due(self, now: datetime | None = None) -> int:
        """Encola la revisión de los orígenes activos que toca revisar; devuelve cuántos."""
        now = now or utcnow()
        claimed: list[int] = []
        async with self._sessionmaker() as session:
            sources = await session.execute(
                select(
                    DocumentSource.id, DocumentSource.interval_hours, DocumentSource.last_sync_at
                ).where(DocumentSource.enabled.is_(True))
            )
            for source_id, hours, last in sources.all():
                if last is not None and as_utc(last) > now - timedelta(hours=hours):
                    continue
                if await self._claim(session, source_id, now):
                    claimed.append(source_id)
            await session.commit()
        for source_id in claimed:
            await self._tasks.enqueue(SYNC_SOURCE, str(source_id), now.isoformat())
        if claimed:
            logger.info("Revisión de %d orígenes de documentos programada", len(claimed))
        return len(claimed)

    async def _run(self, argument: str) -> None:
        await self.sync(int(argument))

    # --- Revisión ---

    async def sync(self, source_id: int) -> SyncStats | None:
        """Revisa el origen (reservado o no) y deja anotado el resultado."""
        async with self._sessionmaker() as session:
            source = await session.get(DocumentSource, source_id)
            if source is not None:
                session.expunge(source)
        if source is None:
            return None
        stats = SyncStats()
        error: str | None = None
        connector: Connector | None = None
        try:
            connector = build_connector(
                source.kind,
                source.location,
                source.username,
                password_of(source, self.cipher),
                self._settings,
                self._config.current.tls,
            )
            await self._sync(source, connector, stats)
        except SourceError as exc:
            error = str(exc)
        except Exception as exc:
            logger.exception("Revisión del origen %s fallida", source_id)
            error = str(exc) or type(exc).__name__
        finally:
            if connector is not None:
                try:
                    await connector.close()
                except Exception:
                    logger.warning("No se pudo cerrar la conexión del origen %s", source_id)
            async with self._sessionmaker() as session:
                await session.execute(
                    update(DocumentSource)
                    .where(DocumentSource.id == source_id)
                    .values(
                        sync_claimed_at=None,
                        last_sync_at=utcnow(),
                        last_error=error,
                        last_stats=stats.as_dict(),
                    )
                )
                await session.commit()
        logger.info("Origen «%s» revisado: %s", source.name, error or _summary(stats))
        return stats

    async def _sync(self, source: DocumentSource, connector: Connector, stats: SyncStats) -> None:
        listed = await connector.list_files(source.recursive, MAX_SOURCE_FILES)
        files: dict[str, RemoteFile] = {}
        for remote in listed:
            if kind_for_filename(safe_filename(PurePosixPath(remote.path).name)) is None:
                stats.unsupported += 1
            else:
                files[remote.path] = remote
        stats.files = len(files)
        async with self._sessionmaker() as session:
            rows = await session.execute(
                select(
                    Document.origin_path,
                    Document.id,
                    Document.origin_version,
                    Document.sha256,
                    Document.category_id,
                    Document.source_not_found,
                    Document.source_error,
                ).where(Document.origin_id == source.id)
            )
            tracked = {
                str(path): _Tracked(id, version, sha, category, not_found, error)
                for path, id, version, sha, category, not_found, error in rows.all()
            }
        if not files and tracked:
            raise SourceError(
                "El origen no tiene ningún fichero de un tipo admitido: no se borra nada"
            )
        categories = _Categories(self._sessionmaker, source)
        max_bytes = self._config.current.indexing.upload_max_mb * 1024 * 1024
        moved: set[str] = set()
        unchanged: list[str] = []
        staging = self._settings.staging_dir
        staging.mkdir(parents=True, exist_ok=True)

        for path, remote in files.items():
            known = tracked.get(path)
            if known is not None and known.version == remote.version:
                category = await categories.of(path)
                if category != known.category_id or known.not_found or known.error:
                    await self._documents.move_in_origin(known.id, path, remote.version, category)
                else:
                    unchanged.append(known.id)
                continue
            if remote.size > max_bytes:
                stats.error(path, f"Supera el tamaño máximo de subida ({max_bytes // 2**20} MB)")
                continue
            temp = staging / f"{ORIGIN_TEMP}{uuid.uuid4()}"
            try:
                await connector.download(path, temp, max_bytes)
                digest = await asyncio.to_thread(_digest, temp)
                if known is not None:
                    await self._update(known, path, remote, temp, digest, categories, stats)
                else:
                    await self._add(
                        source, path, remote, temp, digest, tracked, files, moved, categories, stats
                    )
            except (SourceError, UploadError) as exc:
                stats.error(path, str(exc))
            finally:
                temp.unlink(missing_ok=True)

        now = utcnow()
        async with self._sessionmaker() as session:
            if unchanged:
                await session.execute(
                    update(Document).where(Document.id.in_(unchanged)).values(source_checked_at=now)
                )
            gone = [
                known.id
                for path, known in tracked.items()
                if path not in files and path not in moved
            ]
            to_delete: list[str] = []
            limit = self._config.current.web.not_found_limit
            for document_id in gone:
                document = await session.get(Document, document_id)
                if document is None:
                    continue
                document.source_not_found += 1
                document.source_checked_at = now
                document.source_error = "No está en el origen"
                if document.source_not_found >= limit:
                    to_delete.append(document_id)
                else:
                    stats.missing += 1
            await session.commit()
        for document_id in to_delete:
            if await self._documents.delete(document_id):
                stats.removed += 1

    async def _update(
        self,
        known: _Tracked,
        path: str,
        remote: RemoteFile,
        temp: Path,
        digest: str,
        categories: _Categories,
        stats: SyncStats,
    ) -> None:
        problem = await self._documents.replace_from_origin(known.id, temp, digest, remote.version)
        if problem:
            stats.error(path, problem)
            return
        if digest != known.sha256:
            stats.updated += 1
        category = await categories.of(path)
        if category != known.category_id or known.not_found:
            await self._documents.move_in_origin(known.id, path, remote.version, category)

    async def _add(
        self,
        source: DocumentSource,
        path: str,
        remote: RemoteFile,
        temp: Path,
        digest: str,
        tracked: dict[str, _Tracked],
        files: dict[str, RemoteFile],
        moved: set[str],
        categories: _Categories,
        stats: SyncStats,
    ) -> None:
        async with self._sessionmaker() as session:
            same = (
                await session.execute(
                    select(Document.id, Document.origin_id, Document.origin_path).where(
                        Document.chatbot_id == source.chatbot_id, Document.sha256 == digest
                    )
                )
            ).first()
        if same is not None:
            document_id, origin_id, old_path = same
            if origin_id == source.id and old_path not in files and old_path not in moved:
                # El mismo fichero en otra carpeta: lo han movido.
                moved.add(str(old_path))
                await self._documents.move_in_origin(
                    document_id, path, remote.version, await categories.of(path)
                )
                stats.moved += 1
            else:
                stats.duplicates += 1
            return
        result = await self._documents.add_from_origin(
            PurePosixPath(path).name,
            temp,
            f"origen:{source.name}",
            chatbot_id=source.chatbot_id,
            category_id=await categories.of(path),
            use_filename=source.use_filename,
            origin=Origin(source.id, path, remote.version),
        )
        if result.duplicate:
            stats.duplicates += 1
        else:
            stats.added += 1


def _summary(stats: SyncStats) -> str:
    return (
        f"{stats.files} ficheros, {stats.added} nuevos, {stats.updated} cambiados, "
        f"{stats.moved} movidos, {stats.removed} borrados, {len(stats.errors)} con errores"
    )


async def scheduler_loop(
    sync: SourceSync,
    interval: float = 300,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Bucle de la API: cada pocos minutos encola las revisiones pendientes."""
    while True:
        try:
            await sync.schedule_due()
        except Exception:
            logger.exception("Error en la programación de la revisión de los orígenes")
        await sleep(interval)
