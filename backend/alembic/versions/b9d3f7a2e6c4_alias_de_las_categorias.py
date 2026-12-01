"""otros nombres de las categorías

Revision ID: b9d3f7a2e6c4
Revises: a3e7c9d1f5b8
Create Date: 2026-12-01 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9d3f7a2e6c4"
down_revision: str | Sequence[str] | None = "a3e7c9d1f5b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("categories") as batch_op:
        batch_op.add_column(sa.Column("aliases", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("categories") as batch_op:
        batch_op.drop_column("aliases")
