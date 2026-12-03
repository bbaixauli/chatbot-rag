# ruff: noqa: S608 (SQL fijo, sin datos externos)
"""Migración a varios chatbots (#130), con datos, en SQLite y PostgreSQL."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import TEST_DATABASE_URL

BACKEND_DIR = Path(__file__).resolve().parent.parent
BEFORE = "c5e1a9f3d7b2"
AFTER = "a8d2f6c4e1b9"
DATE = "2026-01-01 00:00:00+00:00"
OWNED = ("documents", "categories", "conversations", "system_prompt_versions", "question_log")
SETTINGS: dict[str, dict[str, Any]] = {
    "appearance": {"app_name": "Asistente municipal"},
    "chat_welcome": {"welcome_message": "Hola", "suggested_questions": ["¿Qué?"]},
    "access": {"anonymous_allowed": True, "private_sessions": True},
    "widget": {"enabled": True, "allowed_origins": ["https://web.org"]},
    "widget_icon": {"content_type": "image/png", "data": "AAAA"},
    "config.rag": {"top_k": 4},
}


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        self.config = Config(str(BACKEND_DIR / "alembic.ini"))
        self.config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        self.config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))

    def upgrade(self, revision: str) -> None:
        command.upgrade(self.config, revision)

    def downgrade(self, revision: str) -> None:
        command.downgrade(self.config, revision)

    def run(self, *statements: str) -> list[Any]:
        """Ejecuta las sentencias y devuelve las filas de la última."""

        async def execute() -> list[Any]:
            engine = create_async_engine(self.url)
            try:
                async with engine.begin() as connection:
                    for statement in statements:
                        # Sin interpretar los «:» de las fechas y el JSON.
                        result = await connection.exec_driver_sql(statement)
                    return [tuple(row) for row in result.all()] if result.returns_rows else []
            finally:
                await engine.dispose()

        return asyncio.run(execute())

    def settings(self) -> dict[str, Any]:
        rows = self.run("SELECT key, CAST(value AS TEXT) FROM app_settings")
        return {key: json.loads(value) for key, value in rows}


@pytest.fixture
def database(tmp_path: Path) -> Database:
    url = TEST_DATABASE_URL or f"sqlite+aiosqlite:///{(tmp_path / 't.db').as_posix()}"
    return Database(url)


def document(document_id: str, sha256: str, **extra: str) -> str:
    columns = "".join(f", {name}" for name in extra)
    values = "".join(f", {value}" for value in extra.values())
    return (
        "INSERT INTO documents (id, filename, title, kind, size_bytes, sha256, status, "
        f"chunk_count, uploaded_by, created_at, updated_at{columns}) VALUES ('{document_id}', "
        f"'a.md', 'A', 'markdown', 1, '{sha256}', 'ready', 3, 'admin', '{DATE}', '{DATE}'{values})"
    )


def seed(database: Database) -> None:
    database.run(
        *(
            f"INSERT INTO app_settings (key, value, updated_by, updated_at) "
            f"VALUES ('{key}', '{json.dumps(value)}', 'admin', '{DATE}')"
            for key, value in SETTINGS.items()
        ),
        f"INSERT INTO categories (name, created_at) VALUES ('Normativa', '{DATE}')",
        document("d1", "s1", category_id="1"),
        "INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
        f"VALUES ('c1', 'anonymous', 'T', '{DATE}', '{DATE}')",
        "INSERT INTO messages (conversation_id, role, content, created_at) "
        f"VALUES ('c1', 'user', 'hola', '{DATE}')",
        "INSERT INTO message_sources (message_id, document_id, number, filename, chunk_index, "
        "score, snippet, cited) VALUES (1, 'd1', 1, 'a.md', 0, 0.5, 'x', TRUE)",
        "INSERT INTO system_prompt_versions (content, created_by, created_at) "
        f"VALUES ('Prompt', 'admin', '{DATE}')",
        "INSERT INTO question_log (asked_at, access_kind, conversation_id, question, status, "
        "no_info, sources_retrieved, sources_cited) "
        f"VALUES ('{DATE}', 'shared', 'c1', 'hola', 'ok', FALSE, 1, 1)",
    )


ADD_CHATBOT = (
    "INSERT INTO chatbots (slug, title, description, enabled, suggested_questions, "
    "anonymous_allowed, updated_by, created_at, updated_at) "
    f"VALUES ('otro', 'Otro', '', TRUE, '[]', FALSE, 'admin', '{DATE}', '{DATE}')"
)


def test_existing_data_goes_to_the_default_chatbot(database: Database) -> None:
    database.upgrade(BEFORE)
    seed(database)

    database.upgrade(AFTER)

    [row] = database.run(
        "SELECT id, slug, title, enabled, welcome_message, CAST(suggested_questions AS TEXT), "
        "anonymous_allowed, CAST(widget AS TEXT), CAST(widget_icon AS TEXT), ldap_group_dn "
        "FROM chatbots"
    )
    assert row[:5] == (1, "general", "Asistente municipal", True, "Hola")
    assert json.loads(row[5]) == ["¿Qué?"]
    assert bool(row[6]) is True
    assert json.loads(row[7]) == SETTINGS["widget"]
    assert json.loads(row[8]) == SETTINGS["widget_icon"]
    assert row[9] is None
    # Lo demás no cambia; las sesiones privadas siguen siendo de toda la aplicación.
    assert database.settings() == {
        "appearance": SETTINGS["appearance"],
        "config.rag": SETTINGS["config.rag"],
        "access": {"private_sessions": True},
    }
    for table in OWNED:
        assert database.run(f"SELECT chatbot_id FROM {table}") == [(1,)]
    # Los enlaces entre tablas se conservan al recrearlas (SQLite).
    assert database.run("SELECT document_id FROM message_sources") == [("d1",)]
    assert database.run("SELECT category_id, chunk_count FROM documents") == [(1, 3)]
    assert database.run("SELECT conversation_id FROM question_log") == [("c1",)]


def test_contents_are_unique_within_each_chatbot(database: Database) -> None:
    database.upgrade(BEFORE)
    seed(database)
    database.upgrade(AFTER)

    # La secuencia de ids sigue tras el predeterminado.
    assert database.run(ADD_CHATBOT, "SELECT id FROM chatbots ORDER BY id") == [(1,), (2,)]
    database.run(
        document("d2", "s1", chatbot_id="2"),
        f"INSERT INTO categories (name, chatbot_id, created_at) VALUES ('Normativa', 2, '{DATE}')",
    )
    with pytest.raises(IntegrityError):
        database.run(document("d3", "s1", chatbot_id="1"))
    with pytest.raises(IntegrityError):
        database.run(
            "INSERT INTO categories (name, chatbot_id, created_at) "
            f"VALUES ('Normativa', 1, '{DATE}')"
        )


def test_downgrade_restores_the_settings_and_can_be_repeated(database: Database) -> None:
    database.upgrade(BEFORE)
    seed(database)
    database.upgrade(AFTER)

    database.downgrade(BEFORE)

    assert database.settings() == SETTINGS
    assert database.run("SELECT id, sha256 FROM documents") == [("d1", "s1")]
    with pytest.raises(IntegrityError):
        database.run(document("d2", "s1"))
    database.upgrade(AFTER)
    assert database.run("SELECT chatbot_id FROM documents") == [(1,)]


def test_downgrade_is_refused_with_several_chatbots(database: Database) -> None:
    database.upgrade(AFTER)
    database.run(ADD_CHATBOT)

    with pytest.raises(RuntimeError, match="varios chatbots"):
        database.downgrade(BEFORE)

    assert database.run("SELECT count(*) FROM chatbots") == [(2,)]


def test_an_empty_database_has_a_default_chatbot(database: Database) -> None:
    database.upgrade(AFTER)

    assert database.run("SELECT id, slug, title, widget FROM chatbots") == [
        (1, "general", "Chatbot RAG", None)
    ]
    assert database.settings() == {}


def test_the_question_log_keeps_the_chatbot_title(database: Database) -> None:
    database.upgrade(BEFORE)
    seed(database)
    database.upgrade("head")
    assert database.run("SELECT chatbot_title FROM question_log") == [("Asistente municipal",)]
    database.downgrade(AFTER)
    database.upgrade("head")
    assert database.run("SELECT chatbot_title FROM question_log") == [("Asistente municipal",)]
