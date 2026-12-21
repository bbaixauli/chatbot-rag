"""orígenes sincronizados de documentos (#179)

Revision ID: b8d4f2a6c3e9
Revises: a6c2e8f4b1d3
Create Date: 2026-12-21 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8d4f2a6c3e9"
down_revision: str | Sequence[str] | None = "a6c2e8f4b1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "document_sources",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("chatbot_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("location", sa.String(length=1024), nullable=False),
        sa.Column("username", sa.String(length=255), nullable=True),
        sa.Column("password", sa.Text(), nullable=True),
        sa.Column("recursive", sa.Boolean(), nullable=False),
        sa.Column("category_mode", sa.String(length=16), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("use_filename", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("interval_hours", sa.Integer(), nullable=False),
        sa.Column("sync_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_stats", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["chatbot_id"], ["chatbots.id"], name="fk_document_sources_chatbot_id_chatbots"
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["categories.id"],
            name="fk_document_sources_category_id_categories",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_sources_chatbot_id", "document_sources", ["chatbot_id"])
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("origin_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("origin_path", sa.String(length=1024), nullable=True))
        batch_op.add_column(sa.Column("origin_version", sa.String(length=255), nullable=True))
        batch_op.create_index(batch_op.f("ix_documents_origin_id"), ["origin_id"])
        batch_op.create_foreign_key(
            "fk_documents_origin_id_document_sources",
            "document_sources",
            ["origin_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_constraint("fk_documents_origin_id_document_sources", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_documents_origin_id"))
        batch_op.drop_column("origin_version")
        batch_op.drop_column("origin_path")
        batch_op.drop_column("origin_id")
    op.drop_index("ix_document_sources_chatbot_id", table_name="document_sources")
    op.drop_table("document_sources")
