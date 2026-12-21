"""Ajustes de búsqueda y del modelo propios de cada chatbot (#163)."""

import io
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.runtime_config import ChatbotOverrides, RuntimeConfig, StaticConfig
from app.db.models import DEFAULT_CHATBOT_ID, Chatbot
from app.diagnose import build_parser, run
from app.services.llm import ConfigurableLLM
from tests.conftest import ScriptedLLM, parse_sse
from tests.factories import MARKDOWN

CHATBOTS = "/api/v1/admin/chatbots"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    settings.rag_min_score = 0.2
    settings.rag_top_k = 5
    settings.chunk_size_chars = 300
    return settings


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


# --- Configuración efectiva ---------------------------------------------------------------


def test_overrides_replace_only_what_they_set(settings: Settings) -> None:
    config = RuntimeConfig.from_settings(settings)
    overrides = ChatbotOverrides(top_k=2, min_score=0.5, temperature=0.9)

    effective = overrides.apply(config)

    assert (effective.rag.top_k, effective.rag.min_score) == (2, 0.5)
    assert effective.llm.temperature == 0.9
    # El resto, heredado.
    assert effective.rag.neighbor_chunks == config.rag.neighbor_chunks
    assert effective.llm.model == config.llm.model
    assert effective.indexing == config.indexing
    assert ChatbotOverrides().apply(config) == config


def test_overrides_are_validated() -> None:
    with pytest.raises(ValidationError):
        ChatbotOverrides(top_k=0)
    with pytest.raises(ValidationError):
        ChatbotOverrides(min_score=2)
    with pytest.raises(ValidationError):
        ChatbotOverrides.model_validate({"chunk_size_chars": 100})
    # Los guardados que ya no existen se ignoran; solo se guardan los indicados.
    stored = ChatbotOverrides.from_stored({"top_k": 3, "antiguo": 1})
    assert stored.stored() == {"top_k": 3}
    assert ChatbotOverrides().stored() is None


def test_llm_client_for_another_configuration(settings: Settings) -> None:
    settings.llm_provider = "openai"
    config = RuntimeConfig.from_settings(settings)
    llm = ConfigurableLLM(StaticConfig(config))
    warmer = config.llm.model_copy(update={"temperature": 1.3})

    current = llm.client_for(config.llm, config.tls)
    assert current is llm._current()
    other = llm.client_for(warmer, config.tls)
    assert other is not current
    assert other._temperature == 1.3  # type: ignore[attr-defined]
    assert llm.client_for(warmer, config.tls) is other  # se reutiliza


# --- Administración -----------------------------------------------------------------------


async def test_overrides_in_the_administration(admin: AsyncClient) -> None:
    listed = (await admin.get(CHATBOTS)).json()
    assert listed[0]["overrides"] == {}

    saved = await admin.patch(
        f"{CHATBOTS}/general", json={"overrides": {"top_k": 2, "temperature": 0.5}}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["overrides"] == {"top_k": 2, "temperature": 0.5}

    # Sin `overrides`, no se tocan.
    renamed = await admin.patch(f"{CHATBOTS}/general", json={"title": "General"})
    assert renamed.json()["overrides"] == {"top_k": 2, "temperature": 0.5}

    for invalid in ({"top_k": 0}, {"min_score": 1.5}, {"chunk_size_chars": 100}):
        response = await admin.patch(f"{CHATBOTS}/general", json={"overrides": invalid})
        assert response.status_code == 422, invalid

    cleared = await admin.patch(f"{CHATBOTS}/general", json={"overrides": {}})
    assert cleared.json()["overrides"] == {}
    assert (await admin.patch(f"{CHATBOTS}/general", json={"overrides": None})).json()[
        "overrides"
    ] == {}


# --- Chat ---------------------------------------------------------------------------------


async def ask(client: AsyncClient, message: str) -> list[dict[str, Any]]:
    response = await client.post("/api/v1/chat", json={"message": message})
    assert response.status_code == 200
    events = parse_sse(response.text)
    return next((data["sources"] for kind, data in events if kind == "sources"), [])


async def test_questions_use_the_chatbot_overrides(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await app.state.documents.upload(
        "guia.md", _Bytes(MARKDOWN.encode()), "admin", chatbot_id=DEFAULT_CHATBOT_ID
    )
    await app.state.tasks.drain()
    llm.chunks = ["Respuesta sin citas."]
    question = "vacaciones días solicitud portal empleado teletrabajo"

    assert len(await ask(client, question)) >= 2

    async with app.state.sessionmaker() as session:
        chatbot = await session.get(Chatbot, DEFAULT_CHATBOT_ID)
        assert chatbot is not None
        chatbot.overrides = {"top_k": 1}
        await session.commit()
    assert len(await ask(client, question)) == 1

    # Con una puntuación mínima inalcanzable, ninguna fuente.
    async with app.state.sessionmaker() as session:
        chatbot = await session.get(Chatbot, DEFAULT_CHATBOT_ID)
        assert chatbot is not None
        chatbot.overrides = {"min_score": 1.0}
        await session.commit()
    assert await ask(client, question) == []

    # La configuración global no cambia.
    assert app.state.config.current.rag.top_k == 5


async def test_diagnose_uses_the_chatbot_overrides(
    app: FastAPI, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    async with app.state.sessionmaker() as session:
        chatbot = await session.get(Chatbot, DEFAULT_CHATBOT_ID)
        assert chatbot is not None
        chatbot.overrides = {"top_k": 1}
        await session.commit()
    out = io.StringIO()

    args = build_parser().parse_args(["query", "¿Cuántos días de vacaciones?"])
    await run(args, settings, out)

    assert "Ajustes propios del chatbot: {'top_k': 1}" in out.getvalue()


class _Bytes:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read(self, size: int = -1) -> bytes:
        chunk, self._data = self._data[:size], self._data[size:]
        return chunk
