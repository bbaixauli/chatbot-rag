"""Resumen de cada documento generado por el modelo de lenguaje (#64, nivel 1).

Con `indexing.document_summary` (y el contexto de #62, `indexing.context_prefix`), al indexar
un documento se pide al modelo un resumen de una o dos frases que se añade delante de cada
fragmento en el texto de su vector (`Resumen: …`, ver `preprocess.embedding_text`). Sitúa los
fragmentos que no nombran el tema del documento («este procedimiento», tablas sueltas). El
texto guardado y el que se muestra como fuente no cambian.

El resumen se guarda en el documento con una clave (`summary_key`) que depende del contenido
del documento, del modelo y de la versión del prompt: al reindexarlo sin cambios no se vuelve
a pedir. Si el modelo falla, el documento se indexa sin resumen y queda desactualizado (su
preprocesado no lo incluye), así que «Reindexar desactualizados» lo reintenta.
"""

import hashlib
import logging

from app.core.runtime_config import RuntimeConfig
from app.db.models import Document
from app.services.llm import ChatMessage, LLMError, build_llm_client

logger = logging.getLogger(__name__)

# Cambiarla obliga a regenerar los resúmenes (y deja desactualizados los documentos).
SUMMARY_PROMPT_VERSION = 1
# Del documento se envía el principio: suele bastar para saber de qué trata y cabe en la
# ventana de cualquier modelo.
SUMMARY_SOURCE_CHARS = 12_000
# Un resumen largo haría que todos los fragmentos del documento se parecieran entre sí.
SUMMARY_MAX_CHARS = 400

SUMMARY_PROMPT = """\
Resume el documento en una o dos frases, como mucho 300 caracteres, para que se pueda \
encontrar en una búsqueda: de qué trata, a quién se dirige y para qué sirve. No incluyas \
fechas de firma, códigos de verificación, firmantes ni datos de contacto. Responde solo con \
el resumen, en español, sin comillas ni introducciones."""


class SummaryError(Exception):
    """El modelo no ha podido generar el resumen."""


def summary_model(config: RuntimeConfig) -> str | None:
    """Modelo con el que se resumen los documentos, o `None` si no se resumen."""
    indexing = config.indexing
    if not (indexing.document_summary and indexing.context_prefix):
        return None
    return indexing.summary_llm_model or config.llm.model


def indexed_summary(document: Document) -> str | None:
    """El resumen con el que se indexó el documento, si se indexó con él (lo indica su
    preprocesado)."""
    if document.summary and "resumen=" in (document.preprocessing or ""):
        return document.summary
    return None


def summary_key(sha256: str, model: str) -> str:
    """Identifica un resumen: el contenido del documento, el modelo y la versión del prompt."""
    raw = f"{SUMMARY_PROMPT_VERSION}|{sha256}|{model}"
    return hashlib.sha256(raw.encode()).hexdigest()


def summary_messages(title: str, filename: str, text: str) -> list[ChatMessage]:
    excerpt = text[:SUMMARY_SOURCE_CHARS]
    header = f"Título: {title}" if title == filename else f"Título: {title}\nFichero: {filename}"
    return [ChatMessage("system", SUMMARY_PROMPT), ChatMessage("user", f"{header}\n\n{excerpt}")]


def clean_summary(text: str) -> str:
    """Una sola línea, sin comillas alrededor y como mucho `SUMMARY_MAX_CHARS`."""
    summary = " ".join(text.split()).strip("\"'«»“” ")
    if len(summary) > SUMMARY_MAX_CHARS:
        cut = summary[: SUMMARY_MAX_CHARS - 1].rsplit(" ", 1)[0]
        summary = cut.rstrip(",;:") + "…"
    return summary


async def generate_summary(config: RuntimeConfig, title: str, filename: str, text: str) -> str:
    """Resumen del documento con el modelo configurado (temperatura 0)."""
    model = summary_model(config)
    if model is None:
        raise SummaryError("El resumen de los documentos no está activado")
    llm = config.llm.model_copy(update={"model": model, "temperature": 0.0})
    client = build_llm_client(llm, config.tls)
    parts: list[str] = []
    try:
        async for delta in client.stream_chat(summary_messages(title, filename, text)):
            parts.append(delta)
    except LLMError as exc:
        raise SummaryError(f"No se pudo resumir el documento: {exc}") from exc
    summary = clean_summary("".join(parts))
    if not summary:
        raise SummaryError(f"El modelo «{model}» no ha devuelto ningún resumen")
    return summary
