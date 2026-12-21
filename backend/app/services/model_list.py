"""Modelos que ofrece un servidor compatible con OpenAI (LiteLLM, vLLM, Ollama…).

Se piden con `GET /v1/models`, que LiteLLM responde con las claves normales (no hace falta
acceso a su administración). La lista no dice para qué sirve cada modelo (chat, embeddings,
visión): se devuelven todos.
"""

from dataclasses import dataclass

import openai

from app.core.runtime_config import TlsConfig
from app.core.tls import certificate_error
from app.services.llm import NO_API_KEY, http_client

# Tiempo máximo de la petición (sin reintentos: la lista se puede volver a pedir).
MODEL_LIST_TIMEOUT_SECONDS = 20.0
# Lo que «ofrece» el proveedor simulado (los modelos por defecto y uno con visión).
FAKE_MODELS = ("bge-m3", "llama3.1", "qwen2.5-vl")


class ModelListError(Exception):
    """El servidor no ha devuelto la lista de modelos."""


@dataclass(frozen=True, slots=True)
class ModelServer:
    """Servidor al que se piden los modelos; `base_url` vacía: el proveedor simulado."""

    base_url: str | None
    api_key: str | None


async def list_models(server: ModelServer, tls: TlsConfig) -> list[str]:
    """Nombres de los modelos del servidor, sin repetir y por orden alfabético."""
    if server.base_url is None:
        return sorted(FAKE_MODELS)
    if not server.base_url.startswith(("http://", "https://")):
        raise ModelListError("La dirección del servidor debe empezar por http:// o https://")
    client = openai.AsyncOpenAI(
        base_url=server.base_url,
        api_key=server.api_key or NO_API_KEY,
        timeout=MODEL_LIST_TIMEOUT_SECONDS,
        max_retries=0,
        http_client=http_client(tls),
    )
    try:
        async with client:
            page = await client.models.list()
            ids = {model.id for model in page.data if model.id}
    except openai.APIStatusError as exc:
        raise ModelListError(
            f"El servidor ({server.base_url}) responde {exc.status_code} al pedir los "
            f"modelos: {exc.message}"
        ) from exc
    except openai.OpenAIError as exc:
        detail = await certificate_error(exc, tls.strict_x509, url=server.base_url, proxy=tls.proxy)
        raise ModelListError(
            f"No se pudo pedir la lista de modelos a {server.base_url}: "
            f"{detail or str(exc) or type(exc).__name__}"
        ) from exc
    return sorted(ids, key=str.casefold)
