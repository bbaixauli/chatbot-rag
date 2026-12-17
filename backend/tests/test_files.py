"""Almacenamiento de los originales (#150): contrato de `FileStore` y su uso en los documentos.

Los tests del contrato se ejecutan con cada implementación del fixture `store`.
"""

from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.db.models import Document
from app.services.backends import build_file_store
from app.services.files import FileStore, FileStoreError, LocalFileStore, document_key
from tests.factories import MARKDOWN

URL = "/api/v1/admin/documents"


@pytest.fixture(params=["local"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> FileStore:
    return LocalFileStore(tmp_path / "originales")


def source(tmp_path: Path, data: bytes, name: str = ".subida-1") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


# --- Contrato ---------------------------------------------------------------------------


async def test_put_stores_and_consumes_the_source(store: FileStore, tmp_path: Path) -> None:
    temp = source(tmp_path, b"hola")

    await store.put("doc.pdf", temp)

    assert not temp.exists()
    assert await store.exists("doc.pdf")
    async with store.local_copy("doc.pdf") as path:
        assert path.read_bytes() == b"hola"


async def test_put_replaces_the_previous_content(store: FileStore, tmp_path: Path) -> None:
    await store.put("doc.md", source(tmp_path, b"antes"))
    await store.put("doc.md", source(tmp_path, b"despues"))

    async with store.local_copy("doc.md") as path:
        assert path.read_bytes() == b"despues"


async def test_delete_and_missing_keys(store: FileStore, tmp_path: Path) -> None:
    await store.put("doc.md", source(tmp_path, b"x"))

    await store.delete("doc.md")
    await store.delete("doc.md")  # no existe: no es un error

    assert not await store.exists("doc.md")
    with pytest.raises(FileNotFoundError):
        async with store.local_copy("doc.md"):
            pass  # pragma: no cover


async def test_list_returns_the_stored_files(store: FileStore, tmp_path: Path) -> None:
    assert await store.list() == []
    await store.put("b.pdf", source(tmp_path, b"12345"))
    await store.put("a.md", source(tmp_path, b"1"))

    stored = await store.list()

    assert [(file.key, file.size) for file in stored] == [("a.md", 1), ("b.pdf", 5)]
    assert all(file.modified > 0 for file in stored)


# --- Disco ------------------------------------------------------------------------------


async def test_local_store_skips_temps_and_rejects_paths(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path)
    source(tmp_path, b"x", ".subida-en-curso")
    (tmp_path / "carpeta").mkdir()

    assert await store.list() == []
    assert store.local_path("doc.md") == tmp_path / "doc.md"
    for key in ("../fuera.md", "sub/doc.md", ".subida-1"):
        with pytest.raises(ValueError, match="Clave no válida"):
            store.local_path(key)


async def test_local_copy_of_a_local_store_is_the_file_itself(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path / "originales")
    await store.put("doc.md", source(tmp_path, b"x"))

    async with store.local_copy("doc.md") as path:
        assert path == tmp_path / "originales" / "doc.md"


def test_document_key() -> None:
    def key(filename: str, kind: str = "pdf") -> str:
        return document_key(Document(id="d1", filename=filename, kind=kind))

    assert key("Informe.PDF") == "d1.pdf"
    assert key("pagina.html", "web") == "d1.md"
    assert key(r"C:\carpeta\acta.docx", "docx") == "d1.docx"


def test_build_file_store_uses_the_uploads_folder(settings: Settings) -> None:
    store = build_file_store(settings)

    assert isinstance(store, LocalFileStore)
    assert store.root == settings.uploads_dir == settings.staging_dir


# --- Documentos -------------------------------------------------------------------------


@pytest.fixture
def admin_settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


@pytest.fixture
async def admin(admin_settings: Settings, client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


async def upload(app: FastAPI, admin: AsyncClient, text: str = MARKDOWN) -> dict[str, Any]:
    response = await admin.post(URL, files=[("files", ("guia.md", text.encode()))])
    assert response.status_code == 200, response.text
    await app.state.tasks.drain()
    document: dict[str, Any] = response.json()[0]["document"]
    return document


class Unavailable:
    """Almacenamiento que no responde al leer ni al borrar (p. ej. S3 caído)."""

    def __init__(self, files: FileStore) -> None:
        self._files = files

    def __getattr__(self, name: str) -> Any:
        return getattr(self._files, name)

    def local_copy(self, key: str) -> AbstractAsyncContextManager[Path]:
        raise FileStoreError("El almacenamiento no responde")

    async def delete(self, key: str) -> None:
        raise FileStoreError("El almacenamiento no responde")


async def test_the_documents_use_the_store(app: FastAPI, admin: AsyncClient) -> None:
    document = await upload(app, admin)
    files = app.state.documents.files
    key = f"{document['id']}.md"

    assert [file.key for file in await files.list()] == [key]
    response = await admin.get(f"{URL}/{document['id']}/file")
    assert response.status_code == 200
    assert response.content == MARKDOWN.encode()

    await files.delete(key)
    response = await admin.get(f"{URL}/{document['id']}/file")
    assert response.status_code == 404


async def test_an_unavailable_store_keeps_the_previous_version(
    app: FastAPI, admin: AsyncClient
) -> None:
    document = await upload(app, admin)
    chunks = await app.state.vector_store.count()
    service = app.state.documents
    service.files = Unavailable(service.files)

    assert (await admin.post(f"{URL}/{document['id']}/reindex")).status_code == 202
    await app.state.tasks.drain()

    reindexed = (await admin.get(f"{URL}/{document['id']}")).json()
    assert reindexed["status"] == "ready"
    assert reindexed["error"] == "El almacenamiento no responde"
    assert await app.state.vector_store.count() == chunks


async def test_a_document_is_deleted_even_if_the_store_fails(
    app: FastAPI, admin: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    document = await upload(app, admin)
    service = app.state.documents
    service.files = Unavailable(service.files)

    assert (await admin.delete(f"{URL}/{document['id']}")).status_code == 204

    assert (await admin.get(f"{URL}/{document['id']}")).status_code == 404
    assert "No se pudo borrar el original" in caplog.text
