"""Borrador del conjunto de evaluación a partir de las preguntas que se han hecho en el chat.

Lee el registro de preguntas (el del cuadro de mando) y escribe un JSON con el formato de
`app.evaluation`, para revisarlo a mano antes de usarlo:

- `pregunta`: la pregunta tal como se hizo (sin repetidas).
- `esperado`: las fuentes que **citó** el asistente (fichero y página). Es una propuesta: si
  la respuesta era incorrecta, hay que corregirla. Si no citó ninguna, se proponen las que
  consultó; si no encontró nada, la lista queda vacía («no debe encontrar nada»), y hay que
  comprobar si de verdad no estaba en los documentos.
- `historial`: las preguntas anteriores de la misma conversación (solo se usan con
  `app.evaluation --condensar`).
- `nota`: el principio de la respuesta y lo que conviene revisar. `app.evaluation` la ignora.

No se exporta quién preguntó. Las preguntas pueden contener datos personales: el fichero
debe quedarse en el servidor (p. ej. en `/data`) y borrarse cuando ya no haga falta.

Uso (desde `backend/`, o con `docker compose exec backend`):

    python -m app.eval_export --output /data/eval-preguntas.json
    python -m app.eval_export --chatbot rrhh --dias 30 --maximo 40 --output preguntas.json
"""

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, TextIO

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models import Document, QuestionLog, QuestionStatus, utcnow
from app.db.session import build_engine, build_sessionmaker
from app.evaluation import EvaluationDataset
from app.services.chatbots import ChatbotNotFoundError, chatbot_id_for

DEFAULT_DAYS = 90
DEFAULT_MAX = 50
# Más cortas no suelen ser preguntas sobre los documentos («hola», «gracias»).
MIN_QUESTION_CHARS = 10
# Preguntas anteriores de la conversación que se incluyen como historial.
MAX_HISTORY = 3
ANSWER_CHARS = 200


@dataclass(frozen=True, slots=True)
class ExportStats:
    """Cuántas preguntas se han leído y exportado, y por qué se han descartado las demás."""

    read: int
    exported: int
    repeated: int
    too_short: int


def normalize(question: str) -> str:
    """Clave para detectar preguntas repetidas: sin mayúsculas, signos ni espacios de más."""
    text = re.sub(r"[¿?¡!.,;:«»\"']", " ", question.casefold())
    return " ".join(text.split())


def _sources(row: QuestionLog, existing: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Fuentes propuestas como esperadas y lo que hay que revisar de ellas."""
    shown = row.cited_documents or []
    cited = [s for s in shown if s.get("cited")]
    notes = []
    if not cited and shown:
        notes.append("el asistente no citó ninguna fuente: se proponen las que consultó")
    expected: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None]] = set()
    for source in cited or shown:
        filename, page = source.get("filename"), source.get("page")
        if not filename or (filename, page) in seen:
            continue
        seen.add((filename, page))
        if source.get("document_id") not in existing:
            notes.append(f"el documento «{filename}» ya no está indexado")
            continue
        expected.append({"fichero": filename, "pagina": page} if page else {"fichero": filename})
    return expected, notes


def _note(row: QuestionLog, notes: Sequence[str]) -> str:
    answer = " ".join((row.answer or "").split())
    if len(answer) > ANSWER_CHARS:
        answer = answer[: ANSWER_CHARS - 1].rstrip() + "…"
    parts = [f"Respuesta: {answer}"] if answer else []
    if row.no_info:
        parts.append("el asistente dijo que no tenía la información: revisa si estaba")
    parts += notes
    return " · ".join(parts)


async def export_questions(
    session: AsyncSession, chatbot_id: int, *, days: int, maximum: int
) -> tuple[dict[str, Any], ExportStats]:
    """Conjunto de evaluación (`{"preguntas": [...]}`) con las preguntas respondidas del
    chatbot en los últimos `days` días, las más recientes primero, como mucho `maximum`."""
    since = utcnow() - timedelta(days=days)
    rows = list(
        await session.scalars(
            select(QuestionLog)
            .where(
                QuestionLog.chatbot_id == chatbot_id,
                QuestionLog.asked_at >= since,
                QuestionLog.status == QuestionStatus.OK.value,
                QuestionLog.retrieval_failed.is_(False),
            )
            .order_by(QuestionLog.asked_at.desc(), QuestionLog.id.desc())
        )
    )
    existing = set(
        await session.scalars(select(Document.id).where(Document.chatbot_id == chatbot_id))
    )
    # Preguntas de cada conversación, en orden, para el historial.
    by_conversation: dict[str, list[QuestionLog]] = {}
    for row in sorted(rows, key=lambda r: (r.asked_at, r.id)):
        if row.conversation_id:
            by_conversation.setdefault(row.conversation_id, []).append(row)

    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    repeated = too_short = 0
    for row in rows:
        if len(cases) >= maximum:
            break
        question = row.question.strip()
        if len(question) < MIN_QUESTION_CHARS:
            too_short += 1
            continue
        key = normalize(question)
        if key in seen:
            repeated += 1
            continue
        seen.add(key)
        expected, notes = _sources(row, existing)
        case: dict[str, Any] = {"pregunta": question, "esperado": expected}
        earlier = [
            r.question.strip()
            for r in by_conversation.get(row.conversation_id or "", [])
            if (r.asked_at, r.id) < (row.asked_at, row.id)
        ]
        if earlier:
            case["historial"] = earlier[-MAX_HISTORY:]
        if note := _note(row, notes):
            case["nota"] = note
        cases.append(case)
    dataset = {"preguntas": cases}
    if cases:
        EvaluationDataset.model_validate(dataset)  # el formato que lee app.evaluation
    return dataset, ExportStats(len(rows), len(cases), repeated, too_short)


async def run(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    engine = build_engine(settings.resolved_database_url)
    try:
        async with build_sessionmaker(engine)() as session:
            try:
                chatbot_id = await chatbot_id_for(session, args.chatbot)
            except ChatbotNotFoundError as exc:
                print(exc, file=sys.stderr)
                return 2
            dataset, stats = await export_questions(
                session, chatbot_id, days=args.dias, maximum=args.maximo
            )
    except OperationalError as exc:
        print(
            f"No se puede leer la base de datos ({exc.orig}). En el servidor, ejecútalo en el "
            "contenedor: docker compose exec backend python -m app.eval_export …",
            file=sys.stderr,
        )
        return 2
    finally:
        await engine.dispose()
    if not stats.exported:
        print(f"No hay preguntas respondidas en los últimos {args.dias} días.", file=sys.stderr)
        return 1
    text = json.dumps(dataset, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        out.write(text)
    summary = (
        f"{stats.exported} preguntas exportadas de {stats.read} respondidas en los últimos "
        f"{args.dias} días ({stats.repeated} repetidas, {stats.too_short} demasiado cortas)"
    )
    if args.output:
        summary += f" en {args.output}"
    print(
        f"{summary}. Revisa las fuentes esperadas antes de usarlo con app.evaluation: son las "
        "que citó el asistente.",
        file=sys.stderr,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.eval_export",
        description=(
            "Exporta las preguntas hechas en el chat como borrador del conjunto de evaluación "
            "(app.evaluation)."
        ),
    )
    parser.add_argument(
        "--chatbot", help="identificador del chatbot (por defecto, el predeterminado)"
    )
    parser.add_argument(
        "--dias",
        type=int,
        default=DEFAULT_DAYS,
        help=f"preguntas de los últimos días (por defecto {DEFAULT_DAYS})",
    )
    parser.add_argument(
        "--maximo",
        type=int,
        default=DEFAULT_MAX,
        help=f"como mucho estas preguntas, las más recientes (por defecto {DEFAULT_MAX})",
    )
    parser.add_argument("--output", type=Path, help="fichero JSON (por defecto, la salida)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return asyncio.run(run(args, get_settings(), sys.stdout))


if __name__ == "__main__":
    sys.exit(main())
