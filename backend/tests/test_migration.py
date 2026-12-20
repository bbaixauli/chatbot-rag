"""Copia de los originales a otro almacenamiento (#152): `migrate_originals` y
`python -m app.storage migrate`. Entre dos carpetas en disco; contra S3, en `test_s3_app.py`."""

import asyncio
import io
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.db.base import Base
from app.db.session import build_engine
from app.services.files import FileStore, LocalFileStore
from app.services.migration import migrate_originals
from app.storage import main
from tests.factories import MARKDOWN

URL = "/api/v1/admin/documents"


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


async def upload(app: FastAPI, admin: AsyncClient, name: str, text: str) -> str:
    response = await admin.post(URL, files=[("files", (name, text.encode()))])
    assert response.status_code == 200, response.text
    await app.state.tasks.drain()
    document_id: str = response.json()[0]["document"]["id"]
    return document_id


async def keys(store: FileStore) -> list[str]:
    return [file.key for file in await store.list()]


async def test_migration_copies_checks_and_resumes(
    app: FastAPI, admin: AsyncClient, settings: Settings, tmp_path: Path
) -> None:
    guia = await upload(app, admin, "guia.md", MARKDOWN)
    otro = await upload(app, admin, "otro.md", "# Otro\n\ntexto")
    perdido = await upload(app, admin, "perdido.md", "# Perdido\n\nmas")
    roto = await upload(app, admin, "roto.md", "# Roto\n\nantes")
    source = app.state.documents.files
    await source.delete(f"{perdido}.md")
    source.local_path(f"{roto}.md").write_text("# Roto\n\ncambiado")
    target = LocalFileStore(tmp_path / "destino")
    lines: list[str] = []

    report = await migrate_originals(
        app.state.sessionmaker, source, target, settings.staging_dir, progress=lines.append
    )

    assert (report.copied, report.skipped) == (2, 0)
    assert report.missing == [(perdido, "perdido.md")]
    assert report.corrupt == [(roto, "roto.md")]
    assert not report.ok
    assert await keys(target) == sorted([f"{guia}.md", f"{otro}.md"])
    assert (tmp_path / "destino" / f"{guia}.md").read_text() == MARKDOWN
    assert len(lines) == 2
    # El origen no se toca y no quedan temporales.
    assert len(await keys(source)) == 3
    assert not [p for p in settings.staging_dir.iterdir() if p.name.startswith(".")]

    again = await migrate_originals(app.state.sessionmaker, source, target, settings.staging_dir)
    assert (again.copied, again.skipped) == (0, 2)

    forced = await migrate_originals(
        app.state.sessionmaker, source, target, settings.staging_dir, force=True
    )
    assert (forced.copied, forced.skipped) == (2, 0)


async def _create_schema(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = build_engine(settings.resolved_database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()


def test_migrate_command(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(_create_schema(settings))
    stores = (LocalFileStore(settings.uploads_dir), LocalFileStore(tmp_path / "destino"))
    chosen: list[str] = []

    def fake_stores(_settings: Settings, to: str) -> tuple[FileStore, FileStore]:
        chosen.append(to)
        return stores

    monkeypatch.setattr("app.storage.migration_stores", fake_stores)
    out = io.StringIO()

    assert main(["migrate", "--to", "s3"], settings, out) == 0

    assert chosen == ["s3"]
    assert "Copiados 0 originales; 0 ya estaban en el destino." in out.getvalue()
    assert "CHATBOT_FILE_STORE=s3" in out.getvalue()


def test_migrate_requires_a_destination(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["migrate"])
    assert "--to" in capsys.readouterr().err
