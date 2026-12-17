"""Almacenamiento de los originales (#150): contrato de `FileStore` y su uso en los documentos.

Los tests del contrato se ejecutan con cada implementación del fixture `store`: en disco y,
si hay un servidor S3 de pruebas (`CHATBOT_TEST_S3_ENDPOINT`; en la CI, RustFS), en S3 (#151).
"""

import uuid
from collections.abc import AsyncIterator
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
from app.services.files import (
    DOWNLOAD_TEMP,
    FileStore,
    FileStoreError,
    LocalFileStore,
    document_key,
)
from tests.conftest import TEST_S3_ACCESS_KEY, TEST_S3_ENDPOINT, TEST_S3_SECRET_KEY
from tests.factories import MARKDOWN

URL = "/api/v1/admin/documents"


needs_s3 = pytest.mark.skipif(
    not TEST_S3_ENDPOINT, reason="necesita un servidor S3 (CHATBOT_TEST_S3_ENDPOINT)"
)


def s3_settings(tmp_path: Path) -> Settings:
    """Configuración de S3 de los tests: cada uno, con su propio prefijo en el bucket."""
    return Settings(
        environment="test",
        data_dir=tmp_path / "data",
        file_store="s3",
        s3_endpoint_url=TEST_S3_ENDPOINT,
        s3_bucket="chatbot-rag-tests",
        s3_prefix=f"tests/{uuid.uuid4().hex}/",
        s3_access_key=SecretStr(TEST_S3_ACCESS_KEY),
        s3_secret_key=SecretStr(TEST_S3_SECRET_KEY),
    )


@pytest.fixture(params=["local", pytest.param("s3", marks=needs_s3)])
async def store(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[FileStore]:
    if request.param == "local":
        yield LocalFileStore(tmp_path / "originales")
        return
    s3 = build_file_store(s3_settings(tmp_path))
    await s3.prepare()
    yield s3
    for file in await s3.list():
        await s3.delete(file.key)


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


async def test_stat_and_byte_ranges(store: FileStore, tmp_path: Path) -> None:
    assert await store.stat("doc.txt") is None
    await store.put("doc.txt", source(tmp_path, b"0123456789"))

    stored = await store.stat("doc.txt")

    assert stored is not None
    assert (stored.key, stored.size) == ("doc.txt", 10)

    async def read(start: int = 0, end: int | None = None) -> bytes:
        return b"".join([chunk async for chunk in store.iter_bytes("doc.txt", start, end)])

    assert await read() == b"0123456789"
    assert await read(2, 5) == b"2345"
    assert await read(7) == b"789"
    with pytest.raises(FileNotFoundError):
        await read_missing(store)


async def read_missing(store: FileStore) -> None:
    async for _ in store.iter_bytes("no-existe.txt"):
        pass  # pragma: no cover


async def test_prepare_is_idempotent(store: FileStore, tmp_path: Path) -> None:
    await store.prepare()
    await store.put("doc.md", source(tmp_path, b"x"))
    await store.prepare()

    assert await store.exists("doc.md")


async def test_keys_cannot_escape_the_store(store: FileStore) -> None:
    for key in ("../fuera.md", "sub/doc.md", ".subida-1"):
        with pytest.raises(ValueError, match="Clave no válida"):
            await store.exists(key)


# --- S3 ---------------------------------------------------------------------------------


@needs_s3
async def test_s3_copies_are_removed_and_other_objects_ignored(tmp_path: Path) -> None:
    settings = s3_settings(tmp_path)
    s3: Any = build_file_store(settings)
    await s3.prepare()
    await s3.put("doc.md", source(tmp_path, b"hola"))
    # Un objeto en una «subcarpeta» del prefijo no es un original de la aplicación.
    s3._client.put_object(Bucket=s3.bucket, Key=f"{s3.prefix}otra/cosa.txt", Body=b"x")
    try:
        assert s3.local_path("doc.md") is None
        async with s3.local_copy("doc.md") as path:
            assert path.read_bytes() == b"hola"
            assert path.name.startswith(DOWNLOAD_TEMP)
            assert path.parent == settings.staging_dir
        assert not path.exists()
        assert [file.key for file in await s3.list()] == ["doc.md"]
    finally:
        s3._client.delete_object(Bucket=s3.bucket, Key=f"{s3.prefix}otra/cosa.txt")
        await s3.delete("doc.md")


# --- Disco ------------------------------------------------------------------------------


async def test_local_store_skips_temps_and_folders(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path)
    source(tmp_path, b"x", ".subida-en-curso")
    (tmp_path / "carpeta").mkdir()

    assert await store.list() == []
    assert store.local_path("doc.md") == tmp_path / "doc.md"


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


# --- Envío por partes (almacenamientos sin ruta en disco, como S3) ------------------------


class Streamed(LocalFileStore):
    """En disco, pero sin ruta: la API lo envía por partes, como desde S3."""

    def local_path(self, key: str) -> None:  # type: ignore[override]
        return None


class StatFails(Streamed):
    async def stat(self, key: str) -> Any:
        raise FileStoreError("El almacenamiento no responde")


async def streamed_document(app: FastAPI, admin: AsyncClient) -> dict[str, Any]:
    document = await upload(app, admin, "# Título\n\n0123456789")
    service = app.state.documents
    service.files = Streamed(service.files.root)
    return document


async def test_originals_without_a_path_are_streamed(app: FastAPI, admin: AsyncClient) -> None:
    document = await streamed_document(app, admin)
    body = "# Título\n\n0123456789".encode()

    full = await admin.get(f"{URL}/{document['id']}/file")
    assert full.status_code == 200
    assert full.content == body
    assert full.headers["content-length"] == str(len(body))
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-disposition"] == 'attachment; filename="guia.md"'
    assert full.headers["x-content-type-options"] == "nosniff"

    part = await admin.get(f"{URL}/{document['id']}/file", headers={"Range": "bytes=2-5"})
    assert part.status_code == 206
    assert part.content == body[2:6]
    assert part.headers["content-range"] == f"bytes 2-5/{len(body)}"

    tail = await admin.get(f"{URL}/{document['id']}/file", headers={"Range": "bytes=-4"})
    assert tail.status_code == 206
    assert tail.content == b"6789"

    outside = await admin.get(f"{URL}/{document['id']}/file", headers={"Range": "bytes=999-"})
    assert outside.status_code == 416
    assert outside.headers["content-range"] == f"bytes */{len(body)}"


async def test_streamed_originals_from_the_chat_links(app: FastAPI, admin: AsyncClient) -> None:
    response = await admin.post(URL, files=[("files", ("Información.md", b"# Hola\n\ntexto"))])
    document = response.json()[0]["document"]
    await app.state.tasks.drain()
    app.state.documents.files = Streamed(app.state.documents.files.root)

    shown = await admin.get(f"/api/v1/documents/{document['id']}/file")

    assert shown.status_code == 200
    assert shown.headers["content-type"].startswith("text/plain")
    assert shown.headers["content-disposition"] == ("inline; filename*=utf-8''Informaci%C3%B3n.md")


async def test_an_unavailable_store_answers_503(app: FastAPI, admin: AsyncClient) -> None:
    document = await upload(app, admin)
    app.state.documents.files = StatFails(app.state.documents.files.root)

    response = await admin.get(f"{URL}/{document['id']}/file")

    assert response.status_code == 503
    assert "no responde" in response.json()["detail"]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("bytes=0-3", (0, 3)),
        ("bytes=5-", (5, 9)),
        ("bytes=-3", (7, 9)),
        ("bytes=-30", (0, 9)),
        ("bytes=8-100", (8, 9)),
        ("bytes=10-", "unsatisfiable"),
        ("bytes=-0", "unsatisfiable"),
        ("bytes=5-2", None),
        ("bytes=0-1,4-5", None),
        ("bytes=a-b", None),
        ("items=0-1", None),
    ],
)
def test_parse_range(header: str | None, expected: object) -> None:
    from app.api.documents import parse_range

    assert parse_range(header, 10) == expected


async def test_evaluation_downloads_originals_without_a_path(
    app: FastAPI, admin: AsyncClient, settings: Settings, tmp_path: Path
) -> None:
    from app.evaluation import documents_from_app

    document = await streamed_document(app, admin)
    files = app.state.documents.files

    skipped = await documents_from_app(settings, files=files)
    [source] = await documents_from_app(settings, files=files, workdir=tmp_path / "eval")

    assert skipped == []
    assert source.path == tmp_path / "eval" / f"{document['id']}.md"
    assert source.path.read_text(encoding="utf-8") == "# Título\n\n0123456789"
