"""Widget de chat para otras webs (#31): bloqueo, CORS, tokens y enlaces firmados."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.auth import ANONYMOUS_SESSION_PREFIX
from app.core.config import Settings
from app.db.models import DEFAULT_CHATBOT_ID, Chatbot, Conversation, QuestionLog
from app.services.access import AccessConfig
from app.services.documents import BytesReader
from app.services.widget import (
    InvalidTokenError,
    WidgetConfig,
    WidgetError,
    WidgetRepository,
    WidgetSigner,
    availability,
    normalize_origin,
    validate,
)
from tests.conftest import ScriptedLLM, parse_sse
from tests.factories import MARKDOWN

ORIGIN = "https://www.ejemplo.es"
OTHER_ORIGIN = "https://otra.ejemplo.es"
WIDGET = "/api/v1/admin/widget"
ACCESS = "/api/v1/admin/access"
CREDENTIALS = {"username": "admin", "password": "secreto"}


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    settings.rag_min_score = 0.2
    settings.chunk_size_chars = 300
    return settings


@pytest.fixture
async def admin_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/v1/admin/session", json=CREDENTIALS)
        assert response.status_code == 200, response.text
        yield client


@pytest.fixture
async def host(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Navegador en la web anfitriona: cada petición lleva su `Origin` y ninguna cookie."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers={"Origin": ORIGIN}
    ) as client:
        yield client


async def configure(
    admin_client: AsyncClient,
    *,
    private_sessions: bool = True,
    enabled: bool = True,
    origins: tuple[str, ...] = (ORIGIN,),
) -> dict[str, Any]:
    response = await admin_client.put(ACCESS, json={"private_sessions": private_sessions})
    assert response.status_code == 200, response.text
    response = await admin_client.put(
        WIDGET, json={"enabled": enabled, "allowed_origins": list(origins)}
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def new_token(client: AsyncClient) -> str:
    response = await client.post("/api/v1/widget/session")
    assert response.status_code == 200, response.text
    token: str = response.json()["token"]
    return token


async def ask(
    client: AsyncClient, token: str, message: str, conversation_id: str | None = None
) -> list[tuple[str, dict[str, Any]]]:
    response = await client.post(
        "/api/v1/widget/chat",
        json={"message": message, "conversation_id": conversation_id},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


# --- Unidades ---


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://Www.Ejemplo.es", "https://www.ejemplo.es"),
        ("https://www.ejemplo.es/", "https://www.ejemplo.es"),
        ("https://www.ejemplo.es:443", "https://www.ejemplo.es"),
        ("http://intranet:8080", "http://intranet:8080"),
        ("http://[::1]:3000", "http://[::1]:3000"),
    ],
)
def test_origins_are_normalized(value: str, expected: str) -> None:
    assert normalize_origin(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "www.ejemplo.es",
        "ftp://www.ejemplo.es",
        "https://www.ejemplo.es/pagina",
        "https://www.ejemplo.es?a=1",
        "https://usuario:clave@www.ejemplo.es",
        "https://www.ejemplo.es:99999",
        "https://",
    ],
)
def test_invalid_origins_are_rejected(value: str) -> None:
    with pytest.raises(WidgetError):
        normalize_origin(value)


def test_validate_removes_duplicates_and_blank_lines() -> None:
    config = validate(
        {"enabled": True, "allowed_origins": [ORIGIN, "", f"{ORIGIN}/", "HTTPS://WWW.EJEMPLO.ES"]}
    )
    assert config.allowed_origins == (ORIGIN,)
    assert config.title == "Asistente"
    assert config.allows(ORIGIN)
    assert not config.allows(OTHER_ORIGIN)
    assert not config.allows(None)
    assert not config.allows("no es un origen")


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"allowed_origins": ORIGIN}, "deben ser una lista"),
        ({"allowed_origins": [1]}, "deben ser textos"),
        ({"allowed_origins": [f"https://w{i}.es" for i in range(51)]}, "Como mucho 50"),
        ({"position": "arriba"}, "Posición no admitida"),
        ({"title": 3}, "Título: debe ser un texto"),
        ({"button_label": "x" * 81}, "Texto del botón: como mucho 80"),
    ],
)
def test_validate_rejects_invalid_values(raw: dict[str, Any], message: str) -> None:
    with pytest.raises(WidgetError, match=message):
        validate(raw)


def test_validate_falls_back_to_default_texts() -> None:
    config = validate({"title": "  ", "button_label": None})
    assert (config.title, config.button_label) == ("Asistente", "Abrir el chat")


async def test_an_invalid_stored_value_disables_the_widget(app: FastAPI) -> None:
    async with app.state.sessionmaker() as session:
        chatbot = await session.get_one(Chatbot, DEFAULT_CHATBOT_ID)
        chatbot.widget = {"enabled": True, "position": "x"}
        await session.commit()
        assert await WidgetRepository(session, DEFAULT_CHATBOT_ID).get() == WidgetConfig()
        assert await WidgetRepository(session, DEFAULT_CHATBOT_ID).delete_icon() is False


def test_tokens_with_an_unexpected_payload_are_rejected() -> None:
    signer = WidgetSigner("x" * 32)
    serializer = signer._sessions
    for payload in ([1], {"u": "ldap-user", "s": "s", "o": ORIGIN}, {"u": "anon:x", "o": ORIGIN}):
        with pytest.raises(InvalidTokenError):
            signer.verify_session(serializer.dumps(payload), ORIGIN, 1)


def test_availability_requires_anonymous_sessions_activation_and_origins() -> None:
    widget = WidgetConfig(enabled=True, allowed_origins=(ORIGIN,))
    ldap_ok = AccessConfig(anonymous_allowed=True)
    private_ok = AccessConfig(private_sessions=True)

    assert availability(widget, ldap_ok, "ldap").available
    assert availability(widget, private_ok, "none").available
    # Sin LDAP no vale el historial compartido; con LDAP, las sesiones privadas no cuentan.
    assert availability(widget, AccessConfig(), "none").reason == (
        "Las sesiones privadas no están activadas"
    )
    assert availability(widget, private_ok, "ldap").reason == "El acceso anónimo no está permitido"
    assert availability(WidgetConfig(allowed_origins=(ORIGIN,)), private_ok, "none").reason == (
        "El widget no está activado"
    )
    assert availability(WidgetConfig(enabled=True), private_ok, "none").reason == (
        "No hay ningún origen permitido"
    )


def test_tokens_are_bound_to_their_origin_and_expire() -> None:
    signer = WidgetSigner("x" * 32)
    token, identity = signer.new_session(ORIGIN, 1)

    assert identity.user_id.startswith(ANONYMOUS_SESSION_PREFIX)
    assert signer.verify_session(token, ORIGIN, 1) == identity
    with pytest.raises(InvalidTokenError):
        signer.verify_session(token, OTHER_ORIGIN, 1)
    with pytest.raises(InvalidTokenError):
        signer.verify_session(token, ORIGIN, 1, max_age=-1)
    with pytest.raises(InvalidTokenError):
        signer.verify_session(token + "x", ORIGIN, 1)
    with pytest.raises(InvalidTokenError):
        WidgetSigner("y" * 32).verify_session(token, ORIGIN, 1)


def test_document_links_are_bound_to_their_document_and_expire() -> None:
    signer = WidgetSigner("x" * 32)
    signature = signer.sign_document("doc-1")

    assert signer.verify_document(signature, "doc-1")
    assert not signer.verify_document(signature, "doc-2")
    assert not signer.verify_document(signature, "doc-1", max_age=-1)
    assert not signer.verify_document("", "doc-1")
    # La firma de una sesión no sirve como enlace (y al revés).
    token, _ = signer.new_session(ORIGIN, 1)
    assert not signer.verify_document(token, "doc-1")


# --- Administración ---


async def test_admin_requires_login(client: AsyncClient) -> None:
    assert (await client.get(WIDGET)).status_code == 401
    assert (await client.put(WIDGET, json={})).status_code == 401


async def test_admin_shows_why_the_widget_is_unavailable(admin_client: AsyncClient) -> None:
    response = await admin_client.get(WIDGET)
    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "allowed_origins": [],
        "title": "Asistente",
        "button_label": "Abrir el chat",
        "position": "right",
        "icon_url": None,
        "available": False,
        "unavailable_reason": "Las sesiones privadas no están activadas",
    }

    data = await configure(admin_client, origins=(f"{ORIGIN}/", "http://intranet:8080"))
    assert data["available"] is True
    assert data["unavailable_reason"] is None
    assert data["allowed_origins"] == [ORIGIN, "http://intranet:8080"]


async def test_admin_rejects_invalid_origins_and_enabling_without_origins(
    admin_client: AsyncClient,
) -> None:
    response = await admin_client.put(
        WIDGET, json={"enabled": False, "allowed_origins": [f"{ORIGIN}/chat"]}
    )
    assert response.status_code == 422
    assert "no puede llevar ruta" in response.json()["detail"]

    response = await admin_client.put(WIDGET, json={"enabled": True, "allowed_origins": []})
    assert response.status_code == 422
    assert "al menos un origen" in response.json()["detail"]


async def test_icon_upload_and_reset(
    admin_client: AsyncClient, client: AsyncClient, host: AsyncClient
) -> None:
    await configure(admin_client)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'

    response = await admin_client.put(
        f"{WIDGET}/icon", files={"file": ("icono.svg", svg, "image/svg+xml")}
    )
    assert response.status_code == 200, response.text
    icon_url = response.json()["icon_url"]
    assert icon_url.startswith("/api/v1/widget/icon?v=")
    assert (await host.get("/api/v1/widget/config")).json()["icon_url"] == icon_url

    icon = await client.get(icon_url)
    assert icon.status_code == 200
    assert icon.content == svg
    assert icon.headers["content-type"] == "image/svg+xml"
    assert "sandbox" in icon.headers["content-security-policy"]
    assert icon.headers["cross-origin-resource-policy"] == "cross-origin"

    response = await admin_client.put(
        f"{WIDGET}/icon", files={"file": ("icono.txt", b"hola", "text/plain")}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Formato no admitido: usa SVG, PNG o WebP"

    response = await admin_client.delete(f"{WIDGET}/icon")
    assert response.json()["icon_url"] is None
    assert (await client.get("/api/v1/widget/icon")).status_code == 404


# --- Bloqueo ---


async def test_unavailable_until_anonymous_sessions_and_widget_are_enabled(
    admin_client: AsyncClient, host: AsyncClient
) -> None:
    # Sin configurar.
    assert (await host.get("/api/v1/widget/config")).status_code == 403
    # Sin sesiones privadas (historial compartido): no vale.
    await configure(admin_client, private_sessions=False)
    assert (await host.get("/api/v1/widget/config")).status_code == 403
    assert (await host.post("/api/v1/widget/session")).status_code == 403
    # Con sesiones privadas, pero desactivado.
    await configure(admin_client, enabled=False)
    assert (await host.get("/api/v1/widget/config")).status_code == 403
    # Activado.
    await configure(admin_client)
    response = await host.get("/api/v1/widget/config")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["title"] == "Asistente"
    assert data["colors"]["marca"] == "#2563eb"
    assert data["suggested_questions"] == []


async def test_only_allowed_origins_can_use_the_widget(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await configure(admin_client)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as no_origin:
        assert (await no_origin.post("/api/v1/widget/session")).status_code == 403
    async with AsyncClient(
        transport=transport, base_url="http://test", headers={"Origin": OTHER_ORIGIN}
    ) as other:
        response = await other.post("/api/v1/widget/session")
        assert response.status_code == 403
        assert "access-control-allow-origin" not in response.headers


async def test_disabling_anonymous_sessions_invalidates_issued_tokens(
    admin_client: AsyncClient, host: AsyncClient
) -> None:
    await configure(admin_client)
    token = await new_token(host)
    await ask(host, token, "Hola")

    await admin_client.put(ACCESS, json={"private_sessions": False})

    response = await host.post(
        "/api/v1/widget/chat",
        json={"message": "Hola"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    # El origen sigue permitido: el widget puede leer el motivo.
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.json()["detail"] == "El chat no está disponible en esta web"


# --- CORS ---


async def test_preflight_only_for_allowed_origins(
    admin_client: AsyncClient, client: AsyncClient
) -> None:
    await configure(admin_client)
    preflight = {"Access-Control-Request-Method": "POST"}

    response = await client.options(
        "/api/v1/widget/chat", headers={**preflight, "Origin": f"{ORIGIN}"}
    )
    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "Authorization" in response.headers["access-control-allow-headers"]
    assert "access-control-allow-credentials" not in response.headers

    response = await client.options(
        "/api/v1/widget/chat", headers={**preflight, "Origin": OTHER_ORIGIN}
    )
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


async def test_cors_is_limited_to_the_widget_routes(
    admin_client: AsyncClient, host: AsyncClient
) -> None:
    await configure(admin_client)
    response = await host.get("/api/v1/widget/config")
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "Origin" in response.headers["vary"]

    for path in ("/api/v1/health", "/api/v1/chat/config", "/api/v1/conversations"):
        response = await host.get(path)
        assert "access-control-allow-origin" not in response.headers, path
    response = await host.options("/api/v1/chat", headers={"Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in response.headers


# --- Chat ---


async def test_widget_chat_uses_its_own_anonymous_identity(
    app: FastAPI, admin_client: AsyncClient, host: AsyncClient, llm: ScriptedLLM
) -> None:
    await configure(admin_client)
    token = await new_token(host)

    events = await ask(host, token, "¿Cuántos días de vacaciones tengo?")
    assert [kind for kind, _ in events] == ["conversation", "token", "token", "token", "done"]
    conversation_id = events[0][1]["id"]
    events = await ask(host, token, "¿Y con cuánta antelación?", conversation_id)
    assert events[0][1]["id"] == conversation_id
    # El historial llega al modelo: es la misma conversación.
    assert [m.content for m in llm.calls[1] if m.role == "user"][-2:] == [
        "¿Cuántos días de vacaciones tengo?",
        "¿Y con cuánta antelación?",
    ]

    async with app.state.sessionmaker() as session:
        conversation = await session.get(Conversation, conversation_id)
        assert conversation is not None
        assert conversation.user_id.startswith(ANONYMOUS_SESSION_PREFIX)
        records = (await session.scalars(select(QuestionLog))).all()
    assert {r.access_kind for r in records} == {"widget"}
    assert len({r.session_id for r in records}) == 1
    assert {r.user_display_name for r in records} == {"Anónimo"}

    # Otro visitante (otro token) no puede seguir esa conversación.
    other = await new_token(host)
    response = await host.post(
        "/api/v1/widget/chat",
        json={"message": "Hola", "conversation_id": conversation_id},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


async def test_widget_chat_requires_a_valid_token_for_this_origin(
    admin_client: AsyncClient, app: FastAPI, host: AsyncClient
) -> None:
    await configure(admin_client, origins=(ORIGIN, OTHER_ORIGIN))
    token = await new_token(host)

    for headers in ({}, {"Authorization": "Basic x"}, {"Authorization": f"Bearer {token}x"}):
        response = await host.post("/api/v1/widget/chat", json={"message": "Hola"}, headers=headers)
        assert response.status_code == 401, headers

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers={"Origin": OTHER_ORIGIN}
    ) as other:
        response = await other.post(
            "/api/v1/widget/chat",
            json={"message": "Hola"},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 401


async def test_widget_chat_validates_the_message(
    admin_client: AsyncClient, host: AsyncClient
) -> None:
    await configure(admin_client)
    token = await new_token(host)
    headers = {"Authorization": f"Bearer {token}"}

    response = await host.post("/api/v1/widget/chat", json={"message": "   "}, headers=headers)
    assert response.status_code == 422
    response = await host.post(
        "/api/v1/widget/chat", json={"message": "x" * 100_000}, headers=headers
    )
    assert response.status_code == 422


async def test_sources_link_to_signed_originals(
    app: FastAPI,
    admin_client: AsyncClient,
    client: AsyncClient,
    host: AsyncClient,
    llm: ScriptedLLM,
) -> None:
    await configure(admin_client)
    result = await app.state.documents.upload(
        "guia.md", BytesReader(MARKDOWN.encode()), "admin", chatbot_id=DEFAULT_CHATBOT_ID
    )
    await app.state.tasks.drain()
    document_id = result.document.id
    llm.chunks = ["Tienes 23 días de vacaciones [1]."]
    token = await new_token(host)

    events = await ask(host, token, "¿Cuántos días de vacaciones tengo al año?")

    [source] = next(data["sources"] for kind, data in events if kind == "sources")
    assert source["document_id"] == document_id
    file_url = source["file_url"]
    assert file_url.startswith(f"/api/v1/widget/documents/{document_id}/file?t=")
    # Se abre en una pestaña nueva: sin Origin, sin token y sin cookie.
    response = await client.get(file_url)
    assert response.status_code == 200
    assert "23 días laborables" in response.text
    # La firma no sirve para otro documento ni manipulada.
    signature = file_url.split("?t=")[1]
    assert (
        await client.get(f"/api/v1/widget/documents/otro/file?t={signature}")
    ).status_code == 403
    assert (await client.get(f"{file_url}x")).status_code == 403
    assert (await client.get(f"/api/v1/widget/documents/{document_id}/file")).status_code == 403
    # Al desactivar el widget, los enlaces dejan de valer.
    await configure(admin_client, enabled=False)
    assert (await client.get(file_url)).status_code == 403


async def test_regular_chat_sources_have_no_signed_link(
    app: FastAPI, admin_client: AsyncClient, llm: ScriptedLLM
) -> None:
    await configure(admin_client)
    await app.state.documents.upload(
        "guia.md", BytesReader(MARKDOWN.encode()), "admin", chatbot_id=DEFAULT_CHATBOT_ID
    )
    await app.state.tasks.drain()
    llm.chunks = ["Tienes 23 días de vacaciones [1]."]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as browser:
        assert (await browser.post("/api/v1/auth/anonymous")).status_code == 200
        response = await browser.post(
            "/api/v1/chat", json={"message": "¿Cuántos días de vacaciones tengo al año?"}
        )
    [source] = next(data["sources"] for kind, data in parse_sse(response.text) if kind == "sources")
    assert "file_url" not in source


async def test_the_chatbot_itself_can_use_the_widget_for_the_admin_preview(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await configure(admin_client)
    transport = ASGITransport(app=app)
    same_origin = {"Sec-Fetch-Site": "same-origin"}
    async with AsyncClient(transport=transport, base_url="http://test", headers=same_origin) as own:
        assert (await own.get("/api/v1/widget/config")).status_code == 200
        token = await new_token(own)
        await ask(own, token, "Hola")
    # El token del propio chatbot no vale desde otra web (ni al revés).
    async with AsyncClient(
        transport=transport, base_url="http://test", headers={"Origin": ORIGIN}
    ) as host:
        response = await host.post(
            "/api/v1/widget/chat",
            json={"message": "Hola"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401
    # Sigue haciendo falta que el widget esté disponible.
    await configure(admin_client, enabled=False)
    async with AsyncClient(transport=transport, base_url="http://test", headers=same_origin) as own:
        assert (await own.get("/api/v1/widget/config")).status_code == 403
