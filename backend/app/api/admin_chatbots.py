"""Administración de los chatbots (#130) y chatbot de los demás endpoints de administración."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.chatbots import ChatbotSlug, chatbot_not_found
from app.api.deps import DbSession
from app.core.auth import AdminDep
from app.core.runtime_config import ChatbotOverrides
from app.db.models import DEFAULT_CHATBOT_ID, Chatbot
from app.services.chatbots import (
    MAX_DESCRIPTION_LENGTH,
    MAX_GROUP_LENGTH,
    ChatbotConflictError,
    ChatbotError,
    ChatbotUsage,
    all_chatbots,
    chatbot_usage,
    create_chatbot,
    delete_chatbot,
    find_chatbot,
    update_chatbot,
)

router = APIRouter(prefix="/admin/chatbots", tags=["admin"])
logger = logging.getLogger(__name__)


async def admin_chatbot(_: AdminDep, db: DbSession, chatbot: ChatbotSlug = None) -> Chatbot:
    """Chatbot del parámetro `chatbot` (sin él, el predeterminado), activado o no."""
    found = await find_chatbot(db, chatbot)
    if found is None:
        raise chatbot_not_found()
    return found


async def admin_chatbot_filter(
    _: AdminDep, db: DbSession, chatbot: ChatbotSlug = None
) -> int | None:
    """Id del chatbot del parámetro `chatbot`; sin él, nulo: todos."""
    return None if chatbot is None else (await admin_chatbot(_, db, chatbot)).id


AdminChatbotDep = Annotated[Chatbot, Depends(admin_chatbot)]
AdminChatbotFilterDep = Annotated[int | None, Depends(admin_chatbot_filter)]


class AdminChatbotOut(BaseModel):
    id: int
    slug: str
    title: str
    description: str
    enabled: bool
    is_default: bool
    anonymous_allowed: bool
    ldap_group_dn: str | None
    documents: int
    conversations: int
    # Ajustes propios de búsqueda y del modelo (#163); los que no están se heredan.
    overrides: dict[str, Any]


class ChatbotIn(BaseModel):
    slug: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)
    ldap_group_dn: str | None = Field(default=None, max_length=MAX_GROUP_LENGTH)


class ChatbotUpdate(BaseModel):
    """Solo se cambia lo que se indica (`ldap_group_dn` nulo: sin grupo)."""

    title: str | None = None
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)
    enabled: bool | None = None
    ldap_group_dn: str | None = Field(default=None, max_length=MAX_GROUP_LENGTH)
    # Sustituye todos los ajustes propios (#163): `{}` o `null` vuelven a los globales.
    overrides: ChatbotOverrides | None = None


def _out(chatbot: Chatbot, usage: dict[int, ChatbotUsage]) -> AdminChatbotOut:
    used = usage.get(chatbot.id, ChatbotUsage(0, 0))
    return AdminChatbotOut(
        id=chatbot.id,
        slug=chatbot.slug,
        title=chatbot.title,
        description=chatbot.description,
        enabled=chatbot.enabled,
        is_default=chatbot.id == DEFAULT_CHATBOT_ID,
        anonymous_allowed=chatbot.anonymous_allowed,
        ldap_group_dn=chatbot.ldap_group_dn,
        documents=used.documents,
        conversations=used.conversations,
        overrides=ChatbotOverrides.from_stored(chatbot.overrides).stored() or {},
    )


def _invalid(exc: ChatbotError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


def _conflict(exc: ChatbotConflictError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(exc))


async def _get_or_404(db: DbSession, slug: str) -> Chatbot:
    chatbot = await find_chatbot(db, slug)
    if chatbot is None:
        raise chatbot_not_found()
    return chatbot


@router.get("", response_model=list[AdminChatbotOut])
async def list_chatbots(_: AdminDep, db: DbSession) -> list[AdminChatbotOut]:
    """Todos, primero el predeterminado y después por título."""
    usage = await chatbot_usage(db)
    return [_out(chatbot, usage) for chatbot in await all_chatbots(db)]


@router.post("", response_model=AdminChatbotOut, status_code=status.HTTP_201_CREATED)
async def add_chatbot(body: ChatbotIn, admin: AdminDep, db: DbSession) -> AdminChatbotOut:
    """Crea un chatbot vacío (sin documentos y con el prompt por defecto)."""
    try:
        chatbot = await create_chatbot(
            db, body.slug, body.title, body.description, body.ldap_group_dn, admin.username
        )
    except ChatbotError as exc:
        raise _invalid(exc) from exc
    except ChatbotConflictError as exc:
        raise _conflict(exc) from exc
    await db.commit()
    logger.info("Chatbot creado: %s", chatbot.slug, extra={"user_id": admin.username})
    return _out(chatbot, {})


@router.patch("/{slug}", response_model=AdminChatbotOut)
async def change_chatbot(
    slug: str, body: ChatbotUpdate, admin: AdminDep, db: DbSession
) -> AdminChatbotOut:
    chatbot = await _get_or_404(db, slug)
    changes = body.model_dump(include=body.model_fields_set)
    try:
        await update_chatbot(db, chatbot, changes, admin.username)
    except ChatbotError as exc:
        raise _invalid(exc) from exc
    await db.commit()
    logger.info(
        "Chatbot modificado: %s", slug, extra={"user_id": admin.username, "changes": list(changes)}
    )
    return _out(chatbot, await chatbot_usage(db))


@router.delete("/{slug}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_chatbot(slug: str, admin: AdminDep, db: DbSession, request: Request) -> None:
    """Borra un chatbot sin documentos ni conversaciones (el predeterminado, nunca)."""
    chatbot = await _get_or_404(db, slug)
    chatbot_id = chatbot.id
    try:
        await delete_chatbot(db, chatbot)
    except ChatbotConflictError as exc:
        raise _conflict(exc) from exc
    await db.commit()
    logger.info("Chatbot borrado: %s", slug, extra={"user_id": admin.username})
    try:
        # Por si quedara algún fragmento de documentos borrados.
        await request.app.state.vector_store.for_chatbot(chatbot_id).reset()
    except Exception:
        logger.warning("No se pudo vaciar el índice del chatbot %s", slug, exc_info=True)
