"""La aplicación con los originales en S3, de punta a punta (#151). Necesita un servidor S3
de pruebas (`CHATBOT_TEST_S3_ENDPOINT`; en la CI, RustFS)."""

import asyncio
import io
import sqlite3
import tarfile
import uuid
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.services.files import LocalFileStore
from app.services.s3_store import S3FileStore
from app.services.uploads import scan_uploads
from tests.conftest import TEST_S3_ACCESS_KEY, TEST_S3_ENDPOINT, TEST_S3_SECRET_KEY, set_config
from tests.factories import MARKDOWN, make_pdf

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


async def test_migrate_to_s3_and_back(
    app: FastAPI, admin: AsyncClient, settings: Settings, tmp_path: Path
) -> None:
    from app.storage import main

    local = settings.model_copy(update={"file_store": "local"})
    target = S3FileStore.from_settings(settings)
    # Documentos subidos con los originales en disco…
    app.state.documents.files = LocalFileStore(settings.uploads_dir)
    response = await admin.post(URL, files=[("files", ("guia.md", MARKDOWN.encode()))])
    document_id = response.json()[0]["document"]["id"]
    await app.state.tasks.drain()
    try:
        # … se copian a S3 (dos veces: la segunda no copia nada) …
        out = io.StringIO()
        assert await asyncio.to_thread(main, ["migrate", "--to", "s3"], local, out) == 0
        assert "Copiados 1 originales" in out.getvalue()
        out = io.StringIO()
        assert await asyncio.to_thread(main, ["migrate", "--to", "s3"], local, out) == 0
        assert "1 ya estaban en el destino" in out.getvalue()
        assert [file.key for file in await target.list()] == [f"{document_id}.md"]

        # … y vuelven al disco, a otra instalación.
        other = local.model_copy(update={"data_dir": tmp_path / "otra"})
        await asyncio.to_thread(_copy_database, settings, other)
        out = io.StringIO()
        assert await asyncio.to_thread(main, ["migrate", "--to", "local"], other, out) == 0
        assert (other.uploads_dir / f"{document_id}.md").read_text() == MARKDOWN
    finally:
        for file in await target.list():
            await target.delete(file.key)


def _copy_database(settings: Settings, other: Settings) -> None:
    other.data_dir.mkdir(parents=True)
    # Con la API de copia de SQLite: incluye lo que aún está en el fichero -wal.
    with (
        closing(sqlite3.connect(settings.data_dir / "app.db")) as source,
        closing(sqlite3.connect(other.data_dir / "app.db")) as target,
    ):
        source.backup(target)


@pytest.mark.sqlite_only
async def test_backup_and_restore_with_originals_in_s3(
    app: FastAPI, admin: AsyncClient, files: S3FileStore, settings: Settings, tmp_path: Path
) -> None:
    from app.backup import create_backup, restore_backup

    response = await admin.post(URL, files=[("files", ("guia.md", MARKDOWN.encode()))])
    document_id = response.json()[0]["document"]["id"]
    await app.state.tasks.drain()

    archive = create_backup(settings, tmp_path / "copias")
    with tarfile.open(archive) as tar:
        assert f"uploads/{document_id}.md" in tar.getnames()

    # Se restaura sobre el mismo bucket, con otro original que no está en la copia.
    await files.put("sobrante.md", _write(tmp_path / ".subida-1", b"x"))
    restored = settings.model_copy(update={"data_dir": tmp_path / "restaurado"})
    assert restore_backup(restored, archive) == 1

    assert [file.key for file in await files.list()] == [f"{document_id}.md"]


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path
