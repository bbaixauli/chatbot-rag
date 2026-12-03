"""Reindexar no estropea lo ya indexado: fallos y trabajos simultáneos del mismo documento."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import update

from app.db.models import DEFAULT_CHATBOT_ID, Document, DocumentStatus
from app.services.documents import BytesReader, DocumentService
from app.services.embeddings import EmbeddingError
from app.services.tasks import InProcessTaskRunner
from app.services.vectorstore import StoredChunk
from tests.factories import MARKDOWN


@pytest.fixture
def service(app: FastAPI) -> DocumentService:
    documents: DocumentService = app.state.documents
    return documents


@pytest.fixture
async def document_id(app: FastAPI, service: DocumentService) -> str:
    """Documento ya indexado."""
    result = await service.upload(
        "guia.md", BytesReader(MARKDOWN.encode()), "admin", chatbot_id=DEFAULT_CHATBOT_ID
    )
    await app.state.tasks.drain()
    document = await current(service, result.document.id)
    assert document.status == DocumentStatus.READY.value
    return document.id


async def current(service: DocumentService, document_id: str) -> Document:
    document = await service.get(document_id)
    assert document is not None
    return document


async def chunks(app: FastAPI, document_id: str) -> list[StoredChunk]:
    stored: list[StoredChunk] = await app.state.vector_store.document_chunks(document_id)
    return stored


def break_embeddings(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, error: Exception | None = None
) -> None:
    async def fail(texts: Sequence[str]) -> list[list[float]]:
        raise error or EmbeddingError("servicio caído")

    monkeypatch.setattr(app.state.embeddings, "embed", fail)


def on_embed(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, hook: Callable[[int], Awaitable[None]]
) -> None:
    """Ejecuta `hook(n)` antes del cálculo de embeddings n-ésimo (desde 1)."""
    original = app.state.embeddings.embed
    calls = 0

    async def embed(texts: Sequence[str]) -> list[list[float]]:
        nonlocal calls
        calls += 1
        await hook(calls)
        vectors: list[list[float]] = await original(texts)
        return vectors

    monkeypatch.setattr(app.state.embeddings, "embed", embed)


def other_process(app: FastAPI) -> DocumentService:
    """El mismo servicio en otro proceso (otro worker)."""
    return DocumentService(
        app.state.sessionmaker,
        app.state.settings,
        app.state.embeddings,
        app.state.vector_store,
        InProcessTaskRunner(),
        app.state.config,
    )


@pytest.mark.parametrize("error", [EmbeddingError("servicio caído"), RuntimeError("inesperado")])
async def test_a_failed_reindex_keeps_the_previous_index(
    app: FastAPI,
    service: DocumentService,
    document_id: str,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    before = await current(service, document_id)
    stored = await chunks(app, document_id)

    with monkeypatch.context() as patch:
        break_embeddings(patch, app, error)
        await service.reindex(document_id)
        await app.state.tasks.drain()

    after = await current(service, document_id)
    assert await chunks(app, document_id) == stored
    # Se sigue pudiendo buscar en él, con el error a la vista y pendiente de reindexar.
    assert after.status == DocumentStatus.READY.value
    assert after.error
    assert after.chunk_count == before.chunk_count
    assert after.embedding_model == before.embedding_model
    assert await service.outdated_ids() == {document_id}
    assert (await service.stats()).outdated == 1

    assert await service.reindex_outdated() == 1
    await app.state.tasks.drain()
    repaired = await current(service, document_id)
    assert (repaired.status, repaired.error) == (DocumentStatus.READY.value, None)
    assert await service.outdated_ids() == set()


async def test_an_unreadable_document_leaves_the_index(
    app: FastAPI, service: DocumentService, document_id: str
) -> None:
    """Si el original ya no se puede leer, no se responde con su versión anterior."""
    service.file_path(await current(service, document_id)).write_text("", encoding="utf-8")
    await service.process(document_id)

    failed = await current(service, document_id)
    assert (failed.status, failed.chunk_count) == (DocumentStatus.ERROR.value, 0)
    assert await chunks(app, document_id) == []


async def test_failing_after_emptying_the_index_is_an_error(
    app: FastAPI, service: DocumentService, document_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """«Reindexar todo» vacía el índice: no queda versión anterior que conservar."""
    break_embeddings(monkeypatch, app)
    await service.reindex_all()
    await app.state.tasks.drain()

    failed = await current(service, document_id)
    assert (failed.status, failed.chunk_count) == (DocumentStatus.ERROR.value, 0)


async def test_an_unreachable_index_does_not_leave_the_document_processing(
    app: FastAPI, service: DocumentService, document_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: Any) -> None:
        raise ConnectionError("índice caído")

    monkeypatch.setattr(app.state.vector_store, "add", fail)
    monkeypatch.setattr(app.state.vector_store, "delete_document", fail)
    async with app.state.sessionmaker() as session:  # sin versión anterior
        await session.execute(update(Document).values(chunk_count=0))
        await session.commit()
    await service.process(document_id)

    assert (await current(service, document_id)).status == DocumentStatus.ERROR.value


async def test_a_request_during_a_job_stays_pending(
    app: FastAPI, service: DocumentService, document_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El trabajo en curso no da por atendida una petición posterior a su comienzo."""
    queued: list[str] = []

    async def enqueue(_: str, argument: str, version: str | None = None) -> None:
        queued.append(argument)

    monkeypatch.setattr(app.state.tasks, "enqueue", enqueue)

    async def hook(call: int) -> None:
        if call == 1:
            await service.reindex(document_id)

    on_embed(monkeypatch, app, hook)
    await service.process(document_id)

    assert queued == [document_id]
    assert (await current(service, document_id)).status == DocumentStatus.PENDING.value
    await service.process(document_id)
    assert (await current(service, document_id)).status == DocumentStatus.READY.value


@pytest.mark.parametrize("fails", [False, True])
async def test_a_late_job_does_not_overwrite_a_newer_one(
    app: FastAPI,
    service: DocumentService,
    document_id: str,
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    """Otro worker indexa una versión nueva mientras el primero calcula la anterior."""
    path = service.file_path(await current(service, document_id))

    async def hook(call: int) -> None:
        if call == 1:
            path.write_text("# Nueva\n\nContenido nuevo.", encoding="utf-8")
            await other_process(app).process(document_id)
            if fails:
                raise EmbeddingError("servicio caído")

    on_embed(monkeypatch, app, hook)
    await service.process(document_id)

    stored = await chunks(app, document_id)
    document = await current(service, document_id)
    assert "Contenido nuevo" in " ".join(c.text for c in stored)
    assert "vacaciones" not in " ".join(c.text for c in stored)
    assert (document.status, document.error) == (DocumentStatus.READY.value, None)
    assert document.chunk_count == len(stored)


async def test_jobs_of_a_document_run_one_at_a_time_in_a_process(
    app: FastAPI, service: DocumentService, document_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = peak = 0
    original = service._process

    async def process(document_id: str) -> None:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0)
        await original(document_id)
        running -= 1

    monkeypatch.setattr(service, "_process", process)
    await asyncio.gather(*(service.process(document_id) for _ in range(3)))

    assert peak == 1
    assert (await current(service, document_id)).status == DocumentStatus.READY.value


async def test_a_document_deleted_during_a_job_is_not_indexed(
    app: FastAPI, service: DocumentService, document_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hook(call: int) -> None:
        if call == 1:
            await service.delete(document_id)

    on_embed(monkeypatch, app, hook)
    await service.process(document_id)

    assert await chunks(app, document_id) == []
