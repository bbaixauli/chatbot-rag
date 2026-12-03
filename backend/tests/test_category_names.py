"""Detección de las categorías nombradas en la pregunta y sus otros nombres (#94)."""

import asyncio
import csv
import io
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import Settings
from app.db.base import Base
from app.db.models import DEFAULT_CHATBOT_ID, Category, Document, QuestionLog
from app.diagnose import main
from app.main import create_app
from app.services.category_names import (
    MAX_DETECTED_CATEGORIES,
    NamedCategory,
    detect_categories,
)
from tests.conftest import ScriptedLLM, parse_sse, set_config

CHAT = "/api/v1/chat"
CATEGORIES = "/api/v1/admin/categories"
DOCUMENTS = "/api/v1/admin/documents"

RRHH = NamedCategory(1, "Recursos humanos", ["RRHH", "RR. HH."])
CALIDAD = NamedCategory(2, "Calidad")
GENERAL = NamedCategory(3, "General")
OTROS = NamedCategory(4, "Otros documentos")
SEGURIDAD = NamedCategory(5, "Seguridad de la información")
CATEGORIES_LIST = [RRHH, CALIDAD, GENERAL, OTROS, SEGURIDAD]


def detected(*texts: str) -> list[str]:
    return [category.name for category in detect_categories(texts, CATEGORIES_LIST)]


# --- Detección ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "¿Qué dice la normativa de Recursos Humanos sobre las vacaciones?",
        "¿qué dice recursos humanos de las vacaciones?",
        "Vacaciones según RECURSOS-HUMANOS",
        # Otros nombres: en cualquier parte, con o sin puntos.
        "¿Qué dice RRHH de las vacaciones?",
        "pregunta a rr.hh. por el horario",
        "¿Y en RR HH?",
    ],
)
def test_multiword_names_and_aliases_anywhere(question: str) -> None:
    assert detected(question) == ["Recursos humanos"]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("documentos de calidad sobre auditorías", ["Calidad"]),
        ("en la categoría Calidad", ["Calidad"]),
        ("¿qué dice la categoría de calidad?", ["Calidad"]),
        ("normativa del área de calidad", ["Calidad"]),
        ("las normas de la calidad", ["Calidad"]),
        ("documentos de la categoría General", ["General"]),
        ("¿qué hay en la categoría otros documentos?", ["Otros documentos"]),
    ],
)
def test_single_word_and_generic_names_need_an_introduction(
    question: str, expected: list[str]
) -> None:
    assert detected(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        # Palabras corrientes, sin palabra introductoria.
        "¿Cuál es la calidad del aire en la oficina?",
        "En general, ¿cuántos días de vacaciones hay?",
        "¿Dónde están los otros documentos que pedí?",
        "Calidad",
        # Solo palabras completas.
        "¿Qué recursos humanitarios hay?",
        "los recursos humanos y materiales",  # «Recursos humanos» sí, como frase.
        "la seguridad de la informacion",  # Sin tilde también es el nombre.
        "documentos calidad",  # «documentos» sin «de»: no es una introducción admitida.
    ],
)
def test_false_positives(question: str) -> None:
    expected = {
        "los recursos humanos y materiales": ["Recursos humanos"],
        "la seguridad de la informacion": ["Seguridad de la información"],
    }
    assert detected(question) == expected.get(question, [])


def test_question_and_reformulation_and_ambiguity() -> None:
    assert detected("¿Y las vacaciones?", "Vacaciones según RRHH") == ["Recursos humanos"]
    assert detected("", "  ") == []
    # Ordenadas por nombre.
    assert detected("RRHH y la categoría Calidad") == ["Calidad", "Recursos humanos"]
    many = [NamedCategory(i, f"Área número {i}") for i in range(MAX_DETECTED_CATEGORIES + 1)]
    text = " ".join(f"área número {i}" for i in range(MAX_DETECTED_CATEGORIES + 1))
    assert detect_categories([text], many) == []
    assert len(detect_categories([text], many[:MAX_DETECTED_CATEGORIES])) == 3
    # Nombres u otros nombres que se quedan vacíos al normalizarlos no se reconocen.
    assert detect_categories(["¿qué dice?"], [NamedCategory(9, "¿?", ["!!"])]) == []


# --- Otros nombres en la administración -----------------------------------------------------


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    settings.rag_min_score = 0.0
    return settings


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    login = await client.post(
        "/api/v1/admin/session", json={"username": "admin", "password": "secreto"}
    )
    assert login.status_code == 200
    return client


async def test_categories_have_aliases(admin: AsyncClient) -> None:
    created = await admin.post(
        CATEGORIES,
        # Sin espacios de más, vacíos, repetidos (sin acentos ni signos) ni el propio nombre.
        json={
            "name": "Recursos humanos",
            "aliases": [" RRHH ", "", "rrhh", "RR. HH.", "recursos HUMANOS"],
        },
    )
    assert created.status_code == 201, created.text
    rrhh = created.json()["id"]
    assert created.json()["aliases"] == ["RRHH", "RR. HH."]

    # Sin indicarlos se mantienen; con una lista, se sustituyen; vacía, se quitan.
    renamed = await admin.patch(f"{CATEGORIES}/{rrhh}", json={"name": "Personas"})
    assert renamed.json()["aliases"] == ["RRHH", "RR. HH."]
    changed = await admin.patch(
        f"{CATEGORIES}/{rrhh}", json={"name": "Personas", "aliases": ["Recursos humanos"]}
    )
    assert changed.json()["aliases"] == ["Recursos humanos"]
    listed = (await admin.get(CATEGORIES)).json()
    assert listed[0]["aliases"] == ["Recursos humanos"]
    cleared = await admin.patch(f"{CATEGORIES}/{rrhh}", json={"name": "Personas", "aliases": []})
    assert cleared.json()["aliases"] == []


async def test_aliases_cannot_repeat_other_names(admin: AsyncClient) -> None:
    await admin.post(CATEGORIES, json={"name": "Recursos humanos", "aliases": ["RRHH"]})
    calidad = (await admin.post(CATEGORIES, json={"name": "Calidad"})).json()["id"]

    for body, message in [
        ({"name": "Personal", "aliases": ["rrhh"]}, "«rrhh» ya es un nombre de la categoría"),
        ({"name": "Personal", "aliases": ["recursos humanos"]}, "ya es un nombre"),
        ({"name": "RRHH"}, "«RRHH» ya es un nombre de la categoría «Recursos humanos»"),
        ({"name": "Recursos Humanos"}, "Ya existe la categoría «Recursos humanos»"),
    ]:
        response = await admin.post(CATEGORIES, json=body)
        assert response.status_code == 409, body
        assert message in response.json()["detail"]

    clash = await admin.patch(
        f"{CATEGORIES}/{calidad}", json={"name": "Calidad", "aliases": ["RRHH"]}
    )
    assert clash.status_code == 409
    too_many = await admin.patch(
        f"{CATEGORIES}/{calidad}",
        json={"name": "Calidad", "aliases": [f"Calidad {i}" for i in range(11)]},
    )
    assert too_many.status_code == 409
    assert "como mucho 10" in too_many.json()["detail"]
    # Una categoría puede repetir sus propios nombres al editarla.
    same = await admin.patch(f"{CATEGORIES}/{calidad}", json={"name": "calidad", "aliases": []})
    assert same.status_code == 200


async def test_aliases_do_not_leave_documents_outdated(app: FastAPI, admin: AsyncClient) -> None:
    rrhh = (await admin.post(CATEGORIES, json={"name": "Recursos humanos"})).json()["id"]
    await _index(app, "dietas.md", DIETAS, rrhh)

    await admin.patch(
        f"{CATEGORIES}/{rrhh}", json={"name": "Recursos humanos", "aliases": ["RRHH"]}
    )

    assert (await admin.get(f"{DOCUMENTS}/stats")).json()["outdated"] == 0


# --- Chat -----------------------------------------------------------------------------------

DIETAS = "# Gastos de viaje\n\nLa dieta diaria nacional es de 53,34 euros."
VACACIONES = "# Vacaciones\n\nHay 23 días laborables de vacaciones al año."
TELETRABAJO = "# Teletrabajo\n\nSe puede teletrabajar dos días por semana."


class Bytes:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read(self, size: int = -1) -> bytes:
        chunk, self._data = self._data[:size], self._data[size:]
        return chunk


async def _category(app: FastAPI, name: str, aliases: list[str] | None = None) -> int:
    async with app.state.sessionmaker() as db:
        category = Category(chatbot_id=DEFAULT_CHATBOT_ID, name=name, aliases=aliases)
        db.add(category)
        await db.commit()
        return category.id


async def _index(app: FastAPI, filename: str, content: str, category_id: int | None = None) -> str:
    result = await app.state.documents.upload(
        filename,
        Bytes(content.encode()),
        "admin",
        category_id=category_id,
        chatbot_id=DEFAULT_CHATBOT_ID,
    )
    await app.state.tasks.drain()
    document_id: str = result.document.id
    return document_id


async def _ask(client: AsyncClient, message: str, **body: Any) -> list[tuple[str, Any]]:
    response = await client.post(CHAT, json={"message": message, **body})
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


def _scope(events: list[tuple[str, Any]]) -> dict[str, Any] | None:
    return next((data for name, data in events if name == "scope"), None)


async def _last_log(app: FastAPI) -> QuestionLog:
    async with app.state.sessionmaker() as session:
        rows: list[QuestionLog] = list(
            await session.scalars(select(QuestionLog).order_by(QuestionLog.id))
        )
    return rows[-1]


@pytest.fixture
async def rrhh(app: FastAPI) -> dict[str, Any]:
    category = await _category(app, "Recursos humanos", ["RRHH"])
    dietas = await _index(app, "dietas.md", DIETAS, category)
    vacaciones = await _index(app, "vacaciones.md", VACACIONES, category)
    teletrabajo = await _index(app, "NOR-013 Teletrabajo.md", TELETRABAJO)
    return {
        "id": category,
        "documents": {dietas, vacaciones},
        "teletrabajo": teletrabajo,
    }


async def test_detection_is_off_by_default(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, rrhh: dict[str, Any]
) -> None:
    assert app.state.config.current.rag.detect_category_names is False

    events = await _ask(client, "¿Qué dice Recursos humanos de las dietas?")

    assert _scope(events) is None


async def test_a_named_category_limits_the_search_to_its_documents(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, rrhh: dict[str, Any]
) -> None:
    await set_config(app, "rag", detect_category_names=True)

    events = await _ask(client, "¿Qué dice RRHH de las dietas?")

    assert _scope(events) == {
        "documents": [],
        "categories": [{"id": rrhh["id"], "name": "Recursos humanos"}],
        "source": "detected",
    }
    log = await _last_log(app)
    assert log.scope_source == "detected"
    assert log.scope_category_ids == [rrhh["id"]]
    assert set(log.scope_document_ids or []) == rrhh["documents"]
    # Solo se buscó en sus documentos.
    sources = next(data for name, data in events if name == "sources")["sources"]
    assert {source["document_id"] for source in sources} <= rrhh["documents"]
    # La respuesta guarda la limitación (la nota se ve al volver a la conversación).
    conversation = next(data for name, data in events if name == "conversation")["id"]
    messages = (await client.get(f"/api/v1/conversations/{conversation}/messages")).json()
    assert messages[-1]["scope"]["source"] == "detected"


async def test_named_documents_and_categories_are_combined(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, rrhh: dict[str, Any]
) -> None:
    await set_config(app, "rag", detect_category_names=True)

    events = await _ask(client, "¿Qué dicen RRHH y el NOR-013?")

    scope = _scope(events)
    assert scope is not None
    assert [d["id"] for d in scope["documents"]] == [rrhh["teletrabajo"]]
    assert [c["name"] for c in scope["categories"]] == ["Recursos humanos"]
    log = await _last_log(app)
    assert set(log.scope_document_ids or []) == {*rrhh["documents"], rrhh["teletrabajo"]}


async def test_the_selector_has_priority(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, rrhh: dict[str, Any]
) -> None:
    await set_config(app, "rag", detect_category_names=True)

    events = await _ask(client, "¿Qué dice RRHH?", document_ids=[rrhh["teletrabajo"]])

    scope = _scope(events)
    assert scope is not None
    assert scope["source"] == "selector"
    assert scope["categories"] == []


async def test_categories_without_indexed_documents_do_not_limit(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, rrhh: dict[str, Any]
) -> None:
    await set_config(app, "rag", detect_category_names=True)
    await _category(app, "Calidad")

    assert _scope(await _ask(client, "¿Qué dice la normativa de calidad?")) is None
    # Con un documento nombrado, solo él (la categoría vacía no aparece).
    scope = _scope(await _ask(client, "¿Qué dicen la normativa de calidad y el NOR-013?"))
    assert scope is not None
    assert scope["categories"] == []
    assert [d["id"] for d in scope["documents"]] == [rrhh["teletrabajo"]]


async def test_document_detection_can_be_off_while_categories_are_detected(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, rrhh: dict[str, Any]
) -> None:
    await set_config(app, "rag", detect_category_names=True, detect_document_names=False)

    scope = _scope(await _ask(client, "¿Qué dicen RRHH y el NOR-013?"))

    assert scope is not None
    assert scope["documents"] == []
    assert [c["name"] for c in scope["categories"]] == ["Recursos humanos"]


async def test_audit_shows_the_detected_category(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM, rrhh: dict[str, Any]
) -> None:
    await set_config(app, "rag", detect_category_names=True)
    await _ask(client, "¿Qué dice RRHH de las dietas?")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin:
        await admin.post("/api/v1/admin/session", json={"username": "admin", "password": "secreto"})
        [entry] = (await admin.get("/api/v1/admin/audit/log")).json()["items"]
        exported = (await admin.get("/api/v1/admin/audit/log.csv")).text

    assert entry["searched_in"] == {
        "source": "detected",
        "categories": ["Recursos humanos"],
        "documents": [],
        "document_count": 2,
    }
    rows = list(csv.reader(io.StringIO(exported)))
    column = rows[0].index("Búsqueda limitada a")
    assert rows[1][column] == "Recursos humanos (2 documentos) (nombrados en la pregunta)"


# --- Diagnóstico ----------------------------------------------------------------------------


async def _prepare(settings: Settings) -> None:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with application.state.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        category = await _category(application, "Recursos humanos", ["RRHH"])
        await _index(application, "dietas.md", DIETAS, category)
        await _index(application, "teletrabajo.md", TELETRABAJO)
        async with application.state.sessionmaker() as session:
            assert len(list(await session.scalars(select(Document)))) == 2


async def _disable_detection(settings: Settings) -> None:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        await set_config(application, "rag", detect_category_names=False)


def test_cli_query_detects_named_categories(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    settings.rag_detect_category_names = True
    asyncio.run(_prepare(settings))

    assert main(["query", "¿Qué dice RRHH de las dietas?"], settings) == 0
    output = capsys.readouterr().out
    assert "Categorías nombradas en la pregunta: Recursos humanos" in output
    assert "Se buscaría solo en 1 documentos." in output
    assert "teletrabajo.md" not in output.split("El chat usaría")[0]

    # Sin la detección, como siempre (la configuración se copió a la BD: se cambia allí).
    asyncio.run(_disable_detection(settings))
    main(["query", "¿Qué dice RRHH de las dietas?"], settings)
    assert "Categorías nombradas" not in capsys.readouterr().out
