"""OCR de las páginas escaneadas y de las imágenes con un modelo con visión (#142).

Con `ocr.enabled`, al indexar un PDF se buscan las páginas con poco texto (menos de
`ocr.min_chars` caracteres: escaneadas, o con solo el sello de firma electrónica añadido como
texto). Cada una se convierte en imagen y la transcribe el modelo, por la API de chat compatible
con OpenAI (la imagen va en el mensaje, en base64), como admiten vLLM y LiteLLM. El texto
reconocido sustituye al de la página y se trocea e indexa como el resto, así que las citas
siguen indicando la página. Las imágenes (PNG, JPG, TIFF de una o varias páginas y WebP) se
reconocen enteras; si tienen una sola página, sus citas no indican página.

Lo reconocido se guarda en el documento (página → texto) con una clave que depende del
contenido, el modelo, el prompt y la resolución: al reindexarlo sin cambios no se vuelve a
pedir. Si el modelo falla con alguna página, el documento se indexa con lo que se haya podido
leer y queda desactualizado (su preprocesado no incluye el OCR), así que «Reindexar
desactualizados» lo reintenta.
"""

import asyncio
import base64
import hashlib
import io
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import openai
import pymupdf
from openai import AsyncOpenAI
from PIL import Image

from app.core.runtime_config import RuntimeConfig
from app.core.tls import certificate_error
from app.db.models import Document, DocumentKind
from app.services.ingestion.parsers import Section, clean_text
from app.services.llm import NO_API_KEY, http_client

logger = logging.getLogger(__name__)

# Cambiarla obliga a volver a reconocer las páginas (y deja desactualizados los documentos).
OCR_PROMPT_VERSION = 1
# Una página densa en Markdown cabe de sobra.
OCR_MAX_TOKENS = 4096
# Páginas que se envían a la vez al modelo por documento.
OCR_CONCURRENCY = 2
# Respuesta acordada para una página sin texto.
NO_TEXT = "[sin texto]"
# Las imágenes más grandes se reducen (lado mayor, en píxeles): bastan para leerlas y no
# disparan el coste del modelo (los tokens de una imagen crecen con su tamaño).
MAX_IMAGE_SIDE = 2000

OCR_PROMPT = f"""\
Transcribe todo el texto de la imagen, que es una página de un documento, tal como aparece y \
en su idioma original (normalmente español o inglés). Respeta el orden de lectura, los \
títulos, los párrafos y las listas, y escribe las tablas como tablas de Markdown. No resumas, \
no traduzcas, no corrijas ni añadas nada, y no describas imágenes, firmas manuscritas ni \
logotipos. Responde solo con el texto, sin introducciones ni comentarios. Si la página no \
tiene texto, responde exactamente {NO_TEXT}"""

_FENCE = re.compile(r"^```[a-zA-Z]*\n(.*?)\n?```$", re.DOTALL)


class OcrError(Exception):
    """El modelo no ha podido transcribir una página."""


def ocr_model(config: RuntimeConfig) -> str | None:
    """Modelo con el que se reconocen las páginas, o `None` si el OCR no está activado."""
    if not config.ocr.enabled:
        return None
    return config.ocr.model or config.llm.model


def ocr_fingerprint(config: RuntimeConfig) -> str | None:
    """Modelo, prompt, resolución y umbral del OCR, abreviados para la firma del
    preprocesado; `None` si no está activado."""
    model = ocr_model(config)
    if model is None:
        return None
    digest = hashlib.sha256(f"{model}|{config.ocr.dpi}".encode()).hexdigest()[:8]
    return f"p{OCR_PROMPT_VERSION}-{digest}-{config.ocr.min_chars}"


def ocr_key(sha256: str, model: str, dpi: int) -> str:
    """Identifica lo reconocido: el contenido del documento, el modelo, el prompt y la
    resolución (el umbral solo decide qué páginas se reconocen)."""
    raw = f"{OCR_PROMPT_VERSION}|{sha256}|{model}|{dpi}"
    return hashlib.sha256(raw.encode()).hexdigest()


def image_frames(path: Path) -> int:
    """Páginas de una imagen (un TIFF puede tener varias). `OcrError` si no se puede leer."""
    try:
        with Image.open(path) as image:
            return int(getattr(image, "n_frames", 1))
    except (OSError, Image.DecompressionBombError) as exc:
        raise OcrError(f"No se puede leer la imagen: {exc}") from exc


def sparse_pages(path: Path, kind: DocumentKind, min_chars: int) -> list[int]:
    """Páginas (desde 1) con menos de `min_chars` caracteres de texto: en una imagen, todas."""
    if kind is DocumentKind.IMAGE:
        return list(range(1, image_frames(path) + 1))
    if kind is not DocumentKind.PDF:
        return []
    with pymupdf.open(path) as pdf:  # type: ignore[no-untyped-call]
        return [
            number
            for number, page in enumerate(pdf, start=1)
            if len(clean_text(page.get_text("text"))) < min_chars
        ]


def render_image(path: Path, page: int) -> bytes:
    """Una página (desde 1) de una imagen en PNG, reducida a `MAX_IMAGE_SIDE` si es mayor."""
    try:
        with Image.open(path) as image:
            image.seek(page - 1)
            frame = image.convert("RGB")
            frame.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            output = io.BytesIO()
            frame.save(output, "PNG")
            return output.getvalue()
    except (OSError, EOFError, Image.DecompressionBombError) as exc:
        raise OcrError(f"No se puede leer la página {page} de la imagen: {exc}") from exc


def render_page(path: Path, page: int, dpi: int, kind: DocumentKind = DocumentKind.PDF) -> bytes:
    """Imagen PNG de una página (desde 1)."""
    if kind is DocumentKind.IMAGE:
        return render_image(path, page)
    with pymupdf.open(path) as pdf:  # type: ignore[no-untyped-call]
        pixmap = pdf[page - 1].get_pixmap(dpi=dpi)
        png: bytes = pixmap.tobytes("png")
        return png


def clean_transcription(text: str) -> str:
    """El texto reconocido, sin el bloque de código con que lo envuelven algunos modelos; vacío
    si la página no tiene texto."""
    text = text.strip()
    if match := _FENCE.match(text):
        text = match.group(1).strip()
    if text.strip("«»\"'. ").lower() in (NO_TEXT, NO_TEXT.strip("[]")):
        return ""
    return clean_text(text)


# Texto de la página de «Probar conexión».
SAMPLE_TEXT = "Prueba de OCR: solicitud de ayudas 2026"


def sample_page() -> bytes:
    """Imagen PNG de una página con `SAMPLE_TEXT`, para probar el modelo."""
    with pymupdf.open() as pdf:  # type: ignore[no-untyped-call]
        page = pdf.new_page(width=420, height=120)
        page.insert_text((24, 64), SAMPLE_TEXT, fontsize=16)
        png: bytes = page.get_pixmap(dpi=150).tobytes("png")
        return png


class Transcriber(Protocol):
    async def transcribe(self, png: bytes) -> str:
        """Texto de la imagen de una página (sin limpiar)."""
        ...


class VisionTranscriber:
    """Transcripción con un modelo con visión por la API de chat compatible con OpenAI."""

    def __init__(self, config: RuntimeConfig, client: AsyncOpenAI | None = None) -> None:
        ocr, llm = config.ocr, config.llm
        self.model = ocr.model or llm.model
        self._base_url = ocr.base_url or llm.base_url
        self._strict_x509 = config.tls.strict_x509
        self._proxy = config.tls.proxy
        api_key = ocr.api_key or llm.api_key
        self._client = client or AsyncOpenAI(
            base_url=self._base_url,
            api_key=api_key.get_secret_value() if api_key else NO_API_KEY,
            timeout=llm.timeout_seconds,
            max_retries=llm.max_retries,
            http_client=http_client(config.tls),
        )

    async def transcribe(self, png: bytes) -> str:
        image = f"data:image/png;base64,{base64.b64encode(png).decode()}"
        try:
            response = await self._client.chat.completions.create(
                model=self.model,
                temperature=0,
                max_tokens=OCR_MAX_TOKENS,
                messages=[
                    {"role": "system", "content": OCR_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Transcribe esta página."},
                            {"type": "image_url", "image_url": {"url": image}},
                        ],
                    },
                ],
            )
        except openai.OpenAIError as exc:
            detail = await certificate_error(
                exc, self._strict_x509, url=self._base_url, proxy=self._proxy
            )
            raise OcrError(
                f"El modelo «{self.model}» no ha podido reconocer el texto: {detail or exc}"
            ) from exc
        if not response.choices:
            raise OcrError(f"El modelo «{self.model}» no ha devuelto ningún texto")
        return response.choices[0].message.content or ""


class FakeTranscriber:
    """OCR simulado y determinista (con el modelo simulado, `llm.provider = "fake"`)."""

    model = "fake"
    TEXT = "Texto reconocido por OCR: el escaneado regula las ayudas al estudio."

    async def transcribe(self, png: bytes) -> str:
        if not png.startswith(b"\x89PNG"):
            raise OcrError("La imagen no es un PNG")
        return self.TEXT


def build_transcriber(config: RuntimeConfig) -> Transcriber:
    """El modelo configurado (el simulado si el del chat lo es y el OCR no tiene URL propia)."""
    if config.llm.provider == "fake" and not config.ocr.base_url:
        return FakeTranscriber()
    return VisionTranscriber(config)


@dataclass(slots=True)
class OcrResult:
    """Secciones con el texto reconocido y cómo ha ido el OCR."""

    sections: list[Section]
    # Páginas con poco texto: las que se reconocen si el OCR está activado.
    candidates: int = 0
    # Texto reconocido de cada página («3» → texto; vacío: sin texto).
    texts: dict[str, str] = field(default_factory=dict)
    # Si se han reconocido todas las páginas que tocaba (el documento lo incluye en su
    # preprocesado; si no, queda desactualizado para reintentarlo).
    applied: bool = False
    error: str | None = None


def with_recognized_text(sections: Sequence[Section], texts: dict[str, str]) -> list[Section]:
    """Las secciones con el texto reconocido de cada página («3» → texto) en lugar del suyo
    (las páginas en las que no se reconoció texto conservan el suyo)."""
    by_page = {s.page: s for s in sections if s.page is not None}
    for page, text in texts.items():
        if text:
            by_page[int(page)] = Section(text=text, page=int(page))
    return [by_page[p] for p in sorted(by_page)] + [s for s in sections if s.page is None]


def indexed_ocr_text(document: Document) -> dict[str, str]:
    """El texto reconocido con el que se indexó el documento (vacío si no se usó)."""
    return (document.ocr_text or {}) if document.ocr_recognized else {}


async def apply_ocr(
    config: RuntimeConfig,
    path: Path,
    kind: DocumentKind,
    sections: Sequence[Section],
    transcriber: Transcriber,
    cached: dict[str, str] | None = None,
) -> OcrResult:
    """Sustituye el texto de las páginas con poco texto por el que reconoce el modelo.

    `cached` es lo reconocido la vez anterior con la misma clave (`ocr_key`): esas páginas
    no se vuelven a enviar. Sin el OCR activado, solo se cuentan las páginas candidatas."""
    ocr = config.ocr
    if kind is DocumentKind.IMAGE and ocr_model(config) is None:
        return OcrResult(list(sections))
    try:
        candidates = await asyncio.to_thread(sparse_pages, path, kind, ocr.min_chars)
    except OcrError as exc:
        return OcrResult(list(sections), error=str(exc))
    result = OcrResult(list(sections), candidates=len(candidates))
    if not candidates or ocr_model(config) is None:
        return result
    pages = candidates[: ocr.max_pages]
    texts = {str(p): cached[str(p)] for p in pages if cached and str(p) in cached}
    failed: dict[int, str] = {}
    semaphore = asyncio.Semaphore(OCR_CONCURRENCY)

    async def recognize(page: int) -> None:
        async with semaphore:
            try:
                png = await asyncio.to_thread(render_page, path, page, ocr.dpi, kind)
                texts[str(page)] = clean_transcription(await transcriber.transcribe(png))
            except OcrError as exc:
                failed[page] = str(exc)

    await asyncio.gather(*(recognize(p) for p in pages if str(p) not in texts))

    result.sections = with_recognized_text(
        sections, {p: texts[p] for p in map(str, pages) if p in texts}
    )
    if kind is DocumentKind.IMAGE and len(candidates) == 1:
        # Una imagen de una sola página: sus citas no indican página.
        result.sections = [Section(text=s.text, heading=s.heading) for s in result.sections]
    result.texts = {p: texts[p] for p in sorted(texts, key=int)}
    result.applied = not failed
    problems = []
    if failed:
        numbers = ", ".join(str(p) for p in sorted(failed)[:5])
        more = "…" if len(failed) > 5 else ""
        problems.append(
            f"No se pudo reconocer el texto de {len(failed)} "
            f"{'página' if len(failed) == 1 else 'páginas'} (pág. {numbers}{more}): "
            f"{failed[min(failed)]}"
        )
        logger.warning("OCR incompleto de %s: %s", path.name, problems[-1])
    if skipped := len(candidates) - len(pages):
        problems.append(
            f"Solo se reconocen {ocr.max_pages} páginas por documento: "
            f"{skipped} {'queda' if skipped == 1 else 'quedan'} sin reconocer"
        )
    result.error = ". ".join(problems) or None
    return result
