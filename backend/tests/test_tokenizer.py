"""Recuento exacto del prompt con el tokenizador de vLLM (#104)."""

import json
import logging
import math
import ssl
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select

from app.api.config import _check_tokenizer
from app.core.config import Settings
from app.core.runtime_config import LlmConfig, RuntimeConfig, StaticConfig
from app.db.models import DEFAULT_CHATBOT_ID, QuestionLog
from app.services.chat import corrected_estimator
from app.services.llm import DEFAULT_TLS, ChatMessage
from app.services.prompt_budget import TokenEstimator
from app.services.tokenizer import (
    WARNING_INTERVAL_SECONDS,
    ConfigurableTokenizer,
    TokenCount,
    TokenizerError,
    VllmTokenizer,
    build_tokenizer,
    tokenizer_url,
)
from tests.conftest import ScriptedLLM, set_config

MESSAGES = [ChatMessage("system", "Eres útil."), ChatMessage("user", "Hola")]
# Recuento con el tokenizador de vLLM (`llm.token_counter`).
VLLM = "vllm"


def llm_config(**changes: Any) -> LlmConfig:
    llm = RuntimeConfig.from_settings(Settings(llm_provider="openai")).llm
    return llm.model_copy(update=changes)


# --- Configuración --------------------------------------------------------------------------


def test_tokenizer_configuration() -> None:
    llm = llm_config()
    assert (llm.token_counter, llm.tokenizer_url) == ("estimate", None)
    assert build_tokenizer(llm, DEFAULT_TLS) is None

    data = {**llm.model_dump(), "api_key": None}
    assert LlmConfig.model_validate({**data, "tokenizer_url": "  "}).tokenizer_url is None
    assert (
        LlmConfig.model_validate({**data, "tokenizer_url": " http://vllm:8000 "}).tokenizer_url
        == "http://vllm:8000"
    )
    with pytest.raises(ValidationError, match="http:// o https://"):
        LlmConfig.model_validate({**data, "tokenizer_url": "vllm:8000"})
    with pytest.raises(ValidationError):
        LlmConfig.model_validate({**data, "token_counter": "tiktoken"})


def test_tokenizer_url() -> None:
    vllm = llm_config(token_counter=VLLM, base_url="http://ia:8000/v1/")
    assert tokenizer_url(vllm) == "http://ia:8000"
    # Con un proxy delante (LiteLLM), la del propio vLLM.
    proxied = vllm.model_copy(update={"tokenizer_url": "https://vllm.interno/"})
    assert tokenizer_url(proxied) == "https://vllm.interno"

    tokenizer = build_tokenizer(proxied, DEFAULT_TLS)
    assert isinstance(tokenizer, VllmTokenizer)
    assert tokenizer.endpoint == "https://vllm.interno/tokenize"
    # El modelo simulado no tiene tokenizador.
    assert build_tokenizer(vllm.model_copy(update={"provider": "fake"}), DEFAULT_TLS) is None


# --- Cliente de vLLM ------------------------------------------------------------------------


def vllm(handler: Any) -> VllmTokenizer:
    return VllmTokenizer("http://vllm:8000", DEFAULT_TLS, transport=httpx.MockTransport(handler))


async def test_vllm_counts_the_messages_with_the_chat_template() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"count": 17, "max_model_len": 8192, "tokens": []})

    assert await vllm(handler).count(MESSAGES) == TokenCount(17, 8192)

    [request] = requests
    assert (request.method, str(request.url)) == ("POST", "http://vllm:8000/tokenize")
    assert json.loads(request.content) == {
        "messages": [
            {"role": "system", "content": "Eres útil."},
            {"role": "user", "content": "Hola"},
        ],
        "add_generation_prompt": True,
    }


async def test_vllm_without_the_window() -> None:
    tokenizer = vllm(lambda _: httpx.Response(200, json={"count": 3}))
    assert await tokenizer.count(MESSAGES) == TokenCount(3, None)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(404, text="Not Found"), "responde 404: Not Found"),
        (httpx.Response(200, text="no es JSON"), "No se pudo contar"),
        (httpx.Response(200, json={"tokens": [1, 2]}), "no ha devuelto el número de tokens"),
        (httpx.Response(200, json={"count": -1}), "no ha devuelto el número de tokens"),
        (httpx.Response(200, json=[3]), "no ha devuelto el número de tokens"),
    ],
)
async def test_vllm_errors(response: httpx.Response, message: str) -> None:
    with pytest.raises(TokenizerError, match=message):
        await vllm(lambda _: response).count(MESSAGES)


async def test_vllm_connection_and_certificate_errors() -> None:
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    with pytest.raises(TokenizerError, match="Connection refused"):
        await vllm(refused).count(MESSAGES)

    def untrusted(request: httpx.Request) -> httpx.Response:
        error = ssl.SSLCertVerificationError("certificate verify failed")
        error.verify_message = "unable to get local issuer certificate"
        raise httpx.ConnectError("SSL", request=request) from error

    with pytest.raises(TokenizerError, match="no es de una CA de confianza"):
        await vllm(untrusted).count(MESSAGES)


# --- Tokenizador según la configuración ----------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Failing:
    async def count(self, messages: Sequence[ChatMessage]) -> TokenCount:
        raise TokenizerError("El tokenizador no responde")


async def test_the_tokenizer_follows_the_configuration(
    caplog: pytest.LogCaptureFixture,
) -> None:
    llm = llm_config(token_counter=VLLM)
    config = StaticConfig(RuntimeConfig.from_settings(Settings()).replace_group("llm", llm))
    clock = Clock()
    configurable = ConfigurableTokenizer(config, clock)
    tokenizer = configurable.current()
    assert isinstance(tokenizer, VllmTokenizer)
    assert configurable.current() is tokenizer  # Se reutiliza mientras no cambie.

    estimated = ConfigurableTokenizer(StaticConfig.from_settings(Settings(llm_provider="openai")))
    assert estimated.current() is None

    # Si falla, `None` y un aviso como mucho cada cinco minutos.
    with caplog.at_level(logging.WARNING, logger="app.services.tokenizer"):
        assert await configurable.count(Failing(), MESSAGES) is None
        assert await configurable.count(Failing(), MESSAGES) is None
        clock.now += WARNING_INTERVAL_SECONDS
        assert await configurable.count(Failing(), MESSAGES) is None
    warnings = [r.getMessage() for r in caplog.records]
    assert (
        warnings == ["El tokenizador no responde; se usa la estimación del tamaño del prompt"] * 2
    )


def test_corrected_estimator() -> None:
    tokens = TokenEstimator(3.5)
    # Contó el doble de lo estimado: la mitad de caracteres por token (con un 3 % de margen).
    assert corrected_estimator(tokens, 1000, 2000).chars_per_token == pytest.approx(1.6975)
    assert corrected_estimator(tokens, 1000, 800).chars_per_token == pytest.approx(4.244, 1e-3)
    # Dentro de los límites de la configuración.
    assert corrected_estimator(tokens, 1000, 100_000).chars_per_token == 1.0
    assert corrected_estimator(tokens, 1000, 1).chars_per_token == 8.0


# --- Chat -----------------------------------------------------------------------------------

SECTIONS = [
    ("Vacaciones", "Los empleados tienen veintitrés días laborables de vacaciones al año. "),
    ("Teletrabajo", "Se permite teletrabajar dos días por semana con acuerdo previo. "),
    ("Dietas", "La dieta diaria nacional se abona por cada día de viaje justificado. "),
    ("Formación", "Cada persona dispone de cuarenta horas anuales de formación pagada. "),
    ("Horario", "El horario flexible permite entrar entre las siete y las nueve y media. "),
]
DOCUMENT = "\n\n".join(f"# {title}\n\n{text * 6}" for title, text in SECTIONS)


class Stub:
    """Tokenizador que cuenta `factor` veces lo que estima el chat con 3,5."""

    def __init__(self, factor: float, fail: bool = False) -> None:
        self.factor = factor
        self.fail = fail
        self.counts: list[int] = []

    async def count(self, messages: Sequence[ChatMessage]) -> TokenCount:
        if self.fail:
            raise TokenizerError("El tokenizador no responde")
        tokens = math.ceil(self.factor * TokenEstimator().messages_tokens(messages))
        self.counts.append(tokens)
        return TokenCount(tokens)


class StubTokenizer(ConfigurableTokenizer):
    def __init__(self, app: FastAPI, stub: Stub | None) -> None:
        super().__init__(app.state.config)
        self._stub = stub

    def current(self) -> Stub | None:
        return self._stub


class Bytes:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read(self, size: int = -1) -> bytes:
        data, self._data = self._data, b""
        return data


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.chunk_size_chars = 450
    settings.chunk_overlap_chars = 0
    settings.rag_min_score = 0
    settings.rag_top_k = 5
    return settings


async def _index(app: FastAPI) -> None:
    await app.state.documents.upload(
        "normas.md", Bytes(DOCUMENT.encode()), "admin", chatbot_id=DEFAULT_CHATBOT_ID
    )
    await app.state.tasks.drain()


async def _ask(app: FastAPI, client: AsyncClient, stub: Stub | None) -> QuestionLog:
    app.state.tokenizer = StubTokenizer(app, stub)
    response = await client.post("/api/v1/chat", json={"message": "¿Qué normas hay?"})
    assert response.status_code == 200, response.text
    assert '"error"' not in response.text
    async with app.state.sessionmaker() as session:
        rows: list[QuestionLog] = list(
            await session.scalars(select(QuestionLog).order_by(QuestionLog.id))
        )
    return rows[-1]


async def _full_estimate(app: FastAPI, client: AsyncClient) -> int:
    """Lo que se estima el prompt con las cinco fuentes, con una ventana holgada."""
    await set_config(app, "llm", context_window_tokens=100_000, response_reserve_tokens=100)
    row = await _ask(app, client, None)
    assert row.sources_retrieved == 5
    assert row.prompt_tokens_estimated is not None
    return row.prompt_tokens_estimated


async def _limit(app: FastAPI, limit: int) -> None:
    await set_config(app, "llm", context_window_tokens=limit + 100, response_reserve_tokens=100)


async def test_without_a_window_nothing_is_counted(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    stub = Stub(1)

    row = await _ask(app, client, stub)

    assert stub.counts == []
    assert row.prompt_tokens_tokenizer is None


async def test_a_prompt_that_fits_is_counted_once(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await _index(app)
    full = await _full_estimate(app, client)
    stub = Stub(1.1)

    row = await _ask(app, client, stub)

    assert stub.counts == [math.ceil(1.1 * full)]
    assert row.prompt_tokens_tokenizer == stub.counts[0]
    # La estimación se sigue registrando (la calibración la compara con lo contado).
    assert (row.prompt_tokens_estimated, row.prompt_chars_per_token) == (full, 3.5)
    assert row.sources_retrieved == 5


async def test_a_prompt_that_does_not_fit_is_fitted_again(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, caplog: pytest.LogCaptureFixture
) -> None:
    await _index(app)
    full = await _full_estimate(app, client)
    # Con la estimación cabe justo; el tokenizador cuenta un 60 % más.
    await _limit(app, full)
    stub = Stub(1.6)

    with caplog.at_level(logging.WARNING, logger="app.services.chat"):
        row = await _ask(app, client, stub)

    assert len(stub.counts) >= 2
    assert stub.counts[0] > full
    assert row.prompt_tokens_tokenizer is not None
    assert row.prompt_tokens_tokenizer <= full
    assert row.sources_retrieved < 5
    assert row.prompt_trim == {"sources": 5 - row.sources_retrieved}
    [message] = [r.getMessage() for r in caplog.records if "Prompt ajustado" in r.getMessage()]
    assert f"{row.prompt_tokens_tokenizer} tokens (tokenizador) de {full}" in message
    # Lo que se envía es lo que se contó.
    [*_, prompt] = llm.calls
    assert math.ceil(1.6 * TokenEstimator().messages_tokens(prompt)) == row.prompt_tokens_tokenizer


async def test_room_left_after_trimming_is_used(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await _index(app)
    full = await _full_estimate(app, client)
    limit = math.ceil(full * 0.7)
    await _limit(app, limit)
    estimated_only = await _ask(app, client, Stub(1, fail=True))
    assert estimated_only.prompt_tokens_tokenizer is None
    assert estimated_only.sources_retrieved < 5

    # El tokenizador cuenta la mitad: cabe más documentación.
    stub = Stub(0.5)
    row = await _ask(app, client, stub)

    assert len(stub.counts) >= 2
    assert row.sources_retrieved > estimated_only.sources_retrieved
    assert row.prompt_tokens_tokenizer is not None
    assert row.prompt_tokens_tokenizer <= limit


async def test_counting_stops_after_the_maximum(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, caplog: pytest.LogCaptureFixture
) -> None:
    await _index(app)
    full = await _full_estimate(app, client)
    await _limit(app, full)

    class Growing(Stub):
        """Cuenta cada vez más: nunca cabe."""

        async def count(self, messages: Sequence[ChatMessage]) -> TokenCount:
            self.factor *= 3
            return await super().count(messages)

    stub = Growing(1)
    with caplog.at_level(logging.WARNING, logger="app.services.chat"):
        row = await _ask(app, client, stub)

    assert len(stub.counts) == 3
    assert row.prompt_tokens_tokenizer == stub.counts[-1]
    assert any("se envía igualmente" in r.getMessage() for r in caplog.records)


async def test_a_failing_tokenizer_falls_back_to_the_estimate(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await _index(app)
    full = await _full_estimate(app, client)
    await _limit(app, full)
    estimated_only = await _ask(app, client, None)

    row = await _ask(app, client, Stub(1, fail=True))

    # Igual que sin tokenizador.
    assert row.prompt_tokens_tokenizer is None
    assert row.sources_retrieved == estimated_only.sources_retrieved
    assert row.prompt_tokens_estimated == estimated_only.prompt_tokens_estimated


async def test_the_server_count_is_compared_with_the_tokenizer(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await _index(app)
    full = await _full_estimate(app, client)
    await _limit(app, 2 * full)
    # El tokenizador cuenta la mitad de lo estimado y el servidor, lo mismo que el
    # tokenizador: con la estimación parecería un recorte del servidor; con el tokenizador, no.
    stub = Stub(0.5)
    llm.prompt_tokens = math.ceil(0.5 * full)

    row = await _ask(app, client, stub)

    assert row.prompt_tokens == row.prompt_tokens_tokenizer
    assert row.prompt_trim is None


# --- Prueba de conexión ---------------------------------------------------------------------


class Counting:
    def __init__(self, count: TokenCount) -> None:
        self._count = count

    async def count(self, messages: Sequence[ChatMessage]) -> TokenCount:
        return self._count


async def test_connection_check_counts_with_the_tokenizer() -> None:
    llm = llm_config(token_counter=VLLM, context_window_tokens=8192)

    ok = await _check_tokenizer(llm, Counting(TokenCount(9, 8192)), "El modelo responde")
    assert ok.ok
    assert ok.detail == (
        "El modelo responde. Tokenizador: 9 tokens en el mensaje de prueba; ventana del "
        "servidor: 8192 tokens."
    )

    small = await _check_tokenizer(llm, Counting(TokenCount(9, 4096)), "El modelo responde")
    assert not small.ok
    assert "La ventana configurada (8192) es mayor que la del servidor" in small.detail

    unknown = await _check_tokenizer(llm, Counting(TokenCount(9)), "El modelo responde")
    assert unknown.ok
    assert unknown.detail.endswith("9 tokens en el mensaje de prueba.")

    failing = await _check_tokenizer(llm, Failing(), "El modelo responde")
    assert not failing.ok
    assert (
        failing.detail
        == "El modelo responde. Pero el tokenizador falla: El tokenizador no responde"
    )


class Sequenced(Stub):
    """Cuenta con un factor distinto en cada recuento."""

    def __init__(self, *factors: float) -> None:
        super().__init__(factors[0])
        self._factors = list(factors)

    async def count(self, messages: Sequence[ChatMessage]) -> TokenCount:
        self.factor = self._factors[len(self.counts)]
        return await super().count(messages)


async def test_if_more_context_does_not_fit_the_previous_prompt_is_sent(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    await _index(app)
    full = await _full_estimate(app, client)
    limit = math.ceil(full * 0.7)
    await _limit(app, limit)
    estimated_only = await _ask(app, client, None)

    # Primero sobra sitio; con más documentación, el recuento se dispara.
    stub = Sequenced(0.5, 3)
    row = await _ask(app, client, stub)

    assert len(stub.counts) == 2
    assert stub.counts[1] > limit
    assert row.prompt_tokens_tokenizer == stub.counts[0]
    assert row.sources_retrieved == estimated_only.sources_retrieved


async def test_a_correction_that_leaves_no_room_keeps_the_first_prompt(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, settings: Settings
) -> None:
    # Sin documentos: el prompt es el de sistema y la pregunta. Con la estimación cabe; con
    # la corrección (1 carácter por token), ni eso: se envía el primero, con un aviso.
    question = "¿Qué normas hay?"
    minimal = TokenEstimator().messages_tokens(
        [ChatMessage("system", settings.default_system_prompt), ChatMessage("user", question)]
    )
    await _limit(app, minimal + 5)
    stub = Stub(100)

    row = await _ask(app, client, stub)

    assert stub.counts == [math.ceil(100 * minimal)]
    assert row.prompt_tokens_tokenizer == stub.counts[0]


async def test_connection_check_with_the_tokenizer_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api import config as config_api
    from app.services.llm import FakeLLMClient

    monkeypatch.setattr(config_api, "build_llm_client", lambda *_: FakeLLMClient(0))
    monkeypatch.setattr(config_api, "build_tokenizer", lambda *_: Counting(TokenCount(9)))

    result = await config_api._check_llm(llm_config(token_counter=VLLM), DEFAULT_TLS)

    assert result.ok
    assert "Tokenizador: 9 tokens en el mensaje de prueba." in result.detail
