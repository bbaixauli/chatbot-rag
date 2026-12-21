"""Modelos disponibles para los campos de modelo de la configuración.

`POST /admin/config/{grupo}/models` pide la lista al servidor del grupo con los valores del
formulario (completados con los guardados), sin guardarlos, como la prueba de conexión:

- `llm`: su servidor.
- `embeddings` y `ocr`: el suyo o, sin URL propia, el del modelo de lenguaje (igual con la
  clave).
- `indexing` (modelo de los resúmenes) y `audit` (modelo de la revisión): el del modelo de
  lenguaje, porque esos modelos se usan en su servidor.

Los fallos no son errores HTTP: la respuesta trae la lista vacía y el motivo, y la
administración deja escribir el nombre a mano.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Request, status
from pydantic import BaseModel

from app.api.config import store_of
from app.core.auth import AdminDep
from app.core.runtime_config import LlmConfig, RuntimeConfig
from app.services.llm import api_key_value
from app.services.model_list import ModelListError, ModelServer, list_models

router = APIRouter(prefix="/admin/config", tags=["admin"])
logger = logging.getLogger(__name__)

# Grupos con algún campo de modelo.
MODEL_GROUPS = ("llm", "embeddings", "ocr", "indexing", "audit")
FAKE_PROVIDER = "fake"


class ModelsOut(BaseModel):
    models: list[str]
    # Servidor al que se ha pedido la lista (`None`: el proveedor simulado).
    server: str | None = None
    # Por qué no hay lista (el campo se escribe a mano).
    detail: str | None = None


def _text(body: dict[str, Any], name: str, current: str | None) -> str | None:
    """Valor del formulario si se envía (vacío: ninguno); si no, el guardado."""
    if name not in body:
        return current
    value = body[name]
    return value.strip() or None if isinstance(value, str) else None


def _secret(body: dict[str, Any], name: str, current: str | None) -> str | None:
    """Secreto escrito en el formulario, el guardado o ninguno si se quita."""
    value = body.get(name)
    if isinstance(value, str) and value:
        return value
    if name in (body.get("clear_secrets") or []):
        return None
    return current


def _own_secret(config: Any) -> str | None:
    key = getattr(config, "api_key", None)
    return key.get_secret_value() if key else None


def _llm_server(llm: LlmConfig, body: dict[str, Any] | None = None) -> ModelServer:
    if body is None:
        if llm.provider == FAKE_PROVIDER:
            return ModelServer(None, None)
        return ModelServer(llm.base_url, api_key_value(llm))
    if _text(body, "provider", llm.provider) == FAKE_PROVIDER:
        return ModelServer(None, None)
    return ModelServer(
        _text(body, "base_url", llm.base_url) or "", _secret(body, "api_key", _own_secret(llm))
    )


def model_server(group: str, config: RuntimeConfig, body: dict[str, Any]) -> ModelServer:
    """Servidor del que salen los modelos del grupo, con los valores del formulario.

    Lanza `ModelListError` si el grupo no usa un servidor (embeddings locales)."""
    llm = config.llm
    if group == "llm":
        return _llm_server(llm, body)
    if group == "embeddings":
        embeddings = config.embeddings
        provider = _text(body, "provider", embeddings.provider)
        if provider == "local":
            raise ModelListError(
                "Los embeddings locales no tienen servidor: escribe el nombre del modelo."
            )
        if provider == FAKE_PROVIDER:
            return ModelServer(None, None)
        return _with_fallback(body, embeddings.base_url, _own_secret(embeddings), llm)
    if group == "ocr":
        ocr = config.ocr
        return _with_fallback(body, ocr.base_url, _own_secret(ocr), llm)
    return _llm_server(llm)


def _with_fallback(
    body: dict[str, Any], base_url: str | None, api_key: str | None, llm: LlmConfig
) -> ModelServer:
    """Servidor propio del grupo o, sin URL o clave propias, los del modelo de lenguaje."""
    own_url = _text(body, "base_url", base_url)
    own_key = _secret(body, "api_key", api_key)
    if not own_url:
        server = _llm_server(llm)
        return ModelServer(server.base_url, own_key or server.api_key)
    return ModelServer(own_url, own_key or api_key_value(llm))


@router.post("/{group}/models", response_model=ModelsOut)
async def available_models(
    group: str,
    body: Annotated[dict[str, Any], Body()],
    _admin: AdminDep,
    request: Request,
) -> ModelsOut:
    """Modelos del servidor del grupo para elegir en el formulario."""
    if group not in MODEL_GROUPS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Este grupo no tiene campos de modelo")
    config = store_of(request).current
    try:
        server = model_server(group, config, body)
        models = await list_models(server, config.tls)
    except ModelListError as exc:
        return ModelsOut(models=[], detail=str(exc))
    except Exception as exc:
        logger.info("Lista de modelos de «%s» fallida", group, exc_info=True)
        return ModelsOut(models=[], detail=str(exc) or type(exc).__name__)
    if not models:
        return ModelsOut(
            models=[], server=server.base_url, detail="El servidor no ofrece ningún modelo."
        )
    return ModelsOut(models=models, server=server.base_url)
