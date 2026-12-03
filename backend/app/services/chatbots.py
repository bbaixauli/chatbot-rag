"""Chatbots de la aplicación y quién puede usar cada uno (#130)."""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DEFAULT_CHATBOT_ID, Chatbot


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
    """Los chatbots que puede usar: primero el predeterminado y después por título."""
    chatbots = await session.scalars(select(Chatbot))
    return sorted(
        (chatbot for chatbot in chatbots if can_use(chatbot, viewer)),
        key=lambda c: (c.id != DEFAULT_CHATBOT_ID, c.title.casefold(), c.id),
    )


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
