"""La aplicación con los originales en S3, de punta a punta (#151). Necesita un servidor S3
de pruebas (`CHATBOT_TEST_S3_ENDPOINT`; en la CI, RustFS)."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.services.s3_store import S3FileStore
from app.services.uploads import scan_uploads
from tests.conftest import TEST_S3_ACCESS_KEY, TEST_S3_ENDPOINT, TEST_S3_SECRET_KEY, set_config
from tests.factories import make_pdf

pytestmark = pytest.mark.skipif(
    not TEST_S3_ENDPOINT, reason="necesita un servidor S3 (CHATBOT_TEST_S3_ENDPOINT)"
)

URL = "/api/v1/admin/documents"
LONG = (
    "Las ayudas se solicitan en la sede electrónica antes del 31 de marzo de cada año, con el "
    "formulario de solicitud y la documentación que indican las bases."
)


class Recognizer:
    model = "vision-test"

    async def transcribe(self, png: bytes) -> str:
        return "Texto escaneado de la convocatoria"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    settings.file_store = "s3"
    settings.s3_endpoint_url = TEST_S3_ENDPOINT
    settings.s3_bucket = "chatbot-rag-tests"
    settings.s3_prefix = f"app/{uuid.uuid4().hex}/"
    settings.s3_access_key = SecretStr(TEST_S3_ACCESS_KEY)
    settings.s3_secret_key = SecretStr(TEST_S3_SECRET_KEY)
    return settings


@pytest.fixture
async def files(app: FastAPI) -> AsyncIterator[S3FileStore]:
    store = app.state.documents.files
    assert isinstance(store, S3FileStore)
    # El bucket lo crea la aplicación al arrancar.
    yield store
    for file in await store.list():
        await store.delete(file.key)


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


async def test_documents_with_originals_in_s3(
    app: FastAPI, admin: AsyncClient, files: S3FileStore, settings: Settings, tmp_path: Path
) -> None:
    app.state.documents.transcriber = lambda _config: Recognizer()
    await set_config(app, "ocr", enabled=True)
    data = make_pdf(tmp_path / "escaneado.pdf", [LONG, ""]).read_bytes()

    response = await admin.post(URL, files=[("files", ("escaneado.pdf", data))])
    assert response.status_code == 200, response.text
    await app.state.tasks.drain()
    document_id = response.json()[0]["document"]["id"]

    # Indexado con OCR a partir del original guardado en S3.
    document = (await admin.get(f"{URL}/{document_id}")).json()
    assert document["status"] == "ready", document["error"]
    assert document["ocr_recognized"] == 1
    chunks = await app.state.vector_store.document_chunks(document_id)
    assert any("Texto escaneado" in chunk.text for chunk in chunks)
    assert [file.key for file in await files.list()] == [f"{document_id}.pdf"]
    # Ni el temporal de la subida ni la copia para analizarlo quedan en disco.
    assert list(settings.staging_dir.iterdir()) == []

    # Las referencias abren el original (por partes, como un visor de PDF).
    opened = await admin.get(f"/api/v1/documents/{document_id}/file")
    assert opened.status_code == 200
    assert opened.content == data
    assert opened.headers["content-type"] == "application/pdf"
    part = await admin.get(f"/api/v1/documents/{document_id}/file", headers={"Range": "bytes=0-4"})
    assert part.status_code == 206
    assert part.content == b"%PDF-"

    # Reindexar vuelve a leerlo de S3 (lo reconocido por OCR está guardado).
    assert (await admin.post(f"{URL}/{document_id}/reindex")).status_code == 202
    await app.state.tasks.drain()
    assert (await admin.get(f"{URL}/{document_id}")).json()["status"] == "ready"

    report = await scan_uploads(app.state.sessionmaker, settings, files)
    assert report.ok

    assert (await admin.delete(f"{URL}/{document_id}")).status_code == 204
    assert await files.list() == []
