"""Lista de modelos del servidor para los campos de modelo de la configuración."""

from typing import Any

import httpx2 as httpx
import openai
import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from app.api import config_models
from app.core.config import Settings
from app.services import model_list
from app.services.llm import DEFAULT_TLS
from app.services.model_list import FAKE_MODELS, ModelListError, ModelServer, list_models

ADMIN = {"username": "admin", "password": "secreto"}
URL = "/api/v1/admin/config"
LLM_KEY = "clave-llm"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    assert (await client.post("/api/v1/admin/session", json=ADMIN)).status_code == 200
    return client


@pytest.fixture
def servers(monkeypatch: pytest.MonkeyPatch) -> list[ModelServer]:
    """Servidores a los que el endpoint pide los modelos (sin conectar con ninguno)."""
    asked: list[ModelServer] = []

    async def fake_list(server: ModelServer, tls: Any) -> list[str]:
        asked.append(server)
        return ["modelo-b", "modelo-a"]

    monkeypatch.setattr(config_models, "list_models", fake_list)
    return asked


def _serve(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[httpx.Request]:
    """El cliente de OpenAI habla con `handler` en vez de con la red."""
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        response: httpx.Response = handler(request)
        return response

    monkeypatch.setattr(
        model_list,
        "http_client",
        lambda tls: openai.DefaultAsyncHttpxClient(transport=httpx.MockTransport(handle)),
    )
    return requests


async def _use_llm_server(admin: AsyncClient) -> None:
    values = {"provider": "openai", "base_url": "http://litellm:4000/v1", "api_key": LLM_KEY}
    response = await admin.put(f"{URL}/llm", json=values)
    assert response.status_code == 200, response.text


# --- Petición al servidor ---


async def test_lists_the_server_models_sorted(monkeypatch: pytest.MonkeyPatch) -> None:
    data = [{"id": name, "object": "model"} for name in ("qwen", "Bge-m3", "llama", "qwen")]
    requests = _serve(
        monkeypatch, lambda request: httpx.Response(200, json={"object": "list", "data": data})
    )
    models = await list_models(ModelServer("http://litellm:4000/v1", "clave"), DEFAULT_TLS)
    assert models == ["Bge-m3", "llama", "qwen"]
    assert str(requests[0].url) == "http://litellm:4000/v1/models"
    assert requests[0].headers["authorization"] == "Bearer clave"


async def test_server_errors_are_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, lambda request: httpx.Response(401, json={"error": "clave no válida"}))
    with pytest.raises(ModelListError, match="responde 401"):
        await list_models(ModelServer("http://litellm:4000/v1", None), DEFAULT_TLS)


async def test_connection_errors_are_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("conexión rechazada")

    _serve(monkeypatch, refuse)
    with pytest.raises(ModelListError, match="No se pudo pedir la lista"):
        await list_models(ModelServer("http://litellm:4000/v1", None), DEFAULT_TLS)


async def test_invalid_url_and_fake_provider() -> None:
    with pytest.raises(ModelListError, match="http://"):
        await list_models(ModelServer("litellm:4000", None), DEFAULT_TLS)
    assert await list_models(ModelServer(None, None), DEFAULT_TLS) == sorted(FAKE_MODELS)


# --- Endpoint ---


async def test_models_require_admin(client: AsyncClient) -> None:
    assert (await client.post(f"{URL}/llm/models", json={})).status_code in (401, 403)


async def test_groups_without_model_fields(admin: AsyncClient) -> None:
    assert (await admin.post(f"{URL}/rag/models", json={})).status_code == 404


async def test_fake_provider_lists_simulated_models(admin: AsyncClient) -> None:
    body = (await admin.post(f"{URL}/llm/models", json={})).json()
    assert body == {"models": sorted(FAKE_MODELS), "server": None, "detail": None}


async def test_llm_uses_the_form_values(admin: AsyncClient, servers: list[ModelServer]) -> None:
    await _use_llm_server(admin)
    body = (await admin.post(f"{URL}/llm/models", json={})).json()
    assert body == {
        "models": ["modelo-b", "modelo-a"],
        "server": "http://litellm:4000/v1",
        "detail": None,
    }
    assert servers[-1] == ModelServer("http://litellm:4000/v1", LLM_KEY)

    # Valores escritos sin guardar: otra URL y otra clave, o quitar la clave.
    form = {"base_url": "http://otro:8000/v1", "api_key": "nueva"}
    await admin.post(f"{URL}/llm/models", json=form)
    assert servers[-1] == ModelServer("http://otro:8000/v1", "nueva")
    await admin.post(f"{URL}/llm/models", json={"api_key": "", "clear_secrets": ["api_key"]})
    assert servers[-1] == ModelServer("http://litellm:4000/v1", None)


async def test_other_groups_fall_back_to_the_llm_server(
    admin: AsyncClient, servers: list[ModelServer]
) -> None:
    await _use_llm_server(admin)
    llm = ModelServer("http://litellm:4000/v1", LLM_KEY)
    for group in ("indexing", "audit", "ocr"):
        await admin.post(f"{URL}/{group}/models", json={})
        assert servers[-1] == llm, group
    await admin.post(f"{URL}/embeddings/models", json={"provider": "openai", "base_url": ""})
    assert servers[-1] == llm

    # Con URL propia, la clave del modelo de lenguaje si no tiene la suya.
    await admin.post(f"{URL}/ocr/models", json={"base_url": "http://vision:8000/v1"})
    assert servers[-1] == ModelServer("http://vision:8000/v1", LLM_KEY)
    form = {"provider": "openai", "base_url": "http://emb:8000/v1", "api_key": "emb"}
    await admin.post(f"{URL}/embeddings/models", json=form)
    assert servers[-1] == ModelServer("http://emb:8000/v1", "emb")


async def test_local_embeddings_have_no_server(
    admin: AsyncClient, servers: list[ModelServer]
) -> None:
    body = (await admin.post(f"{URL}/embeddings/models", json={"provider": "local"})).json()
    assert body["models"] == []
    assert "locales" in body["detail"]
    assert servers == []


async def test_failures_come_back_as_detail(
    admin: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(server: ModelServer, tls: Any) -> list[str]:
        raise ModelListError("El servidor responde 401")

    async def empty(server: ModelServer, tls: Any) -> list[str]:
        return []

    async def broken(server: ModelServer, tls: Any) -> list[str]:
        raise RuntimeError("inesperado")

    await _use_llm_server(admin)
    expected = {failing: "responde 401", empty: "ningún modelo", broken: "inesperado"}
    for function, detail in expected.items():
        monkeypatch.setattr(config_models, "list_models", function)
        response = await admin.post(f"{URL}/llm/models", json={})
        assert response.status_code == 200
        assert response.json()["models"] == []
        assert detail in response.json()["detail"]
