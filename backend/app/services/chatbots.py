"""Chatbots de la aplicación y quién puede usar cada uno (#130)."""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.runtime_config import ChatbotOverrides
from app.db.models import (
    DEFAULT_CHATBOT_ID,
    Category,
    Chatbot,
    Conversation,
    Document,
    DocumentSource,
    SystemPromptVersion,
    utcnow,
)

MAX_SLUG_LENGTH = 50


class ChatbotNotFoundError(Exception):
    """No hay ningún chatbot con ese identificador."""


@dataclass(frozen=True, slots=True)
class Viewer:
    """Quien quiere usar un chatbot."""

    auth_mode: str
    is_admin: bool = False
    # Sin cuenta: acceso anónimo con LDAP, o cualquier persona sin LDAP.
    is_anonymous: bool = False
    # Marcas de los grupos de los chatbots a los que pertenece (ver `group_mark`).
    groups: frozenset[str] = frozenset()


def group_mark(dn: str) -> str:
    """Marca corta de un grupo del directorio, para la cookie de sesión.

    Identifica el grupo y no el chatbot: si un chatbot cambia de grupo, quien solo era miembro
    del anterior deja de poder usarlo.
    """
    return hashlib.sha256(dn.strip().lower().encode()).hexdigest()[:16]


def can_use(chatbot: Chatbot, viewer: Viewer) -> bool:
    """Si puede usar el chatbot. Ante una configuración contradictoria (p. ej. un grupo y
    acceso anónimo), no se permite.

    - Los desactivados, nadie. Los demás, los administradores.
    - Con LDAP: con cuenta, los que no tienen grupo o tienen uno al que pertenece; sin cuenta,
      los que permiten el acceso anónimo y no tienen grupo.
    - Sin LDAP no hay grupos que comprobar: solo los que no tienen.
    """
    if not chatbot.enabled:
        return False
    if viewer.is_admin:
        return True
    if chatbot.ldap_group_dn:
        return (
            viewer.auth_mode == "ldap"
            and not viewer.is_anonymous
            and group_mark(chatbot.ldap_group_dn) in viewer.groups
        )
    if viewer.auth_mode == "ldap" and viewer.is_anonymous:
        return chatbot.anonymous_allowed
    return True


async def usable_chatbots(session: AsyncSession, viewer: Viewer) -> list[Chatbot]:
    """Los chatbots que puede usar (en el orden de `all_chatbots`)."""
    return [chatbot for chatbot in await all_chatbots(session) if can_use(chatbot, viewer)]


async def all_chatbots(session: AsyncSession) -> list[Chatbot]:
    """Todos, primero el predeterminado y después por título."""
    chatbots = await session.scalars(select(Chatbot))
    return sorted(chatbots, key=lambda c: (c.id != DEFAULT_CHATBOT_ID, c.title.casefold(), c.id))


async def find_chatbot(session: AsyncSession, slug: str | None) -> Chatbot | None:
    """El chatbot con ese identificador o, sin indicarlo, el predeterminado."""
    if slug is None:
        return await session.get(Chatbot, DEFAULT_CHATBOT_ID)
    chatbot: Chatbot | None = await session.scalar(select(Chatbot).where(Chatbot.slug == slug))
    return chatbot


async def chatbot_id_for(session: AsyncSession, slug: str | None) -> int:
    """Id del chatbot con ese identificador, o el predeterminado si no se indica (para las
    herramientas de línea de comandos)."""
    if slug is None:
        return DEFAULT_CHATBOT_ID
    chatbot = await find_chatbot(session, slug)
    if chatbot is None:
        known = ", ".join(await session.scalars(select(Chatbot.slug).order_by(Chatbot.id)))
        raise ChatbotNotFoundError(f"No hay ningún chatbot «{slug}» (hay: {known})")
    return chatbot.id


async def chatbot_groups(session: AsyncSession) -> list[str]:
    """Grupos del directorio que dan acceso a algún chatbot (también a los desactivados, por
    si se activan durante la sesión)."""
    groups = await session.scalars(
        select(Chatbot.ldap_group_dn).where(Chatbot.ldap_group_dn.is_not(None)).distinct()
    )
    return unique_groups(group for group in groups if group)


def unique_groups(groups: Iterable[str]) -> list[str]:
    return list({group_mark(group): group.strip() for group in groups if group.strip()}.values())


async def anonymous_access_available(session: AsyncSession) -> bool:
    """Con LDAP, si hay algún chatbot que se pueda usar sin cuenta."""
    return bool(await usable_chatbots(session, Viewer("ldap", is_anonymous=True)))


# --- Administración ---

MAX_TITLE_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 1000
MAX_GROUP_LENGTH = 1000
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class ChatbotError(Exception):
    """Datos no válidos."""


class ChatbotConflictError(Exception):
    """El identificador ya existe o el chatbot no se puede borrar."""


@dataclass(frozen=True, slots=True)
class ChatbotUsage:
    documents: int
    conversations: int


def clean_slug(slug: str) -> str:
    if len(slug) > MAX_SLUG_LENGTH or not _SLUG.fullmatch(slug):
        raise ChatbotError(
            "El identificador solo puede tener letras minúsculas sin acentos, números y guiones "
            f"(como mucho {MAX_SLUG_LENGTH} caracteres)"
        )
    return slug


def clean_title(title: str) -> str:
    cleaned = " ".join(title.split())
    if not cleaned:
        raise ChatbotError("El título no puede estar vacío")
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ChatbotError(f"El título admite como mucho {MAX_TITLE_LENGTH} caracteres")
    return cleaned


def check_access(group: str | None, anonymous_allowed: bool) -> None:
    """Un chatbot de un grupo no puede permitir además el acceso anónimo."""
    if group and anonymous_allowed:
        raise ChatbotError(
            "Un chatbot no puede ser de un grupo y permitir el acceso anónimo: quita uno de los dos"
        )


async def create_chatbot(
    session: AsyncSession,
    slug: str,
    title: str,
    description: str,
    group: str | None,
    author: str,
) -> Chatbot:
    slug = clean_slug(slug)
    if await find_chatbot(session, slug) is not None:
        raise ChatbotConflictError(f"Ya existe un chatbot con el identificador «{slug}»")
    chatbot = Chatbot(
        slug=slug,
        title=clean_title(title),
        description=description.strip(),
        ldap_group_dn=(group or "").strip() or None,
        updated_by=author,
    )
    session.add(chatbot)
    try:
        await session.flush()
    except IntegrityError as exc:
        # Otra petición lo ha creado entre la comprobación y el alta.
        await session.rollback()
        raise ChatbotConflictError(f"Ya existe un chatbot con el identificador «{slug}»") from exc
    return chatbot


async def update_chatbot(
    session: AsyncSession, chatbot: Chatbot, changes: dict[str, Any], author: str
) -> None:
    """Cambia los campos indicados. El identificador no se puede cambiar: lo usan los enlaces y
    las webs que incluyen el widget."""
    if "title" in changes:
        chatbot.title = clean_title(changes["title"] or "")
    if "description" in changes:
        chatbot.description = (changes["description"] or "").strip()
    if changes.get("enabled") is not None:
        chatbot.enabled = changes["enabled"]
    if "ldap_group_dn" in changes:
        chatbot.ldap_group_dn = (changes["ldap_group_dn"] or "").strip() or None
    if "overrides" in changes:
        # Ajustes propios (#163), ya validados; sin ninguno, los globales.
        chatbot.overrides = ChatbotOverrides.model_validate(changes["overrides"] or {}).stored()
    check_access(chatbot.ldap_group_dn, chatbot.anonymous_allowed)
    chatbot.updated_by = author
    chatbot.updated_at = utcnow()
    await session.flush()


async def chatbot_usage(session: AsyncSession) -> dict[int, ChatbotUsage]:
    """Documentos y conversaciones de cada chatbot."""
    counts: dict[int, list[int]] = {}
    for position, column in enumerate((Document.chatbot_id, Conversation.chatbot_id)):
        rows = await session.execute(select(column, func.count()).group_by(column))
        for chatbot_id, count in rows.all():
            counts.setdefault(chatbot_id, [0, 0])[position] = int(count)
    return {chatbot_id: ChatbotUsage(*values) for chatbot_id, values in counts.items()}


async def delete_chatbot(session: AsyncSession, chatbot: Chatbot) -> None:
    """Borra un chatbot sin documentos ni conversaciones (con sus categorías y su prompt). El
    registro de preguntas se conserva."""
    if chatbot.id == DEFAULT_CHATBOT_ID:
        raise ChatbotConflictError("El chatbot predeterminado no se puede borrar")
    usage = (await chatbot_usage(session)).get(chatbot.id)
    if usage is not None:
        raise ChatbotConflictError(
            "Solo se puede borrar un chatbot sin documentos ni conversaciones: borra sus "
            "documentos o, si tiene conversaciones, desactívalo"
        )
    await session.execute(delete(DocumentSource).where(DocumentSource.chatbot_id == chatbot.id))
    await session.execute(delete(Category).where(Category.chatbot_id == chatbot.id))
    await session.execute(
        delete(SystemPromptVersion).where(SystemPromptVersion.chatbot_id == chatbot.id)
    )
    await session.delete(chatbot)
    try:
        await session.flush()
    except IntegrityError as exc:
        # Se le ha añadido un documento o una conversación mientras tanto.
        await session.rollback()
        raise ChatbotConflictError("El chatbot ya no está vacío") from exc
