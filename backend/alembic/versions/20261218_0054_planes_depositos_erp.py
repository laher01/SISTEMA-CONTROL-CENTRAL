"""Planes mensuales de cuentas de depósito (sin movimientos financieros)."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0054"
down_revision: str = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "planes_depositos_erp",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("responsable_id", sa.Uuid(), nullable=False),
        sa.Column("beneficiario_id", sa.Uuid(), nullable=False),
        sa.Column("periodo_mes", sa.Date(), nullable=False),
        sa.Column("moneda", sa.String(3), nullable=False),
        sa.Column(
            "distribucion", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["responsable_id"], ["miembros.id"]),
        sa.ForeignKeyConstraint(["beneficiario_id"], ["miembros.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "responsable_id",
            "beneficiario_id",
            "periodo_mes",
            "moneda",
            name="uq_planes_depositos_periodo",
        ),
    )
    op.create_index("ix_planes_depositos_erp_tenant_id", "planes_depositos_erp", ["tenant_id"])
    op.create_index(
        "ix_planes_depositos_erp_responsable_id", "planes_depositos_erp", ["responsable_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_planes_depositos_erp_responsable_id", table_name="planes_depositos_erp")
    op.drop_index("ix_planes_depositos_erp_tenant_id", table_name="planes_depositos_erp")
    op.drop_table("planes_depositos_erp")
