"""Recuento exacto de los tokens del prompt con el tokenizador del servidor (#104).

La estimación por caracteres (`prompt_budget.py`, calibrada en `token_estimates.py`) no
necesita nada del servidor, pero es una aproximación. Con `llm.token_counter = "vllm"`, el
prompt ya ajustado se cuenta con el endpoint `POST /tokenize` de vLLM, que aplica la plantilla
del chat del modelo: el recuento es el que hará el servidor. Si no cabe (o sobra mucho sitio
tras recortar), el chat corrige la estimación de esa pregunta y lo vuelve a ajustar (ver
`ChatService._fit_counted`).

El endpoint está en la raíz del servidor de vLLM, no en `/v1`: si delante hay un proxy (p. ej.
LiteLLM), `llm.tokenizer_url` debe apuntar al propio vLLM. Si el tokenizador no responde o
falla, el chat sigue con la estimación.
"""

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.runtime_config import ConfigSource, LlmConfig, TlsConfig
from app.core.tls import certificate_error, client_options
from app.services.llm import ChatMessage

logger = logging.getLogger(__name__)

# El recuento se hace antes de llamar al modelo: si tarda, se sigue con la estimación.
TOKENIZE_TIMEOUT_SECONDS = 3.0
# Como mucho un aviso por este intervalo si el tokenizador falla (sería uno por pregunta).
WARNING_INTERVAL_SECONDS = 300.0


class TokenizerError(Exception):
    """El tokenizador no ha respondido o su respuesta no es válida."""


@dataclass(frozen=True, slots=True)
class TokenCount:
    """Tokens del prompt y, si el servidor la indica, su ventana de contexto."""

    tokens: int
    max_model_len: int | None = None


class Tokenizer(Protocol):
    async def count(self, messages: Sequence[ChatMessage]) -> TokenCount:
        """Tokens que ocupan los mensajes con la plantilla del chat."""
        ...


def tokenizer_url(config: LlmConfig) -> str:
    """Dirección base del tokenizador: la configurada o la del modelo sin `/v1`."""
    url = (config.tokenizer_url or config.base_url).rstrip("/")
    return url.removesuffix("/v1")


class VllmTokenizer:
    """Cliente del endpoint `POST /tokenize` de vLLM con los mensajes del chat."""

    def __init__(
        self,
        url: str,
        tls: TlsConfig,
        *,
        timeout: float = TOKENIZE_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._endpoint = f"{url.rstrip('/')}/tokenize"
        self._timeout = timeout
        self._transport = transport
        self._strict_x509 = tls.strict_x509
        self._proxy = tls.proxy
        # Certificados y proxy de salida (#89, #161).
        self._options = client_options(
            httpx, tls.ca_certs, tls.strict_x509, tls.proxy, transport=transport
        )

    @property
    def endpoint(self) -> str:
        return self._endpoint

    async def count(self, messages: Sequence[ChatMessage]) -> TokenCount:
        payload = {
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            # Como al generar la respuesta: la plantilla añade el inicio del turno del modelo.
            "add_generation_prompt": True,
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport, **self._options
            ) as client:
                response = await client.post(self._endpoint, json=payload)
                response.raise_for_status()
                data: Any = response.json()
        except httpx.HTTPStatusError as exc:
            raise TokenizerError(
                f"El tokenizador ({self._endpoint}) responde {exc.response.status_code}: "
                f"{exc.response.text[:200]}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            certificate = await certificate_error(
                exc, self._strict_x509, url=self._endpoint, proxy=self._proxy
            )
            detail = certificate or str(exc)
            raise TokenizerError(
                f"No se pudo contar con el tokenizador ({self._endpoint}): "
                f"{detail or type(exc).__name__}"
            ) from exc
        count = data.get("count") if isinstance(data, dict) else None
        if not isinstance(count, int) or count < 0:
            raise TokenizerError(
                f"El tokenizador ({self._endpoint}) no ha devuelto el número de tokens (`count`)"
            )
        max_model_len = data.get("max_model_len")
        return TokenCount(count, max_model_len if isinstance(max_model_len, int) else None)


def build_tokenizer(config: LlmConfig, tls: TlsConfig) -> Tokenizer | None:
    """El tokenizador configurado, o `None` si el prompt solo se estima."""
    if config.provider != "openai" or config.token_counter != "vllm":  # noqa: S105
        return None
    return VllmTokenizer(tokenizer_url(config), tls)


class ConfigurableTokenizer:
    """Tokenizador que sigue la configuración vigente. `current()` es `None` si se estima.

    Los fallos no interrumpen el chat: `count` devuelve `None` y se avisa en el log (como
    mucho una vez cada `WARNING_INTERVAL_SECONDS`).
    """

    def __init__(self, source: ConfigSource, clock: Any = time.monotonic) -> None:
        self._source = source
        self._clock = clock
        self._config: tuple[LlmConfig, TlsConfig] | None = None
        self._tokenizer: Tokenizer | None = None
        self._warned_at: float | None = None

    def current(self) -> Tokenizer | None:
        current = self._source.current
        config = (current.llm, current.tls)
        if config != self._config:
            self._tokenizer = build_tokenizer(*config)
            self._config = config
        return self._tokenizer

    async def count(self, tokenizer: Tokenizer, messages: Sequence[ChatMessage]) -> int | None:
        """Tokens de los mensajes, o `None` si el tokenizador falla."""
        try:
            return (await tokenizer.count(messages)).tokens
        except TokenizerError as exc:
            now = self._clock()
            if self._warned_at is None or now - self._warned_at >= WARNING_INTERVAL_SECONDS:
                self._warned_at = now
                logger.warning("%s; se usa la estimación del tamaño del prompt", exc)
            return None
