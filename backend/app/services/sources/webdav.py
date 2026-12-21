"""Origen WebDAV (#180): Nextcloud, ownCloud, Apache/nginx con WebDAV, SharePoint local…

Lista la carpeta con `PROPFIND` (profundidad 1, carpeta a carpeta: muchos servidores no
admiten la profundidad infinita) y descarga cada fichero con `GET`. La versión de cada
fichero es su etag o, si no tiene, su tamaño y su fecha.

Con usuario y contraseña, la autenticación es la que pida el servidor en su primera
respuesta: Basic, Digest o NTLM (SharePoint e IIS con autenticación de Windows). Usa los
certificados de confianza y el proxy de *Conexiones salientes*.
"""

import base64
from collections.abc import Generator
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx
from defusedxml import ElementTree

from app.core.runtime_config import TlsConfig
from app.core.tls import certificate_error, client_options
from app.services.archives import is_system_path
from app.services.sources.connectors import (
    RemoteFile,
    SourceError,
    TooLargeError,
)

TIMEOUT_SECONDS = 30.0
DAV = "{DAV:}"
PROPFIND_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<d:propfind xmlns:d="DAV:"><d:prop>'
    b"<d:resourcetype/><d:getcontentlength/><d:getlastmodified/><d:getetag/>"
    b"</d:prop></d:propfind>"
)


def webdav_url(location: str) -> str:
    """Dirección de la carpeta, terminada en «/» (comprueba que sea http o https)."""
    url = location.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SourceError("Escribe la dirección completa de la carpeta: https://servidor/ruta")
    return url if url.endswith("/") else f"{url}/"


class NtlmAuth(httpx.Auth):
    """Autenticación NTLM (de Windows) sobre HTTP, con `pyspnego`."""

    requires_request_body = True

    def __init__(self, username: str, password: str, scheme: str = "NTLM") -> None:
        self._username = username
        self._password = password
        # «NTLM», o «Negotiate» si el servidor solo ofrece ese (IIS acepta NTLM dentro).
        self._scheme = scheme

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        import spnego

        context = spnego.client(self._username, self._password, protocol="ntlm")
        token = context.step()
        if token is None:
            return
        request.headers["Authorization"] = f"{self._scheme} {base64.b64encode(token).decode()}"
        response = yield request
        challenge = _challenge(response, self._scheme.lower())
        if response.status_code != httpx.codes.UNAUTHORIZED or not challenge:
            return
        token = context.step(base64.b64decode(challenge))
        if token is None:
            return
        request.headers["Authorization"] = f"{self._scheme} {base64.b64encode(token).decode()}"
        yield request


def _challenge(response: httpx.Response, scheme: str) -> str | None:
    """Datos del desafío `scheme` de la respuesta (cadena vacía si no trae datos)."""
    for header in response.headers.get_list("www-authenticate"):
        name, _, data = header.strip().partition(" ")
        if name.lower() == scheme:
            return data.strip()
    return None


def _schemes(response: httpx.Response) -> set[str]:
    return {
        header.strip().split(" ", 1)[0].lower()
        for header in response.headers.get_list("www-authenticate")
    }


class WebDavConnector:
    def __init__(
        self,
        location: str,
        username: str | None,
        password: str | None,
        tls: TlsConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = webdav_url(location)
        self._base_path = unquote(urlsplit(self._base).path)
        self._username = username or None
        self._password = password or ""
        self._tls = tls
        self._client = httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS,
            follow_redirects=True,
            transport=transport,
            **client_options(httpx, tls.ca_certs, tls.strict_x509, tls.proxy, transport=transport),
        )
        # La autenticación que pide el servidor (se elige con la primera respuesta 401).
        self._auth: httpx.Auth | None = None
        # Ruta relativa → dirección de cada fichero listado.
        self._hrefs: dict[str, str] = {}

    def _choose_auth(self, response: httpx.Response) -> httpx.Auth | None:
        if self._username is None:
            return None
        schemes = _schemes(response)
        if "ntlm" in schemes:
            return NtlmAuth(self._username, self._password)
        if "negotiate" in schemes:
            return NtlmAuth(self._username, self._password, "Negotiate")
        if "digest" in schemes:
            return httpx.DigestAuth(self._username, self._password)
        return httpx.BasicAuth(self._username, self._password)

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            request = self._client.build_request(method, url, **kwargs)
            response = await self._client.send(request, auth=self._auth, stream=True)
            if response.status_code == httpx.codes.UNAUTHORIZED and self._auth is None:
                auth = self._choose_auth(response)
                if auth is not None:
                    await response.aclose()
                    self._auth = auth
                    request = self._client.build_request(method, url, **kwargs)
                    response = await self._client.send(request, auth=auth, stream=True)
        except httpx.HTTPError as exc:
            detail = await certificate_error(
                exc, self._tls.strict_x509, url=url, proxy=self._tls.proxy
            )
            raise SourceError(
                f"No se puede conectar con {urlsplit(url).netloc}: "
                f"{detail or str(exc) or type(exc).__name__}"
            ) from exc
        if response.status_code >= 400:
            await response.aclose()
            raise SourceError(_status_error(response.status_code, method))
        return response

    async def _propfind(self, url: str) -> list[tuple[str, bool, int, Any, str | None]]:
        response = await self._send(
            "PROPFIND",
            url,
            content=PROPFIND_BODY,
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
        )
        try:
            body = await response.aread()
        finally:
            await response.aclose()
        if response.status_code != httpx.codes.MULTI_STATUS:
            raise SourceError(
                "La dirección no es una carpeta WebDAV (el servidor no responde a PROPFIND)"
            )
        try:
            root = ElementTree.fromstring(body)
        except ElementTree.ParseError as exc:
            raise SourceError("El servidor ha devuelto un listado WebDAV no válido") from exc
        entries = []
        for item in root.iter(f"{DAV}response"):
            href = item.findtext(f"{DAV}href")
            if not href:
                continue
            prop = _ok_prop(item)
            if prop is None:
                continue
            collection = prop.find(f"{DAV}resourcetype/{DAV}collection") is not None
            size = int(prop.findtext(f"{DAV}getcontentlength") or 0)
            modified = _date(prop.findtext(f"{DAV}getlastmodified"))
            etag = (prop.findtext(f"{DAV}getetag") or "").strip() or None
            entries.append((urljoin(url, href.strip()), collection, size, modified, etag))
        return entries

    def _relative(self, url: str) -> str | None:
        path = unquote(urlsplit(url).path)
        if not path.startswith(self._base_path):
            return None
        relative = path[len(self._base_path) :].strip("/")
        return relative or None

    async def list_files(self, recursive: bool, limit: int) -> list[RemoteFile]:
        files: list[RemoteFile] = []
        self._hrefs = {}
        pending, seen = [self._base], {self._base_path.rstrip("/")}
        while pending:
            folder = pending.pop()
            for url, collection, size, modified, etag in await self._propfind(folder):
                relative = self._relative(url)
                if relative is None:
                    continue
                key = unquote(urlsplit(url).path).rstrip("/")
                if key in seen:
                    continue
                seen.add(key)
                if is_system_path(PurePosixPath(relative)):
                    continue
                if collection:
                    if recursive:
                        pending.append(url if url.endswith("/") else f"{url}/")
                    continue
                self._hrefs[relative] = url
                files.append(RemoteFile(relative, size, modified, etag))
                if len(files) > limit:
                    raise SourceError(
                        f"El origen tiene más de {limit} ficheros: elige una carpeta más concreta"
                    )
        return sorted(files, key=lambda f: f.path)

    async def download(self, path: str, target: Path, max_bytes: int) -> None:
        url = self._hrefs.get(path) or urljoin(self._base, quote(path))
        response = await self._send("GET", url)
        written = 0
        try:
            with target.open("wb") as out:
                async for chunk in response.aiter_bytes():
                    written += len(chunk)
                    if written > max_bytes:
                        raise TooLargeError(
                            f"Supera el tamaño máximo de subida ({max_bytes // (1024 * 1024)} MB)"
                        )
                    out.write(chunk)
        except httpx.HTTPError as exc:
            raise SourceError(f"No se puede descargar el fichero: {exc}") from exc
        finally:
            await response.aclose()

    async def close(self) -> None:
        await self._client.aclose()


def _ok_prop(item: Any) -> Any:
    """Las propiedades con estado 200 de una respuesta del listado."""
    for propstat in item.iter(f"{DAV}propstat"):
        status = propstat.findtext(f"{DAV}status") or ""
        if " 200 " in f"{status} ":
            return propstat.find(f"{DAV}prop")
    return None


def _date(text: str | None) -> Any:
    if not text:
        return None
    try:
        return parsedate_to_datetime(text.strip())
    except (TypeError, ValueError):
        return None


def _status_error(code: int, method: str) -> str:
    if code == httpx.codes.UNAUTHORIZED:
        return "Usuario o contraseña incorrectos (o el servidor pide credenciales)"
    if code == httpx.codes.FORBIDDEN:
        return "Acceso denegado: el usuario no tiene permiso de lectura"
    if code == httpx.codes.NOT_FOUND:
        return "No existe esa carpeta o ese fichero"
    if code == httpx.codes.METHOD_NOT_ALLOWED and method == "PROPFIND":
        return "La dirección no admite WebDAV (el servidor no permite PROPFIND)"
    return f"El servidor responde {code}"
