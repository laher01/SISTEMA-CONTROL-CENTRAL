"""Memoria privada del diálogo, no autoridad para acceder a registros."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import ConversacionNexus
from app.security import ContextoAcceso

VIGENCIA = timedelta(hours=2)


def cargar(
    session: Session, auth: ContextoAcceso, identidad: uuid.UUID | None
) -> ConversacionNexus:
    ahora = datetime.now(UTC)
    # Ámbito exacto, incluyendo el rol y las identidades efectivas. Nunca se acepta
    # el historial del navegador como evidencia de una autorización.
    alcance = ":".join(
        str(valor) for valor in (auth.rol, auth.miembro_id, auth.usuario_id, auth.gestor_id)
    )
    actor = (
        ConversacionNexus.tenant_id == auth.tenant_id,
        ConversacionNexus.cuenta_id == auth.cuenta_id,
        ConversacionNexus.alcance == alcance,
    )
    # Limpieza únicamente de conversaciones caducadas del tenant activo.
    session.execute(
        delete(ConversacionNexus).where(
            ConversacionNexus.tenant_id == auth.tenant_id,
            ConversacionNexus.expira_at <= ahora,
        )
    )
    if identidad:
        memoria = session.scalar(
            select(ConversacionNexus)
            .where(*actor, ConversacionNexus.id == identidad, ConversacionNexus.expira_at > ahora)
            .with_for_update()
        )
        if memoria:
            memoria.expira_at = ahora + VIGENCIA
            return memoria
    # El servidor asigna el identificador: un UUID desconocido no se reutiliza.
    memoria = ConversacionNexus(
        id=uuid.uuid4(),
        tenant_id=auth.tenant_id,
        cuenta_id=auth.cuenta_id,
        alcance=alcance,
        expira_at=ahora + VIGENCIA,
        estado={},
    )
    session.add(memoria)
    return memoria
