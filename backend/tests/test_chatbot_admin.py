"""Administración de los chatbots (#130)."""

import csv
import io
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import AuditAlert, AuditRun, Category, Chatbot, QuestionLog, SystemPromptVersion
from app.services import chatbots as chatbots_service
from app.services.chatbots import ChatbotConflictError, create_chatbot
from tests.conftest import parse_sse, set_config

API = "/api/v1"
URL = f"{API}/admin/chatbots"
GROUP = "cn=rrhh,dc=ejemplo,dc=org"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    response = await client.post(
        f"{API}/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert response.status_code == 200
    return client


async def create(admin: AsyncClient, slug: str = "rrhh", **extra: Any) -> dict[str, Any]:
    response = await admin.post(URL, json={"slug": slug, "title": f"Título {slug}", **extra})
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def ask(client: AsyncClient, slug: str, message: str = "hola") -> str:
    response = await client.post(f"{API}/chat", json={"message": message, "chatbot": slug})
    assert response.status_code == 200, response.text
    conversation: str = dict(parse_sse(response.text))["conversation"]["id"]
    return conversation


# --- Alta, cambios y borrado ---


async def test_requires_admin(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401
    assert (await client.post(URL, json={"slug": "a", "title": "A"})).status_code == 401
    assert (await client.patch(f"{URL}/general", json={})).status_code == 401
    assert (await client.delete(f"{URL}/general")).status_code == 401
    # Sin sesión no se sabe si un chatbot existe.
    for path in ("prompt", "documents", "widget", "dashboard/summary", "audit/log"):
        response = await client.get(f"{API}/admin/{path}?chatbot=no-existe")
        assert response.status_code == 401, path


async def test_create_list_and_change(admin: AsyncClient) -> None:
    created = await create(admin, description="  Permisos  ", ldap_group_dn=f" {GROUP} ")
    assert created == {
        "id": created["id"],
        "slug": "rrhh",
        "title": "Título rrhh",
        "description": "Permisos",
        "enabled": True,
        "is_default": False,
        "anonymous_allowed": False,
        "ldap_group_dn": GROUP,
        "documents": 0,
        "conversations": 0,
        "overrides": {},
    }
    changed = await admin.patch(
        f"{URL}/rrhh",
        json={"title": " Recursos  humanos ", "enabled": False, "ldap_group_dn": None},
    )
    assert changed.status_code == 200
    assert changed.json()["title"] == "Recursos humanos"
    assert (changed.json()["enabled"], changed.json()["ldap_group_dn"]) == (False, None)
    assert changed.json()["description"] == "Permisos"  # sin indicar, no cambia

    listed = (await admin.get(URL)).json()
    assert [(c["slug"], c["is_default"]) for c in listed] == [("general", True), ("rrhh", False)]
    assert (await admin.patch(f"{URL}/no-existe", json={})).status_code == 404


@pytest.mark.parametrize(
    "slug", ["Mayúsculas", "con espacio", "ñ", "-a", "a-", "a--b", "a/b", "a" * 51, "../x"]
)
async def test_invalid_slugs(admin: AsyncClient, slug: str) -> None:
    response = await admin.post(URL, json={"slug": slug, "title": "T"})
    assert response.status_code == 422
    assert "identificador" in response.json()["detail"]


async def test_invalid_data(admin: AsyncClient) -> None:
    await create(admin)
    repeated = await admin.post(URL, json={"slug": "rrhh", "title": "Otro"})
    assert repeated.status_code == 409
    for title in ("   ", "a" * 101):
        assert (await admin.post(URL, json={"slug": "x", "title": title})).status_code == 422
        assert (await admin.patch(f"{URL}/rrhh", json={"title": title})).status_code == 422
    assert (await admin.patch(f"{URL}/rrhh", json={"title": None})).status_code == 422


async def test_simultaneous_creation_is_a_conflict(
    app: FastAPI, admin: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await create(admin)

    async def not_yet(*_: Any) -> None:
        return None

    monkeypatch.setattr(chatbots_service, "find_chatbot", not_yet)
    async with app.state.sessionmaker() as session:
        with pytest.raises(ChatbotConflictError):
            await create_chatbot(session, "rrhh", "T", "", None, "admin")


async def test_delete_only_if_empty(app: FastAPI, admin: AsyncClient) -> None:
    await create(admin)
    assert (await admin.delete(f"{URL}/general")).status_code == 409
    query = "?chatbot=rrhh"
    [uploaded] = (
        await admin.post(
            f"{API}/admin/documents{query}", files=[("files", ("a.md", b"# A\n\ntexto"))]
        )
    ).json()
    await app.state.tasks.drain()
    assert (await admin.delete(f"{URL}/rrhh")).status_code == 409
    await admin.delete(f"{API}/admin/documents/{uploaded['document']['id']}")
    conversation = await ask(admin, "rrhh")
    [_, usage] = (await admin.get(URL)).json()
    assert (usage["documents"], usage["conversations"]) == (0, 1)
    assert (await admin.delete(f"{URL}/rrhh")).status_code == 409
    await admin.delete(f"{API}/conversations/{conversation}")

    await admin.post(f"{API}/admin/categories{query}", json={"name": "C"})
    await admin.put(f"{API}/admin/prompt{query}", json={"content": "P"})
    assert (await admin.delete(f"{URL}/rrhh")).status_code == 204

    async with app.state.sessionmaker() as session:
        assert len((await session.scalars(select(Chatbot))).all()) == 1
        assert (await session.scalars(select(Category))).all() == []
        assert (await session.scalars(select(SystemPromptVersion))).all() == []
        # El registro se conserva, con el título que tenía.
        [logged] = (await session.scalars(select(QuestionLog))).all()
    assert (logged.chatbot_id, logged.chatbot_title) == (None, "Título rrhh")


async def test_an_unreachable_index_does_not_prevent_deleting(
    app: FastAPI, admin: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await create(admin)

    async def fail() -> None:
        raise ConnectionError("índice caído")

    monkeypatch.setattr(app.state.vector_store.for_chatbot(created["id"]), "reset", fail)
    assert (await admin.delete(f"{URL}/rrhh")).status_code == 204


async def test_group_and_anonymous_access_are_exclusive(app: FastAPI, admin: AsyncClient) -> None:
    await create(admin, ldap_group_dn=GROUP)
    await create(admin, "abierto")
    await set_config(app, "users", auth_mode="ldap")
    access = f"{API}/admin/access"
    allow = {"anonymous_allowed": True}
    response = await admin.put(f"{access}?chatbot=rrhh", json=allow)
    assert response.status_code == 422
    assert "grupo" in response.json()["detail"]
    assert (await admin.put(f"{access}?chatbot=abierto", json=allow)).status_code == 200
    response = await admin.patch(f"{URL}/abierto", json={"ldap_group_dn": GROUP})
    assert response.status_code == 422
    # No se ha guardado nada.
    by_slug = {c["slug"]: c for c in (await admin.get(URL)).json()}
    assert by_slug["abierto"]["ldap_group_dn"] is None
    assert by_slug["rrhh"]["anonymous_allowed"] is False
    assert (await admin.get(f"{access}?chatbot=abierto")).json()["anonymous_allowed"] is True


# --- Configuración de cada chatbot ---


async def test_every_section_belongs_to_its_chatbot(app: FastAPI, admin: AsyncClient) -> None:
    await create(admin)
    q = "?chatbot=rrhh"
    base = f"{API}/admin"
    await admin.put(f"{base}/prompt{q}", json={"content": "Prompt de RRHH"})
    await admin.put(f"{base}/chat-config{q}", json={"welcome_message": "Hola RRHH"})
    await admin.put(
        f"{base}/widget{q}", json={"enabled": True, "allowed_origins": ["https://rrhh.es"]}
    )
    await admin.post(f"{base}/categories{q}", json={"name": "Permisos"})
    await admin.post(f"{base}/documents{q}", files=[("files", ("a.md", b"# A\n\ntexto"))])
    await app.state.tasks.drain()

    async def get(path: str, query: str) -> Any:
        response = await admin.get(f"{base}/{path}{query}")
        assert response.status_code == 200, response.text
        return response.json()

    assert (await get("prompt", q))["content"] == "Prompt de RRHH"
    assert (await get("chat-config", q))["welcome_message"] == "Hola RRHH"
    assert (await get("widget", q))["allowed_origins"] == ["https://rrhh.es"]
    assert [c["name"] for c in await get("categories", q)] == ["Permisos"]
    assert [d["filename"] for d in await get("documents", q)] == ["a.md"]
    assert (await get("documents/stats", q))["documents"] == 1
    [version] = await get("prompt/versions", q)
    for query in ("", "?chatbot=general"):
        assert (await get("prompt", query))["is_default"] is True
        assert (await get("chat-config", query))["welcome_message"] is None
        assert (await get("widget", query))["allowed_origins"] == []
        assert await get("categories", query) == []
        assert await get("documents", query) == []
        # Una versión de otro chatbot no se puede restaurar.
        restore = f"{base}/prompt/versions/{version['id']}/restore{query}"
        assert (await admin.post(restore)).status_code == 404
    assert (await get("documents/stats", "?chatbot=general"))["documents"] == 0
    for query, scheduled in (("", 0), (q, 1), ("?all_chatbots=true", 1)):
        response = await admin.post(f"{base}/documents/reindex{query}")
        assert response.json() == {"scheduled": scheduled}
        await app.state.tasks.drain()


async def test_unknown_chatbots(admin: AsyncClient) -> None:
    for path in (
        "prompt",
        "prompt/versions",
        "chat-config",
        "access",
        "widget",
        "categories",
        "documents",
        "documents/stats",
        "dashboard/summary",
        "dashboard/questions",
        "audit/alerts",
        "audit/log",
    ):
        response = await admin.get(f"{API}/admin/{path}?chatbot=no-existe")
        assert response.status_code == 404, path


# --- Cuadro de mando y auditoría ---


async def test_dashboard_by_chatbot(admin: AsyncClient) -> None:
    await create(admin)
    await ask(admin, "general", "Una")
    await ask(admin, "rrhh", "Otra")
    base = f"{API}/admin/dashboard"
    for query, expected in (("", {"Una", "Otra"}), ("?chatbot=rrhh", {"Otra"})):
        assert (await admin.get(f"{base}/summary{query}")).json()["questions"] == len(expected)
        page = (await admin.get(f"{base}/questions{query}")).json()
        assert {q["question"] for q in page["items"]} == expected
        assert page["total"] == len(expected)
        content = (await admin.get(f"{base}/questions.csv{query}")).text
        rows = list(csv.DictReader(io.StringIO(content)))
        assert {r["Pregunta"] for r in rows} == expected
        assert (await admin.get(f"{base}/questions.xlsx{query}")).status_code == 200
    assert page["items"][0]["chatbot"] == "Título rrhh"
    assert rows[0]["Chatbot"] == "Título rrhh"

    # El registro conserva el título que tenía.
    await admin.patch(f"{URL}/rrhh", json={"title": "Nuevo"})
    page = (await admin.get(f"{base}/questions?chatbot=rrhh")).json()
    assert page["items"][0]["chatbot"] == "Título rrhh"


async def test_audit_by_chatbot(app: FastAPI, admin: AsyncClient) -> None:
    await create(admin)
    await ask(admin, "general", "Una")
    await ask(admin, "rrhh", "Otra")
    async with app.state.sessionmaker() as session:
        run = AuditRun(trigger="manual", started_at=datetime.now(UTC))
        session.add(run)
        await session.flush()
        for logged in await session.scalars(select(QuestionLog)):
            session.add(
                AuditAlert(
                    run_id=run.id,
                    question_log_id=logged.id,
                    category="malicious_user",
                    severity="low",
                    source="rule",
                    reason="x",
                )
            )
        await session.commit()
    base = f"{API}/admin/audit"
    for query, expected in (("", {"Una", "Otra"}), ("?chatbot=rrhh", {"Otra"})):
        log = (await admin.get(f"{base}/log{query}")).json()
        assert {e["question"] for e in log["items"]} == expected
        alerts = (await admin.get(f"{base}/alerts{query}")).json()
        assert {a["entry"]["question"] for a in alerts["items"]} == expected
        assert alerts["total"] == len(expected)
        content = (await admin.get(f"{base}/log.csv{query}")).text
        rows = list(csv.DictReader(io.StringIO(content)))
        assert {r["Pregunta"] for r in rows} == expected
        assert (await admin.get(f"{base}/log.xlsx{query}")).status_code == 200
    assert log["items"][0]["chatbot"] == "Título rrhh"
    assert rows[0]["Chatbot"] == "Título rrhh"
    assert (await admin.get(f"{base}/chatbots")).json() == [
        {"slug": "general", "title": "Chatbot RAG"},
        {"slug": "rrhh", "title": "Título rrhh"},
    ]


async def test_auditors_list_the_chatbots_for_the_filter(app: FastAPI) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as visitor:
        assert (await visitor.get(f"{API}/admin/audit/chatbots")).status_code == 401
