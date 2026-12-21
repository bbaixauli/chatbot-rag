"""Proxy de salida configurable en la administración (#161).

Con el servidor HTTPS de `tls_server.py` y su proxy CONNECT, que registra los destinos.
"""

from collections.abc import Iterator

import httpx
import httpx2
import pytest
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.runtime_config import RuntimeConfig, TlsConfig, WebConfig
from app.core.tls import (
    OutgoingProxy,
    Server,
    client_options,
    no_proxy_entries,
    proxy_for,
)
from app.services.llm import ChatMessage, LLMError, OpenAICompatibleClient
from app.services.web import WebError, WebFetcher
from tests.tls_server import Proxy, TlsServer, connect_proxy, tls_server

WEB = WebConfig(
    timeout_seconds=10,
    allowed_domains=None,
    refresh_enabled=True,
    refresh_interval_hours=24,
    not_found_limit=3,
)
PROXY_VARIABLES = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY")


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TlsServer]:
    with tls_server(tmp_path_factory.mktemp("tls")) as running:
        yield running


@pytest.fixture
def proxy() -> Iterator[Proxy]:
    with connect_proxy() as running:
        yield running


@pytest.fixture(autouse=True)
def no_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


def tls(server: TlsServer, **proxy: object) -> TlsConfig:
    return TlsConfig.model_validate({"ca_certs": server.ca_pem, "strict_x509": False, **proxy})


def target(server: TlsServer) -> str:
    return server.url.removeprefix("https://")


async def fetch(server: TlsServer, config: TlsConfig) -> str:
    download = await WebFetcher().fetch(f"{server.url}/normas", WEB, 1024 * 1024, tls=config)
    return download.body.decode()


# --- Configuración ------------------------------------------------------------------------


def test_proxy_configuration_is_validated() -> None:
    base = {"strict_x509": True}
    assert TlsConfig.model_validate(base).proxy == OutgoingProxy()
    with pytest.raises(ValidationError, match="Indica la dirección del proxy"):
        TlsConfig.model_validate({**base, "proxy_mode": "manual"})
    with pytest.raises(ValidationError, match="http:// o https://"):
        TlsConfig.model_validate({**base, "proxy_mode": "manual", "proxy_url": "socks5://p:1080"})
    with pytest.raises(ValidationError, match="usuario y la contraseña del proxy en sus campos"):
        TlsConfig.model_validate(
            {**base, "proxy_mode": "manual", "proxy_url": "http://u:c@proxy:3128"}
        )

    config = TlsConfig.model_validate(
        {
            **base,
            "proxy_mode": "manual",
            "proxy_url": " http://proxy.ejemplo.org:3128 ",
            "proxy_username": "usuario@ejemplo",
            "proxy_password": "c:l@ve",
            "no_proxy": (
                "Intranet.ejemplo.org; .vllm.local\nhttps://sso.ejemplo.org:443/x, , *.otra.org"
            ),
        }
    )
    assert config.no_proxy == "intranet.ejemplo.org, vllm.local, sso.ejemplo.org, otra.org"
    # Las credenciales van en la dirección (codificadas), pero no se muestran.
    assert config.proxy.url == "http://usuario%40ejemplo:c%3Al%40ve@proxy.ejemplo.org:3128"
    assert proxy_for(Server("https", "docs.ejemplo.org", 443), config.proxy) == (
        "http://proxy.ejemplo.org:3128"
    )
    assert proxy_for(Server("https", "a.vllm.local", 443), config.proxy) is None


def test_no_proxy_entries() -> None:
    assert no_proxy_entries("") == []
    assert no_proxy_entries("*") == ["*"]
    assert no_proxy_entries("a.org, A.org, [::1]") == ["a.org", "[::1]"]


def test_client_options(server: TlsServer) -> None:
    environment = client_options(httpx, None, True)
    assert set(environment) == {"verify"}
    none = client_options(httpx, None, True, OutgoingProxy("none"))
    assert none["trust_env"] is False
    assert "mounts" not in none

    manual = client_options(
        httpx, None, True, OutgoingProxy("manual", "http://proxy:3128", "ejemplo.org")
    )
    assert manual["trust_env"] is False
    assert set(manual["mounts"]) == {"all://", "all://ejemplo.org", "all://*.ejemplo.org"}
    # Todos excluidos: directo.
    everything = client_options(httpx, None, True, OutgoingProxy("manual", "http://p:1", "*"))
    assert "mounts" not in everything
    # Con un transporte propio (tests), sin montajes.
    mock = httpx.MockTransport(lambda request: httpx.Response(200))
    assert "mounts" not in client_options(
        httpx, None, True, OutgoingProxy("manual", "http://p:1"), transport=mock
    )
    # También para la copia de httpx del SDK de OpenAI.
    assert (
        "all://"
        in client_options(httpx2, None, True, OutgoingProxy("manual", "http://p:1"))["mounts"]
    )


# --- Conexiones ---------------------------------------------------------------------------


async def test_web_downloads_use_the_configured_proxy(server: TlsServer, proxy: Proxy) -> None:
    config = tls(server, proxy_mode="manual", proxy_url=proxy.url, proxy_username="u")

    assert "Normas de la intranet" in await fetch(server, config)
    assert proxy.targets == [target(server)]

    # Excluido: directo.
    excluded = tls(server, proxy_mode="manual", proxy_url=proxy.url, no_proxy="localhost")
    assert "Normas de la intranet" in await fetch(server, excluded)
    assert proxy.targets == [target(server)]


async def test_no_proxy_ignores_the_environment(
    server: TlsServer, proxy: Proxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", proxy.url)
    # Del entorno (como hasta ahora): pasa por él.
    assert "Normas" in await fetch(server, tls(server))
    assert proxy.targets == [target(server)]
    # Sin proxy: directo, aunque el entorno lo indique.
    assert "Normas" in await fetch(server, tls(server, proxy_mode="none"))
    assert proxy.targets == [target(server)]


async def test_certificate_errors_name_the_configured_proxy(
    server: TlsServer, proxy: Proxy
) -> None:
    untrusted = TlsConfig.model_validate(
        {
            "strict_x509": True,
            "proxy_mode": "manual",
            "proxy_url": proxy.url,
            "proxy_username": "usuario",
            "proxy_password": "clave",
        }
    )
    with pytest.raises(WebError) as error:
        await fetch(server, untrusted)
    message = str(error.value)
    assert f"La conexión pasa por el proxy {proxy.url}" in message
    assert "clave" not in message
    assert "Lo emite «CN=CA corporativa de prueba»" in message
    assert "excluye localhost del proxy" in message

    # El modelo de lenguaje, igual.
    llm = RuntimeConfig.from_settings(Settings(llm_base_url=f"{server.url}/v1")).llm
    client = OpenAICompatibleClient(llm, tls=untrusted)
    with pytest.raises(LLMError) as llm_error:
        async for _ in client.stream_chat([ChatMessage(role="user", content="Hola")]):
            pass
    assert f"La conexión pasa por el proxy {proxy.url}" in str(llm_error.value)
    assert target(server) in proxy.targets


# --- Probar una dirección -----------------------------------------------------------------


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


async def test_probe_an_address(server: TlsServer, proxy: Proxy, client: AsyncClient) -> None:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200

    async def check(**values: object) -> dict[str, object]:
        response = await client.post("/api/v1/admin/config/tls/test", json=values)
        assert response.status_code == 200, response.text
        result: dict[str, object] = response.json()
        return result

    url = f"{server.url}/normas"
    # Con lo guardado (sin la CA): falla el certificado y se explica.
    untrusted = await check(test_url=url)
    assert untrusted["ok"] is False
    assert "no es de una CA de confianza" in str(untrusted["detail"])

    # Con los valores del formulario (CA y proxy), antes de guardarlos.
    via_proxy = await check(
        test_url=url,
        ca_certs=server.ca_pem,
        strict_x509=False,
        proxy_mode="manual",
        proxy_url=proxy.url,
    )
    assert via_proxy == {
        "ok": True,
        "detail": f"Conectado con {target(server)} con un certificado válido a través del "
        f"proxy {proxy.url}: el servidor responde 200.",
    }
    assert proxy.targets == [target(server)]

    direct = await check(
        test_url=url,
        ca_certs=server.ca_pem,
        strict_x509=False,
        proxy_mode="manual",
        proxy_url=proxy.url,
        no_proxy="localhost",
    )
    assert "directamente, sin proxy" in str(direct["detail"])

    assert (await check(test_url="intranet")) == {
        "ok": False,
        "detail": "Escribe una dirección http:// o https:// completa.",
    }
    assert (await check()) == {"ok": False, "detail": "Escribe la dirección que quieres probar."}
    closed = await check(test_url="https://127.0.0.1:9/", proxy_mode="none")
    assert closed["ok"] is False
    assert str(closed["detail"]).startswith("No se pudo conectar (directamente, sin proxy)")
    # Probar no guarda.
    saved = (await client.get("/api/v1/admin/config")).json()["groups"]["tls"]["values"]
    assert saved["proxy_mode"] == "environment"
