"""Endpoints de administración de documentos del RAG."""

import asyncio
import logging
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.api.admin_chatbots import AdminChatbotDep
from app.api.chatbots import ChatbotDep, ViewerDep, can_use_id
from app.api.deps import DbSession
from app.api.schemas import PublicDocumentOut
from app.core.auth import AdminDep
from app.db.models import Category, Document, DocumentKind, DocumentStatus
from app.services.documents import DocumentService, UploadError, is_archive
from app.services.files import FileStoreError, document_key
from app.services.web import MAX_URL_LENGTH

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/documents", tags=["documents"])

# Direcciones que se pueden añadir de una vez y descargas simultáneas.
MAX_URLS = 50
URL_CONCURRENCY = 4


def get_documents(request: Request) -> DocumentService:
    service: DocumentService = request.app.state.documents
    return service


DocumentsDep = Annotated[DocumentService, Depends(get_documents)]


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    title: str
    category_id: int | None
    kind: DocumentKind
    size_bytes: int
    status: Literal["pending", "processing", "ready", "error"]
    chunk_count: int
    error: str | None
    embedding_model: str | None
    chunk_size_chars: int | None
    chunk_overlap_chars: int | None
    uploaded_by: str
    created_at: datetime
    updated_at: datetime
    # Dirección web, si se añadió por ella (#78), y su actualización (#79): última
    # comprobación, último cambio, error de la última comprobación y comprobaciones seguidas
    # con «no encontrado».
    source_url: str | None = None
    source_checked_at: datetime | None = None
    source_changed_at: datetime | None = None
    source_error: str | None = None
    source_not_found: int = 0
    # Origen sincronizado del que viene (#179) y la ruta del fichero en él.
    origin_id: int | None = None
    origin_path: str | None = None
    # Resumen generado por el modelo (#64) y, si falló la última vez, el motivo.
    summary: str | None = None
    summary_error: str | None = None
    # OCR (#142): páginas con poco texto encontradas al indexarlo, cuántas se han reconocido
    # y, si falló o faltan páginas, el motivo.
    ocr_pages: int | None = None
    ocr_recognized: int = 0
    ocr_error: str | None = None
    # Indexado con otro modelo, troceado, preprocesado, título o categoría: hay que
    # reindexarlo.
    outdated: bool = False


class DocumentUpdate(BaseModel):
    """Cambia el título o la categoría (`null`: sin categoría)."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    category_id: int | None = None


# Documentos que se pueden cambiar de una vez (#139).
MAX_BULK = 500


class BulkIn(BaseModel):
    """Acción sobre varios documentos del chatbot (#139): cambiar la categoría (`category_id`,
    `null`: sin categoría), reindexar o borrar."""

    ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        min_length=1, max_length=MAX_BULK
    )
    action: Literal["category", "reindex", "delete"]
    category_id: int | None = None


class BulkOut(BaseModel):
    # Documentos cambiados, reindexados o borrados.
    affected: int
    # Los que no se han reindexado porque ya están pendientes o indexándose.
    skipped: list[str] = []


MAX_TITLE_LENGTH = 255

UrlStr = Annotated[str, Field(min_length=1, max_length=MAX_URL_LENGTH)]


class UrlIn(BaseModel):
    """Dirección web con el título que tendrá el documento (#141)."""

    url: UrlStr
    # Sin título (o vacío), se toma el del documento o el nombre del fichero.
    title: str | None = None

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str | None) -> str | None:
        title = " ".join((value or "").split())
        if len(title) > MAX_TITLE_LENGTH:
            raise ValueError(f"El título no puede tener más de {MAX_TITLE_LENGTH} caracteres")
        return title or None


class UrlsIn(BaseModel):
    """Direcciones web que se añaden como documentos (#78), cada una con su título opcional
    (#141). Un título indicado tiene prioridad sobre `use_filename`."""

    urls: list[UrlStr | UrlIn] = Field(min_length=1, max_length=MAX_URLS)
    use_filename: bool = False
    category_id: int | None = None


class UploadResultOut(BaseModel):
    # En un ZIP, la ruta del fichero dentro de él.
    filename: str
    # ZIP del que viene el fichero (#77).
    archive: str | None = None
    document: DocumentOut | None = None
    duplicate: bool = False
    error: str | None = None
    # Con las categorías por carpetas (#178): la de su carpeta, si se ha creado al subirlo
    # (en el primer fichero que la usa) y la carpeta raíz común del ZIP que se ha omitido.
    category: str | None = None
    category_created: bool = False
    archive_root: str | None = None


class StatsOut(BaseModel):
    documents: int
    chunks: int
    by_status: dict[str, int]
    embedding_model: str
    # Indexados con otro modelo de embeddings, otro troceado, otro preprocesado u otro
    # título o categoría: hay que reindexarlos.
    outdated: int


class ReindexAllOut(BaseModel):
    scheduled: int


def document_not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Documento no encontrado")


async def _get_or_404(service: DocumentService, document_id: str) -> Document:
    document = await service.get(document_id)
    if document is None:
        raise document_not_found()
    return document


async def _document_out(service: DocumentService, document: Document) -> DocumentOut:
    out = DocumentOut.model_validate(document)
    out.outdated = document.id in await service.outdated_ids()
    return out


@router.get("", response_model=list[DocumentOut])
async def list_documents(chatbot: AdminChatbotDep, service: DocumentsDep) -> list[DocumentOut]:
    outdated = await service.outdated_ids(chatbot.id)
    return [
        DocumentOut.model_validate(document).model_copy(
            update={"outdated": document.id in outdated}
        )
        for document in await service.list(chatbot.id)
    ]


async def _check_category(
    service: DocumentService, category_id: int | None, chatbot_id: int
) -> None:
    if category_id is not None and not await service.category_exists(category_id, chatbot_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "La categoría no existe")


@router.post("", response_model=list[UploadResultOut])
async def upload_documents(
    files: list[UploadFile],
    admin: AdminDep,
    chatbot: AdminChatbotDep,
    service: DocumentsDep,
    use_filename: Annotated[bool, Form()] = False,
    category_id: Annotated[int | None, Form()] = None,
    folder_categories: Annotated[bool, Form()] = False,
) -> list[UploadResultOut]:
    """Sube uno o varios ficheros. Cada uno se valida y procesa por separado.

    Un ZIP da de alta cada fichero admitido que contenga (un resultado por fichero, con
    `archive`). Todos van a la categoría `category_id` (si se indica) y, con
    `use_filename`, toman como título el nombre del fichero en lugar del de sus metadatos.
    Con `folder_categories` (#178), los ficheros de las carpetas de un ZIP van a la categoría
    de sus carpetas («Normativa/Becas» → «Normativa - Becas»), que se crea si no existe.
    """
    await _check_category(service, category_id, chatbot.id)
    results: list[UploadResultOut] = []
    for file in files:
        filename = file.filename or "documento"
        try:
            if is_archive(filename):
                entries = await service.upload_archive(
                    filename,
                    file,
                    admin.username,
                    chatbot_id=chatbot.id,
                    use_filename=use_filename,
                    category_id=category_id,
                    folder_categories=folder_categories,
                )
                results.extend(
                    UploadResultOut(
                        filename=entry.name,
                        archive=filename,
                        document=(
                            DocumentOut.model_validate(entry.result.document)
                            if entry.result
                            else None
                        ),
                        duplicate=bool(entry.result and entry.result.duplicate),
                        error=entry.error,
                        category=entry.category,
                        category_created=entry.category_created,
                        archive_root=entries.skipped_root,
                    )
                    for entry in entries.entries
                )
                continue
            result = await service.upload(
                filename,
                file,
                admin.username,
                chatbot_id=chatbot.id,
                use_filename=use_filename,
                category_id=category_id,
            )
        except UploadError as exc:
            results.append(UploadResultOut(filename=filename, error=str(exc)))
            continue
        finally:
            await file.close()
        results.append(
            UploadResultOut(
                filename=filename,
                document=DocumentOut.model_validate(result.document),
                duplicate=result.duplicate,
            )
        )
    return results


@router.post("/urls", response_model=list[UploadResultOut])
async def add_urls(
    body: UrlsIn, admin: AdminDep, chatbot: AdminChatbotDep, service: DocumentsDep
) -> list[UploadResultOut]:
    """Descarga y da de alta los documentos de varias direcciones web (un resultado por
    dirección, en el mismo orden; `filename` es la dirección)."""
    await _check_category(service, body.category_id, chatbot.id)
    semaphore = asyncio.Semaphore(URL_CONCURRENCY)

    async def add(url: str, title: str | None) -> UploadResultOut:
        async with semaphore:
            try:
                result = await service.add_url(
                    url,
                    admin.username,
                    chatbot_id=chatbot.id,
                    use_filename=body.use_filename,
                    category_id=body.category_id,
                    title=title,
                )
            except UploadError as exc:
                return UploadResultOut(filename=url, error=str(exc))
            except Exception:
                # Un fallo imprevisto con una dirección no debe perder el resultado de las
                # demás, que ya se han dado de alta.
                logger.exception("Error inesperado al añadir %s", url)
                return UploadResultOut(
                    filename=url, error="Error inesperado al añadir la dirección"
                )
        return UploadResultOut(
            filename=url,
            document=DocumentOut.model_validate(result.document),
            duplicate=result.duplicate,
        )

    # Sin repetidas: si una dirección aparece varias veces, vale el título de la primera.
    titles: dict[str, str | None] = {}
    for item in body.urls:
        entry = item if isinstance(item, UrlIn) else UrlIn(url=item)
        url = entry.url.strip()
        if url and url not in titles:
            titles[url] = entry.title
    return list(await asyncio.gather(*(add(url, title) for url, title in titles.items())))


@router.get("/stats", response_model=StatsOut)
async def index_stats(
    chatbot: AdminChatbotDep, service: DocumentsDep, request: Request
) -> StatsOut:
    stats = await service.stats(chatbot.id)
    return StatsOut(
        documents=stats.documents,
        chunks=stats.chunks,
        by_status=stats.by_status,
        embedding_model=request.app.state.embeddings.model_name,
        outdated=stats.outdated,
    )


@router.post("/reindex", response_model=ReindexAllOut, status_code=status.HTTP_202_ACCEPTED)
async def reindex_all(
    chatbot: AdminChatbotDep, service: DocumentsDep, all_chatbots: bool = False
) -> ReindexAllOut:
    """Reindexa todos los documentos del chatbot o, con `all_chatbots`, los de todos (necesario
    si cambia el modelo de embeddings)."""
    return ReindexAllOut(scheduled=await service.reindex_all(None if all_chatbots else chatbot.id))


@router.post(
    "/reindex-outdated", response_model=ReindexAllOut, status_code=status.HTTP_202_ACCEPTED
)
async def reindex_outdated(chatbot: AdminChatbotDep, service: DocumentsDep) -> ReindexAllOut:
    """Reindexa solo los documentos desactualizados (p. ej. tras cambiar su título)."""
    return ReindexAllOut(scheduled=await service.reindex_outdated(chatbot.id))


@router.post("/bulk", response_model=BulkOut)
async def bulk_action(body: BulkIn, chatbot: AdminChatbotDep, service: DocumentsDep) -> BulkOut:
    """Cambia la categoría, reindexa o borra varios documentos del chatbot (#139).

    Si alguno no existe o es de otro chatbot, no se hace nada (404). La categoría y el borrado
    se aplican en una transacción; al reindexar se omiten los que ya están pendientes o
    indexándose. Como el cambio individual, cambiar la categoría no reindexa."""
    ids = list(dict.fromkeys(body.ids))
    documents = await service.get_many(ids)
    if len(documents) != len(ids) or any(d.chatbot_id != chatbot.id for d in documents):
        raise document_not_found()
    if body.action == "category":
        await _check_category(service, body.category_id, chatbot.id)
        return BulkOut(affected=await service.set_category(ids, body.category_id))
    if body.action == "delete":
        return BulkOut(affected=await service.delete_many(ids))
    busy = {DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value}
    skipped = [d.id for d in documents if d.status in busy]
    for document_id in ids:
        if document_id not in skipped:
            await service.reindex(document_id)
    return BulkOut(affected=len(ids) - len(skipped), skipped=skipped)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: str, _: AdminDep, service: DocumentsDep) -> DocumentOut:
    return await _document_out(service, await _get_or_404(service, document_id))


@router.patch("/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: str, body: DocumentUpdate, _: AdminDep, service: DocumentsDep
) -> DocumentOut:
    """Cambia el título o la categoría. No reindexa: el documento queda desactualizado."""
    changes = body.model_dump(include=body.model_fields_set)
    if "title" in changes:
        title = " ".join((changes["title"] or "").split())
        if not title:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "El título no puede estar vacío"
            )
        changes["title"] = title
    if "category_id" in changes:
        current = await _get_or_404(service, document_id)
        await _check_category(service, changes["category_id"], current.chatbot_id)
    document = await service.update(document_id, changes)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documento no encontrado")
    return await _document_out(service, document)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: str, _: AdminDep, service: DocumentsDep) -> None:
    if not await service.delete(document_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documento no encontrado")


@router.post(
    "/{document_id}/reindex", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED
)
async def reindex_document(document_id: str, _: AdminDep, service: DocumentsDep) -> DocumentOut:
    document = await service.reindex(document_id)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documento no encontrado")
    return await _document_out(service, document)


@router.post("/{document_id}/refresh", response_model=DocumentOut)
async def refresh_document(document_id: str, _: AdminDep, service: DocumentsDep) -> DocumentOut:
    """Comprueba ahora si ha cambiado un documento web (#79) y lo devuelve actualizado (si
    ha cambiado, queda pendiente de reindexar). 404 si no existe o se ha borrado al no
    encontrarse la página."""
    try:
        document = await service.check_now(document_id)
    except UploadError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documento no encontrado")
    return await _document_out(service, document)


@router.get("/{document_id}/file", response_class=FileResponse)
async def download_document(
    document_id: str, request: Request, _: AdminDep, service: DocumentsDep
) -> Response:
    """Descarga el original (siempre como adjunto: nunca se renderiza el HTML subido). De
    las páginas web, su contenido limpio en Markdown."""
    document = await _get_or_404(service, document_id)
    filename = document.filename
    if document.kind == DocumentKind.WEB:
        filename = f"{PurePosixPath(filename).stem}.md"
    return await original_response(
        service,
        document,
        filename=filename,
        media_type="application/octet-stream",
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
        range_header=request.headers.get("range"),
    )


# --- Acceso público a los originales (enlaces de las referencias del chat) ---

public_router = APIRouter(prefix="/documents", tags=["documents"])

# El HTML subido se muestra aislado: sin scripts, sin acceso al origen de la app
# y sin cargar recursos externos.
HTML_SANDBOX_CSP = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"

_INLINE_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "markdown": "text/plain; charset=utf-8",
    "html": "text/html; charset=utf-8",
    # Contenido limpio de una página web (las referencias enlazan a la página).
    "web": "text/plain; charset=utf-8",
}
# Imágenes (#142), según su extensión: las que muestran los navegadores, en línea; los TIFF
# se descargan.
_IMAGE_TYPES: dict[str, tuple[str, bool]] = {
    ".png": ("image/png", True),
    ".jpg": ("image/jpeg", True),
    ".jpeg": ("image/jpeg", True),
    ".webp": ("image/webp", True),
    ".tif": ("image/tiff", False),
    ".tiff": ("image/tiff", False),
}
# Office y OpenDocument: el navegador no los muestra, se descargan.
_DOWNLOAD_TYPES: dict[str, str] = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "odt": "application/vnd.oasis.opendocument.text",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
}


@public_router.get("", response_model=list[PublicDocumentOut])
async def list_indexed_documents(db: DbSession, chatbot: ChatbotDep) -> list[PublicDocumentOut]:
    """Documentos indexados del chatbot, por título: para limitar la búsqueda a algunos (#58)."""
    rows = await db.execute(
        select(
            Document.id,
            Document.filename,
            Document.title,
            Document.kind,
            Category.name,
            Document.category_id,
        )
        .outerjoin(Category, Document.category_id == Category.id)
        .where(
            Document.chatbot_id == chatbot.id,
            Document.status == DocumentStatus.READY.value,
        )
    )
    documents = [
        PublicDocumentOut(
            id=id,
            filename=filename,
            title=title,
            kind=kind,
            category=category,
            category_id=category_id,
        )
        for id, filename, title, kind, category, category_id in rows.all()
    ]
    return sorted(documents, key=lambda d: d.title.casefold())


@public_router.get("/{document_id}/file", response_class=FileResponse)
async def view_document(
    document_id: str, request: Request, service: DocumentsDep, db: DbSession, viewer: ViewerDep
) -> Response:
    """Muestra el original en el navegador (los PDF admiten `#page=N`); los de Office y
    OpenDocument se descargan. Solo los de chatbots a los que se tiene acceso."""
    document = await service.get(document_id)
    if document is None or not await can_use_id(db, viewer, document.chatbot_id):
        raise document_not_found()
    return await document_file_response(service, document_id, request.headers.get("range"))


async def document_file_response(
    service: DocumentService, document_id: str, range_header: str | None = None
) -> Response:
    """Respuesta con el original de un documento (también la usan los enlaces del widget)."""
    document = await _get_or_404(service, document_id)
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"}
    if document.kind == "html":
        headers["Content-Security-Policy"] = HTML_SANDBOX_CSP
    if document.kind == DocumentKind.IMAGE.value:
        suffix = PurePosixPath(document.filename).suffix.lower()
        media_type, inline = _IMAGE_TYPES.get(suffix, ("application/octet-stream", False))
    else:
        inline = document.kind in _INLINE_TYPES
        media_type = _INLINE_TYPES.get(document.kind) or _DOWNLOAD_TYPES[document.kind]
    return await original_response(
        service,
        document,
        filename=document.filename,
        media_type=media_type,
        content_disposition_type="inline" if inline else "attachment",
        headers=headers,
        range_header=range_header,
    )


async def original_response(
    service: DocumentService,
    document: Document,
    *,
    filename: str,
    media_type: str,
    content_disposition_type: Literal["inline", "attachment"],
    headers: dict[str, str],
    range_header: str | None = None,
) -> Response:
    """El original de un documento, desde su almacenamiento (#150). 404 si no está; 503 si
    el almacenamiento no responde. En disco, `FileResponse`; si no (S3, #151), se envía por
    partes, con soporte de `Range` (los PDF lo usan para abrirse en una página)."""
    key = document_key(document)
    files = service.files
    try:
        stored = await files.stat(key)
    except FileStoreError as exc:
        logger.warning("%s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORE_UNAVAILABLE) from exc
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El fichero original no está disponible")
    path = files.local_path(key)
    if path is not None:
        return FileResponse(
            path,
            filename=filename,
            media_type=media_type,
            content_disposition_type=content_disposition_type,
            headers=headers,
        )
    headers = {
        **headers,
        "Content-Disposition": content_disposition(content_disposition_type, filename),
        "Accept-Ranges": "bytes",
    }
    size = stored.size
    byte_range = parse_range(range_header, size)
    if byte_range == "unsatisfiable":
        return Response(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            headers={**headers, "Content-Range": f"bytes */{size}"},
        )
    start, end = byte_range or (0, size - 1)
    headers["Content-Length"] = str(end - start + 1 if size else 0)
    if byte_range is not None:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(
        files.iter_bytes(key, start, end) if size else iter(()),
        status_code=status.HTTP_206_PARTIAL_CONTENT if byte_range else status.HTTP_200_OK,
        media_type=media_type,
        headers=headers,
    )


STORE_UNAVAILABLE = "El almacenamiento de los documentos no responde. Inténtalo más tarde."


def content_disposition(kind: Literal["inline", "attachment"], filename: str) -> str:
    """Como la de `FileResponse`: con `filename*` (RFC 5987) si el nombre no es ASCII."""
    quoted = quote(filename)
    if quoted != filename:
        return f"{kind}; filename*=utf-8''{quoted}"
    return f'{kind}; filename="{filename}"'


def parse_range(header: str | None, size: int) -> tuple[int, int] | Literal["unsatisfiable"] | None:
    """Primer y último byte de una cabecera `Range` de un solo intervalo; `None` si no hay o
    no se entiende (se envía entero) y `"unsatisfiable"` si queda fuera del fichero."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    first, _, last = header[len("bytes=") :].strip().partition("-")
    try:
        if not first:  # los últimos N bytes
            suffix = int(last)
            if suffix <= 0:
                return "unsatisfiable"
            return max(size - suffix, 0), size - 1
        start = int(first)
        end = int(last) if last else size - 1
    except ValueError:
        return None
    if start >= size or start < 0:
        return "unsatisfiable"
    if end < start:
        return None
    return start, min(end, size - 1)
