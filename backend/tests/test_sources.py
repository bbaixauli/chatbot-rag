"""Orígenes sincronizados de documentos (#179)."""

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import DocumentSource
from app.services.sources import connectors
from app.services.sources.connectors import SmbConnector, SourceError, smb_parts
from app.services.sources.sync import SourceSync
from tests.conftest import set_config

URL = "/api/v1/admin/sources"
DOCUMENTS = "/api/v1/admin/documents"
CATEGORIES = "/api/v1/admin/categories"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "origenes"
    folder.mkdir()
    return folder


@pytest.fixture
def settings(settings: Settings, root: Path) -> Settings:
    settings.admin_password = SecretStr("secreto")
    settings.sources_local_root = root
    return settings


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


def write(folder: Path, path: str, text: str, *, age: float = 0) -> Path:
    file = folder / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"# {text}\n\nContenido de {text}.", encoding="utf-8")
    if age:
        stamp = time.time() - age
        os.utime(file, (stamp, stamp))
    return file


async def create(admin: AsyncClient, **fields: Any) -> dict[str, Any]:
    body = {"name": "Intranet", "kind": "local", "location": "intranet", **fields}
    response = await admin.post(URL, json=body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def sync(app: FastAPI, source_id: int) -> dict[str, Any]:
    sources: SourceSync = app.state.sources
    stats = await sources.sync(source_id)
    await app.state.tasks.drain()
    assert stats is not None
    return stats.as_dict()


async def documents(admin: AsyncClient) -> dict[str, dict[str, Any]]:
    return {d["origin_path"] or d["filename"]: d for d in (await admin.get(DOCUMENTS)).json()}


async def categories(admin: AsyncClient) -> dict[int, str]:
    return {c["id"]: c["name"] for c in (await admin.get(CATEGORIES)).json()}


# --- API -----------------------------------------------------------------------------------


async def test_sources_require_admin(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code in (401, 403)


async def test_create_update_and_list_without_the_password(
    app: FastAPI, admin: AsyncClient
) -> None:
    credentials = {"username": "DOMINIO\\lector", "password": "clave-secreta"}
    source = await create(
        admin, name="Compartida", kind="smb", location="//servidor/docs/normativa", **credentials
    )
    assert source["password_set"] is True
    assert "clave-secreta" not in str(source)
    async with app.state.sessionmaker() as session:
        stored = await session.scalar(select(DocumentSource.password))
    assert stored is not None
    assert "clave-secreta" not in stored

    changed = await admin.patch(
        f"{URL}/{source['id']}", json={"name": "Normativa", "clear_password": True}
    )
    assert changed.json()["name"] == "Normativa"
    assert changed.json()["password_set"] is False
    listed = (await admin.get(URL)).json()
    assert [(s["name"], s["documents"], s["syncing"]) for s in listed] == [("Normativa", 0, False)]


@pytest.mark.parametrize(
    ("fields", "detail"),
    [
        ({"location": "../fuera"}, "tiene que estar dentro de"),
        ({"kind": "smb", "location": "servidor"}, "\\\\servidor\\recurso"),
        ({"category_mode": "fixed"}, "Elige la categoría"),
        ({"category_id": 999}, "La categoría no existe"),
    ],
)
async def test_invalid_sources_are_rejected(
    admin: AsyncClient, fields: dict[str, Any], detail: str
) -> None:
    body = {"name": "Mal", "kind": "local", "location": "intranet", **fields}
    response = await admin.post(URL, json=body)
    assert response.status_code == 422
    assert detail in response.json()["detail"]


async def test_local_folders_need_a_root(admin: AsyncClient, settings: Settings) -> None:
    settings.sources_local_root = None
    response = await admin.post(URL, json={"name": "A", "kind": "local", "location": "/srv/docs"})
    assert response.status_code == 422
    assert "CHATBOT_SOURCES_LOCAL_ROOT" in response.json()["detail"]


async def test_connection_test_lists_the_first_files(admin: AsyncClient, root: Path) -> None:
    write(root, "intranet/a.md", "a")
    write(root, "intranet/sub/b.md", "b")
    (root / "intranet" / ".DS_Store").write_bytes(b"x")
    body = {"kind": "local", "location": "intranet"}

    result = (await admin.post(f"{URL}/test", json=body)).json()
    assert result == {
        "ok": True,
        "detail": "Conectado: 2 ficheros.",
        "files": ["a.md", "sub/b.md"],
        "total": 2,
    }
    flat = (await admin.post(f"{URL}/test", json={**body, "recursive": False})).json()
    assert flat["files"] == ["a.md"]
    missing = (await admin.post(f"{URL}/test", json={**body, "location": "otra"})).json()
    assert missing["ok"] is False
    assert "No existe la carpeta" in missing["detail"]


# --- Revisión ------------------------------------------------------------------------------


async def test_first_sync_adds_the_files_with_their_folder_categories(
    app: FastAPI, admin: AsyncClient, root: Path
) -> None:
    general = (await admin.post(CATEGORIES, json={"name": "General"})).json()["id"]
    folder = root / "intranet"
    write(folder, "suelto.md", "suelto")
    write(folder, "Normativa/Becas/bases.md", "bases")
    write(folder, "RRHH/vacaciones.md", "vacaciones")
    (folder / "RRHH" / "notas.txt").write_text("texto")
    (folder / "RRHH" / "Thumbs.db").write_bytes(b"x")
    source = await create(admin, category_id=general)

    stats = await sync(app, source["id"])

    assert stats | {"errors": []} == {
        "files": 3,
        "added": 3,
        "updated": 0,
        "moved": 0,
        "missing": 0,
        "removed": 0,
        "duplicates": 0,
        "unsupported": 1,
        "errors": [],
    }
    names = await categories(admin)
    docs = await documents(admin)
    assert {path: names.get(d["category_id"]) for path, d in docs.items()} == {
        "suelto.md": "General",
        "Normativa/Becas/bases.md": "Normativa - Becas",
        "RRHH/vacaciones.md": "RRHH",
    }
    assert all(d["status"] == "ready" and d["origin_id"] == source["id"] for d in docs.values())
    assert docs["suelto.md"]["uploaded_by"] == "origen:Intranet"
    listed = (await admin.get(URL)).json()[0]
    assert listed["documents"] == 3
    assert listed["last_stats"]["added"] == 3
    assert listed["last_error"] is None
    assert listed["last_sync_at"] is not None


async def test_changes_moves_and_removals(app: FastAPI, admin: AsyncClient, root: Path) -> None:
    await set_config(app, "web", not_found_limit=2)
    folder = root / "intranet"
    write(folder, "A/cambia.md", "cambia", age=100)
    write(folder, "A/mueve.md", "mueve", age=100)
    write(folder, "A/desaparece.md", "desaparece", age=100)
    write(folder, "A/igual.md", "igual", age=100)
    source = await create(admin)
    await sync(app, source["id"])
    before = await documents(admin)

    # Sin cambios: no se descarga nada.
    assert (await sync(app, source["id"]))["added"] == 0

    write(folder, "A/cambia.md", "cambia, versión 2")
    (folder / "B").mkdir()
    (folder / "A/mueve.md").rename(folder / "B/mueve.md")
    (folder / "A/desaparece.md").unlink()
    stats = await sync(app, source["id"])

    assert (stats["updated"], stats["moved"], stats["missing"], stats["removed"]) == (1, 1, 1, 0)
    after = await documents(admin)
    names = await categories(admin)
    assert after["A/cambia.md"]["id"] == before["A/cambia.md"]["id"]
    assert after["A/cambia.md"]["size_bytes"] > before["A/cambia.md"]["size_bytes"]
    assert after["A/cambia.md"]["status"] == "ready"
    # El mismo documento, en su carpeta nueva y con su categoría.
    assert after["B/mueve.md"]["id"] == before["A/mueve.md"]["id"]
    assert names[after["B/mueve.md"]["category_id"]] == "B"
    assert after["A/desaparece.md"]["source_not_found"] == 1
    assert after["A/desaparece.md"]["source_error"] == "No está en el origen"

    # Tras faltar en `not_found_limit` revisiones seguidas, se borra.
    stats = await sync(app, source["id"])
    assert stats["removed"] == 1
    assert "A/desaparece.md" not in await documents(admin)


async def test_a_file_that_comes_back_is_kept(app: FastAPI, admin: AsyncClient, root: Path) -> None:
    folder = root / "intranet"
    file = write(folder, "vuelve.md", "vuelve", age=100)
    source = await create(admin)
    await sync(app, source["id"])
    content = file.read_bytes()
    write(folder, "otro.md", "otro")
    file.unlink()
    await sync(app, source["id"])
    file.write_bytes(content)
    stamp = time.time() - 100
    os.utime(file, (stamp, stamp))

    await sync(app, source["id"])

    doc = (await documents(admin))["vuelve.md"]
    assert (doc["source_not_found"], doc["source_error"]) == (0, None)


async def test_empty_or_unreadable_listings_remove_nothing(
    app: FastAPI, admin: AsyncClient, root: Path
) -> None:
    await set_config(app, "web", not_found_limit=1)
    folder = root / "intranet"
    write(folder, "a.md", "a")
    source = await create(admin)
    await sync(app, source["id"])

    (folder / "a.md").unlink()
    await sync(app, source["id"])
    listed = (await admin.get(URL)).json()[0]
    assert "no se borra nada" in listed["last_error"]

    folder.rmdir()
    await sync(app, source["id"])
    listed = (await admin.get(URL)).json()[0]
    assert "No existe la carpeta" in listed["last_error"]
    assert list(await documents(admin)) == ["a.md"]


async def test_duplicates_and_category_modes(app: FastAPI, admin: AsyncClient, root: Path) -> None:
    manual = write(root, "manual.md", "repetido")
    upload = await admin.post(DOCUMENTS, files=[("files", ("manual.md", manual.read_bytes()))])
    assert upload.status_code == 200
    fixed = (await admin.post(CATEGORIES, json={"name": "Fija"})).json()["id"]
    folder = root / "intranet"
    write(folder, "Sub/copia.md", "repetido")
    write(folder, "Sub/nuevo.md", "nuevo")
    source = await create(admin, category_mode="fixed", category_id=fixed)

    stats = await sync(app, source["id"])

    assert (stats["added"], stats["duplicates"]) == (1, 1)
    assert (await documents(admin))["Sub/nuevo.md"]["category_id"] == fixed

    # Si cambia el modo, la siguiente revisión cambia la categoría (y reindexa).
    await admin.patch(f"{URL}/{source['id']}", json={"category_mode": "none"})
    await sync(app, source["id"])
    assert (await documents(admin))["Sub/nuevo.md"]["category_id"] is None


async def test_files_over_the_size_limit_are_reported(
    app: FastAPI, admin: AsyncClient, root: Path
) -> None:
    await set_config(app, "indexing", upload_max_mb=1)
    folder = root / "intranet"
    folder.mkdir()
    (folder / "grande.md").write_bytes(b"# Grande\n" + b"x" * (2 * 1024 * 1024))
    source = await create(admin)

    stats = await sync(app, source["id"])

    assert stats["added"] == 0
    assert stats["errors"] == [
        {"path": "grande.md", "error": "Supera el tamaño máximo de subida (1 MB)"}
    ]


async def test_sync_now_and_schedule(app: FastAPI, admin: AsyncClient, root: Path) -> None:
    write(root, "intranet/a.md", "a")
    source = await create(admin)
    disabled = await create(admin, name="Apagado", enabled=False)
    sources: SourceSync = app.state.sources

    queued = await admin.post(f"{URL}/{source['id']}/sync")
    assert queued.status_code == 202
    await app.state.tasks.drain()
    listed = {s["name"]: s for s in (await admin.get(URL)).json()}
    assert listed["Intranet"]["documents"] == 1

    # Reservado (en cola o en curso): ni se vuelve a encolar ni se programa.
    async with app.state.sessionmaker() as session:
        assert await sources._claim(session, source["id"], _now())
        await session.commit()
    assert (await admin.post(f"{URL}/{source['id']}/sync")).status_code == 409
    assert await sources.schedule_due() == 0

    # Revisado hace poco: no toca; los desactivados, nunca.
    await sources.sync(source["id"])
    assert await sources.schedule_due() == 0
    assert disabled["enabled"] is False
    async with app.state.sessionmaker() as session:
        row = await session.get(DocumentSource, source["id"])
        assert row is not None
        row.last_sync_at = _now().replace(year=2000)
        await session.commit()
    assert await sources.schedule_due() == 1
    await app.state.tasks.drain()


async def test_delete_with_or_without_documents(
    app: FastAPI, admin: AsyncClient, root: Path
) -> None:
    write(root, "intranet/a.md", "a")
    write(root, "otra/b.md", "b")
    keep = await create(admin)
    remove = await create(admin, name="Otra", location="otra")
    await sync(app, keep["id"])
    await sync(app, remove["id"])

    assert (await admin.delete(f"{URL}/{keep['id']}")).status_code == 204
    assert (await admin.delete(f"{URL}/{remove['id']}?delete_documents=true")).status_code == 204

    docs = (await admin.get(DOCUMENTS)).json()
    assert [(d["filename"], d["origin_id"], d["origin_path"]) for d in docs] == [
        ("a.md", None, None)
    ]
    assert (await admin.get(URL)).json() == []


async def test_deleting_a_chatbot_deletes_its_sources(admin: AsyncClient) -> None:
    chatbot = await admin.post(
        "/api/v1/admin/chatbots", json={"slug": "otro", "name": "Otro", "title": "Otro"}
    )
    assert chatbot.status_code == 201, chatbot.text
    created = await admin.post(
        f"{URL}?chatbot=otro", json={"name": "A", "kind": "smb", "location": "//s/r"}
    )
    assert created.status_code == 201
    assert (await admin.get(URL)).json() == []

    assert (await admin.delete("/api/v1/admin/chatbots/otro")).status_code == 204


# --- SMB -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("\\\\servidor\\docs", ("servidor", "\\\\servidor\\docs")),
        ("//servidor/docs/a/b/", ("servidor", "\\\\servidor\\docs\\a\\b")),
        ("smb://servidor/docs/a", ("servidor", "\\\\servidor\\docs\\a")),
    ],
)
def test_smb_locations(location: str, expected: tuple[str, str]) -> None:
    assert smb_parts(location) == expected


def test_invalid_smb_locations() -> None:
    for location in ("servidor/docs", "\\\\servidor", "C:\\docs"):
        with pytest.raises(SourceError):
            smb_parts(location)


class FakeSmb:
    """`smbclient` simulado: una carpeta en memoria."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.sessions: list[dict[str, Any]] = []
        self.fail: Exception | None = None

    def register_session(self, server: str, **kwargs: Any) -> None:
        if self.fail:
            raise self.fail
        self.sessions.append({"server": server, **kwargs})

    def scandir(self, path: str, **kwargs: Any) -> Iterator[Any]:
        prefix = path.rstrip("\\") + "\\"
        seen: set[str] = set()
        for name, data in self.files.items():
            full = "\\\\srv\\docs\\" + name.replace("/", "\\")
            if not full.startswith(prefix):
                continue
            first, _, rest = full[len(prefix) :].partition("\\")
            if first in seen:
                continue
            seen.add(first)
            yield SimpleNamespace(
                name=first,
                smb_info=SimpleNamespace(
                    file_attributes=0x10 if rest else 0x80,
                    end_of_file=len(data),
                    last_write_time=datetime.fromtimestamp(1000, UTC),
                ),
            )

    def open_file(self, path: str, mode: str, **kwargs: Any) -> Any:
        import io

        name = path.removeprefix("\\\\srv\\docs\\").replace("\\", "/")
        return io.BytesIO(self.files[name])

    def reset_connection_cache(self, **kwargs: Any) -> None:
        self.sessions.append({"reset": True})


async def test_smb_connector(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import smbclient

    fake = FakeSmb({"a.md": b"# A", "Sub/b.md": b"# B", "Sub/.oculto.md": b"x"})
    for name in ("register_session", "scandir", "open_file", "reset_connection_cache"):
        monkeypatch.setattr(smbclient, name, getattr(fake, name))
    connector = SmbConnector("//srv/docs", "DOM\\lector", "clave")

    files = await connector.list_files(recursive=True, limit=10)
    assert [(f.path, f.size) for f in files] == [("Sub/b.md", 3), ("a.md", 3)]
    assert fake.sessions[0]["username"] == "DOM\\lector"
    assert fake.sessions[0]["auth_protocol"] == "ntlm"
    await connector.download("Sub/b.md", tmp_path / "b.md", 100)
    assert (tmp_path / "b.md").read_bytes() == b"# B"
    with pytest.raises(connectors.TooLargeError):
        await connector.download("a.md", tmp_path / "a.md", 1)
    with pytest.raises(SourceError, match="más de 1 ficheros"):
        await connector.list_files(recursive=True, limit=1)
    await connector.close()
    assert fake.sessions[-1] == {"reset": True}

    import socket

    from smbprotocol.exceptions import SMBAuthenticationError

    for cause, text in (
        (socket.gaierror("x"), "No se encuentra el servidor"),
        (ConnectionRefusedError(), "no acepta conexiones"),
    ):
        failure = ValueError("Failed to connect")
        failure.__cause__ = cause
        fake.fail = failure
        with pytest.raises(SourceError, match=text):
            await connector.list_files(recursive=True, limit=10)
    fake.fail = SMBAuthenticationError("bad")
    with pytest.raises(SourceError, match="Usuario o contraseña incorrectos"):
        await connector.list_files(recursive=True, limit=10)


def _now() -> Any:
    from app.db.models import utcnow

    return utcnow()
