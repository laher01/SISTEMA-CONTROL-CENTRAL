"""Memoria de conversación independiente; no altera tablas fiscales."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0057_nexus"
down_revision: str = "0056_ger"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "conversaciones_nexus",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("cuenta_id", sa.Uuid(), nullable=False),
        sa.Column("alcance", sa.String(180), nullable=False),
        sa.Column("expira_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "estado", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["cuenta_id"], ["cuentas_acceso.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_conversaciones_nexus_tenant_id", "conversaciones_nexus", ["tenant_id"])
    op.create_index("ix_conversaciones_nexus_expira_at", "conversaciones_nexus", ["expira_at"])
    op.create_index(
        "ix_nexus_conversacion_actor", "conversaciones_nexus", ["tenant_id", "cuenta_id", "alcance"]
    )


def downgrade() -> None:
    op.drop_table("conversaciones_nexus")
