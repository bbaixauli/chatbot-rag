"""Endpoints del histórico de conversaciones."""

from fastapi import APIRouter, HTTPException, status

from app.api.deps import DbSession
from app.api.schemas import ConversationCreate, ConversationOut, ConversationUpdate, MessageOut
from app.core.auth import CurrentUserDep
from app.db.models import DEFAULT_CHATBOT_ID, Conversation
from app.services.conversations import DEFAULT_TITLE, ConversationRepository
from app.services.scope import ScopeError, category_names, document_refs, resolve_scope

router = APIRouter(prefix="/conversations", tags=["conversations"])


async def _get_owned(
    repo: ConversationRepository, conversation_id: str, user_id: str
) -> Conversation:
    conversation = await repo.get_for_user(conversation_id, user_id)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversación no encontrada")
    return conversation


@router.get("", response_model=list[ConversationOut])
async def list_conversations(db: DbSession, user: CurrentUserDep) -> list[Conversation]:
    return await ConversationRepository(db).list_for_user(user.id)


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: ConversationCreate, db: DbSession, user: CurrentUserDep
) -> Conversation:
    title = (body.title or "").strip() or DEFAULT_TITLE
    conversation = await ConversationRepository(db).create(user.id, DEFAULT_CHATBOT_ID, title)
    await db.commit()
    return conversation


@router.patch("/{conversation_id}", response_model=ConversationOut)
async def update_conversation(
    conversation_id: str, body: ConversationUpdate, db: DbSession, user: CurrentUserDep
) -> Conversation:
    """Cambia el título o los documentos y categorías a los que se limita la búsqueda
    (`[]`: ninguno)."""
    repo = ConversationRepository(db)
    conversation = await _get_owned(repo, conversation_id, user.id)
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
async def delete_conversation(conversation_id: str, db: DbSession, user: CurrentUserDep) -> None:
    repo = ConversationRepository(db)
    await repo.delete(await _get_owned(repo, conversation_id, user.id))
    await db.commit()


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(
    conversation_id: str, db: DbSession, user: CurrentUserDep
) -> list[MessageOut]:
    """Mensajes de la conversación. Las fuentes y los documentos de la búsqueda limitada
    llevan el título actual de su documento (#75), y las fuentes su dirección web si la
    tiene (#78); si se borró, el nombre del fichero."""
    repo = ConversationRepository(db)
    conversation = await _get_owned(repo, conversation_id, user.id)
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
