"""Estado de la instalación para la administración (#162).

Reúne lo que antes había que mirar en varios sitios (`/health`, *Documentos*, `app.storage`,
`app.diagnose`): el estado de la base de datos, del índice vectorial y de los embeddings; la
cola de indexación; dónde se guardan los originales y el espacio libre de la carpeta de datos;
y la versión de la aplicación con la migración de la base de datos aplicada. La revisión de
los originales (#149) es aparte y a petición: con S3 hay que listar todo el bucket.
"""

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.body_size import exceeds_proxy_limit, parse_body_size
from app.core.config import Settings
from app.db.portable import ALEMBIC_TABLE, alembic_script
from app.db.session import DATABASE_NOT_READY
from app.services.documents import DocumentService
from app.services.health import HealthChecker, Status

# Por debajo de esta proporción de espacio libre en la carpeta de datos, se avisa.
LOW_DISK_RATIO = 0.1


@dataclass(frozen=True, slots=True)
class Services:
    database: Status
    vector_store: Status
    embeddings: Status


@dataclass(frozen=True, slots=True)
class Indexing:
    """Documentos de todos los chatbots según su estado."""

    documents: int
    pending: int
    processing: int
    error: int
    outdated: int


@dataclass(frozen=True, slots=True)
class Storage:
    """Dónde se guardan los originales y espacio de la carpeta de datos (la base de datos
    SQLite, el índice de Chroma y, con almacenamiento local, los originales)."""

    kind: Literal["local", "s3"]
    location: str
    data_dir: str
    free_bytes: int | None
    total_bytes: int | None
    # Tamaño máximo de subida (configuración) y límite de las peticiones del proxy (nginx,
    # `CHATBOT_MAX_BODY_SIZE`; `None` si no se conoce).
    upload_max_mb: int = 0
    proxy_limit_bytes: int | None = None

    @property
    def upload_exceeds_proxy(self) -> bool:
        return exceeds_proxy_limit(self.upload_max_mb, self.proxy_limit_bytes)

    @property
    def low_disk(self) -> bool:
        return bool(self.total_bytes and self.free_bytes is not None) and (
            (self.free_bytes or 0) / (self.total_bytes or 1) < LOW_DISK_RATIO
        )


@dataclass(frozen=True, slots=True)
class Version:
    app: str
    # Migración aplicada en la base de datos y la última de esta versión de la aplicación.
    database_revision: str | None
    head_revision: str | None

    @property
    def up_to_date(self) -> bool:
        return self.database_revision is not None and self.database_revision == self.head_revision


@dataclass(frozen=True, slots=True)
class InstallationStatus:
    services: Services
    indexing: Indexing
    storage: Storage
    version: Version

    @property
    def ok(self) -> bool:
        services = self.services
        return (
            services.database == services.vector_store == services.embeddings == "ok"
            and self.indexing.error == 0
            and not self.storage.low_disk
            and not self.storage.upload_exceeds_proxy
            and self.version.up_to_date
        )


def head_revision() -> str | None:
    """La última migración de esta versión de la aplicación."""
    script: ScriptDirectory = alembic_script()
    return script.get_current_head()


async def database_revision(session: AsyncSession) -> tuple[Status, str | None]:
    """Si la base de datos responde y la migración aplicada (`None` si no se ha creado con
    Alembic)."""
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, *DATABASE_NOT_READY):
        return "error", None
    try:
        async with session.begin_nested():
            revision = await session.scalar(
                text(f"SELECT version_num FROM {ALEMBIC_TABLE}")  # noqa: S608
            )
    except SQLAlchemyError:
        return "ok", None
    return "ok", str(revision) if revision else None


def _disk(path: Path) -> tuple[int | None, int | None]:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None, None
    return usage.free, usage.total


def storage(settings: Settings, upload_max_mb: int = 0) -> Storage:
    if settings.file_store == "s3":
        endpoint = settings.s3_endpoint_url or "AWS S3"
        location = f"{endpoint} · bucket «{settings.s3_bucket}» · prefijo «{settings.s3_prefix}»"
    else:
        location = str(settings.uploads_dir)
    free, total = _disk(settings.data_dir)
    return Storage(
        settings.file_store,
        location,
        str(settings.data_dir),
        free,
        total,
        upload_max_mb,
        parse_body_size(settings.max_body_size),
    )


async def installation_status(
    session: AsyncSession,
    settings: Settings,
    health: HealthChecker,
    documents: DocumentService,
    *,
    upload_max_mb: int = 0,
    refresh: bool = False,
) -> InstallationStatus:
    """Estado actual. Con `refresh`, el índice y los embeddings se comprueban de nuevo."""
    (database, revision), documentation, stats, head = await asyncio.gather(
        database_revision(session),
        health.documentation(refresh=refresh),
        documents.stats(),
        asyncio.to_thread(head_revision),
    )
    by_status = stats.by_status
    return InstallationStatus(
        services=Services(database, documentation.vector_store, documentation.embeddings),
        indexing=Indexing(
            documents=stats.documents,
            pending=by_status.get("pending", 0),
            processing=by_status.get("processing", 0),
            error=by_status.get("error", 0),
            outdated=stats.outdated,
        ),
        storage=await asyncio.to_thread(storage, settings, upload_max_mb),
        version=Version(settings.version, revision, head),
    )
