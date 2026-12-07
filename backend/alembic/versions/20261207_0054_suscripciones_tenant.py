"""Fechas de prueba y activación de suscripción por tenant."""

import sqlalchemy as sa

from alembic import op

revision: str = "0054"
down_revision: str = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("prueba_hasta", sa.Date(), nullable=True))
    op.add_column("tenants", sa.Column("suscripcion_activada", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("tenants", "suscripcion_activada")
    op.drop_column("tenants", "prueba_hasta")
