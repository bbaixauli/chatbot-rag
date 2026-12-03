"""Los documentos de un chatbot no se mezclan con los de otro (#130)."""

import io
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from qdrant_client import AsyncQdrantClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import diagnose
from app.core.config import Settings
from app.db.models import DEFAULT_CHATBOT_ID, Category, Chatbot, Conversation, Document, QuestionLog
from app.evaluation import documents_from_app
from app.services.categories import CategoryError, create_category, list_categories, rename_category
from app.services.category_names import named_categories
from app.services.chat import ChatService, ConversationNotFoundError
from app.services.chatbots import ChatbotNotFoundError, chatbot_id_for
from app.services.documents import BytesReader, DocumentService, UploadResult
from app.services.ingestion.chunker import Chunk
from app.services.qdrant_store import QdrantVectorStore
from app.services.scope import ScopeError, indexed_documents, resolve_scope
from app.services.vectorstore import ChromaVectorStore, VectorStore
from app.services.web import WebFetcher
from tests.conftest import ScriptedLLM, parse_sse, set_config
from tests.factories import MARKDOWN
from tests.web_server import Server

VECTOR = [1.0, 0.0]
PAGE = "<html><body><main><h1>Gastos</h1><p>{}</p></main></body></html>"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


@pytest.fixture
async def other(app: FastAPI) -> int:
    async with app.state.sessionmaker() as session:
        chatbot = Chatbot(slug="otro", title="Otro", updated_by="test")
        session.add(chatbot)
        await session.commit()
        return chatbot.id


@pytest.fixture
def service(app: FastAPI) -> DocumentService:
    documents: DocumentService = app.state.documents
    return documents


async def upload(
    app: FastAPI, chatbot_id: int, text: str = MARKDOWN, name: str = "guia.md", **extra: Any
) -> UploadResult:
    result: UploadResult = await app.state.documents.upload(
        name, BytesReader(text.encode()), "admin", chatbot_id=chatbot_id, **extra
    )
    await app.state.tasks.drain()
    return result


# --- Índice ---


@pytest.fixture(params=["chroma", "qdrant"])
async def store(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[VectorStore]:
    if request.param == "chroma":
        chroma = ChromaVectorStore(tmp_path / "chroma")
        yield chroma
        await chroma.close()
    else:
        yield QdrantVectorStore(AsyncQdrantClient(location=":memory:"), "docs")


async def add(store: VectorStore, document_id: str, text: str) -> None:
    await store.add(document_id, f"{document_id}.md", [Chunk(0, text, None, None)], [VECTOR])


async def test_each_chatbot_has_its_collection(store: VectorStore) -> None:
    second = store.for_chatbot(2)
    assert store.for_chatbot(DEFAULT_CHATBOT_ID) is store
    # Da igual desde cuál se pida.
    assert second.for_chatbot(2) is second
    assert second.for_chatbot(DEFAULT_CHATBOT_ID) is store
    await add(store, "a", "uno")
    await add(second, "b", "dos")

    assert [h.document_id for h in await store.search(VECTOR, 10)] == ["a"]
    assert [h.document_id for h in await second.search(VECTOR, 10)] == ["b"]
    # Ni pidiendo el documento del otro.
    assert await second.search(VECTOR, 10, ["a"]) == []
    assert await second.document_chunks("a") == []
    assert await second.chunks_by_index("a", [0]) == []
    assert (await store.count(), await second.count()) == (1, 1)
    await second.delete_document("a")
    assert await store.count() == 1

    await second.reset()
    assert (await store.count(), await second.count()) == (1, 0)


async def test_chatbots_can_have_different_dimensions_while_reindexing(store: VectorStore) -> None:
    await add(store, "a", "uno")
    second = store.for_chatbot(2)
    await second.add("b", "b.md", [Chunk(0, "dos", None, None)], [[1.0, 0.0, 0.0]])
    assert len(await second.search([1.0, 0.0, 0.0], 1)) == 1


async def test_reset_all_empties_every_chatbot(store: VectorStore) -> None:
    await add(store, "a", "uno")
    await add(store.for_chatbot(2), "b", "dos")
    await store.reset_all()
    assert (await store.count(), await store.for_chatbot(2).count()) == (0, 0)
    await add(store.for_chatbot(2), "b", "dos")  # se puede volver a usar
    assert await store.for_chatbot(2).count() == 1


async def test_reset_all_includes_collections_of_unknown_chatbots() -> None:
    """Al restaurar una copia, el proceso no ha abierto las de los demás chatbots."""
    client = AsyncQdrantClient(location=":memory:")
    for name in ("docs", "docs__7", "docs_ajena", "otra__2"):
        await add(QdrantVectorStore(client, name), "a", "uno")
    await QdrantVectorStore(client, "docs").reset_all()
    left = {c.name for c in (await client.get_collections()).collections}
    assert left == {"docs_ajena", "otra__2"}


async def test_reset_all_includes_unopened_chroma_collections(tmp_path: Path) -> None:
    first = ChromaVectorStore(tmp_path / "chroma")
    await add(first.for_chatbot(7), "a", "uno")
    await first.close()
    again = ChromaVectorStore(tmp_path / "chroma")
    await again.reset_all()
    assert await again.for_chatbot(7).count() == 0
    await again.close()


async def test_the_default_chatbot_keeps_the_existing_index(tmp_path: Path) -> None:
    store = ChromaVectorStore(tmp_path / "chroma")
    assert store.for_chatbot(DEFAULT_CHATBOT_ID)._collection.name == "chunks"
    assert store.for_chatbot(2)._collection.name == "chunks__2"
    await store.close()


# --- Documentos ---


async def test_the_same_file_can_be_in_two_chatbots(
    app: FastAPI, service: DocumentService, other: int
) -> None:
    mine = await upload(app, DEFAULT_CHATBOT_ID)
    theirs = await upload(app, other)
    repeated = await upload(app, other)

    assert not theirs.duplicate
    assert theirs.document.id != mine.document.id
    assert repeated.duplicate
    assert repeated.document.id == theirs.document.id
    assert [d.id for d in await service.list(other)] == [theirs.document.id]
    assert len(await service.list()) == 2
    assert (await service.stats(other)).documents == 1
    assert (await service.stats()).documents == 2
    index = app.state.vector_store.for_chatbot(other)
    assert await index.document_chunks(mine.document.id) == []
    assert await index.document_chunks(theirs.document.id) != []

    # Borrar uno no afecta al otro.
    await service.delete(theirs.document.id)
    assert await index.count() == 0
    assert await app.state.vector_store.document_chunks(mine.document.id) != []


async def test_the_same_url_can_be_in_two_chatbots(
    app: FastAPI, service: DocumentService, other: int
) -> None:
    server = Server()
    url = "https://intranet/gastos"
    server.page(
        url, "<html><body><main><h1>Gastos</h1><p>Uno.</p></main></body></html>", "text/html"
    )
    service.fetcher = WebFetcher(httpx.MockTransport(server.handle))
    mine = await service.add_url(url, "admin", chatbot_id=DEFAULT_CHATBOT_ID)
    theirs = await service.add_url(url, "admin", chatbot_id=other)
    again = await service.add_url(url, "admin", chatbot_id=other)
    await app.state.tasks.drain()
    assert not theirs.duplicate
    assert again.document.id == theirs.document.id

    # La página cambia: cada uno se actualiza aunque el otro ya tenga ese contenido.
    server.page(
        url, "<html><body><main><h1>Gastos</h1><p>Dos.</p></main></body></html>", "text/html"
    )
    for document_id in (mine.document.id, theirs.document.id):
        await service.refresh(document_id)
        await app.state.tasks.drain()
        updated = await service.get(document_id)
        assert updated is not None
        assert updated.source_error is None
        assert updated.source_changed_at is not None
    first, second = await service.list()
    assert first.sha256 == second.sha256


async def test_reindexing_one_chatbot_leaves_the_others(
    app: FastAPI, service: DocumentService, other: int
) -> None:
    mine = (await upload(app, DEFAULT_CHATBOT_ID)).document
    theirs = (await upload(app, other)).document
    before = await service.get(mine.id)
    assert await service.reindex_all(other) == 1
    await app.state.tasks.drain()
    after = await service.get(mine.id)
    assert before is not None
    assert after is not None
    assert after.updated_at == before.updated_at

    for document in (mine, theirs):
        await service.update(document.id, {"title": "Otro título"})
    assert await service.outdated_ids(other) == {theirs.id}
    assert await service.reindex_outdated(other) == 1
    await app.state.tasks.drain()
    assert await service.outdated_ids() == {mine.id}

    assert await service.reindex_all() == 2
    await app.state.tasks.drain()
    assert await service.outdated_ids() == set()
    assert await app.state.vector_store.for_chatbot(other).count() > 0


async def test_a_document_without_chatbot_is_an_error(app: FastAPI) -> None:
    """Olvidar el chatbot no guarda el documento en el predeterminado."""
    async with app.state.sessionmaker() as session:
        session.add(
            Document(
                filename="a.md",
                title="a",
                kind="markdown",
                size_bytes=1,
                sha256="0" * 64,
                uploaded_by="admin",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()


# --- Categorías ---


async def test_categories_belong_to_a_chatbot(app: FastAPI, other: int) -> None:
    async with app.state.sessionmaker() as session:
        mine = await create_category(session, DEFAULT_CHATBOT_ID, "Normativa", ["NOR"])
        theirs = await create_category(session, other, "Normativa", ["NOR"])
        with pytest.raises(CategoryError):
            await create_category(session, other, "nor")
        second = await create_category(session, other, "Guías")
        with pytest.raises(CategoryError):
            await rename_category(session, second, "Normativa")

        assert [c.id for c in await list_categories(session, DEFAULT_CHATBOT_ID)] == [mine.id]
        assert {c.id for c in await named_categories(session, other)} == {theirs.id, second.id}


async def test_a_document_cannot_take_a_category_of_another_chatbot(
    app: FastAPI, client: AsyncClient, other: int
) -> None:
    async with app.state.sessionmaker() as session:
        category = Category(chatbot_id=other, name="Ajena")
        session.add(category)
        await session.commit()
        category_id = category.id
    await client.post("/api/v1/admin/session", json={"username": "admin", "password": "secreto"})
    document = (await upload(app, DEFAULT_CHATBOT_ID)).document
    url = f"/api/v1/admin/documents/{document.id}"
    response = await client.patch(url, json={"category_id": category_id})
    assert response.status_code == 422
    response = await client.post(
        "/api/v1/admin/documents",
        files=[("files", ("b.md", b"# B"))],
        data={"category_id": str(category_id)},
    )
    assert response.status_code == 422


# --- Chat ---


async def ask(
    app: FastAPI, llm: ScriptedLLM, chatbot_id: int, question: str, conversation: str | None = None
) -> list[tuple[str, dict[str, Any]]]:
    chat = ChatService(
        app.state.sessionmaker,
        llm,
        app.state.settings,
        app.state.config.current,
        app.state.retriever,
    )
    prepared = await chat.prepare("anonymous", conversation, question, chatbot_id=chatbot_id)
    return parse_sse("".join([event async for event in chat.stream(prepared)]))


async def test_answers_only_use_the_documents_of_the_chatbot(
    app: FastAPI, llm: ScriptedLLM, other: int
) -> None:
    await set_config(app, "rag", min_score=0.0)
    await upload(app, DEFAULT_CHATBOT_ID, "# Vacaciones\n\nSon 22 días de vacaciones.")
    await upload(app, other, "# Vacaciones\n\nSon 30 días de vacaciones.")

    for chatbot_id, yes, no in ((DEFAULT_CHATBOT_ID, "22", "30"), (other, "30", "22")):
        await ask(app, llm, chatbot_id, "¿Cuántos días de vacaciones?")
        system = llm.calls[-1][0].content
        assert f"Son {yes} días" in system
        assert f"Son {no} días" not in system

    async with app.state.sessionmaker() as session:
        logged = await session.scalars(select(QuestionLog.chatbot_id).order_by(QuestionLog.id))
        assert list(logged) == [DEFAULT_CHATBOT_ID, other]


async def test_names_are_detected_only_in_the_chatbot(
    app: FastAPI, llm: ScriptedLLM, other: int
) -> None:
    await set_config(app, "rag", detect_document_names=True, detect_category_names=True)
    async with app.state.sessionmaker() as session:
        category = await create_category(session, other, "Recursos humanos")
        await session.commit()
    await upload(app, other, "# Uno", "NOR-013 Acceso.md", category_id=category.id)
    await upload(app, DEFAULT_CHATBOT_ID, "# Dos", "otro.md")
    for question in ("¿Qué dice el NOR-013?", "¿Qué dice Recursos humanos?"):
        assert "scope" not in dict(await ask(app, llm, DEFAULT_CHATBOT_ID, question))
        assert "scope" in dict(await ask(app, llm, other, question))


async def test_the_search_cannot_be_limited_to_another_chatbot(app: FastAPI, other: int) -> None:
    document = (await upload(app, other)).document
    async with app.state.sessionmaker() as session:
        category = await create_category(session, other, "Ajena")
        conversation = Conversation(chatbot_id=DEFAULT_CHATBOT_ID, user_id="u", title="T")
        session.add(conversation)
        await session.flush()
        with pytest.raises(ScopeError):
            await resolve_scope(session, conversation, [document.id])
        with pytest.raises(ScopeError):
            await resolve_scope(session, conversation, None, [category.id])
        # Ni con una limitación guardada.
        conversation.document_ids, conversation.category_ids = [document.id], [category.id]
        assert (await resolve_scope(session, conversation, None)).document_ids == []
        assert await indexed_documents(session, DEFAULT_CHATBOT_ID) == []


async def test_a_conversation_only_continues_in_its_chatbot(
    app: FastAPI, llm: ScriptedLLM, other: int
) -> None:
    events = dict(await ask(app, llm, other, "Hola"))
    conversation = events["conversation"]["id"]
    with pytest.raises(ConversationNotFoundError):
        await ask(app, llm, DEFAULT_CHATBOT_ID, "¿Y?", conversation)
    assert "done" in dict(await ask(app, llm, other, "¿Y?", conversation))


async def test_public_list_shows_only_the_chatbot(
    app: FastAPI, client: AsyncClient, other: int
) -> None:
    await upload(app, other)
    assert (await client.get("/api/v1/documents")).json() == []


# --- Herramientas ---


async def test_tools_take_a_chatbot(app: FastAPI, settings: Settings, other: int) -> None:
    await upload(app, DEFAULT_CHATBOT_ID, "# Uno", "uno.md")
    await upload(app, other, "# Dos", "dos.md")
    assert [d.filename for d in await documents_from_app(settings)] == ["uno.md"]
    assert [d.filename for d in await documents_from_app(settings, "otro")] == ["dos.md"]
    async with app.state.sessionmaker() as session:
        with pytest.raises(ChatbotNotFoundError, match="hay: general, otro"):
            await chatbot_id_for(session, "nada")

    async def run(*argv: str) -> tuple[int, str]:
        out = io.StringIO()
        code = await diagnose.run(diagnose.build_parser().parse_args(argv), settings, out)
        return code, out.getvalue()

    # `index` revisa los de todos, cada uno en su índice; o los de uno.
    code, text = await run("index", "--all")
    assert (code, "uno.md" in text, "dos.md" in text) == (0, True, True)
    code, text = await run("index", "--all", "--chatbot", "otro")
    assert (code, "uno.md" in text, "dos.md" in text) == (0, False, True)
    _, text = await run("query", "Dos", "--chatbot", "otro")
    assert ("uno.md" in text, "dos.md" in text) == (False, True)
    _, text = await run("query", "Dos")
    assert ("uno.md" in text, "dos.md" in text) == (True, False)
