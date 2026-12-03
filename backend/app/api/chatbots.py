"""Chatbots que puede usar quien hace la petición (#130).

Los endpoints del chat reciben el identificador (`slug`) del chatbot; sin él, el
predeterminado. Uno que no existe y uno al que no se tiene acceso dan el mismo 404.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from app.api.deps import DbSession, RuntimeConfigDep
from app.core.auth import CurrentUserDep, get_admin
from app.db.models import Chatbot
from app.services.chatbots import Viewer, can_use, find_chatbot, usable_chatbots

router = APIRouter(prefix="/chatbots", tags=["chatbots"])

MAX_SLUG_LENGTH = 50
ChatbotSlug = Annotated[str | None, Query(max_length=MAX_SLUG_LENGTH)]


def chatbot_not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Chatbot no encontrado")


def get_viewer(request: Request, user: CurrentUserDep, config: RuntimeConfigDep) -> Viewer:
    """Quién pregunta, para saber qué chatbots puede usar."""
    return Viewer(
        auth_mode=config.users.auth_mode,
        # Sin LDAP, la cuenta local es una sesión aparte de la del chat.
        is_admin=get_admin(request, config.users) is not None,
        is_anonymous=user.is_anonymous,
        groups=user.groups,
    )


ViewerDep = Annotated[Viewer, Depends(get_viewer)]


async def usable_chatbot(db: DbSession, viewer: Viewer, slug: str | None) -> Chatbot:
    """El chatbot pedido, si se puede usar; si no, 404."""
    chatbot = await find_chatbot(db, slug)
    if chatbot is None or not can_use(chatbot, viewer):
        raise chatbot_not_found()
    return chatbot


async def can_use_id(db: DbSession, viewer: Viewer, chatbot_id: int) -> bool:
    chatbot = await db.get(Chatbot, chatbot_id)
    return chatbot is not None and can_use(chatbot, viewer)


async def requested_chatbot(
    db: DbSession, viewer: ViewerDep, chatbot: ChatbotSlug = None
) -> Chatbot:
    return await usable_chatbot(db, viewer, chatbot)


# Chatbot del parámetro `chatbot` de la dirección.
ChatbotDep = Annotated[Chatbot, Depends(requested_chatbot)]


class ChatbotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    title: str
    description: str


@router.get("", response_model=list[ChatbotOut])
async def list_chatbots(db: DbSession, viewer: ViewerDep) -> list[Chatbot]:
    """Los chatbots que se pueden usar, para elegir uno."""
    return await usable_chatbots(db, viewer)
