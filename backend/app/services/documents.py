"""Ciclo de vida de los documentos del RAG: subida, indexación, reindexación y borrado."""

import asyncio
import hashlib
import logging
import uuid
import zipfile
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from weakref import WeakValueDictionary

from sqlalchemy import ColumnElement, and_, case, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.runtime_config import ConfigSource, IndexingConfig, RuntimeConfig
from app.db.models import Category, Document, DocumentKind, DocumentStatus, utcnow
from app.services.archives import (
    ArchiveError,
    MemberReader,
    common_root,
    member_folders,
    members,
    open_archive,
)
from app.services.backends import build_file_store
from app.services.categories import delete_if_empty, find_or_create_category, folder_category_name
from app.services.embeddings import EmbeddingError, Embeddings
from app.services.files import (
    ARCHIVE_TEMP,
    REFRESH_TEMP,
    UPLOAD_TEMP,
    FileStore,
    FileStoreError,
    document_key,
)
from app.services.ingestion.chunker import Chunk
from app.services.ingestion.parsers import (
    IMAGE_NEEDS_OCR,
    ParseError,
    kind_for_filename,
    no_text_message,
    parse_document,
)
from app.services.ingestion.preprocess import (
    build_chunks,
    document_embedding_texts,
    preprocessing_signature,
)
from app.services.ingestion.titles import extract_title
from app.services.ocr import (
    FakeTranscriber,
    OcrResult,
    Transcriber,
    apply_ocr,
    build_transcriber,
    ocr_fingerprint,
    ocr_key,
    ocr_model,
)
from app.services.passages import join_chunks
from app.services.summaries import SummaryError, generate_summary, summary_key, summary_model
from app.services.tasks import INDEX_DOCUMENT, REFRESH_DOCUMENT, TaskRunner
from app.services.vectorstore import VectorStore, VectorStoreError
from app.services.web import (
    Download,
    NotFoundError,
    WebError,
    WebFetcher,
    check_url,
    decode_html,
    document_kind,
    document_name,
    html_to_markdown,
    page_title,
)

logger = logging.getLogger(__name__)

READ_CHUNK_BYTES = 1024 * 1024
MAX_FILENAME_LENGTH = 255


class UploadError(Exception):
    """Fichero rechazado (tipo no admitido, vacío o demasiado grande)."""


class AsyncReadable(Protocol):
    async def read(self, size: int = -1) -> bytes: ...


class BytesReader:
    """Lector asíncrono de un contenido que ya está en memoria."""

    def __init__(self, data: bytes) -> None:
        self._data = memoryview(data)

    async def read(self, size: int = -1) -> bytes:
        size = len(self._data) if size < 0 else size
        chunk, self._data = self._data[:size], self._data[size:]
        return bytes(chunk)


@dataclass(frozen=True, slots=True)
class UploadResult:
    document: Document
    duplicate: bool


@dataclass(frozen=True, slots=True)
class Source:
    """Origen de un documento añadido por su dirección web (#78)."""

    url: str
    etag: str | None = None
    last_modified: str | None = None


@dataclass(frozen=True, slots=True)
class Origin:
    """Origen sincronizado de un documento (#179): el origen, la ruta del fichero en él y
    su versión."""

    source_id: int
    path: str
    version: str


class FileReader:
    """Lector asíncrono de un fichero en disco."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    async def read(self, size: int = -1) -> bytes:
        data: bytes = await asyncio.to_thread(self._stream.read, size)
        return data


@dataclass(frozen=True, slots=True)
class ArchiveEntryResult:
    """Resultado de un fichero de un ZIP: el documento subido o por qué no se subió."""

    # Ruta dentro del ZIP.
    name: str
    result: UploadResult | None = None
    error: str | None = None
    # Categoría de su carpeta (#178) y si se creó para él.
    category: str | None = None
    category_created: bool = False


@dataclass(frozen=True, slots=True)
class ArchiveUpload:
    """Resultado de un ZIP: un resultado por fichero y, con las categorías por carpetas
    (#178), la carpeta raíz común que se ha omitido."""

    entries: list[ArchiveEntryResult]
    skipped_root: str | None = None


class _FolderCategories:
    """Categorías de las carpetas de un ZIP (#178): se buscan o crean una vez por nombre."""

    def __init__(self, service: "DocumentService", chatbot_id: int) -> None:
        self._service = service
        self._chatbot_id = chatbot_id
        self._ids: dict[str, int] = {}
        self._created: dict[str, int] = {}

    async def resolve(self, name: str) -> int:
        if name not in self._ids:
            async with self._service._sessionmaker() as session:
                category, created = await find_or_create_category(session, self._chatbot_id, name)
                await session.commit()
            self._ids[name] = category.id
            if created:
                self._created[name] = category.id
        return self._ids[name]

    async def finish(self, results: list[ArchiveEntryResult]) -> list[ArchiveEntryResult]:
        """Borra las categorías creadas que se han quedado vacías y marca, en las demás, el
        primer fichero que la usa como el que la creó."""
        async with self._service._sessionmaker() as session:
            removed = set(await delete_if_empty(session, self._created.values()))
            await session.commit()
        pending = {name for name, id in self._created.items() if id not in removed}
        marked: list[ArchiveEntryResult] = []
        for entry in results:
            if entry.category in pending:
                pending.discard(entry.category)
                entry = replace(entry, category_created=True)
            marked.append(entry)
        return marked


def is_archive(filename: str) -> bool:
    return Path(filename).suffix.lower() == ".zip"


@dataclass(frozen=True, slots=True)
class IndexStats:
    documents: int
    chunks: int
    by_status: dict[str, int]
    # Documentos indexados con otro modelo de embeddings, otro troceado, otro preprocesado
    # u otro título o categoría que los vigentes, o cuya última reindexación falló.
    outdated: int


def _in_chatbot(chatbot_id: int | None) -> ColumnElement[bool]:
    """Condición de los documentos de un chatbot (o de todos)."""
    return true() if chatbot_id is None else Document.chatbot_id == chatbot_id


def _as_utc(moment: datetime) -> datetime:
    """SQLite devuelve las fechas sin zona horaria (guardadas en UTC) y otras bases de
    datos con ella: se normalizan para poder compararlas."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _request_version(requested_at: datetime) -> str:
    """Marca estable de una petición de indexación (la misma petición, la misma marca)."""
    return _as_utc(requested_at).strftime("%Y%m%dT%H%M%S%fZ")


def _next_request_time(previous: datetime) -> datetime:
    """Fecha de una petición nueva, siempre posterior a la anterior del documento.

    El reloj puede tener poca resolución (unos 15 ms en Windows): dos reindexaciones
    seguidas tendrían la misma fecha y, con ella, la misma marca, y la cola descartaría la
    segunda como duplicada.
    """
    return max(utcnow(), _as_utc(previous) + timedelta(microseconds=1))


async def _content(download: Download) -> tuple[DocumentKind, str, bytes, str | None]:
    """Tipo, nombre, contenido que se guarda y título de un documento descargado: de las
    páginas web, su contenido principal en Markdown y el título de la página."""
    kind = document_kind(download)
    name = safe_filename(document_name(download, kind))
    if kind is not DocumentKind.WEB:
        return kind, name, download.body, None
    html = decode_html(download)
    body = (await asyncio.to_thread(html_to_markdown, html)).encode("utf-8")
    return kind, name, body, await asyncio.to_thread(page_title, html)


# Cómo se nombra cada tipo en la prueba de una dirección (#162).
_KIND_LABELS = {
    DocumentKind.WEB: "página web",
    DocumentKind.PDF: "PDF",
    DocumentKind.MARKDOWN: "Markdown",
    DocumentKind.HTML: "HTML",
    DocumentKind.DOCX: "documento de Word",
    DocumentKind.PPTX: "presentación de PowerPoint",
    DocumentKind.XLSX: "hoja de Excel",
    DocumentKind.ODT: "texto de OpenDocument",
    DocumentKind.ODP: "presentación de OpenDocument",
    DocumentKind.ODS: "hoja de cálculo de OpenDocument",
    DocumentKind.IMAGE: "imagen",
}


@dataclass(frozen=True, slots=True)
class UrlPreview:
    """Lo que se daría de alta con una dirección (sin guardarlo)."""

    url: str
    kind: DocumentKind
    filename: str
    title: str
    size_bytes: int
    needs_ocr: bool

    @property
    def kind_label(self) -> str:
        return _KIND_LABELS.get(self.kind, self.kind.value)

    @property
    def size_kb(self) -> int:
        return max(1, round(self.size_bytes / 1024))


def safe_filename(filename: str) -> str:
    """Nombre visible del fichero sin rutas ni caracteres de control."""
    name = Path(filename.replace("\\", "/")).name
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:MAX_FILENAME_LENGTH] or "documento"


class DocumentService:
    """Orquesta el almacenamiento de los originales, la base de datos y el índice vectorial."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        embeddings: Embeddings,
        vector_store: VectorStore,
        tasks: TaskRunner,
        config: ConfigSource,
        fetcher: WebFetcher | None = None,
        transcriber: Callable[[RuntimeConfig], Transcriber] = build_transcriber,
        files: FileStore | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        # Originales de los documentos (#150); por defecto, en disco.
        self.files = files or build_file_store(settings)
        # Modelo del OCR (#142) según la configuración vigente; se puede sustituir (tests).
        self.transcriber = transcriber
        # Descargas por dirección web; se puede sustituir (tests).
        self.fetcher = fetcher or WebFetcher()
        self._settings = settings
        self._config = config
        self._embeddings = embeddings
        self._store = vector_store
        self._tasks = tasks
        # Un trabajo a la vez por documento en este proceso (ver `process`).
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        tasks.register(INDEX_DOCUMENT, self.process)
        tasks.register(REFRESH_DOCUMENT, self.refresh)

    def file_path(self, document: Document) -> Path:
        """Ruta en disco del original. Solo con un almacenamiento en disco (tests)."""
        path = self.files.local_path(document_key(document))
        if path is None:
            raise FileStoreError("Los originales no se guardan en disco")
        return path

    async def upload(
        self,
        filename: str,
        content: AsyncReadable,
        uploaded_by: str,
        *,
        chatbot_id: int,
        use_filename: bool = False,
        category_id: int | None = None,
    ) -> UploadResult:
        """Guarda el fichero en el chatbot, detecta duplicados (en él) y programa su indexación.

        El título es el de los metadatos del fichero o, si no tiene uno válido o se pide
        con `use_filename`, el nombre del fichero. Un duplicado se devuelve tal cual (sin
        cambiar su título ni su categoría).
        """
        name = safe_filename(filename)
        kind = kind_for_filename(name)
        if kind is None:
            raise UploadError(
                "Tipo de fichero no admitido (se aceptan PDF, Markdown, HTML, Word, PowerPoint, "
                "Excel y OpenDocument)"
            )
        return await self._save(
            name,
            kind,
            content,
            uploaded_by,
            chatbot_id=chatbot_id,
            use_filename=use_filename,
            category_id=category_id,
        )

    async def add_from_origin(
        self,
        name: str,
        path: Path,
        uploaded_by: str,
        *,
        chatbot_id: int,
        category_id: int | None,
        use_filename: bool,
        origin: Origin,
    ) -> UploadResult:
        """Da de alta un fichero descargado de un origen sincronizado (#179), como `upload`."""
        name = safe_filename(name)
        kind = kind_for_filename(name)
        if kind is None:
            raise UploadError("Tipo de fichero no admitido")
        with path.open("rb") as stream:
            return await self._save(
                name,
                kind,
                FileReader(stream),
                uploaded_by,
                chatbot_id=chatbot_id,
                use_filename=use_filename,
                category_id=category_id,
                origin=origin,
            )

    async def replace_from_origin(
        self, document_id: str, path: Path, digest: str, version: str
    ) -> str | None:
        """Sustituye el contenido de un documento de un origen (#179) por el fichero `path`
        (de SHA-256 `digest`) y programa su reindexación. Devuelve `None` si se ha
        sustituido (o el contenido era el mismo) o, si no, por qué."""
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return "El documento ya no existe"
            now = utcnow()
            document.source_checked_at = now
            document.origin_version = version
            if digest == document.sha256:
                await session.commit()
                return None
            same = await session.scalar(
                select(Document.title).where(
                    Document.chatbot_id == document.chatbot_id,
                    Document.sha256 == digest,
                    Document.id != document_id,
                )
            )
            if same is not None:
                document.source_error = f"El contenido nuevo es el mismo que el de «{same}»"
                await session.commit()
                return document.source_error
            document.sha256 = digest
            document.size_bytes = (await asyncio.to_thread(path.stat)).st_size
            document.status = DocumentStatus.PENDING.value
            document.error = None
            document.updated_at = _next_request_time(document.updated_at)
            document.source_changed_at = now
            document.source_error = None
            try:
                await session.flush()
            except IntegrityError:
                await session.rollback()
                return "El contenido nuevo es el mismo que el de otro documento"
            await self.files.put(document_key(document), path)
            await session.commit()
            requested_at = document.updated_at
        await self._schedule(document_id, requested_at)
        return None

    async def move_in_origin(
        self, document_id: str, path: str, version: str, category_id: int | None
    ) -> None:
        """Anota la ruta y la versión de un documento de un origen (#179) y, si cambia su
        categoría (lo han movido de carpeta), la cambia y lo reindexa."""
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return
            moved = document.category_id != category_id
            document.origin_path = path
            document.origin_version = version
            document.category_id = category_id
            document.source_checked_at = utcnow()
            document.source_not_found = 0
            document.source_error = None
            await session.commit()
        if moved:
            await self.reindex(document_id)

    async def add_url(
        self,
        url: str,
        uploaded_by: str,
        *,
        chatbot_id: int,
        use_filename: bool = False,
        category_id: int | None = None,
        title: str | None = None,
    ) -> UploadResult:
        """Descarga un documento por su dirección y lo da de alta (como `upload`).

        Las páginas HTML se guardan reducidas a su contenido principal, en Markdown. Con
        `title` (#141), ese es el título, aunque se pida `use_filename`; sin él, el del
        documento. Si la dirección ya se había añadido, se devuelve ese documento como
        duplicado, sin cambiar su título.
        """
        config = self._config.current
        try:
            url = check_url(url, config.web)
        except WebError as exc:
            raise UploadError(str(exc)) from exc
        async with self._sessionmaker() as session:
            existing = await session.scalar(
                select(Document).where(
                    Document.chatbot_id == chatbot_id, Document.source_url == url
                )
            )
        if existing is not None:
            return UploadResult(existing, duplicate=True)
        max_bytes = config.indexing.upload_max_mb * 1024 * 1024
        try:
            download = await self.fetcher.fetch(url, config.web, max_bytes, tls=config.tls)
            kind, name, body, page_title = await _content(download)
        except WebError as exc:
            raise UploadError(str(exc)) from exc
        return await self._save(
            name,
            kind,
            BytesReader(body),
            uploaded_by,
            chatbot_id=chatbot_id,
            use_filename=use_filename and title is None,
            category_id=category_id,
            title=title or page_title,
            source=Source(url, download.etag, download.last_modified),
        )

    async def preview_url(self, url: str, config: RuntimeConfig) -> UrlPreview:
        """Descarga una dirección con `config` (la del formulario de *Documentos web*) y dice
        qué se daría de alta, sin guardarlo (#162). `UploadError` si no se puede."""
        try:
            url = check_url(url, config.web)
            max_bytes = config.indexing.upload_max_mb * 1024 * 1024
            download = await self.fetcher.fetch(url, config.web, max_bytes, tls=config.tls)
            kind, name, body, title = await _content(download)
        except WebError as exc:
            raise UploadError(str(exc)) from exc
        if title is None and kind is not DocumentKind.IMAGE:
            # El título de los metadatos, como al darla de alta (`_save`).
            staging = self._settings.staging_dir
            staging.mkdir(parents=True, exist_ok=True)
            temp = staging / f".subida-{uuid.uuid4()}"
            try:
                await asyncio.to_thread(temp.write_bytes, body)
                title = await asyncio.to_thread(extract_title, temp, kind)
            finally:
                temp.unlink(missing_ok=True)
        return UrlPreview(
            url=download.url,
            kind=kind,
            filename=name,
            title=title or name,
            size_bytes=len(body),
            needs_ocr=kind is DocumentKind.IMAGE and ocr_model(config) is None,
        )

    async def check_now(self, document_id: str) -> Document | None:
        """Comprueba ahora un documento web («Comprobar ahora») y lo devuelve actualizado.

        Devuelve `None` si no existe (o se ha borrado por no encontrarse). Lanza
        `UploadError` si no se añadió por su dirección.
        """
        document = await self.get(document_id)
        if document is None:
            return None
        if document.source_url is None:
            raise UploadError("El documento no se añadió por su dirección web")
        await self.refresh(document_id)
        return await self.get(document_id)

    async def refresh(self, document_id: str) -> None:
        """Comprueba si un documento web ha cambiado y, si es así, lo actualiza (#79).

        - Sin cambios (304 o el mismo contenido): se anota la comprobación.
        - Con cambios: se sustituye el contenido y se reindexa (mismo documento, así que las
          referencias y las búsquedas limitadas a él siguen valiendo).
        - «No encontrado» (404 o 410): se cuenta; al llegar al límite configurado, se borra.
        - Otros errores (red, 5xx…): se anotan, sin contar ni cambiar el documento.

        Si el documento se está indexando, se deja para la siguiente comprobación.
        """
        document = await self.get(document_id)
        if document is None or document.source_url is None:
            return
        if document.status in (DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value):
            return
        config = self._config.current
        headers = {}
        if document.source_etag:
            headers["If-None-Match"] = document.source_etag
        if document.source_last_modified:
            headers["If-Modified-Since"] = document.source_last_modified
        max_bytes = config.indexing.upload_max_mb * 1024 * 1024
        try:
            download = await self.fetcher.fetch(
                document.source_url, config.web, max_bytes, headers, tls=config.tls
            )
            if download.not_modified:
                await self._checked(document_id, download)
                return
            kind, _, body, _ = await _content(download)
        except NotFoundError as exc:
            await self._not_found(document_id, str(exc), config.web.not_found_limit)
            return
        except WebError as exc:
            await self._checked(document_id, error=str(exc))
            return
        if kind.value != document.kind:
            await self._checked(
                document_id,
                download,
                error=f"El tipo del documento ha cambiado ({document.kind} → {kind.value})",
            )
            return
        digest = hashlib.sha256(body).hexdigest()
        if digest == document.sha256:
            await self._checked(document_id, download)
            return
        await self._replace(document_id, download, body, digest)

    async def _checked(
        self,
        document_id: str,
        download: Download | None = None,
        *,
        error: str | None = None,
    ) -> None:
        """Anota una comprobación sin cambios (con la respuesta) o con un error."""
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return
            document.source_checked_at = utcnow()
            document.source_error = error
            if download is not None:
                document.source_not_found = 0
                document.source_etag = download.etag or document.source_etag
                document.source_last_modified = (
                    download.last_modified or document.source_last_modified
                )
            await session.commit()

    async def _not_found(self, document_id: str, error: str, limit: int) -> None:
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return
            document.source_checked_at = utcnow()
            document.source_not_found += 1
            document.source_error = error
            remove = document.source_not_found >= limit
            url, times = document.source_url, document.source_not_found
            await session.commit()
        if remove:
            logger.info(
                "Documento web borrado: no se encuentra tras %d comprobaciones (%s)", times, url
            )
            await self.delete(document_id)

    async def _replace(
        self, document_id: str, download: Download, body: bytes, digest: str
    ) -> None:
        """Sustituye el contenido de un documento web y programa su reindexación."""
        uploads = self._settings.staging_dir
        uploads.mkdir(parents=True, exist_ok=True)
        temp = uploads / f"{REFRESH_TEMP}{uuid.uuid4()}"
        try:
            await asyncio.to_thread(temp.write_bytes, body)
            async with self._sessionmaker() as session:
                document = await session.get(Document, document_id)
                if document is None:
                    return
                same = await session.scalar(
                    select(Document.title).where(
                        Document.chatbot_id == document.chatbot_id,
                        Document.sha256 == digest,
                        Document.id != document_id,
                    )
                )
                now = utcnow()
                document.source_checked_at = now
                if same is not None:
                    # `sha256` es único en el chatbot: se conserva la versión anterior.
                    document.source_error = f"El contenido nuevo es el mismo que el de «{same}»"
                    await session.commit()
                    return
                document.sha256 = digest
                document.size_bytes = len(body)
                document.status = DocumentStatus.PENDING.value
                document.error = None
                document.updated_at = _next_request_time(document.updated_at)
                document.source_changed_at = now
                document.source_error = None
                document.source_not_found = 0
                document.source_etag = download.etag
                document.source_last_modified = download.last_modified
                try:
                    # Antes de sustituir el fichero: si otro documento ha recibido el mismo
                    # contenido entre la consulta y aquí, se conserva la versión anterior.
                    await session.flush()
                except IntegrityError:
                    await session.rollback()
                    await self._duplicate_content(document_id, digest, now)
                    return
                await self.files.put(document_key(document), temp)
                await session.commit()
                requested_at = document.updated_at
        finally:
            temp.unlink(missing_ok=True)
        logger.info("Documento web actualizado: %s", download.url)
        await self._schedule(document_id, requested_at)

    async def _duplicate_content(self, document_id: str, digest: str, checked_at: datetime) -> None:
        """Anota que el contenido nuevo de un documento web ya es el de otro documento
        (guardado a la vez que se comprobaba este)."""
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return
            same = await session.scalar(
                select(Document.title).where(
                    Document.chatbot_id == document.chatbot_id, Document.sha256 == digest
                )
            )
            document.source_checked_at = checked_at
            document.source_error = (
                f"El contenido nuevo es el mismo que el de «{same}»"
                if same
                else "El contenido nuevo es el mismo que el de otro documento"
            )
            await session.commit()

    async def _save(
        self,
        name: str,
        kind: DocumentKind,
        content: AsyncReadable,
        uploaded_by: str,
        *,
        chatbot_id: int,
        use_filename: bool,
        category_id: int | None,
        title: str | None = None,
        source: Source | None = None,
        origin: Origin | None = None,
    ) -> UploadResult:
        """Guarda el contenido, detecta duplicados y programa la indexación. Sin `title`,
        se toma de los metadatos del fichero."""
        if kind is DocumentKind.IMAGE and ocr_model(self._config.current) is None:
            raise UploadError(IMAGE_NEEDS_OCR)
        uploads = self._settings.staging_dir
        uploads.mkdir(parents=True, exist_ok=True)
        temp = uploads / f"{UPLOAD_TEMP}{uuid.uuid4()}"
        try:
            digest, size = await self._write(content, temp)
            if size == 0:
                raise UploadError("El fichero está vacío")
            if use_filename:
                title = None
            elif title is None:
                title = await asyncio.to_thread(extract_title, temp, kind)
            async with self._sessionmaker() as session:
                existing = await session.scalar(
                    select(Document).where(
                        Document.chatbot_id == chatbot_id, Document.sha256 == digest
                    )
                )
                if existing is not None:
                    return UploadResult(existing, duplicate=True)
                document = Document(
                    chatbot_id=chatbot_id,
                    filename=name,
                    title=title or name,
                    category_id=category_id,
                    kind=kind.value,
                    size_bytes=size,
                    sha256=digest,
                    status=DocumentStatus.PENDING.value,
                    uploaded_by=uploaded_by,
                    source_url=source.url if source else None,
                    source_etag=source.etag if source else None,
                    source_last_modified=source.last_modified if source else None,
                    # Recién descargado: comprobado y cambiado ahora (#79).
                    source_checked_at=utcnow() if source or origin else None,
                    source_changed_at=utcnow() if source or origin else None,
                    origin_id=origin.source_id if origin else None,
                    origin_path=origin.path if origin else None,
                    origin_version=origin.version if origin else None,
                )
                session.add(document)
                try:
                    await session.flush()
                except IntegrityError:
                    # Otra subida simultánea con el mismo contenido (p. ej. dos direcciones
                    # del mismo lote, #72) se ha guardado entre la consulta y el alta.
                    await session.rollback()
                    existing = await session.scalar(
                        select(Document).where(
                            Document.chatbot_id == chatbot_id, Document.sha256 == digest
                        )
                    )
                    if existing is None:
                        raise
                    return UploadResult(existing, duplicate=True)
                key = document_key(document)
                await self.files.put(key, temp)
                try:
                    await session.commit()
                except BaseException:
                    # Sin fila, el original quedaría huérfano (#149).
                    await self.files.delete(key)
                    raise
        finally:
            temp.unlink(missing_ok=True)

        await self._schedule(document.id, document.updated_at)
        return UploadResult(document, duplicate=False)

    async def upload_archive(
        self,
        filename: str,
        content: AsyncReadable,
        uploaded_by: str,
        *,
        chatbot_id: int,
        use_filename: bool = False,
        category_id: int | None = None,
        folder_categories: bool = False,
    ) -> ArchiveUpload:
        """Da de alta cada fichero de un ZIP como un documento (como `upload`).

        El ZIP no se conserva ni tiene límite de tamaño propio: el límite de subida se
        aplica a cada fichero. Lanza `UploadError` si el ZIP no se puede leer o está vacío.

        Con `folder_categories` (#178), cada fichero va a la categoría de sus carpetas
        («Normativa/Becas» → «Normativa - Becas»), que se crea si no existe; los de la raíz,
        a `category_id`. Si todo el ZIP cuelga de una carpeta, esa no cuenta. Las categorías
        creadas que se quedan sin documentos (duplicados, ficheros no admitidos) se borran.
        """
        uploads = self._settings.staging_dir
        uploads.mkdir(parents=True, exist_ok=True)
        temp = uploads / f"{ARCHIVE_TEMP}{uuid.uuid4()}"
        try:
            await self._write(content, temp, limited=False)
            try:
                archive = open_archive(str(temp))
            except ArchiveError as exc:
                raise UploadError(str(exc)) from exc
            results: list[ArchiveEntryResult] = []
            folders = _FolderCategories(self, chatbot_id) if folder_categories else None
            with archive:
                listed = list(members(archive))
                root = common_root(m.name for m in listed) if folders else None
                for member in listed:
                    if member.info is None:
                        results.append(ArchiveEntryResult(member.name, error=member.error))
                        continue
                    target, category = category_id, None
                    filename = PurePosixPath(member.name).name
                    if folders and kind_for_filename(safe_filename(filename)) is not None:
                        category = folder_category_name(member_folders(member.name, root))
                        if category is not None:
                            target = await folders.resolve(category)
                    try:
                        with archive.open(member.info) as stream:
                            result = await self.upload(
                                filename,
                                MemberReader(stream),
                                uploaded_by,
                                chatbot_id=chatbot_id,
                                use_filename=use_filename,
                                category_id=target,
                            )
                    except (UploadError, ArchiveError) as exc:
                        results.append(ArchiveEntryResult(member.name, error=str(exc)))
                    except zipfile.BadZipFile:
                        results.append(
                            ArchiveEntryResult(
                                member.name, error="El fichero está dañado dentro del ZIP"
                            )
                        )
                    except NotImplementedError:
                        # Métodos de compresión que Python no lee (p. ej. Deflate64).
                        results.append(
                            ArchiveEntryResult(
                                member.name,
                                error="Método de compresión no admitido: vuelve a crear el ZIP",
                            )
                        )
                    else:
                        results.append(
                            ArchiveEntryResult(
                                member.name,
                                result=result,
                                # Un duplicado se queda donde estaba.
                                category=None if result.duplicate else category,
                            )
                        )
            if folders:
                results = await folders.finish(results)
            if not results:
                raise UploadError("El ZIP no contiene ningún fichero")
            return ArchiveUpload(results, skipped_root=root)
        finally:
            temp.unlink(missing_ok=True)

    async def _write(
        self, content: AsyncReadable, target: Path, *, limited: bool = True
    ) -> tuple[str, int]:
        """Copia el contenido a `target` y devuelve su SHA-256 y su tamaño. Con `limited`,
        falla si supera el tamaño máximo de subida."""
        max_mb = self._config.current.indexing.upload_max_mb
        limit = max_mb * 1024 * 1024 if limited else None
        sha = hashlib.sha256()
        size = 0
        with target.open("wb") as out:
            while chunk := await content.read(READ_CHUNK_BYTES):
                size += len(chunk)
                if limit is not None and size > limit:
                    raise UploadError(f"El fichero supera el tamaño máximo ({max_mb} MB)")
                sha.update(chunk)
                # Fuera del bucle de eventos: varias subidas grandes no bloquean la API.
                await asyncio.to_thread(out.write, chunk)
        return sha.hexdigest(), size

    async def _schedule(self, document_id: str, requested_at: datetime) -> None:
        """Encola la indexación; `requested_at` (el `updated_at` que fijó la petición)
        distingue una petición nueva de la misma petición reprogramada."""
        await self._tasks.enqueue(INDEX_DOCUMENT, document_id, _request_version(requested_at))

    async def process(self, document_id: str) -> None:
        """Extrae, trocea, calcula embeddings e indexa un documento.

        Puede haber varios trabajos del mismo documento (p. ej. se pide reindexarlo mientras
        se indexa). En un proceso se ejecutan de uno en uno; entre workers, cada trabajo
        marca el documento al empezar (`updated_at`) y, si otro trabajo u otra petición lo ha
        marcado después, no escribe su resultado: el último en empezar es el que vale.

        Si falla, se conserva en el índice la versión anterior (si la hay), con el error a la
        vista y el documento desactualizado; salvo que no se pueda leer el original.
        """
        lock = self._locks.setdefault(document_id, asyncio.Lock())
        async with lock:
            await self._process(document_id)

    async def _is_current(self, document_id: str, claim: datetime) -> bool:
        """Si nadie ha vuelto a pedir ni empezado a indexar el documento (ni se ha borrado)."""
        async with self._sessionmaker() as session:
            updated_at = await session.scalar(
                select(Document.updated_at).where(Document.id == document_id)
            )
        return updated_at is not None and _as_utc(updated_at) == claim

    async def _remove_original(self, key: str) -> None:
        """Borra el original; si el almacenamiento no responde, el documento ya está borrado
        igualmente (lo que quede lo encuentra `python -m app.storage check`)."""
        try:
            await self.files.delete(key)
        except (FileStoreError, OSError):
            logger.warning("No se pudo borrar el original %s", key, exc_info=True)

    async def _remove_chunks(self, store: VectorStore, document_id: str) -> None:
        """Quita el documento del índice; si no responde, el trabajo termina igualmente."""
        try:
            await store.delete_document(document_id)
        except Exception:
            logger.warning("No se pudo quitar %s del índice", document_id, exc_info=True)

    async def _process(self, document_id: str) -> None:
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return
            document.status = DocumentStatus.PROCESSING.value
            document.error = None
            store = self._store.for_chatbot(document.chatbot_id)
            claim = _next_request_time(document.updated_at)
            document.updated_at = claim
            # `chunk_count` es 0 si no hay versión anterior en el índice (nuevo, con error o
            # tras vaciarlo).
            indexed_before = document.chunk_count > 0
            await session.commit()
            file_key, kind, filename, title = (
                document_key(document),
                DocumentKind(document.kind),
                document.filename,
                document.title,
            )
            sha256, stored_summary, stored_key = (
                document.sha256,
                document.summary,
                document.summary_key,
            )
            stored_ocr, stored_ocr_key = document.ocr_text, document.ocr_key
            category = (
                await session.scalar(
                    select(Category.name).where(Category.id == document.category_id)
                )
                if document.category_id is not None
                else None
            )

        chunk_count = 0
        error: str | None = None
        unreadable = False
        config = self._config.current
        indexing = config.indexing
        model_name = self._embeddings.model_name
        # Resumen del documento (#64): el guardado si sigue valiendo; si no, se genera.
        summarizer = summary_model(config)
        summary = summary_error = None
        key = summary_key(sha256, summarizer) if summarizer else None
        # OCR de las páginas con poco texto (#142): lo reconocido antes si sigue valiendo.
        recognizer = ocr_model(config)
        okey = ocr_key(sha256, recognizer, config.ocr.dpi) if recognizer else None
        ocr: OcrResult | None = None
        try:
            try:
                original = self.files.local_copy(file_key)
                async with original as path:
                    sections = await asyncio.to_thread(parse_document, path, kind, allow_empty=True)
                    ocr = await apply_ocr(
                        config,
                        path,
                        kind,
                        sections,
                        self.transcriber(config) if recognizer else FakeTranscriber(),
                        stored_ocr if stored_ocr_key == okey else None,
                    )
            except FileNotFoundError as exc:
                # Como si no se pudiera leer: no hay versión que conservar.
                raise ParseError(f"No se pudo leer el fichero: {exc}") from exc
            if not ocr.sections:
                raise ParseError(
                    f"{no_text_message(kind)}. {ocr.error}" if ocr.error else no_text_message(kind)
                )
            chunks = build_chunks(ocr.sections, indexing, kind)
            if summarizer:
                summary, summary_error = await self._summary(
                    config, title, filename, chunks, stored_summary if stored_key == key else None
                )
            texts = document_embedding_texts(chunks, title, filename, indexing, category, summary)
            vectors = await self._embeddings.embed(texts)
            # Calcularlos puede tardar minutos: se comprueba justo antes de escribir.
            if not await self._is_current(document_id, claim):
                logger.info("Indexación de %s descartada: hay otra posterior", document_id)
                return
            # Se sustituyen los fragmentos sin dejar el documento fuera del índice en ningún
            # momento (importante al reindexar): primero se escriben y luego se borran los
            # que sobran de la versión anterior.
            await store.add(document_id, filename, chunks, vectors)
            await store.delete_chunks_from(document_id, len(chunks))
            chunk_count = len(chunks)
        except ParseError as exc:
            error, unreadable = str(exc), True
        except (EmbeddingError, VectorStoreError, FileStoreError) as exc:
            error = str(exc)
        except Exception:
            logger.exception("Error inesperado indexando %s", document_id)
            error = "Error inesperado al procesar el documento"

        values: dict[str, Any] = {"updated_at": _next_request_time(claim), "error": error}
        if error is None:
            values |= {
                "status": DocumentStatus.READY.value,
                "chunk_count": chunk_count,
                "embedding_model": model_name,
                "chunk_size_chars": indexing.chunk_size_chars,
                "chunk_overlap_chars": indexing.chunk_overlap_chars,
                "preprocessing": preprocessing_signature(
                    indexing,
                    kind,
                    summarizer if summary else None,
                    ocr_fingerprint(config) if ocr and ocr.applied else None,
                ),
                "indexed_title": title,
                "indexed_category": category,
                # Sin resumen activado se conserva el guardado: sirve si se vuelve a activar.
                "summary_error": summary_error,
            }
            if summary:
                values |= {"summary": summary, "summary_key": key}
        elif indexed_before and not unreadable:
            # Se sigue buscando en la versión anterior: se conservan los datos con que se
            # indexó. Con `error`, cuenta como desactualizado (ver `_outdated`).
            values["status"] = DocumentStatus.READY.value
        else:
            values |= {
                "status": DocumentStatus.ERROR.value,
                "chunk_count": 0,
                "embedding_model": None,
                "chunk_size_chars": None,
                "chunk_overlap_chars": None,
                "preprocessing": None,
                "indexed_title": None,
                "indexed_category": None,
                "summary_error": summary_error,
            }
            if await self._is_current(document_id, claim):
                await self._remove_chunks(store, document_id)
        if ocr is not None:
            # Páginas candidatas y fallo del OCR, también si el documento no se ha podido
            # indexar; lo reconocido se guarda aunque falten páginas, para no repetirlo.
            values |= {"ocr_pages": ocr.candidates, "ocr_error": ocr.error}
            if ocr.texts:
                values |= {"ocr_text": ocr.texts, "ocr_key": okey}
        async with self._sessionmaker() as session:
            # Solo si sigue siendo el último trabajo: en una sola sentencia, para no pisar una
            # petición hecha entre la comprobación y el guardado.
            saved = await session.scalar(
                update(Document)
                .where(Document.id == document_id, Document.updated_at == claim)
                .values(**values)
                .returning(Document.id)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            exists = saved is not None or await session.get(Document, document_id) is not None
        if not exists:  # borrado mientras se procesaba
            await self._remove_chunks(store, document_id)

    @staticmethod
    async def _summary(
        config: RuntimeConfig,
        title: str,
        filename: str,
        chunks: Sequence[Chunk],
        stored: str | None,
    ) -> tuple[str | None, str | None]:
        """Resumen del documento (#64) y, si no se pudo generar, el motivo. `stored` es el
        guardado si se generó con el mismo contenido, modelo y prompt: no se regenera."""
        if stored:
            return stored, None
        text = join_chunks([chunk.text for chunk in chunks])
        try:
            return await generate_summary(config, title, filename, text), None
        except SummaryError as exc:
            logger.warning("Documento «%s» indexado sin resumen: %s", filename, exc)
            return None, str(exc)

    async def list(self, chatbot_id: int | None = None) -> list[Document]:
        """Documentos del chatbot (o de todos)."""
        async with self._sessionmaker() as session:
            result = await session.scalars(
                select(Document).where(_in_chatbot(chatbot_id)).order_by(Document.created_at.desc())
            )
            return list(result)

    async def category_exists(self, category_id: int, chatbot_id: int) -> bool:
        """Si la categoría existe y es del chatbot."""
        async with self._sessionmaker() as session:
            category = await session.get(Category, category_id)
            return category is not None and category.chatbot_id == chatbot_id

    async def get(self, document_id: str) -> Document | None:
        async with self._sessionmaker() as session:
            return await session.get(Document, document_id)

    async def update(
        self, document_id: str, changes: dict[str, str | int | None]
    ) -> Document | None:
        """Cambia el título (`title`) o la categoría (`category_id`, nula: sin categoría).

        No reindexa: si el título o la categoría van en el texto de los vectores, el
        documento queda desactualizado hasta que se reindexe.
        """
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return None
            if "title" in changes:
                document.title = str(changes["title"])
            if "category_id" in changes:
                category_id = changes["category_id"]
                document.category_id = None if category_id is None else int(category_id)
            await session.commit()
            return document

    async def get_many(self, document_ids: Collection[str]) -> Sequence[Document]:
        """Los documentos que existen de entre `document_ids` (en cualquier orden)."""
        if not document_ids:
            return []
        async with self._sessionmaker() as session:
            result = await session.scalars(
                select(Document).where(Document.id.in_(list(document_ids)))
            )
            return list(result)

    async def set_category(self, document_ids: Collection[str], category_id: int | None) -> int:
        """Cambia la categoría de varios documentos a la vez (#139), en una transacción.

        Como `update`, no reindexa: los documentos quedan desactualizados."""
        if not document_ids:
            return 0
        async with self._sessionmaker() as session:
            result = await session.execute(
                update(Document)
                .where(Document.id.in_(list(document_ids)))
                .values(category_id=category_id)
                .returning(Document.id)
            )
            changed = len(result.all())
            await session.commit()
        return changed

    async def delete_many(self, document_ids: Collection[str]) -> int:
        """Borra varios documentos (#139): de la base de datos en una transacción y después
        del índice y del almacenamiento de los originales."""
        async with self._sessionmaker() as session:
            documents = list(
                await session.scalars(select(Document).where(Document.id.in_(list(document_ids))))
            )
            removed = [
                (
                    document.id,
                    self._store.for_chatbot(document.chatbot_id),
                    document_key(document),
                )
                for document in documents
            ]
            for document in documents:
                await session.delete(document)
            await session.commit()
        for document_id, store, key in removed:
            await self._remove_chunks(store, document_id)
            await self._remove_original(key)
        return len(removed)

    async def delete(self, document_id: str) -> bool:
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return False
            key = document_key(document)
            store = self._store.for_chatbot(document.chatbot_id)
            await session.delete(document)
            await session.commit()
        # Como `delete_many`: aunque el índice no responda, el documento ya está borrado y su
        # original también se borra (#149).
        await self._remove_chunks(store, document_id)
        await self._remove_original(key)
        return True

    async def reindex(self, document_id: str) -> Document | None:
        async with self._sessionmaker() as session:
            document = await session.get(Document, document_id)
            if document is None:
                return None
            document.status = DocumentStatus.PENDING.value
            document.error = None
            document.updated_at = _next_request_time(document.updated_at)
            await session.commit()
        await self._schedule(document_id, document.updated_at)
        return document

    async def reindex_outdated(self, chatbot_id: int | None = None) -> int:
        """Reindexa los documentos desactualizados, del chatbot o de todos (sin vaciarlo)."""
        ids = await self.outdated_ids(chatbot_id)
        for document_id in sorted(ids):
            await self.reindex(document_id)
        return len(ids)

    async def reindex_all(self, chatbot_id: int | None = None) -> int:
        """Vacía el índice y vuelve a indexar los documentos (del chatbot o de todos).

        Vaciarlo antes es imprescindible tras cambiar el modelo de embeddings (cambia la
        dimensión de los vectores) y evita que varios workers lo hagan a la vez. Hasta que
        terminen, el chat responde sin esos documentos.
        """
        if chatbot_id is None:
            await self._store.reset_all()
        else:
            await self._store.for_chatbot(chatbot_id).reset()
        async with self._sessionmaker() as session:
            # Ya no hay versión anterior que conservar si falla la indexación.
            await session.execute(
                update(Document).where(_in_chatbot(chatbot_id)).values(chunk_count=0)
            )
            await session.commit()
        documents = await self.list(chatbot_id)
        for document in documents:
            await self.reindex(document.id)
        return len(documents)

    async def resume_pending(self) -> int:
        """Reprograma documentos que quedaron a medias (p. ej. por un reinicio)."""
        async with self._sessionmaker() as session:
            result = await session.execute(
                select(Document.id, Document.updated_at).where(
                    Document.status.in_(
                        [DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value]
                    )
                )
            )
            rows = result.all()
        # Los pendientes conservan la fecha de su petición: con la cola de arq se reconoce
        # el trabajo ya encolado y no se duplica.
        for document_id, updated_at in rows:
            await self._schedule(document_id, updated_at)
        return len(rows)

    async def indexing_in_progress(self) -> int:
        """Documentos pendientes o indexándose."""
        async with self._sessionmaker() as session:
            count = await session.scalar(
                select(func.count()).where(
                    Document.status.in_(
                        [DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value]
                    )
                )
            )
        return int(count or 0)

    def _outdated(self, indexing: IndexingConfig, model_name: str) -> ColumnElement[bool]:
        """Condición de los documentos indexados que hay que reindexar (hay que unir
        `Category`).

        Sin troceado guardado (indexados antes de guardarlo) no se compara el troceado; sin
        preprocesado guardado (indexados antes de #62), sí cuentan como desactualizados: no
        tienen marcados los fragmentos de índice. El título y la categoría (#75) solo
        cuentan si van en el texto de los vectores.
        """
        # Con el resumen activado (#64), su modelo y prompt también cuentan.
        config = self._config.current.replace_group("indexing", indexing)
        summarizer = summary_model(config)
        # Y el OCR (#142), en los PDF con páginas con poco texto.
        ocr = ocr_fingerprint(config)
        pdf, image = DocumentKind.PDF.value, DocumentKind.IMAGE.value
        changed = [
            # Indexado, pero falló la última reindexación: se busca en la versión anterior.
            Document.error.is_not(None),
            Document.embedding_model.is_distinct_from(model_name),
            Document.chunk_size_chars != indexing.chunk_size_chars,
            Document.chunk_overlap_chars != indexing.chunk_overlap_chars,
            Document.preprocessing.is_distinct_from(
                case(
                    (
                        and_(Document.kind == pdf, Document.ocr_pages > 0),
                        preprocessing_signature(indexing, pdf, summarizer, ocr),
                    ),
                    (Document.kind == pdf, preprocessing_signature(indexing, pdf, summarizer)),
                    (
                        Document.kind == image,
                        preprocessing_signature(indexing, image, summarizer, ocr),
                    ),
                    else_=preprocessing_signature(indexing, None, summarizer),
                )
            ),
        ]
        if ocr:
            # PDF indexados antes del OCR: no se sabe si tienen páginas escaneadas.
            changed.append(and_(Document.kind == pdf, Document.ocr_pages.is_(None)))
        if indexing.context_prefix:
            changed += [
                Document.indexed_title.is_distinct_from(Document.title),
                Document.indexed_category.is_distinct_from(Category.name),
            ]
        return and_(Document.status == DocumentStatus.READY.value, or_(*changed))

    async def outdated_ids(self, chatbot_id: int | None = None) -> set[str]:
        """Documentos indexados que hay que reindexar."""
        indexing = self._config.current.indexing
        async with self._sessionmaker() as session:
            result = await session.scalars(
                select(Document.id)
                .outerjoin(Category, Document.category_id == Category.id)
                .where(
                    _in_chatbot(chatbot_id),
                    self._outdated(indexing, self._embeddings.model_name),
                )
            )
            return set(result)

    async def stats(self, chatbot_id: int | None = None) -> IndexStats:
        indexing = self._config.current.indexing
        model_name = self._embeddings.model_name
        async with self._sessionmaker() as session:
            rows = await session.execute(
                select(
                    Document.status, func.count(), func.coalesce(func.sum(Document.chunk_count), 0)
                )
                .where(_in_chatbot(chatbot_id))
                .group_by(Document.status)
            )
            by_status = {}
            chunks = 0
            for status, count, chunk_sum in rows.all():
                by_status[status] = int(count)
                if status == DocumentStatus.READY.value:
                    chunks += int(chunk_sum)
            outdated = await session.scalar(
                select(func.count())
                .select_from(Document)
                .outerjoin(Category, Document.category_id == Category.id)
                .where(_in_chatbot(chatbot_id), self._outdated(indexing, model_name))
            )
        return IndexStats(
            documents=sum(by_status.values()),
            chunks=chunks,
            by_status=by_status,
            outdated=int(outdated or 0),
        )
