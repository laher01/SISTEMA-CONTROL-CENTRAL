from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import OperativeAuthDep, SessionDep, TenantDep
from app.enums import RolMiembro
from app.models import PermisoConfigurado, Tenant
from app.schemas import PermisoConfiguradoIn, PermisoConfiguradoOut

router = APIRouter(prefix="/configuracion/permisos", tags=["configuracion"])


# Visibilidad configurable de módulos de Secretaría; Expedientes siempre habilitado.
MODULOS_SECRETARIA = {
    "registros": "SECRETARIA_MENU_REGISTROS",
    "control_documental": "SECRETARIA_MENU_CONTROL_DOCUMENTAL",
    "documentos": "SECRETARIA_MENU_DOCUMENTOS",
}


AVISO_EMPRESAS = "AVISO_SSCO_COACTIVA"
ROLES_AVISO = ("ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR")


@router.get("/notificaciones")
def notificaciones(
    session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep
) -> dict[str, bool]:
    if auth.rol not in ROLES_AVISO:
        raise HTTPException(403, "Rol sin avisos operativos")
    roles = ROLES_AVISO if auth.rol == RolMiembro.ADMINISTRADOR else (auth.rol,)
    filas = session.scalars(
        select(PermisoConfigurado).where(
            PermisoConfigurado.tenant_id == tenant_id,
            PermisoConfigurado.permiso == AVISO_EMPRESAS,
            PermisoConfigurado.rol.in_(roles),
        )
    )
    valores = {fila.rol: fila.habilitado for fila in filas}
    return {rol: valores.get(rol, True) for rol in roles}


@router.get("/secretaria")
def modulos_secretaria(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, bool]:
    valores = {
        fila.permiso: fila.habilitado
        for fila in session.scalars(
            select(PermisoConfigurado).where(
                PermisoConfigurado.tenant_id == tenant_id,
                PermisoConfigurado.rol == RolMiembro.SECRETARIA,
                PermisoConfigurado.permiso.in_(list(MODULOS_SECRETARIA.values())),
            )
        )
    }
    return {
        **{clave: valores.get(permiso, True) for clave, permiso in MODULOS_SECRETARIA.items()},
        "expedientes": True,
    }


@router.get("", response_model=list[PermisoConfiguradoOut])
def listar(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[PermisoConfigurado]:
    _solo_admin(auth.rol)
    return list(
        session.scalars(
            select(PermisoConfigurado)
            .where(PermisoConfigurado.tenant_id == tenant_id)
            .order_by(PermisoConfigurado.rol, PermisoConfigurado.permiso)
        )
    )


@router.put("", response_model=PermisoConfiguradoOut)
def configurar(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: PermisoConfiguradoIn,
) -> PermisoConfigurado:
    _solo_admin(auth.rol)
    if datos.permiso == AVISO_EMPRESAS:
        if auth.rol != RolMiembro.ADMINISTRADOR:
            raise HTTPException(403, "Solo el administrador puede configurar notificaciones")
        if datos.rol not in ROLES_AVISO:
            raise HTTPException(422, "Rol no válido para avisos operativos")
        session.scalar(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
    existente = session.scalar(
        select(PermisoConfigurado).where(
            PermisoConfigurado.tenant_id == tenant_id,
            PermisoConfigurado.rol == datos.rol,
            PermisoConfigurado.permiso == datos.permiso,
        )
    )
    if existente is None:
        existente = PermisoConfigurado(
            tenant_id=tenant_id,
            rol=datos.rol,
            permiso=datos.permiso,
            habilitado=datos.habilitado,
        )
        session.add(existente)
    else:
        existente.habilitado = datos.habilitado
    session.commit()
    return existente


def _solo_admin(rol: str) -> None:
    if rol not in (RolMiembro.SUPERADMIN, RolMiembro.ADMINISTRADOR):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Solo Administración puede cambiar permisos",
        )
