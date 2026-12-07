"""Resuelve la configuración efectiva de APIPERU sin exponer credenciales."""

import uuid

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import ConfiguracionConsultasEmpresa, Tenant

MODO = "_modo_gestion"


def normalizar(valor: str) -> str:
    valor = valor.strip()
    if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in ("'", '"'):
        return valor[1:-1].strip()
    return valor


def plataforma(session: Session) -> uuid.UUID | None:
    return session.scalar(select(Tenant.id).where(func.upper(Tenant.codigo) == "PLATFORM"))


def modo(config: ConfiguracionConsultasEmpresa | None, global_id: uuid.UUID | None) -> str:
    if config and config.endpoints.get(MODO) == "TENANT":
        return "TENANT"
    return "GLOBAL" if global_id else "TENANT"


def configuracion_global(
    session: Session, settings: Settings, global_id: uuid.UUID
) -> ConfiguracionConsultasEmpresa | None:
    config = session.get(ConfiguracionConsultasEmpresa, global_id)
    if config:
        return config
    # Reutiliza la credencial cifrada de la administración original durante la transición.
    nombre = settings.tenant_default.strip().lower()
    origen = session.scalars(
        select(Tenant.id).where(
            Tenant.id != global_id,
            or_(func.lower(Tenant.nombre) == nombre, func.lower(Tenant.codigo) == nombre),
        )
    ).all()
    if len(origen) == 1:
        return session.get(ConfiguracionConsultasEmpresa, origen[0])
    return None


def efectiva(
    session: Session, settings: Settings, tenant_id: uuid.UUID
) -> tuple[ConfiguracionConsultasEmpresa | None, str]:
    local = session.get(ConfiguracionConsultasEmpresa, tenant_id)
    global_id = plataforma(session)
    gestion = modo(local, global_id)
    if global_id and gestion == "GLOBAL":
        return configuracion_global(session, settings, global_id), gestion
    return local, gestion


def token_efectivo(
    config: ConfiguracionConsultasEmpresa | None, settings: Settings, gestion: str
) -> str:
    if config and config.token_cifrado:
        try:
            return (
                Fernet(settings.consultas_empresas_encryption_key or "")
                .decrypt(config.token_cifrado.encode())
                .decode()
            )
        except (ValueError, InvalidToken):
            return ""
    if gestion == "GLOBAL" or not config or MODO not in config.endpoints:
        return normalizar(settings.consulta_coactiva_token or "")
    return ""
