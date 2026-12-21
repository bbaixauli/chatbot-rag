"""Contraseña local, duración de la sesión, zona horaria y nivel de log desde la
administración (#164)."""

import io
import logging
from argparse import Namespace

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError

from app import admin_password
from app.core.config import Settings
from app.core.runtime_config import GeneralConfig
from app.services.admin_account import check_password, hash_password, password_problem

CONFIG = "/api/v1/admin/config"
SESSION = "/api/v1/admin/session"
PASSWORD_URL = "/api/v1/admin/password"  # noqa: S105 (una ruta)
ENV_PASSWORD = "secreto"  # noqa: S105 (la de las pruebas)
NEW = "una-contraseña-nueva-larga"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr(ENV_PASSWORD)
    # Muchos inicios de sesión seguidos: sin límite de peticiones.
    settings.rate_limit_login_per_minute = 0
    return settings


async def login(client: AsyncClient, password: str = ENV_PASSWORD) -> int:
    response = await client.post(SESSION, json={"username": "admin", "password": password})
    return response.status_code


# --- General ------------------------------------------------------------------------------


def test_general_configuration_is_validated() -> None:
    config = GeneralConfig.model_validate({"timezone": " Atlantic/Canary ", "log_level": "debug"})
    assert (config.timezone, config.log_level, str(config.zone)) == (
        "Atlantic/Canary",
        "DEBUG",
        "Atlantic/Canary",
    )
    with pytest.raises(ValidationError, match="No es una zona horaria válida"):
        GeneralConfig(timezone="Marte/Olympus", log_level="INFO")
    with pytest.raises(ValidationError):
        GeneralConfig.model_validate({"timezone": "UTC", "log_level": "TRACE"})


async def test_log_level_and_timezone_apply_without_restarting(
    app: FastAPI, client: AsyncClient
) -> None:
    assert await login(client) == 200
    root = logging.getLogger()
    before = root.level
    try:
        saved = await client.put(
            f"{CONFIG}/general", json={"log_level": "DEBUG", "timezone": "America/Bogota"}
        )
        assert saved.status_code == 200, saved.text
        assert root.level == logging.DEBUG
        summary = (await client.get("/api/v1/admin/dashboard/summary")).json()
        assert summary["timezone"] == "America/Bogota"
        assert app.state.config.current.general.zone.key == "America/Bogota"
        invalid = await client.put(f"{CONFIG}/general", json={"timezone": "Nada/Nada"})
        assert invalid.status_code == 422
    finally:
        root.setLevel(before)


# --- Duración de la sesión ----------------------------------------------------------------


async def test_sessions_expire_after_the_configured_inactivity(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1_000_000.0]
    monkeypatch.setattr("app.core.auth.time.time", lambda: now[0])
    assert await login(client) == 200
    saved = await client.put(f"{CONFIG}/users", json={"session_max_age_seconds": 600})
    assert saved.status_code == 200, saved.text

    # Con actividad, la sesión sigue.
    now[0] += 500
    assert (await client.get(SESSION)).json()["authenticated"] is True
    now[0] += 500
    assert (await client.get(SESSION)).json()["authenticated"] is True
    # Sin actividad más de lo configurado, se cierra.
    now[0] += 601
    assert (await client.get(SESSION)).json()["authenticated"] is False
    assert (await client.get("/api/v1/admin/prompt")).status_code == 401


async def test_session_duration_limits(admin_client: AsyncClient) -> None:
    for seconds in (30, 31 * 24 * 3600):
        response = await admin_client.put(
            f"{CONFIG}/users", json={"session_max_age_seconds": seconds}
        )
        assert response.status_code == 422, seconds


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    assert await login(client) == 200
    return client


# --- Contraseña de la cuenta local --------------------------------------------------------


def test_password_hashes() -> None:
    stored = hash_password(NEW)
    assert stored.startswith("scrypt$16384$8$1$")
    assert NEW not in stored
    assert check_password(NEW, stored)
    assert not check_password("otra", stored)
    assert not check_password(NEW, "no-es-un-hash")
    assert hash_password(NEW) != stored  # sal distinta
    assert password_problem("corta") is not None
    assert password_problem(" con-espacio-al-principio") is not None
    assert password_problem("cambia-esta-contraseña") is not None
    assert password_problem(NEW) is None


async def test_change_the_local_password(app: FastAPI, client: AsyncClient) -> None:
    # Sin sesión de la cuenta local, no.
    denied = await client.put(
        PASSWORD_URL, json={"current_password": "secreto", "new_password": NEW}
    )
    assert denied.status_code == 403

    assert await login(client) == 200
    assert (await client.get(SESSION)).json()["is_local"] is True

    wrong = await client.put(PASSWORD_URL, json={"current_password": "mal", "new_password": NEW})
    assert (wrong.status_code, wrong.json()["detail"]) == (
        403,
        "La contraseña actual no es correcta",
    )
    short = await client.put(
        PASSWORD_URL, json={"current_password": "secreto", "new_password": "x"}
    )
    assert short.status_code == 422
    assert "al menos 12 caracteres" in short.json()["detail"]

    changed = await client.put(
        PASSWORD_URL, json={"current_password": "secreto", "new_password": NEW}
    )
    assert changed.status_code == 204
    # La sesión abierta sigue; la contraseña del .env ya no vale.
    assert (await client.get(SESSION)).json()["authenticated"] is True
    await client.delete(SESSION)
    assert await login(client) == 401
    assert await login(client, NEW) == 200
    same = await client.put(PASSWORD_URL, json={"current_password": NEW, "new_password": NEW})
    assert same.status_code == 422


async def test_reset_command(app: FastAPI, client: AsyncClient, settings: Settings) -> None:
    out = io.StringIO()
    args = Namespace(env=False, entrada=True)
    assert await admin_password.run(args, settings, io.StringIO(f"{NEW}\n"), out) == 0
    assert "Contraseña de «admin» cambiada" in out.getvalue()
    assert await login(client) == 401
    assert await login(client, NEW) == 200

    # Una contraseña que no vale no se guarda.
    assert await admin_password.run(args, settings, io.StringIO("corta\n"), io.StringIO()) == 1

    # Vuelta a la del .env.
    out = io.StringIO()
    assert (
        await admin_password.run(Namespace(env=True, entrada=False), settings, io.StringIO(), out)
        == 0
    )
    assert "Se vuelve a usar la contraseña de CHATBOT_ADMIN_PASSWORD" in out.getvalue()
    await client.delete(SESSION)
    assert await login(client) == 200

    settings.admin_password = None
    assert await admin_password.run(args, settings, io.StringIO(f"{NEW}\n"), io.StringIO()) == 2
