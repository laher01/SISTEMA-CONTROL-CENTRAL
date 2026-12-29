"""Perfiles y evidencias de aprendizaje documental, aislados por tenant."""

import sqlalchemy as sa

from alembic import op

revision: str = "0055"
down_revision: str = "0054"
branch_labels = None
depends_on = None


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "perfiles_documentales_nexus",
        *_base(),
        sa.Column("huella", sa.String(64), nullable=False),
        sa.Column("tipo_documento", sa.String(6), nullable=False),
        sa.Column("campo", sa.String(40), nullable=False),
        sa.Column("regla", sa.String(80), nullable=False),
        sa.Column("estado", sa.String(20), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.UniqueConstraint("tenant_id", "huella", "campo"),
        sa.UniqueConstraint("tenant_id", "id"),
    )
    op.create_index(
        "ix_perfiles_documentales_nexus_tenant_id", "perfiles_documentales_nexus", ["tenant_id"]
    )
    op.create_table(
        "muestras_perfil_nexus",
        *_base(),
        sa.Column("perfil_id", sa.Uuid(), nullable=False),
        sa.Column("documento_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("hash_identidad", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(
            ["tenant_id", "perfil_id"],
            ["perfiles_documentales_nexus.tenant_id", "perfiles_documentales_nexus.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tenant_id", "perfil_id", "hash_identidad"),
        sa.UniqueConstraint("tenant_id", "perfil_id", "sha256"),
        sa.UniqueConstraint("tenant_id", "perfil_id", "documento_id"),
    )
    op.create_index("ix_muestras_perfil_nexus_tenant_id", "muestras_perfil_nexus", ["tenant_id"])
    op.create_index("ix_muestras_perfil_nexus_perfil_id", "muestras_perfil_nexus", ["perfil_id"])


def downgrade() -> None:
    op.drop_table("muestras_perfil_nexus")
    op.drop_table("perfiles_documentales_nexus")
