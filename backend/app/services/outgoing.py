"""Prueba de una conexión saliente con la configuración de *Conexiones salientes* (#161).

Hace una petición GET a la dirección (sin leer el cuerpo ni seguir redirecciones) con los
certificados y el proxy del formulario, y explica el resultado: si la conexión pasa por el
proxy, con qué servidor y, si falla el certificado, de quién es y quién lo emite (#126).
"""

from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.core.runtime_config import TlsConfig
from app.core.tls import certificate_error, client_options, proxy_for, server_of

# Tiempo máximo de la prueba (la de toda la prueba de conexión es mayor).
PROBE_TIMEOUT_SECONDS = 20.0


@dataclass(frozen=True, slots=True)
class ProbeResult:
    ok: bool
    detail: str


def _route(url: str, tls: TlsConfig) -> str:
    server = server_of(url)
    proxy = proxy_for(server, tls.proxy) if server else None
    return f"a través del proxy {proxy}" if proxy else "directamente, sin proxy"


async def probe(url: str, tls: TlsConfig) -> ProbeResult:
    """Conecta con `url` con la configuración `tls` y dice cómo ha ido."""
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ProbeResult(False, "Escribe una dirección http:// o https:// completa.")
    route = _route(url, tls)
    try:
        async with (
            httpx.AsyncClient(
                timeout=PROBE_TIMEOUT_SECONDS,
                follow_redirects=False,
                **client_options(httpx, tls.ca_certs, tls.strict_x509, tls.proxy),
            ) as client,
            client.stream("GET", url) as response,
        ):
            status = response.status_code
    except httpx.HTTPError as exc:
        certificate = await certificate_error(exc, tls.strict_x509, url=url, proxy=tls.proxy)
        if certificate:
            return ProbeResult(False, certificate)
        return ProbeResult(
            False, f"No se pudo conectar ({route}): {str(exc) or type(exc).__name__}"
        )
    server = server_of(url)
    secure = " con un certificado válido" if parts.scheme == "https" else ""
    return ProbeResult(
        True, f"Conectado con {server}{secure} {route}: el servidor responde {status}."
    )
