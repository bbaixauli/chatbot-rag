"""resumen de los documentos generado por el modelo

Revision ID: c5e1a9f3d7b2
Revises: b9d3f7a2e6c4
Create Date: 2026-12-02 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5e1a9f3d7b2"
down_revision: str | Sequence[str] | None = "b9d3f7a2e6c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("summary", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("summary_key", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("summary_error", sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("summary_error")
        batch_op.drop_column("summary_key")
        batch_op.drop_column("summary")
