"""título del chatbot en el registro de preguntas

Se copia para que el registro siga indicando de qué chatbot era una pregunta aunque se borre.

Revision ID: b4c8e1f7a3d2
Revises: a8d2f6c4e1b9
Create Date: 2026-12-04 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4c8e1f7a3d2"
down_revision: str | Sequence[str] | None = "a8d2f6c4e1b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("question_log") as batch_op:
        batch_op.add_column(sa.Column("chatbot_title", sa.String(length=100), nullable=True))
    op.execute(
        "UPDATE question_log SET chatbot_title = "
        "(SELECT title FROM chatbots WHERE chatbots.id = question_log.chatbot_id)"
    )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("question_log") as batch_op:
        batch_op.drop_column("chatbot_title")
