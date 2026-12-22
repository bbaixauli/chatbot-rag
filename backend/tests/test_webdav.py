"""Orígenes WebDAV (#180)."""

import base64
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.services.llm import DEFAULT_TLS
from app.services.sources import sync as sync_module
from app.services.sources.connectors import SourceError, TooLargeError
from app.services.sources.webdav import WebDavConnector, webdav_url

BASE = "https://nube.example/remote.php/dav/files/ana/Documentos/"
LAST_MODIFIED = "Mon, 21 Dec 2026 10:00:00 GMT"


class DavServer:
    """Servidor WebDAV simulado: ficheros en memoria bajo `BASE`, con autenticación."""

    def __init__(self, files: dict[str, bytes], auth: str | None = None) -> None:
        self.files = files
        self.auth = auth
        self.requests: list[httpx.Request] = []
        self.ntlm: Any = None

    def _folders(self) -> set[str]:
        folders = {""}
        for name in self.files:
            parts = name.split("/")[:-1]
            for index in range(1, len(parts) + 1):
                folders.add("/".join(parts[:index]))
        return folders

    def _authorized(self, request: httpx.Request) -> httpx.Response | None:
        header = request.headers.get("authorization", "")
        if self.auth is None:
            return None
        if self.auth == "basic":
            expected = "Basic " + base64.b64encode(b"ana:clave").decode()
            if header == expected:
                return None
            return httpx.Response(401, headers={"WWW-Authenticate": 'Basic realm="nube"'})
        if self.auth == "digest":
            if header.startswith("Digest ") and 'username="ana"' in header:
                return None
            return httpx.Response(
                401,
                headers={"WWW-Authenticate": 'Digest realm="nube", nonce="abc", qop="auth"'},
            )
        # NTLM (o NTLM dentro de Negotiate, como IIS), con el lado servidor de pyspnego.
        import spnego

        scheme = "NTLM" if self.auth == "ntlm" else "Negotiate"
        if not header.startswith(f"{scheme} "):
            self.ntlm = spnego.server(protocol="ntlm")
            return httpx.Response(401, headers={"WWW-Authenticate": scheme})
        token = self.ntlm.step(base64.b64decode(header.split(" ", 1)[1]))
        if self.ntlm.complete:
            return None
        return httpx.Response(
            401, headers={"WWW-Authenticate": f"{scheme} {base64.b64encode(token).decode()}"}
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        denied = self._authorized(request)
        if denied is not None:
            return denied
        path = unquote(request.url.path)
        base_path = httpx.URL(BASE).path
        if not path.startswith(base_path):
            return httpx.Response(404)
        relative = path[len(base_path) :].strip("/")
        if request.method == "GET":
            if relative not in self.files:
                return httpx.Response(404)
            return httpx.Response(200, content=self.files[relative])
        if request.method != "PROPFIND":
            return httpx.Response(405)
        if relative not in self._folders():
            return httpx.Response(404)
        return httpx.Response(207, content=self._multistatus(relative))

    def _multistatus(self, folder: str) -> bytes:
        prefix = f"{folder}/" if folder else ""
        entries = [self._entry(folder, collection=True)]
        children = set()
        for name in self.files:
            if name.startswith(prefix):
                children.add(prefix + name[len(prefix) :].split("/")[0])
        for child in sorted(children):
            entries.append(self._entry(child, collection=child in self._folders()))
        return (
            '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
            + "".join(entries)
            + "</d:multistatus>"
        ).encode()

    def _entry(self, name: str, *, collection: bool) -> str:
        href = httpx.URL(BASE).path + quote(name) + ("/" if collection and name else "")
        if collection:
            prop = "<d:resourcetype><d:collection/></d:resourcetype>"
        else:
            data = self.files[name]
            prop = (
                f"<d:resourcetype/><d:getcontentlength>{len(data)}</d:getcontentlength>"
                f"<d:getlastmodified>{LAST_MODIFIED}</d:getlastmodified>"
                f'<d:getetag>"{hash(data) & 0xFFFF:x}"</d:getetag>'
            )
        return (
            f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{prop}</d:prop>"
            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
            "<d:propstat><d:prop><d:quota-used-bytes/></d:prop>"
            "<d:status>HTTP/1.1 404 Not Found</d:status></d:propstat></d:response>"
        )


FILES = {
    "suelto.md": b"# Suelto\n\nTexto suelto.",
    "Normativa/Becas/bases del año.md": "# Bases\n\nBases de las becas. Año 2026.".encode(),
    "Normativa/.DS_Store": b"x",
}


def connector(server: DavServer, username: str | None = None, **kwargs: Any) -> WebDavConnector:
    return WebDavConnector(
        BASE,
        username,
        "clave" if username else None,
        DEFAULT_TLS,
        transport=httpx.MockTransport(server.handle),
        **kwargs,
    )


def test_webdav_urls() -> None:
    assert webdav_url("https://nube/dav") == "https://nube/dav/"
    for bad in ("nube/dav", "ftp://nube/dav", "https://"):
        with pytest.raises(SourceError, match="dirección completa"):
            webdav_url(bad)


@pytest.mark.parametrize("auth", [None, "basic", "digest", "ntlm", "negotiate"])
async def test_lists_and_downloads(
    auth: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows = auth in ("ntlm", "negotiate")
    if windows:
        users = tmp_path / "ntlm-usuarios"
        users.write_text("DOM:ana:clave\n")
        monkeypatch.setenv("NTLM_USER_FILE", str(users))
    server = DavServer(FILES, auth)
    dav = connector(server, "DOM\\ana" if windows else "ana" if auth else None)

    files = await dav.list_files(recursive=True, limit=10)

    assert [(f.path, f.size) for f in files] == [
        ("Normativa/Becas/bases del año.md", len(FILES["Normativa/Becas/bases del año.md"])),
        ("suelto.md", len(FILES["suelto.md"])),
    ]
    assert all(f.version.startswith("etag:") for f in files)
    assert files[0].modified is not None
    await dav.download("Normativa/Becas/bases del año.md", tmp_path / "bases.md", 10_000)
    assert (tmp_path / "bases.md").read_bytes() == FILES["Normativa/Becas/bases del año.md"]
    flat = await dav.list_files(recursive=False, limit=10)
    assert [f.path for f in flat] == ["suelto.md"]
    await dav.close()
    propfinds = [r for r in server.requests if r.method == "PROPFIND"]
    assert all(r.headers["depth"] == "1" for r in propfinds)


async def test_errors_are_explained(tmp_path: Path) -> None:
    server = DavServer(FILES, "basic")
    with pytest.raises(SourceError, match="Usuario o contraseña incorrectos"):
        await connector(server).list_files(recursive=True, limit=10)
    wrong = WebDavConnector(
        BASE, "ana", "mala", DEFAULT_TLS, transport=httpx.MockTransport(server.handle)
    )
    with pytest.raises(SourceError, match="Usuario o contraseña incorrectos"):
        await wrong.list_files(recursive=True, limit=10)

    server = DavServer(FILES)
    dav = connector(server)
    with pytest.raises(TooLargeError):
        await dav.download("suelto.md", tmp_path / "x", 3)
    with pytest.raises(SourceError, match="No existe"):
        await dav.download("otro.md", tmp_path / "x", 100)
    with pytest.raises(SourceError, match="más de 1 ficheros"):
        await dav.list_files(recursive=True, limit=1)

    missing = WebDavConnector(
        BASE + "nada/", None, None, DEFAULT_TLS, transport=httpx.MockTransport(server.handle)
    )
    with pytest.raises(SourceError, match="No existe esa carpeta"):
        await missing.list_files(recursive=True, limit=10)

    def not_dav(request: httpx.Request) -> httpx.Response:
        return httpx.Response(405) if request.method == "PROPFIND" else httpx.Response(200)

    plain = WebDavConnector(BASE, None, None, DEFAULT_TLS, transport=httpx.MockTransport(not_dav))
    with pytest.raises(SourceError, match="no admite WebDAV"):
        await plain.list_files(recursive=True, limit=10)

    def html(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html></html>")

    page = WebDavConnector(BASE, None, None, DEFAULT_TLS, transport=httpx.MockTransport(html))
    with pytest.raises(SourceError, match="no es una carpeta WebDAV"):
        await page.list_files(recursive=True, limit=10)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("rechazada")

    down = WebDavConnector(BASE, None, None, DEFAULT_TLS, transport=httpx.MockTransport(refuse))
    with pytest.raises(SourceError, match=r"No se puede conectar con nube\.example"):
        await down.list_files(recursive=True, limit=10)


# --- Como origen ---------------------------------------------------------------------------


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


async def test_webdav_source(
    app: FastAPI, admin: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = DavServer(dict(FILES), "basic")
    monkeypatch.setattr(
        sync_module,
        "WebDavConnector",
        partial(WebDavConnector, transport=httpx.MockTransport(server.handle)),
    )
    body = {
        "name": "Nube",
        "kind": "webdav",
        "location": BASE,
        "username": "ana",
        "password": "clave",
    }
    test = (await admin.post("/api/v1/admin/sources/test", json=body)).json()
    assert test["ok"] is True
    assert test["files"] == ["Normativa/Becas/bases del año.md", "suelto.md"]
    bad = await admin.post("/api/v1/admin/sources", json={**body, "location": "nube/dav"})
    assert bad.status_code == 422

    source = (await admin.post("/api/v1/admin/sources", json=body)).json()
    stats = await app.state.sources.sync(source["id"])
    await app.state.tasks.drain()
    assert (stats.added, stats.errors) == (2, [])

    # Con otro etag (contenido nuevo), se actualiza.
    server.files["suelto.md"] = b"# Suelto\n\nTexto suelto, cambiado."
    stats = await app.state.sources.sync(source["id"])
    await app.state.tasks.drain()
    assert stats.updated == 1
    documents = (await admin.get("/api/v1/admin/documents")).json()
    categories = {c["id"]: c["name"] for c in (await admin.get("/api/v1/admin/categories")).json()}
    assert {d["origin_path"]: categories.get(d["category_id"]) for d in documents} == {
        "suelto.md": None,
        "Normativa/Becas/bases del año.md": "Normativa - Becas",
    }
