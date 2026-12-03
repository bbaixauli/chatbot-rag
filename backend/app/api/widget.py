"""Widget de chat para otras webs (#31): API pública (con token) y su administración.

Ver `app.services.widget` (diseño) y `app.core.widget_cors` (CORS de estas rutas).
"""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.api.appearance import LOGO_CSP
from app.api.chat import LLMDep
from app.api.deps import DbSession, RuntimeConfigDep, SettingsDep
from app.api.documents import DocumentsDep, document_file_response
from app.core.auth import ANONYMOUS_DISPLAY_NAME, AdminDep
from app.core.rate_limit import ChatRateLimit, client_key, rate_limit
from app.db.models import DEFAULT_CHATBOT_ID, AccessKind
from app.services.access import AccessRepository
from app.services.appearance import (
    DEFAULT_COLORS,
    LOGO_MAX_BYTES,
    SANS_FONTS,
    AppearanceError,
    AppearanceRepository,
    validate_logo,
)
from app.services.chat import ChatService, ConversationNotFoundError, Requester
from app.services.chat_config import ChatConfigRepository
from app.services.widget import (
    TOKEN_MAX_AGE_SECONDS,
    InvalidTokenError,
    WidgetConfig,
    WidgetError,
    WidgetIdentity,
    WidgetRepository,
    WidgetSigner,
    availability,
    normalize_origin,
    validate,
)

logger = logging.getLogger(__name__)

public_router = APIRouter(prefix="/widget", tags=["widget"])
router = APIRouter(prefix="/admin/widget", tags=["widget"])

WIDGET_PREFIX = "/api/v1/widget"
ICON_PATH = f"{WIDGET_PREFIX}/icon"
UNAVAILABLE = "El chat no está disponible en esta web"
# «Origen» de los tokens pedidos desde el propio chatbot (vista previa de la administración).
SAME_ORIGIN = "same-origin"

# Colores de la apariencia que usa el widget (el resto no le hacen falta).
WIDGET_COLORS = (
    "marca",
    "marca-oscuro",
    "sobre-marca",
    "marca-suave",
    "enlace",
    "texto",
    "texto-secundario",
    "borde-control",
    "borde",
    "fondo",
    "fondo-alt",
    "foco",
    "error",
    "error-suave",
    "aviso",
    "aviso-suave",
)

WidgetSessionRateLimit = Annotated[
    None, Depends(rate_limit("widget-session", lambda c: c.limits.chat_per_minute))
]


def get_signer(request: Request) -> WidgetSigner:
    signer: WidgetSigner = request.app.state.widget_signer
    return signer


SignerDep = Annotated[WidgetSigner, Depends(get_signer)]


async def _usable(db: DbSession, config: RuntimeConfigDep) -> WidgetConfig:
    """Configuración del widget si se puede usar (activado y con acceso anónimo); si no, 403."""
    widget = await WidgetRepository(db, DEFAULT_CHATBOT_ID).get()
    access = await AccessRepository(db).get()
    if not availability(widget, access, config.users.auth_mode).available:
        raise HTTPException(status.HTTP_403_FORBIDDEN, UNAVAILABLE)
    return widget


async def widget_origin(request: Request, widget: Annotated[WidgetConfig, Depends(_usable)]) -> str:
    """Origen de la web anfitriona, si el widget se puede usar desde él.

    Desde el propio chatbot (la vista previa de la administración) se admite sin estar en
    la lista. Se reconoce por `Sec-Fetch-Site`, que pone el navegador y una web ajena no
    puede falsear (detrás del proxy, `Host` no basta: puede llegar sin el puerto).
    """
    if request.headers.get("sec-fetch-site") == "same-origin":
        return SAME_ORIGIN
    origin = request.headers.get("origin")
    if not widget.allows(origin):
        raise HTTPException(status.HTTP_403_FORBIDDEN, UNAVAILABLE)
    return normalize_origin(origin or "")


OriginDep = Annotated[str, Depends(widget_origin)]


async def widget_identity(request: Request, origin: OriginDep, signer: SignerDep) -> WidgetIdentity:
    """Visitante del token `Authorization: Bearer …`, emitido para este origen."""
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta el token del widget")
    try:
        return signer.verify_session(token.strip(), origin)
    except InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sesión caducada") from exc


IdentityDep = Annotated[WidgetIdentity, Depends(widget_identity)]


async def _icon_url(repo: WidgetRepository) -> str | None:
    icon = await repo.get_icon()
    return f"{ICON_PATH}?v={icon.version}" if icon else None


# --- Público ---


class WidgetPublicOut(BaseModel):
    """Lo que necesita el widget para pintarse. Las URL son relativas al chatbot."""

    title: str
    button_label: str
    position: Literal["right", "left"]
    icon_url: str | None
    app_name: str
    ai_notice: str
    welcome_message: str | None
    suggested_questions: list[str]
    colors: dict[str, str]
    font_sans: str
    max_message_length: int


class WidgetSessionOut(BaseModel):
    token: str
    expires_in: int


class WidgetChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1)


@public_router.get("/config", response_model=WidgetPublicOut)
async def get_widget_config(
    _: OriginDep, db: DbSession, config: RuntimeConfigDep
) -> WidgetPublicOut:
    repo = WidgetRepository(db, DEFAULT_CHATBOT_ID)
    widget = await repo.get()
    appearance = await AppearanceRepository(db).get()
    chat = await ChatConfigRepository(db, DEFAULT_CHATBOT_ID).get()
    return WidgetPublicOut(
        title=widget.title,
        button_label=widget.button_label,
        position=widget.position,
        icon_url=await _icon_url(repo),
        app_name=appearance.app_name,
        ai_notice=appearance.ai_notice,
        welcome_message=chat.welcome_message,
        suggested_questions=chat.suggested_questions,
        colors={name: appearance.colors.get(name, DEFAULT_COLORS[name]) for name in WIDGET_COLORS},
        font_sans=SANS_FONTS[appearance.font_sans],
        max_message_length=config.chat.max_message_length,
    )


@public_router.post("/session", response_model=WidgetSessionOut)
async def new_widget_session(
    origin: OriginDep, signer: SignerDep, _: WidgetSessionRateLimit
) -> WidgetSessionOut:
    """Identidad anónima nueva: no ve las conversaciones de ninguna otra sesión."""
    token, identity = signer.new_session(origin)
    logger.info("Sesión del widget", extra={"user_id": identity.user_id, "origin": origin})
    return WidgetSessionOut(token=token, expires_in=TOKEN_MAX_AGE_SECONDS)


@public_router.post(
    "/chat",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def widget_chat(
    body: WidgetChatRequest,
    request: Request,
    identity: IdentityDep,
    signer: SignerDep,
    settings: SettingsDep,
    config: RuntimeConfigDep,
    llm: LLMDep,
    _: ChatRateLimit,
) -> StreamingResponse:
    """Como `POST /chat` (mismos eventos SSE), sin limitar la búsqueda desde el widget. Las
    fuentes llevan `file_url`, un enlace firmado al original."""
    text = body.message.strip()
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "El mensaje está vacío")
    if len(text) > config.chat.max_message_length:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "El mensaje es demasiado largo")

    def file_link(document_id: str) -> str:
        return f"{WIDGET_PREFIX}/documents/{document_id}/file?t={signer.sign_document(document_id)}"

    service = ChatService(
        request.app.state.sessionmaker,
        llm,
        settings,
        config,
        request.app.state.retriever,
        request.app.state.token_calibration,
        request.app.state.tokenizer,
        file_link=file_link,
    )
    try:
        prepared = await service.prepare(
            identity.user_id,
            body.conversation_id,
            text,
            chatbot_id=DEFAULT_CHATBOT_ID,
            session_id=identity.session_id,
            access_kind=AccessKind.WIDGET,
            requester=Requester(
                ip=client_key(request),
                user_agent=(request.headers.get("user-agent") or "")[:300] or None,
                display_name=ANONYMOUS_DISPLAY_NAME,
            ),
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversación no encontrada") from exc

    return StreamingResponse(
        service.stream(prepared),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@public_router.get("/icon", response_class=Response)
async def get_widget_icon(db: DbSession) -> Response:
    icon = await WidgetRepository(db, DEFAULT_CHATBOT_ID).get_icon()
    if icon is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No hay icono configurado")
    return Response(
        icon.data,
        media_type=icon.content_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "Content-Security-Policy": LOGO_CSP,
            "X-Content-Type-Options": "nosniff",
            # Se muestra con <img> en otra web.
            "Cross-Origin-Resource-Policy": "cross-origin",
        },
    )


@public_router.get("/documents/{document_id}/file", response_class=FileResponse)
async def view_widget_document(
    document_id: str,
    service: DocumentsDep,
    signer: SignerDep,
    _: Annotated[WidgetConfig, Depends(_usable)],
    t: Annotated[str, Query(max_length=500)] = "",
) -> FileResponse:
    """Original de una fuente citada en el widget. Se abre en una pestaña nueva (sin el
    origen de la web anfitriona ni sesión): lo autoriza la firma del enlace."""
    if not signer.verify_document(t, document_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "El enlace no es válido o ha caducado")
    return await document_file_response(service, document_id)


# --- Administración ---


class WidgetIn(BaseModel):
    enabled: bool = False
    allowed_origins: list[str] = Field(default_factory=list)
    title: str | None = None
    button_label: str | None = None
    position: Literal["right", "left"] = "right"


class WidgetAdminOut(BaseModel):
    enabled: bool
    allowed_origins: list[str]
    title: str
    button_label: str
    position: Literal["right", "left"]
    icon_url: str | None
    # Si el widget funciona ahora mismo y, si no, por qué.
    available: bool
    unavailable_reason: str | None


async def _admin_out(db: DbSession, config: RuntimeConfigDep) -> WidgetAdminOut:
    repo = WidgetRepository(db, DEFAULT_CHATBOT_ID)
    widget = await repo.get()
    state = availability(widget, await AccessRepository(db).get(), config.users.auth_mode)
    return WidgetAdminOut(
        enabled=widget.enabled,
        allowed_origins=list(widget.allowed_origins),
        title=widget.title,
        button_label=widget.button_label,
        position=widget.position,
        icon_url=await _icon_url(repo),
        available=state.available,
        unavailable_reason=state.reason,
    )


@router.get("", response_model=WidgetAdminOut)
async def get_widget(_: AdminDep, db: DbSession, config: RuntimeConfigDep) -> WidgetAdminOut:
    return await _admin_out(db, config)


@router.put("", response_model=WidgetAdminOut)
async def update_widget(
    body: WidgetIn, admin: AdminDep, db: DbSession, config: RuntimeConfigDep
) -> WidgetAdminOut:
    try:
        widget = validate(body.model_dump())
    except WidgetError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if widget.enabled and not widget.allowed_origins:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Indica al menos un origen permitido para activar el widget",
        )
    await WidgetRepository(db, DEFAULT_CHATBOT_ID).save(widget, admin.username)
    await db.commit()
    logger.info(
        "Widget %s",
        "activado" if widget.enabled else "desactivado",
        extra={"user_id": admin.username, "origins": len(widget.allowed_origins)},
    )
    return await _admin_out(db, config)


@router.put("/icon", response_model=WidgetAdminOut)
async def upload_widget_icon(
    file: UploadFile, admin: AdminDep, db: DbSession, config: RuntimeConfigDep
) -> WidgetAdminOut:
    data = await file.read(LOGO_MAX_BYTES + 1)
    await file.close()
    try:
        icon = validate_logo(file.content_type or "", data)
    except AppearanceError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc).replace("El logo", "El icono")
        ) from exc
    await WidgetRepository(db, DEFAULT_CHATBOT_ID).save_icon(icon, admin.username)
    await db.commit()
    return await _admin_out(db, config)


@router.delete("/icon", response_model=WidgetAdminOut)
async def delete_widget_icon(
    _: AdminDep, db: DbSession, config: RuntimeConfigDep
) -> WidgetAdminOut:
    """Vuelve al icono por defecto (el del propio widget)."""
    await WidgetRepository(db, DEFAULT_CHATBOT_ID).delete_icon()
    await db.commit()
    return await _admin_out(db, config)
