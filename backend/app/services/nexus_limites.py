"""Reserva de intentos externos; no almacena mensajes, claves ni documentos."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Auditoria
from app.security import ContextoAcceso
from app.services import auditoria

ACCION = "NEXUS_LLM_INTENTO"
# Espacio dedicado a NEXUS; serializa solo el conteo y la reserva, no la llamada HTTPS.
_LOCK = 0x4E45585553


def disponible(settings: Settings) -> bool:
    """El límite cero permite detener el consumo sin alterar el motor local."""
    return bool(
        settings.nexus_llm_url
        and settings.nexus_llm_permitir_texto
        and settings.nexus_llm_max_intentos_dia > 0
        and settings.nexus_llm_max_intentos_tenant_dia > 0
    )


def reservar_intento(
    session: Session,
    settings: Settings,
    auth: ContextoAcceso,
    bytes_entrada: int,
    max_salida: int,
) -> bool:
    """Con PostgreSQL reserva y confirma antes del HTTP, incluso si este falla.

    El límite es de intentos por día UTC, no una garantía de precio del proveedor.
    La reserva se consume también ante timeout, error o caída del proceso.
    """
    if not disponible(settings):
        return False
    bind = session.get_bind()
    try:
        if bind.dialect.name == "postgresql":
            # Una transacción independiente evita mantener el candado durante el HTTP.
            with Session(bind=bind) as reserva, reserva.begin():
                reserva.execute(text("SET LOCAL lock_timeout = '3s'"))
                reserva.execute(text("SET LOCAL statement_timeout = '5s'"))
                reserva.execute(text("SELECT pg_advisory_xact_lock(:clave)"), {"clave": _LOCK})
                return _reservar(reserva, settings, auth, bytes_entrada, max_salida)
        if bind.dialect.name == "sqlite":
            # SQLite es el motor de pruebas/desarrollo: la transacción de la petición
            # contiene la reserva; no se afirma exclusión multiproceso ni recuperación
            # durable tras caída en SQLite. Producción de FACT CENTRAL usa PostgreSQL.
            with session.begin_nested():
                return _reservar(session, settings, auth, bytes_entrada, max_salida)
    except SQLAlchemyError:
        # Fallo cerrado. No se realiza tráfico de pago si el control no es verificable.
        return False
    return False


def _reservar(
    session: Session,
    settings: Settings,
    auth: ContextoAcceso,
    bytes_entrada: int,
    max_salida: int,
) -> bool:
    ahora = datetime.now(UTC)
    inicio = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
    filtros = (
        Auditoria.accion == ACCION,
        Auditoria.created_at >= inicio,
        Auditoria.created_at < inicio + timedelta(days=1),
    )
    consulta = select(func.count(Auditoria.id)).where(*filtros)
    total = session.scalar(consulta) or 0
    if total >= settings.nexus_llm_max_intentos_dia:
        return False
    por_tenant = session.scalar(consulta.where(Auditoria.tenant_id == auth.tenant_id)) or 0
    if por_tenant >= settings.nexus_llm_max_intentos_tenant_dia:
        return False
    auditoria.registrar(
        session,
        auth.tenant_id,
        ACCION,
        "nexus",
        auth.cuenta_id,
        {"bytes_entrada": bytes_entrada, "max_tokens_salida": max_salida},
    )
    session.flush()
    return True
