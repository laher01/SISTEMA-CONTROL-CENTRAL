import uuid
from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import OperativeAuthDep, SessionDep, TenantDep
from app.codigos import codigo_automatico
from app.enums import RolMiembro
from app.models import CuentaAcceso, Gestor, Miembro
from app.schemas import (
    AltaMiembroOut,
    CredencialTemporalOut,
    EstadoAccesoIn,
    MiembroActualizar,
    MiembroIn,
    MiembroOut,
)
from app.security import (
    actualizar_login_cuenta,
    cambiar_estado_acceso,
    crear_o_restablecer_cuenta,
    estados_acceso,
)
from app.services import auditoria

router = APIRouter(prefix="/miembros", tags=["miembros"])


@router.post("", response_model=AltaMiembroOut, status_code=status.HTTP_201_CREATED)
def crear(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: MiembroIn,
) -> AltaMiembroOut:
    _solo_admin(auth.rol)
    if datos.rol == RolMiembro.SUPERADMIN:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "SUPERADMIN se administra exclusivamente mediante bootstrap de plataforma",
        )
    miembro = Miembro(
        tenant_id=tenant_id,
        codigo=(
            datos.codigo.strip().upper()
            if datos.codigo
            else codigo_automatico(session, tenant_id, datos.nombre, datos.rol)
        ),
        nombre=datos.nombre.strip(),
        rol=datos.rol,
        porcentaje_produccion=(
            (
                datos.porcentaje_produccion
                if datos.porcentaje_produccion is not None
                else Decimal("1.5000")
            )
            if datos.rol == RolMiembro.USUARIO
            else None
        ),
        porcentaje_con_agente=(
            datos.porcentaje_con_agente
            if datos.porcentaje_con_agente is not None
            else (
                datos.porcentaje_produccion
                if datos.porcentaje_produccion is not None
                else Decimal("1.5000")
            )
        )
        if datos.rol == RolMiembro.USUARIO
        else datos.porcentaje_con_agente
        if datos.rol == RolMiembro.RESPONSABLE
        else None,
        porcentaje_sin_agente=(
            datos.porcentaje_sin_agente
            if datos.porcentaje_sin_agente is not None
            else (
                datos.porcentaje_produccion
                if datos.porcentaje_produccion is not None
                else Decimal("1.5000")
            )
        )
        if datos.rol == RolMiembro.USUARIO
        else datos.porcentaje_sin_agente
        if datos.rol == RolMiembro.RESPONSABLE
        else None,
        creado_por_cuenta_id=auth.cuenta_id,
        responsable_id=(
            auth.miembro_id
            if datos.rol == RolMiembro.RESPONSABLE and auth.rol == RolMiembro.ADMINISTRADOR
            else None
        ),
    )
    session.add(miembro)
    try:
        session.flush()
        _, temporal = crear_o_restablecer_cuenta(
            session,
            tenant_id,
            miembro.codigo,
            miembro_id=miembro.id,
        )
        session.commit()
    except (IntegrityError, ValueError) as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "El código/login ya existe") from exc
    return AltaMiembroOut(
        miembro=MiembroOut.model_validate(miembro),
        credencial=CredencialTemporalOut(login=miembro.codigo, clave_temporal=temporal),
    )


@router.get("", response_model=list[MiembroOut])
def listar(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    rol: RolMiembro | None = None,
) -> list[MiembroOut]:
    if auth.rol in (RolMiembro.GERENTE, RolMiembro.SECRETARIA):
        if rol != RolMiembro.RESPONSABLE:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo puede consultar Responsables")
    else:
        _solo_admin(auth.rol)
    consulta = select(Miembro).where(
        Miembro.tenant_id == tenant_id,
        Miembro.deleted_at.is_(None),
        Miembro.activo.is_(True),
    )
    if rol is not None:
        consulta = consulta.where(Miembro.rol == rol)
    estados = estados_acceso(session, tenant_id)
    return [
        MiembroOut.model_validate(m).model_copy(update={"acceso_activo": estados.get(m.id)})
        for m in session.scalars(consulta.order_by(Miembro.rol, Miembro.codigo))
    ]



class EditarResponsablePropioIn(BaseModel):
    nombre: str = Field(min_length=3, max_length=200)


def _responsable_propio_secretaria(
    session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep, miembro_id: uuid.UUID
) -> Miembro:
    if auth.rol != RolMiembro.SECRETARIA:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Exclusivo de Secretaría")
    miembro = session.get(Miembro, miembro_id)
    if (
        miembro is None
        or miembro.tenant_id != tenant_id
        or miembro.rol != RolMiembro.RESPONSABLE
        or miembro.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Responsable no encontrado")
    if miembro.creado_por_cuenta_id != auth.cuenta_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo puede administrar sus propios Responsables")
    return miembro


@router.get("/responsables-operativos/directorio")
def directorio_responsables_operativos(
    session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep
) -> list[dict[str, object]]:
    if auth.rol not in (RolMiembro.SECRETARIA, RolMiembro.GERENTE, RolMiembro.ADMINISTRADOR):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin acceso al directorio")
    registros = session.scalars(
        select(Miembro).where(
            Miembro.tenant_id == tenant_id,
            Miembro.rol == RolMiembro.RESPONSABLE,
            Miembro.deleted_at.is_(None),
        ).order_by(Miembro.codigo)
    )
    resultado: list[dict[str, object]] = []
    for miembro in registros:
        cuenta = session.get(CuentaAcceso, miembro.creado_por_cuenta_id) if miembro.creado_por_cuenta_id else None
        creador = session.get(Miembro, cuenta.miembro_id) if cuenta and cuenta.miembro_id else None
        propio = miembro.creado_por_cuenta_id == auth.cuenta_id
        resultado.append({
            "id": str(miembro.id),
            "codigo": miembro.codigo,
            "nombre": miembro.nombre,
            "activo": miembro.activo,
            "creador": creador.nombre if creador else "Origen no identificado",
            "rol_creador": creador.rol if creador else "DESCONOCIDO",
            "puede_gestionar": auth.rol == RolMiembro.SECRETARIA and propio,
        })
    return resultado


@router.patch("/responsables-operativos/{miembro_id}")
def editar_responsable_propio(
    miembro_id: uuid.UUID,
    datos: EditarResponsablePropioIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    miembro = _responsable_propio_secretaria(session, tenant_id, auth, miembro_id)
    miembro.nombre = " ".join(datos.nombre.strip().split())
    session.commit()
    return {"id": str(miembro.id), "nombre": miembro.nombre}


@router.post("/responsables-operativos/{miembro_id}/desactivar")
def desactivar_responsable_propio(
    miembro_id: uuid.UUID, session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep
) -> dict[str, str]:
    miembro = _responsable_propio_secretaria(session, tenant_id, auth, miembro_id)
    asignados = session.scalar(select(Miembro.id).where(
        Miembro.tenant_id == tenant_id,
        Miembro.rol == RolMiembro.USUARIO,
        Miembro.responsable_id == miembro.id,
        Miembro.deleted_at.is_(None),
    ))
    if asignados is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Reasigne los Usuarios antes de desactivar")
    miembro.activo = False
    for cuenta in session.scalars(select(CuentaAcceso).where(
        CuentaAcceso.tenant_id == tenant_id,
        CuentaAcceso.miembro_id == miembro.id,
        CuentaAcceso.deleted_at.is_(None),
    )):
        cuenta.activo = False
    session.commit()
    return {"estado": "DESACTIVADO"}


@router.post(
    "/responsables-operativos/{miembro_id}/restablecer-acceso",
    response_model=CredencialTemporalOut,
)
def nueva_clave_responsable_propio(
    miembro_id: uuid.UUID, session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep
) -> CredencialTemporalOut:
    miembro = _responsable_propio_secretaria(session, tenant_id, auth, miembro_id)
    if not miembro.activo:
        raise HTTPException(status.HTTP_409_CONFLICT, "Responsable inactivo")
    _, temporal = crear_o_restablecer_cuenta(
        session, tenant_id, miembro.codigo, miembro_id=miembro.id
    )
    session.commit()
    return CredencialTemporalOut(login=miembro.codigo, clave_temporal=temporal)


class AltaResponsableOperativoIn(BaseModel):
    nombre: str = Field(min_length=3, max_length=200)


@router.post(
    "/responsables-operativos",
    response_model=AltaMiembroOut,
    status_code=status.HTTP_201_CREATED,
)
def crear_responsable_operativo(
    datos: AltaResponsableOperativoIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> AltaMiembroOut:
    if auth.rol not in (
        RolMiembro.GERENTE,
        RolMiembro.SECRETARIA,
        RolMiembro.ADMINISTRADOR,
        RolMiembro.SUPERADMIN,
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin permiso para crear Responsables")
    nombre = " ".join(datos.nombre.strip().split())
    responsable = Miembro(
        tenant_id=tenant_id,
        codigo=codigo_automatico(session, tenant_id, nombre, RolMiembro.RESPONSABLE),
        nombre=nombre,
        rol=RolMiembro.RESPONSABLE,
        activo=True,
        creado_por_cuenta_id=auth.cuenta_id,
    )
    session.add(responsable)
    try:
        session.flush()
        _, temporal = crear_o_restablecer_cuenta(
            session, tenant_id, responsable.codigo, miembro_id=responsable.id
        )
        session.commit()
    except (IntegrityError, ValueError) as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "No se pudo crear Responsable") from exc
    return AltaMiembroOut(
        miembro=MiembroOut.model_validate(responsable),
        credencial=CredencialTemporalOut(login=responsable.codigo, clave_temporal=temporal),
    )


class AsignacionResponsableIn(BaseModel):
    responsable_id: uuid.UUID | None


@router.get("/mis-usuarios", response_model=list[MiembroOut])
def mis_usuarios_responsable(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[Miembro]:
    if auth.rol != RolMiembro.RESPONSABLE or auth.miembro_id is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Solo el Responsable puede consultar sus Usuarios",
        )
    return list(
        session.scalars(
            select(Miembro)
            .where(
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.responsable_id == auth.miembro_id,
                Miembro.deleted_at.is_(None),
                Miembro.activo.is_(True),
            )
            .order_by(Miembro.codigo)
        )
    )


class AltaUsuarioResponsableIn(BaseModel):
    nombre: str
    porcentaje_produccion: Decimal | None = None
    porcentaje_con_agente: Decimal | None = Field(
        default=None, ge=0, le=100, max_digits=7, decimal_places=4
    )
    porcentaje_sin_agente: Decimal | None = Field(
        default=None, ge=0, le=100, max_digits=7, decimal_places=4
    )


@router.post(
    "/mis-usuarios",
    response_model=AltaMiembroOut,
    status_code=status.HTTP_201_CREATED,
)
def crear_usuario_responsable(
    datos: AltaUsuarioResponsableIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> AltaMiembroOut:
    """Un Responsable crea únicamente Usuarios de su propio equipo."""
    if auth.rol != RolMiembro.RESPONSABLE or auth.miembro_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Responsable")
    responsable = session.get(Miembro, auth.miembro_id)
    if (
        responsable is None
        or responsable.tenant_id != tenant_id
        or responsable.rol != RolMiembro.RESPONSABLE
        or not responsable.activo
        or responsable.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable no habilitado")
    nombre = " ".join(datos.nombre.strip().split())
    if len(nombre) < 3 or len(nombre) > 200:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nombre inválido")
    porcentaje = (
        datos.porcentaje_produccion
        if datos.porcentaje_produccion is not None
        else Decimal("1.5000")
    )
    if porcentaje < 0 or porcentaje > 100:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Porcentaje inválido")
    usuario = Miembro(
        tenant_id=tenant_id,
        codigo=codigo_automatico(session, tenant_id, nombre, RolMiembro.USUARIO),
        nombre=nombre,
        rol=RolMiembro.USUARIO,
        responsable_id=responsable.id,
        porcentaje_produccion=porcentaje,
        porcentaje_con_agente=(
            datos.porcentaje_con_agente if datos.porcentaje_con_agente is not None else porcentaje
        ),
        porcentaje_sin_agente=(
            datos.porcentaje_sin_agente if datos.porcentaje_sin_agente is not None else porcentaje
        ),
        activo=True,
        creado_por_cuenta_id=auth.cuenta_id,
    )
    session.add(usuario)
    try:
        session.flush()
        _, temporal = crear_o_restablecer_cuenta(
            session, tenant_id, usuario.codigo, miembro_id=usuario.id
        )
        session.commit()
    except (IntegrityError, ValueError) as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "No se pudo crear el Usuario") from exc
    return AltaMiembroOut(
        miembro=MiembroOut.model_validate(usuario),
        credencial=CredencialTemporalOut(login=usuario.codigo, clave_temporal=temporal),
    )


class TasasUsuarioResponsableIn(BaseModel):
    porcentaje_con_agente: Decimal = Field(ge=0, le=100, max_digits=7, decimal_places=4)
    porcentaje_sin_agente: Decimal = Field(ge=0, le=100, max_digits=7, decimal_places=4)


@router.patch("/mis-usuarios/{usuario_id}/porcentajes", response_model=MiembroOut)
def editar_tasas_usuario_responsable(
    usuario_id: uuid.UUID,
    datos: TasasUsuarioResponsableIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> Miembro:
    if auth.rol != RolMiembro.RESPONSABLE or auth.miembro_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Responsable")
    usuario = session.get(Miembro, usuario_id)
    if (
        usuario is None
        or usuario.tenant_id != tenant_id
        or usuario.responsable_id != auth.miembro_id
        or usuario.rol != RolMiembro.USUARIO
        or not usuario.activo
        or usuario.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Usuario fuera del equipo")
    usuario.porcentaje_con_agente = datos.porcentaje_con_agente
    usuario.porcentaje_sin_agente = datos.porcentaje_sin_agente
    session.commit()
    session.refresh(usuario)
    return usuario


class AsignacionAdministradorIn(BaseModel):
    administrador_id: uuid.UUID | None


@router.put("/{responsable_id}/administrador", response_model=MiembroOut)
def asignar_administrador(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    responsable_id: uuid.UUID,
    datos: AsignacionAdministradorIn,
) -> Miembro:
    _solo_admin(auth.rol)
    responsable = session.get(Miembro, responsable_id)
    if (
        responsable is None
        or responsable.tenant_id != tenant_id
        or responsable.rol != RolMiembro.RESPONSABLE
        or responsable.deleted_at is not None
        or not responsable.activo
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Responsable inválido")
    if datos.administrador_id is not None:
        administrador = session.get(Miembro, datos.administrador_id)
        if (
            administrador is None
            or administrador.tenant_id != tenant_id
            or administrador.rol not in (RolMiembro.ADMINISTRADOR, RolMiembro.SUPERADMIN)
            or administrador.deleted_at is not None
            or not administrador.activo
        ):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Administrador inválido")
        if auth.rol == RolMiembro.ADMINISTRADOR and administrador.id != auth.miembro_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo puede asignar su Administración")
    responsable.responsable_id = datos.administrador_id
    session.commit()
    return responsable


@router.put("/{usuario_id}/responsable", response_model=MiembroOut)
def asignar_responsable(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    usuario_id: uuid.UUID,
    datos: AsignacionResponsableIn,
) -> Miembro:
    _solo_admin(auth.rol)
    usuario = usuario_operativo(session, tenant_id, usuario_id)
    if datos.responsable_id is not None:
        responsable = session.get(Miembro, datos.responsable_id)
        if (
            responsable is None
            or responsable.tenant_id != tenant_id
            or responsable.rol != RolMiembro.RESPONSABLE
            or responsable.deleted_at is not None
            or not responsable.activo
        ):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Responsable inválido")
    usuario.responsable_id = datos.responsable_id
    session.commit()
    return usuario


def usuario_operativo(session: SessionDep, tenant_id: uuid.UUID, usuario_id: uuid.UUID) -> Miembro:
    usuario = session.get(Miembro, usuario_id)
    if (
        usuario is None
        or usuario.tenant_id != tenant_id
        or usuario.deleted_at is not None
        or not usuario.activo
        or usuario.rol != RolMiembro.USUARIO
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Usuario operativo inválido")
    return usuario


@router.patch("/{miembro_id}", response_model=MiembroOut)
def actualizar(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    miembro_id: uuid.UUID,
    datos: MiembroActualizar,
) -> Miembro:
    _solo_admin(auth.rol)
    miembro = session.get(Miembro, miembro_id)
    if miembro is None or miembro.tenant_id != tenant_id or miembro.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Miembro no encontrado")
    if auth.rol != RolMiembro.SUPERADMIN and (
        miembro.rol == RolMiembro.SUPERADMIN or datos.rol == RolMiembro.SUPERADMIN
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Solo SUPERADMIN puede modificar cuentas SUPERADMIN",
        )

    quedaria_usuario = datos.rol is None or datos.rol == RolMiembro.USUARIO
    quedaria_activo = datos.activo is None or datos.activo
    if miembro.rol == RolMiembro.USUARIO and (not quedaria_usuario or not quedaria_activo):
        tiene_gestores = session.scalar(
            select(Gestor.id).where(
                Gestor.tenant_id == tenant_id,
                Gestor.usuario_id == miembro.id,
                Gestor.deleted_at.is_(None),
            )
        )
        if tiene_gestores is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Reasigne los gestores antes de cambiar el rol o desactivar al Usuario",
            )

    if miembro.rol == RolMiembro.RESPONSABLE and (
        (datos.rol is not None and datos.rol != RolMiembro.RESPONSABLE) or datos.activo is False
    ):
        asignados = session.scalar(
            select(Miembro.id).where(
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.responsable_id == miembro.id,
                Miembro.deleted_at.is_(None),
            )
        )
        if asignados is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Reasigne los Usuarios antes de desactivar o cambiar el rol del Responsable",
            )

    try:
        if datos.codigo is not None:
            actualizar_login_cuenta(
                session,
                tenant_id,
                datos.codigo,
                miembro_id=miembro.id,
            )
            miembro.codigo = datos.codigo.strip().upper()
        if datos.nombre is not None:
            miembro.nombre = datos.nombre.strip()
        if datos.rol is not None:
            miembro.rol = datos.rol
        if "porcentaje_produccion" in datos.model_fields_set:
            miembro.porcentaje_produccion = (
                datos.porcentaje_produccion
                if (datos.rol or miembro.rol) == RolMiembro.USUARIO
                else None
            )
        if miembro.rol == RolMiembro.USUARIO and miembro.porcentaje_produccion is None:
            miembro.porcentaje_produccion = Decimal("1.5000")
        elif miembro.rol != RolMiembro.USUARIO:
            miembro.porcentaje_produccion = None
        if miembro.rol in (RolMiembro.USUARIO, RolMiembro.RESPONSABLE):
            if "porcentaje_con_agente" in datos.model_fields_set:
                miembro.porcentaje_con_agente = datos.porcentaje_con_agente
            if "porcentaje_sin_agente" in datos.model_fields_set:
                miembro.porcentaje_sin_agente = datos.porcentaje_sin_agente
            if miembro.porcentaje_con_agente is None:
                miembro.porcentaje_con_agente = miembro.porcentaje_produccion
            if miembro.porcentaje_sin_agente is None:
                miembro.porcentaje_sin_agente = miembro.porcentaje_produccion
        else:
            miembro.porcentaje_con_agente = None
            miembro.porcentaje_sin_agente = None
        if datos.activo is not None:
            miembro.activo = datos.activo
        session.commit()
    except (IntegrityError, ValueError) as exc:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "El código/login del miembro ya existe",
        ) from exc
    return miembro


@router.patch("/{miembro_id}/estado-acceso", response_model=MiembroOut)
def estado_acceso(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    miembro_id: uuid.UUID,
    datos: EstadoAccesoIn,
) -> MiembroOut:
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Administración modifica el acceso")
    miembro = session.get(Miembro, miembro_id)
    if miembro is None or miembro.tenant_id != tenant_id or miembro.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Miembro no encontrado")
    if miembro.rol not in (RolMiembro.USUARIO, RolMiembro.RESPONSABLE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Rol no permitido")
    cuenta = cambiar_estado_acceso(session, tenant_id, miembro.id, datos.activo)
    if cuenta is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No tiene una cuenta de acceso")
    auditoria.registrar(
        session,
        tenant_id,
        "ESTADO_ACCESO_MODIFICADO",
        "miembro",
        miembro.id,
        {"activo": datos.activo, "actor": str(auth.cuenta_id)},
    )
    session.commit()
    return MiembroOut.model_validate(miembro).model_copy(update={"acceso_activo": datos.activo})


@router.post("/{miembro_id}/restablecer-acceso", response_model=CredencialTemporalOut)
def restablecer_acceso(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    miembro_id: uuid.UUID,
) -> CredencialTemporalOut:
    _solo_admin(auth.rol)
    miembro = session.get(Miembro, miembro_id)
    if miembro is None or miembro.tenant_id != tenant_id or miembro.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Miembro no encontrado")
    if miembro.rol == RolMiembro.SUPERADMIN and auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Solo SUPERADMIN puede restablecer otro SUPERADMIN",
        )
    try:
        _, temporal = crear_o_restablecer_cuenta(
            session,
            tenant_id,
            miembro.codigo,
            miembro_id=miembro.id,
        )
        session.commit()
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return CredencialTemporalOut(login=miembro.codigo, clave_temporal=temporal)


def _solo_admin(rol: str) -> None:
    if rol not in (RolMiembro.SUPERADMIN, RolMiembro.ADMINISTRADOR):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Solo Administración puede realizar esta acción",
        )
