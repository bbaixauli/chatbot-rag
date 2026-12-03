"""Endpoints del histórico de conversaciones."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.chatbots import ChatbotDep, ViewerDep, can_use_id, usable_chatbot
from app.api.deps import DbSession
from app.api.schemas import (
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    ConversationUpdate,
    MessageOut,
)
from app.core.auth import CurrentUserDep
from app.db.models import Chatbot, Conversation
from app.services.conversations import DEFAULT_TITLE, ConversationRepository
from app.services.scope import ScopeError, category_names, document_refs, resolve_scope

router = APIRouter(prefix="/conversations", tags=["conversations"])


async def owned_conversation(
    conversation_id: str, db: DbSession, user: CurrentUserDep, viewer: ViewerDep
) -> Conversation:
    """Conversación propia de un chatbot al que se tiene acceso; si no, 404. Al perder el
    acceso dejan de verse, pero se conservan."""
    conversation = await ConversationRepository(db).get_for_user(conversation_id, user.id)
    if conversation is None or not await can_use_id(db, viewer, conversation.chatbot_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversación no encontrada")
    return conversation


OwnedConversation = Annotated[Conversation, Depends(owned_conversation)]


@router.get("", response_model=list[ConversationOut])
async def list_conversations(
    db: DbSession, user: CurrentUserDep, chatbot: ChatbotDep
) -> list[Conversation]:
    return await ConversationRepository(db).list_for_user(user.id, chatbot.id)


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: ConversationCreate, db: DbSession, user: CurrentUserDep, viewer: ViewerDep
) -> Conversation:
    chatbot = await usable_chatbot(db, viewer, body.chatbot)
    title = (body.title or "").strip() or DEFAULT_TITLE
    conversation = await ConversationRepository(db).create(user.id, chatbot.id, title)
    await db.commit()
    return conversation


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(db: DbSession, conversation: OwnedConversation) -> ConversationDetail:
    """La conversación y su chatbot (para abrirla a partir de su id)."""
    chatbot = await db.get_one(Chatbot, conversation.chatbot_id)
    return ConversationDetail(
        **ConversationOut.model_validate(conversation).model_dump(), chatbot=chatbot.slug
    )


@router.patch("/{conversation_id}", response_model=ConversationOut)
async def update_conversation(
    body: ConversationUpdate, db: DbSession, conversation: OwnedConversation
) -> Conversation:
    """Cambia el título o los documentos y categorías a los que se limita la búsqueda
    (`[]`: ninguno)."""
    repo = ConversationRepository(db)
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "El título no puede estar vacío"
            )
        conversation = await repo.rename(conversation, title)
    if body.document_ids is not None or body.category_ids is not None:
        try:
            await resolve_scope(db, conversation, body.document_ids, body.category_ids)
        except ScopeError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    await db.commit()
    return conversation


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(db: DbSession, conversation: OwnedConversation) -> None:
    await ConversationRepository(db).delete(conversation)
    await db.commit()


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(db: DbSession, conversation: OwnedConversation) -> list[MessageOut]:
    """Mensajes de la conversación. Las fuentes y los documentos de la búsqueda limitada
    llevan el título actual de su documento (#75), y las fuentes su dirección web si la
    tiene (#78); si se borró, el nombre del fichero."""
    repo = ConversationRepository(db)
    messages = [MessageOut.model_validate(m) for m in await repo.list_messages(conversation.id)]
    refs = await document_refs(
        db,
        [s.document_id for m in messages for s in m.sources]
        + [d.id for m in messages if m.scope for d in m.scope.documents],
    )
    for message in messages:
        for source in message.sources:
            ref = refs.get(source.document_id or "")
            source.title = ref.title if ref else source.filename
            source.url = ref.url if ref else None
    categories = await category_names(
        db, [c.id for m in messages if m.scope for c in m.scope.categories]
    )
    for message in messages:
        if message.scope:
            for document in message.scope.documents:
                ref = refs.get(document.id)
                document.title = ref.title if ref else document.title or document.filename
            for category in message.scope.categories:
                category.name = categories.get(category.id, category.name)
    return messages
