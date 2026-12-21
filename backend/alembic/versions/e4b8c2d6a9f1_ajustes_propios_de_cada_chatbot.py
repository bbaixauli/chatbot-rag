"""ajustes propios de cada chatbot (#163)

Revision ID: e4b8c2d6a9f1
Revises: d7e3a9c5f1b6
Create Date: 2026-12-21 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4b8c2d6a9f1"
down_revision: str | Sequence[str] | None = "d7e3a9c5f1b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("chatbots") as batch_op:
        batch_op.add_column(sa.Column("overrides", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("chatbots") as batch_op:
        batch_op.drop_column("overrides")
