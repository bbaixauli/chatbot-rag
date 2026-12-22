"""Modelos ORM de la aplicación."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    false,
    text,
)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    """Fecha y hora actual en UTC."""
    return datetime.now(UTC)


class MessageRole(StrEnum):
    """Autor de un mensaje."""

    USER = "user"
    ASSISTANT = "assistant"


class ScopeSource(StrEnum):
    """Origen de la limitación de la búsqueda a unos documentos (#58)."""

    SELECTOR = "selector"  # elegidos en el chat
    DETECTED = "detected"  # nombrados en la pregunta


# Chatbot predeterminado: lo crea la migración (o la creación de las tablas, en los tests).
DEFAULT_CHATBOT_ID = 1


class Chatbot(Base):
    """Chatbot de la aplicación (#130): sus textos, acceso y widget. Le pertenecen sus
    documentos, categorías, conversaciones y versiones del prompt; la configuración del
    modelo, la recuperación, la apariencia, etc. es de toda la aplicación."""

    __tablename__ = "chatbots"
    __table_args__ = (UniqueConstraint("slug", name="uq_chatbots_slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Identificador en las direcciones.
    slug: Mapped[str] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    welcome_message: Mapped[str | None] = mapped_column(Text)
    suggested_questions: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Con LDAP, si se puede entrar sin cuenta.
    anonymous_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    # Con LDAP, grupo cuyos miembros pueden usarlo (nulo: cualquier usuario).
    ldap_group_dn: Mapped[str | None] = mapped_column(String(1000))
    # Configuración del widget e icono (ver `services/widget.py`).
    widget: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    widget_icon: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    # Ajustes propios de búsqueda y del modelo (#163, `ChatbotOverrides`); nulo: los globales.
    overrides: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    updated_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


@event.listens_for(Chatbot.__table__, "after_create")
def _create_default_chatbot(target: Table, connection: Connection, **_: Any) -> None:
    """Al crear las tablas sin migraciones (tests). Con Alembic lo crea la migración."""
    connection.execute(
        target.insert().values(slug="general", title="Chatbot RAG", updated_by="sistema")
    )


class Conversation(Base):
    """Conversación del chat."""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    # Nulo/`anonymous` mientras no haya autenticación; preparado para LDAP.
    user_id: Mapped[str | None] = mapped_column(String(255), index=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Documentos a los que se limita la búsqueda (elegidos en el chat, #58); nulo: todos.
    document_ids: Mapped[list[str] | None] = mapped_column(JSON)
    # Categorías elegidas (#85): se busca en sus documentos actuales; nulo: ninguna.
    category_ids: Mapped[list[int] | None] = mapped_column(JSON)

    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Message.id",
    )


class DocumentStatus(StrEnum):
    """Estado de procesamiento de un documento."""

    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    ERROR = "error"


class DocumentKind(StrEnum):
    """Formatos admitidos."""

    PDF = "pdf"
    MARKDOWN = "markdown"
    HTML = "html"
    # Office y OpenDocument (#76).
    DOCX = "docx"
    PPTX = "pptx"
    XLSX = "xlsx"
    ODT = "odt"
    ODP = "odp"
    ODS = "ods"
    # Página web añadida por su dirección (#78): se guarda su contenido principal, ya limpio,
    # como Markdown.
    WEB = "web"
    # Imagen (PNG, JPG, TIFF o WebP): su texto lo reconoce el OCR (#142).
    IMAGE = "image"


class Category(Base):
    """Categoría para organizar los documentos (un solo nivel, #75)."""

    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("chatbot_id", "name", name="uq_categories_chatbot_id_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    # Otros nombres con los que se reconoce en una pregunta («RRHH», #94).
    aliases: Mapped[list[str] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Document(Base):
    """Fichero subido para el RAG."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("chatbot_id", "sha256", name="uq_documents_chatbot_id_sha256"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    # Lo que se muestra en las referencias y se pasa al indexar (#75). Por defecto, el de
    # los metadatos del fichero; si no tiene uno válido, el nombre del fichero.
    title: Mapped[str] = mapped_column(String(255))
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=DocumentStatus.PENDING.value)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    embedding_model: Mapped[str | None] = mapped_column(String(255))
    # Troceado con el que se indexó (para avisar si cambia la configuración).
    chunk_size_chars: Mapped[int | None] = mapped_column(Integer)
    chunk_overlap_chars: Mapped[int | None] = mapped_column(Integer)
    # Preprocesado con el que se indexó (`preprocessing_signature`, #62).
    preprocessing: Mapped[str | None] = mapped_column(String(128))
    # Título y categoría con los que se indexó (van en el texto de los vectores): si
    # cambian, el documento queda desactualizado.
    indexed_title: Mapped[str | None] = mapped_column(String(255))
    indexed_category: Mapped[str | None] = mapped_column(String(100))
    # Resumen generado por el modelo (#64): se añade al texto de los vectores si su
    # preprocesado lo indica. `summary_key` identifica el contenido, el modelo y el prompt con
    # que se generó (para no regenerarlo) y `summary_error`, el fallo de la última vez.
    summary: Mapped[str | None] = mapped_column(Text)
    summary_key: Mapped[str | None] = mapped_column(String(64))
    summary_error: Mapped[str | None] = mapped_column(Text)
    # OCR (#142): páginas con poco texto encontradas al indexarlo (las que se transcriben si
    # el OCR está activado), el texto reconocido de cada una (página → texto, para no
    # volver a pedirlo al reindexar), la clave con que se reconoció (contenido, modelo,
    # prompt y resolución) y el fallo de la última vez.
    ocr_pages: Mapped[int | None] = mapped_column(Integer)
    ocr_text: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True))
    ocr_key: Mapped[str | None] = mapped_column(String(64))
    ocr_error: Mapped[str | None] = mapped_column(Text)

    @property
    def ocr_recognized(self) -> int:
        """Páginas cuyo texto reconocido por OCR se usó en la última indexación: todas, si su
        preprocesado incluye el OCR, o las que se pudieron reconocer, si falló con alguna."""
        if not self.ocr_text or ("ocr=" not in (self.preprocessing or "") and not self.ocr_error):
            return 0
        return sum(1 for text in self.ocr_text.values() if text)

    uploaded_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Documentos añadidos por su dirección web (#78): la dirección (a la que enlazan las
    # referencias) y las cabeceras de la última descarga (para actualizarlo, #79).
    source_url: Mapped[str | None] = mapped_column(String(2048))
    source_etag: Mapped[str | None] = mapped_column(String(255))
    source_last_modified: Mapped[str | None] = mapped_column(String(64))
    # Actualización periódica (#79): última comprobación, último cambio, último error de la
    # comprobación y comprobaciones seguidas con «no encontrado».
    source_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_error: Mapped[str | None] = mapped_column(Text)
    source_not_found: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Documentos de un origen sincronizado (#179): el origen y la ruta del fichero en él
    # (relativa, con «/») y su versión (tamaño y fecha de modificación) en la última revisión.
    # Las comprobaciones y los «no encontrado» usan `source_checked_at` y `source_not_found`.
    origin_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_sources.id", ondelete="SET NULL"), index=True
    )
    origin_path: Mapped[str | None] = mapped_column(String(1024))
    origin_version: Mapped[str | None] = mapped_column(String(255))


class DocumentSource(Base):
    """Origen sincronizado de documentos (#179): una carpeta (de red o montada en el
    contenedor) cuyos ficheros se dan de alta y se revisan periódicamente."""

    __tablename__ = "document_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    # `smb` (\\servidor\recurso\ruta), `local` (ruta dentro de CHATBOT_SOURCES_LOCAL_ROOT) o
    # `webdav` (https://servidor/ruta, #180).
    kind: Mapped[str] = mapped_column(String(16))
    location: Mapped[str] = mapped_column(String(1024))
    # Credenciales (SMB): usuario («DOMINIO\usuario») y contraseña cifrada.
    username: Mapped[str | None] = mapped_column(String(255))
    password: Mapped[str | None] = mapped_column(Text)
    recursive: Mapped[bool] = mapped_column(Boolean, default=True)
    # Categoría: `folders` (la de las carpetas, #178), `fixed` (`category_id`) o `none`. Con
    # `folders`, los ficheros de la raíz van a `category_id`.
    category_mode: Mapped[str] = mapped_column(String(16), default="folders")
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL")
    )
    use_filename: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    # Revisión en cola o en curso desde entonces (evita dos a la vez; caduca, ver
    # `services/sources/sync.py`).
    sync_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Última revisión terminada: cuándo, el error que la impidió y sus cifras.
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_stats: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SystemPromptVersion(Base):
    """Versión del prompt de sistema. La vigente es la más reciente del chatbot."""

    __tablename__ = "system_prompt_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id"), index=True)
    content: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AppSetting(Base):
    """Ajuste de la aplicación editable desde la administración (clave → valor JSON)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_by: Mapped[str] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConfigVersion(Base):
    """Versión guardada de un grupo de configuración (#165), sin los secretos. Se conservan
    las últimas `CONFIG_HISTORY_MAX` de cada grupo."""

    __tablename__ = "config_versions"
    __table_args__ = (Index("ix_config_versions_group_id", "group", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group: Mapped[str] = mapped_column(String(32))
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Message(Base):
    """Mensaje dentro de una conversación."""

    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_id_id", "conversation_id", "id"),)

    # Entero autoincremental: garantiza el orden de los mensajes.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Respuestas: documentos a los que se limitó la búsqueda (#58), como el evento `scope`:
    # {"documents": [{"id", "filename", "title"}], "source": "selector" | "detected"}.
    scope: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Respuestas: falló la búsqueda en la documentación (embeddings o índice, #95).
    retrieval_failed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    sources: Mapped[list["MessageSource"]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MessageSource.number",
        lazy="selectin",
    )


class MessageSource(Base):
    """Fragmento de documento usado para generar una respuesta."""

    __tablename__ = "message_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    # Si se elimina el documento se conserva la referencia (sin enlace).
    document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    # Número de la cita en la respuesta: [1], [2]…
    number: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(255))
    page: Mapped[int | None] = mapped_column(Integer)
    heading: Mapped[str | None] = mapped_column(Text)
    chunk_index: Mapped[int] = mapped_column(Integer)
    score: Mapped[float] = mapped_column(Float)
    snippet: Mapped[str] = mapped_column(Text)
    # True si el modelo la citó; False si solo se consultó (el modelo no citó nada).
    cited: Mapped[bool] = mapped_column(Boolean, default=True)

    message: Mapped[Message] = relationship(back_populates="sources")


class QuestionStatus(StrEnum):
    """Resultado de una pregunta en el registro del cuadro de mando."""

    OK = "ok"  # el modelo respondió
    ERROR = "error"  # el modelo falló o devolvió una respuesta vacía
    CANCELLED = "cancelled"  # la persona cerró la conexión antes de terminar


class AccessKind(StrEnum):
    """Cómo accedió quien preguntó (para las estadísticas; no identifica a nadie)."""

    LDAP = "ldap"
    ANONYMOUS = "anonymous"  # acceso anónimo con LDAP
    PRIVATE = "private"  # sesión privada sin LDAP
    SHARED = "shared"  # historial compartido sin LDAP
    WIDGET = "widget"  # widget incrustado en otra web (#31)


class QuestionLog(Base):
    """Registro de cada pregunta para el cuadro de mando (#51) y la auditoría (#50).

    Es independiente de las conversaciones: si se borra la conversación, la fila y sus
    textos se conservan (`conversation_id` pasa a nulo).
    """

    __tablename__ = "question_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    session_id: Mapped[str | None] = mapped_column(String(64))
    user_id: Mapped[str | None] = mapped_column(String(255), index=True)
    access_kind: Mapped[str] = mapped_column(String(16))
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    # Nulo si se borró el chatbot.
    chatbot_id: Mapped[int | None] = mapped_column(
        ForeignKey("chatbots.id", ondelete="SET NULL"), index=True
    )
    # El que tenía al preguntar.
    chatbot_title: Mapped[str | None] = mapped_column(String(100))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    # La respuesta dice que no tiene la información (frases configurables del cuadro de mando).
    no_info: Mapped[bool] = mapped_column(Boolean, default=False)
    # Desde que llega la pregunta hasta el primer fragmento y hasta el último (milisegundos).
    first_token_ms: Mapped[int | None] = mapped_column(Integer)
    response_ms: Mapped[int | None] = mapped_column(Integer)
    sources_retrieved: Mapped[int] = mapped_column(Integer, default=0)
    sources_cited: Mapped[int] = mapped_column(Integer, default=0)
    # Falló la búsqueda en la documentación (#95): distingue «no se pudo buscar» de «no había
    # nada relevante» (los dos con `sources_retrieved` a 0).
    retrieval_failed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Auditoría (#50): quién, desde dónde y con qué se respondió. La IP, el navegador y el
    # nombre se anonimizan pasado el plazo configurado.
    client_ip: Mapped[str | None] = mapped_column(String(45), index=True)
    user_agent: Mapped[str | None] = mapped_column(String(300))
    user_display_name: Mapped[str | None] = mapped_column(String(255))
    model: Mapped[str | None] = mapped_column(String(255))
    prompt_version_id: Mapped[int | None] = mapped_column(Integer)
    # Consulta con la que se buscó en los documentos (la pregunta reformulada).
    search_query: Mapped[str | None] = mapped_column(Text)
    # [{"document_id", "filename", "title", "page", "cited"}] de las fuentes mostradas.
    cited_documents: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    error_detail: Mapped[str | None] = mapped_column(Text)
    # Búsqueda limitada a unos documentos (#58): cuáles y por qué (`ScopeSource`).
    scope_document_ids: Mapped[list[str] | None] = mapped_column(JSON)
    scope_source: Mapped[str | None] = mapped_column(String(16))
    # Categorías elegidas en el chat (#85); sus documentos están en `scope_document_ids`.
    scope_category_ids: Mapped[list[int] | None] = mapped_column(JSON)
    # Tamaño del prompt (#73): estimado y el que contó el servidor (si lo devuelve), y lo que
    # se quitó para que cupiera en la ventana del modelo (ver `PromptTrim`).
    prompt_tokens_estimated: Mapped[int | None] = mapped_column(Integer)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    prompt_trim: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Caracteres por token con los que se estimó el prompt (#102); nulo: 3,5 (preguntas
    # anteriores a la calibración).
    prompt_chars_per_token: Mapped[float | None] = mapped_column(Float)
    # Caracteres del prompt y cuántos son dígitos o signos (#103): con ellos se puede comparar
    # la estimación con otros pesos (`diagnose tokens --pesos`). Si los hay, la estimación usó
    # la longitud ponderada; si son nulos (preguntas anteriores), los caracteres sin ponderar.
    prompt_chars: Mapped[int | None] = mapped_column(Integer)
    prompt_symbol_chars: Mapped[int | None] = mapped_column(Integer)
    # Tokens del prompt según el tokenizador del servidor antes de enviarlo (#104); nulo si
    # solo se estimó o el tokenizador falló. `prompt_tokens_estimated` es siempre la
    # estimación con `prompt_chars_per_token` (la calibración la compara con lo contado).
    prompt_tokens_tokenizer: Mapped[int | None] = mapped_column(Integer)


class AuditRunStatus(StrEnum):
    RUNNING = "running"
    OK = "ok"
    PARTIAL = "partial"  # terminó, pero el modelo no pudo revisar alguna pregunta
    FAILED = "failed"


class AuditRun(Base):
    """Ejecución del proceso de revisión de la auditoría (#50)."""

    __tablename__ = "audit_runs"
    # Como mucho una ejecución en curso (también entre procesos).
    __table_args__ = (
        Index(
            "uq_audit_runs_running",
            "status",
            unique=True,
            sqlite_where=text("status = 'running'"),
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # scheduled (programada), manual (administración) o cli (línea de comandos).
    trigger: Mapped[str] = mapped_column(String(16))
    triggered_by: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default=AuditRunStatus.RUNNING.value)
    # Preguntas revisadas: ids de `question_log` en (from_id, to_id].
    from_id: Mapped[int] = mapped_column(Integer, default=0)
    to_id: Mapped[int | None] = mapped_column(Integer)
    reviewed: Mapped[int] = mapped_column(Integer, default=0)
    reviewed_by_model: Mapped[int] = mapped_column(Integer, default=0)
    model_errors: Mapped[int] = mapped_column(Integer, default=0)
    alerts: Mapped[int] = mapped_column(Integer, default=0)
    anonymized: Mapped[int] = mapped_column(Integer, default=0)
    used_model: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str | None] = mapped_column(Text)
    notification_error: Mapped[str | None] = mapped_column(Text)


class AuditAlert(Base):
    """Posible problema detectado en una pregunta o respuesta."""

    __tablename__ = "audit_alerts"
    __table_args__ = (Index("ix_audit_alerts_status_id", "status", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("audit_runs.id", ondelete="CASCADE"), index=True)
    question_log_id: Mapped[int] = mapped_column(
        ForeignKey("question_log.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # malicious_user, inappropriate_response o sensitive_information.
    category: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(8))  # low, medium, high
    source: Mapped[str] = mapped_column(String(8))  # rule o model
    reason: Mapped[str] = mapped_column(Text)
    # Fragmento que lo motiva (los datos sensibles, enmascarados).
    excerpt: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="new")  # new, reviewed, dismissed
    reviewed_by: Mapped[str | None] = mapped_column(String(255))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
