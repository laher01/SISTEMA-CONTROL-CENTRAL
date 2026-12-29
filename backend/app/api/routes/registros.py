import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pypdf.errors import PdfReadError
from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased

from app.api.deps import OperativeAuthDep, SessionDep, SettingsDep, TenantDep
from app.enums import Moneda, RolMiembro, TipoDocumento
from app.models import Documento, Empresa, Expediente, Gestor, Miembro, PermisoConfigurado
from app.schemas import FiltroOpcion, RegistroFila, RegistroOpciones, RegistroResumen
from app.services.ambito_gerencia import alcance_expedientes_gerente
from app.services.expedientes import (
    documentos_faltantes,
    documentos_principales,
    expediente_tiene_documentos_activos,
    tipos_presentes,
)
from app.services.exportacion_excel import exportar_listado
from app.services.filtro_importes import LimiteImporte, filtrar_importes
from app.services.orden_listados import DireccionListado, OrdenListado, ordenar_listado
from app.services.permisos import PERMISO_ELIMINAR_REGISTROS, permiso_habilitado
from app.services.sunat_observaciones import resumir_observaciones_sunat
from app.services.sunat_requerimiento import analizar_requerimiento

router = APIRouter(prefix="/registros", tags=["registros"])

_OPCIONALES_BASE = [
    TipoDocumento.COT,
    TipoDocumento.OC,
    TipoDocumento.REQ,
    TipoDocumento.FOTO,
    TipoDocumento.GRT,
    TipoDocumento.RET,
]


@router.get("/opciones", response_model=RegistroOpciones)
def opciones(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> RegistroOpciones:
    responsables: list[FiltroOpcion] = []
    usuarios: list[FiltroOpcion] = []
    gestores: list[FiltroOpcion] = []

    if auth.rol in (
        RolMiembro.ADMINISTRADOR,
        RolMiembro.GERENTE,
        RolMiembro.SECRETARIA,
    ):
        responsables = [
            FiltroOpcion(id=r.id, codigo=r.codigo, nombre=r.nombre)
            for r in session.scalars(
                select(Miembro)
                .where(
                    Miembro.tenant_id == tenant_id,
                    Miembro.rol == RolMiembro.RESPONSABLE,
                    Miembro.activo.is_(True),
                    Miembro.deleted_at.is_(None),
                )
                .order_by(Miembro.codigo)
            )
        ]
        usuarios = [
            FiltroOpcion(id=u.id, codigo=u.codigo, nombre=u.nombre, responsable_id=u.responsable_id)
            for u in session.scalars(
                select(Miembro)
                .where(
                    Miembro.tenant_id == tenant_id,
                    Miembro.rol == RolMiembro.USUARIO,
                    Miembro.activo.is_(True),
                    Miembro.deleted_at.is_(None),
                )
                .order_by(Miembro.codigo)
            )
        ]
        gestores = [
            FiltroOpcion(
                id=g.id,
                codigo=g.codigo,
                nombre=g.nombre,
                usuario_id=g.usuario_id,
            )
            for g in session.scalars(
                select(Gestor)
                .where(Gestor.tenant_id == tenant_id, Gestor.deleted_at.is_(None))
                .order_by(Gestor.codigo)
            )
        ]
    elif auth.rol == RolMiembro.RESPONSABLE:
        usuarios = [
            FiltroOpcion(id=u.id, codigo=u.codigo, nombre=u.nombre, responsable_id=u.responsable_id)
            for u in session.scalars(
                select(Miembro)
                .where(
                    Miembro.tenant_id == tenant_id,
                    Miembro.responsable_id == auth.miembro_id,
                    Miembro.rol == RolMiembro.USUARIO,
                    Miembro.activo.is_(True),
                    Miembro.deleted_at.is_(None),
                )
                .order_by(Miembro.codigo)
            )
        ]
        gestores = [
            FiltroOpcion(id=g.id, codigo=g.codigo, nombre=g.nombre, usuario_id=g.usuario_id)
            for g in session.scalars(
                select(Gestor)
                .where(
                    Gestor.tenant_id == tenant_id,
                    Gestor.usuario_id.in_([u.id for u in usuarios]),
                    Gestor.deleted_at.is_(None),
                )
                .order_by(Gestor.codigo)
            )
        ]
    elif auth.rol == RolMiembro.USUARIO:
        gestores = [
            FiltroOpcion(id=g.id, codigo=g.codigo, nombre=g.nombre)
            for g in session.scalars(
                select(Gestor)
                .where(
                    Gestor.tenant_id == tenant_id,
                    Gestor.usuario_id == auth.usuario_id,
                    Gestor.deleted_at.is_(None),
                )
                .order_by(Gestor.codigo)
            )
        ]
    if auth.rol == RolMiembro.GERENTE:
        ids_usuarios = set(
            session.scalars(
                select(Expediente.usuario_id).where(
                    Expediente.tenant_id == tenant_id,
                    alcance_expedientes_gerente(auth),
                    Expediente.deleted_at.is_(None),
                    expediente_tiene_documentos_activos(),
                )
            )
        )
        ids_gestores = set(
            session.scalars(
                select(Expediente.gestor_id).where(
                    Expediente.tenant_id == tenant_id,
                    alcance_expedientes_gerente(auth),
                    Expediente.deleted_at.is_(None),
                    expediente_tiene_documentos_activos(),
                )
            )
        )
        usuarios = [u for u in usuarios if u.id in ids_usuarios]
        gestores = [g for g in gestores if g.id in ids_gestores]
    return RegistroOpciones(responsables=responsables, usuarios=usuarios, gestores=gestores)


@router.get("", response_model=RegistroResumen)
def listar(
    session: SessionDep,
    settings: SettingsDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    responsable_id: uuid.UUID | None = None,
    usuario_id: uuid.UUID | None = None,
    gestor_id: uuid.UUID | None = None,
    tipo_empresa: Literal["A", "B"] | None = None,
    emisor: Annotated[str | None, Query(max_length=100)] = None,
    receptor: Annotated[str | None, Query(max_length=100)] = None,
    dia: date | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    importe_minimo: LimiteImporte = None,
    importe_maximo: LimiteImporte = None,
    importe_minimo_estricto: bool = False,
    importe_moneda: Moneda = Moneda.PEN,
    mes: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    formato: Literal["xlsx"] | None = None,
    orden: OrdenListado | None = None,
    direccion: DireccionListado = "asc",
) -> RegistroResumen | Response:
    _validar_filtros(auth.rol, usuario_id, gestor_id)

    usuario = aliased(Miembro)
    responsable = aliased(Miembro)
    gestor = aliased(Gestor)
    emisor_empresa = aliased(Empresa)
    receptor_empresa = aliased(Empresa)

    consulta = (
        select(
            Expediente,
            usuario.codigo,
            usuario.nombre,
            responsable.codigo,
            responsable.nombre,
            gestor.codigo,
            gestor.nombre,
            emisor_empresa.ruc,
            emisor_empresa.razon_social,
            emisor_empresa.clasificacion_proveedor,
            receptor_empresa.ruc,
            receptor_empresa.razon_social,
        )
        .outerjoin(usuario, Expediente.usuario_id == usuario.id)
        .outerjoin(responsable, usuario.responsable_id == responsable.id)
        .outerjoin(gestor, Expediente.gestor_id == gestor.id)
        .join(emisor_empresa, Expediente.emisor_id == emisor_empresa.id)
        .join(receptor_empresa, Expediente.receptor_id == receptor_empresa.id)
        .where(
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
            expediente_tiene_documentos_activos(),
        )
    )

    consulta = _aplicar_ambito(consulta, auth)
    if responsable_id is not None:
        consulta = consulta.where(
            usuario.responsable_id == responsable_id,
            responsable.tenant_id == tenant_id,
            responsable.deleted_at.is_(None),
        )
    if tipo_empresa is not None:
        consulta = consulta.where(emisor_empresa.clasificacion_proveedor == tipo_empresa)
    if usuario_id is not None and auth.rol in (
        RolMiembro.SUPERADMIN,
        RolMiembro.ADMINISTRADOR,
        RolMiembro.GERENTE,
        RolMiembro.SECRETARIA,
        RolMiembro.RESPONSABLE,
    ):
        consulta = consulta.where(Expediente.usuario_id == usuario_id)
    if gestor_id is not None and auth.rol in (
        RolMiembro.SUPERADMIN,
        RolMiembro.ADMINISTRADOR,
        RolMiembro.GERENTE,
        RolMiembro.SECRETARIA,
        RolMiembro.USUARIO,
        RolMiembro.RESPONSABLE,
    ):
        consulta = consulta.where(Expediente.gestor_id == gestor_id)
    if emisor and emisor.strip():
        texto_emisor = emisor.strip().lower()
        consulta = consulta.where(
            (func.lower(emisor_empresa.ruc).contains(texto_emisor, autoescape=True))
            | (func.lower(emisor_empresa.razon_social).contains(texto_emisor, autoescape=True))
        )
    if receptor and receptor.strip():
        texto_receptor = receptor.strip().lower()
        consulta = consulta.where(
            (func.lower(receptor_empresa.ruc).contains(texto_receptor, autoescape=True))
            | (func.lower(receptor_empresa.razon_social).contains(texto_receptor, autoescape=True))
        )
    if dia:
        consulta = consulta.where(Expediente.fecha_emision == dia)
    if fecha_desde:
        consulta = consulta.where(Expediente.fecha_emision >= fecha_desde)
    if fecha_hasta:
        consulta = consulta.where(Expediente.fecha_emision <= fecha_hasta)
    if mes:
        anio, numero_mes = [int(x) for x in mes.split("-")]
        consulta = consulta.where(
            func.extract("year", Expediente.fecha_emision) == anio,
            func.extract("month", Expediente.fecha_emision) == numero_mes,
        )

    consulta = filtrar_importes(
        consulta,
        tenant_id,
        importe_minimo,
        importe_maximo,
        importe_minimo_estricto,
        importe_moneda,
    )
    if formato == "xlsx":
        ids_exportacion = consulta.with_only_columns(Expediente.id, maintain_column_froms=True)
        return exportar_listado(session, tenant_id, ids_exportacion, "registros")
    base = consulta.subquery()
    total = session.execute(
        select(
            func.count(base.c.id),
            func.coalesce(
                func.sum(case((base.c.moneda == Moneda.PEN, base.c.importe_total), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((base.c.moneda == Moneda.USD, base.c.importe_total), else_=0)),
                0,
            ),
        )
    ).one()

    if orden:
        consulta = ordenar_listado(consulta, tenant_id, orden, direccion)
    else:
        consulta = consulta.order_by(
            Expediente.fecha_emision.desc(), Expediente.created_at.desc(), Expediente.id
        )
    filas_query = consulta.limit(limit).offset(offset)

    puede_eliminar_rol = auth.rol != RolMiembro.SUPERADMIN and permiso_habilitado(
        session,
        tenant_id,
        auth.rol,
        PERMISO_ELIMINAR_REGISTROS,
    )
    filas: list[RegistroFila] = []
    for (
        expediente,
        usuario_codigo,
        usuario_nombre,
        responsable_codigo,
        responsable_nombre,
        gestor_codigo,
        gestor_nombre,
        emisor_ruc_fila,
        emisor_nombre,
        clasificacion_proveedor,
        receptor_ruc_fila,
        receptor_nombre,
    ) in session.execute(filas_query):
        requeridos = documentos_principales(expediente, settings)
        presentes = [TipoDocumento(t) for t in tipos_presentes(expediente)]
        faltantes = documentos_faltantes(expediente, settings)
        opcionales = list(_OPCIONALES_BASE)
        for tipo in (TipoDocumento.GRR, TipoDocumento.VCHR):
            if tipo not in requeridos and tipo not in opcionales:
                opcionales.append(tipo)

        mostrar_propiedad = auth.rol != RolMiembro.GERENTE
        puede_eliminar = puede_eliminar_rol and (
            auth.rol == RolMiembro.ADMINISTRADOR
            or (auth.rol == "GESTOR" and expediente.gestor_id == auth.gestor_id)
            or (
                auth.rol == RolMiembro.USUARIO
                and (
                    expediente.usuario_id == auth.usuario_id
                    or bool(
                        expediente.gestor_id
                        and session.scalar(
                            select(Gestor.id).where(
                                Gestor.id == expediente.gestor_id,
                                Gestor.tenant_id == tenant_id,
                                Gestor.usuario_id == auth.usuario_id,
                                Gestor.deleted_at.is_(None),
                            )
                        )
                    )
                )
            )
        )
        filas.append(
            RegistroFila(
                expediente_id=expediente.id,
                estado=expediente.estado,
                usuario_id=expediente.usuario_id if mostrar_propiedad else None,
                usuario_codigo=usuario_codigo if mostrar_propiedad else None,
                usuario_nombre=usuario_nombre if mostrar_propiedad else None,
                gestor_id=expediente.gestor_id if mostrar_propiedad else None,
                gestor_codigo=gestor_codigo if mostrar_propiedad else None,
                gestor_nombre=gestor_nombre if mostrar_propiedad else None,
                responsable_codigo=responsable_codigo if mostrar_propiedad else None,
                responsable_nombre=responsable_nombre if mostrar_propiedad else None,
                fecha_emision=expediente.fecha_emision,
                fecha_registro=expediente.created_at,
                fecha_carga=session.scalar(
                    select(func.min(Documento.created_at)).where(
                        Documento.tenant_id == tenant_id,
                        Documento.expediente_id == expediente.id,
                        Documento.deleted_at.is_(None),
                    )
                ),
                tipo_comprobante=expediente.tipo_comprobante,
                serie=expediente.serie,
                correlativo=expediente.correlativo,
                tipo_empresa=clasificacion_proveedor,
                emisor_ruc=emisor_ruc_fila,
                emisor_razon_social=emisor_nombre,
                receptor_ruc=receptor_ruc_fila,
                receptor_razon_social=receptor_nombre,
                moneda=expediente.moneda,
                importe_total=expediente.importe_total,
                cpe_estado=expediente.cpe_estado,
                documentos_requeridos=requeridos,
                documentos_presentes=presentes,
                documentos_faltantes=faltantes,
                documentos_opcionales=opcionales,
                puede_eliminar=puede_eliminar,
            )
        )

    return RegistroResumen(
        filas=filas,
        total_registros=int(total[0] or 0),
        total_pen=Decimal(total[1] or 0),
        total_usd=Decimal(total[2] or 0),
    )


def _aplicar_ambito(consulta: Any, auth: OperativeAuthDep) -> Any:
    if auth.rol == "GESTOR":
        return consulta.where(Expediente.gestor_id == auth.gestor_id)
    if auth.rol == RolMiembro.USUARIO:
        return consulta.where(Expediente.usuario_id == auth.usuario_id)
    if auth.rol == RolMiembro.RESPONSABLE:
        if auth.miembro_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable sin identidad")
        subordinados = select(Miembro.id).where(
            Miembro.tenant_id == auth.tenant_id,
            Miembro.responsable_id == auth.miembro_id,
            Miembro.rol == RolMiembro.USUARIO,
            Miembro.deleted_at.is_(None),
        )
        return consulta.where(Expediente.usuario_id.in_(subordinados))
    if auth.rol == RolMiembro.GERENTE:
        return consulta.where(alcance_expedientes_gerente(auth))
    return consulta


def _validar_filtros(
    rol: str,
    usuario_id: uuid.UUID | None,
    gestor_id: uuid.UUID | None,
) -> None:
    if rol == "GESTOR" and (usuario_id is not None or gestor_id is not None):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "El Gestor no necesita ni puede cambiar Usuario o Gestor del filtro",
        )
    if rol == RolMiembro.USUARIO and usuario_id is not None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "El Usuario ya está limitado a su propia información",
        )


@router.post("/sunat/observaciones")
def revisar_observaciones_sunat(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    archivo: Annotated[UploadFile, File()],
) -> dict[str, object]:
    """Resume el PDF aportado por el operador sin guardar ni modificar registros."""
    _autorizar_consulta_sunat(session, tenant_id, auth)
    contenido = archivo.file.read(20 * 1024 * 1024 + 1)
    try:
        return resumir_observaciones_sunat(contenido)
    except (ValueError, PdfReadError, OSError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "No se pudo leer el anexo de observaciones"
        ) from exc


def _autorizar_consulta_sunat(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    *,
    contrastar: bool = False,
) -> None:
    if auth.tenant_id != tenant_id or auth.rol not in (
        RolMiembro.ADMINISTRADOR,
        RolMiembro.SECRETARIA,
        RolMiembro.GERENTE,
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Consulta no autorizada")
    if auth.rol == RolMiembro.SECRETARIA:
        permisos = session.scalars(
            select(PermisoConfigurado).where(
                PermisoConfigurado.tenant_id == tenant_id,
                PermisoConfigurado.rol == RolMiembro.SECRETARIA,
                PermisoConfigurado.permiso.in_(
                    ["SECRETARIA_MENU_REGISTROS", "SECRETARIA_MENU_DOCUMENTOS"]
                    if contrastar
                    else ["SECRETARIA_MENU_REGISTROS"]
                ),
            )
        )
        if any(not permiso.habilitado for permiso in permisos):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Módulo desactivado para Secretaría")


@router.post("/sunat/requerimiento")
def revisar_requerimiento_sunat(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    archivo: Annotated[UploadFile, File()],
    ruc_receptor: Annotated[str | None, Form(max_length=11)] = None,
    confirmados: Annotated[str, Form(max_length=500)] = "",
    huella_confirmada: Annotated[str | None, Form(max_length=64)] = None,
) -> dict[str, object]:
    """Extrae solicitudes explícitas y contrasta archivos solo tras confirmación."""
    _autorizar_consulta_sunat(session, tenant_id, auth, contrastar=bool(confirmados))
    seleccion = set(confirmados.split(",")) if confirmados else set()
    contenido = archivo.file.read(20 * 1024 * 1024 + 1)
    try:
        return analizar_requerimiento(
            session,
            auth,
            contenido,
            ruc_receptor=ruc_receptor,
            confirmados=seleccion,
            huella_confirmada=huella_confirmada,
        )
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Consulta no autorizada") from exc
    except (ValueError, PdfReadError, OSError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "PDF o confirmación inválidos. Vuelve a leer el original y verifica el alcance.",
        ) from exc
