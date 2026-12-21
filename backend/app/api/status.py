"""Estado de la instalación para la administración (#162)."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.deps import DbSession, SettingsDep
from app.core.auth import AdminDep
from app.services.documents import DocumentService
from app.services.health import HealthChecker, Status
from app.services.status import installation_status
from app.services.uploads import remove_removable, scan_uploads

router = APIRouter(prefix="/admin/status", tags=["status"])

# Documentos sin original que se devuelven como ejemplo (el total va aparte).
MAX_MISSING = 50


class ServicesOut(BaseModel):
    database: Status
    vector_store: Status
    embeddings: Status


class IndexingOut(BaseModel):
    documents: int
    pending: int
    processing: int
    error: int
    outdated: int


class StorageOut(BaseModel):
    kind: Literal["local", "s3"]
    location: str
    data_dir: str
    free_bytes: int | None
    total_bytes: int | None
    low_disk: bool
    upload_max_mb: int
    proxy_limit_bytes: int | None
    upload_exceeds_proxy: bool


class VersionOut(BaseModel):
    app: str
    database_revision: str | None
    head_revision: str | None
    up_to_date: bool


class StatusOut(BaseModel):
    ok: bool
    services: ServicesOut
    indexing: IndexingOut
    storage: StorageOut
    version: VersionOut


class MissingOut(BaseModel):
    id: str
    filename: str


class UploadsOut(BaseModel):
    """Revisión de los originales (#149)."""

    stale_temps: int
    orphans: int
    missing: list[MissingOut]
    missing_count: int
    removable: int


class CleanOut(BaseModel):
    removed: int


def _documents(request: Request) -> DocumentService:
    service: DocumentService = request.app.state.documents
    return service


@router.get("", response_model=StatusOut)
async def get_status(
    _: AdminDep, request: Request, db: DbSession, settings: SettingsDep, refresh: bool = False
) -> StatusOut:
    """Estado de los servicios, la cola de indexación, el almacenamiento y la versión. Con
    `refresh`, el índice y los embeddings se comprueban de nuevo (si no, como mucho una vez
    por minuto, como `/health`)."""
    health: HealthChecker = request.app.state.health
    status = await installation_status(
        db,
        settings,
        health,
        _documents(request),
        upload_max_mb=request.app.state.config.current.indexing.upload_max_mb,
        refresh=refresh,
    )
    storage = status.storage
    version = status.version
    return StatusOut(
        ok=status.ok,
        services=ServicesOut(
            database=status.services.database,
            vector_store=status.services.vector_store,
            embeddings=status.services.embeddings,
        ),
        indexing=IndexingOut(
            documents=status.indexing.documents,
            pending=status.indexing.pending,
            processing=status.indexing.processing,
            error=status.indexing.error,
            outdated=status.indexing.outdated,
        ),
        storage=StorageOut(
            kind=storage.kind,
            location=storage.location,
            data_dir=storage.data_dir,
            free_bytes=storage.free_bytes,
            total_bytes=storage.total_bytes,
            low_disk=storage.low_disk,
            upload_max_mb=storage.upload_max_mb,
            proxy_limit_bytes=storage.proxy_limit_bytes,
            upload_exceeds_proxy=storage.upload_exceeds_proxy,
        ),
        version=VersionOut(
            app=version.app,
            database_revision=version.database_revision,
            head_revision=version.head_revision,
            up_to_date=version.up_to_date,
        ),
    )


@router.post("/uploads", response_model=UploadsOut)
async def check_uploads(_: AdminDep, request: Request, settings: SettingsDep) -> UploadsOut:
    """Revisa los originales (como `python -m app.storage check`): temporales abandonados,
    ficheros sin documento y documentos sin original. Con S3 lista todo el bucket."""
    documents = _documents(request)
    report = await scan_uploads(request.app.state.sessionmaker, settings, documents.files)
    return UploadsOut(
        stale_temps=len(report.stale_temps),
        orphans=len(report.orphans),
        missing=[MissingOut(id=id, filename=name) for id, name in report.missing[:MAX_MISSING]],
        missing_count=len(report.missing),
        removable=report.removable,
    )


@router.post("/uploads/clean", response_model=CleanOut)
async def clean_uploads(_: AdminDep, request: Request, settings: SettingsDep) -> CleanOut:
    """Borra los temporales abandonados y los ficheros sin documento (como `python -m
    app.storage check --fix`). Vuelve a revisar antes de borrar: solo lo que sigue
    abandonado."""
    documents = _documents(request)
    report = await scan_uploads(request.app.state.sessionmaker, settings, documents.files)
    return CleanOut(removed=await remove_removable(report, documents.files))
