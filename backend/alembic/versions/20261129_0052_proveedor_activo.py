"""Estado operativo independiente del proveedor."""

import sqlalchemy as sa

from alembic import op

revision: str = "0052"
down_revision: str = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "empresas",
        sa.Column("proveedor_activo", sa.Boolean(), server_default=sa.true(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("empresas", "proveedor_activo")
