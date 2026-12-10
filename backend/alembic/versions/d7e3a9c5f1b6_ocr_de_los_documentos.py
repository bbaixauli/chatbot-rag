"""OCR de los documentos (#142)

Páginas con poco texto, texto reconocido con su clave y fallo de la última vez. La firma del
preprocesado se amplía: con el OCR ya no cabe en 64 caracteres.

Revision ID: d7e3a9c5f1b6
Revises: b4c8e1f7a3d2
Create Date: 2026-12-10 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7e3a9c5f1b6"
down_revision: str | Sequence[str] | None = "b4c8e1f7a3d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("ocr_pages", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("ocr_text", sa.JSON(none_as_null=True), nullable=True))
        batch_op.add_column(sa.Column("ocr_key", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("ocr_error", sa.Text(), nullable=True))
        batch_op.alter_column(
            "preprocessing",
            existing_type=sa.String(length=64),
            type_=sa.String(length=128),
            existing_nullable=True,
        )


def downgrade() -> None:
    """Downgrade schema."""
    # Las firmas que no caben quedan vacías: esos documentos cuentan como desactualizados.
    op.execute("UPDATE documents SET preprocessing = NULL WHERE length(preprocessing) > 64")
    with op.batch_alter_table("documents") as batch_op:
        batch_op.alter_column(
            "preprocessing",
            existing_type=sa.String(length=128),
            type_=sa.String(length=64),
            existing_nullable=True,
        )
        batch_op.drop_column("ocr_error")
        batch_op.drop_column("ocr_key")
        batch_op.drop_column("ocr_text")
        batch_op.drop_column("ocr_pages")
