"""Pruebas que faltaban en la configuración (#162): correo de la auditoría, dirección web y
límite de subida del proxy."""

from email.message import EmailMessage
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.body_size import exceeds_proxy_limit, parse_body_size, proxy_limit_warning
from app.core.config import Settings
from app.core.runtime_config import AuditConfig
from app.services.web import WebFetcher
from tests.factories import make_pdf
from tests.web_server import Server

CONFIG = "/api/v1/admin/config"
PAGE = (
    "<html><head><title>Normas de la intranet</title></head><body><main>"
    "<h1>Normas</h1><p>Las normas internas se publican en la intranet.</p></main></body></html>"
)
SMTP = {
    "notify_enabled": True,
    "notify_to": "auditoria@ejemplo.org, seguridad@ejemplo.org",
    "smtp_host": "smtp.ejemplo.org",
    "smtp_from": "chatbot@ejemplo.org",
}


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


# --- Límite del proxy ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("60m", 60 * 1024**2),
        ("1G", 1024**3),
        ("512k", 512 * 1024),
        ("1048576", 1048576),
        (" 60m ", 60 * 1024**2),
        ("0", None),
        ("", None),
        (None, None),
        ("60 megas", None),
    ],
)
def test_parse_body_size(value: str | None, expected: int | None) -> None:
    assert parse_body_size(value) == expected


def test_proxy_limit() -> None:
    assert not exceeds_proxy_limit(50, parse_body_size("60m"))
    # Justo el mismo tamaño no cabe: la petición lleva además las cabeceras del formulario.
    assert exceeds_proxy_limit(60, parse_body_size("60m"))
    assert not exceeds_proxy_limit(500, None)
    assert proxy_limit_warning(50, "60m") is None
    warning = proxy_limit_warning(100, "60m")
    assert warning is not None
    assert "(100 MB) supera el límite del proxy (CHATBOT_MAX_BODY_SIZE=60m)" in warning


async def test_saving_a_larger_upload_size_warns(
    app: FastAPI, admin: AsyncClient, settings: Settings
) -> None:
    settings.max_body_size = "60m"
    within = await admin.put(f"{CONFIG}/indexing", json={"upload_max_mb": 50})
    assert within.json()["warnings"] == []

    larger = await admin.put(f"{CONFIG}/indexing", json={"upload_max_mb": 100})
    assert larger.status_code == 200
    [warning] = larger.json()["warnings"]
    assert "supera el límite del proxy" in warning
    # Se guarda igualmente (el límite puede cambiar en el despliegue).
    assert larger.json()["config"]["values"]["upload_max_mb"] == 100

    status = (await admin.get("/api/v1/admin/status")).json()
    assert status["storage"]["upload_max_mb"] == 100
    assert status["storage"]["proxy_limit_bytes"] == 60 * 1024**2
    assert status["storage"]["upload_exceeds_proxy"] is True
    assert status["ok"] is False


async def test_without_a_known_limit_there_is_no_warning(
    app: FastAPI, admin: AsyncClient, settings: Settings
) -> None:
    settings.max_body_size = None
    response = await admin.put(f"{CONFIG}/indexing", json={"upload_max_mb": 900})
    assert response.json()["warnings"] == []
    status = (await admin.get("/api/v1/admin/status")).json()
    assert status["storage"]["proxy_limit_bytes"] is None
    assert status["storage"]["upload_exceeds_proxy"] is False


# --- Correo de la auditoría ---------------------------------------------------------------


async def test_test_email_uses_the_form_values(app: FastAPI, admin: AsyncClient) -> None:
    sent: list[tuple[AuditConfig, EmailMessage]] = []
    app.state.audit.mailer = lambda config, message: sent.append((config, message))

    # Sin servidor ni destinatarios (con los avisos activados, ya lo rechaza la validación).
    missing = (await admin.post(f"{CONFIG}/audit/test", json={})).json()
    assert missing == {
        "ok": False,
        "detail": "Indica el servidor SMTP, el remitente y los destinatarios para probarlo.",
    }

    ok = (await admin.post(f"{CONFIG}/audit/test", json=SMTP)).json()
    assert ok == {
        "ok": True,
        "detail": "Correo de prueba enviado a auditoria@ejemplo.org, seguridad@ejemplo.org.",
    }
    [(config, message)] = sent
    assert config.smtp_host == "smtp.ejemplo.org"
    assert message["To"] == "auditoria@ejemplo.org, seguridad@ejemplo.org"
    assert "enviado por admin" in message.get_content()
    # Probar no guarda.
    saved = (await admin.get(CONFIG)).json()["groups"]["audit"]["values"]
    assert saved["smtp_host"] == ""


async def test_test_email_failure(app: FastAPI, admin: AsyncClient) -> None:
    def refuse(config: AuditConfig, message: EmailMessage) -> None:
        raise ConnectionRefusedError("conexión rechazada")

    app.state.audit.mailer = refuse
    failed = (await admin.post(f"{CONFIG}/audit/test", json=SMTP)).json()
    assert failed == {"ok": False, "detail": "No se pudo enviar el correo: conexión rechazada"}


# --- Dirección web ------------------------------------------------------------------------


@pytest.fixture
def server(app: FastAPI) -> Server:
    server = Server()
    app.state.documents.fetcher = WebFetcher(httpx.MockTransport(server.handle))
    return server


async def test_web_address_check(
    app: FastAPI, admin: AsyncClient, server: Server, tmp_path: Path
) -> None:
    server.page("https://intranet.ejemplo.org/normas", PAGE, "text/html")
    pdf = make_pdf(tmp_path / "a.pdf", ["Texto del manual"], title="Manual del empleado")
    server.page("https://intranet.ejemplo.org/manual", pdf.read_bytes(), "application/pdf")
    server.routes["https://intranet.ejemplo.org/antigua"] = lambda _: httpx.Response(
        301, headers={"location": "https://intranet.ejemplo.org/normas"}
    )
    server.page("https://intranet.ejemplo.org/cartel.png", b"\x89PNG", "image/png")

    async def check(url: str, **values: object) -> dict[str, object]:
        response = await admin.post(f"{CONFIG}/web/test", json={"test_url": url, **values})
        assert response.status_code == 200, response.text
        result: dict[str, object] = response.json()
        return result

    page = await check("https://intranet.ejemplo.org/normas")
    assert page["ok"] is True
    assert str(page["detail"]).startswith("Se puede añadir: página web «Normas de la intranet» (")
    assert "se guardaría como normas.html" in str(page["detail"])

    manual = await check("https://intranet.ejemplo.org/manual")
    assert "PDF «Manual del empleado»" in str(manual["detail"])

    moved = await check("https://intranet.ejemplo.org/antigua")
    assert "tras redirigir a https://intranet.ejemplo.org/normas" in str(moved["detail"])

    image = await check("https://intranet.ejemplo.org/cartel.png")
    assert "solo se puede indexar con el OCR activado" in str(image["detail"])

    # Con los dominios del formulario, antes de guardarlos.
    other = await check("https://intranet.ejemplo.org/normas", allowed_domains="otra.org")
    assert other == {
        "ok": False,
        "detail": "El dominio intranet.ejemplo.org no está entre los permitidos",
    }
    assert await check("") == {"ok": False, "detail": "Escribe la dirección que quieres probar."}
    missing = await check("https://intranet.ejemplo.org/no-existe")
    assert missing["ok"] is False
    # No se da de alta nada.
    assert (await admin.get("/api/v1/admin/documents")).json() == []
    assert not list(app.state.settings.staging_dir.glob(".subida-*"))
