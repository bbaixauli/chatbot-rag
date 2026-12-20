"""Borrador del conjunto de evaluación con las preguntas hechas en el chat (`app.eval_export`)."""

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from app.core.config import Settings
from app.db.models import DEFAULT_CHATBOT_ID, Chatbot, Conversation, Document, QuestionLog
from app.eval_export import build_parser, export_questions, normalize, run
from app.evaluation import load_dataset

NOW = datetime.now(UTC)


def log(question: str, minutes_ago: int, **values: Any) -> QuestionLog:
    return QuestionLog(
        **{
            "asked_at": NOW - timedelta(minutes=minutes_ago),
            "access_kind": "shared",
            "chatbot_id": DEFAULT_CHATBOT_ID,
            "question": question,
            "answer": "Según la guía, son 23 días [1].",
            "status": "ok",
            **values,
        }
    )


def cited(
    document_id: str, filename: str, page: int | None = None, *, yes: bool = True
) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "filename": filename,
        "title": filename,
        "page": page,
        "cited": yes,
    }


@pytest.fixture
async def history(app: FastAPI) -> None:
    async with app.state.sessionmaker() as session:
        guide = Document(
            id="guia",
            chatbot_id=DEFAULT_CHATBOT_ID,
            filename="guia-vacaciones.md",
            title="Guía de vacaciones",
            kind="markdown",
            size_bytes=1,
            sha256="1" * 64,
            uploaded_by="admin",
        )
        manual = Document(
            id="manual",
            chatbot_id=DEFAULT_CHATBOT_ID,
            filename="manual.pdf",
            title="Manual",
            kind="pdf",
            size_bytes=1,
            sha256="2" * 64,
            uploaded_by="admin",
        )
        conversation = Conversation(id="c1", chatbot_id=DEFAULT_CHATBOT_ID, title="Vacaciones")
        other = Chatbot(slug="otro", title="Otro", updated_by="test")
        session.add_all([guide, manual, conversation, other])
        await session.flush()
        session.add_all(
            [
                log(
                    "¿Cuántos días de vacaciones tengo al año?",
                    60,
                    conversation_id="c1",
                    cited_documents=[cited("guia", "guia-vacaciones.md")],
                ),
                log(
                    "¿Y con cuánta antelación se piden?",
                    50,
                    conversation_id="c1",
                    cited_documents=[
                        cited("guia", "guia-vacaciones.md"),
                        cited("manual", "manual.pdf", 3, yes=False),
                    ],
                ),
                # Repetida (con otras mayúsculas y signos): solo cuenta la más reciente.
                log("cuántos días de vacaciones tengo al año", 40),
                log("Hola", 30),
                log(
                    "¿Cuál es el horario de oficina?",
                    20,
                    cited_documents=[cited("manual", "manual.pdf", 2, yes=False)],
                ),
                log(
                    "¿Qué tiempo hará mañana en Valencia?",
                    10,
                    answer="No tengo esa información en los documentos.",
                    no_info=True,
                ),
                log(
                    "¿Dónde está el formulario de gastos?",
                    5,
                    cited_documents=[cited("borrado", "gastos-antiguo.pdf", 1)],
                ),
                # No entran: con error, con la búsqueda fallida, antiguas o de otro chatbot.
                log("¿Pregunta que falló en el modelo?", 4, status="error"),
                log("¿Pregunta con la búsqueda caída?", 3, retrieval_failed=True),
                log("¿Pregunta de hace mucho tiempo?", 60 * 24 * 200),
                log("¿Pregunta de otro chatbot?", 2, chatbot_id=other.id),
            ]
        )
        await session.commit()


def test_normalize() -> None:
    assert normalize("¿Cuántos  DÍAS tengo?") == normalize("cuántos días tengo")


@pytest.mark.usefixtures("history")
async def test_export_proposes_the_cited_sources(app: FastAPI) -> None:
    async with app.state.sessionmaker() as session:
        dataset, stats = await export_questions(session, DEFAULT_CHATBOT_ID, days=90, maximum=50)

    cases = {case["pregunta"]: case for case in dataset["preguntas"]}
    assert list(cases) == [
        "¿Dónde está el formulario de gastos?",
        "¿Qué tiempo hará mañana en Valencia?",
        "¿Cuál es el horario de oficina?",
        "cuántos días de vacaciones tengo al año",
        "¿Y con cuánta antelación se piden?",
    ]
    assert (stats.read, stats.exported, stats.repeated, stats.too_short) == (7, 5, 1, 1)

    # Las citadas; las solo consultadas, no.
    follow_up = cases["¿Y con cuánta antelación se piden?"]
    assert follow_up["esperado"] == [{"fichero": "guia-vacaciones.md"}]
    assert follow_up["historial"] == ["¿Cuántos días de vacaciones tengo al año?"]
    assert follow_up["nota"] == "Respuesta: Según la guía, son 23 días [1]."
    # Sin citas, las consultadas, avisando.
    office = cases["¿Cuál es el horario de oficina?"]
    assert office["esperado"] == [{"fichero": "manual.pdf", "pagina": 2}]
    assert "no citó ninguna fuente" in office["nota"]
    assert "historial" not in office
    # Sin información: lista vacía y aviso para revisarlo.
    weather = cases["¿Qué tiempo hará mañana en Valencia?"]
    assert weather["esperado"] == []
    assert "dijo que no tenía la información" in weather["nota"]
    # Documento que ya no existe.
    deleted = cases["¿Dónde está el formulario de gastos?"]
    assert deleted["esperado"] == []
    assert "«gastos-antiguo.pdf» ya no está indexado" in deleted["nota"]

    async with app.state.sessionmaker() as session:
        _, limited = await export_questions(session, DEFAULT_CHATBOT_ID, days=90, maximum=2)
    assert limited.exported == 2


@pytest.mark.usefixtures("history")
async def test_command_writes_a_dataset_for_app_evaluation(
    settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "preguntas.json"
    args = build_parser().parse_args(["--output", str(output), "--maximo", "3"])

    assert await run(args, settings, io.StringIO()) == 0

    cases = load_dataset(output)  # lo lee app.evaluation tal cual
    assert len(cases) == 3
    assert cases[0].nota
    assert json.loads(output.read_text(encoding="utf-8"))["preguntas"][0]["pregunta"]
    assert "3 preguntas exportadas de 7 respondidas" in capsys.readouterr().err

    stdout = io.StringIO()
    args = build_parser().parse_args(["--chatbot", "otro"])
    assert await run(args, settings, stdout) == 0
    assert json.loads(stdout.getvalue())["preguntas"][0]["pregunta"] == (
        "¿Pregunta de otro chatbot?"
    )

    assert await run(build_parser().parse_args(["--chatbot", "nadie"]), settings, stdout) == 2
    assert await run(build_parser().parse_args(["--dias", "0"]), settings, stdout) == 1
    assert "No hay ningún chatbot «nadie»" in capsys.readouterr().err


async def test_without_database(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/no/existe.db")
    assert await run(build_parser().parse_args([]), settings, io.StringIO()) == 2
    assert "No se puede leer la base de datos" in capsys.readouterr().err
