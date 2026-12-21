"""historial de la configuración (#165)

Revision ID: a6c2e8f4b1d3
Revises: e4b8c2d6a9f1
Create Date: 2026-12-21 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a6c2e8f4b1d3"
down_revision: str | Sequence[str] | None = "e4b8c2d6a9f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # La primera versión de cada grupo la crea la aplicación al arrancar, con lo guardado.
    op.create_table(
        "config_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("group", sa.String(length=32), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_config_versions_group_id", "config_versions", ["group", "id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_config_versions_group_id", table_name="config_versions")
    op.drop_table("config_versions")
