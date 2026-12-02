"""Fecha de inscripción en el RUC consultada a demanda."""

import sqlalchemy as sa

from alembic import op

revision: str = "0053"
down_revision: str = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("empresas", sa.Column("fecha_inscripcion", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("empresas", "fecha_inscripcion")
