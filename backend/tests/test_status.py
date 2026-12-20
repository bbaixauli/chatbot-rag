"""Estado de la instalación para la administración (#162)."""

import os
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import text

from app.core.config import Settings
from app.db.models import Document, DocumentStatus
from app.db.portable import ALEMBIC_TABLE
from app.services.status import LOW_DISK_RATIO, Storage, head_revision
from app.services.uploads import STALE_AFTER_SECONDS
from tests.factories import MARKDOWN

URL = "/api/v1/admin/status"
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


async def test_requires_admin(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401
    assert (await client.post(f"{URL}/uploads")).status_code == 401
    assert (await client.post(f"{URL}/uploads/clean")).status_code == 401


async def test_status_of_a_working_installation(
    app: FastAPI, admin: AsyncClient, settings: Settings
) -> None:
    response = await admin.post(
        "/api/v1/admin/documents", files=[("files", ("guia.md", MARKDOWN.encode()))]
    )
    assert response.status_code == 200
    await app.state.tasks.drain()
    # Con la migración aplicada (los tests crean las tablas sin Alembic).
    async with app.state.engine.begin() as connection:
        await connection.execute(text(f"CREATE TABLE {ALEMBIC_TABLE} (version_num VARCHAR(32))"))
        await connection.execute(
            text("INSERT INTO alembic_version VALUES (:head)"), {"head": head_revision()}
        )

    status = (await admin.get(URL, params={"refresh": True})).json()

    assert status["ok"] is True, status
    assert status["services"] == {"database": "ok", "vector_store": "ok", "embeddings": "ok"}
    assert status["indexing"] == {
        "documents": 1,
        "pending": 0,
        "processing": 0,
        "error": 0,
        "outdated": 0,
    }
    storage = status["storage"]
    assert storage["kind"] == "local"
    assert storage["location"] == str(settings.uploads_dir)
    assert storage["free_bytes"] > 0
    assert storage["total_bytes"] >= storage["free_bytes"]
    assert storage["low_disk"] is False
    version = status["version"]
    assert version["app"] == settings.version
    assert version["database_revision"] == version["head_revision"] == head_revision()
    assert version["up_to_date"] is True


async def test_problems_are_reported(app: FastAPI, admin: AsyncClient) -> None:
    async with app.state.sessionmaker() as session:
        session.add(
            Document(
                chatbot_id=1,
                filename="roto.pdf",
                title="roto",
                kind="pdf",
                size_bytes=1,
                sha256="0" * 64,
                status=DocumentStatus.ERROR.value,
                error="Sin texto",
                uploaded_by="admin",
            )
        )
        await session.commit()

    status = (await admin.get(URL)).json()

    assert status["ok"] is False
    assert status["indexing"]["error"] == 1
    # Sin la tabla de Alembic no se sabe la migración aplicada: no está al día.
    assert status["version"]["database_revision"] is None
    assert status["version"]["up_to_date"] is False
    assert status["services"]["database"] == "ok"


def test_low_disk() -> None:
    def storage(free: int | None, total: int | None) -> Storage:
        return Storage("local", "/datos/subidas", "/datos", free, total)

    assert storage(int(1000 * LOW_DISK_RATIO) - 1, 1000).low_disk
    assert not storage(500, 1000).low_disk
    assert not storage(None, None).low_disk


async def test_s3_location(app: FastAPI, admin: AsyncClient, settings: Settings) -> None:
    settings.file_store = "s3"
    settings.s3_endpoint_url = "http://rustfs:9000"
    settings.s3_bucket = "documentos"
    settings.s3_prefix = "chatbot/"

    storage = (await admin.get(URL)).json()["storage"]

    assert storage["kind"] == "s3"
    assert storage["location"] == "http://rustfs:9000 · bucket «documentos» · prefijo «chatbot/»"


def write(path: Path, *, old: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    if old:
        os.utime(path, (OLD, OLD))
    return path


async def test_check_and_clean_the_originals(
    app: FastAPI, admin: AsyncClient, settings: Settings
) -> None:
    response = await admin.post(
        "/api/v1/admin/documents", files=[("files", ("guia.md", MARKDOWN.encode()))]
    )
    document = response.json()[0]["document"]
    await app.state.tasks.drain()
    temp = write(settings.staging_dir / ".subida-abandonada")
    orphan = write(settings.uploads_dir / "huerfano.pdf")
    recent = write(settings.uploads_dir / "en-curso.pdf", old=False)
    # Un documento sin su original.
    original = next(p for p in settings.uploads_dir.iterdir() if p.name.startswith(document["id"]))
    original.unlink()

    report = (await admin.post(f"{URL}/uploads")).json()

    assert report == {
        "stale_temps": 1,
        "orphans": 1,
        "missing": [{"id": document["id"], "filename": "guia.md"}],
        "missing_count": 1,
        "removable": 2,
    }

    cleaned = (await admin.post(f"{URL}/uploads/clean")).json()
    assert cleaned == {"removed": 2}
    assert not temp.exists()
    assert not orphan.exists()
    assert recent.exists()  # puede ser una subida en curso
    after = (await admin.post(f"{URL}/uploads")).json()
    assert (after["removable"], after["missing_count"]) == (0, 1)
