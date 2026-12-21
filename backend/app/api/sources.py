"""Orígenes sincronizados de documentos (#179).

- `GET /admin/sources`: orígenes del chatbot, con su estado y su última revisión.
- `POST /admin/sources`: crea uno (no lo revisa: para eso, `…/sync`).
- `PATCH /admin/sources/{id}`: cambia los campos enviados. La contraseña vacía o ausente se
  conserva; `clear_password` la quita.
- `DELETE /admin/sources/{id}`: lo borra. Con `delete_documents`, también sus documentos; si
  no, se quedan como documentos subidos a mano.
- `POST /admin/sources/test`: lista los primeros ficheros con los valores del formulario,
  sin guardarlos (con `id`, completa la contraseña con la guardada).
- `POST /admin/sources/{id}/sync`: encola una revisión ahora.

La contraseña se guarda cifrada y nunca se devuelve.
"""

import asyncio
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select, update

from app.api.admin_chatbots import AdminChatbotDep
from app.api.deps import DbSession, SettingsDep
from app.core.auth import AdminDep
from app.db.models import Category, Document, DocumentSource
from app.services.runtime_config import as_utc
from app.services.sources.connectors import SourceError, local_folder, smb_parts
from app.services.sources.sync import MAX_SOURCE_FILES, SourceSync, build_connector, password_of
from app.services.sources.webdav import webdav_url

router = APIRouter(prefix="/admin/sources", tags=["documents"])

# Ficheros que muestra la prueba de conexión.
TEST_SAMPLE = 20
TEST_TIMEOUT_SECONDS = 60.0

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Location = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)]
Kind = Literal["smb", "local", "webdav"]
CategoryMode = Literal["folders", "fixed", "none"]


class SourceOut(BaseModel):
    id: int
    name: str
    kind: str
    location: str
    username: str | None
    password_set: bool
    recursive: bool
    category_mode: str
    category_id: int | None
    use_filename: bool
    enabled: bool
    interval_hours: int
    # Revisión en cola o en curso.
    syncing: bool
    last_sync_at: datetime | None
    last_error: str | None
    last_stats: dict[str, Any] | None
    documents: int
    created_by: str
    created_at: datetime


class SourceIn(BaseModel):
    name: Name
    kind: Kind
    location: Location
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    password: Annotated[str, StringConstraints(max_length=1024)] | None = None
    recursive: bool = True
    category_mode: CategoryMode = "folders"
    category_id: int | None = None
    use_filename: bool = False
    enabled: bool = True
    interval_hours: int = Field(default=24, ge=1, le=720)


class SourceUpdate(BaseModel):
    name: Name | None = None
    kind: Kind | None = None
    location: Location | None = None
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    password: Annotated[str, StringConstraints(max_length=1024)] | None = None
    clear_password: bool = False
    recursive: bool | None = None
    category_mode: CategoryMode | None = None
    category_id: int | None = None
    use_filename: bool | None = None
    enabled: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=720)


class SourceTestIn(SourceIn):
    name: Name = "prueba"
    # Origen guardado del que se toma la contraseña si no se escribe otra.
    id: int | None = None


class SourceTestOut(BaseModel):
    ok: bool
    detail: str
    files: list[str] = []
    total: int = 0


class SyncOut(BaseModel):
    queued: bool


def _sync(request: Request) -> SourceSync:
    sync: SourceSync = request.app.state.sources
    return sync


def _check_location(kind: str, location: str, settings: SettingsDep) -> None:
    try:
        if kind == "smb":
            smb_parts(location)
        elif kind == "webdav":
            webdav_url(location)
        else:
            local_folder(location, settings.sources_local_root)
    except SourceError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


async def _check_category(db: DbSession, category_id: int | None, chatbot_id: int) -> None:
    if category_id is None:
        return
    category = await db.get(Category, category_id)
    if category is None or category.chatbot_id != chatbot_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "La categoría no existe")


def _check_mode(mode: str, category_id: int | None) -> None:
    if mode == "fixed" and category_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Elige la categoría de los documentos"
        )


async def _out(db: DbSession, source: DocumentSource) -> SourceOut:
    documents = await db.scalar(
        select(func.count(Document.id)).where(Document.origin_id == source.id)
    )
    return SourceOut(
        id=source.id,
        name=source.name,
        kind=source.kind,
        location=source.location,
        username=source.username,
        password_set=bool(source.password),
        recursive=source.recursive,
        category_mode=source.category_mode,
        category_id=source.category_id,
        use_filename=source.use_filename,
        enabled=source.enabled,
        interval_hours=source.interval_hours,
        syncing=source.sync_claimed_at is not None,
        last_sync_at=as_utc(source.last_sync_at) if source.last_sync_at else None,
        last_error=source.last_error,
        last_stats=source.last_stats,
        documents=int(documents or 0),
        created_by=source.created_by,
        created_at=as_utc(source.created_at),
    )


async def _get_or_404(db: DbSession, source_id: int, chatbot_id: int) -> DocumentSource:
    source = await db.get(DocumentSource, source_id)
    if source is None or source.chatbot_id != chatbot_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Origen no encontrado")
    return source


@router.get("", response_model=list[SourceOut])
async def list_sources(db: DbSession, chatbot: AdminChatbotDep) -> list[SourceOut]:
    sources = await db.scalars(
        select(DocumentSource)
        .where(DocumentSource.chatbot_id == chatbot.id)
        .order_by(DocumentSource.name)
    )
    return [await _out(db, source) for source in sources]


@router.post("", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
async def create_source(
    body: SourceIn,
    admin: AdminDep,
    db: DbSession,
    chatbot: AdminChatbotDep,
    request: Request,
    settings: SettingsDep,
) -> SourceOut:
    _check_location(body.kind, body.location, settings)
    _check_mode(body.category_mode, body.category_id)
    await _check_category(db, body.category_id, chatbot.id)
    source = DocumentSource(
        chatbot_id=chatbot.id,
        name=body.name,
        kind=body.kind,
        location=body.location,
        username=body.username or None,
        password=_sync(request).cipher.encrypt(body.password) if body.password else None,
        recursive=body.recursive,
        category_mode=body.category_mode,
        category_id=body.category_id,
        use_filename=body.use_filename,
        enabled=body.enabled,
        interval_hours=body.interval_hours,
        created_by=admin.username,
    )
    db.add(source)
    await db.commit()
    return await _out(db, source)


@router.patch("/{source_id}", response_model=SourceOut)
async def update_source(
    source_id: int,
    body: SourceUpdate,
    db: DbSession,
    chatbot: AdminChatbotDep,
    request: Request,
    settings: SettingsDep,
) -> SourceOut:
    source = await _get_or_404(db, source_id, chatbot.id)
    changes = body.model_dump(exclude_unset=True, exclude={"password", "clear_password"})
    for name in (
        "name",
        "kind",
        "location",
        "recursive",
        "category_mode",
        "use_filename",
        "enabled",
        "interval_hours",
    ):
        if changes.get(name) is None:
            changes.pop(name, None)
    kind = changes.get("kind", source.kind)
    location = changes.get("location", source.location)
    if "kind" in changes or "location" in changes:
        _check_location(kind, location, settings)
    mode = changes.get("category_mode", source.category_mode)
    category_id = changes.get("category_id", source.category_id)
    _check_mode(mode, category_id)
    if "category_id" in changes:
        await _check_category(db, category_id, chatbot.id)
    if "username" in changes:
        changes["username"] = changes["username"] or None
    for name, value in changes.items():
        setattr(source, name, value)
    if body.clear_password:
        source.password = None
    elif body.password:
        source.password = _sync(request).cipher.encrypt(body.password)
    await db.commit()
    return await _out(db, source)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: int,
    db: DbSession,
    chatbot: AdminChatbotDep,
    request: Request,
    delete_documents: bool = False,
) -> None:
    source = await _get_or_404(db, source_id, chatbot.id)
    ids = list(await db.scalars(select(Document.id).where(Document.origin_id == source_id)))
    # Sin depender de que la base de datos aplique «ON DELETE SET NULL».
    await db.execute(
        update(Document)
        .where(Document.origin_id == source_id)
        .values(origin_id=None, origin_path=None, origin_version=None)
    )
    await db.delete(source)
    await db.commit()
    if delete_documents and ids:
        await request.app.state.documents.delete_many(ids)


@router.post("/test", response_model=SourceTestOut)
async def test_source(
    body: SourceTestIn,
    db: DbSession,
    chatbot: AdminChatbotDep,
    request: Request,
    settings: SettingsDep,
) -> SourceTestOut:
    """Lista los ficheros del origen con los valores del formulario, sin guardarlos."""
    password = body.password or None
    if password is None and body.id is not None:
        saved = await _get_or_404(db, body.id, chatbot.id)
        try:
            password = password_of(saved, _sync(request).cipher)
        except SourceError as exc:
            return SourceTestOut(ok=False, detail=str(exc))
    try:
        connector = build_connector(
            body.kind,
            body.location,
            body.username or None,
            password,
            settings,
            request.app.state.config.current.tls,
        )
    except SourceError as exc:
        return SourceTestOut(ok=False, detail=str(exc))
    try:
        async with asyncio.timeout(TEST_TIMEOUT_SECONDS):
            files = await connector.list_files(body.recursive, MAX_SOURCE_FILES)
    except TimeoutError:
        return SourceTestOut(ok=False, detail=f"Sin respuesta en {TEST_TIMEOUT_SECONDS:.0f} s")
    except SourceError as exc:
        return SourceTestOut(ok=False, detail=str(exc))
    finally:
        await connector.close()
    if not files:
        return SourceTestOut(ok=True, detail="Conectado, pero la carpeta no tiene ficheros.")
    return SourceTestOut(
        ok=True,
        detail=f"Conectado: {len(files)} {'fichero' if len(files) == 1 else 'ficheros'}.",
        files=[f.path for f in files[:TEST_SAMPLE]],
        total=len(files),
    )


@router.post("/{source_id}/sync", response_model=SyncOut, status_code=status.HTTP_202_ACCEPTED)
async def sync_source(
    source_id: int, db: DbSession, chatbot: AdminChatbotDep, request: Request
) -> SyncOut:
    await _get_or_404(db, source_id, chatbot.id)
    if not await _sync(request).request(source_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya hay una revisión en curso")
    return SyncOut(queued=True)
