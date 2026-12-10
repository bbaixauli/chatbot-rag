"""Documentos añadidos por su dirección web (#78)."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.core.runtime_config import WebConfig
from app.db.models import DEFAULT_CHATBOT_ID, Document
from app.services.web import WebError, WebFetcher, check_url, page_title
from tests.conftest import ScriptedLLM, parse_sse, race_after_sha256_check, set_config
from tests.factories import pdf_bytes
from tests.office_factories import make_docx
from tests.web_server import Handler, Server

URLS = "/api/v1/admin/documents/urls"

PAGE = """<html><head><title>Política de gastos | Intranet</title>
<meta property="og:site_name" content="Intranet"></head><body>
<header><nav><a href="/">Inicio</a> <a href="/rrhh">Recursos humanos</a></nav></header>
<div class="cookies">Usamos cookies para mejorar tu experiencia. <button>Aceptar</button></div>
<main><article>
<h1>Política de gastos</h1>
<p>Esta política regula los gastos de viaje de toda la plantilla de la empresa.</p>
<h2>Dietas</h2>
<p>La dieta diaria nacional es de 53,34 euros y la internacional depende del país.</p>
<h2>Kilometraje</h2>
<p>Se abonan 0,26 euros por kilómetro recorrido con vehículo propio.</p>
</article></main>
<footer>© 2026 Empresa · Aviso legal · Mapa del sitio</footer>
</body></html>"""


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    settings.chunk_size_chars = 300
    return settings


@pytest.fixture
def server(app: FastAPI) -> Server:
    server = Server()
    app.state.documents.fetcher = WebFetcher(httpx.MockTransport(server.handle))
    return server


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


async def add(
    client: AsyncClient, *urls: str | dict[str, str | None], **options: Any
) -> list[dict[str, Any]]:
    response = await client.post(URLS, json={"urls": list(urls), **options})
    assert response.status_code == 200, response.text
    results: list[dict[str, Any]] = response.json()
    return results


def errors(results: list[dict[str, Any]]) -> list[str | None]:
    return [r["error"] for r in results]


# --- Comprobación de la dirección ---------------------------------------------------------


def _web(domains: str | None = None) -> WebConfig:
    return WebConfig(
        timeout_seconds=5,
        allowed_domains=domains,
        refresh_enabled=True,
        refresh_interval_hours=24,
        not_found_limit=3,
    )


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://intranet/a.pdf", "Solo se admiten direcciones http:// o https://"),
        ("file:///etc/passwd", "Solo se admiten direcciones http:// o https://"),
        ("intranet/a.pdf", "Solo se admiten direcciones http:// o https://"),
        ("http://", "La dirección no es válida"),
        ("https://ana:secreto@intranet/a.pdf", "No se admiten direcciones con usuario"),
        ("https://intranet/" + "a" * 2100, "demasiado larga"),
    ],
)
def test_invalid_urls_are_rejected(url: str, message: str) -> None:
    with pytest.raises(WebError, match=message):
        check_url(url, _web())


def test_allowed_domains_include_their_subdomains() -> None:
    web = _web(" empresa.es, .intranet.local ,")
    assert web.domains == ["empresa.es", "intranet.local"]
    for url in ("https://empresa.es/a", "https://www.empresa.es/a", "http://wiki.intranet.local"):
        assert check_url(f"  {url} ", web) == url
    for url in ("https://otraempresa.es/a", "https://empresa.es.malo.com/a"):
        with pytest.raises(WebError, match="no está entre los permitidos"):
            check_url(url, web)


# --- Alta por dirección -------------------------------------------------------------------


async def test_web_pages_are_cleaned_and_indexed(
    app: FastAPI, admin: AsyncClient, server: Server, llm: ScriptedLLM
) -> None:
    url = "https://intranet.empresa.es/rrhh/politica-gastos"
    server.page(url, PAGE, "text/html; charset=utf-8", etag='"v1"')

    [result] = await add(admin, url)
    await app.state.tasks.drain()

    assert result["error"] is None
    document = result["document"]
    assert (document["filename"], document["title"], document["kind"]) == (
        "politica-gastos.html",
        "Política de gastos",  # sin « | Intranet»
        "web",
    )
    assert document["source_url"] == url
    stored = app.state.documents.file_path(await app.state.documents.get(document["id"]))
    content = await asyncio.to_thread(stored.read_text, encoding="utf-8")
    assert stored.suffix == ".md"
    assert "## Dietas" in content
    assert "53,34 euros" in content
    for noise in ("cookies", "Aviso legal", "Inicio"):
        assert noise not in content
    async with app.state.sessionmaker() as session:
        saved = await session.get(Document, document["id"])
        assert saved is not None
        assert (saved.status, saved.source_etag) == ("ready", '"v1"')

    # La referencia enlaza a la página original.
    llm.chunks = ["La dieta es de 53,34 euros [1]."]
    chat = await admin.post(
        "/api/v1/chat",
        json={"message": "¿Cuánto es la dieta nacional?", "document_ids": [document["id"]]},
    )
    [source] = next(data["sources"] for kind, data in parse_sse(chat.text) if kind == "sources")
    assert (source["title"], source["url"]) == ("Política de gastos", url)
    conversation = parse_sse(chat.text)[0][1]["id"]
    messages = (await admin.get(f"/api/v1/conversations/{conversation}/messages")).json()
    assert messages[-1]["sources"][0]["url"] == url

    # La descarga desde la administración es el contenido limpio.
    download = await admin.get(f"/api/v1/admin/documents/{document['id']}/file")
    assert 'filename="politica-gastos.md"' in download.headers["content-disposition"]
    assert "## Dietas" in download.text


async def test_files_are_kept_as_they_are(
    app: FastAPI, admin: AsyncClient, server: Server, tmp_path: Path
) -> None:
    pdf = pdf_bytes(tmp_path, ["Manual del empleado"], title="Manual del empleado")
    docx = make_docx(tmp_path / "normas.docx").read_bytes()
    server.page("https://intranet/docs/manual.pdf", pdf, "application/pdf")
    # Sin un tipo útil: se deduce de la extensión de la dirección.
    server.page("https://intranet/docs/normas.docx?v=2", docx, "application/octet-stream")
    server.page("https://intranet/descargar?id=7", pdf_bytes(tmp_path, ["Otro"]), "application/pdf")

    results = await add(
        admin,
        "https://intranet/docs/manual.pdf",
        "https://intranet/docs/normas.docx?v=2",
        "https://intranet/descargar?id=7",
    )
    await app.state.tasks.drain()

    assert errors(results) == [None, None, None]
    assert [(r["document"]["filename"], r["document"]["kind"]) for r in results] == [
        ("manual.pdf", "pdf"),
        ("normas.docx", "docx"),
        ("descargar.pdf", "pdf"),
    ]
    assert results[0]["document"]["title"] == "Manual del empleado"
    documents = (await admin.get("/api/v1/admin/documents")).json()
    assert {d["status"] for d in documents} == {"ready"}


async def test_category_and_filename_title_are_applied(admin: AsyncClient, server: Server) -> None:
    category = (await admin.post("/api/v1/admin/categories", json={"name": "Web"})).json()["id"]
    server.page("https://intranet/gastos", PAGE, "text/html")

    [result] = await add(admin, "https://intranet/gastos", category_id=category, use_filename=True)

    assert (result["document"]["title"], result["document"]["category_id"]) == (
        "gastos.html",
        category,
    )


async def test_the_title_given_with_the_url_is_used(admin: AsyncClient, server: Server) -> None:
    # Contenidos distintos: si no, serían duplicados.
    for name in ("gastos", "viajes", "dietas", "otra", "ayudas"):
        server.page(f"https://intranet/{name}", PAGE.replace("gastos", name), "text/html")

    results = await add(
        admin,
        {"url": "https://intranet/gastos", "title": "  Normativa   de gastos "},
        # El título indicado gana a «usar el nombre del fichero»; sin él (o vacío), se aplica.
        {"url": "https://intranet/viajes", "title": None},
        {"url": "https://intranet/dietas", "title": "   "},
        # Repetida: vale el título de la primera.
        {"url": "https://intranet/gastos", "title": "Otro título"},
        # Mezclada con el formato anterior (solo la dirección).
        "https://intranet/otra",
        use_filename=True,
    )

    assert [(r["filename"], r["document"]["title"]) for r in results] == [
        ("https://intranet/gastos", "Normativa de gastos"),
        ("https://intranet/viajes", "viajes.html"),
        ("https://intranet/dietas", "dietas.html"),
        ("https://intranet/otra", "otra.html"),
    ]
    # Sin `use_filename`, el título indicado gana también al de la página.
    [ayudas] = await add(admin, {"url": "https://intranet/ayudas", "title": "Ayudas"})
    assert ayudas["document"]["title"] == "Ayudas"


async def test_a_title_does_not_change_an_already_added_url(
    admin: AsyncClient, server: Server
) -> None:
    server.page("https://intranet/gastos", PAGE, "text/html")
    [first] = await add(admin, "https://intranet/gastos")

    [again] = await add(admin, {"url": "https://intranet/gastos", "title": "Nuevo título"})

    assert again["duplicate"] is True
    assert again["document"]["title"] == first["document"]["title"] != "Nuevo título"


async def test_pages_in_other_encodings(admin: AsyncClient, server: Server) -> None:
    html = "<html><head><title>Guía de vacaciones</title></head><body><main>"
    html += "<h1>Guía de vacaciones</h1>"
    html += "<p>Los empleados tienen veintitrés días de vacaciones al año, más los festivos.</p>"
    html += "</main></body></html>"
    server.page("https://intranet/latin1", html.encode("latin-1"), "text/html; charset=ISO-8859-1")
    server.page("https://intranet/cp1252", html.encode("cp1252"), "text/html")

    results = await add(admin, "https://intranet/latin1", "https://intranet/cp1252")

    assert [r["document"]["title"] for r in results] == ["Guía de vacaciones"] * 2


async def test_already_added_urls_and_contents_are_duplicates(
    admin: AsyncClient, server: Server
) -> None:
    server.page("https://intranet/a", PAGE, "text/html")
    server.page("https://intranet/copia", PAGE, "text/html")
    [first] = await add(admin, "https://intranet/a")
    requests = len(server.requests)

    again, copy = await add(admin, "https://intranet/a", "https://intranet/copia")

    assert (again["duplicate"], again["document"]["id"]) == (True, first["document"]["id"])
    # La misma dirección no se vuelve a descargar.
    assert [str(r.url) for r in server.requests[requests:]] == ["https://intranet/copia"]
    # El mismo contenido desde otra dirección: el documento que ya existía.
    assert (copy["duplicate"], copy["document"]["id"]) == (True, first["document"]["id"])


async def test_simultaneous_urls_with_the_same_content_are_duplicates(
    app: FastAPI, admin: AsyncClient, server: Server, settings: Settings
) -> None:
    # Dos direcciones del mismo lote con el mismo contenido: la otra se guarda mientras se
    # da de alta esta, después de comprobar que no había duplicado (#72).
    server.page("https://intranet/a", PAGE, "text/html")
    server.page("https://intranet/copia", PAGE, "text/html")
    copies: list[Any] = []

    async def rival() -> None:
        copies.append(
            await app.state.documents.add_url(
                "https://intranet/copia", "admin", chatbot_id=DEFAULT_CHATBOT_ID
            )
        )

    race_after_sha256_check(app, rival)

    [result] = await add(admin, "https://intranet/a")

    [copy] = copies
    assert (result["duplicate"], result["document"]["id"]) == (True, copy.document.id)
    listed = (await admin.get("/api/v1/admin/documents")).json()
    assert [d["source_url"] for d in listed] == ["https://intranet/copia"]
    # No quedan ficheros temporales de la subida descartada.
    assert sorted(p.name for p in settings.uploads_dir.iterdir()) == [
        Path(app.state.documents.file_path(copy.document)).name
    ]


async def test_unexpected_errors_do_not_lose_the_other_results(
    app: FastAPI, admin: AsyncClient, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.page("https://intranet/a", PAGE, "text/html")
    service = app.state.documents
    add_url = service.add_url

    async def failing(url: str, *args: Any, **kwargs: Any) -> Any:
        if url.endswith("/rota"):
            raise RuntimeError("fallo imprevisto")
        return await add_url(url, *args, **kwargs)

    monkeypatch.setattr(service, "add_url", failing)

    results = await add(admin, "https://intranet/a", "https://intranet/rota")

    assert errors(results) == [None, "Error inesperado al añadir la dirección"]
    assert results[0]["document"]["title"] == "Política de gastos"


async def test_reindexing_does_not_download_again(
    app: FastAPI, admin: AsyncClient, server: Server
) -> None:
    server.page("https://intranet/a", PAGE, "text/html")
    await add(admin, "https://intranet/a")
    await app.state.tasks.drain()
    requests = len(server.requests)

    await admin.post("/api/v1/admin/documents/reindex")
    await app.state.tasks.drain()

    assert len(server.requests) == requests
    [document] = (await admin.get("/api/v1/admin/documents")).json()
    assert document["status"] == "ready"
    assert document["chunk_count"] > 0


# --- Errores ------------------------------------------------------------------------------


async def test_download_errors_are_explained(admin: AsyncClient, server: Server) -> None:
    server.routes["https://intranet/caido"] = lambda _: httpx.Response(503)
    server.routes["https://intranet/foto"] = lambda _: httpx.Response(
        200, content=b"GIF89a", headers={"content-type": "image/gif"}
    )

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("conexión rechazada", request=request)

    server.routes["https://apagado/"] = refuse

    results = await add(
        admin,
        "https://intranet/no-existe",
        "https://intranet/caido",
        "https://intranet/foto",
        "https://apagado/",
        "ftp://intranet/a.pdf",
    )

    assert errors(results) == [
        "No encontrado (404)",
        "El servidor respondió 503",
        "Tipo de documento no admitido (image/gif): se aceptan páginas web, PDF, Markdown, "
        "Word, PowerPoint, Excel, OpenDocument e imágenes (PNG, JPG, TIFF y WebP)",
        "No se pudo conectar con el servidor: conexión rechazada",
        "Solo se admiten direcciones http:// o https://",
    ]
    assert (await admin.get("/api/v1/admin/documents")).json() == []


async def test_redirects_are_followed_and_checked(
    app: FastAPI, admin: AsyncClient, server: Server
) -> None:
    await set_config(app, "web", allowed_domains="empresa.es")

    def redirect(location: str) -> Handler:
        return lambda _: httpx.Response(302, headers={"location": location})

    server.routes["https://www.empresa.es/viejo"] = redirect("/nuevo")
    server.page("https://www.empresa.es/nuevo", PAGE, "text/html")
    server.routes["https://www.empresa.es/fuera"] = redirect("https://otra.com/a")
    server.routes["https://www.empresa.es/ftp"] = redirect("ftp://www.empresa.es/a")
    server.routes["https://www.empresa.es/bucle"] = redirect("/bucle")
    server.routes["https://www.empresa.es/vacia"] = lambda _: httpx.Response(302)

    results = await add(
        admin,
        "https://www.empresa.es/viejo",
        "https://www.empresa.es/fuera",
        "https://www.empresa.es/ftp",
        "https://www.empresa.es/bucle",
        "https://www.empresa.es/vacia",
        "https://otra.com/a",
    )

    assert errors(results) == [
        None,
        "El dominio otra.com no está entre los permitidos",
        "Solo se admiten direcciones http:// o https://",
        "Demasiadas redirecciones (más de 5)",
        "Redirección sin destino",
        "El dominio otra.com no está entre los permitidos",
    ]
    # Se guarda la dirección indicada; el nombre sale de la final.
    assert results[0]["document"]["source_url"] == "https://www.empresa.es/viejo"
    assert results[0]["document"]["filename"] == "nuevo.html"
    assert "https://otra.com/a" not in {str(r.url) for r in server.requests}


async def test_size_limit_while_downloading(
    app: FastAPI, admin: AsyncClient, server: Server
) -> None:
    await set_config(app, "indexing", upload_max_mb=1)
    big = b"a" * (1024 * 1024 + 1)

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b"a" * (512 * 1024)

    server.page("https://intranet/declarado.pdf", big, "application/pdf")
    server.routes["https://intranet/sin-longitud.pdf"] = lambda _: httpx.Response(
        200, content=chunks(), headers={"content-type": "application/pdf"}
    )

    results = await add(
        admin, "https://intranet/declarado.pdf", "https://intranet/sin-longitud.pdf"
    )

    assert errors(results) == ["El documento supera el tamaño máximo (1 MB)"] * 2


async def test_slow_servers_time_out(app: FastAPI, admin: AsyncClient, server: Server) -> None:
    await set_config(app, "web", timeout_seconds=1)

    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    server.routes["https://intranet/lento"] = slow

    [result] = await add(admin, "https://intranet/lento")

    assert result["error"] == "El servidor no respondió a tiempo (1 s)"


# --- Varias direcciones -------------------------------------------------------------------


async def test_several_urls_keep_their_order(admin: AsyncClient, server: Server) -> None:
    for name in ("a", "b", "c"):
        server.page(
            f"https://intranet/{name}", PAGE.replace("gastos", f"gastos {name}"), "text/html"
        )

    results = await add(
        admin,
        "https://intranet/c",
        "  ",
        "https://intranet/a",
        "https://intranet/c",
        "https://intranet/no",
        " https://intranet/b ",
    )

    assert [(r["filename"], r["error"]) for r in results] == [
        ("https://intranet/c", None),
        ("https://intranet/a", None),
        ("https://intranet/no", "No encontrado (404)"),
        ("https://intranet/b", None),
    ]


async def test_url_requests_are_validated(admin: AsyncClient, client: AsyncClient) -> None:
    assert (await admin.post(URLS, json={"urls": []})).status_code == 422
    many = [f"https://intranet/{n}" for n in range(51)]
    assert (await admin.post(URLS, json={"urls": many})).status_code == 422
    missing = await admin.post(URLS, json={"urls": ["https://intranet/a"], "category_id": 999})
    assert missing.status_code == 422
    long_title = {"url": "https://intranet/a", "title": "x" * 256}
    too_long = await admin.post(URLS, json={"urls": [long_title]})
    assert too_long.status_code == 422
    assert "El título no puede tener más de 255 caracteres" in too_long.text
    no_url = await admin.post(URLS, json={"urls": [{"url": "", "title": "Sin dirección"}]})
    assert no_url.status_code == 422
    await admin.delete("/api/v1/admin/session")
    assert (await client.post(URLS, json={"urls": ["https://intranet/a"]})).status_code == 401


# --- Título de la página ---


def _page(head: str = "", body: str = "") -> str:
    return f"<html><head>{head}</head><body>{body}</body></html>"


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        # Un encabezado con «title» en la clase no se antepone al <title>.
        (
            _page(
                "<title>Normativa de teletrabajo - Ayuntamiento de Ejemplo</title>",
                "<main><h2>Normativa de teletrabajo</h2>"
                '<aside><h3 class="card-title">Enlaces de interés</h3></aside></main>',
            ),
            "Normativa de teletrabajo - Ayuntamiento de Ejemplo",
        ),
        # Los metadatos de título tienen prioridad.
        (
            _page('<title>Inicio | Sede</title><meta property="og:title" content="Ayudas 2026">'),
            "Ayudas 2026",
        ),
        (
            _page('<meta name="DC.Title" content="Plan de igualdad"><title>x</title>'),
            "Plan de igualdad",
        ),
        # El nombre del sitio, indicado en og:site_name, se quita aunque vaya delante.
        (
            _page(
                '<meta property="og:site_name" content="Sede electrónica">'
                "<title>Sede electrónica | Registro de entrada</title>"
            ),
            "Registro de entrada",
        ),
        # …o al final, conservando los separadores propios del título.
        (
            _page(
                '<meta name="application-name" content="Intranet">'
                "<title>Ley 39/2015 | Procedimiento - Intranet</title>"
            ),
            "Ley 39/2015 | Procedimiento",
        ),
        # En medio, o si es todo el título, no se quita.
        (
            _page('<meta property="og:site_name" content="B"><title>Uno | B | Dos</title>'),
            "Uno | B | Dos",
        ),
        (
            _page('<meta property="og:site_name" content="Intranet"><title>Intranet</title>'),
            "Intranet",
        ),
        # Un sitio que no está en el título no lo recorta.
        (
            _page('<meta property="og:site_name" content="Sede"><title>Uno | Dos</title>'),
            "Uno | Dos",
        ),
        # Sin declarar el sitio, completo (#132): aunque ocupe varias líneas…
        (
            _page("<title> Ordenanza de Movilidad |\nTexto refundido\n</title>"),
            "Ordenanza de Movilidad | Texto refundido",
        ),
        # …y sea cual sea el h1.
        *(
            (
                _page("<title>Ordenanza | Texto refundido</title>", f"<h1>{h1}</h1>"),
                "Ordenanza | Texto refundido",
            )
            for h1 in ("Ordenanza", "Texto refundido", "Ordenanza | Texto refundido", "Otro")
        ),
        # Un guion dentro de una palabra no separa.
        (_page("<title>Teletrabajo semi-presencial</title>"), "Teletrabajo semi-presencial"),
        # Sin <title>: el único h1.
        (_page(body='<h1>Guía rápida</h1><h3 class="title">Otra cosa</h3>'), "Guía rápida"),
        # Un <title> genérico no sirve: el h1.
        (_page("<title>Documento1</title>", "<h1>Memoria anual</h1>"), "Memoria anual"),
        (_page(body="<p>Sin título</p>"), None),
    ],
)
def test_page_title(html: str, expected: str | None) -> None:
    assert page_title(html) == expected
