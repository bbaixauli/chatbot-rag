"""Borrado robusto y revisión de la carpeta de originales (#149)."""

import asyncio
import io
import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.base import Base
from app.db.models import DEFAULT_CHATBOT_ID
from app.db.session import build_engine
from app.main import create_app
from app.services.documents import BytesReader
from app.services.uploads import STALE_AFTER_SECONDS, clean_on_startup, scan_uploads
from app.services.vectorstore import VectorStoreError
from app.storage import main
from tests.factories import MARKDOWN

URL = "/api/v1/admin/documents"
OLD = time.time() - STALE_AFTER_SECONDS - 60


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


async def upload(
    app: FastAPI, admin: AsyncClient, name: str = "a.md", text: str = MARKDOWN
) -> dict[str, Any]:
    response = await admin.post(URL, files=[("files", (name, text.encode()))])
    assert response.status_code == 200, response.text
    await app.state.tasks.drain()
    document: dict[str, Any] = response.json()[0]["document"]
    return document


def write(path: Path, *, old: bool) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    if old:
        os.utime(path, (OLD, OLD))
    return path


def names(paths: Sequence[Path]) -> list[str]:
    return [path.name for path in paths]


class FailingDelete:
    """Índice que no responde al borrar."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)

    def for_chatbot(self, chatbot_id: int) -> "FailingDelete":
        return FailingDelete(self._store.for_chatbot(chatbot_id))

    async def delete_document(self, document_id: str) -> None:
        raise VectorStoreError("El índice no responde")


async def test_delete_removes_the_file_even_if_the_index_fails(
    app: FastAPI, admin: AsyncClient
) -> None:
    document = await upload(app, admin)
    app.state.documents._store = FailingDelete(app.state.documents._store)

    assert (await admin.delete(f"{URL}/{document['id']}")).status_code == 204

    assert list(app.state.settings.uploads_dir.iterdir()) == []
    assert (await admin.get(f"{URL}/{document['id']}")).status_code == 404


async def test_a_failed_commit_does_not_leave_the_file(
    app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_commit(self: AsyncSession) -> None:
        raise RuntimeError("se ha perdido la conexión")

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)

    with pytest.raises(RuntimeError):
        await app.state.documents.upload(
            "a.md", BytesReader(MARKDOWN.encode()), "admin", chatbot_id=DEFAULT_CHATBOT_ID
        )

    assert list(settings.uploads_dir.iterdir()) == []


async def test_scan_classifies_temps_orphans_and_missing_originals(
    app: FastAPI, admin: AsyncClient, settings: Settings
) -> None:
    kept = await upload(app, admin, "guia.md")
    lost = await upload(app, admin, "perdido.md", "# Perdido\n\nOtro texto")
    uploads = settings.uploads_dir
    (uploads / f"{lost['id']}.md").unlink()
    write(uploads / ".subida-viejo", old=True)
    write(uploads / ".zip-viejo", old=True)
    write(uploads / ".actualizacion-viejo", old=True)
    write(uploads / ".subida-en-curso", old=False)
    write(uploads / "huerfano.pdf", old=True)
    # Recién renombrado, a falta del `commit`: todavía no es huérfano.
    write(uploads / "recien-subido.pdf", old=False)

    report = await scan_uploads(app.state.sessionmaker, settings, app.state.documents.files)

    assert names(report.stale_temps) == [".actualizacion-viejo", ".subida-viejo", ".zip-viejo"]
    assert report.orphans == ["huerfano.pdf"]
    assert report.missing == [(lost["id"], "perdido.md")]
    assert (uploads / f"{kept['id']}.md").exists()
    assert not report.ok


async def test_scan_without_uploads_folder(app: FastAPI, settings: Settings) -> None:
    report = await scan_uploads(app.state.sessionmaker, settings, app.state.documents.files)

    assert report.ok


async def test_clean_on_startup_removes_only_stale_temps(
    app: FastAPI, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    uploads = settings.uploads_dir
    write(uploads / ".subida-viejo", old=True)
    recent = write(uploads / ".subida-en-curso", old=False)
    orphan = write(uploads / "huerfano.pdf", old=True)

    await clean_on_startup(app.state.sessionmaker, settings, app.state.documents.files)

    assert sorted(names(list(uploads.iterdir()))) == [recent.name, orphan.name]
    assert "app.storage check" in caplog.text


async def test_clean_on_startup_does_not_stop_the_app(
    app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_scan(*args: object) -> None:
        raise PermissionError("sin permiso")

    monkeypatch.setattr("app.services.uploads.scan_uploads", failing_scan)

    report = await clean_on_startup(app.state.sessionmaker, settings, app.state.documents.files)

    assert report.ok


async def test_startup_cleans_stale_temps(settings: Settings) -> None:
    first = create_app(settings)
    async with first.router.lifespan_context(first), first.state.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    temp = write(settings.uploads_dir / ".subida-viejo", old=True)

    again = create_app(settings)
    async with again.router.lifespan_context(again):
        assert not temp.exists()


async def _create_schema(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = build_engine(settings.resolved_database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()


def test_check_command(settings: Settings) -> None:
    asyncio.run(_create_schema(settings))
    out = io.StringIO()
    assert main(["check"], settings, out) == 0
    assert "en orden" in out.getvalue()

    temp = write(settings.uploads_dir / ".zip-viejo", old=True)
    orphan = write(settings.uploads_dir / "huerfano.docx", old=True)
    out = io.StringIO()
    assert main(["check"], settings, out) == 2
    assert ".zip-viejo" in out.getvalue()
    assert "huerfano.docx" in out.getvalue()
    assert temp.exists()
    assert orphan.exists()

    out = io.StringIO()
    assert main(["check", "--fix"], settings, out) == 0
    assert "Borrados 2 ficheros" in out.getvalue()
    assert not temp.exists()
    assert not orphan.exists()


def test_check_command_reports_errors(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def failing_scan(*args: object) -> None:
        raise PermissionError("sin permiso")

    monkeypatch.setattr("app.storage.scan_uploads", failing_scan)

    assert main(["check"], settings, io.StringIO()) == 1
    assert "sin permiso" in capsys.readouterr().err
