"""Quién puede usar cada chatbot (#130): todos los endpoints del chat y del widget."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from ldap3 import Connection
from ldap3.core.exceptions import LDAPInvalidDnError, LDAPSocketReceiveError
from pydantic import SecretStr

from app.api import auth
from app.core.config import Settings
from app.core.ldap_auth import DirectoryUnavailableError
from app.db.models import DEFAULT_CHATBOT_ID, Chatbot
from app.main import create_app
from app.services.chatbots import Viewer, can_use, find_chatbot, group_mark
from app.services.documents import BytesReader
from app.services.widget import WidgetConfig, WidgetRepository, WidgetSigner
from tests.conftest import parse_sse, set_config
from tests.factories import MARKDOWN
from tests.ldap_fixtures import (
    AUDITOR_GROUP,
    PASSWORDS,
    ldap_settings,
    mock_authenticator,
    users_config,
)

API = "/api/v1"
ORIGIN = "https://www.ejemplo.es"
# Luis es miembro de este grupo; Ana (administradora) y «largo», no.
GROUP = AUDITOR_GROUP
CHATBOTS = ("general", "abierto", "grupo", "apagado")


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return ldap_settings(settings)


@pytest.fixture(autouse=True)
def directory(app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    app.state.ldap = mock_authenticator(settings)
    monkeypatch.setattr(auth, "FAILED_LOGIN_DELAY_SECONDS", 0)


@pytest.fixture(autouse=True)
async def documents(app: FastAPI) -> dict[str, str]:
    """Cuatro chatbots: cualquiera con cuenta, también anónimo, de un grupo y desactivado.
    Devuelve el documento de cada uno."""
    async with app.state.sessionmaker() as session:
        session.add_all(
            [
                Chatbot(slug="abierto", title="Abierto", anonymous_allowed=True, updated_by="t"),
                Chatbot(slug="grupo", title="Grupo", ldap_group_dn=GROUP, updated_by="t"),
                Chatbot(
                    slug="apagado",
                    title="Apagado",
                    enabled=False,
                    anonymous_allowed=True,
                    updated_by="t",
                ),
            ]
        )
        await session.commit()
    result = {}
    for slug in CHATBOTS:
        uploaded = await app.state.documents.upload(
            "guia.md",
            BytesReader(f"{MARKDOWN}\n{slug}".encode()),
            "admin",
            chatbot_id=(await chatbot(app, slug)).id,
        )
        result[slug] = uploaded.document.id
    await app.state.tasks.drain()
    return result


async def chatbot(app: FastAPI, slug: str) -> Chatbot:
    async with app.state.sessionmaker() as session:
        found = await find_chatbot(session, slug)
        assert found is not None
        return found


async def change(app: FastAPI, slug: str, **values: Any) -> None:
    async with app.state.sessionmaker() as session:
        row = await session.get_one(Chatbot, (await chatbot(app, slug)).id)
        for name, value in values.items():
            setattr(row, name, value)
        await session.commit()


def browser(app: FastAPI, **headers: str) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers)


async def login(client: AsyncClient, who: str) -> None:
    if who == "anónimo":
        response = await client.post(f"{API}/auth/anonymous")
    else:
        password = {**PASSWORDS, "largo": "clave-larga"}[who]
        response = await client.post(
            f"{API}/auth/session", json={"username": who, "password": password}
        )
    assert response.status_code == 200, response.text


async def ask(client: AsyncClient, **body: Any) -> str:
    """Pregunta y devuelve la conversación."""
    response = await client.post(f"{API}/chat", json={"message": "hola", **body})
    assert response.status_code == 200, response.text
    conversation: str = dict(parse_sse(response.text))["conversation"]["id"]
    return conversation


@dataclass
class Request:
    method: str
    path: str
    json: dict[str, Any] | None = None


def requests_for(slug: str, document_id: str) -> list[Request]:
    """Todas las formas de usar un chatbot (sin conversaciones previas)."""
    return [
        Request("GET", f"/chat/config?chatbot={slug}"),
        Request("GET", f"/conversations?chatbot={slug}"),
        Request("POST", "/conversations", {"chatbot": slug}),
        Request("GET", f"/documents?chatbot={slug}"),
        Request("GET", f"/documents/{document_id}/file"),
        Request("POST", "/chat", {"chatbot": slug, "message": "hola"}),
    ]


# --- Matriz usuario por chatbot ---


@pytest.mark.parametrize(
    ("who", "expected"),
    [
        ("ana", {"general", "abierto", "grupo"}),  # administradora, sin ser del grupo
        ("luis", {"general", "abierto", "grupo"}),  # del grupo
        ("largo", {"general", "abierto"}),  # con cuenta, sin grupo
        ("anónimo", {"abierto"}),
    ],
)
async def test_who_can_use_each_chatbot(
    app: FastAPI, client: AsyncClient, documents: dict[str, str], who: str, expected: set[str]
) -> None:
    await login(client, who)

    listed = (await client.get(f"{API}/chatbots")).json()
    assert {c["slug"] for c in listed} == expected
    assert set(listed[0]) == {"slug", "title", "description"}
    for slug in CHATBOTS:
        for request in requests_for(slug, documents[slug]):
            response = await client.request(
                request.method, f"{API}{request.path}", json=request.json
            )
            allowed = slug in expected
            assert (response.status_code < 300) is allowed, (slug, request, response.status_code)
            if not allowed:
                assert response.status_code == 404
                # Igual que si no existiera.
                assert response.json()["detail"] in (
                    "Chatbot no encontrado",
                    "Documento no encontrado",
                )


async def test_nothing_without_a_session(client: AsyncClient, documents: dict[str, str]) -> None:
    assert (await client.get(f"{API}/chatbots")).status_code == 401
    for slug in CHATBOTS:
        for request in requests_for(slug, documents[slug]):
            response = await client.request(
                request.method, f"{API}{request.path}", json=request.json
            )
            assert response.status_code == 401, request


def test_every_public_route_is_known() -> None:
    """Si se añade un endpoint fuera de la administración, hay que decidir si comprueba el
    chatbot y añadirlo a los tests de este fichero."""
    paths = create_app(Settings(environment="test")).openapi()["paths"]
    routes = {
        f"{method.upper()} {path.removeprefix(API)}" for path in paths for method in paths[path]
    }
    public = {route for route in routes if " /admin" not in route}
    assert public == {
        # Comprueban el chatbot.
        "GET /chatbots",
        "GET /chat/config",
        "POST /chat",
        "GET /conversations",
        "POST /conversations",
        "GET /conversations/{conversation_id}",
        "PATCH /conversations/{conversation_id}",
        "DELETE /conversations/{conversation_id}",
        "GET /conversations/{conversation_id}/messages",
        "GET /documents",
        "GET /documents/{document_id}/file",
        "GET /widget/config",
        "POST /widget/session",
        "POST /widget/chat",
        "GET /widget/documents/{document_id}/file",
        # Solo el icono, que es público.
        "GET /widget/icon",
        # De toda la aplicación.
        "GET /health",
        "GET /auth/session",
        "POST /auth/session",
        "DELETE /auth/session",
        "POST /auth/anonymous",
        "GET /appearance",
        "GET /appearance.css",
        "GET /appearance/logo",
    }


@pytest.mark.parametrize("admin", [True, False])
@pytest.mark.parametrize("mode", ["ldap", "none"])
def test_contradictory_settings_are_refused(mode: str, admin: bool) -> None:
    """Un grupo y acceso anónimo a la vez: no entra nadie sin cuenta."""
    both = Chatbot(slug="x", enabled=True, anonymous_allowed=True, ldap_group_dn=GROUP)
    marks = frozenset({group_mark(GROUP)})
    assert can_use(both, Viewer(mode, is_admin=admin, is_anonymous=True, groups=marks)) is admin
    off = Chatbot(slug="x", enabled=False, anonymous_allowed=True)
    assert can_use(off, Viewer(mode, is_admin=admin)) is False


def test_group_marks_ignore_case_and_spaces() -> None:
    assert group_mark(" CN=Grupo,DC=Org ") == group_mark("cn=grupo,dc=org")
    assert group_mark("cn=a,dc=org") != group_mark("cn=b,dc=org")


# --- Conversaciones ---


async def test_conversations_are_listed_by_chatbot(client: AsyncClient) -> None:
    await login(client, "luis")
    mine = await ask(client, chatbot="grupo")
    default = await ask(client)

    async def listed(query: str = "") -> list[str]:
        return [c["id"] for c in (await client.get(f"{API}/conversations{query}")).json()]

    assert await listed("?chatbot=grupo") == [mine]
    assert await listed("?chatbot=abierto") == []
    assert await listed() == [default]
    detail = (await client.get(f"{API}/conversations/{mine}")).json()
    assert (detail["id"], detail["chatbot"]) == (mine, "grupo")
    # Continúa en su chatbot sin indicarlo, y no en otro.
    assert await ask(client, conversation_id=mine) == mine
    for slug in ("abierto", "general"):
        response = await client.post(
            f"{API}/chat", json={"message": "x", "conversation_id": mine, "chatbot": slug}
        )
        assert response.status_code == 404


async def assert_hidden(client: AsyncClient, conversation: str) -> None:
    url = f"{API}/conversations/{conversation}"
    for response in (
        await client.get(url),
        await client.get(f"{url}/messages"),
        await client.patch(url, json={"title": "x"}),
        await client.delete(url),
        await client.post(f"{API}/chat", json={"message": "x", "conversation_id": conversation}),
    ):
        assert response.status_code == 404


async def test_other_users_conversations_stay_hidden(app: FastAPI, client: AsyncClient) -> None:
    await login(client, "luis")
    conversation = await ask(client, chatbot="abierto")
    async with browser(app) as other:
        await login(other, "ana")  # también si administra
        await assert_hidden(other, conversation)


@pytest.mark.parametrize(
    "change_to",
    [{"enabled": False}, {"ldap_group_dn": "cn=otro,dc=ejemplo,dc=org"}],
)
async def test_losing_access_takes_effect_at_once(
    app: FastAPI, client: AsyncClient, documents: dict[str, str], change_to: dict[str, Any]
) -> None:
    await login(client, "luis")
    conversation = await ask(client, chatbot="grupo")

    await change(app, "grupo", **change_to)

    await assert_hidden(client, conversation)
    for request in requests_for("grupo", documents["grupo"]):
        response = await client.request(request.method, f"{API}{request.path}", json=request.json)
        assert response.status_code == 404, request
    # Se conservan: al recuperar el acceso se vuelven a ver.
    await change(app, "grupo", enabled=True, ldap_group_dn=GROUP)
    assert (await client.get(f"{API}/conversations/{conversation}")).status_code == 200


# --- Grupos del directorio ---


async def test_a_new_group_needs_a_new_login(app: FastAPI, client: AsyncClient) -> None:
    await change(app, "grupo", ldap_group_dn=None)
    await login(client, "luis")
    await change(app, "grupo", ldap_group_dn=GROUP)
    assert (await client.get(f"{API}/chat/config?chatbot=grupo")).status_code == 404
    await login(client, "luis")
    assert (await client.get(f"{API}/chat/config?chatbot=grupo")).status_code == 200


async def test_a_wrong_group_does_not_prevent_logging_in(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await change(app, "abierto", ldap_group_dn="esto no es un DN")
    search = Connection.search

    def picky(self: Connection, base: str, *args: Any, **kwargs: Any) -> Any:
        if base == "esto no es un DN":
            raise LDAPInvalidDnError("DN no válido")
        return search(self, base, *args, **kwargs)

    monkeypatch.setattr(Connection, "search", picky)
    await login(client, "luis")
    listed = {c["slug"] for c in (await client.get(f"{API}/chatbots")).json()}
    assert listed == {"general", "grupo"}


def test_connection_problems_are_not_taken_as_not_being_a_member(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    authenticator = mock_authenticator(settings)
    search = Connection.search

    def broken(self: Connection, base: str, *args: Any, **kwargs: Any) -> Any:
        if base == GROUP:
            raise LDAPSocketReceiveError("conexión cortada")
        return search(self, base, *args, **kwargs)

    monkeypatch.setattr(Connection, "search", broken)
    with pytest.raises(DirectoryUnavailableError):
        authenticator.authenticate("luis", PASSWORDS["luis"], [GROUP])


def test_groups_are_only_those_asked_for(settings: Settings) -> None:
    authenticator = mock_authenticator(users_config(settings))
    assert authenticator.authenticate("luis", PASSWORDS["luis"], [GROUP]).groups == (GROUP,)
    assert authenticator.authenticate("luis", PASSWORDS["luis"]).groups == ()
    assert authenticator.authenticate("ana", PASSWORDS["ana"], [GROUP]).groups == ()


# --- Acceso anónimo ---


async def test_anonymous_login_needs_an_anonymous_chatbot(
    app: FastAPI, client: AsyncClient
) -> None:
    session = f"{API}/auth/session"
    assert (await client.get(session)).json()["anonymous_allowed"] is True
    await login(client, "anónimo")

    # El otro que lo permite está desactivado: no cuenta.
    await change(app, "abierto", anonymous_allowed=False)
    assert (await client.get(f"{API}/chatbots")).status_code == 401
    assert (await client.get(session)).json()["anonymous_allowed"] is False
    assert (await client.post(f"{API}/auth/anonymous")).status_code == 403


# --- Sin LDAP ---


async def test_without_ldap_group_chatbots_are_hidden(
    app: FastAPI, client: AsyncClient, documents: dict[str, str]
) -> None:
    await set_config(app, "users", auth_mode="none")
    listed = {c["slug"] for c in (await client.get(f"{API}/chatbots")).json()}
    assert listed == {"general", "abierto"}
    for slug in ("grupo", "apagado"):
        for request in requests_for(slug, documents[slug]):
            response = await client.request(
                request.method, f"{API}{request.path}", json=request.json
            )
            assert response.status_code == 404, (slug, request)

    # Con la cuenta local de administración abierta, todos los activos.
    response = await client.post(
        f"{API}/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert response.status_code == 200
    listed = {c["slug"] for c in (await client.get(f"{API}/chatbots")).json()}
    assert listed == {"general", "abierto", "grupo"}
    # Sus conversaciones siguen siendo del usuario del chat: al cerrarla dejan de verse.
    conversation = await ask(client, chatbot="grupo")
    await client.delete(f"{API}/admin/session")
    await assert_hidden(client, conversation)


# --- Widget ---


@pytest.fixture
async def widgets(app: FastAPI) -> None:
    """Widget activado en todos los chatbots, con orígenes distintos."""
    async with app.state.sessionmaker() as session:
        for slug in CHATBOTS:
            row = await chatbot(app, slug)
            config = WidgetConfig(enabled=True, allowed_origins=(f"https://{slug}.es",))
            await WidgetRepository(session, row.id).save(config, "t")
        await session.commit()


@pytest.fixture
async def host(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with browser(app, Origin="https://abierto.es") as client:
        yield client


async def token_for(client: AsyncClient, slug: str) -> str:
    response = await client.post(f"{API}/widget/session?chatbot={slug}")
    assert response.status_code == 200, response.text
    token: str = response.json()["token"]
    return token


@pytest.mark.parametrize("slug", ["general", "grupo", "apagado", "no-existe"])
async def test_the_widget_needs_an_anonymous_chatbot(
    app: FastAPI, widgets: None, slug: str
) -> None:
    async with browser(app, Origin=f"https://{slug}.es") as client:
        assert (await client.get(f"{API}/widget/config?chatbot={slug}")).status_code == 403
        assert (await client.post(f"{API}/widget/session?chatbot={slug}")).status_code == 403


async def test_each_widget_only_works_from_its_origins(
    app: FastAPI, widgets: None, host: AsyncClient
) -> None:
    await change(app, "general", anonymous_allowed=True)
    for slug, allowed in (("abierto", True), ("general", False)):
        preflight = await host.options(
            f"{API}/widget/chat?chatbot={slug}",
            headers={"Access-Control-Request-Method": "POST"},
        )
        assert (preflight.status_code == 204) is allowed
        response = await host.post(f"{API}/widget/session?chatbot={slug}")
        assert (response.status_code == 200) is allowed
        assert ("access-control-allow-origin" in response.headers) is allowed


async def test_tokens_only_work_in_their_chatbot(
    app: FastAPI, widgets: None, host: AsyncClient
) -> None:
    # Dos widgets disponibles en la misma web.
    await change(app, "general", anonymous_allowed=True)
    async with app.state.sessionmaker() as session:
        config = WidgetConfig(enabled=True, allowed_origins=("https://abierto.es",))
        await WidgetRepository(session, DEFAULT_CHATBOT_ID).save(config, "t")
        await session.commit()
    token = await token_for(host, "abierto")
    headers = {"Authorization": f"Bearer {token}"}
    body = {"message": "hola"}

    response = await host.post(f"{API}/widget/chat?chatbot=abierto", json=body, headers=headers)
    assert response.status_code == 200
    conversation = dict(parse_sse(response.text))["conversation"]["id"]
    for query in ("", "?chatbot=general"):
        response = await host.post(f"{API}/widget/chat{query}", json=body, headers=headers)
        assert response.status_code == 401
    # Ni se puede continuar con el token de otro.
    other = {"Authorization": f"Bearer {await token_for(host, 'general')}"}
    response = await host.post(
        f"{API}/widget/chat?chatbot=general",
        json={**body, "conversation_id": conversation},
        headers=other,
    )
    assert response.status_code == 404


def test_tokens_issued_before_are_of_the_default_chatbot() -> None:
    signer = WidgetSigner("x" * 32)
    token = signer._sessions.dumps({"u": "anon:1", "s": "s", "o": ORIGIN})
    assert signer.verify_session(token, ORIGIN, DEFAULT_CHATBOT_ID).chatbot_id == DEFAULT_CHATBOT_ID


async def test_signed_links_stop_working_with_the_widget(
    app: FastAPI, widgets: None, client: AsyncClient, documents: dict[str, str]
) -> None:
    signer: WidgetSigner = app.state.widget_signer

    async def status(slug: str) -> int:
        document_id = documents[slug]
        signature = signer.sign_document(document_id)
        url = f"{API}/widget/documents/{document_id}/file?t={signature}"
        return (await client.get(url)).status_code

    # Aunque la firma sea válida, cuenta el chatbot del documento.
    assert await status("abierto") == 200
    for slug in ("general", "grupo", "apagado"):
        assert await status(slug) == 403
    await change(app, "abierto", enabled=False)
    assert await status("abierto") == 403
    gone = signer.sign_document("no-existe")
    response = await client.get(f"{API}/widget/documents/no-existe/file?t={gone}")
    assert response.status_code == 404


async def test_each_widget_has_its_icon(app: FastAPI, widgets: None, host: AsyncClient) -> None:
    icon = {"content_type": "image/png", "data": "AAAA"}
    await change(app, "abierto", widget_icon=icon)
    url = (await host.get(f"{API}/widget/config?chatbot=abierto")).json()["icon_url"]
    assert "chatbot=abierto" in url
    assert (await host.get(url)).status_code == 200
    assert (await host.get(f"{API}/widget/icon")).status_code == 404
