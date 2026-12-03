"""Chatbots de la aplicación (#130)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DEFAULT_CHATBOT_ID, Chatbot


class ChatbotNotFoundError(Exception):
    """No hay ningún chatbot con ese identificador."""


async def chatbot_id_for(session: AsyncSession, slug: str | None) -> int:
    """Id del chatbot con ese identificador, o el predeterminado si no se indica (para las
    herramientas de línea de comandos)."""
    if slug is None:
        return DEFAULT_CHATBOT_ID
    chatbot_id = await session.scalar(select(Chatbot.id).where(Chatbot.slug == slug))
    if chatbot_id is None:
        known = ", ".join(await session.scalars(select(Chatbot.slug).order_by(Chatbot.id)))
        raise ChatbotNotFoundError(f"No hay ningún chatbot «{slug}» (hay: {known})")
    return chatbot_id
