"""Identidad del usuario actual y acceso de administración.

Dos modos (`CHATBOT_AUTH_MODE`):

- `none`: el chat es anónimo y todas las conversaciones pertenecen al usuario `anonymous`.
  La administración usa la cuenta local (`CHATBOT_ADMIN_USERNAME`/`CHATBOT_ADMIN_PASSWORD`).
  Si la administración activa las sesiones privadas, cada visitante recibe en su lugar una
  sesión anónima propia (`anon:<uuid>`), igual que el acceso anónimo con LDAP.
- `ldap`: cada usuario inicia sesión con su cuenta del directorio y solo ve sus
  conversaciones. Son administradores los miembros de `CHATBOT_LDAP_ADMIN_GROUP_DN`; la
  cuenta local sigue disponible como acceso de emergencia si está configurada. Si la
  administración lo permite, también se puede entrar de forma anónima: cada acceso recibe
  un id propio (`anon:<uuid>`), así que solo ve las conversaciones de esa sesión. Las
  conversaciones se conservan (auditoría) con ese id.

La identidad se guarda en la cookie de sesión firmada.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.deps import DbSession, RuntimeConfigDep
from app.core.runtime_config import RuntimeConfig, UsersConfig
from app.db.models import AccessKind
from app.services.access import anonymous_sessions_enabled, private_sessions_enabled

ANONYMOUS_USER_ID = "anonymous"
# Prefijo de los ids de las sesiones anónimas con LDAP (permite localizarlas en auditoría).
ANONYMOUS_SESSION_PREFIX = "anon:"
ANONYMOUS_DISPLAY_NAME = "Anónimo"
SESSION_ADMIN_KEY = "admin"
SESSION_USER_KEY = "user"
# Identificador de la sesión de navegador del chat (cuadro de mando, #51). Cambia al iniciar
# o cerrar sesión, al entrar de forma anónima y al terminar una sesión privada.
SESSION_CHAT_ID_KEY = "sid"


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """Usuario autenticado (o anónimo)."""

    id: str
    display_name: str
    is_admin: bool = False
    is_anonymous: bool = False
    # Miembro del grupo de auditores del directorio (#50).
    is_auditor: bool = False
    # Con LDAP, marcas de los grupos de los chatbots a los que pertenecía al entrar (#130).
    groups: frozenset[str] = frozenset()


ANONYMOUS_USER = CurrentUser(id=ANONYMOUS_USER_ID, display_name=ANONYMOUS_DISPLAY_NAME)


def new_anonymous_user() -> CurrentUser:
    """Identidad de un acceso anónimo con LDAP: nueva en cada acceso."""
    return CurrentUser(
        id=f"{ANONYMOUS_SESSION_PREFIX}{uuid.uuid4().hex}",
        display_name=ANONYMOUS_DISPLAY_NAME,
        is_anonymous=True,
    )


@dataclass(frozen=True, slots=True)
class AdminUser:
    """Persona con acceso a la administración: administrador, auditor o ambos."""

    username: str
    is_admin: bool = True
    is_auditor: bool = False


# Última actividad de la sesión (segundos desde la época), para cerrarla por inactividad.
SESSION_ACTIVITY_KEY = "activa"


class SessionExpiryMiddleware:
    """Cierra la sesión tras `max_age()` segundos sin actividad (#164).

    La duración se cambia en la administración sin reiniciar: la cookie de sesión dura el
    tope (`MAX_SESSION_SECONDS`) y aquí se vacía la sesión si la última petición fue hace más
    de lo configurado. Va dentro de `SessionMiddleware` (la sesión ya está leída)."""

    def __init__(self, app: ASGIApp, max_age: Callable[[], int]) -> None:
        self.app = app
        self.max_age = max_age

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        session = scope.get("session") if scope["type"] in ("http", "websocket") else None
        if session:
            now = time.time()
            last = session.get(SESSION_ACTIVITY_KEY)
            if isinstance(last, int | float) and now - last > self.max_age():
                session.clear()
            else:
                session[SESSION_ACTIVITY_KEY] = int(now)
        await self.app(scope, receive, send)


def session_user(request: Request) -> CurrentUser | None:
    """Usuario del directorio guardado en la sesión, si lo hay."""
    data: Any = request.session.get(SESSION_USER_KEY)
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        return None
    anonymous = data.get("anonymous") is True
    groups = data.get("groups")
    if anonymous != data["id"].startswith(ANONYMOUS_SESSION_PREFIX):
        return None  # sesión incoherente: no se confía en ella
    return CurrentUser(
        id=data["id"],
        display_name=str(data.get("name") or data["id"]),
        # Un acceso anónimo nunca administra.
        is_admin=data.get("admin") is True and not anonymous,
        is_anonymous=anonymous,
        is_auditor=data.get("auditor") is True and not anonymous,
        # Las sesiones anteriores a los grupos no los tienen: hay que volver a entrar.
        groups=frozenset(str(g) for g in groups)
        if isinstance(groups, list) and not anonymous
        else frozenset(),
    )


def store_session_user(request: Request, user: CurrentUser, keep_admin: bool = False) -> None:
    """Inicia la sesión de un usuario (se descarta cualquier sesión previa).

    Con `keep_admin`, se conserva la sesión de la cuenta local de administración: sin LDAP,
    el chat y la administración son sesiones independientes en la misma cookie.
    """
    admin = request.session.get(SESSION_ADMIN_KEY)
    request.session.clear()
    if keep_admin and isinstance(admin, str):
        request.session[SESSION_ADMIN_KEY] = admin
    request.session[SESSION_USER_KEY] = {
        "id": user.id,
        "name": user.display_name,
        "admin": user.is_admin,
        "auditor": user.is_auditor,
        "anonymous": user.is_anonymous,
        "groups": sorted(user.groups),
    }


def end_session_user(request: Request) -> None:
    """Cierra la sesión del chat. La de administración de la cuenta local se conserva."""
    request.session.pop(SESSION_USER_KEY, None)
    request.session.pop(SESSION_CHAT_ID_KEY, None)


def chat_session_id(request: Request) -> str:
    """Id de la sesión de navegador del chat; se crea la primera vez que se pregunta."""
    current = request.session.get(SESSION_CHAT_ID_KEY)
    if isinstance(current, str) and current:
        return current
    new_id = uuid.uuid4().hex
    request.session[SESSION_CHAT_ID_KEY] = new_id
    return new_id


def access_kind(auth_mode: str, user: CurrentUser) -> AccessKind:
    """Cómo ha accedido el usuario (para las estadísticas)."""
    if auth_mode == "ldap":
        return AccessKind.ANONYMOUS if user.is_anonymous else AccessKind.LDAP
    return AccessKind.PRIVATE if user.is_anonymous else AccessKind.SHARED


async def active_session_user(
    request: Request, config: RuntimeConfig, db: DbSession
) -> CurrentUser | None:
    """Usuario de la sesión si sigue siendo válida.

    Una sesión anónima deja de valer en cuanto la administración desactiva el acceso
    anónimo en todos los chatbots (con LDAP) o las sesiones privadas (sin LDAP); se
    comprueba en cada petición y se descarta. Sin LDAP solo se admiten sesiones anónimas.
    """
    user = session_user(request)
    if user is None:
        return None
    auth_mode = config.users.auth_mode
    if auth_mode == "none" and not user.is_anonymous:
        return None  # p. ej. una sesión LDAP anterior a cambiar de modo
    if user.is_anonymous and not await anonymous_sessions_enabled(db, auth_mode):
        end_session_user(request)
        return None
    return user


async def get_current_user(
    request: Request, config: RuntimeConfigDep, db: DbSession
) -> CurrentUser:
    """Usuario de la petición.

    - LDAP: el de la sesión (del directorio o anónimo).
    - Sin LDAP: el historial compartido `anonymous` o, con las sesiones privadas activadas,
      la sesión privada del visitante.
    """
    auth_mode = config.users.auth_mode
    if auth_mode == "none" and not await private_sessions_enabled(db):
        return ANONYMOUS_USER
    user = await active_session_user(request, config, db)
    if user is None:
        message = "Se requiere iniciar sesión" if auth_mode == "ldap" else "Sesión caducada"
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, message)
    return user


def get_staff(request: Request, users: UsersConfig) -> AdminUser | None:
    """Quién tiene acceso a la administración y con qué roles.

    Sin grupo de auditores, los administradores también auditan. Con él, solo audita quien
    pertenece al grupo (la cuenta local de administración, no).
    """
    auditor_group = users.auth_mode == "ldap" and bool(users.ldap_auditor_group_dn)
    username = request.session.get(SESSION_ADMIN_KEY)
    if isinstance(username, str):
        return AdminUser(username=username, is_admin=True, is_auditor=not auditor_group)
    user = session_user(request)
    if user is None or user.is_anonymous:
        return None
    is_auditor = user.is_auditor if auditor_group else user.is_admin
    if not (user.is_admin or is_auditor):
        return None
    return AdminUser(username=user.id, is_admin=user.is_admin, is_auditor=is_auditor)


def get_admin(request: Request, users: UsersConfig) -> AdminUser | None:
    """Administrador de la sesión actual: cuenta local o usuario del grupo de administración."""
    staff = get_staff(request, users)
    return staff if staff is not None and staff.is_admin else None


def require_admin(request: Request, config: RuntimeConfigDep) -> AdminUser:
    """Exige una sesión de administración válida."""
    admin = get_admin(request, config.users)
    if admin is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Se requiere iniciar sesión")
    return admin


def require_auditor(request: Request, config: RuntimeConfigDep) -> AdminUser:
    """Exige acceso a la auditoría (grupo de auditores o, sin él, administración)."""
    staff = get_staff(request, config.users)
    if staff is None or not staff.is_auditor:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Se requiere acceso a la auditoría")
    return staff


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
AdminDep = Annotated[AdminUser, Depends(require_admin)]
AuditorAccessDep = Annotated[AdminUser, Depends(require_auditor)]
