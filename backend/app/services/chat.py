"""Orquestación de una petición de chat con respuesta en streaming (SSE)."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.runtime_config import (
    MAX_CHARS_PER_TOKEN,
    MIN_CHARS_PER_TOKEN,
    ChatbotOverrides,
    RuntimeConfig,
    StaticConfig,
)
from app.db.models import (
    AccessKind,
    Chatbot,
    Document,
    Message,
    MessageRole,
    MessageSource,
    QuestionStatus,
    ScopeSource,
    utcnow,
)
from app.services.category_names import NamedCategory, detect_categories, named_categories
from app.services.condense import build_condense_messages, condense_question
from app.services.conversations import ConversationRepository, make_title
from app.services.dashboard import QuestionRecord, record_question
from app.services.document_names import detect_documents
from app.services.llm import ChatMessage, ConfigurableLLM, LLMClient, LLMError, TokenUsage
from app.services.prompt_budget import (
    WINDOW_FULL_RATIO,
    PromptTooLargeError,
    PromptTrim,
    TokenEstimator,
    prompt_composition,
    server_trimmed,
    underestimated,
)
from app.services.prompts import PromptRepository
from app.services.rag import (
    ContextSource,
    Retrieval,
    Retriever,
    build_system_prompt,
    extract_citations,
)
from app.services.scope import (
    Scope,
    ScopeCategory,
    ScopeDocument,
    detected_scope,
    document_refs,
    indexed_documents,
    resolve_scope,
)
from app.services.token_estimates import TokenCalibration
from app.services.tokenizer import ConfigurableTokenizer

logger = logging.getLogger(__name__)


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


TOO_LARGE_MESSAGE = (
    "La pregunta es demasiado larga para el modelo configurado. Acórtala o avisa al administrador."
)
RETRIEVAL_FAILED_MESSAGE = (
    "No se ha podido consultar la documentación: esta respuesta puede no basarse en los documentos."
)
# Con `rag.on_retrieval_failure = "refuse"` no se responde sin documentación (#97).
RETRIEVAL_REFUSED_MESSAGE = (
    "No se puede consultar la documentación en este momento. Inténtalo más tarde o avisa al "
    "administrador."
)
RETRIEVAL_REFUSED_DETAIL = (
    "No se pudo consultar la documentación y la configuración impide responder sin ella"
)
# Recuento con el tokenizador del servidor (#104): como mucho estos recuentos por pregunta;
# se vuelve a ajustar para aprovechar el sitio si, tras recortar, se usa menos de esta parte
# del límite; y la corrección deja este margen.
MAX_TOKENIZER_COUNTS = 3
TOKENIZER_ROOM_RATIO = 0.9
TOKENIZER_MARGIN = 0.97


class ConversationNotFoundError(Exception):
    """La conversación no existe o no pertenece al usuario."""


def sse_event(event: str, data: dict[str, Any]) -> str:
    """Serializa un evento Server-Sent Events."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# Enlace al original de un documento a partir de su id.
FileLink = Callable[[str], str]


def to_chat_messages(history: Sequence[Message]) -> list[ChatMessage]:
    """Convierte el historial guardado al formato del modelo."""
    return [
        ChatMessage(role="user" if m.role == MessageRole.USER else "assistant", content=m.content)
        for m in history
    ]


def select_sources(
    sources: Sequence[ContextSource], answer: str
) -> list[tuple[ContextSource, bool]]:
    """Fuentes que se muestran con la respuesta y si fueron citadas.

    Si el modelo cita, solo se muestran las citadas. Si no cita nada (habitual en
    modelos pequeños), se muestran todas como «consultadas»; si se envió un documento
    completo, se muestra una sola vez (sus partes serían muchas fuentes del mismo fichero).
    """
    cited = set(extract_citations(answer, len(sources)))
    if cited:
        return [(s, True) for s in sources if s.number in cited]
    if sources and all(s.full_document for s in sources):
        return [(replace(sources[0], page=None, heading=None), False)]
    return [(s, False) for s in sources]


def source_payload(
    source: ContextSource, cited: bool, file_link: FileLink | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "number": source.number,
        "document_id": source.document_id,
        "filename": source.filename,
        "title": source.name,
        "url": source.url,
        "page": source.page,
        "heading": source.heading,
        "snippet": source.snippet,
        "cited": cited,
    }
    if file_link is not None:
        # Enlace al original que no depende de la sesión del chat (widget, #31).
        payload["file_url"] = file_link(source.document_id)
    return payload


@dataclass(slots=True)
class FittedPrompt:
    """Prompt ajustado a la ventana del modelo, con sus fuentes y recortes."""

    prompt: list[ChatMessage]
    sources: list[ContextSource]
    # Falló la búsqueda en la documentación (#95).
    failed: bool
    trim: PromptTrim
    # Tokens según el tokenizador del servidor (#104), si se ha contado.
    counted: int | None = None


def corrected_estimator(tokens: TokenEstimator, estimated: int, counted: int) -> TokenEstimator:
    """Estimador con los caracteres por token corregidos para que lo estimado de un prompt
    coincida (con un pequeño margen) con lo que contó el tokenizador (#104)."""
    value = tokens.chars_per_token * estimated / max(counted, 1) * TOKENIZER_MARGIN
    return TokenEstimator(min(MAX_CHARS_PER_TOKEN, max(MIN_CHARS_PER_TOKEN, value)))


@dataclass(slots=True)
class Requester:
    """Quién pregunta y desde dónde (para la auditoría, #50)."""

    ip: str | None = None
    user_agent: str | None = None
    display_name: str | None = None


@dataclass(slots=True)
class PreparedChat:
    """Estado de la petición tras guardar el mensaje del usuario."""

    user_id: str
    chatbot_id: int
    conversation_id: str
    title: str
    user_message_id: int
    question: str
    system_prompt: str
    history: list[ChatMessage]
    # Para el cuadro de mando (#51).
    asked_at: datetime = field(default_factory=utcnow)
    started: float = field(default_factory=time.perf_counter)
    session_id: str | None = None
    access_kind: AccessKind = AccessKind.SHARED
    # Auditoría (#50).
    requester: Requester = field(default_factory=Requester)
    prompt_version_id: int | None = None
    # Documentos y categorías a los que se limita la búsqueda (#58, #85).
    scope: Scope = field(default_factory=Scope)


class ChatService:
    """Gestiona el ciclo de una pregunta: persistencia, llamada al modelo y streaming."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        llm: LLMClient,
        settings: Settings,
        config: RuntimeConfig,
        retriever: Retriever | None = None,
        calibration: TokenCalibration | None = None,
        tokenizer: ConfigurableTokenizer | None = None,
        file_link: FileLink | None = None,
    ) -> None:
        """`config` es la configuración vigente al recibir la pregunta: se usa la misma de
        principio a fin aunque se cambie en la administración mientras tanto. `calibration`
        da los caracteres por token con los que se estima el prompt (#102); sin ella, 3,5.
        `tokenizer` cuenta el prompt con el tokenizador del servidor si está configurado
        (#104). `file_link` añade a cada fuente un enlace propio al original (widget, #31)."""
        self._sessionmaker = sessionmaker
        self._llm = llm
        self._settings = settings
        self._config = config
        self._retriever = retriever
        self._calibration = calibration
        self._tokenizer = tokenizer
        self._tokens = TokenEstimator()
        self._file_link = file_link
        # Si la pregunta usa los ajustes propios del chatbot (#163).
        self._overridden = False

    async def prepare(
        self,
        user_id: str,
        conversation_id: str | None,
        text: str,
        *,
        chatbot_id: int,
        session_id: str | None = None,
        access_kind: AccessKind = AccessKind.SHARED,
        requester: Requester | None = None,
        document_ids: Sequence[str] | None = None,
        category_ids: Sequence[int] | None = None,
    ) -> PreparedChat:
        """Guarda el mensaje del usuario y prepara el prompt.

        Se ejecuta antes de empezar el streaming para poder responder 404 (conversación) o
        422 (`ScopeError`: algún documento o categoría no existe) si procede.
        `document_ids` y `category_ids` cambian la limitación de la búsqueda de la
        conversación (ver `resolve_scope`).
        """
        started = time.perf_counter()
        async with self._sessionmaker() as session:
            # Ajustes propios del chatbot (#163): la pregunta usa la configuración global con
            # ellos, de principio a fin (búsqueda y modelo).
            chatbot = await session.get(Chatbot, chatbot_id)
            if chatbot is not None and chatbot.overrides:
                self._config = ChatbotOverrides.from_stored(chatbot.overrides).apply(self._config)
                self._overridden = True
                if isinstance(self._llm, ConfigurableLLM):
                    self._llm = self._llm.client_for(self._config.llm, self._config.tls)
            repo = ConversationRepository(session)
            if conversation_id is None:
                conversation = await repo.create(user_id, chatbot_id, title=make_title(text))
            else:
                found = await repo.get_for_user(conversation_id, user_id)
                # Una conversación solo continúa en su chatbot.
                if found is None or found.chatbot_id != chatbot_id:
                    raise ConversationNotFoundError(conversation_id)
                conversation = found
            scope = await resolve_scope(session, conversation, document_ids, category_ids)
            user_message = await repo.add_message(conversation, MessageRole.USER, text)
            history = await repo.recent_messages(
                conversation.id, self._config.chat.history_max_messages + 1
            )
            system_prompt = await PromptRepository(
                session, self._settings.default_system_prompt, chatbot_id
            ).current()
            await session.commit()
            return PreparedChat(
                user_id=user_id,
                chatbot_id=chatbot_id,
                conversation_id=conversation.id,
                title=conversation.title,
                user_message_id=user_message.id,
                question=text,
                system_prompt=system_prompt.content,
                history=to_chat_messages(history),
                asked_at=user_message.created_at,
                started=started,
                session_id=session_id,
                access_kind=access_kind,
                requester=requester or Requester(),
                prompt_version_id=system_prompt.version.id if system_prompt.version else None,
                scope=scope,
            )

    async def stream(self, prepared: PreparedChat) -> AsyncIterator[str]:
        """Emite los eventos SSE de la respuesta y guarda el mensaje del asistente.

        Al terminar, por cualquier motivo (respuesta, error del modelo o la persona cierra la
        conexión), la pregunta queda en el registro del cuadro de mando.
        """
        record = QuestionRecord(
            asked_at=prepared.asked_at,
            session_id=prepared.session_id,
            user_id=prepared.user_id,
            access_kind=prepared.access_kind.value,
            chatbot_id=prepared.chatbot_id,
            conversation_id=prepared.conversation_id,
            question=prepared.question,
            client_ip=prepared.requester.ip,
            user_agent=prepared.requester.user_agent,
            user_display_name=prepared.requester.display_name,
            model=self._config.llm.model,
            prompt_version_id=prepared.prompt_version_id,
        )
        try:
            async for event in self._stream(prepared, record):
                yield event
        finally:
            record.response_ms = _elapsed_ms(prepared.started)
            # Protegido: si la petición se cancela, el registro se completa igualmente.
            await asyncio.shield(record_question(self._sessionmaker, record))

    async def _stream(self, prepared: PreparedChat, record: QuestionRecord) -> AsyncIterator[str]:
        if self._retriever is not None:
            # Con ajustes propios del chatbot, el buscador usa la configuración de la pregunta.
            self._retriever = self._retriever.for_chatbot(
                prepared.chatbot_id, StaticConfig(self._config) if self._overridden else None
            )
        if self._calibration is not None:
            self._tokens = await self._calibration.estimator(self._config.llm)
        record.prompt_chars_per_token = self._tokens.chars_per_token
        yield sse_event(
            "conversation",
            {
                "id": prepared.conversation_id,
                "title": prepared.title,
                "user_message_id": prepared.user_message_id,
            },
        )
        scope_payload: dict[str, Any] | None = None
        query: str | None = None
        scope_ids: list[str] = []
        if self._retriever:
            query = await self._search_query(prepared)
            record.search_query = query
            # La limitación elegida en el chat tiene prioridad; si no hay, se busca en los
            # documentos y categorías que nombre la pregunta (o su reformulación, en las de
            # seguimiento). Una categoría sin documentos indexados no limita la búsqueda.
            scope, origin = prepared.scope, ScopeSource.SELECTOR
            if not scope.document_ids:
                scope = await self._detect_scope(prepared.chatbot_id, prepared.question, query)
                origin = ScopeSource.DETECTED
            scope_ids = scope.document_ids
            if scope_ids:
                record.scope_document_ids = scope_ids
                record.scope_category_ids = [c.id for c in scope.categories] or None
                record.scope_source = origin.value
                scope_payload = scope.payload(origin.value)
                yield sse_event("scope", scope_payload)
        try:
            fitted = await self._fit_counted(prepared, query, scope_ids)
        except PromptTooLargeError as exc:
            record.status = QuestionStatus.ERROR
            record.error_detail = str(exc)
            logger.warning(
                "Prompt demasiado grande en la conversación %s: %s",
                prepared.conversation_id,
                exc,
                extra={"conversation_id": prepared.conversation_id},
            )
            yield sse_event("error", {"detail": TOO_LARGE_MESSAGE})
            return
        prompt, sources, retrieval_failed, trim = (
            fitted.prompt,
            fitted.sources,
            fitted.failed,
            fitted.trim,
        )
        record.prompt_tokens_tokenizer = fitted.counted
        record.sources_retrieved = len(sources)
        record.retrieval_failed = retrieval_failed
        if retrieval_failed and self._config.rag.on_retrieval_failure == "refuse":
            # No se llama al modelo: la respuesta no se apoyaría en los documentos (#97).
            record.status = QuestionStatus.ERROR
            record.error_detail = RETRIEVAL_REFUSED_DETAIL
            yield sse_event("error", {"detail": RETRIEVAL_REFUSED_MESSAGE})
            return
        if retrieval_failed:
            # Antes de la respuesta, para que se vea mientras se genera (#95).
            yield sse_event("retrieval_failed", {"detail": RETRIEVAL_FAILED_MESSAGE})
        record.prompt_tokens_estimated = self._tokens.messages_tokens(prompt)
        record.prompt_chars, record.prompt_symbol_chars = prompt_composition(prompt)
        record.prompt_trim = trim.payload
        usage = TokenUsage()
        parts: list[str] = []
        try:
            async for delta in self._llm.stream_chat(prompt, usage=usage):
                if not parts:
                    record.first_token_ms = _elapsed_ms(prepared.started)
                parts.append(delta)
                yield sse_event("token", {"content": delta})
        except LLMError as exc:
            record.status = QuestionStatus.ERROR
            record.answer = "".join(parts).strip() or None
            record.error_detail = str(exc)
            logger.error(
                "Fallo del modelo en la conversación %s: %s",
                prepared.conversation_id,
                exc,
                extra={"conversation_id": prepared.conversation_id, "partial": bool(parts)},
            )
            yield sse_event("error", {"detail": exc.user_message})
            return

        self._check_server_count(prepared, record, trim, usage)
        answer = "".join(parts).strip()
        if not answer:
            record.status = QuestionStatus.ERROR
            record.error_detail = "El modelo devolvió una respuesta vacía"
            # Respuesta vacía (p. ej. el modelo agotó los tokens o filtró la salida).
            logger.warning(
                "El modelo devolvió una respuesta vacía en la conversación %s",
                prepared.conversation_id,
            )
            yield sse_event(
                "error",
                {"detail": "El modelo no ha devuelto ninguna respuesta. Inténtalo de nuevo."},
            )
            return
        record.status = QuestionStatus.OK
        record.answer = answer
        shown = select_sources(sources, answer)
        record.sources_cited = sum(1 for _, cited in shown if cited)
        record.cited_documents = [
            {
                "document_id": source.document_id,
                "filename": source.filename,
                "title": source.name,
                "page": source.page,
                "cited": cited,
            }
            for source, cited in shown
        ]
        if shown:
            yield sse_event(
                "sources", {"sources": [source_payload(s, c, self._file_link) for s, c in shown]}
            )
        async with self._sessionmaker() as session:
            repo = ConversationRepository(session)
            conversation = await repo.get_for_user(prepared.conversation_id, prepared.user_id)
            if conversation is None:  # borrada mientras se generaba la respuesta
                record.error_detail = "La conversación se borró mientras se respondía"
                yield sse_event("error", {"detail": "La conversación ya no existe."})
                return
            message = await repo.add_message(conversation, MessageRole.ASSISTANT, answer)
            message.scope = scope_payload
            message.retrieval_failed = retrieval_failed
            # Un documento puede borrarse mientras se genera la respuesta: su referencia se
            # guarda sin enlace (si no, la clave foránea impediría guardar la respuesta).
            existing = set(
                await session.scalars(
                    select(Document.id).where(
                        Document.id.in_({source.document_id for source, _ in shown})
                    )
                )
            )
            session.add_all(
                MessageSource(
                    message_id=message.id,
                    document_id=source.document_id if source.document_id in existing else None,
                    number=source.number,
                    filename=source.filename,
                    page=source.page,
                    heading=source.heading,
                    chunk_index=source.chunk_index,
                    score=source.score,
                    snippet=source.snippet,
                    cited=cited,
                )
                for source, cited in shown
            )
            await session.commit()
        yield sse_event("done", {"message_id": message.id})

    async def _with_titles(self, sources: list[ContextSource]) -> list[ContextSource]:
        """Pone a las fuentes el título y la dirección web actuales de su documento (el
        índice no los tiene)."""
        if not sources:
            return sources
        async with self._sessionmaker() as session:
            refs = await document_refs(session, (s.document_id for s in sources))
        return [
            replace(s, title=ref.title, url=ref.url) if (ref := refs.get(s.document_id)) else s
            for s in sources
        ]

    async def _fit_counted(
        self, prepared: PreparedChat, query: str | None, scope_ids: list[str]
    ) -> FittedPrompt:
        """El prompt ajustado a la ventana del modelo y, con el tokenizador del servidor
        (#104), contado.

        Se ajusta con la estimación y se cuenta. Si no cabe, o si se recortó algo y sobra más
        del 10 % del límite, se corrigen los caracteres por token de esta pregunta con lo
        contado y se vuelve a ajustar, hasta `MAX_TOKENIZER_COUNTS` recuentos. Se envía el
        último que cabe. Si el tokenizador falla, se sigue con la estimación.
        """
        tokens = self._tokens
        fitted = await self._fit_prompt(prepared, query, scope_ids, tokens)
        limit = self._config.llm.prompt_max_tokens
        tokenizer = (
            self._tokenizer.current() if self._tokenizer is not None and limit is not None else None
        )
        if self._tokenizer is None or tokenizer is None or limit is None:
            self._log_trim(prepared, fitted, limit)
            return fitted
        best: FittedPrompt | None = None
        for attempt in range(1, MAX_TOKENIZER_COUNTS + 1):
            counted = await self._tokenizer.count(tokenizer, fitted.prompt)
            if counted is None:
                break
            fitted.counted = counted
            if counted <= limit:
                best = fitted
                if not fitted.trim.payload or counted >= limit * TOKENIZER_ROOM_RATIO:
                    break
            elif best is not None:
                break  # Con más contexto ya no cabe: se queda el anterior.
            if attempt == MAX_TOKENIZER_COUNTS:
                break
            tokens = corrected_estimator(tokens, tokens.messages_tokens(fitted.prompt), counted)
            try:
                fitted = await self._fit_prompt(prepared, query, scope_ids, tokens)
            except PromptTooLargeError:
                break
        chosen = best or fitted
        self._log_trim(prepared, chosen, limit)
        if chosen.counted is not None and chosen.counted > limit:
            logger.warning(
                "El prompt ocupa %d tokens según el tokenizador y el límite es %d: se envía "
                "igualmente en la conversación %s",
                chosen.counted,
                limit,
                prepared.conversation_id,
                extra={"conversation_id": prepared.conversation_id},
            )
        return chosen

    def _log_trim(self, prepared: PreparedChat, fitted: FittedPrompt, limit: int | None) -> None:
        if not fitted.trim.payload or limit is None:
            return
        size = (
            f"{fitted.counted} tokens (tokenizador)"
            if fitted.counted is not None
            else f"unos {self._tokens.messages_tokens(fitted.prompt)} tokens"
        )
        logger.warning(
            "Prompt ajustado a la ventana del modelo en la conversación %s: %s de %d; recortes: %s",
            prepared.conversation_id,
            size,
            limit,
            fitted.trim.payload,
            extra={"conversation_id": prepared.conversation_id},
        )

    async def _fit_prompt(
        self,
        prepared: PreparedChat,
        query: str | None,
        scope_ids: list[str],
        tokens: TokenEstimator,
    ) -> FittedPrompt:
        """Prompt (sistema con la documentación, historial y pregunta), fuentes y si falló la
        búsqueda en la documentación (#95), dentro de la ventana del modelo si está
        configurada (ver `services/prompt_budget.py`), estimado con `tokens`."""
        limit = self._config.llm.prompt_max_tokens
        trim = PromptTrim()
        failed = note = False
        if limit is None:
            sources: list[ContextSource] = []
            if self._retriever is not None and query is not None:
                retrieval = await self._retriever.retrieve_within(
                    query, scope_ids or None, questions=[prepared.question]
                )
                self._log_sections(prepared, retrieval)
                failed = retrieval.failed
                note = await self._no_sources_note(retrieval)
                sources = await self._with_titles(retrieval.sources)
            system = ChatMessage(
                "system",
                build_system_prompt(prepared.system_prompt, sources, no_sources_note=note),
            )
            return FittedPrompt([system, *prepared.history], sources, failed, trim)

        *previous, question = prepared.history
        minimal = tokens.message_tokens(ChatMessage("system", prepared.system_prompt))
        minimal += tokens.message_tokens(question)
        if minimal > limit:
            raise PromptTooLargeError(minimal, limit)
        # 1-3: el último intercambio se conserva mientras quede sitio para él; la
        # documentación ocupa lo que quede, y el historial más antiguo, lo que sobre.
        last, older = previous[-2:], previous[:-2]
        if minimal + tokens.messages_tokens(last) > limit:
            trim.history += len(last)  # 4
            last = []
        sources = []
        if self._retriever is not None and query is not None:
            retrieval = await self._retriever.retrieve_within(
                query,
                scope_ids or None,
                tokens.documents_budget(limit, minimal + tokens.messages_tokens(last)),
                questions=[prepared.question],
            )
            self._log_sections(prepared, retrieval)
            failed = retrieval.failed
            note = await self._no_sources_note(retrieval)
            trim.full_document = retrieval.full_document_skipped
            trim.sources = retrieval.dropped
            sources = await self._with_titles(retrieval.sources)

        def fixed(sources: list[ContextSource], note: bool) -> tuple[ChatMessage, int]:
            system = ChatMessage(
                "system",
                build_system_prompt(prepared.system_prompt, sources, no_sources_note=note),
            )
            return system, tokens.message_tokens(system) + tokens.message_tokens(
                question
            ) + tokens.messages_tokens(last)

        system, used = fixed(sources, note)
        if note and used > limit:
            # La nota no es imprescindible: si no cabe, se envía sin ella.
            system, used = fixed(sources, False)
        # Por si los encabezados de las fuentes ocupan más de lo previsto.
        while sources and used > limit:
            sources = [replace(s, number=n) for n, s in enumerate(sources[:-1], start=1)]
            trim.sources += 1
            system, used = fixed(sources, False)
        kept, dropped = tokens.fit_recent(older, limit - used)
        trim.history += dropped
        return FittedPrompt([system, *kept, *last, question], sources, failed, trim)

    async def _no_sources_note(self, retrieval: Retrieval) -> bool:
        """Si hay que decir al modelo que no se ha encontrado documentación (#96): no se ha
        recuperado ninguna fuente, pero hay documentos indexados o falló la búsqueda. Sin
        documentos, el chat es una conversación normal."""
        rag = self._config.rag
        if retrieval.sources or not rag.enabled or not rag.no_sources_note:
            return False
        if retrieval.failed:
            return True
        return self._retriever is not None and not await self._retriever.is_empty()

    @staticmethod
    def _log_sections(prepared: PreparedChat, retrieval: Retrieval) -> None:
        """Apartados citados en la pregunta y los que se han añadido completos (#74)."""
        if not retrieval.references:
            return
        logger.info(
            "Apartados citados en la conversación %s: %s; añadidos: %s",
            prepared.conversation_id,
            ", ".join(reference.text for reference in retrieval.references),
            ", ".join(f"{s.section} ({s.label})" for s in retrieval.located) or "ninguno",
            extra={"conversation_id": prepared.conversation_id},
        )

    def _check_server_count(
        self, prepared: PreparedChat, record: QuestionRecord, trim: PromptTrim, usage: TokenUsage
    ) -> None:
        """Guarda los tokens que contó el servidor y avisa si parece que recortó el prompt o
        si la estimación se quedó corta (#101)."""
        counted = usage.prompt_tokens
        record.prompt_tokens = counted
        # Con el recuento del tokenizador (#104), la comparación es con él: es exacto.
        estimated = record.prompt_tokens_tokenizer or record.prompt_tokens_estimated or 0
        llm = self._config.llm
        window = llm.context_window_tokens or None
        limit = llm.prompt_max_tokens
        trim.server = server_trimmed(estimated, counted, window)
        trim.underestimated = underestimated(counted, limit)
        if not (trim.server or trim.underestimated):
            return
        record.prompt_trim = trim.payload
        extra = {"conversation_id": prepared.conversation_id}
        if trim.underestimated:
            logger.warning(
                "El servidor del modelo ha contado %s tokens en un prompt estimado en unos %d: "
                "supera el límite de %d (ventana menos la reserva para la respuesta). La "
                "estimación se ha quedado corta; comprueba con `python -m app.diagnose tokens` "
                "si pasa a menudo con este modelo.",
                counted,
                estimated,
                limit,
                extra=extra,
            )
        if trim.server:
            if window and counted is not None and counted >= window * WINDOW_FULL_RATIO:
                reason = f"ha llenado la ventana de {window}"
            else:
                reason = "son bastantes menos de los estimados"
            logger.warning(
                "El servidor del modelo ha contado %s tokens en un prompt de unos %d (%s): "
                "probablemente lo ha recortado. Revisa la ventana de contexto del modelo "
                "(Configuración → Modelo de lenguaje).",
                counted,
                estimated,
                reason,
                extra=extra,
            )

    async def _detect_scope(self, chatbot_id: int, question: str, query: str) -> Scope:
        """Documentos (#58) y categorías (#94) que nombra la pregunta, si cada detección está
        activada: la búsqueda se limita a la unión de ambos."""
        rag = self._config.rag
        texts = [question, query]
        documents: list[ScopeDocument] = []
        categories: list[NamedCategory] = []
        if not rag.enabled or not (rag.detect_document_names or rag.detect_category_names):
            return Scope()
        async with self._sessionmaker() as session:
            if rag.detect_document_names:
                documents = detect_documents(texts, await indexed_documents(session, chatbot_id))
            if rag.detect_category_names:
                categories = detect_categories(texts, await named_categories(session, chatbot_id))
            return await detected_scope(
                session, documents, [ScopeCategory(c.id, c.name) for c in categories]
            )

    async def _search_query(self, prepared: PreparedChat) -> str:
        """Consulta para la búsqueda: la pregunta, reformulada si hay historial."""
        rag = self._config.rag
        if not rag.condense_question or self._retriever is None:
            return prepared.question
        # Sin documentos indexados no hay nada que buscar: se ahorra la llamada al modelo.
        if await self._retriever.is_empty():
            return prepared.question
        # El historial incluye la pregunta actual como último mensaje.
        previous = prepared.history[:-1][-rag.condense_history_messages :]
        limit = self._config.llm.prompt_max_tokens
        if limit is not None:
            base = self._tokens.messages_tokens(build_condense_messages([], prepared.question))
            previous, _ = self._tokens.fit_recent(previous, limit - base)
        return await condense_question(self._llm, previous, prepared.question)
