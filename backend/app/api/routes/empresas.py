import uuid
from datetime import date, datetime
from decimal import InvalidOperation
from typing import Literal

import httpx
from cryptography.fernet import Fernet
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import exists, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.api.deps import HoyDep, OperativeAuthDep, SessionDep, SettingsDep, TenantDep
from app.api.errores import no_encontrado
from app.enums import RolMiembro, TipoAlerta
from app.models import (
    AbonoClienteERP,
    Alerta,
    AsignacionEmpresaGestor,
    AsignacionPedidoGerencia,
    ChatMensaje,
    ComisionResponsableRegla,
    ConfiguracionConsultasEmpresa,
    CuentaAcceso,
    Documento,
    Empresa,
    Expediente,
    GerenteEmpresa,
    Gestor,
    Miembro,
    PedidoGerencia,
    ReferenciaGRE,
    SolicitudCargaEmisor,
    Tenant,
    ahora,
)
from app.schemas import (
    EmpresaActualizar,
    EmpresaListadoOut,
    EmpresaOut,
    EmpresasEliminarIn,
    EmpresasEliminarOut,
    EmpresaUsuarioOut,
)
from app.services import auditoria, consultas_empresas
from app.services import configuracion_apiperu as api_peru
from app.services.ambito_gerencia import alcance_expedientes_gerente
from app.services.expedientes import expediente_tiene_documentos_activos, recalcular_expedientes

router = APIRouter(prefix="/empresas", tags=["empresas"])


@router.get("/registradas", response_model=list[EmpresaOut])
def listar_registradas(
    session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep
) -> list[Empresa]:
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Solo Administración puede consultar el registro"
        )
    return list(
        session.scalars(
            select(Empresa)
            .where(Empresa.tenant_id == tenant_id, Empresa.deleted_at.is_(None))
            .order_by(Empresa.razon_social, Empresa.id)
        )
    )


@router.get("", response_model=list[EmpresaListadoOut])
def listar(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    autorizada: bool | None = None,
    sin_clasificar: bool = False,
    ruc: str | None = None,
) -> list[EmpresaListadoOut]:
    consulta = select(Empresa).where(Empresa.tenant_id == tenant_id, Empresa.deleted_at.is_(None))
    if auth.rol == "GESTOR":
        consulta = consulta.where(
            exists().where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.gestor_id == auth.gestor_id,
                or_(Expediente.emisor_id == Empresa.id, Expediente.receptor_id == Empresa.id),
            )
        )
    elif auth.rol == RolMiembro.GERENTE:
        consulta = consulta.where(
            or_(
                exists().where(
                    GerenteEmpresa.tenant_id == tenant_id,
                    GerenteEmpresa.gerente_id == auth.miembro_id,
                    GerenteEmpresa.empresa_id == Empresa.id,
                    GerenteEmpresa.activo.is_(True),
                ),
                exists().where(
                    Expediente.tenant_id == tenant_id,
                    alcance_expedientes_gerente(auth),
                    Expediente.deleted_at.is_(None),
                    expediente_tiene_documentos_activos(),
                    or_(Expediente.emisor_id == Empresa.id, Expediente.receptor_id == Empresa.id),
                ),
            )
        )
    elif auth.rol == RolMiembro.USUARIO:
        consulta = consulta.where(
            exists().where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.usuario_id == auth.usuario_id,
                or_(Expediente.emisor_id == Empresa.id, Expediente.receptor_id == Empresa.id),
            )
        )
    elif auth.rol == RolMiembro.RESPONSABLE:
        subordinados = select(Miembro.id).where(
            Miembro.tenant_id == tenant_id,
            Miembro.responsable_id == auth.miembro_id,
            Miembro.rol == RolMiembro.USUARIO,
            Miembro.deleted_at.is_(None),
        )
        consulta = consulta.where(
            exists().where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.usuario_id.in_(subordinados),
                or_(Expediente.emisor_id == Empresa.id, Expediente.receptor_id == Empresa.id),
            )
        )
    if autorizada is not None:
        consulta = consulta.where(Empresa.autorizada == autorizada)
    if sin_clasificar:
        consulta = consulta.where(
            or_(
                Empresa.tipo_relacion == "SIN_CLASIFICAR",
                (Empresa.tipo_relacion.in_(["PROVEEDOR", "AMBOS"]))
                & (Empresa.clasificacion_proveedor.is_(None)),
            )
        )
    if ruc:
        consulta = consulta.where(Empresa.ruc == ruc)

    empresas = list(session.scalars(consulta.order_by(Empresa.razon_social)))
    salida: list[EmpresaListadoOut] = []
    responsable = aliased(Miembro)
    for empresa in empresas:
        usuarios_q = (
            select(Miembro, Gestor.codigo, responsable.codigo)
            .join(Expediente, Expediente.usuario_id == Miembro.id)
            .outerjoin(
                Gestor, (Expediente.gestor_id == Gestor.id) & (Gestor.tenant_id == tenant_id)
            )
            .outerjoin(
                responsable,
                (Miembro.responsable_id == responsable.id) & (responsable.tenant_id == tenant_id),
            )
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Miembro.deleted_at.is_(None),
                or_(
                    Expediente.emisor_id == empresa.id,
                    Expediente.receptor_id == empresa.id,
                ),
            )
            .distinct()
            .order_by(Miembro.codigo)
        )
        if auth.rol == "GESTOR":
            usuarios_q = usuarios_q.where(Expediente.gestor_id == auth.gestor_id)
        elif auth.rol == RolMiembro.GERENTE:
            usuarios_q = usuarios_q.where(alcance_expedientes_gerente(auth))
        elif auth.rol == RolMiembro.USUARIO:
            usuarios_q = usuarios_q.where(Expediente.usuario_id == auth.usuario_id)
        elif auth.rol == RolMiembro.RESPONSABLE:
            usuarios_q = usuarios_q.where(Miembro.responsable_id == auth.miembro_id)

        usuarios: dict[uuid.UUID, EmpresaUsuarioOut] = {}
        rutas: set[str] = set()
        for usuario, gestor_codigo, responsable_codigo in session.execute(usuarios_q):
            usuarios[usuario.id] = EmpresaUsuarioOut(
                id=usuario.id, codigo=usuario.codigo, nombre=usuario.nombre
            )
            rutas.add(
                " → ".join(c for c in (gestor_codigo, usuario.codigo, responsable_codigo) if c)
            )
        salida.append(
            EmpresaListadoOut(
                **EmpresaOut.model_validate(empresa).model_dump(),
                usuarios=list(usuarios.values()),
                rutas=sorted(rutas),
            )
        )
    return salida


class ConfigConsultasIn(BaseModel):
    api_token: SecretStr | None = None
    endpoints: dict[str, str]


def _admin_consultas(rol: str) -> None:
    if rol != "ADMINISTRADOR":
        raise HTTPException(403, "Solo Administración puede configurar APIPERU")


def _estado_config_consultas(
    config: ConfiguracionConsultasEmpresa | None, settings: SettingsDep, gestion: str
) -> dict[str, object]:
    return {
        "token_configurado": bool(api_peru.token_efectivo(config, settings, gestion)),
        "modo": gestion,
        "endpoints": {
            tipo: config.endpoints.get(tipo, url) if config else url
            for tipo, url in consultas_empresas.ENDPOINTS.items()
        },
        "permitidos": consultas_empresas.PERMITIDOS,
    }


@router.get("/consultas/configuracion")
def configuracion_consultas(
    auth: OperativeAuthDep,
    session: SessionDep,
    tenant_id: TenantDep,
    settings: SettingsDep,
) -> dict[str, object]:
    _admin_consultas(auth.rol)
    config, gestion = api_peru.efectiva(session, settings, tenant_id)
    return _estado_config_consultas(config, settings, gestion)


@router.patch("/consultas/configuracion")
def actualizar_configuracion_consultas(
    datos: ConfigConsultasIn,
    auth: OperativeAuthDep,
    session: SessionDep,
    tenant_id: TenantDep,
    settings: SettingsDep,
) -> dict[str, object]:
    _admin_consultas(auth.rol)
    session.scalar(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
    local = session.get(ConfiguracionConsultasEmpresa, tenant_id)
    if api_peru.modo(local, api_peru.plataforma(session)) == "GLOBAL":
        raise HTTPException(403, "APIPERU se gestiona desde SUPERADMIN")
    return guardar_configuracion_apiperu(datos, auth, session, tenant_id, settings, "TENANT")


def guardar_configuracion_apiperu(
    datos: ConfigConsultasIn,
    auth: OperativeAuthDep,
    session: SessionDep,
    tenant_id: TenantDep,
    settings: SettingsDep,
    gestion: Literal["GLOBAL", "TENANT"],
) -> dict[str, object]:
    endpoints = {tipo: api_peru.normalizar(url) for tipo, url in datos.endpoints.items()}
    if endpoints.keys() != consultas_empresas.PERMITIDOS.keys() or any(
        url not in consultas_empresas.PERMITIDOS[tipo] for tipo, url in endpoints.items()
    ):
        raise HTTPException(422, "Seleccione únicamente endpoints autorizados de APIPERU")
    cifrado = None
    if datos.api_token is not None:
        token = api_peru.normalizar(datos.api_token.get_secret_value())
        if (
            not 8 <= len(token) <= 512
            or not token.isascii()
            or not token.isprintable()
            or " " in token
        ):
            raise HTTPException(422, "Formato de token inválido")
        try:
            cifrado = (
                Fernet(settings.consultas_empresas_encryption_key or "")
                .encrypt(token.encode())
                .decode()
            )
        except ValueError:
            raise HTTPException(503, "Cifrado de credenciales sin configurar") from None
    session.scalar(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
    config = session.get(ConfiguracionConsultasEmpresa, tenant_id)
    if config is None:
        heredada = (
            api_peru.configuracion_global(session, settings, tenant_id)
            if gestion == "GLOBAL"
            else None
        )
        config = ConfiguracionConsultasEmpresa(
            tenant_id=tenant_id, token_cifrado=heredada.token_cifrado if heredada else None
        )
        session.add(config)
    config.endpoints = {**endpoints, api_peru.MODO: gestion}
    if cifrado is not None:
        config.token_cifrado = cifrado
    auditoria.registrar(
        session,
        tenant_id,
        "CONFIGURACION_APIPERU_ACTUALIZADA",
        "configuracion_consultas_empresa",
        tenant_id,
        {"actor": auth.codigo, "token_reemplazado": cifrado is not None},
    )
    session.commit()
    return _estado_config_consultas(config, settings, gestion)


def _plataforma_apiperu(auth: OperativeAuthDep, session: SessionDep) -> uuid.UUID:
    if auth.rol != RolMiembro.SUPERADMIN:
        raise HTTPException(403, "Exclusivo de SUPERADMIN")
    global_id = api_peru.plataforma(session)
    if global_id is None or auth.tenant_id != global_id:
        raise HTTPException(403, "Acceso reservado a la plataforma")
    return global_id


@router.get("/consultas/configuracion-global")
def leer_apiperu_global(
    auth: OperativeAuthDep, session: SessionDep, settings: SettingsDep
) -> dict[str, object]:
    global_id = _plataforma_apiperu(auth, session)
    config = api_peru.configuracion_global(session, settings, global_id)
    return _estado_config_consultas(config, settings, "GLOBAL")


@router.patch("/consultas/configuracion-global")
def guardar_apiperu_global(
    datos: ConfigConsultasIn, auth: OperativeAuthDep, session: SessionDep, settings: SettingsDep
) -> dict[str, object]:
    global_id = _plataforma_apiperu(auth, session)
    session.scalar(select(Tenant.id).where(Tenant.id == global_id).with_for_update())
    return guardar_configuracion_apiperu(datos, auth, session, global_id, settings, "GLOBAL")


class ModoApiperuIn(BaseModel):
    modo: Literal["GLOBAL", "TENANT"]


@router.patch("/consultas/configuracion-global/{tenant_id}/modo")
def guardar_modo_apiperu(
    tenant_id: uuid.UUID,
    datos: ModoApiperuIn,
    auth: OperativeAuthDep,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, str]:
    global_id = _plataforma_apiperu(auth, session)
    if tenant_id == global_id:
        raise HTTPException(422, "La plataforma administra la configuración global")
    if session.scalar(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update()) is None:
        raise HTTPException(404, "Administración no encontrada")
    session.scalar(select(Tenant.id).where(Tenant.id == global_id).with_for_update())
    if session.get(ConfiguracionConsultasEmpresa, global_id) is None:
        heredada = api_peru.configuracion_global(session, settings, global_id)
        if heredada is not None:
            session.add(
                ConfiguracionConsultasEmpresa(
                    tenant_id=global_id,
                    token_cifrado=heredada.token_cifrado,
                    endpoints={**heredada.endpoints, api_peru.MODO: "GLOBAL"},
                )
            )
    config = session.get(ConfiguracionConsultasEmpresa, tenant_id)
    if config is None:
        config = ConfiguracionConsultasEmpresa(
            tenant_id=tenant_id, endpoints=dict(consultas_empresas.ENDPOINTS)
        )
        session.add(config)
    config.endpoints = {**config.endpoints, api_peru.MODO: datos.modo}
    auditoria.registrar(
        session,
        tenant_id,
        "MODO_APIPERU_ACTUALIZADO",
        "configuracion_consultas_empresa",
        tenant_id,
        {"actor": auth.codigo, "modo": datos.modo},
    )
    session.commit()
    return {"modo": datos.modo}


@router.post("/{empresa_id}/actualizar-fecha-inscripcion")
def actualizar_fecha_inscripcion(
    empresa_id: uuid.UUID,
    auth: OperativeAuthDep,
    settings: SettingsDep,
    session: SessionDep,
    tenant_id: TenantDep,
) -> dict[str, date | None]:
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(403, "Solo Administración puede actualizar la fecha de inscripción.")
    empresa = session.scalar(
        select(Empresa).where(
            Empresa.id == empresa_id,
            Empresa.tenant_id == tenant_id,
            Empresa.deleted_at.is_(None),
        )
    )
    if empresa is None:
        raise no_encontrado("Empresa")
    ficha = consultar_empresa("sunat", empresa.ruc, auth, settings, session, tenant_id)

    valor = ficha.get("fecha_inscripcion")
    if not isinstance(valor, str) or not valor.strip():
        return {"fecha_inscripcion": None}
    try:
        fecha = (
            datetime.strptime(valor.strip(), "%d/%m/%Y").date()
            if "/" in valor
            else date.fromisoformat(valor.strip())
        )
    except ValueError:
        raise HTTPException(502, "La API devolvió una fecha de inscripción inválida.") from None
    anterior = empresa.fecha_inscripcion
    empresa.fecha_inscripcion = fecha
    auditoria.registrar(
        session,
        tenant_id,
        "EMPRESA_FECHA_INSCRIPCION_CONSULTADA",
        "empresa",
        empresa.id,
        {
            "anterior": anterior.isoformat() if anterior else None,
            "fecha_inscripcion": fecha.isoformat(),
            "actor": auth.codigo,
        },
    )
    session.commit()
    return {"fecha_inscripcion": fecha}


@router.get("/consultas/{tipo}/{ruc}")
def consultar_empresa(
    tipo: Literal["coactiva", "ssco", "domicilio", "sunat"],
    ruc: str,
    auth: OperativeAuthDep,
    settings: SettingsDep,
    session: SessionDep,
    tenant_id: TenantDep,
    buscar_razon: bool = False,
    ssco_apiperu: bool = False,
) -> dict[str, object]:
    if auth.rol not in {
        "ADMINISTRADOR",
        "GERENTE",
        "SECRETARIA",
        "RESPONSABLE",
        "USUARIO",
        "GESTOR",
    }:
        raise HTTPException(403, "Rol sin acceso a consultas de empresas")
    if len(ruc) != 11 or not ruc.isascii() or not ruc.isdigit():
        raise HTTPException(422, "El RUC debe tener 11 dígitos")
    config, gestion = api_peru.efectiva(session, settings, tenant_id)
    token = api_peru.token_efectivo(config, settings, gestion)
    endpoint = config.endpoints.get(tipo) if config else None
    if endpoint not in consultas_empresas.PERMITIDOS[tipo]:
        endpoint = consultas_empresas.ENDPOINTS[tipo]
    if tipo != "ssco" and not token:
        raise HTTPException(
            503, "Credencial de APIPERU no disponible. Revisa la configuración de Administración."
        )
    try:
        if tipo == "ssco":
            try:
                resultado = (
                    consultas_empresas.consultar_ssco_apiperu(ruc, token, endpoint)
                    if ssco_apiperu and token
                    else consultas_empresas.consultar_ssco(ruc)
                )
            except (httpx.HTTPError, ValueError):
                if not ssco_apiperu or not token:
                    raise
                resultado = consultas_empresas.consultar_ssco(ruc)
        elif token and tipo == "coactiva":
            resultado = consultas_empresas.consultar_coactiva(ruc, token, endpoint)
        elif token:
            resultado = consultas_empresas.consultar_ficha(ruc, token, tipo, endpoint)
        else:
            raise ValueError("Servicio sin configurar")
    except httpx.HTTPStatusError as exc:
        if tipo == "sunat":
            raise HTTPException(
                503,
                f"APIPERU respondió con HTTP {exc.response.status_code} al realizar la consulta.",
            ) from None
        raise HTTPException(503, "Consulta no disponible") from None
    except (httpx.HTTPError, ValueError, InvalidOperation):
        detalle = "Consulta no disponible"
        if tipo == "sunat":
            detalle = "No se pudo obtener una ficha válida de APIPERU."
        raise HTTPException(503, detalle) from None
    if buscar_razon and token and not resultado.get("coincidencias"):
        resultado["razon_social"] = consultas_empresas.consultar_razon_social(ruc, token)
    return resultado


class SolicitudClasificacionIn(BaseModel):
    empresa_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


@router.post("/notificar-clasificacion")
def notificar_clasificacion(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: SolicitudClasificacionIn,
) -> dict[str, int]:
    """Solicita revisión al administrador, sin conceder autorización."""
    if auth.rol not in (
        RolMiembro.SUPERADMIN,
        RolMiembro.ADMINISTRADOR,
        RolMiembro.SECRETARIA,
        RolMiembro.USUARIO,
        "GESTOR",
        RolMiembro.RESPONSABLE,
        RolMiembro.GERENTE,
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin permiso para solicitar clasificación")
    empresas = list(
        session.scalars(
            select(Empresa).where(
                Empresa.tenant_id == tenant_id,
                Empresa.deleted_at.is_(None),
                Empresa.id.in_(datos.empresa_ids),
                or_(
                    Empresa.tipo_relacion == "SIN_CLASIFICAR",
                    (Empresa.tipo_relacion.in_(["PROVEEDOR", "AMBOS"]))
                    & (Empresa.clasificacion_proveedor.is_(None)),
                ),
            )
        )
    )
    if not empresas:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No hay empresas pendientes")
    if auth.rol in (
        RolMiembro.USUARIO,
        "GESTOR",
        RolMiembro.RESPONSABLE,
        RolMiembro.GERENTE,
    ):
        if auth.rol == RolMiembro.USUARIO:
            filtro = Expediente.usuario_id == auth.usuario_id
        elif auth.rol == "GESTOR":
            filtro = Expediente.gestor_id == auth.gestor_id
        elif auth.rol == RolMiembro.RESPONSABLE:
            filtro = Expediente.usuario_id.in_(
                select(Miembro.id).where(
                    Miembro.tenant_id == tenant_id,
                    Miembro.responsable_id == auth.miembro_id,
                    Miembro.rol == RolMiembro.USUARIO,
                    Miembro.deleted_at.is_(None),
                )
            )
        else:
            filtro = alcance_expedientes_gerente(auth)
        permitidas = set(
            session.scalars(
                select(Empresa.id).where(
                    Empresa.id.in_([e.id for e in empresas]),
                    exists().where(
                        Expediente.tenant_id == tenant_id,
                        Expediente.deleted_at.is_(None),
                        expediente_tiene_documentos_activos(),
                        filtro,
                        or_(
                            Expediente.emisor_id == Empresa.id,
                            Expediente.receptor_id == Empresa.id,
                        ),
                    ),
                )
            )
        )
        if any(e.id not in permitidas for e in empresas):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Empresa fuera de su ámbito")
    destinatarios = list(
        session.scalars(
            select(CuentaAcceso)
            .join(Miembro, CuentaAcceso.miembro_id == Miembro.id)
            .where(
                CuentaAcceso.tenant_id == tenant_id,
                CuentaAcceso.activo.is_(True),
                CuentaAcceso.deleted_at.is_(None),
                Miembro.rol.in_([RolMiembro.SUPERADMIN, RolMiembro.ADMINISTRADOR]),
                Miembro.activo.is_(True),
                Miembro.deleted_at.is_(None),
                CuentaAcceso.id != auth.cuenta_id,
            )
        )
    )
    if not destinatarios:
        raise HTTPException(status.HTTP_409_CONFLICT, "Sin administrador destinatario")
    detalles = ", ".join(f"{e.ruc} ({e.razon_social})" for e in empresas)
    for destinatario in destinatarios:
        session.add(
            ChatMensaje(
                tenant_id=tenant_id,
                remitente_cuenta_id=auth.cuenta_id,
                destinatario_cuenta_id=destinatario.id,
                texto=(
                    f"Solicitud de autorización y clasificación de empresas "
                    f"por {auth.codigo}: {detalles}"
                )[:2000],
            )
        )
    auditoria.registrar(
        session,
        tenant_id,
        "CLASIFICACION_SOLICITADA",
        "empresa",
        empresas[0].id,
        {"empresa_ids": [str(e.id) for e in empresas], "actor": auth.codigo},
    )
    session.commit()
    return {"empresas": len(empresas), "administradores": len(destinatarios)}


@router.patch("/{empresa_id}", response_model=EmpresaOut)
def actualizar(
    session: SessionDep,
    settings: SettingsDep,
    hoy: HoyDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    empresa_id: uuid.UUID,
    datos: EmpresaActualizar,
) -> Empresa:
    if auth.rol not in (
        RolMiembro.SUPERADMIN,
        RolMiembro.ADMINISTRADOR,
        RolMiembro.SECRETARIA,
        RolMiembro.RESPONSABLE,
        RolMiembro.GERENTE,
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No tiene permiso para modificar Empresas")
    if "fecha_inscripcion" in datos.model_fields_set and auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(403, "Solo Administración puede editar la fecha de inscripción.")
    consulta_empresa = select(Empresa).where(
        Empresa.id == empresa_id, Empresa.tenant_id == tenant_id, Empresa.deleted_at.is_(None)
    )
    if auth.rol == RolMiembro.ADMINISTRADOR and datos.autorizada is True:
        consulta_empresa = consulta_empresa.with_for_update()
    empresa = session.scalar(consulta_empresa)
    if empresa is None:
        raise no_encontrado("Empresa")
    if auth.rol in (RolMiembro.RESPONSABLE, RolMiembro.GERENTE):
        if datos.model_fields_set != {"autorizada"}:
            raise HTTPException(403, "Solo puede autorizar clientes dentro de su ámbito")
        if auth.rol == RolMiembro.RESPONSABLE:
            ámbito = exists().where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.receptor_id == empresa.id,
                Expediente.usuario_id.in_(
                    select(Miembro.id).where(
                        Miembro.tenant_id == tenant_id,
                        Miembro.responsable_id == auth.miembro_id,
                        Miembro.rol == RolMiembro.USUARIO,
                        Miembro.deleted_at.is_(None),
                    )
                ),
            )
        else:
            ámbito = exists().where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.receptor_id == empresa.id,
                alcance_expedientes_gerente(auth),
            )
        if not session.query(ámbito).scalar():
            raise no_encontrado("Empresa")
    anterior = {
        "ruc": empresa.ruc,
        "razon_social": empresa.razon_social,
        "tipo_relacion": empresa.tipo_relacion,
        "clasificacion_proveedor": empresa.clasificacion_proveedor,
        "autorizada": empresa.autorizada,
        "agente_retencion": empresa.agente_retencion,
    }

    if datos.ruc is not None:
        nuevo_ruc = datos.ruc.strip()
        if nuevo_ruc != empresa.ruc:
            duplicada = session.scalar(
                select(Empresa).where(
                    Empresa.tenant_id == tenant_id,
                    Empresa.ruc == nuevo_ruc,
                    Empresa.id != empresa.id,
                )
            )
            if duplicada is not None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Ya existe una empresa registrada con ese RUC",
                )
        if nuevo_ruc != empresa.ruc:
            empresa.fecha_inscripcion = None
        empresa.ruc = nuevo_ruc
    if "fecha_inscripcion" in datos.model_fields_set:
        empresa.fecha_inscripcion = datos.fecha_inscripcion
    if datos.razon_social is not None:
        empresa.razon_social = datos.razon_social.strip()
    if datos.tipo_relacion is not None:
        empresa.tipo_relacion = datos.tipo_relacion
    if "clasificacion_proveedor" in datos.model_fields_set:
        empresa.clasificacion_proveedor = datos.clasificacion_proveedor

    if empresa.tipo_relacion in {"CLIENTE", "SIN_CLASIFICAR"}:
        empresa.clasificacion_proveedor = None

    if datos.autorizada is not None:
        empresa.autorizada = datos.autorizada
    if datos.agente_retencion is not None:
        empresa.agente_retencion = datos.agente_retencion

    cambios: dict[str, object] = datos.model_dump(
        mode="json", exclude_unset=True, exclude_none=True
    )
    auditoria.registrar(
        session,
        tenant_id,
        "EMPRESA_ACTUALIZADA",
        "empresa",
        empresa.id,
        {"anterior": anterior, "nuevo": cambios, "actor": auth.codigo},
    )
    if auth.rol == RolMiembro.ADMINISTRADOR and datos.autorizada is True:
        aprobados = list(
            session.scalars(
                update(Expediente)
                .where(
                    Expediente.tenant_id == tenant_id,
                    Expediente.receptor_id == empresa.id,
                    Expediente.deleted_at.is_(None),
                    Expediente.pendiente_aprobacion.is_(True),
                    expediente_tiene_documentos_activos(),
                )
                .values(pendiente_aprobacion=False)
                .returning(Expediente.id)
            )
        )
        if aprobados:
            session.execute(
                update(Alerta)
                .where(
                    Alerta.tenant_id == tenant_id,
                    Alerta.expediente_id.in_(aprobados),
                    Alerta.tipo == TipoAlerta.RECEPTOR_NO_AUTORIZADO,
                    Alerta.resuelta.is_(False),
                )
                .values(resuelta=True, resuelta_at=ahora())
            )
            auditoria.registrar(
                session,
                tenant_id,
                "EXPEDIENTES_APROBADOS_POR_RECEPTORA",
                "empresa",
                empresa.id,
                {"cantidad": len(aprobados), "actor": auth.codigo},
            )
    campos_cambiados = datos.model_fields_set
    if "autorizada" not in campos_cambiados or campos_cambiados - {"autorizada"}:
        recalcular_expedientes(session, tenant_id, hoy, settings, receptor_id=empresa.id)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Ya existe una empresa registrada con ese RUC",
        ) from exc
    return empresa


class ProveedorAccionIn(BaseModel):
    accion: Literal["ELIMINAR", "DESACTIVAR", "REACTIVAR"]


@router.post("/{empresa_id}/proveedor")
def gestionar_proveedor(
    empresa_id: uuid.UUID,
    datos: ProveedorAccionIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, bool]:
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(403, "Solo Administración puede gestionar el retiro de proveedores")
    empresa = session.scalar(
        select(Empresa)
        .where(
            Empresa.id == empresa_id,
            Empresa.tenant_id == tenant_id,
            Empresa.deleted_at.is_(None),
            Empresa.tipo_relacion.in_(["PROVEEDOR", "AMBOS"]),
        )
        .with_for_update()
    )
    if empresa is None:
        raise no_encontrado("Proveedor")
    if datos.accion == "ELIMINAR":
        empresa_dual = empresa.tipo_relacion == "AMBOS"
        expediente_asociado = Expediente.emisor_id == empresa_id
        if not empresa_dual:
            expediente_asociado = or_(expediente_asociado, Expediente.receptor_id == empresa_id)
        guia_asociada = ReferenciaGRE.emisor_ruc == empresa.ruc
        if not empresa_dual:
            guia_asociada = or_(guia_asociada, ReferenciaGRE.receptor_ruc == empresa.ruc)
        vinculos = [
            exists().where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_asociado,
            ),
            exists().where(
                ReferenciaGRE.tenant_id == tenant_id,
                ReferenciaGRE.documento_id == Documento.id,
                Documento.tenant_id == tenant_id,
                Documento.deleted_at.is_(None),
                guia_asociada,
            ),
            exists().where(
                AsignacionEmpresaGestor.tenant_id == tenant_id,
                AsignacionEmpresaGestor.empresa_id == empresa_id,
                AsignacionEmpresaGestor.activo.is_(True),
            ),
            exists().where(
                SolicitudCargaEmisor.tenant_id == tenant_id,
                SolicitudCargaEmisor.ruc_emisor == empresa.ruc,
                SolicitudCargaEmisor.estado == "PENDIENTE",
            ),
            exists().where(
                AsignacionPedidoGerencia.tenant_id == tenant_id,
                AsignacionPedidoGerencia.proveedor_id == empresa_id,
            ),
        ]
        if not empresa_dual:
            vinculos.extend(
                [
                    exists().where(
                        GerenteEmpresa.tenant_id == tenant_id,
                        GerenteEmpresa.empresa_id == empresa_id,
                    ),
                    exists().where(
                        AbonoClienteERP.tenant_id == tenant_id,
                        AbonoClienteERP.cliente_id == empresa_id,
                    ),
                    exists().where(
                        PedidoGerencia.tenant_id == tenant_id,
                        PedidoGerencia.cliente_id == empresa_id,
                    ),
                    exists().where(
                        ComisionResponsableRegla.tenant_id == tenant_id,
                        ComisionResponsableRegla.cliente_id == empresa_id,
                    ),
                ]
            )
        if session.scalar(select(or_(*vinculos))):
            raise HTTPException(
                409,
                "El proveedor tiene registros vinculados. Revisa sus expedientes o desactívalo.",
            )
        empresa.clasificacion_proveedor = None
        if empresa_dual:
            empresa.tipo_relacion = "CLIENTE"
        else:
            empresa.deleted_at = ahora()
            empresa.autorizada = False
            empresa.recuperar_en_ingesta = True
    else:
        empresa.proveedor_activo = datos.accion == "REACTIVAR"

    auditoria.registrar(
        session,
        tenant_id,
        "GESTION_PROVEEDOR",
        "empresa",
        empresa.id,
        {"ruc": empresa.ruc, "accion": datos.accion, "actor": auth.codigo},
    )
    session.commit()
    return {"ok": True}


@router.post("/eliminar-seleccion", response_model=EmpresasEliminarOut)
def eliminar_seleccion(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    settings: SettingsDep,
    hoy: HoyDep,
    datos: EmpresasEliminarIn,
) -> EmpresasEliminarOut:
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Solo el ADMINISTRADOR del tenant puede eliminar empresas registradas",
        )

    empresas = list(
        session.scalars(
            select(Empresa)
            .where(
                Empresa.tenant_id == tenant_id,
                Empresa.id.in_(datos.empresa_ids),
                Empresa.deleted_at.is_(None),
            )
            .order_by(Empresa.ruc)
            .with_for_update()
        )
    )
    if datos.solo_sin_uso and empresas:
        ids = [empresa.id for empresa in empresas]
        en_uso = session.scalar(
            select(
                or_(
                    exists().where(
                        Expediente.tenant_id == tenant_id,
                        Expediente.deleted_at.is_(None),
                        expediente_tiene_documentos_activos(),
                        or_(Expediente.emisor_id.in_(ids), Expediente.receptor_id.in_(ids)),
                    ),
                    exists().where(
                        AsignacionEmpresaGestor.tenant_id == tenant_id,
                        AsignacionEmpresaGestor.empresa_id.in_(ids),
                        AsignacionEmpresaGestor.activo.is_(True),
                    ),
                    exists().where(
                        GerenteEmpresa.tenant_id == tenant_id,
                        GerenteEmpresa.empresa_id.in_(ids),
                        GerenteEmpresa.activo.is_(True),
                    ),
                    exists().where(
                        SolicitudCargaEmisor.tenant_id == tenant_id,
                        SolicitudCargaEmisor.empresa_id.in_(ids),
                        SolicitudCargaEmisor.estado == "PENDIENTE",
                    ),
                    exists().where(
                        AbonoClienteERP.tenant_id == tenant_id, AbonoClienteERP.cliente_id.in_(ids)
                    ),
                    exists().where(
                        PedidoGerencia.tenant_id == tenant_id,
                        PedidoGerencia.cliente_id.in_(ids),
                        PedidoGerencia.estado == "ACTIVO",
                    ),
                    exists().where(
                        AsignacionPedidoGerencia.tenant_id == tenant_id,
                        AsignacionPedidoGerencia.proveedor_id.in_(ids),
                    ),
                    exists().where(
                        ComisionResponsableRegla.tenant_id == tenant_id,
                        ComisionResponsableRegla.cliente_id.in_(ids),
                    ),
                )
            )
        )
        if en_uso:
            raise HTTPException(409, "La selección incluye empresas en uso.")
    momento = ahora()
    for empresa in empresas:
        empresa.autorizada = False
        empresa.deleted_at = momento
        empresa.recuperar_en_ingesta = datos.solo_sin_uso
        auditoria.registrar(
            session,
            tenant_id,
            "EMPRESA_ELIMINADA_MANUALMENTE",
            "empresa",
            empresa.id,
            {
                "ruc": empresa.ruc,
                "razon_social": empresa.razon_social,
                "actor": auth.codigo,
            },
        )
    for empresa in empresas:
        recalcular_expedientes(session, tenant_id, hoy, settings, receptor_id=empresa.id)
    session.commit()
    return EmpresasEliminarOut(eliminadas=len(empresas))
