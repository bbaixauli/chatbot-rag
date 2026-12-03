"""Configuración del inicio de las conversaciones: mensaje de bienvenida y preguntas sugeridas."""

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Chatbot, utcnow

MAX_SUGGESTED_QUESTIONS = 5


@dataclass(frozen=True, slots=True)
class ChatConfig:
    """Mensaje inicial (opcional) y preguntas sugeridas al empezar una conversación."""

    welcome_message: str | None = None
    suggested_questions: list[str] = field(default_factory=list)


class ChatConfigRepository:
    """Lectura y escritura de la configuración del inicio del chat de un chatbot."""

    def __init__(self, session: AsyncSession, chatbot_id: int) -> None:
        self._session = session
        self._chatbot_id = chatbot_id

    async def get(self) -> ChatConfig:
        chatbot = await self._session.get(Chatbot, self._chatbot_id)
        if chatbot is None:
            return ChatConfig()
        return ChatConfig(
            welcome_message=chatbot.welcome_message or None,
            suggested_questions=[str(q) for q in chatbot.suggested_questions or []][
                :MAX_SUGGESTED_QUESTIONS
            ],
        )

    async def save(self, config: ChatConfig, author: str) -> ChatConfig:
        chatbot = await self._session.get_one(Chatbot, self._chatbot_id)
        chatbot.welcome_message = config.welcome_message
        chatbot.suggested_questions = list(config.suggested_questions)
        chatbot.updated_by = author
        chatbot.updated_at = utcnow()
        await self._session.flush()
        return config
