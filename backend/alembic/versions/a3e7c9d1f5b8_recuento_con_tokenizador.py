"""tokens del prompt según el tokenizador del servidor

Revision ID: a3e7c9d1f5b8
Revises: f6b2d8a4c1e7
Create Date: 2026-12-01 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3e7c9d1f5b8"
down_revision: str | Sequence[str] | None = "f6b2d8a4c1e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("question_log") as batch_op:
        batch_op.add_column(sa.Column("prompt_tokens_tokenizer", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("question_log") as batch_op:
        batch_op.drop_column("prompt_tokens_tokenizer")
