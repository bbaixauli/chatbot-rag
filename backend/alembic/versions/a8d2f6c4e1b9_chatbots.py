"""varios chatbots: tabla `chatbots` y a cuál pertenece cada cosa

Crea el chatbot predeterminado con la configuración actual (mensaje inicial, preguntas
sugeridas, acceso anónimo y widget, hasta ahora en `app_settings`) y le asigna todo lo que
hay: documentos, categorías, conversaciones, versiones del prompt y registro de preguntas.

Revision ID: a8d2f6c4e1b9
Revises: c5e1a9f3d7b2
Create Date: 2026-12-03 19:00:00.000000

"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8d2f6c4e1b9"
down_revision: str | Sequence[str] | None = "c5e1a9f3d7b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tablas cuyas filas pertenecen siempre a un chatbot.
OWNED = ("documents", "categories", "conversations", "system_prompt_versions")
# Restricciones UNIQUE creadas sin nombre: PostgreSQL les pone uno; en SQLite se les da este
# al leer la tabla para poder quitarlas.
SQLITE_NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}
UNIQUE = (("documents", "sha256"), ("categories", "name"))

settings_table = sa.table(
    "app_settings",
    sa.column("key", sa.String),
    sa.column("value", sa.JSON),
    sa.column("updated_by", sa.String),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)
chatbots_table = sa.table(
    "chatbots",
    sa.column("id", sa.Integer),
    sa.column("slug", sa.String),
    sa.column("title", sa.String),
    sa.column("description", sa.Text),
    sa.column("enabled", sa.Boolean),
    sa.column("welcome_message", sa.Text),
    sa.column("suggested_questions", sa.JSON),
    sa.column("anonymous_allowed", sa.Boolean),
    sa.column("widget", sa.JSON(none_as_null=True)),
    sa.column("widget_icon", sa.JSON(none_as_null=True)),
    sa.column("updated_by", sa.String),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)


def _old_unique_name(table: str, column: str) -> str:
    if op.get_bind().dialect.name == "postgresql":
        return f"{table}_{column}_key"
    return f"uq_{table}_{column}"


def _setting(key: str) -> dict[str, Any] | None:
    value = op.get_bind().scalar(
        sa.select(settings_table.c.value).where(settings_table.c.key == key)
    )
    return value if isinstance(value, dict) else None


def _delete_settings(*keys: str) -> None:
    op.execute(settings_table.delete().where(settings_table.c.key.in_(keys)))


def _put_setting(key: str, value: dict[str, Any], author: str, now: datetime) -> None:
    op.execute(settings_table.delete().where(settings_table.c.key == key))
    op.execute(
        settings_table.insert().values(key=key, value=value, updated_by=author, updated_at=now)
    )


def _create_default_chatbot() -> int:
    bind = op.get_bind()
    appearance = _setting("appearance") or {}
    welcome = _setting("chat_welcome") or {}
    access = _setting("access") or {}
    now = datetime.now(UTC)
    # Sin indicar el id: con la tabla vacía es 1 y la secuencia de PostgreSQL avanza.
    bind.execute(
        chatbots_table.insert().values(
            slug="general",
            title=str(appearance.get("app_name") or "Chatbot RAG")[:100],
            description="",
            enabled=True,
            welcome_message=welcome.get("welcome_message") or None,
            suggested_questions=welcome.get("suggested_questions") or [],
            anonymous_allowed=access.get("anonymous_allowed") is True,
            widget=_setting("widget"),
            widget_icon=_setting("widget_icon"),
            updated_by="migración",
            created_at=now,
            updated_at=now,
        )
    )
    _delete_settings("chat_welcome", "widget", "widget_icon")
    if access:
        # Las sesiones privadas siguen siendo de toda la aplicación.
        op.execute(
            settings_table.update()
            .where(settings_table.c.key == "access")
            .values(value={"private_sessions": access.get("private_sessions") is True})
        )
    chatbot_id = bind.scalar(sa.select(chatbots_table.c.id))
    assert isinstance(chatbot_id, int)  # noqa: S101
    return chatbot_id


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "chatbots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("slug", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("welcome_message", sa.Text(), nullable=True),
        sa.Column("suggested_questions", sa.JSON(), nullable=False),
        sa.Column("anonymous_allowed", sa.Boolean(), nullable=False),
        sa.Column("ldap_group_dn", sa.String(length=1000), nullable=True),
        sa.Column("widget", sa.JSON(), nullable=True),
        sa.Column("widget_icon", sa.JSON(), nullable=True),
        sa.Column("updated_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug", name="uq_chatbots_slug"),
    )
    chatbot_id = _create_default_chatbot()

    unique = dict(UNIQUE)
    for table in (*OWNED, "question_log"):
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(sa.Column("chatbot_id", sa.Integer(), nullable=True))
        op.execute(
            sa.text(f"UPDATE {table} SET chatbot_id = :id").bindparams(id=chatbot_id)  # noqa: S608
        )
        with op.batch_alter_table(table, naming_convention=SQLITE_NAMING) as batch_op:
            batch_op.create_index(batch_op.f(f"ix_{table}_chatbot_id"), ["chatbot_id"])
            batch_op.create_foreign_key(
                f"fk_{table}_chatbot_id_chatbots",
                "chatbots",
                ["chatbot_id"],
                ["id"],
                # El registro se conserva aunque se borre el chatbot.
                ondelete="SET NULL" if table == "question_log" else None,
            )
            if table in OWNED:
                batch_op.alter_column("chatbot_id", existing_type=sa.Integer(), nullable=False)
            if table in unique:
                column = unique[table]
                batch_op.drop_constraint(_old_unique_name(table, column), type_="unique")
                batch_op.create_unique_constraint(
                    f"uq_{table}_chatbot_id_{column}", ["chatbot_id", column]
                )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    rows = bind.execute(sa.select(chatbots_table)).mappings().all()
    if len(rows) > 1:
        raise RuntimeError(
            "Hay varios chatbots: la versión anterior mezclaría sus documentos y conversaciones. "
            "Restaura una copia de seguridad anterior."
        )
    unique = dict(UNIQUE)
    for table in (*OWNED, "question_log"):
        with op.batch_alter_table(table) as batch_op:
            if table in unique:
                column = unique[table]
                batch_op.drop_constraint(f"uq_{table}_chatbot_id_{column}", type_="unique")
                batch_op.create_unique_constraint(_old_unique_name(table, column), [column])
            batch_op.drop_constraint(f"fk_{table}_chatbot_id_chatbots", type_="foreignkey")
            batch_op.drop_index(batch_op.f(f"ix_{table}_chatbot_id"))
            batch_op.drop_column("chatbot_id")

    for row in rows:
        now, author = datetime.now(UTC), row["updated_by"]
        if row["welcome_message"] or row["suggested_questions"]:
            value = {
                "welcome_message": row["welcome_message"],
                "suggested_questions": row["suggested_questions"],
            }
            _put_setting("chat_welcome", value, author, now)
        access = _setting("access")
        if access is not None or row["anonymous_allowed"]:
            value = {**(access or {}), "anonymous_allowed": bool(row["anonymous_allowed"])}
            _put_setting("access", value, author, now)
        for key in ("widget", "widget_icon"):
            if row[key] is not None:
                _put_setting(key, row[key], author, now)
    op.drop_table("chatbots")
