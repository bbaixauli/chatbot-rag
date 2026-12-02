"""Conexiones HTTPS salientes (#89): CA de confianza propias y comprobación X.509 estricta.

Lo usan la descarga de documentos web, el modelo de lenguaje y los embeddings. httpx valida
con las CA públicas de `certifi`, no con el almacén del sistema, así que una CA corporativa
solo se tiene en cuenta si se añade aquí (instalarla en el contenedor no basta).

La comprobación estricta (`VERIFY_X509_STRICT`) exige que los certificados cumplan el RFC 5280
(p. ej. que tengan *Authority Key Identifier*). Python la activa por defecto desde la 3.13,
así que se fija siempre de forma explícita para no depender de la versión. Desactivarla no
desactiva la verificación: la cadena, la caducidad y el nombre se siguen comprobando.
"""

import asyncio
import base64
import functools
import ssl
import urllib.request
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

import certifi
import httpx
from cryptography import x509

PEM_BEGIN = "-----BEGIN CERTIFICATE-----"

# Motivos de OpenSSL que indican que el certificado no es de una CA de confianza.
_UNTRUSTED = (
    "unable to get local issuer certificate",
    "unable to get issuer certificate",
    "self-signed certificate",
    "self signed certificate",
    "unable to verify the first certificate",
)
_EXPIRED = ("certificate has expired", "certificate is not yet valid")
_NAME = ("hostname mismatch", "ip address mismatch")

WHERE = "Administración → Configuración → Certificados"
# Tiempo máximo para leer el certificado del servidor que falla (solo para el mensaje).
PROBE_TIMEOUT_SECONDS = 5.0
_DEFAULT_PORTS = {"https": 443, "http": 80}


def parse_certificates(pem: str) -> list[x509.Certificate]:
    """Certificados de un texto PEM (uno o varios). Lanza `ValueError` si no son válidos."""
    if PEM_BEGIN not in pem:
        raise ValueError(f"No hay ningún certificado en formato PEM ({PEM_BEGIN} …)")
    try:
        certificates = x509.load_pem_x509_certificates(pem.encode())
        # Lo que se usará al conectar: OpenSSL debe poder cargarlos también.
        ssl.create_default_context().load_verify_locations(cadata=pem)
    except (ValueError, ssl.SSLError) as exc:
        raise ValueError(f"Los certificados no son válidos: {exc}") from exc
    return certificates


@functools.lru_cache(maxsize=8)
def ssl_context(ca_certs: str | None, strict: bool) -> ssl.SSLContext:
    """Contexto con las CA públicas más las indicadas (se reutiliza: crearlo es costoso)."""
    context = ssl.create_default_context(cafile=certifi.where())
    if ca_certs:
        context.load_verify_locations(cadata=ca_certs)
    if strict:
        context.verify_flags |= ssl.VERIFY_X509_STRICT
    else:
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


def _verify_reason(exc: BaseException) -> str | None:
    """Motivo del fallo de verificación del certificado, si lo es (en `exc` o sus causas)."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return str(current.verify_message or current.reason or current)
        text = str(current)
        # httpx y openai envuelven el error de ssl y a veces solo conservan su texto.
        marker = "certificate verify failed: "
        if "CERTIFICATE_VERIFY_FAILED" in text and marker in text:
            return text.split(marker, 1)[1].split(" (_ssl", 1)[0].strip()
        current = current.__cause__ or current.__context__
    return None


@dataclass(frozen=True, slots=True)
class Server:
    """Servidor de una conexión saliente (#126)."""

    scheme: str
    host: str
    port: int

    def __str__(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


def server_of(url: str | httpx.URL) -> Server | None:
    """Servidor de una dirección (`None` si no tiene)."""
    try:
        parts = urlsplit(str(url))
        port = parts.port
    except ValueError:
        return None
    if not parts.hostname:
        return None
    scheme = parts.scheme.lower()
    return Server(scheme, parts.hostname.lower(), port or _DEFAULT_PORTS.get(scheme, 443))


def failed_server(exc: BaseException) -> Server | None:
    """Servidor de la petición que ha fallado, si `exc` (o una de sus causas) la conserva.

    httpx y openai guardan la petición en el error: en una descarga que sigue redirecciones,
    es la del salto que falla, no la dirección pedida."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        try:
            request = getattr(current, "request", None)
        except RuntimeError:  # httpx.RequestError sin petición asociada
            request = None
        if isinstance(request, httpx.Request):
            return server_of(request.url)
        current = current.__cause__ or current.__context__
    return None


def proxy_for(server: Server) -> str | None:
    """Proxy de salida por el que pasa la conexión según `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY`
    y `NO_PROXY` (como httpx), sin usuario ni contraseña."""
    proxies = urllib.request.getproxies_environment()
    proxy = proxies.get(server.scheme) or proxies.get("all")
    if not proxy or _no_proxy(server.host, proxies.get("no", "")):
        return None
    return _without_credentials(proxy)


def _no_proxy(host: str, no_proxy: str) -> bool:
    """Si `NO_PROXY` excluye el servidor: `*`, el propio nombre o un dominio superior
    (`ejemplo.org` o `.ejemplo.org`), como httpx."""
    for entry in no_proxy.split(","):
        entry = entry.strip().lower()
        if "://" in entry:
            entry = entry.split("://", 1)[1]
        entry = entry.strip("[]") if entry.startswith("[") else entry.rsplit(":", 1)[0]
        if entry == "*":
            return True
        domain = entry.lstrip("*").lstrip(".")
        if domain and (host == domain or host.endswith(f".{domain}")):
            return True
    return False


def _without_credentials(url: str) -> str:
    parts = urlsplit(url if "://" in url else f"http://{url}")
    netloc = parts.netloc.rsplit("@", 1)[-1]
    return f"{parts.scheme}://{netloc}"


async def certificate_issuer(server: Server, proxy: str | None = None) -> str | None:
    """Emisor del certificado que presenta el servidor (a través del proxy, si lo hay).

    Solo se completa el saludo TLS, sin verificar el certificado ni enviar ninguna petición:
    sirve para el mensaje de error, para comparar el emisor con las CA configuradas. `None`
    si no se puede obtener."""
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
            der = await _peer_certificate(server, proxy)
        return x509.load_der_x509_certificate(der).issuer.rfc4514_string() if der else None
    except (OSError, TimeoutError, ValueError, asyncio.IncompleteReadError, ssl.SSLError):
        return None


def _probe_context() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # Solo se lee el certificado (no se envía nada): no hace falta verificarlo.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


async def _peer_certificate(server: Server, proxy: str | None) -> bytes | None:
    context = _probe_context()
    if proxy is None:
        _, writer = await asyncio.open_connection(
            server.host, server.port, ssl=context, server_hostname=server.host
        )
    else:
        parts = urlsplit(proxy if "://" in proxy else f"http://{proxy}")
        if parts.scheme != "http" or not parts.hostname:
            return None  # Proxy HTTPS o SOCKS: no se intenta.
        reader, writer = await asyncio.open_connection(parts.hostname, parts.port or 80)
        target = str(server)
        request = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
        if parts.username is not None:
            user = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
            request += f"Proxy-Authorization: Basic {base64.b64encode(user.encode()).decode()}\r\n"
        writer.write(f"{request}\r\n".encode())
        await writer.drain()
        head = await reader.readuntil(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0].split()
        if len(status) < 2 or status[1] != b"200":
            writer.close()
            return None
        await writer.start_tls(context, server_hostname=server.host)
    try:
        ssl_object = writer.get_extra_info("ssl_object")
        return ssl_object.getpeercert(binary_form=True) if ssl_object else None
    finally:
        writer.close()


async def certificate_error(
    exc: BaseException,
    strict: bool,
    *,
    url: str | httpx.URL | None = None,
    requested: str | httpx.URL | None = None,
) -> str | None:
    """Como `describe_certificate_error`, con el servidor que falla, el emisor de su
    certificado y el proxy de salida, si lo hay (#126).

    El servidor es el de la petición que ha fallado o, si el error no la conserva, el de
    `url`. Si no coincide con el de `requested` (la dirección pedida), se indica que se ha
    llegado a él por una redirección."""
    if _verify_reason(exc) is None:
        return None
    server = failed_server(exc) or (server_of(url) if url is not None else None)
    proxy = issuer = None
    redirected_from = None
    if server is not None:
        proxy = proxy_for(server)
        issuer = await certificate_issuer(server, proxy)
        origin = server_of(requested) if requested is not None else None
        if origin is not None and origin != server:
            redirected_from = origin
    return describe_certificate_error(
        exc,
        strict,
        server=server,
        issuer=issuer,
        proxy=proxy,
        redirected_from=redirected_from,
    )


def describe_certificate_error(
    exc: BaseException,
    strict: bool,
    *,
    server: Server | None = None,
    issuer: str | None = None,
    proxy: str | None = None,
    redirected_from: Server | None = None,
) -> str | None:
    """Explicación del fallo si se debe al certificado del servidor; `None` si no."""
    reason = _verify_reason(exc)
    if reason is None:
        return None
    subject = "El certificado del servidor"
    if server is not None:
        subject += f" {server}"
        if redirected_from is not None:
            subject += f" (al que redirige {redirected_from})"
    details = ""
    if issuer:
        details += f" Lo emite «{issuer}»."
    if proxy and server is not None:
        details += (
            f" La conexión pasa por el proxy {proxy}: si inspecciona TLS, el certificado es el "
            f"del proxy; añade su CA o incluye {server.host} en NO_PROXY."
        )
    lower = reason.lower()
    if any(text in lower for text in _UNTRUSTED):
        return (
            f"{subject} no es de una CA de confianza ({reason}).{details} "
            f"Si es de una CA propia, añádela en {WHERE}."
        )
    if any(text in lower for text in _EXPIRED):
        return f"{subject} no está en vigor ({reason}).{details}"
    if any(text in lower for text in _NAME):
        return f"{subject} no corresponde a su dirección ({reason}).{details}"
    if strict:
        return (
            f"{subject} no supera la comprobación X.509 estricta ({reason}).{details} "
            f"Si es de una CA propia, se puede desactivar en {WHERE}."
        )
    return f"{subject} no es válido ({reason}).{details}"
