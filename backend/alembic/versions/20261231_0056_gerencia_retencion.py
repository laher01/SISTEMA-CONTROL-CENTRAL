"""Pedidos independientes y excepción de retención supervisada."""

import sqlalchemy as sa

from alembic import op

revision: str = "0056_ger"
down_revision: str = "0055"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    with op.batch_alter_table("pedidos_gerencia") as batch:
        batch.drop_constraint("uq_pedidos_gerente_cliente_mes_moneda", type_="unique")
    op.add_column("expedientes", sa.Column("retencion_excepcion_motivo", sa.String(500)))
    op.add_column(
        "expedientes",
        sa.Column(
            "retencion_no_aplica_confirmada",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    # No eliminar excepciones ni pedidos para forzar la reversión.
    conn = op.get_bind()
    duplicados = conn.execute(
        sa.text(
            "SELECT 1 FROM pedidos_gerencia WHERE gerente_id IS NOT NULL "
            "GROUP BY tenant_id, gerente_id, cliente_id, periodo_mes, moneda "
            "HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    excepciones = conn.execute(
        sa.text(
            "SELECT 1 FROM expedientes WHERE retencion_excepcion_motivo IS NOT NULL "
            "OR retencion_no_aplica_confirmada = true LIMIT 1"
        )
    ).first()
    if duplicados or excepciones:
        raise RuntimeError("Reversión requiere restauración supervisada; no se perderán datos")
    with op.batch_alter_table("pedidos_gerencia") as batch:
        batch.create_unique_constraint(
            "uq_pedidos_gerente_cliente_mes_moneda",
            ["tenant_id", "gerente_id", "cliente_id", "periodo_mes", "moneda"],
        )
    op.drop_column("expedientes", "retencion_no_aplica_confirmada")
    op.drop_column("expedientes", "retencion_excepcion_motivo")
