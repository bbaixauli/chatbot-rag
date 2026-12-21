"""Auditoría (#50): avisos, ejecuciones del proceso de revisión y registro completo.

Quién consulta la auditoría queda en el log (trazabilidad, manual de estilos 6.1).
"""

import csv
import io
import logging
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from app.api.chatbots import ChatbotSlug, chatbot_not_found
from app.api.deps import DbSession, GeneralDep
from app.core.auth import AdminUser, AuditorAccessDep
from app.core.runtime_config import GeneralConfig
from app.db.models import AuditAlert, AuditRun, AuditRunStatus, Chatbot, QuestionLog, utcnow
from app.services import dashboard
from app.services.audit import (
    AuditAlreadyRunningError,
    AuditDeps,
    run_in_background,
    send_test_email,
    start_run,
)
from app.services.audit_rules import CATEGORIES, SEVERITIES
from app.services.chatbots import all_chatbots, find_chatbot
from app.services.dashboard import DashboardError, DateRange
from app.services.scope import SearchedIn, SearchRecord, searched_in

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/audit", tags=["audit"])

PAGE_SIZES = (10, 25, 50, 100)
AlertStatus = Literal["new", "reviewed", "dismissed"]


def get_audit(request: Request) -> AuditDeps:
    deps: AuditDeps = request.app.state.audit
    return deps


AuditDepsDep = Annotated[AuditDeps, Depends(get_audit)]


def audit_access(request: Request, auditor: AuditorAccessDep) -> AdminUser:
    """Exige acceso a la auditoría y deja constancia en el log de quién consulta qué."""
    logger.info(
        "Acceso a la auditoría",
        extra={"user_id": auditor.username, "method": request.method, "path": request.url.path},
    )
    return auditor


AuditorDep = Annotated[AdminUser, Depends(audit_access)]


async def audit_chatbot(
    _: AuditorAccessDep, db: DbSession, chatbot: ChatbotSlug = None
) -> int | None:
    """Id del chatbot del parámetro `chatbot`; sin él, nulo: todos."""
    if chatbot is None:
        return None
    found = await find_chatbot(db, chatbot)
    if found is None:
        raise chatbot_not_found()
    return found.id


AuditChatbotDep = Annotated[int | None, Depends(audit_chatbot)]


def _check_size(size: int) -> None:
    if size not in PAGE_SIZES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Tamaño de página no admitido (usa {', '.join(map(str, PAGE_SIZES))})",
        )


def _range(general: GeneralConfig, start: date | None, end: date | None) -> DateRange:
    try:
        return DateRange.parse(start, end, general.zone)
    except DashboardError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


# --- Modelos de salida ---


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    started_at: datetime
    finished_at: datetime | None
    trigger: str
    triggered_by: str | None
    status: str
    reviewed: int
    reviewed_by_model: int
    model_errors: int
    alerts: int
    anonymized: int
    used_model: str | None
    error: str | None
    notification_error: str | None


class SummaryOut(BaseModel):
    new_alerts: int
    new_by_severity: dict[str, int]
    running: RunOut | None
    last_run: RunOut | None


class SearchedInOut(BaseModel):
    source: str
    categories: list[str]
    documents: list[str]
    document_count: int


class EntryOut(BaseModel):
    """Una pregunta del registro, con los datos de auditoría."""

    id: int
    asked_at: datetime
    user_id: str | None
    user_display_name: str | None
    access_kind: str
    client_ip: str | None
    user_agent: str | None
    question: str
    answer: str | None
    status: str
    response_ms: int | None
    model: str | None
    prompt_version_id: int | None
    search_query: str | None
    cited_documents: list[dict[str, Any]] | None
    error_detail: str | None
    # Tamaño del prompt y lo que se quitó para que cupiera (#73).
    prompt_tokens_estimated: int | None = None
    prompt_tokens: int | None = None
    prompt_trim: dict[str, Any] | None = None
    # Según el tokenizador del servidor antes de enviarlo (#104).
    prompt_tokens_tokenizer: int | None = None
    # Falló la búsqueda en la documentación (#95).
    retrieval_failed: bool = False
    # Dónde se buscó, si la búsqueda se limitó a unos documentos o categorías (#58, #85).
    searched_in: SearchedInOut | None = None
    # Título que tenía el chatbot al preguntar.
    chatbot: str | None = None


class AlertOut(BaseModel):
    id: int
    created_at: datetime
    run_id: int
    category: str
    severity: str
    source: str
    reason: str
    excerpt: str | None
    status: AlertStatus
    reviewed_by: str | None
    reviewed_at: datetime | None
    note: str | None
    entry: EntryOut


class AlertPage(BaseModel):
    total: int
    page: int
    size: int
    items: list[AlertOut]


class AlertUpdate(BaseModel):
    status: AlertStatus
    note: str | None = Field(default=None, max_length=2000)


class EntryPage(BaseModel):
    total: int
    page: int
    size: int
    items: list[EntryOut]


def _search_record(row: QuestionLog) -> SearchRecord:
    return (row.id, row.scope_document_ids, row.scope_category_ids, row.scope_source)


async def _searched_in(db: DbSession, rows: Sequence[QuestionLog]) -> dict[int, SearchedIn]:
    return await searched_in(db, [_search_record(row) for row in rows])


def _entry(
    row: QuestionLog, general: GeneralConfig, searched: dict[int, SearchedIn] | None = None
) -> EntryOut:
    where = (searched or {}).get(row.id)
    return EntryOut(
        id=row.id,
        asked_at=dashboard.local_time(row.asked_at, general.zone),
        user_id=row.user_id,
        user_display_name=row.user_display_name,
        access_kind=row.access_kind,
        client_ip=row.client_ip,
        user_agent=row.user_agent,
        question=row.question,
        answer=row.answer,
        status=row.status,
        response_ms=row.response_ms,
        model=row.model,
        prompt_version_id=row.prompt_version_id,
        search_query=row.search_query,
        cited_documents=row.cited_documents,
        error_detail=row.error_detail,
        prompt_tokens_estimated=row.prompt_tokens_estimated,
        prompt_tokens=row.prompt_tokens,
        prompt_trim=row.prompt_trim,
        prompt_tokens_tokenizer=row.prompt_tokens_tokenizer,
        retrieval_failed=row.retrieval_failed,
        searched_in=SearchedInOut(**asdict(where)) if where else None,
        chatbot=row.chatbot_title,
    )


def _alert(
    alert: AuditAlert,
    entry: QuestionLog,
    general: GeneralConfig,
    searched: dict[int, SearchedIn] | None = None,
) -> AlertOut:
    return AlertOut(
        id=alert.id,
        created_at=dashboard.local_time(alert.created_at, general.zone),
        run_id=alert.run_id,
        category=alert.category,
        severity=alert.severity,
        source=alert.source,
        reason=alert.reason,
        excerpt=alert.excerpt,
        status=alert.status,
        reviewed_by=alert.reviewed_by,
        reviewed_at=alert.reviewed_at,
        note=alert.note,
        entry=_entry(entry, general, searched),
    )


# --- Resumen y ejecuciones ---


class AuditChatbotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    title: str


@router.get("/chatbots", response_model=list[AuditChatbotOut])
async def list_chatbots(_: AuditorAccessDep, db: DbSession) -> list[Chatbot]:
    """Chatbots por los que se puede filtrar (un auditor puede no ser administrador)."""
    return await all_chatbots(db)


@router.get("/summary", response_model=SummaryOut)
async def get_summary(_: AuditorDep, db: DbSession) -> SummaryOut:
    by_severity = dict(
        (
            await db.execute(
                select(AuditAlert.severity, func.count())
                .where(AuditAlert.status == "new")
                .group_by(AuditAlert.severity)
            )
        ).all()
    )
    running = await db.scalar(
        select(AuditRun).where(AuditRun.status == AuditRunStatus.RUNNING.value)
    )
    last = await db.scalar(
        select(AuditRun)
        .where(AuditRun.status != AuditRunStatus.RUNNING.value)
        .order_by(AuditRun.id.desc())
        .limit(1)
    )
    return SummaryOut(
        new_alerts=sum(by_severity.values()),
        new_by_severity={s: int(by_severity.get(s, 0)) for s in SEVERITIES},
        running=RunOut.model_validate(running) if running else None,
        last_run=RunOut.model_validate(last) if last else None,
    )


@router.get("/runs", response_model=list[RunOut])
async def list_runs(
    _: AuditorDep, db: DbSession, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[AuditRun]:
    return list(await db.scalars(select(AuditRun).order_by(AuditRun.id.desc()).limit(limit)))


@router.post("/runs", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def run_now(auditor: AuditorDep, deps: AuditDepsDep) -> AuditRun:
    """Lanza la revisión en segundo plano; su estado se consulta en `/runs`."""
    try:
        run = await start_run(deps, "manual", auditor.username)
    except AuditAlreadyRunningError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Ya hay una revisión en curso. Espera a que termine."
        ) from exc
    run_in_background(deps, run.id)
    return run


@router.post("/test-email", status_code=status.HTTP_204_NO_CONTENT)
async def test_email(auditor: AuditorDep, deps: AuditDepsDep) -> Response:
    """Envía un correo de prueba con la configuración de avisos vigente."""
    audit = deps.config.current.audit
    if not audit.smtp_host or not audit.smtp_from or not audit.recipients:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Configura el servidor SMTP, el remitente y los destinatarios antes de probar.",
        )
    try:
        await send_test_email(deps, auditor.username)
    except Exception as exc:
        logger.warning("Falló el correo de prueba de la auditoría: %s", exc)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"No se pudo enviar el correo: {type(exc).__name__}"
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Avisos ---


@router.get("/alerts", response_model=AlertPage)
async def list_alerts(
    _: AuditorDep,
    db: DbSession,
    general: GeneralDep,
    alert_status: Annotated[AlertStatus | None, Query(alias="status")] = None,
    category: Annotated[str | None, Query()] = None,
    severity: Annotated[str | None, Query()] = None,
    chatbot_id: AuditChatbotDep = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query()] = 25,
) -> AlertPage:
    _check_size(size)
    if category is not None and category not in CATEGORIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Categoría no válida")
    if severity is not None and severity not in SEVERITIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Gravedad no válida")
    conditions = [
        condition
        for condition in (
            AuditAlert.status == alert_status if alert_status else None,
            AuditAlert.category == category if category else None,
            AuditAlert.severity == severity if severity else None,
            QuestionLog.chatbot_id == chatbot_id if chatbot_id is not None else None,
        )
        if condition is not None
    ]
    total = await db.scalar(
        select(func.count())
        .select_from(AuditAlert)
        .join(QuestionLog, QuestionLog.id == AuditAlert.question_log_id)
        .where(*conditions)
    )
    rows = (
        await db.execute(
            select(AuditAlert, QuestionLog)
            .join(QuestionLog, QuestionLog.id == AuditAlert.question_log_id)
            .where(*conditions)
            .order_by(AuditAlert.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    searched = await _searched_in(db, [entry for _, entry in rows])
    return AlertPage(
        total=int(total or 0),
        page=page,
        size=size,
        items=[_alert(alert, entry, general, searched) for alert, entry in rows],
    )


@router.patch("/alerts/{alert_id}", response_model=AlertOut)
async def update_alert(
    alert_id: int, body: AlertUpdate, auditor: AuditorDep, db: DbSession, general: GeneralDep
) -> AlertOut:
    alert = await db.get(AuditAlert, alert_id)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Aviso no encontrado")
    alert.status = body.status
    alert.note = (body.note or "").strip() or None
    alert.reviewed_by = None if body.status == "new" else auditor.username
    alert.reviewed_at = None if body.status == "new" else utcnow()
    entry = await db.get(QuestionLog, alert.question_log_id)
    if entry is None:  # no ocurre: la clave foránea borra el aviso con la pregunta
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pregunta no encontrada")
    await db.commit()
    logger.info(
        "Aviso de auditoría actualizado",
        extra={"user_id": auditor.username, "alert_id": alert_id, "status": body.status},
    )
    return _alert(alert, entry, general, await _searched_in(db, [entry]))


# --- Registro completo ---


FromDate = Annotated[date | None, Query(alias="from")]
ToDate = Annotated[date | None, Query(alias="to")]


def _log_conditions(
    rng: DateRange, user: str | None, ip: str | None, chatbot_id: int | None
) -> list[Any]:
    begin, finish = rng.utc_bounds
    conditions: list[Any] = [QuestionLog.asked_at >= begin, QuestionLog.asked_at < finish]
    if user:
        pattern = f"%{user.strip()}%"
        conditions.append(
            or_(QuestionLog.user_id.ilike(pattern), QuestionLog.user_display_name.ilike(pattern))
        )
    if ip:
        conditions.append(QuestionLog.client_ip.like(f"{ip.strip()}%"))
    if chatbot_id is not None:
        conditions.append(QuestionLog.chatbot_id == chatbot_id)
    return conditions


@router.get("/log", response_model=EntryPage)
async def list_log(
    _: AuditorDep,
    db: DbSession,
    general: GeneralDep,
    start: FromDate = None,
    end: ToDate = None,
    user: Annotated[str | None, Query(max_length=255)] = None,
    ip: Annotated[str | None, Query(max_length=45)] = None,
    chatbot_id: AuditChatbotDep = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query()] = 25,
) -> EntryPage:
    """Registro completo con usuario e IP (filtrable por fechas, usuario e IP)."""
    _check_size(size)
    conditions = _log_conditions(_range(general, start, end), user, ip, chatbot_id)
    total = await db.scalar(select(func.count()).select_from(QuestionLog).where(*conditions))
    rows = await db.scalars(
        select(QuestionLog)
        .where(*conditions)
        .order_by(QuestionLog.asked_at.desc(), QuestionLog.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    entries = list(rows)
    searched = await _searched_in(db, entries)
    return EntryPage(
        total=int(total or 0),
        page=page,
        size=size,
        items=[_entry(r, general, searched) for r in entries],
    )


LOG_HEADERS = [
    "Fecha y hora",
    "Usuario",
    "Nombre",
    "Acceso",
    "IP",
    "Navegador",
    "Pregunta",
    "Respuesta",
    "Resultado",
    "Tiempo de respuesta (s)",
    "Modelo",
    "Versión del prompt",
    "Consulta de búsqueda",
    "Documentos",
    "Error",
    "Tokens del prompt (estimados)",
    "Tokens del prompt (servidor)",
    "Tokens del prompt (tokenizador)",
    "Recortes del prompt",
    "Búsqueda limitada a",
    "Chatbot",
]


def _log_row(
    row: QuestionLog, general: GeneralConfig, searched: dict[int, SearchedIn], *, as_text: bool
) -> list[Any]:
    asked = dashboard.local_time(row.asked_at, general.zone)
    documents = ", ".join(
        str(d.get("title") or d.get("filename")) for d in row.cited_documents or []
    )
    safe = dashboard.safe_cell
    return [
        asked.strftime("%d/%m/%Y %H:%M:%S") if as_text else asked.replace(tzinfo=None),
        safe(row.user_id),
        safe(row.user_display_name),
        row.access_kind,
        safe(row.client_ip),
        safe(row.user_agent),
        safe(row.question),
        safe(row.answer),
        dashboard.result_label(row),
        round(row.response_ms / 1000, 2) if row.response_ms is not None else "",
        safe(row.model),
        row.prompt_version_id or "",
        safe(row.search_query),
        safe(documents),
        safe(row.error_detail),
        row.prompt_tokens_estimated if row.prompt_tokens_estimated is not None else "",
        row.prompt_tokens if row.prompt_tokens is not None else "",
        row.prompt_tokens_tokenizer if row.prompt_tokens_tokenizer is not None else "",
        dashboard.trim_label(row.prompt_trim),
        safe(searched[row.id].label) if row.id in searched else "",
        safe(row.chatbot_title),
    ]


async def _log_rows(
    db: DbSession,
    general: GeneralConfig,
    start: date | None,
    end: date | None,
    user: str | None,
    ip: str | None,
    chatbot_id: int | None,
) -> tuple[DateRange, list[QuestionLog]]:
    rng = _range(general, start, end)
    rows = await db.scalars(
        select(QuestionLog)
        .where(*_log_conditions(rng, user, ip, chatbot_id))
        .order_by(QuestionLog.asked_at.desc(), QuestionLog.id.desc())
    )
    return rng, list(rows)


def _download(content: bytes, media_type: str, rng: DateRange, extension: str) -> Response:
    filename = f"auditoria_{rng.start.isoformat()}_{rng.end.isoformat()}.{extension}"
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/log.csv", response_class=Response)
async def export_log_csv(
    _: AuditorDep,
    db: DbSession,
    general: GeneralDep,
    start: FromDate = None,
    end: ToDate = None,
    user: Annotated[str | None, Query(max_length=255)] = None,
    ip: Annotated[str | None, Query(max_length=45)] = None,
    chatbot_id: AuditChatbotDep = None,
) -> Response:
    rng, rows = await _log_rows(db, general, start, end, user, ip, chatbot_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(LOG_HEADERS)
    searched = await _searched_in(db, rows)
    writer.writerows(_log_row(r, general, searched, as_text=True) for r in rows)
    return _download(buffer.getvalue().encode("utf-8"), "text/csv; charset=utf-8", rng, "csv")


@router.get("/log.xlsx", response_class=Response)
async def export_log_xlsx(
    _: AuditorDep,
    db: DbSession,
    general: GeneralDep,
    start: FromDate = None,
    end: ToDate = None,
    user: Annotated[str | None, Query(max_length=255)] = None,
    ip: Annotated[str | None, Query(max_length=45)] = None,
    chatbot_id: AuditChatbotDep = None,
) -> Response:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    rng, rows = await _log_rows(db, general, start, end, user, ip, chatbot_id)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Auditoría"
    sheet.append(LOG_HEADERS)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    searched = await _searched_in(db, rows)
    for row in rows:
        sheet.append(_log_row(row, general, searched, as_text=False))
    for (cell,) in sheet.iter_rows(min_row=2, max_col=1):
        cell.number_format = "dd/mm/yyyy hh:mm:ss"
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _download(
        buffer.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        rng,
        "xlsx",
    )
