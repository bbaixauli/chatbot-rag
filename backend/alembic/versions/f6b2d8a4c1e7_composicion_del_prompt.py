"""composición del prompt: caracteres y dígitos o signos

Revision ID: f6b2d8a4c1e7
Revises: d4b8e2f6a1c9
Create Date: 2026-11-29 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6b2d8a4c1e7"
down_revision: str | Sequence[str] | None = "d4b8e2f6a1c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nulos en las preguntas anteriores: se estimaron sin ponderar los dígitos y signos.
    with op.batch_alter_table("question_log") as batch_op:
        batch_op.add_column(sa.Column("prompt_chars", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("prompt_symbol_chars", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("question_log") as batch_op:
        batch_op.drop_column("prompt_symbol_chars")
        batch_op.drop_column("prompt_chars")
