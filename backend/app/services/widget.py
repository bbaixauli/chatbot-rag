"""Widget de chat para incrustar en otras webs (#31).

El widget es un script (`/widget/chatbot.js`) que se incluye en una web de la organización.
Se usa desde otro origen, así que no puede apoyarse en la cookie de sesión (`SameSite=strict`
y, además, los navegadores bloquean las cookies de terceros):

- Cada visitante recibe un **token firmado** (`POST /api/v1/widget/session`) con una identidad
  anónima propia (`anon:<uuid>`), ligado al origen que lo pidió. Lo envía en `Authorization`.
- Solo se atiende a los **orígenes permitidos** (lista obligatoria); el CORS se limita a las
  rutas del widget (ver `app.api.widget`).
- El widget solo funciona si está activado **y** valen las sesiones anónimas: acceso anónimo
  con LDAP (#30) o sesiones privadas sin LDAP (#33). Se comprueba en cada petición: al
  desactivarlo, los tokens emitidos dejan de valer.
- Los enlaces de las fuentes llevan una **firma con caducidad**: se abren en una pestaña del
  origen del chatbot, sin la sesión del chat.
"""

import base64
import uuid
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ANONYMOUS_SESSION_PREFIX
from app.db.models import DEFAULT_CHATBOT_ID, Chatbot, utcnow
from app.services.access import AccessConfig
from app.services.appearance import Logo

# Duración de un token del widget: una visita larga a la web anfitriona. Al caducar, el
# widget pide otro y empieza una conversación nueva.
TOKEN_MAX_AGE_SECONDS = 8 * 3600
# Duración de los enlaces firmados de las fuentes (se generan con cada respuesta).
DOCUMENT_LINK_MAX_AGE_SECONDS = 24 * 3600

MAX_ORIGINS = 50
TITLE_MAX_LENGTH = 80
BUTTON_LABEL_MAX_LENGTH = 80
DEFAULT_TITLE = "Asistente"
DEFAULT_BUTTON_LABEL = "Abrir el chat"

Position = Literal["right", "left"]
POSITIONS: tuple[Position, ...] = ("right", "left")

_SESSION_SALT = "chatbot-widget-session"
_DOCUMENT_SALT = "chatbot-widget-document"


class WidgetError(ValueError):
    """Valor de configuración del widget no válido."""


@dataclass(frozen=True, slots=True)
class WidgetConfig:
    """Configuración del widget (desactivado y sin orígenes por defecto)."""

    enabled: bool = False
    allowed_origins: tuple[str, ...] = ()
    title: str = DEFAULT_TITLE
    button_label: str = DEFAULT_BUTTON_LABEL
    position: Position = "right"

    def allows(self, origin: str | None) -> bool:
        """Si el origen está en la lista (comparado ya normalizado)."""
        if not origin:
            return False
        try:
            return normalize_origin(origin) in self.allowed_origins
        except WidgetError:
            return False


@dataclass(frozen=True, slots=True)
class Availability:
    """Si el widget se puede usar y, si no, por qué (para la administración)."""

    available: bool
    reason: str | None = None


def chatbot_availability(
    chatbot: Chatbot, widget: WidgetConfig, access: AccessConfig, auth_mode: str
) -> Availability:
    """Como `availability`, si además el chatbot está activado y no es de un grupo (#130)."""
    if not chatbot.enabled:
        return Availability(False, "El chatbot está desactivado")
    if chatbot.ldap_group_dn:
        return Availability(False, "El chatbot es solo para un grupo de usuarios")
    return availability(widget, access, auth_mode)


def availability(widget: WidgetConfig, access: AccessConfig, auth_mode: str) -> Availability:
    """El widget funciona si está activado, tiene orígenes y valen las sesiones anónimas."""
    if not access.anonymous_sessions_enabled(auth_mode):
        reason = (
            "El acceso anónimo no está permitido"
            if auth_mode == "ldap"
            else "Las sesiones privadas no están activadas"
        )
        return Availability(False, reason)
    if not widget.enabled:
        return Availability(False, "El widget no está activado")
    if not widget.allowed_origins:
        return Availability(False, "No hay ningún origen permitido")
    return Availability(True)


def normalize_origin(value: str) -> str:
    """`https://Web.Org:443/` → `https://web.org`. Solo esquema, servidor y puerto."""
    text = value.strip()
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise WidgetError(f"Origen no válido: {text}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise WidgetError(f"El origen debe empezar por http:// o https://: {text}")
    if parts.username or parts.password:
        raise WidgetError(f"El origen no puede llevar usuario ni contraseña: {text}")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise WidgetError(f"El origen no puede llevar ruta: {text} (p. ej. https://www.org.es)")
    host = parts.hostname.lower()
    if ":" in host:  # IPv6
        host = f"[{host}]"
    default_port = 443 if parts.scheme == "https" else 80
    suffix = f":{port}" if port is not None and port != default_port else ""
    return f"{parts.scheme}://{host}{suffix}"


def _text(value: Any, label: str, max_length: int, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise WidgetError(f"{label}: debe ser un texto")
    text = " ".join(value.split())
    if len(text) > max_length:
        raise WidgetError(f"{label}: como mucho {max_length} caracteres")
    return text or default


def validate(raw: dict[str, Any]) -> WidgetConfig:
    """Valida y normaliza la configuración (orígenes sin repetir, en el orden dado)."""
    origins_raw = raw.get("allowed_origins") or []
    if not isinstance(origins_raw, list | tuple):
        raise WidgetError("Los orígenes permitidos deben ser una lista")
    origins: list[str] = []
    for item in origins_raw:
        if not isinstance(item, str):
            raise WidgetError("Los orígenes permitidos deben ser textos")
        if not item.strip():
            continue
        origin = normalize_origin(item)
        if origin not in origins:
            origins.append(origin)
    if len(origins) > MAX_ORIGINS:
        raise WidgetError(f"Como mucho {MAX_ORIGINS} orígenes permitidos")
    position = raw.get("position") or "right"
    if position not in POSITIONS:
        raise WidgetError("Posición no admitida")
    return WidgetConfig(
        enabled=raw.get("enabled") is True,
        allowed_origins=tuple(origins),
        title=_text(raw.get("title"), "Título", TITLE_MAX_LENGTH, DEFAULT_TITLE),
        button_label=_text(
            raw.get("button_label"),
            "Texto del botón",
            BUTTON_LABEL_MAX_LENGTH,
            DEFAULT_BUTTON_LABEL,
        ),
        position=position,
    )


def _to_json(config: WidgetConfig) -> dict[str, Any]:
    return {
        "enabled": config.enabled,
        "allowed_origins": list(config.allowed_origins),
        "title": config.title,
        "button_label": config.button_label,
        "position": config.position,
    }


class WidgetRepository:
    """Configuración e icono del widget de un chatbot."""

    def __init__(self, session: AsyncSession, chatbot_id: int) -> None:
        self._session = session
        self._chatbot_id = chatbot_id

    async def get(self) -> WidgetConfig:
        chatbot = await self._session.get(Chatbot, self._chatbot_id)
        if chatbot is None or chatbot.widget is None:
            return WidgetConfig()
        try:
            return validate(chatbot.widget)
        except WidgetError:
            # Un valor guardado que ya no es válido deja el widget desactivado.
            return WidgetConfig()

    async def save(self, config: WidgetConfig, author: str) -> WidgetConfig:
        chatbot = await self._session.get_one(Chatbot, self._chatbot_id)
        chatbot.widget = _to_json(config)
        await self._touch(chatbot, author)
        return config

    async def get_icon(self) -> Logo | None:
        chatbot = await self._session.get(Chatbot, self._chatbot_id)
        if chatbot is None or chatbot.widget_icon is None:
            return None
        value = chatbot.widget_icon
        return Logo(content_type=value["content_type"], data=base64.b64decode(value["data"]))

    async def save_icon(self, icon: Logo, author: str) -> Logo:
        chatbot = await self._session.get_one(Chatbot, self._chatbot_id)
        chatbot.widget_icon = {
            "content_type": icon.content_type,
            "data": base64.b64encode(icon.data).decode(),
        }
        await self._touch(chatbot, author)
        return icon

    async def delete_icon(self) -> bool:
        chatbot = await self._session.get(Chatbot, self._chatbot_id)
        if chatbot is None or chatbot.widget_icon is None:
            return False
        chatbot.widget_icon = None
        await self._session.flush()
        return True

    async def _touch(self, chatbot: Chatbot, author: str) -> None:
        chatbot.updated_by = author
        chatbot.updated_at = utcnow()
        await self._session.flush()


# --- Tokens y enlaces firmados ---


@dataclass(frozen=True, slots=True)
class WidgetIdentity:
    """Visitante del widget: identidad anónima, sesión (cuadro de mando) y origen."""

    user_id: str
    session_id: str
    origin: str = ""
    chatbot_id: int = DEFAULT_CHATBOT_ID


class InvalidTokenError(Exception):
    """Token del widget ausente, manipulado, caducado o de otro origen."""


class WidgetSigner:
    """Firma los tokens del widget y los enlaces de las fuentes con `session_secret`."""

    def __init__(self, secret: str) -> None:
        self._sessions = URLSafeTimedSerializer(secret, salt=_SESSION_SALT)
        self._documents = URLSafeTimedSerializer(secret, salt=_DOCUMENT_SALT)

    def new_session(self, origin: str, chatbot_id: int) -> tuple[str, WidgetIdentity]:
        """Identidad nueva para el chatbot y el origen (ya normalizado), y su token."""
        identity = WidgetIdentity(
            user_id=f"{ANONYMOUS_SESSION_PREFIX}{uuid.uuid4().hex}",
            session_id=uuid.uuid4().hex,
            origin=origin,
            chatbot_id=chatbot_id,
        )
        token = self._sessions.dumps(
            {
                "u": identity.user_id,
                "s": identity.session_id,
                "o": identity.origin,
                "c": identity.chatbot_id,
            }
        )
        return token, identity

    def verify_session(
        self, token: str, origin: str, chatbot_id: int, max_age: int = TOKEN_MAX_AGE_SECONDS
    ) -> WidgetIdentity:
        """Comprueba firma, caducidad y que se use en el chatbot y desde el origen para los
        que se emitió."""
        try:
            data = self._sessions.loads(token, max_age=max_age)
        except BadSignature as exc:  # incluye SignatureExpired
            raise InvalidTokenError("Token no válido o caducado") from exc
        if not isinstance(data, dict):
            raise InvalidTokenError("Token no válido")
        user_id, session_id, token_origin = data.get("u"), data.get("s"), data.get("o")
        # Los emitidos antes de haber varios chatbots son del predeterminado.
        token_chatbot = data.get("c", DEFAULT_CHATBOT_ID)
        if not (
            isinstance(user_id, str)
            and user_id.startswith(ANONYMOUS_SESSION_PREFIX)
            and isinstance(session_id, str)
            and isinstance(token_origin, str)
        ):
            raise InvalidTokenError("Token no válido")
        if token_origin != origin:
            raise InvalidTokenError("El token es de otro origen")
        if token_chatbot != chatbot_id:
            raise InvalidTokenError("El token es de otro chatbot")
        return WidgetIdentity(user_id, session_id, token_origin, chatbot_id)

    def sign_document(self, document_id: str) -> str:
        return self._documents.dumps(document_id)

    def verify_document(
        self, signature: str, document_id: str, max_age: int = DOCUMENT_LINK_MAX_AGE_SECONDS
    ) -> bool:
        try:
            return bool(self._documents.loads(signature, max_age=max_age) == document_id)
        except BadSignature:
            return False
