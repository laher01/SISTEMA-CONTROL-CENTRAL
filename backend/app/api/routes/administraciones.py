"""Inventario global de espacios administrativos: exclusivo de SUPERADMIN."""

import hmac
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.api.deps import OperativeAuthDep, SessionDep, SettingsDep
from app.enums import RolMiembro
from app.models import (
    ConfiguracionConsultasEmpresa,
    CuentaAcceso,
    Documento,
    Empresa,
    Expediente,
    Gestor,
    Miembro,
    SesionAcceso,
    Tenant,
)
from app.security import crear_o_restablecer_cuenta
from app.services import auditoria, configuracion_apiperu
from app.services.expedientes import expediente_tiene_documentos_activos
from app.tenant_host import validar_subdominio


class AltaAdministracionIn(BaseModel):
    nombre_administrador: str = Field(min_length=3, max_length=180)
    nombre_espacio: str = Field(min_length=3, max_length=200)
    origen: str = "SUPERADMIN"
    subdominio: str | None = Field(default=None, max_length=63)


router = APIRouter(prefix="/configuracion/administraciones", tags=["configuracion"])


@router.get("")
def listar_administraciones(
    session: SessionDep,
    auth: OperativeAuthDep,
    settings: SettingsDep,
) -> list[dict[str, str | int]]:
    """Inventario de tenants, sin conceder acceso operativo cruzado."""
    if auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo SUPERADMIN puede consultar tenants")
    miembros = {
        (tenant_id, rol): cantidad
        for tenant_id, rol, cantidad in session.execute(
            select(Miembro.tenant_id, Miembro.rol, func.count(Miembro.id))
            .where(Miembro.deleted_at.is_(None), Miembro.activo.is_(True))
            .group_by(Miembro.tenant_id, Miembro.rol)
        )
    }
    gestores = {
        tenant_id: cantidad
        for tenant_id, cantidad in session.execute(
            select(Gestor.tenant_id, func.count(Gestor.id))
            .where(Gestor.deleted_at.is_(None))
            .group_by(Gestor.tenant_id)
        )
    }
    cuentas = {
        tenant_id: cantidad
        for tenant_id, cantidad in session.execute(
            select(CuentaAcceso.tenant_id, func.count(CuentaAcceso.id))
            .where(CuentaAcceso.deleted_at.is_(None), CuentaAcceso.activo.is_(True))
            .group_by(CuentaAcceso.tenant_id)
        )
    }

    def contar(modelo: Any, *, condicion: Any = None) -> dict[uuid.UUID, int]:
        consulta = select(modelo.tenant_id, func.count(modelo.id))
        if hasattr(modelo, "deleted_at"):
            consulta = consulta.where(modelo.deleted_at.is_(None))
        if condicion is not None:
            consulta = consulta.where(condicion)
        return {
            tenant_id: cantidad
            for tenant_id, cantidad in session.execute(consulta.group_by(modelo.tenant_id))
        }

    documentos = contar(Documento)
    expedientes = contar(Expediente)
    empresas = contar(Empresa)
    proveedores = contar(Empresa, condicion=Empresa.tipo_relacion.in_(("PROVEEDOR", "AMBOS")))
    receptores = contar(
        Empresa, condicion=Empresa.tipo_relacion.in_(("CLIENTE", "RECEPTOR", "AMBOS"))
    )
    accesos = {
        tenant_id: login
        for tenant_id, login in session.execute(
            select(Miembro.tenant_id, func.min(CuentaAcceso.login))
            .join(CuentaAcceso, CuentaAcceso.miembro_id == Miembro.id)
            .where(
                Miembro.rol == RolMiembro.ADMINISTRADOR,
                Miembro.activo.is_(True),
                Miembro.deleted_at.is_(None),
                CuentaAcceso.activo.is_(True),
                CuentaAcceso.deleted_at.is_(None),
                CuentaAcceso.tenant_id == Miembro.tenant_id,
            )
            .group_by(Miembro.tenant_id)
        )
    }
    apiperu_por_tenant = {
        config.tenant_id: config
        for config in session.scalars(select(ConfiguracionConsultasEmpresa))
    }
    global_id = configuracion_apiperu.plataforma(session)
    dominio = settings.tenant_domain.strip().lower().rstrip(".")
    hoy = settings.hoy()
    return [
        {
            "id": str(tenant.id),
            "modo_apiperu": configuracion_apiperu.modo(
                apiperu_por_tenant.get(tenant.id), global_id
            ),
            "nombre": tenant.nombre,
            "codigo": tenant.codigo or "",
            "subdominio": tenant.subdominio or "",
            "url_ingreso": (
                f"https://{tenant.subdominio}.{dominio}/ingresar"
                if tenant.subdominio and dominio
                else settings.tenant_default_url
                if tenant.nombre == settings.tenant_default and not tenant.subdominio
                else ""
            ),
            "login_administrador": accesos.get(tenant.id, ""),
            "origen": tenant.origen_alta,
            "estado": tenant.estado,
            "documentos": documentos.get(tenant.id, 0),
            "expedientes": expedientes.get(tenant.id, 0),
            "empresas": empresas.get(tenant.id, 0),
            "proveedores": proveedores.get(tenant.id, 0),
            "receptores": receptores.get(tenant.id, 0),
            "responsables": miembros.get((tenant.id, RolMiembro.RESPONSABLE), 0),
            "administradores": miembros.get((tenant.id, RolMiembro.ADMINISTRADOR), 0),
            "gerentes": miembros.get((tenant.id, RolMiembro.GERENTE), 0),
            "secretarias": miembros.get((tenant.id, RolMiembro.SECRETARIA), 0),
            "usuarios": miembros.get((tenant.id, RolMiembro.USUARIO), 0),
            "gestores": gestores.get(tenant.id, 0),
            "cuentas_activas": cuentas.get(tenant.id, 0),
            "estado_suscripcion": tenant.estado_suscripcion(hoy),
            "prueba_hasta": tenant.prueba_hasta.isoformat() if tenant.prueba_hasta else "",
            "suscripcion_activada": (
                tenant.suscripcion_activada.isoformat() if tenant.suscripcion_activada else ""
            ),
        }
        for tenant in session.scalars(select(Tenant).order_by(Tenant.nombre))
    ]


@router.get("/{tenant_id}/inspeccion")
def inspeccionar_tenant(
    tenant_id: uuid.UUID,
    session: SessionDep,
    auth: OperativeAuthDep,
) -> dict[str, Any]:
    """Vista SUPERADMIN exclusivamente de lectura; nunca suplanta sesiones del tenant."""
    if auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo SUPERADMIN puede inspeccionar tenants")
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Administración no encontrada")
    miembros = list(
        session.scalars(
            select(Miembro)
            .where(
                Miembro.tenant_id == tenant_id,
                Miembro.deleted_at.is_(None),
            )
            .order_by(Miembro.rol, Miembro.codigo)
        )
    )
    gestores = list(
        session.scalars(
            select(Gestor)
            .where(
                Gestor.tenant_id == tenant_id,
                Gestor.deleted_at.is_(None),
            )
            .order_by(Gestor.codigo)
        )
    )
    cuentas = {
        cuenta.miembro_id: cuenta.login
        for cuenta in session.scalars(
            select(CuentaAcceso).where(
                CuentaAcceso.tenant_id == tenant_id,
                CuentaAcceso.deleted_at.is_(None),
                CuentaAcceso.activo.is_(True),
                CuentaAcceso.miembro_id.is_not(None),
            )
        )
    }
    contadores = {
        "empresas": session.scalar(
            select(func.count(Empresa.id)).where(
                Empresa.tenant_id == tenant_id, Empresa.deleted_at.is_(None)
            )
        )
        or 0,
        "expedientes": session.scalar(
            select(func.count(Expediente.id)).where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
            )
        )
        or 0,
        "documentos": session.scalar(
            select(func.count(Documento.id)).where(
                Documento.tenant_id == tenant_id, Documento.deleted_at.is_(None)
            )
        )
        or 0,
    }
    return {
        "tenant": {
            "id": str(tenant.id),
            "codigo": tenant.codigo,
            "nombre": tenant.nombre,
            "subdominio": tenant.subdominio,
            "estado": tenant.estado,
        },
        "solo_lectura": True,
        "miembros": [
            {
                "id": str(m.id),
                "codigo": m.codigo,
                "nombre": m.nombre,
                "rol": m.rol,
                "activo": m.activo,
                "login": cuentas.get(m.id),
                "responsable_id": str(m.responsable_id) if m.responsable_id else None,
            }
            for m in miembros
        ],
        "gestores": [
            {
                "id": str(g.id),
                "codigo": g.codigo,
                "nombre": g.nombre,
                "usuario_id": str(g.usuario_id) if g.usuario_id else None,
            }
            for g in gestores
        ],
        "contadores": contadores,
    }


class EstadoAdministracionIn(BaseModel):
    estado: Literal["ACTIVO", "SUSPENDIDO"]


@router.patch("/{tenant_id}/estado")
def cambiar_estado_administracion(
    tenant_id: uuid.UUID,
    datos: EstadoAdministracionIn,
    session: SessionDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    if auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Exclusivo de SUPERADMIN")
    tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Administración no encontrada")
    if tenant.id == auth.tenant_id or (tenant.codigo or "").upper() == "PLATFORM":
        raise HTTPException(status.HTTP_409_CONFLICT, "La plataforma está protegida")
    anterior = tenant.estado
    if anterior != datos.estado:
        tenant.estado = datos.estado
        if datos.estado == "SUSPENDIDO":
            session.execute(
                update(SesionAcceso)
                .where(SesionAcceso.tenant_id == tenant.id, SesionAcceso.revocada_at.is_(None))
                .values(revocada_at=datetime.now(UTC))
            )
        auditoria.registrar(
            session,
            tenant.id,
            "TENANT_ESTADO_CAMBIADO",
            "tenant",
            tenant.id,
            {"actor_cuenta_id": str(auth.cuenta_id), "anterior": anterior, "estado": datos.estado},
        )
        session.commit()
    return {"estado": datos.estado}


class AmpliarPruebaIn(BaseModel):
    accion: Literal["AMPLIAR_PRUEBA"]
    dias: int = Field(ge=1)


class ActivarSuscripcionIn(BaseModel):
    accion: Literal["ACTIVAR_SUSCRIPCION"]


@router.patch("/{tenant_id}/suscripcion")
def actualizar_suscripcion(
    tenant_id: uuid.UUID,
    datos: AmpliarPruebaIn | ActivarSuscripcionIn,
    session: SessionDep,
    auth: OperativeAuthDep,
    settings: SettingsDep,
) -> dict[str, str]:
    if auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Exclusivo de SUPERADMIN")
    tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Administración no encontrada")
    if tenant.id == auth.tenant_id or (tenant.codigo or "").upper() == "PLATFORM":
        raise HTTPException(status.HTTP_409_CONFLICT, "La plataforma está protegida")
    if tenant.estado != "ACTIVO":
        raise HTTPException(status.HTTP_409_CONFLICT, "Seleccione una administración activa")

    hoy = settings.hoy()
    antes = tenant.prueba_hasta.isoformat() if tenant.prueba_hasta else ""
    if tenant.suscripcion_activada is None:
        if isinstance(datos, AmpliarPruebaIn):
            try:
                tenant.prueba_hasta = max(tenant.prueba_hasta or hoy, hoy) + timedelta(
                    days=datos.dias
                )
            except OverflowError:
                raise HTTPException(422, "El vencimiento excede el rango de fechas") from None
        else:
            tenant.suscripcion_activada = hoy
        auditoria.registrar(
            session,
            tenant.id,
            "TENANT_SUSCRIPCION_ACTUALIZADA",
            "tenant",
            tenant.id,
            {
                "actor_cuenta_id": str(auth.cuenta_id),
                "accion": datos.accion,
                "prueba_hasta_anterior": antes,
                "prueba_hasta": tenant.prueba_hasta.isoformat() if tenant.prueba_hasta else "",
            },
        )
        session.commit()
    elif isinstance(datos, AmpliarPruebaIn):
        raise HTTPException(status.HTTP_409_CONFLICT, "La suscripción ya está activa")
    return {
        "estado": tenant.estado_suscripcion(hoy),
        "prueba_hasta": tenant.prueba_hasta.isoformat() if tenant.prueba_hasta else "",
        "suscripcion_activada": (
            tenant.suscripcion_activada.isoformat() if tenant.suscripcion_activada else ""
        ),
    }


class AccesoAdministradorIn(BaseModel):
    login_actual: str = Field(min_length=1, max_length=100)
    nuevo_login: str | None = Field(default=None, max_length=100)


@router.post("/{tenant_id}/acceso-administrador")
def gestionar_acceso_administrador(
    tenant_id: uuid.UUID,
    datos: AccesoAdministradorIn,
    session: SessionDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    if auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Exclusivo de SUPERADMIN")
    tenant = session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None or tenant.estado != "ACTIVO":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Administración activa no encontrada")
    if tenant.id == auth.tenant_id or (tenant.codigo or "").upper() == "PLATFORM":
        raise HTTPException(status.HTTP_409_CONFLICT, "La plataforma está protegida")

    cuenta = session.scalar(
        select(CuentaAcceso)
        .join(Miembro, Miembro.id == CuentaAcceso.miembro_id)
        .where(
            CuentaAcceso.tenant_id == tenant.id,
            CuentaAcceso.login == datos.login_actual,
            CuentaAcceso.activo.is_(True),
            CuentaAcceso.deleted_at.is_(None),
            Miembro.tenant_id == tenant.id,
            Miembro.rol == RolMiembro.ADMINISTRADOR,
            Miembro.activo.is_(True),
            Miembro.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if cuenta is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cuenta administradora no encontrada")

    anterior = cuenta.login
    resultado = {"login": anterior}
    try:
        if datos.nuevo_login is None:
            _, temporal = crear_o_restablecer_cuenta(
                session, tenant.id, anterior, miembro_id=cuenta.miembro_id
            )
            resultado["clave_temporal"] = temporal
            evento = "TENANT_ADMIN_CLAVE_RESTABLECIDA"
        else:
            nuevo = datos.nuevo_login.strip().upper()
            if not re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{2,99}", nuevo):
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Usuario inválido")
            if nuevo == anterior:
                return resultado
            conflicto = session.scalar(
                select(CuentaAcceso.id)
                .where(
                    CuentaAcceso.tenant_id == tenant.id,
                    CuentaAcceso.id != cuenta.id,
                    or_(CuentaAcceso.login == nuevo, func.upper(CuentaAcceso.email) == nuevo),
                )
                .limit(1)
            )
            if conflicto is not None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Usuario ya registrado")
            cuenta.login = nuevo
            resultado["login"] = nuevo
            evento = "TENANT_ADMIN_LOGIN_CAMBIADO"
        session.execute(
            update(SesionAcceso)
            .where(
                SesionAcceso.tenant_id == tenant.id,
                SesionAcceso.cuenta_id == cuenta.id,
                SesionAcceso.revocada_at.is_(None),
            )
            .values(revocada_at=datetime.now(UTC))
        )
        auditoria.registrar(
            session,
            tenant.id,
            evento,
            "cuenta_acceso",
            cuenta.id,
            {
                "actor_cuenta_id": str(auth.cuenta_id),
                "login_anterior": anterior,
                "login": cuenta.login,
            },
        )
        session.commit()
    except (IntegrityError, ValueError) as exc:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Conflicto en la cuenta administradora"
        ) from exc
    return resultado


@router.post("", status_code=status.HTTP_201_CREATED)
def crear_administracion(
    datos: AltaAdministracionIn,
    session: SessionDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    """Provisión única de tenant y ADMIN01; no hereda datos de tenant anterior."""
    if auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Exclusivo de SUPERADMIN")
    if datos.origen != "SUPERADMIN":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Origen no autorizado")
    return _provisionar_administracion(datos, session)


def _provisionar_administracion(
    datos: AltaAdministracionIn,
    session: SessionDep,
    *,
    plan_demo: str | None = None,
    correo_contacto: str | None = None,
    dni_contacto: str | None = None,
) -> dict[str, str]:
    nombre = " ".join(datos.nombre_administrador.strip().upper().split())
    partes = nombre.split()
    if len(partes) < 2:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Indique nombre y apellido")
    sigla = "".join(parte[0] for parte in partes[:3])
    if len(partes) == 2:
        sigla = (sigla + partes[-1][1:])[:3]
    if not re.fullmatch(r"[A-Z]{3}", sigla):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Iniciales inválidas")
    espacio = " ".join(datos.nombre_espacio.strip().split())
    if (
        session.scalar(select(Tenant.id).where(func.lower(Tenant.nombre) == espacio.lower()))
        is not None
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Nombre administrativo ya registrado")
    if (
        session.scalar(select(Tenant.id).where(func.lower(Tenant.codigo) == espacio.lower()))
        is not None
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "El nombre administrativo coincide con un código de Administración",
        )

    if session.bind is not None and session.bind.dialect.name == "postgresql":
        numero = session.scalar(select(func.nextval("secuencia_administraciones")))
    else:
        codigos = session.scalars(select(Tenant.codigo).where(Tenant.codigo.is_not(None))).all()
        numeros = []
        for existente in codigos:
            if existente is None:
                continue
            coincidencia = re.fullmatch(r"[A-Z]{3}-(\d{3})-AD", existente.upper())
            if coincidencia:
                numeros.append(int(coincidencia.group(1)))
        numero = max(numeros, default=0) + 1

    if numero is None or numero > 999:
        raise HTTPException(status.HTTP_409_CONFLICT, "Numeración agotada")
    codigo = f"{sigla}-{numero:03d}-AD"
    if (
        session.scalar(select(Tenant.id).where(func.lower(Tenant.nombre) == codigo.lower()))
        is not None
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "El código generado coincide con el nombre de otra Administración",
        )
    try:
        subdominio = validar_subdominio(datos.subdominio) if datos.subdominio else None
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    tenant = Tenant(
        nombre=espacio,
        codigo=codigo,
        subdominio=subdominio,
        origen_alta="DEMO_AUTORIZADA" if plan_demo else "SUPERADMIN",
        plan_demo=plan_demo,
        correo_contacto=correo_contacto,
        dni_contacto=dni_contacto,
        estado="ACTIVO",
    )
    session.add(tenant)
    try:
        session.flush()
        administrador = Miembro(
            tenant_id=tenant.id,
            codigo="ADMIN01",
            nombre=nombre,
            rol=RolMiembro.ADMINISTRADOR,
            activo=True,
            creado_por_cuenta_id=None,
        )
        session.add(administrador)
        session.flush()
        _, temporal = crear_o_restablecer_cuenta(
            session, tenant.id, administrador.codigo, miembro_id=administrador.id
        )
        session.commit()
    except (IntegrityError, ValueError) as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "No se pudo crear la Administración") from exc
    return {
        "tenant_id": str(tenant.id),
        "codigo": codigo,
        "nombre": tenant.nombre,
        "subdominio": tenant.subdominio or "",
        "login": administrador.codigo,
        "clave_temporal": temporal,
        "origen": "SUPERADMIN",
    }


class AltaDemoIn(BaseModel):
    plan: Literal["inicial", "profesional", "full"]
    nombre_administrador: str = Field(min_length=3, max_length=180)
    correo: str = Field(min_length=5, max_length=200)
    dni: str = Field(pattern=r"^[0-9]{8}$")
    nombre_espacio: str = Field(min_length=3, max_length=200)
    subdominio: str = Field(min_length=3, max_length=63)
    clave_demo: str = Field(min_length=1)


@router.post("/demo", status_code=status.HTTP_201_CREATED)
def crear_administracion_demo(
    datos: AltaDemoIn, session: SessionDep, settings: SettingsDep
) -> dict[str, str]:
    """Exclusivo de demos autorizadas. No equivale a confirmación de un pago."""
    if (
        not settings.demo_signup_key
        or len(settings.demo_signup_key) < 32
        or not hmac.compare_digest(datos.clave_demo, settings.demo_signup_key)
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Activación demo no autorizada")
    if "@" not in datos.correo or datos.correo.startswith("@"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Correo inválido")
    if not settings.tenant_domain:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Dominio de administraciones no configurado",
        )
    alta = _provisionar_administracion(
        AltaAdministracionIn(
            nombre_administrador=datos.nombre_administrador,
            nombre_espacio=datos.nombre_espacio,
            subdominio=datos.subdominio,
        ),
        session,
        plan_demo=datos.plan,
        correo_contacto=datos.correo.strip().lower(),
        dni_contacto=datos.dni,
    )
    return {
        **alta,
        "plan_demo": datos.plan,
        "url": f"https://{alta['subdominio']}.{settings.tenant_domain}/ingresar",
    }
