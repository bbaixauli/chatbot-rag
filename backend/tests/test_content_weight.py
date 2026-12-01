"""Estimación de tokens según el contenido: los dígitos y signos pesan más (#103)."""

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.runtime_config import StaticConfig
from app.db.models import QuestionLog
from app.services.embeddings import FakeEmbeddings
from app.services.ingestion.chunker import Chunk
from app.services.llm import ChatMessage
from app.services.prompt_budget import (
    MESSAGE_OVERHEAD_TOKENS,
    TokenEstimator,
    estimate_tokens,
    prompt_composition,
)
from app.services.rag import (
    FULL_DOCUMENT_NOTE,
    SOURCE_OVERHEAD_CHARS,
    Retriever,
    full_document_sources,
    sources_chars,
    sources_weighted_chars,
)
from app.services.text_weight import (
    SYMBOL_WEIGHT,
    symbol_chars,
    weighted_chars,
    weighted_length,
)
from app.services.vectorstore import ChromaVectorStore
from tests.conftest import ScriptedLLM

PROSE = "Los empleados tienen derecho a vacaciones anuales retribuidas según el convenio."
# Una fila de hoja de cálculo tal como se indexa («Cabecera: valor; …»).
ROW = "Fecha: 01/02/2026; Importe: 1.253,34; Código: NOR-013; IVA: 21 %; Cuenta: 4300"


# --- Longitud ponderada ---------------------------------------------------------------------


def test_digits_and_signs_weigh_more_than_letters() -> None:
    assert symbol_chars("") == 0
    # Letras (también con tilde o eñe), espacios y «_» no son signos.
    assert symbol_chars("Año útil\tdel_niño\n") == 0
    assert symbol_chars("NOR-013, 53,34 €") == 11
    assert weighted_length("abc") == 3
    assert weighted_length("a1.") == 1 + 2 * SYMBOL_WEIGHT
    assert weighted_chars(10, 4, weight=1) == 10
    assert weighted_chars(10, 4, weight=2.5) == 16


def test_numeric_text_is_estimated_higher_than_prose_of_the_same_length() -> None:
    row, prose = ROW, PROSE[: len(ROW)]
    assert len(row) == len(prose)

    assert estimate_tokens(row) > estimate_tokens(prose)
    # La prosa sin cifras se estima como antes: sus caracteres entre 3,5.
    assert estimate_tokens("a" * 35) == 10
    # También con otros caracteres por token (calibrados o fijos, #102).
    estimator = TokenEstimator(2.8)
    assert estimator.estimate_tokens(row) > estimator.estimate_tokens(prose)
    assert estimator.message_tokens(ChatMessage("user", row)) == (
        estimator.estimate_tokens(row) + MESSAGE_OVERHEAD_TOKENS
    )


def test_prompt_composition() -> None:
    messages = [ChatMessage("system", "Hola."), ChatMessage("user", "¿Y el NOR-013?")]

    assert prompt_composition(messages) == (19, 7)
    assert prompt_composition([]) == (0, 0)


# --- Presupuesto de la recuperación ---------------------------------------------------------

# Filas de la misma longitud y con las mismas cifras y signos: da igual cuál se recupere.
ROWS = [Chunk(i, f"Fila {i}: " + " ".join([ROW] * 3), 1, None) for i in range(3)]
LENGTH = len(ROWS[0].text)
WEIGHTED = weighted_length(ROWS[0].text)


@pytest.fixture
async def store(tmp_path: Path) -> ChromaVectorStore:
    store = ChromaVectorStore(tmp_path / "chroma")
    texts = [c.text for c in ROWS]
    await store.add("d1", "gastos.xlsx", ROWS, await FakeEmbeddings().embed(texts))
    return store


def _retriever(store: ChromaVectorStore, **overrides: Any) -> Retriever:
    settings = Settings(
        **{
            "rag_min_score": 0,
            "rag_scoped_min_score": 0,
            "rag_full_document_max_chars": 0,
            "rag_neighbor_chunks": 0,
            **overrides,
        }
    )
    return Retriever(FakeEmbeddings(), store, StaticConfig.from_settings(settings))


async def test_tabular_fragments_are_budgeted_by_their_weighted_length(
    store: ChromaVectorStore,
) -> None:
    assert WEIGHTED > LENGTH + 10
    # Con los caracteres sin ponderar cabrían dos filas; ponderadas, solo una.
    budget = 2 * (LENGTH + SOURCE_OVERHEAD_CHARS) + 5

    retrieval = await _retriever(store).retrieve_within("importe", ["d1"], budget)

    assert len(retrieval.sources) == 1
    assert retrieval.dropped == 2
    room = 2 * (WEIGHTED + SOURCE_OVERHEAD_CHARS)
    assert len((await _retriever(store).retrieve_within("importe", ["d1"], room)).sources) == 2


async def test_without_a_window_the_context_limit_is_still_in_characters(
    store: ChromaVectorStore,
) -> None:
    # Sin la ventana del modelo, el máximo de contexto de la configuración sigue siendo de
    # caracteres: caben las dos filas aunque ponderadas lo superen.
    limit = 2 * LENGTH + 20
    assert limit < 2 * WEIGHTED
    retriever = _retriever(store, rag_max_context_chars=limit)

    assert len((await retriever.retrieve_within("importe", ["d1"])).sources) == 2


async def test_a_tabular_whole_document_that_only_fits_unweighted_is_not_sent(
    store: ChromaVectorStore,
) -> None:
    retriever = _retriever(store, rag_full_document_max_chars=10_000)
    full = await full_document_sources(store, "d1", 10_000)
    assert full is not None
    unweighted = sources_chars(full) + len(FULL_DOCUMENT_NOTE)
    needed = sources_weighted_chars(full) + weighted_length(FULL_DOCUMENT_NOTE)
    assert needed > unweighted

    # Antes se habría enviado completo y el chat lo habría tenido que recortar.
    skipped = await retriever.retrieve_within("importe", ["d1"], unweighted)
    assert skipped.full_document_skipped
    assert not any(source.full_document for source in skipped.sources)

    whole = await retriever.retrieve_within("importe", ["d1"], needed)
    assert all(source.full_document for source in whole.sources)


async def test_neighbors_are_budgeted_by_their_weighted_length(store: ChromaVectorStore) -> None:
    retriever = _retriever(store, rag_neighbor_chunks=1, rag_top_k=1)
    # Sin ponderar, cabría un vecino; ponderado, no.
    tight = SOURCE_OVERHEAD_CHARS + WEIGHTED + LENGTH + 5

    [alone] = (await retriever.retrieve_within("importe", ["d1"], tight)).sources
    assert alone.match_text is None

    room = SOURCE_OVERHEAD_CHARS + 3 * WEIGHTED
    [passage] = (await retriever.retrieve_within("importe", ["d1"], room)).sources
    assert passage.match_text is not None


# --- Registro -------------------------------------------------------------------------------


async def test_the_chat_records_the_prompt_composition(
    app: FastAPI, client: AsyncClient, llm: ScriptedLLM
) -> None:
    question = "¿Cuánto es la dieta del NOR-013 en 2026?"

    response = await client.post("/api/v1/chat", json={"message": question})

    assert response.status_code == 200
    async with app.state.sessionmaker() as session:
        row = (await session.scalars(select(QuestionLog))).one()
    [prompt] = llm.calls
    assert (row.prompt_chars, row.prompt_symbol_chars) == prompt_composition(prompt)
    assert row.prompt_symbol_chars is not None
    assert row.prompt_symbol_chars >= symbol_chars(question)
