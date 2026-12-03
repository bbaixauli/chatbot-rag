"""Resumen de cada documento generado por el modelo, en el texto de los vectores (#64)."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.core.runtime_config import RuntimeConfig
from app.db.base import Base
from app.db.models import DEFAULT_CHATBOT_ID, Document
from app.diagnose import main as diagnose
from app.evaluation import documents_from_app
from app.main import create_app
from app.services import summaries
from app.services.embeddings import FakeEmbeddings
from app.services.ingestion.preprocess import preprocessing_signature
from app.services.llm import ChatMessage, FakeLLMClient, LLMError, TokenUsage
from app.services.summaries import (
    SUMMARY_MAX_CHARS,
    SUMMARY_SOURCE_CHARS,
    clean_summary,
    summary_key,
    summary_messages,
    summary_model,
)
from tests.conftest import set_config

DOCUMENTS = "/api/v1/admin/documents"
NORMA = "# Control de acceso lógico\n\nLas cuentas se bloquean tras cinco intentos fallidos."
SUMMARY = "Resumen simulado de «Control de acceso lógico»."


# --- Funciones ------------------------------------------------------------------------------


def config(**indexing: Any) -> RuntimeConfig:
    base = RuntimeConfig.from_settings(Settings(llm_model="chat"))
    return base.replace_group("indexing", base.indexing.model_copy(update=indexing))


def test_summary_model() -> None:
    assert summary_model(config()) is None  # Desactivado por defecto.
    assert summary_model(config(document_summary=True)) == "chat"
    assert summary_model(config(document_summary=True, summary_llm_model="mini")) == "mini"
    # Va en el contexto de los vectores: sin él, no se usa.
    assert summary_model(config(document_summary=True, context_prefix=False)) is None


def test_clean_summary() -> None:
    assert clean_summary("  «Norma  de\n acceso.»  ") == "Norma de acceso."
    assert clean_summary("") == ""
    long = clean_summary("palabra " * 100)
    assert len(long) <= SUMMARY_MAX_CHARS
    assert long.endswith("palabra…")


def test_summary_messages_and_key() -> None:
    system, user = summary_messages("Control", "NOR-013.pdf", "x" * (SUMMARY_SOURCE_CHARS + 50))
    assert system.content.startswith("Resume el documento")
    assert user.content.startswith("Título: Control\nFichero: NOR-013.pdf\n\n")
    assert user.content.endswith("x" * SUMMARY_SOURCE_CHARS)
    assert len(user.content) < SUMMARY_SOURCE_CHARS + 50
    [_, same] = summary_messages("a.md", "a.md", "texto")
    assert same.content == "Título: a.md\n\ntexto"

    key = summary_key("abc", "m")
    assert len(key) == 64
    assert key != summary_key("abd", "m")
    assert key != summary_key("abc", "otro")


async def test_generate_summary_needs_it_on() -> None:
    with pytest.raises(summaries.SummaryError, match="no está activado"):
        await summaries.generate_summary(config(), "t", "f", "texto")


def test_signature_includes_the_summary_model() -> None:
    indexing = config(document_summary=True).indexing
    plain = preprocessing_signature(indexing, "pdf")
    with_summary = preprocessing_signature(indexing, "pdf", "chat")
    assert with_summary.startswith(plain + ";resumen=p1-")
    assert with_summary != preprocessing_signature(indexing, "pdf", "otro")
    # Cabe en la columna aunque el nombre del modelo sea largo.
    assert len(preprocessing_signature(indexing, "pdf", "m" * 255)) <= 64
    no_prefix = indexing.model_copy(update={"context_prefix": False})
    assert "resumen" not in preprocessing_signature(no_prefix, "pdf", "chat")


# --- Indexación -----------------------------------------------------------------------------


class Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data

    async def read(self, size: int = -1) -> bytes:
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk


class Failing:
    async def stream_chat(
        self, messages: Sequence[ChatMessage], *, usage: TokenUsage | None = None
    ) -> AsyncIterator[str]:
        raise LLMError("El modelo no responde", "No responde")
        yield ""  # pragma: no cover


class Empty:
    async def stream_chat(
        self, messages: Sequence[ChatMessage], *, usage: TokenUsage | None = None
    ) -> AsyncIterator[str]:
        yield "  "


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


@pytest.fixture
def embedded(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Textos con los que se calculan los vectores."""
    texts: list[str] = []
    original = FakeEmbeddings.embed

    async def embed(self: FakeEmbeddings, batch: Sequence[str]) -> list[list[float]]:
        texts.extend(batch)
        return await original(self, batch)

    monkeypatch.setattr(FakeEmbeddings, "embed", embed)
    return texts


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Cuenta las llamadas al modelo de los resúmenes y permite cambiar el cliente."""
    state: dict[str, Any] = {"models": [], "client": FakeLLMClient(0)}

    def build(llm: Any, tls: Any) -> Any:
        assert llm.temperature == 0
        state["models"].append(llm.model)
        return state["client"]

    monkeypatch.setattr(summaries, "build_llm_client", build)
    return state


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


async def _upload(app: FastAPI) -> str:
    result = await app.state.documents.upload(
        "NOR-013_control.md", Reader(NORMA.encode()), "admin", chatbot_id=DEFAULT_CHATBOT_ID
    )
    await app.state.tasks.drain()
    document_id: str = result.document.id
    return document_id


async def _document(app: FastAPI, document_id: str) -> Document:
    async with app.state.sessionmaker() as session:
        document: Document | None = await session.get(Document, document_id)
        assert document is not None
        return document


async def _reindex_outdated(app: FastAPI) -> int:
    scheduled: int = await app.state.documents.reindex_outdated()
    await app.state.tasks.drain()
    return scheduled


async def test_off_by_default(app: FastAPI, embedded: list[str], calls: dict[str, Any]) -> None:
    document = await _document(app, await _upload(app))

    assert calls["models"] == []
    assert document.summary is None
    assert not any("Resumen:" in text for text in embedded)
    assert "resumen" not in (document.preprocessing or "")


async def test_the_summary_goes_into_the_vectors_only(
    app: FastAPI, admin: AsyncClient, embedded: list[str], calls: dict[str, Any]
) -> None:
    await set_config(app, "indexing", document_summary=True)

    document_id = await _upload(app)

    assert calls["models"] == [app.state.config.current.llm.model]
    document = await _document(app, document_id)
    assert document.summary == SUMMARY
    assert document.summary_error is None
    assert all(f"Resumen: {SUMMARY}\n" in text for text in embedded)
    # El texto guardado (y mostrado como fuente) no cambia.
    stored = await app.state.vector_store.document_chunks(document_id)
    assert all("Resumen:" not in chunk.text for chunk in stored)
    listed = (await admin.get(f"{DOCUMENTS}/{document_id}")).json()
    assert (listed["summary"], listed["summary_error"], listed["outdated"]) == (
        SUMMARY,
        None,
        False,
    )


async def test_reindexing_reuses_the_summary(
    app: FastAPI, embedded: list[str], calls: dict[str, Any]
) -> None:
    await set_config(app, "indexing", document_summary=True)
    document_id = await _upload(app)
    first = list(embedded)

    embedded.clear()
    await app.state.documents.reindex(document_id)
    await app.state.tasks.drain()

    assert len(calls["models"]) == 1  # No se vuelve a pedir.
    assert embedded == first

    # Desactivarlo deja el documento desactualizado, pero conserva el resumen: al volver a
    # activarlo no se pide de nuevo.
    await set_config(app, "indexing", document_summary=False)
    assert await _reindex_outdated(app) == 1
    document = await _document(app, document_id)
    assert document.summary == SUMMARY
    assert "resumen" not in (document.preprocessing or "")
    await set_config(app, "indexing", document_summary=True)
    assert await _reindex_outdated(app) == 1
    assert len(calls["models"]) == 1


async def test_another_model_leaves_documents_outdated(app: FastAPI, calls: dict[str, Any]) -> None:
    await set_config(app, "indexing", document_summary=True)
    await _upload(app)
    assert await app.state.documents.outdated_ids() == set()

    await set_config(app, "indexing", summary_llm_model="otro-modelo")

    assert len(await app.state.documents.outdated_ids()) == 1
    assert await _reindex_outdated(app) == 1
    assert calls["models"][-1] == "otro-modelo"
    assert await app.state.documents.outdated_ids() == set()


@pytest.mark.parametrize(
    ("client", "error"),
    [(Failing(), "El modelo no responde"), (Empty(), "no ha devuelto ningún resumen")],
)
async def test_a_failing_model_does_not_stop_the_indexing(
    app: FastAPI, embedded: list[str], calls: dict[str, Any], client: Any, error: str
) -> None:
    await set_config(app, "indexing", document_summary=True)
    calls["client"] = client

    document_id = await _upload(app)

    document = await _document(app, document_id)
    assert document.status == "ready"
    assert document.summary is None
    assert error in (document.summary_error or "")
    assert not any("Resumen:" in text for text in embedded)
    # Queda desactualizado: «Reindexar desactualizados» lo reintenta.
    assert await app.state.documents.outdated_ids() == {document_id}
    calls["client"] = FakeLLMClient(0)
    assert await _reindex_outdated(app) == 1
    document = await _document(app, document_id)
    assert (document.summary, document.summary_error) == (SUMMARY, None)
    assert await app.state.documents.outdated_ids() == set()


async def test_evaluation_uses_the_stored_summary(
    app: FastAPI, settings: Settings, calls: dict[str, Any]
) -> None:
    await set_config(app, "indexing", document_summary=True)
    await _upload(app)

    [document] = await documents_from_app(settings)

    assert document.summary == SUMMARY


# --- Diagnóstico ----------------------------------------------------------------------------


async def _prepare(settings: Settings) -> None:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with application.state.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await _upload(application)


def test_diagnose_compares_with_the_summary(
    settings: Settings, calls: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    settings.indexing_document_summary = True
    asyncio.run(_prepare(settings))

    assert diagnose(["index", "--all"], settings) == 0
    output = capsys.readouterr().out
    assert "Sin anomalías" in output


def test_diagnose_shows_why_there_is_no_summary(
    settings: Settings, calls: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    settings.indexing_document_summary = True
    calls["client"] = Failing()
    asyncio.run(_prepare(settings))

    # Sin resumen, el documento está desactualizado (se reintenta al reindexarlo).
    assert diagnose(["index", "--all"], settings) == 2
    output = capsys.readouterr().out
    assert "No se pudo generar su resumen (#64): No se pudo resumir el documento" in output
    assert "otro preprocesado" in output
