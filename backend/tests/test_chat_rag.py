"""Chat con documentación: fuentes en el streaming, persistencia y enlaces."""

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import DEFAULT_CHATBOT_ID, QuestionLog
from app.services.llm import ChatMessage, FakeLLMClient
from app.services.prompt_budget import message_tokens
from app.services.rag import NO_SOURCES_NOTE
from app.services.vectorstore import VectorStoreError
from tests.conftest import ScriptedLLM, parse_sse, set_config
from tests.factories import HTML, MARKDOWN, pdf_bytes


class Bytes:
    """Lector asíncrono mínimo para DocumentService.upload."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read(self, size: int = -1) -> bytes:
        chunk, self._data = self._data[:size], self._data[size:]
        return chunk


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.rag_min_score = 0.2
    settings.chunk_size_chars = 300
    return settings


async def index(app: FastAPI, filename: str, data: bytes) -> str:
    result = await app.state.documents.upload(
        filename, Bytes(data), "admin", chatbot_id=DEFAULT_CHATBOT_ID
    )
    await app.state.tasks.drain()
    document_id: str = result.document.id
    return document_id


async def ask(client: AsyncClient, message: str) -> list[tuple[str, dict[str, Any]]]:
    response = await client.post("/api/v1/chat", json={"message": message})
    assert response.status_code == 200
    return parse_sse(response.text)


def sources_of(events: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    return next((data["sources"] for kind, data in events if kind == "sources"), [])


async def test_without_documents_there_are_no_sources(
    client: AsyncClient, llm: ScriptedLLM
) -> None:
    events = await ask(client, "¿Cuántos días de vacaciones tengo?")

    assert "sources" not in [kind for kind, _ in events]
    assert "Documentación de referencia" not in llm.calls[0][0].content


async def test_cited_sources_are_streamed_saved_and_listed(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    document_id = await index(app, "guia.md", MARKDOWN.encode())
    llm.chunks = ["Tienes 23 días ", "de vacaciones [1]."]

    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    system = llm.calls[0][0].content
    assert "## Documentación de referencia" in system
    # El título es el primer encabezado; la sección no se repite.
    assert "[1] Fuente: Guía de vacaciones\n" in system
    kinds = [kind for kind, _ in events]
    assert kinds[-2:] == ["sources", "done"]
    [source] = sources_of(events)
    assert source == {
        "number": 1,
        "document_id": document_id,
        "filename": "guia.md",
        "title": "Guía de vacaciones",
        "url": None,
        "page": None,
        "heading": "Guía de vacaciones",
        "snippet": source["snippet"],
        "cited": True,
    }
    assert "23 días laborables" in source["snippet"]

    conversation_id = events[0][1]["id"]
    messages = (await client.get(f"/api/v1/conversations/{conversation_id}/messages")).json()
    assert messages[0]["sources"] == []
    assert messages[1]["sources"] == [source]


async def test_uncited_answer_shows_consulted_sources(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await index(app, "guia.md", MARKDOWN.encode())
    llm.chunks = ["Respuesta sin citas."]

    sources = sources_of(await ask(client, "vacaciones días solicitud portal empleado"))

    assert len(sources) >= 2
    assert {s["cited"] for s in sources} == {False}
    assert [s["number"] for s in sources] == list(range(1, len(sources) + 1))


async def test_only_cited_sources_are_kept(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await index(app, "guia.md", MARKDOWN.encode())
    llm.chunks = ["Según [2], y un número inventado [9]."]

    sources = sources_of(await ask(client, "vacaciones días solicitud portal empleado"))

    assert [(s["number"], s["cited"]) for s in sources] == [(2, True)]


async def test_pdf_sources_include_page(app: FastAPI, client: AsyncClient, tmp_path: Any) -> None:
    app.state.llm = FakeLLMClient(delay_seconds=0)
    await index(
        app,
        "manual.pdf",
        pdf_bytes(tmp_path, ["Portada", "Horario de oficina de 8 a 15 horas"]),
    )

    events = await ask(client, "¿Cuál es el horario de oficina?")

    answer = "".join(data["content"] for kind, data in events if kind == "token")
    assert answer.endswith("Según la documentación [1].")
    [source] = sources_of(events)
    assert (source["filename"], source["page"], source["cited"]) == ("manual.pdf", 2, True)


async def test_deleted_document_keeps_reference_without_link(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    document_id = await index(app, "guia.md", MARKDOWN.encode())
    llm.chunks = ["Vacaciones [1]."]
    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    await app.state.documents.delete(document_id)

    messages = (await client.get(f"/api/v1/conversations/{events[0][1]['id']}/messages")).json()
    [source] = messages[1]["sources"]
    assert source["document_id"] is None
    assert source["filename"] == "guia.md"


def test_fake_llm_cites_only_with_context() -> None:
    import asyncio

    async def answer(system: str) -> str:
        messages = [ChatMessage("system", system), ChatMessage("user", "hola")]
        return "".join([d async for d in FakeLLMClient(0).stream_chat(messages)])

    assert asyncio.run(answer("Base")) == "Respuesta simulada a: **hola**"
    assert asyncio.run(answer("Base\n[1] Fuente: x\ntexto")).endswith("[1].")


@pytest.mark.parametrize(
    ("filename", "data", "content_type"),
    [
        ("guia.md", MARKDOWN.encode(), "text/plain; charset=utf-8"),
        ("gastos.html", HTML.encode(), "text/html; charset=utf-8"),
    ],
)
async def test_public_file_view(
    app: FastAPI, client: AsyncClient, filename: str, data: bytes, content_type: str
) -> None:
    document_id = await index(app, filename, data)

    response = await client.get(f"/api/v1/documents/{document_id}/file")

    assert response.status_code == 200
    assert response.content == data
    assert response.headers["content-type"] == content_type
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["x-content-type-options"] == "nosniff"
    if filename.endswith(".html"):
        assert response.headers["content-security-policy"].startswith("sandbox;")
    else:
        assert "content-security-policy" not in response.headers


async def test_public_pdf_view_and_missing_files(
    app: FastAPI, client: AsyncClient, tmp_path: Any
) -> None:
    document_id = await index(app, "m.pdf", pdf_bytes(tmp_path, ["Hola"]))

    response = await client.get(f"/api/v1/documents/{document_id}/file")
    assert response.headers["content-type"] == "application/pdf"

    assert (await client.get("/api/v1/documents/nope/file")).status_code == 404
    document = await app.state.documents.get(document_id)
    app.state.documents.file_path(document).unlink()
    assert (await client.get(f"/api/v1/documents/{document_id}/file")).status_code == 404


async def test_document_deleted_while_answering_keeps_the_answer(
    app: FastAPI, client: AsyncClient
) -> None:
    document_id = await index(app, "guia.md", MARKDOWN.encode())

    class DeletingLLM:
        async def stream_chat(self, messages: Any, usage: Any = None) -> Any:
            yield "Vacaciones"
            await app.state.documents.delete(document_id)
            yield " [1]."

    app.state.llm = DeletingLLM()
    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    assert events[-1][0] == "done"
    messages = (await client.get(f"/api/v1/conversations/{events[0][1]['id']}/messages")).json()
    assert messages[1]["content"] == "Vacaciones [1]."
    assert messages[1]["sources"][0]["document_id"] is None


async def last_log(app: FastAPI) -> QuestionLog:
    async with app.state.sessionmaker() as session:
        row: QuestionLog | None = await session.scalar(
            select(QuestionLog).order_by(QuestionLog.id.desc())
        )
    assert row is not None
    return row


async def test_failed_search_is_announced_saved_and_logged(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    await index(app, "guia.md", MARKDOWN.encode())

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise VectorStoreError("índice caído")

    monkeypatch.setattr(app.state.vector_store, "search", broken)
    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    kinds = [kind for kind, _ in events]
    # El aviso llega antes de la respuesta, y la respuesta se da igualmente (#95).
    assert kinds.index("retrieval_failed") < kinds.index("token")
    assert (
        "No se ha podido consultar la documentación" in dict(events)["retrieval_failed"]["detail"]
    )
    assert kinds[-1] == "done"
    assert "sources" not in kinds
    messages = (await client.get(f"/api/v1/conversations/{events[0][1]['id']}/messages")).json()
    assert [m["retrieval_failed"] for m in messages] == [False, True]
    row = await last_log(app)
    assert row.retrieval_failed is True
    assert row.sources_retrieved == 0


async def test_failed_search_is_flagged_with_prompt_budget(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_config(app, "llm", context_window_tokens=8000)
    await index(app, "guia.md", MARKDOWN.encode())

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise VectorStoreError("índice caído")

    monkeypatch.setattr(app.state.vector_store, "search", broken)
    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    assert "retrieval_failed" in [kind for kind, _ in events]
    assert (await last_log(app)).retrieval_failed is True


async def test_successful_search_is_not_flagged(app: FastAPI, client: AsyncClient) -> None:
    await index(app, "guia.md", MARKDOWN.encode())

    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    assert "retrieval_failed" not in [kind for kind, _ in events]
    messages = (await client.get(f"/api/v1/conversations/{events[0][1]['id']}/messages")).json()
    assert messages[1]["retrieval_failed"] is False
    row = await last_log(app)
    assert row.retrieval_failed is False
    assert row.sources_retrieved > 0


async def test_failed_search_can_refuse_to_answer(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_config(app, "rag", on_retrieval_failure="refuse")
    await index(app, "guia.md", MARKDOWN.encode())

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise VectorStoreError("índice caído")

    monkeypatch.setattr(app.state.vector_store, "search", broken)
    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    # No se llama al modelo ni se guarda respuesta: solo el error (#97).
    assert [kind for kind, _ in events] == ["conversation", "error"]
    assert "No se puede consultar la documentación" in events[-1][1]["detail"]
    assert llm.calls == []
    messages = (await client.get(f"/api/v1/conversations/{events[0][1]['id']}/messages")).json()
    assert [m["role"] for m in messages] == ["user"]
    row = await last_log(app)
    assert row.status == "error"
    assert row.retrieval_failed is True
    assert "impide responder" in (row.error_detail or "")


async def test_refuse_policy_answers_when_the_search_works(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await set_config(app, "rag", on_retrieval_failure="refuse")
    await index(app, "guia.md", MARKDOWN.encode())

    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    assert events[-1][0] == "done"
    assert len(llm.calls) == 1


NOTE = "No se ha encontrado documentación interna"


async def test_note_when_documents_exist_but_nothing_is_found(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await index(app, "guia.md", MARKDOWN.encode())
    # Ningún fragmento llega a la puntuación mínima.
    await set_config(app, "rag", min_score=1.0)

    events = await ask(client, "¿Quién ganó la liga de fútbol?")

    assert "sources" not in [kind for kind, _ in events]
    system = llm.calls[0][0].content
    assert NOTE in system
    assert "[1] Fuente:" not in system

    # Se puede desactivar (#96).
    await set_config(app, "rag", no_sources_note=False)
    await ask(client, "¿Quién ganó la liga de fútbol?")
    assert NOTE not in llm.calls[1][0].content


async def test_no_note_without_documents_or_with_sources(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    # Sin documentos indexados, el chat es una conversación normal.
    await ask(client, "¿Quién ganó la liga de fútbol?")
    assert NOTE not in llm.calls[0][0].content

    await index(app, "guia.md", MARKDOWN.encode())
    events = await ask(client, "¿Cuántos días de vacaciones tengo al año?")
    assert "sources" in [kind for kind, _ in events]
    assert NOTE not in llm.calls[1][0].content


async def test_note_when_the_search_fails(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    await index(app, "guia.md", MARKDOWN.encode())

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise VectorStoreError("índice caído")

    # También si el índice no responde ni a cuántos fragmentos tiene.
    monkeypatch.setattr(app.state.vector_store, "search", broken)
    monkeypatch.setattr(app.state.vector_store, "count", broken)
    await ask(client, "¿Cuántos días de vacaciones tengo al año?")

    assert NOTE in llm.calls[0][0].content


async def test_note_within_the_prompt_budget(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await index(app, "guia.md", MARKDOWN.encode())
    await set_config(app, "rag", min_score=1.0)
    question = "¿Quién ganó la liga de fútbol?"
    await ask(client, question)
    base = llm.calls[0][0].content.split(f"\n\n{NO_SOURCES_NOTE}")[0]
    minimal = message_tokens(ChatMessage("system", base)) + message_tokens(
        ChatMessage("user", question)
    )

    # Con sitio, la nota va en el prompt.
    await set_config(app, "llm", context_window_tokens=minimal + 1000, response_reserve_tokens=100)
    await ask(client, question)
    assert NOTE in llm.calls[1][0].content

    # Si no cabe, se envía sin ella (el prompt mínimo sí cabe).
    await set_config(app, "llm", context_window_tokens=minimal + 110, response_reserve_tokens=100)
    events = await ask(client, question)
    assert events[-1][0] == "done"
    assert llm.calls[2][0].content == base
