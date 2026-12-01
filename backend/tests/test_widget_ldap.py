"""Widget (#31) con LDAP: depende del acceso anónimo de #30."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api import auth
from app.core.config import Settings
from app.db.models import QuestionLog
from tests.ldap_fixtures import PASSWORDS, ldap_settings, mock_authenticator
from tests.test_widget import ACCESS, ORIGIN, WIDGET, ask, new_token


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return ldap_settings(settings)


@pytest.fixture(autouse=True)
def directory(app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    app.state.ldap = mock_authenticator(settings)
    monkeypatch.setattr(auth, "FAILED_LOGIN_DELAY_SECONDS", 0)


async def test_the_widget_follows_the_anonymous_access_setting(app: FastAPI) -> None:
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin_client,
        AsyncClient(
            transport=transport, base_url="http://test", headers={"Origin": ORIGIN}
        ) as host,
    ):
        login = await admin_client.post(
            "/api/v1/auth/session", json={"username": "ana", "password": PASSWORDS["ana"]}
        )
        assert login.json()["user"]["is_admin"] is True
        response = await admin_client.put(
            WIDGET, json={"enabled": True, "allowed_origins": [ORIGIN]}
        )
        assert response.json()["unavailable_reason"] == "El acceso anónimo no está permitido"
        assert (await host.post("/api/v1/widget/session")).status_code == 403

        await admin_client.put(ACCESS, json={"anonymous_allowed": True})
        token = await new_token(host)
        await ask(host, token, "Hola")
        # El token no da acceso al chat normal ni a las conversaciones (van por cookie).
        response = await host.get(
            "/api/v1/conversations", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 401

    async with app.state.sessionmaker() as session:
        [record] = (await session.scalars(select(QuestionLog))).all()
    assert record.access_kind == "widget"
