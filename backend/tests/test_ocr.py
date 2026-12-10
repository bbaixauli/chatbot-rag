"""OCR de las páginas escaneadas con un modelo con visión (#142)."""

import io
import json
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from openai import AsyncOpenAI
from PIL import Image
from pydantic import SecretStr

from app.core.config import Settings
from app.core.runtime_config import RuntimeConfig
from app.db.models import Document, DocumentKind
from app.diagnose import diagnose_document
from app.evaluation import documents_from_app
from app.services.ingestion.parsers import Section
from app.services.ocr import (
    FakeTranscriber,
    OcrError,
    VisionTranscriber,
    apply_ocr,
    build_transcriber,
    clean_transcription,
    ocr_fingerprint,
    ocr_model,
    sample_page,
    sparse_pages,
)
from app.services.web import WebFetcher
from tests.conftest import set_config
from tests.factories import make_pdf
from tests.web_server import Server

URL = "/api/v1/admin/documents"
LONG = (
    "Las ayudas se solicitan en la sede electrónica antes del 31 de marzo de cada año, con el "
    "formulario de solicitud y la documentación que indican las bases."
)
STAMP = "Firmado: 12345"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


class Scripted:
    """Modelo del OCR de prueba: cuenta las páginas que recibe y falla con las de `fail`
    (por orden de llegada, desde 1)."""

    model = "vision-test"

    def __init__(
        self, text: str = "Texto escaneado de la convocatoria", fail: frozenset[int] = frozenset()
    ):
        self.text = text
        self.fail = fail
        self.calls = 0

    async def transcribe(self, png: bytes) -> str:
        self.calls += 1
        assert png.startswith(b"\x89PNG")
        if self.calls in self.fail:
            raise OcrError("El modelo «vision-test» no responde")
        return f"```markdown\n{self.text} {self.calls}\n```"


class Blank:
    """Modelo del OCR de prueba que no encuentra texto."""

    model = "vision-test"

    async def transcribe(self, png: bytes) -> str:
        return "[sin texto]"


def use(app: FastAPI, transcriber: Any) -> None:
    app.state.documents.transcriber = lambda _config: transcriber


async def upload(app: FastAPI, admin: AsyncClient, tmp_path: Path, pages: list[str]) -> str:
    data = make_pdf(tmp_path / "escaneado.pdf", pages).read_bytes()
    response = await admin.post(URL, files=[("files", ("escaneado.pdf", data))])
    assert response.status_code == 200, response.text
    await app.state.tasks.drain()
    document_id: str = response.json()[0]["document"]["id"]
    return document_id


async def get(admin: AsyncClient, document_id: str) -> dict[str, Any]:
    response = await admin.get(f"{URL}/{document_id}")
    document: dict[str, Any] = response.json()
    return document


async def reindex(app: FastAPI, admin: AsyncClient, document_id: str) -> dict[str, Any]:
    assert (await admin.post(f"{URL}/{document_id}/reindex")).status_code == 202
    await app.state.tasks.drain()
    return await get(admin, document_id)


async def chunk_texts(app: FastAPI, document_id: str) -> list[str]:
    return [c.text for c in await app.state.vector_store.document_chunks(document_id)]


# --- Piezas -------------------------------------------------------------------------------


def test_transcriptions_are_cleaned() -> None:
    assert clean_transcription("```markdown\n# Bases\n\nTexto  con   espacios\n```") == (
        "# Bases\n\nTexto con espacios"
    )
    assert clean_transcription("```\nSin lenguaje\n```") == "Sin lenguaje"
    for empty in ("[sin texto]", " «[sin texto]». ", "Sin texto", "", "   "):
        assert clean_transcription(empty) == "", empty


def test_model_and_fingerprint_follow_the_configuration(settings: Settings) -> None:
    settings.llm_model = "chat"
    config = RuntimeConfig.from_settings(settings)
    assert ocr_model(config) is None
    assert ocr_fingerprint(config) is None
    enabled = config.replace_group("ocr", config.ocr.model_copy(update={"enabled": True}))
    assert ocr_model(enabled) == "chat"
    fingerprint = ocr_fingerprint(enabled)
    assert fingerprint is not None
    assert fingerprint.startswith("p1-")
    assert fingerprint.endswith("-100")
    other = enabled.replace_group("ocr", enabled.ocr.model_copy(update={"model": "vision"}))
    assert ocr_model(other) == "vision"
    assert ocr_fingerprint(other) != fingerprint
    assert isinstance(build_transcriber(enabled), FakeTranscriber)


def test_sparse_pages_and_sample(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "a.pdf", [LONG, "", STAMP, LONG])
    assert sparse_pages(pdf, DocumentKind.PDF, 100) == [2, 3]
    assert sparse_pages(pdf, DocumentKind.PDF, 0) == []
    assert sparse_pages(pdf, DocumentKind.MARKDOWN, 100) == []
    assert sample_page().startswith(b"\x89PNG")


async def test_pages_keep_their_text_when_nothing_is_recognized(
    tmp_path: Path, settings: Settings
) -> None:
    config = RuntimeConfig.from_settings(settings)
    config = config.replace_group("ocr", config.ocr.model_copy(update={"enabled": True}))
    pdf = make_pdf(tmp_path / "a.pdf", [STAMP, LONG])
    sections = [Section(STAMP, page=1), Section(LONG, page=2)]

    result = await apply_ocr(config, pdf, DocumentKind.PDF, sections, Blank())

    assert result.applied
    assert result.texts == {"1": ""}
    assert [s.text for s in result.sections] == [STAMP, LONG]


async def test_vision_requests(settings: Settings) -> None:
    requests: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(json.loads(request.content))
        if len(requests) == 2:
            return httpx2.Response(500, json={"error": {"message": "sin GPU"}})
        return httpx2.Response(
            200,
            json={
                "id": "1",
                "object": "chat.completion",
                "created": 0,
                "model": "vision",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Bases de la convocatoria"},
                    }
                ],
            },
        )

    settings.ocr_model = "vision"
    config = RuntimeConfig.from_settings(settings)
    client = AsyncOpenAI(
        base_url="http://vllm/v1",
        api_key="x",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    transcriber = VisionTranscriber(config, client)

    assert await transcriber.transcribe(b"\x89PNGimagen") == "Bases de la convocatoria"
    [request] = requests
    assert request["model"] == "vision"
    assert request["temperature"] == 0
    system, user = request["messages"]
    assert system["content"].startswith("Transcribe todo el texto de la imagen")
    image = user["content"][1]["image_url"]["url"]
    assert image.startswith("data:image/png;base64,iVBOR")

    with pytest.raises(OcrError, match="El modelo «vision» no ha podido reconocer el texto"):
        await transcriber.transcribe(b"\x89PNGimagen")


# --- Indexación ---------------------------------------------------------------------------


async def test_scanned_pdf_without_ocr_explains_how_to_enable_it(
    app: FastAPI, admin: AsyncClient, tmp_path: Path
) -> None:
    document_id = await upload(app, admin, tmp_path, [""])

    document = await get(admin, document_id)
    assert document["status"] == "error"
    assert "Activa el OCR en Administración → Configuración → OCR" in document["error"]
    assert document["ocr_pages"] == 1
    assert document["ocr_recognized"] == 0


async def test_scanned_and_sparse_pages_are_recognized(
    app: FastAPI, admin: AsyncClient, tmp_path: Path
) -> None:
    model = Scripted()
    use(app, model)
    await set_config(app, "ocr", enabled=True)
    document_id = await upload(app, admin, tmp_path, [LONG, "", STAMP])

    document = await get(admin, document_id)
    assert document["status"] == "ready", document["error"]
    assert (document["ocr_pages"], document["ocr_recognized"], document["ocr_error"]) == (
        2,
        2,
        None,
    )
    assert not document["outdated"]
    assert "ocr=p1-" in (await app.state.documents.get(document_id)).preprocessing
    texts = "\n".join(await chunk_texts(app, document_id))
    assert LONG[:80] in texts  # (el PDF de prueba corta la línea al ancho de la página)
    assert "Texto escaneado de la convocatoria" in texts
    assert STAMP not in texts  # su página se sustituye por lo reconocido
    assert "```" not in texts
    assert model.calls == 2

    # Al reindexar no se vuelve a pedir: se usa lo reconocido.
    await reindex(app, admin, document_id)
    assert model.calls == 2
    # Con otro modelo, sí.
    await set_config(app, "ocr", model="otro-modelo")
    assert (await get(admin, document_id))["outdated"]
    await reindex(app, admin, document_id)
    assert model.calls == 4

    # El diagnóstico usa lo reconocido, sin volver a pedirlo.
    stored = await app.state.documents.get(document_id)
    report = await diagnose_document(
        stored,
        app.state.settings,
        app.state.config.current,
        app.state.vector_store,
        app.state.embeddings,
    )
    assert report.ok, report.problems
    assert model.calls == 4
    [source] = await documents_from_app(app.state.settings)
    assert set(source.ocr_text) == {"2", "3"}
    assert all(text.startswith("Texto escaneado") for text in source.ocr_text.values())

    # Sin OCR, queda desactualizado y al reindexarlo vuelve a su texto.
    await set_config(app, "ocr", enabled=False)
    assert (await get(admin, document_id))["outdated"]
    document = await reindex(app, admin, document_id)
    assert document["ocr_recognized"] == 0
    assert STAMP in "\n".join(await chunk_texts(app, document_id))


async def test_failures_leave_the_document_outdated(
    app: FastAPI, admin: AsyncClient, tmp_path: Path
) -> None:
    use(app, Scripted(fail=frozenset({2})))
    await set_config(app, "ocr", enabled=True)
    document_id = await upload(app, admin, tmp_path, [LONG, "", ""])

    document = await get(admin, document_id)
    assert document["status"] == "ready"
    assert document["ocr_recognized"] == 1
    assert "No se pudo reconocer el texto de 1 página" in document["ocr_error"]
    assert "El modelo «vision-test» no responde" in document["ocr_error"]
    assert document["outdated"]

    # Se reintenta solo la página que faltaba.
    retry = Scripted()
    use(app, retry)
    response = await admin.post(f"{URL}/reindex-outdated")
    assert response.json() == {"scheduled": 1}
    await app.state.tasks.drain()
    document = await get(admin, document_id)
    assert (document["ocr_recognized"], document["ocr_error"], document["outdated"]) == (
        2,
        None,
        False,
    )
    assert retry.calls == 1


async def test_a_fully_scanned_pdf_fails_if_the_model_does(
    app: FastAPI, admin: AsyncClient, tmp_path: Path
) -> None:
    use(app, Scripted(fail=frozenset({1})))
    await set_config(app, "ocr", enabled=True)
    document_id = await upload(app, admin, tmp_path, [""])

    document = await get(admin, document_id)
    assert document["status"] == "error"
    assert "no contiene texto extraíble" in document["error"]
    assert "El modelo «vision-test» no responde" in document["error"]
    assert "El modelo «vision-test» no responde" in document["ocr_error"]


async def test_page_limit(app: FastAPI, admin: AsyncClient, tmp_path: Path) -> None:
    model = Scripted()
    use(app, model)
    await set_config(app, "ocr", enabled=True, max_pages=2)
    document_id = await upload(app, admin, tmp_path, ["", "", ""])

    document = await get(admin, document_id)
    assert document["status"] == "ready"
    assert model.calls == 2
    assert document["ocr_error"] == (
        "Solo se reconocen 2 páginas por documento: 1 queda sin reconocer"
    )
    # Reintentarlo no lo arreglaría: no queda desactualizado.
    assert not document["outdated"]


async def test_enabling_ocr_marks_pdfs_indexed_before_it(
    app: FastAPI, admin: AsyncClient, tmp_path: Path
) -> None:
    document_id = await upload(app, admin, tmp_path, [LONG])
    async with app.state.sessionmaker() as session:
        (await session.get(Document, document_id)).ocr_pages = None
        await session.commit()
    assert not (await get(admin, document_id))["outdated"]

    await set_config(app, "ocr", enabled=True)
    assert (await get(admin, document_id))["outdated"]
    document = await reindex(app, admin, document_id)
    assert (document["ocr_pages"], document["outdated"]) == (0, False)


# --- Administración -----------------------------------------------------------------------


async def test_connection_check(app: FastAPI, admin: AsyncClient) -> None:
    ok = (await admin.post("/api/v1/admin/config/ocr/test", json={"enabled": True})).json()
    assert ok["ok"] is True
    assert f"«{FakeTranscriber.TEXT[:20]}" in ok["detail"]

    use(app, Scripted(fail=frozenset({1})))
    failed = (await admin.post("/api/v1/admin/config/ocr/test", json={})).json()
    assert failed == {"ok": False, "detail": "El modelo «vision-test» no responde"}

    use(app, Blank())
    empty = (await admin.post("/api/v1/admin/config/ocr/test", json={})).json()
    assert empty == {"ok": False, "detail": "El modelo «vision-test» no ha reconocido ningún texto"}

    group = (await admin.get("/api/v1/admin/config")).json()["groups"]["ocr"]
    assert group["values"]["enabled"] is False
    assert group["values"]["min_chars"] == 100


# --- Imágenes -----------------------------------------------------------------------------


def image_bytes(fmt: str, frames: int = 1, size: tuple[int, int] = (400, 200)) -> bytes:
    """Imagen de prueba con `frames` páginas (TIFF)."""
    images = [Image.new("RGB", size, (255, 255, 255 - 40 * n)) for n in range(frames)]
    output = io.BytesIO()
    images[0].save(output, fmt, save_all=frames > 1, append_images=images[1:])
    return output.getvalue()


async def upload_file(app: FastAPI, admin: AsyncClient, name: str, data: bytes) -> dict[str, Any]:
    response = await admin.post(URL, files=[("files", (name, data))])
    assert response.status_code == 200, response.text
    await app.state.tasks.drain()
    [result] = response.json()
    return dict(result)


async def test_images_need_the_ocr(app: FastAPI, admin: AsyncClient) -> None:
    result = await upload_file(app, admin, "cartel.png", image_bytes("PNG"))
    assert result["error"] == (
        "Las imágenes solo se pueden indexar con el OCR activado "
        "(Administración → Configuración → OCR)"
    )
    assert result["document"] is None


@pytest.mark.parametrize(
    ("name", "fmt"), [("cartel.png", "PNG"), ("foto.JPG", "JPEG"), ("captura.webp", "WEBP")]
)
async def test_images_are_recognized(app: FastAPI, admin: AsyncClient, name: str, fmt: str) -> None:
    model = Scripted()
    use(app, model)
    await set_config(app, "ocr", enabled=True)

    result = await upload_file(app, admin, name, image_bytes(fmt))

    document = await get(admin, result["document"]["id"])
    assert document["status"] == "ready", document["error"]
    assert (document["kind"], document["title"]) == ("image", name)
    assert (document["ocr_pages"], document["ocr_recognized"]) == (1, 1)
    [chunk] = await app.state.vector_store.document_chunks(document["id"])
    assert chunk.text == "Texto escaneado de la convocatoria 1"
    assert chunk.page is None  # una sola página: las citas no la indican
    assert model.calls == 1


async def test_tiff_pages_and_large_images(
    app: FastAPI, admin: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sizes: list[tuple[int, int]] = []

    class Measuring(Scripted):
        async def transcribe(self, png: bytes) -> str:
            sizes.append(Image.open(io.BytesIO(png)).size)
            return await super().transcribe(png)

    use(app, Measuring())
    await set_config(app, "ocr", enabled=True)
    result = await upload_file(
        app, admin, "expediente.tiff", image_bytes("TIFF", frames=2, size=(3000, 1500))
    )

    chunks = await app.state.vector_store.document_chunks(result["document"]["id"])
    assert sorted(c.page for c in chunks) == [1, 2]
    assert sizes == [(2000, 1000)] * 2  # reducidas al lado mayor de 2000 px


async def test_unreadable_images(app: FastAPI, admin: AsyncClient) -> None:
    use(app, Scripted())
    await set_config(app, "ocr", enabled=True)

    result = await upload_file(app, admin, "rota.png", b"\x89PNG no es una imagen")

    document = await get(admin, result["document"]["id"])
    assert document["status"] == "error"
    assert "No se puede leer la imagen" in document["error"]


async def test_images_are_served_with_their_type(app: FastAPI, admin: AsyncClient) -> None:
    use(app, Scripted())
    await set_config(app, "ocr", enabled=True)
    png = await upload_file(app, admin, "cartel.png", image_bytes("PNG"))
    tiff = await upload_file(app, admin, "expediente.tif", image_bytes("TIFF"))

    shown = await admin.get(f"/api/v1/documents/{png['document']['id']}/file")
    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["content-disposition"].startswith("inline")
    downloaded = await admin.get(f"/api/v1/documents/{tiff['document']['id']}/file")
    assert downloaded.headers["content-type"] == "image/tiff"
    assert downloaded.headers["content-disposition"].startswith("attachment")


async def test_images_by_url(app: FastAPI, admin: AsyncClient) -> None:
    server = Server()
    app.state.documents.fetcher = WebFetcher(httpx.MockTransport(server.handle))
    server.page("https://intranet/cartel", image_bytes("PNG"), "image/png")
    server.page("https://intranet/plano.webp", image_bytes("WEBP"), "image/webp")
    use(app, Scripted())

    disabled = await admin.post(f"{URL}/urls", json={"urls": ["https://intranet/cartel"]})
    assert "solo se pueden indexar con el OCR activado" in disabled.json()[0]["error"]

    await set_config(app, "ocr", enabled=True)
    response = await admin.post(
        f"{URL}/urls", json={"urls": ["https://intranet/cartel", "https://intranet/plano.webp"]}
    )
    await app.state.tasks.drain()
    names = [r["document"]["filename"] for r in response.json()]
    assert names == ["cartel.png", "plano.webp"]


async def test_disabling_the_ocr_leaves_images_outdated(app: FastAPI, admin: AsyncClient) -> None:
    use(app, Scripted())
    await set_config(app, "ocr", enabled=True)
    result = await upload_file(app, admin, "cartel.png", image_bytes("PNG"))
    document_id = result["document"]["id"]
    assert not (await get(admin, document_id))["outdated"]

    await set_config(app, "ocr", enabled=False)
    assert (await get(admin, document_id))["outdated"]
    document = await reindex(app, admin, document_id)
    assert document["status"] == "error"
    assert "solo se pueden indexar con el OCR activado" in document["error"]
