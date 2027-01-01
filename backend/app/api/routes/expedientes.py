import json
import re
import tempfile
import uuid
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from sqlalchemy import case, delete, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import InstrumentedAttribute
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement
from starlette.background import BackgroundTask

from app.api.deps import AlmacenDep, HoyDep, OperativeAuthDep, SessionDep, SettingsDep, TenantDep
from app.api.errores import no_encontrado
from app.enums import EstadoExpediente, Moneda, RolMiembro, TipoComprobante, TipoDocumento
from app.models import (
    Alerta,
    AlertaManual,
    AsignacionPagoDocumental,
    Auditoria,
    ChatMensaje,
    CorreccionIA,
    Documento,
    EliminacionArchivoPendiente,
    Empresa,
    Expediente,
    Gestor,
    Miembro,
    PagoDocumental,
    PagoERP,
    ReferenciaGRE,
    RelacionDocumento,
    SolicitudCargaEmisor,
    SolicitudRetiroMISD,
)
from app.schemas import (
    ComprobantePagoExpedienteOut,
    ExpedienteDetalle,
    ExpedienteIn,
    ExpedienteOut,
    GuiaNoAplicaIn,
    ImpresionExpedientesIn,
    Recalculo,
    RetencionExcepcionIn,
)
from app.security import cuenta_administradora_responsable
from app.services import auditoria, validacion_cpe
from app.services.ambito_gerencia import alcance_expedientes_gerente, expediente_visible_gerente
from app.services.eliminacion import (
    procesar_archivo_pendiente,
)
from app.services.expedientes import (
    actualizar_expediente,
    buscar_expediente,
    documentos_faltantes,
    eliminar_expediente_vacio,
    expediente_tiene_documentos_activos,
    fecha_limite,
    recalcular_expedientes,
)
from app.services.exportacion_excel import exportar_listado
from app.services.filtro_importes import LimiteImporte, filtrar_importes
from app.services.ingesta import crear_expediente
from app.services.jerarquia_documental import nombres_jerarquia
from app.services.orden_listados import DireccionListado, OrdenListado, ordenar_listado
from app.services.pdf_consolidado import pdf_con_documentos
from app.services.permisos import (
    PERMISO_ELIMINAR_REGISTROS,
    permiso_habilitado,
)

NUMERO_RE = re.compile(r"^([a-z0-9]{4})-0*(\d+)$")
NUMERO_RHE_RE = re.compile(r"^rhe-([a-z0-9]{4})-0*(\d+)$")

ROLES_CORRECCION_CPE = {
    RolMiembro.ADMINISTRADOR,
    RolMiembro.RESPONSABLE,
    RolMiembro.USUARIO,
    "GESTOR",
}

router = APIRouter(prefix="/expedientes", tags=["expedientes"])


def _campo_ocr_pago(
    documento: Documento, nombre: str
) -> tuple[str | None, str | None, Decimal | None]:
    """Lee un campo del OCR guardado sin cambiar ni confirmar datos del pago."""
    datos = documento.datos_extraidos or {}
    procesamiento = datos.get("procesamiento_documental")
    estructurada = (
        procesamiento.get("extraccion_estructurada") if isinstance(procesamiento, dict) else None
    )
    confirmada = datos.get("extraccion_confirmada")
    fuentes = [confirmada.get("campos") if isinstance(confirmada, dict) else None]
    fuentes.append(estructurada.get("campos") if isinstance(estructurada, dict) else None)
    for campos in fuentes:
        if not isinstance(campos, dict):
            continue
        campo = campos.get(nombre)
        if isinstance(campo, dict):
            valor = campo.get("valor")
            evidencia = campo.get("evidencia")
            confianza = campo.get("confianza")
            try:
                confianza_decimal = Decimal(str(confianza)) if confianza is not None else None
            except (ValueError, ArithmeticError):
                confianza_decimal = None
            return (
                str(valor)[:300] if valor is not None else None,
                str(evidencia)[:500] if evidencia is not None else None,
                confianza_decimal,
            )
        if campo is not None:
            return str(campo)[:300], None, None
    return None, None, None


@router.get("/previsualizar-vacios")
def previsualizar_expedientes_vacios(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, object]:
    """Lista expedientes sin documentos activos sin modificar ningún dato."""
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Administración puede revisar vacíos")

    filas = list(
        session.scalars(
            select(Expediente)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                ~Expediente.id.in_(
                    select(Documento.expediente_id).where(
                        Documento.tenant_id == tenant_id,
                        Documento.expediente_id.is_not(None),
                        Documento.deleted_at.is_(None),
                    )
                ),
            )
            .order_by(Expediente.created_at, Expediente.id)
        )
    )
    resultados: list[dict[str, object]] = []
    for expediente in filas:
        documentos_historicos = (
            session.scalar(
                select(func.count(Documento.id)).where(
                    Documento.tenant_id == tenant_id,
                    Documento.expediente_id == expediente.id,
                )
            )
            or 0
        )
        referencias = (
            session.scalar(
                select(func.count(ReferenciaGRE.id)).where(
                    ReferenciaGRE.tenant_id == tenant_id,
                    ReferenciaGRE.expediente_id == expediente.id,
                )
            )
            or 0
        )
        resultados.append(
            {
                "expediente_id": str(expediente.id),
                "tipo_comprobante": expediente.tipo_comprobante,
                "serie": expediente.serie,
                "correlativo": expediente.correlativo_original or expediente.correlativo,
                "fecha_emision": expediente.fecha_emision.isoformat(),
                "emisor_ruc": expediente.emisor.ruc,
                "receptor_ruc": expediente.receptor.ruc,
                "usuario_id": str(expediente.usuario_id) if expediente.usuario_id else None,
                "gestor_id": str(expediente.gestor_id) if expediente.gestor_id else None,
                "documentos_activos": 0,
                "documentos_historicos": int(documentos_historicos),
                "referencias_gre": int(referencias),
                "requiere_limpieza_historica": documentos_historicos > 0,
                "apto_limpieza_atomica": True,
            }
        )
    return {
        "solo_lectura": True,
        "total": len(resultados),
        "resultados": resultados,
    }


@router.post("/previsualizar-vacios/limpiar")
def limpiar_expedientes_vacios_confirmados(
    session: SessionDep,
    almacen: AlmacenDep,
    settings: SettingsDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    expediente_ids: list[uuid.UUID],
) -> dict[str, object]:
    """Limpia únicamente IDs revisados que sigan sin documentos activos."""
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Administración puede limpiar vacíos")
    if not expediente_ids or len(expediente_ids) > 200:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Seleccione de 1 a 200 expedientes",
        )
    if len(set(expediente_ids)) != len(expediente_ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "IDs repetidos")

    filas = list(
        session.scalars(
            select(Expediente)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                Expediente.id.in_(expediente_ids),
            )
            .with_for_update()
        )
    )
    if len(filas) != len(expediente_ids):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Uno o más expedientes ya no están disponibles",
        )
    sha_archivos = set(
        session.scalars(
            select(Documento.sha256).where(
                Documento.tenant_id == tenant_id,
                Documento.expediente_id.in_(expediente_ids),
            )
        )
    )
    con_documentos = [
        str(fila.id)
        for fila in filas
        if (
            session.scalar(
                select(Documento.id)
                .where(
                    Documento.tenant_id == tenant_id,
                    Documento.expediente_id == fila.id,
                    Documento.deleted_at.is_(None),
                )
                .limit(1)
            )
            is not None
        )
    ]
    if con_documentos:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "mensaje": "La revisión encontró documentos activos; "
                "no se limpió ningún expediente",
                "expedientes": con_documentos,
            },
        )

    pendientes: list[EliminacionArchivoPendiente] = []
    for fila in filas:
        if not eliminar_expediente_vacio(session, fila, pendientes):
            session.rollback()
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "El expediente cambió durante la limpieza",
            )
    session.commit()

    from app.services.cache_ocr import eliminar_cache_ocr

    for sha_archivo in sha_archivos:
        eliminar_cache_ocr(
            sha_archivo,
            str(tenant_id),
            settings.storage_dir / "_ocr_cache",
            settings.max_extracted_chars,
            settings.max_ocr_pdf_pages,
        )

    archivos_eliminados = 0
    for pendiente in pendientes:
        if procesar_archivo_pendiente(session, almacen, pendiente):
            session.delete(pendiente)
            archivos_eliminados += 1
    session.commit()
    return {
        "expedientes_eliminados": len(filas),
        "archivos_eliminados": archivos_eliminados,
        "archivos_pendientes": len(pendientes) - archivos_eliminados,
        "expediente_ids": [str(fila.id) for fila in filas],
    }


@router.post("", response_model=ExpedienteOut, status_code=status.HTTP_201_CREATED)
def crear(
    session: SessionDep,
    settings: SettingsDep,
    hoy: HoyDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: ExpedienteIn,
) -> Expediente:
    if auth.rol == "GESTOR":
        gestor_id = auth.gestor_id
        usuario_id = auth.usuario_id
    elif auth.rol == RolMiembro.USUARIO:
        gestor_id = None
        usuario_id = auth.usuario_id
    else:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Solo un Usuario o Gestor puede crear expedientes operativos",
        )
    existente = buscar_expediente(
        session,
        tenant_id,
        datos.tipo_comprobante,
        datos.serie,
        str(int(datos.correlativo)),
        datos.emisor.ruc,
        datos.receptor.ruc,
    )
    if existente is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"mensaje": "El expediente ya existe", "expediente_id": str(existente.id)},
        )
    try:
        expediente = crear_expediente(
            session,
            settings,
            hoy,
            tenant_id,
            receptor=(datos.receptor.ruc, datos.receptor.razon_social),
            emisor=(datos.emisor.ruc, datos.emisor.razon_social),
            tipo_comprobante=datos.tipo_comprobante,
            serie=datos.serie,
            correlativo=datos.correlativo,
            correlativo_original=datos.correlativo,
            fecha_emision=datos.fecha_emision,
            moneda=datos.moneda,
            importe_total=datos.importe_total,
            requiere_guia=datos.requiere_guia,
            gestor_id=gestor_id,
            usuario_id=usuario_id,
            creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
        )
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "El expediente ya existe") from exc
    return expediente


@router.get("", response_model=list[ExpedienteOut])
def listar(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    estado: EstadoExpediente | None = None,
    receptor_ruc: str | None = None,
    emisor_ruc: str | None = None,
    empresa_emisora: Annotated[str | None, Query(max_length=100)] = None,
    empresa_receptora: Annotated[str | None, Query(max_length=100)] = None,
    tipo_empresa: Literal["A", "B"] | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    importe_minimo: LimiteImporte = None,
    importe_maximo: LimiteImporte = None,
    importe_minimo_estricto: bool = False,
    importe_moneda: Moneda = Moneda.PEN,
    dia: date | None = None,
    responsable_id: uuid.UUID | None = None,
    usuario_id: uuid.UUID | None = None,
    gestor_id: uuid.UUID | None = None,
    pendiente_aprobacion: bool | None = None,
    buscar: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    formato: Literal["xlsx"] | None = None,
    orden: OrdenListado | None = None,
    direccion: DireccionListado = "asc",
) -> list[ExpedienteOut] | Response:
    consulta = select(Expediente).where(
        Expediente.tenant_id == tenant_id,
        Expediente.deleted_at.is_(None),
        expediente_tiene_documentos_activos(),
    )
    if auth.rol == "GESTOR":
        consulta = consulta.where(Expediente.gestor_id == auth.gestor_id)
    elif auth.rol == RolMiembro.USUARIO:
        consulta = consulta.where(Expediente.usuario_id == auth.usuario_id)
    elif auth.rol == RolMiembro.RESPONSABLE:
        consulta = consulta.where(Expediente.usuario_id.in_(_usuarios_responsable(tenant_id, auth)))
    elif auth.rol == RolMiembro.GERENTE:
        consulta = consulta.where(alcance_expedientes_gerente(auth))
    if estado is not None:
        consulta = consulta.where(Expediente.estado == estado)
    if pendiente_aprobacion is not None:
        consulta = consulta.where(Expediente.pendiente_aprobacion == pendiente_aprobacion)
    if responsable_id is not None:
        usuarios_del_responsable = select(Miembro.id).where(
            Miembro.tenant_id == tenant_id,
            Miembro.responsable_id == responsable_id,
            Miembro.rol == RolMiembro.USUARIO,
            Miembro.deleted_at.is_(None),
        )
        consulta = consulta.where(Expediente.usuario_id.in_(usuarios_del_responsable))
    if usuario_id is not None:
        consulta = consulta.where(Expediente.usuario_id == usuario_id)
    if gestor_id is not None:
        consulta = consulta.where(Expediente.gestor_id == gestor_id)
    if empresa_emisora and empresa_emisora.strip():
        proveedor_filtro = aliased(Empresa)
        termino = empresa_emisora.strip().lower()
        consulta = consulta.join(
            proveedor_filtro, Expediente.emisor_id == proveedor_filtro.id
        ).where(
            proveedor_filtro.tenant_id == tenant_id,
            (func.lower(proveedor_filtro.razon_social).contains(termino, autoescape=True))
            | (proveedor_filtro.ruc.contains(termino, autoescape=True)),
        )
    if empresa_receptora and empresa_receptora.strip():
        cliente_filtro = aliased(Empresa)
        termino = empresa_receptora.strip().lower()
        consulta = consulta.join(cliente_filtro, Expediente.receptor_id == cliente_filtro.id).where(
            cliente_filtro.tenant_id == tenant_id,
            (func.lower(cliente_filtro.razon_social).contains(termino, autoescape=True))
            | (cliente_filtro.ruc.contains(termino, autoescape=True)),
        )
    if tipo_empresa is not None or emisor_ruc is not None:
        emisor_aliased = aliased(Empresa)
        consulta = consulta.join(emisor_aliased, Expediente.emisor_id == emisor_aliased.id)
        if tipo_empresa is not None:
            consulta = consulta.where(emisor_aliased.clasificacion_proveedor == tipo_empresa)
        if emisor_ruc is not None:
            consulta = consulta.where(emisor_aliased.ruc == emisor_ruc)
    if dia is not None:
        consulta = consulta.where(Expediente.fecha_emision == dia)
    if fecha_desde is not None:
        consulta = consulta.where(Expediente.fecha_emision >= fecha_desde)
    if fecha_hasta is not None:
        consulta = consulta.where(Expediente.fecha_emision <= fecha_hasta)
    if receptor_ruc is not None:
        consulta = consulta.join(Empresa, Expediente.receptor_id == Empresa.id).where(
            Empresa.ruc == receptor_ruc
        )
    if buscar and buscar.strip():
        texto = buscar.strip().lower()
        if numero_rhe := NUMERO_RHE_RE.match(texto):
            texto = f"{numero_rhe.group(1)}-{int(numero_rhe.group(2))}"
            consulta = consulta.where(Expediente.tipo_comprobante == "RHE")
        elif numero := NUMERO_RE.match(texto):
            texto = f"{numero.group(1)}-{int(numero.group(2))}"
        emisor = aliased(Empresa)
        consulta = consulta.join(emisor, Expediente.emisor_id == emisor.id).where(
            or_(
                func.lower(Expediente.serie + "-" + Expediente.correlativo).contains(
                    texto, autoescape=True
                ),
                emisor.ruc.contains(texto, autoescape=True),
                func.lower(emisor.razon_social).contains(texto, autoescape=True),
            )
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
        return exportar_listado(session, tenant_id, ids_exportacion, "expedientes")
    if orden:
        consulta = ordenar_listado(consulta, tenant_id, orden, direccion)
    else:
        consulta = consulta.order_by(
            Expediente.fecha_emision.desc(), Expediente.created_at.desc(), Expediente.id
        )
    consulta = consulta.limit(limit).offset(offset)
    filas = list(session.scalars(consulta))
    jerarquias = nombres_jerarquia(session, tenant_id, filas)
    ids = [fila.id for fila in filas]
    primeras_cargas: dict[uuid.UUID | None, datetime] = {}
    conteo_documentos: dict[uuid.UUID, int] = {}
    comprobantes_pago: dict[uuid.UUID, list[ComprobantePagoExpedienteOut]] = {}
    if ids:
        datos_documentos = session.execute(
            select(
                Documento.expediente_id,
                func.min(Documento.created_at),
                func.count(Documento.id),
            )
            .where(
                Documento.tenant_id == tenant_id,
                Documento.expediente_id.in_(ids),
                Documento.deleted_at.is_(None),
            )
            .group_by(Documento.expediente_id)
        ).all()
        primeras_cargas = {expediente_id: fecha for expediente_id, fecha, _ in datos_documentos}
        conteo_documentos = {
            expediente_id: cantidad for expediente_id, _, cantidad in datos_documentos
        }
        filas_pago = session.execute(
            select(AsignacionPagoDocumental, PagoDocumental, Documento)
            .join(
                PagoDocumental,
                (PagoDocumental.id == AsignacionPagoDocumental.pago_id)
                & (PagoDocumental.tenant_id == tenant_id),
            )
            .join(
                Documento,
                (Documento.id == PagoDocumental.documento_id) & (Documento.tenant_id == tenant_id),
            )
            .where(
                AsignacionPagoDocumental.tenant_id == tenant_id,
                AsignacionPagoDocumental.expediente_id.in_(ids),
                Documento.deleted_at.is_(None),
            )
            .order_by(PagoDocumental.created_at.desc(), PagoDocumental.id)
        ).all()
        pagos_ids = {pago.id for _, pago, _ in filas_pago}
        facturas_por_pago: dict[uuid.UUID, int] = {}
        if pagos_ids:
            conteos_pago = session.execute(
                select(
                    AsignacionPagoDocumental.pago_id,
                    func.count(func.distinct(AsignacionPagoDocumental.expediente_id)),
                )
                .join(
                    Expediente,
                    (Expediente.id == AsignacionPagoDocumental.expediente_id)
                    & (Expediente.tenant_id == tenant_id),
                )
                .where(
                    AsignacionPagoDocumental.tenant_id == tenant_id,
                    AsignacionPagoDocumental.pago_id.in_(pagos_ids),
                    Expediente.deleted_at.is_(None),
                )
                .group_by(AsignacionPagoDocumental.pago_id)
            ).all()
            facturas_por_pago = {pago_id: int(cantidad) for pago_id, cantidad in conteos_pago}
        for asignacion, pago, documento in filas_pago:
            tipo_ocr, evidencia_tipo, confianza_tipo = _campo_ocr_pago(documento, "tipo_operacion")
            numero_ocr, evidencia_numero, confianza_numero = _campo_ocr_pago(
                documento, "numero_operacion"
            )
            tipo = pago.tipo_operacion
            if not tipo or tipo == "OTRO":
                tipo = tipo_ocr or tipo or "OTRO"
            numero_operacion = pago.numero_operacion or numero_ocr
            facturas_vinculadas = facturas_por_pago.get(pago.id, 0)
            comprobantes_pago.setdefault(asignacion.expediente_id, []).append(
                ComprobantePagoExpedienteOut(
                    pago_id=pago.id,
                    documento_id=pago.documento_id,
                    tipo_operacion=tipo,
                    numero_operacion=numero_operacion,
                    estado_vinculo="COMPARTIDO" if facturas_vinculadas > 1 else "INDIVIDUAL",
                    facturas_vinculadas=facturas_vinculadas,
                    importe_asignado=asignacion.importe_asignado,
                    tipo_operacion_evidencia=evidencia_tipo,
                    numero_operacion_evidencia=evidencia_numero,
                    tipo_operacion_confianza=confianza_tipo,
                    numero_operacion_confianza=confianza_numero,
                )
            )
    return [
        ExpedienteOut.model_validate(fila).model_copy(
            update={
                **jerarquias[fila.id],
                "fecha_carga": primeras_cargas.get(fila.id),
                "documentos_count": conteo_documentos.get(fila.id, 0),
                "comprobantes_pago": comprobantes_pago.get(fila.id, []),
                "puede_eliminar": (
                    permiso_habilitado(session, tenant_id, auth.rol, PERMISO_ELIMINAR_REGISTROS)
                    and (
                        auth.rol == RolMiembro.ADMINISTRADOR
                        or (auth.rol == "GESTOR" and fila.gestor_id == auth.gestor_id)
                        or (
                            auth.rol == RolMiembro.USUARIO
                            and (
                                fila.usuario_id == auth.usuario_id
                                or bool(
                                    fila.gestor_id
                                    and session.scalar(
                                        select(Gestor.id).where(
                                            Gestor.id == fila.gestor_id,
                                            Gestor.tenant_id == tenant_id,
                                            Gestor.usuario_id == auth.usuario_id,
                                            Gestor.deleted_at.is_(None),
                                        )
                                    )
                                )
                            )
                        )
                    )
                ),
            }
        )
        for fila in filas
    ]


@router.get("/resumen-empresas")
def resumen_empresas_por_rol(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    moneda: Literal["PEN", "USD"] | None = None,
    usuario_id: uuid.UUID | None = None,
    gestor_id: uuid.UUID | None = None,
) -> dict[str, object]:
    """Totales de proveedores y clientes, por expedientes reales del ámbito permitido."""
    if fecha_desde and fecha_hasta and fecha_desde > fecha_hasta:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Rango de fechas inválido")
    if auth.rol not in (
        RolMiembro.SUPERADMIN,
        RolMiembro.ADMINISTRADOR,
        RolMiembro.GERENTE,
        RolMiembro.SECRETARIA,
        RolMiembro.RESPONSABLE,
        RolMiembro.USUARIO,
        "GESTOR",
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin acceso al resumen")
    condiciones = [
        Expediente.tenant_id == tenant_id,
        Expediente.deleted_at.is_(None),
        expediente_tiene_documentos_activos(),
    ]
    if fecha_desde:
        condiciones.append(Expediente.fecha_emision >= fecha_desde)
    if fecha_hasta:
        condiciones.append(Expediente.fecha_emision <= fecha_hasta)
    if moneda:
        condiciones.append(Expediente.moneda == moneda)
    if usuario_id is not None:
        condiciones.append(Expediente.usuario_id == usuario_id)
    if gestor_id is not None:
        condiciones.append(Expediente.gestor_id == gestor_id)
        condiciones.append(
            Expediente.usuario_id
            == select(Gestor.usuario_id)
            .where(Gestor.id == gestor_id, Gestor.tenant_id == tenant_id)
            .scalar_subquery()
        )
    if auth.rol == "GESTOR":
        condiciones.append(Expediente.gestor_id == auth.gestor_id)
    elif auth.rol == RolMiembro.USUARIO:
        condiciones.append(Expediente.usuario_id == auth.usuario_id)
    elif auth.rol == RolMiembro.RESPONSABLE:
        if auth.miembro_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable sin identidad")
        propios = select(Miembro.id).where(
            Miembro.tenant_id == tenant_id,
            Miembro.responsable_id == auth.miembro_id,
            Miembro.rol == RolMiembro.USUARIO,
            Miembro.deleted_at.is_(None),
        )
        condiciones.append(Expediente.usuario_id.in_(propios))
    elif auth.rol == RolMiembro.GERENTE:
        condiciones.append(alcance_expedientes_gerente(auth))

    def agrupar(campo: InstrumentedAttribute[uuid.UUID]) -> list[dict[str, object]]:
        filas = session.execute(
            select(
                Empresa.id,
                Empresa.ruc,
                Empresa.razon_social,
                Empresa.fecha_inscripcion,
                Expediente.moneda,
                func.count(Expediente.id),
                func.coalesce(
                    func.sum(
                        case(
                            (Expediente.pendiente_aprobacion.is_(False), Expediente.importe_total),
                            else_=0,
                        )
                    ),
                    0,
                ),
            )
            .join(Empresa, (Empresa.id == campo) & (Empresa.tenant_id == tenant_id))
            .where(*condiciones)
            .group_by(
                Empresa.id,
                Empresa.ruc,
                Empresa.razon_social,
                Empresa.fecha_inscripcion,
                Expediente.moneda,
            )
            .order_by(Empresa.razon_social, Expediente.moneda)
        ).all()
        return [
            {
                "empresa_id": str(eid),
                "ruc": ruc,
                "razon_social": nombre,
                "fecha_inscripcion": fecha_inicio,
                "moneda": divisa,
                "expedientes": cantidad,
                "total": str(total),
            }
            for eid, ruc, nombre, fecha_inicio, divisa, cantidad, total in filas
        ]

    return {
        "proveedores": agrupar(Expediente.emisor_id),
        "clientes": agrupar(Expediente.receptor_id),
    }


@router.get("/resumen")
def resumen_filtrado(
    session: SessionDep,
    settings: SettingsDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    estado: EstadoExpediente | None = None,
    receptor_ruc: str | None = None,
    emisor_ruc: str | None = None,
    empresa_emisora: Annotated[str | None, Query(max_length=100)] = None,
    empresa_receptora: Annotated[str | None, Query(max_length=100)] = None,
    tipo_empresa: Literal["A", "B"] | None = None,
    responsable_id: uuid.UUID | None = None,
    usuario_id: uuid.UUID | None = None,
    gestor_id: uuid.UUID | None = None,
    pendiente_aprobacion: bool | None = None,
    buscar: Annotated[str | None, Query(max_length=100)] = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    importe_minimo: LimiteImporte = None,
    importe_maximo: LimiteImporte = None,
    importe_minimo_estricto: bool = False,
    importe_moneda: Moneda = Moneda.PEN,
    dia: date | None = None,
) -> dict[str, object]:
    consulta = select(Expediente).where(
        Expediente.tenant_id == tenant_id,
        Expediente.deleted_at.is_(None),
        expediente_tiene_documentos_activos(),
    )
    if auth.rol == "GESTOR":
        consulta = consulta.where(Expediente.gestor_id == auth.gestor_id)
    elif auth.rol == RolMiembro.USUARIO:
        consulta = consulta.where(Expediente.usuario_id == auth.usuario_id)
    elif auth.rol == RolMiembro.RESPONSABLE:
        consulta = consulta.where(Expediente.usuario_id.in_(_usuarios_responsable(tenant_id, auth)))
    elif auth.rol == RolMiembro.GERENTE:
        consulta = consulta.where(alcance_expedientes_gerente(auth))
    if estado is not None:
        consulta = consulta.where(Expediente.estado == estado)
    if pendiente_aprobacion is not None:
        consulta = consulta.where(Expediente.pendiente_aprobacion == pendiente_aprobacion)
    if responsable_id is not None:
        usuarios_del_responsable = select(Miembro.id).where(
            Miembro.tenant_id == tenant_id,
            Miembro.responsable_id == responsable_id,
            Miembro.rol == RolMiembro.USUARIO,
            Miembro.deleted_at.is_(None),
        )
        consulta = consulta.where(Expediente.usuario_id.in_(usuarios_del_responsable))
    if usuario_id is not None:
        consulta = consulta.where(Expediente.usuario_id == usuario_id)
    if gestor_id is not None:
        consulta = consulta.where(Expediente.gestor_id == gestor_id)
    if empresa_emisora and empresa_emisora.strip():
        proveedor_filtro = aliased(Empresa)
        termino = empresa_emisora.strip().lower()
        consulta = consulta.join(
            proveedor_filtro, Expediente.emisor_id == proveedor_filtro.id
        ).where(
            proveedor_filtro.tenant_id == tenant_id,
            (func.lower(proveedor_filtro.razon_social).contains(termino, autoescape=True))
            | (proveedor_filtro.ruc.contains(termino, autoescape=True)),
        )
    if empresa_receptora and empresa_receptora.strip():
        cliente_filtro = aliased(Empresa)
        termino = empresa_receptora.strip().lower()
        consulta = consulta.join(cliente_filtro, Expediente.receptor_id == cliente_filtro.id).where(
            cliente_filtro.tenant_id == tenant_id,
            (func.lower(cliente_filtro.razon_social).contains(termino, autoescape=True))
            | (cliente_filtro.ruc.contains(termino, autoescape=True)),
        )
    if tipo_empresa is not None or emisor_ruc is not None or buscar:
        emisor = aliased(Empresa)
        consulta = consulta.join(emisor, Expediente.emisor_id == emisor.id)
        if tipo_empresa is not None:
            consulta = consulta.where(emisor.clasificacion_proveedor == tipo_empresa)
        if emisor_ruc is not None:
            consulta = consulta.where(emisor.ruc == emisor_ruc)
    if receptor_ruc is not None:
        receptor = aliased(Empresa)
        consulta = consulta.join(receptor, Expediente.receptor_id == receptor.id)
        consulta = consulta.where(receptor.ruc == receptor_ruc)
    if dia is not None:
        consulta = consulta.where(Expediente.fecha_emision == dia)
    if fecha_desde is not None:
        consulta = consulta.where(Expediente.fecha_emision >= fecha_desde)
    if fecha_hasta is not None:
        consulta = consulta.where(Expediente.fecha_emision <= fecha_hasta)
    if buscar and buscar.strip():
        texto = buscar.strip().lower()
        if numero_rhe := NUMERO_RHE_RE.match(texto):
            texto = f"{numero_rhe.group(1)}-{int(numero_rhe.group(2))}"
            consulta = consulta.where(Expediente.tipo_comprobante == "RHE")
        elif numero := NUMERO_RE.match(texto):
            texto = f"{numero.group(1)}-{int(numero.group(2))}"
        consulta = consulta.where(
            or_(
                func.lower(Expediente.serie + "-" + Expediente.correlativo).contains(
                    texto, autoescape=True
                ),
                emisor.ruc.contains(texto, autoescape=True),
                func.lower(emisor.razon_social).contains(texto, autoescape=True),
            )
        )
    consulta = filtrar_importes(
        consulta,
        tenant_id,
        importe_minimo,
        importe_maximo,
        importe_minimo_estricto,
        importe_moneda,
    )
    base = consulta.subquery()
    resultado = session.execute(
        select(
            func.count(base.c.id),
            func.coalesce(
                func.sum(case((base.c.moneda == "PEN", base.c.importe_total), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((base.c.moneda == "USD", base.c.importe_total), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (base.c.moneda == "PEN") & base.c.pendiente_aprobacion.is_(False),
                            base.c.importe_total,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (base.c.moneda == "USD") & base.c.pendiente_aprobacion.is_(False),
                            base.c.importe_total,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
    ).one()
    distribucion = session.execute(
        select(
            Empresa.agente_retencion,
            base.c.moneda,
            case(
                (base.c.moneda == "PEN", base.c.importe_total >= settings.umbral_bancarizacion_pen),
                (base.c.moneda == "USD", base.c.importe_total >= settings.umbral_bancarizacion_usd),
                else_=False,
            ).label("bancarizable"),
            func.count(base.c.id),
            func.coalesce(func.sum(base.c.importe_total), 0),
        )
        .join(Empresa, (Empresa.id == base.c.receptor_id) & (Empresa.tenant_id == tenant_id))
        .where(Empresa.deleted_at.is_(None))
        .group_by(Empresa.agente_retencion, base.c.moneda, "bancarizable")
    ).all()
    return {
        "total_expedientes": int(resultado[0]),
        "total_pen": Decimal(resultado[1]),
        "total_pen_autorizado": Decimal(resultado[3]),
        "total_usd": Decimal(resultado[2]),
        "total_usd_autorizado": Decimal(resultado[4]),
        "distribucion": [
            {
                "agente_retencion": bool(agente),
                "moneda": moneda,
                "bancarizable": bool(bancarizable),
                "cantidad": int(cantidad),
                "monto": Decimal(monto),
            }
            for agente, moneda, bancarizable, cantidad, monto in distribucion
        ],
    }


@router.get("/ids", response_model=list[uuid.UUID])
def listar_ids(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    estado: EstadoExpediente | None = None,
    receptor_ruc: str | None = None,
    emisor_ruc: str | None = None,
    empresa_emisora: Annotated[str | None, Query(max_length=100)] = None,
    empresa_receptora: Annotated[str | None, Query(max_length=100)] = None,
    tipo_empresa: Literal["A", "B"] | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    importe_minimo: LimiteImporte = None,
    importe_maximo: LimiteImporte = None,
    importe_minimo_estricto: bool = False,
    importe_moneda: Moneda = Moneda.PEN,
    dia: date | None = None,
    responsable_id: uuid.UUID | None = None,
    usuario_id: uuid.UUID | None = None,
    gestor_id: uuid.UUID | None = None,
    pendiente_aprobacion: bool | None = None,
    buscar: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 1000,
) -> list[uuid.UUID]:
    consulta = select(Expediente.id).where(
        Expediente.tenant_id == tenant_id,
        Expediente.deleted_at.is_(None),
        expediente_tiene_documentos_activos(),
    )
    consulta = consulta.where(_alcance_navegacion(tenant_id, auth))
    if estado is not None:
        consulta = consulta.where(Expediente.estado == estado)
    if pendiente_aprobacion is not None:
        consulta = consulta.where(Expediente.pendiente_aprobacion == pendiente_aprobacion)
    if responsable_id is not None:
        usuarios_del_responsable = select(Miembro.id).where(
            Miembro.tenant_id == tenant_id,
            Miembro.responsable_id == responsable_id,
            Miembro.rol == RolMiembro.USUARIO,
            Miembro.deleted_at.is_(None),
        )
        consulta = consulta.where(Expediente.usuario_id.in_(usuarios_del_responsable))
    if usuario_id is not None:
        consulta = consulta.where(Expediente.usuario_id == usuario_id)
    if gestor_id is not None:
        consulta = consulta.where(Expediente.gestor_id == gestor_id)
    if empresa_emisora and empresa_emisora.strip():
        proveedor_filtro = aliased(Empresa)
        termino = empresa_emisora.strip().lower()
        consulta = consulta.join(
            proveedor_filtro, Expediente.emisor_id == proveedor_filtro.id
        ).where(
            proveedor_filtro.tenant_id == tenant_id,
            (func.lower(proveedor_filtro.razon_social).contains(termino, autoescape=True))
            | (proveedor_filtro.ruc.contains(termino, autoescape=True)),
        )
    if empresa_receptora and empresa_receptora.strip():
        cliente_filtro = aliased(Empresa)
        termino = empresa_receptora.strip().lower()
        consulta = consulta.join(cliente_filtro, Expediente.receptor_id == cliente_filtro.id).where(
            cliente_filtro.tenant_id == tenant_id,
            (func.lower(cliente_filtro.razon_social).contains(termino, autoescape=True))
            | (cliente_filtro.ruc.contains(termino, autoescape=True)),
        )
    if tipo_empresa is not None or emisor_ruc is not None:
        emisor_aliased = aliased(Empresa)
        consulta = consulta.join(emisor_aliased, Expediente.emisor_id == emisor_aliased.id)
        if tipo_empresa is not None:
            consulta = consulta.where(emisor_aliased.clasificacion_proveedor == tipo_empresa)
        if emisor_ruc is not None:
            consulta = consulta.where(emisor_aliased.ruc == emisor_ruc)
    if dia is not None:
        consulta = consulta.where(Expediente.fecha_emision == dia)
    if fecha_desde is not None:
        consulta = consulta.where(Expediente.fecha_emision >= fecha_desde)
    if fecha_hasta is not None:
        consulta = consulta.where(Expediente.fecha_emision <= fecha_hasta)
    if receptor_ruc is not None:
        consulta = consulta.join(Empresa, Expediente.receptor_id == Empresa.id).where(
            Empresa.ruc == receptor_ruc
        )
    if buscar and buscar.strip():
        texto = buscar.strip().lower()
        if numero_rhe := NUMERO_RHE_RE.match(texto):
            texto = f"{numero_rhe.group(1)}-{int(numero_rhe.group(2))}"
            consulta = consulta.where(Expediente.tipo_comprobante == "RHE")
        elif numero := NUMERO_RE.match(texto):
            texto = f"{numero.group(1)}-{int(numero.group(2))}"
        emisor = aliased(Empresa)
        consulta = consulta.join(emisor, Expediente.emisor_id == emisor.id).where(
            or_(
                func.lower(Expediente.serie + "-" + Expediente.correlativo).contains(
                    texto, autoescape=True
                ),
                emisor.ruc.contains(texto, autoescape=True),
                func.lower(emisor.razon_social).contains(texto, autoescape=True),
            )
        )
    consulta = filtrar_importes(
        consulta,
        tenant_id,
        importe_minimo,
        importe_maximo,
        importe_minimo_estricto,
        importe_moneda,
    )
    consulta = consulta.order_by(
        Expediente.fecha_emision.desc(),
        Expediente.created_at.desc(),
        Expediente.id,
    ).limit(limit)
    return list(session.scalars(consulta))


def _usuarios_responsable(tenant_id: uuid.UUID, auth: OperativeAuthDep) -> Select[tuple[uuid.UUID]]:
    if auth.miembro_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable sin ámbito")
    return select(Miembro.id).where(
        Miembro.tenant_id == tenant_id,
        Miembro.responsable_id == auth.miembro_id,
        Miembro.rol == RolMiembro.USUARIO,
        Miembro.deleted_at.is_(None),
    )


def _alcance_navegacion(tenant_id: uuid.UUID, auth: OperativeAuthDep) -> ColumnElement[bool]:
    if auth.rol == "GESTOR":
        return Expediente.gestor_id == auth.gestor_id
    elif auth.rol == RolMiembro.USUARIO:
        return Expediente.usuario_id == auth.usuario_id
    elif auth.rol == RolMiembro.RESPONSABLE:
        return Expediente.usuario_id.in_(_usuarios_responsable(tenant_id, auth))
    elif auth.rol == RolMiembro.GERENTE:
        return alcance_expedientes_gerente(auth)
    return true()


def _visible_para_auth(expediente: Expediente, auth: OperativeAuthDep, session: SessionDep) -> bool:
    if auth.rol == "GESTOR":
        return expediente.gestor_id == auth.gestor_id
    if auth.rol == RolMiembro.USUARIO:
        return expediente.usuario_id == auth.usuario_id
    if auth.rol == RolMiembro.RESPONSABLE:
        return expediente.usuario_id in set(
            session.scalars(_usuarios_responsable(expediente.tenant_id, auth))
        )
    if auth.rol == RolMiembro.GERENTE:
        return expediente_visible_gerente(expediente, auth)
    return True


def _borrar_temporal(ruta: str) -> None:
    Path(ruta).unlink(missing_ok=True)


@router.post("/imprimir-lote")
def imprimir_lote(
    datos: ImpresionExpedientesIn,
    session: SessionDep,
    almacen: AlmacenDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> FileResponse:
    ids_unicos = list(dict.fromkeys(datos.expediente_ids))
    expedientes = list(
        session.scalars(
            select(Expediente).where(
                Expediente.tenant_id == tenant_id,
                Expediente.id.in_(ids_unicos),
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
            )
        )
    )
    por_id = {item.id: item for item in expedientes}
    ordenados: list[Expediente] = []
    for expediente_id in ids_unicos:
        expediente = por_id.get(expediente_id)
        if expediente is None or not _visible_para_auth(expediente, auth, session):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Expediente no encontrado")
        ordenados.append(expediente)

    documentos = list(
        session.scalars(
            select(Documento)
            .where(
                Documento.tenant_id == tenant_id,
                Documento.expediente_id.in_(ids_unicos),
                Documento.deleted_at.is_(None),
            )
            .order_by(Documento.created_at, Documento.id)
        )
    )
    por_expediente: dict[uuid.UUID, list[Documento]] = {}
    for documento in documentos:
        if documento.expediente_id is not None:
            por_expediente.setdefault(documento.expediente_id, []).append(documento)

    writer = PdfWriter()
    pdfs_incluidos = 0
    expedientes_sin_pdf = 0
    for expediente in ordenados:
        incluidos_expediente = 0
        for documento in por_expediente.get(expediente.id, []):
            es_pdf = (
                documento.mime_type.lower() == "application/pdf"
                or documento.nombre_original.lower().endswith(".pdf")
            )
            if not es_pdf:
                continue
            ruta = almacen.ruta_absoluta(documento.ruta_storage)
            try:
                reader = PdfReader(str(ruta))
                for pagina in reader.pages:
                    writer.add_page(pagina)
            except (OSError, PdfReadError) as exc:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"No se pudo preparar para impresión: {documento.nombre_original}",
                ) from exc
            pdfs_incluidos += 1
            incluidos_expediente += 1
        if incluidos_expediente == 0:
            expedientes_sin_pdf += 1

    if len(writer.pages) == 0:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Los expedientes seleccionados no contienen archivos PDF imprimibles",
        )

    with tempfile.NamedTemporaryFile(
        prefix="fact-central-impresion-",
        suffix=".pdf",
        delete=False,
    ) as temporal:
        ruta_temporal = temporal.name
    with open(ruta_temporal, "wb") as destino:
        writer.write(destino)
    writer.close()

    auditoria.registrar(
        session,
        tenant_id,
        "EXPEDIENTES_IMPRESION_GENERADA",
        "tenant",
        tenant_id,
        {
            "actor": auth.codigo,
            "expediente_ids": [str(item.id) for item in ordenados],
            "expedientes": len(ordenados),
            "pdfs": pdfs_incluidos,
            "sin_pdf": expedientes_sin_pdf,
        },
    )
    session.commit()

    return FileResponse(
        ruta_temporal,
        media_type="application/pdf",
        filename="fact-central-expedientes.pdf",
        headers={
            "X-Expedientes-Impresos": str(len(ordenados)),
            "X-Pdfs-Impresos": str(pdfs_incluidos),
            "X-Expedientes-Sin-Pdf": str(expedientes_sin_pdf),
        },
        background=BackgroundTask(_borrar_temporal, ruta_temporal),
    )


@router.get("/{expediente_id}/descargar-pdf")
def descargar_pdf(
    expediente_id: uuid.UUID,
    session: SessionDep,
    almacen: AlmacenDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> FileResponse:
    expediente = session.get(Expediente, expediente_id)
    if (
        expediente is None
        or expediente.tenant_id != tenant_id
        or expediente.deleted_at is not None
        or not _visible_para_auth(expediente, auth, session)
    ):
        raise no_encontrado("Expediente")
    documentos = list(
        session.scalars(
            select(Documento)
            .where(
                Documento.tenant_id == tenant_id,
                Documento.expediente_id == expediente_id,
                Documento.deleted_at.is_(None),
            )
            .order_by(Documento.created_at, Documento.id)
        )
    )
    try:
        writer, visibles, adjuntos = pdf_con_documentos(
            documentos,
            almacen,
            f"{expediente.serie}-{expediente.correlativo}",
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    with tempfile.NamedTemporaryFile(
        prefix="fact-central-pdf-",
        suffix=".pdf",
        delete=False,
    ) as temporal:
        ruta_temporal = temporal.name
    try:
        with open(ruta_temporal, "wb") as destino:
            writer.write(destino)
    except OSError:
        _borrar_temporal(ruta_temporal)
        raise
    finally:
        writer.close()
    auditoria.registrar(
        session,
        tenant_id,
        "EXPEDIENTE_PDF_DESCARGADO",
        "expediente",
        expediente_id,
        {"actor": auth.codigo, "visibles": visibles, "adjuntos": adjuntos},
    )
    session.commit()
    return FileResponse(
        ruta_temporal,
        media_type="application/pdf",
        filename=f"fact-central-{expediente.serie}-{expediente.correlativo}.pdf",
        background=BackgroundTask(_borrar_temporal, ruta_temporal),
    )


@router.get("/{expediente_id}/descargar-zip")
def descargar_zip(
    expediente_id: uuid.UUID,
    session: SessionDep,
    almacen: AlmacenDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> FileResponse:
    """Entrega todos los originales de un expediente autorizado con manifiesto."""
    expediente = session.get(Expediente, expediente_id)
    if (
        expediente is None
        or expediente.tenant_id != tenant_id
        or expediente.deleted_at is not None
        or not _visible_para_auth(expediente, auth, session)
    ):
        raise no_encontrado("Expediente")

    documentos = list(
        session.scalars(
            select(Documento)
            .where(
                Documento.tenant_id == tenant_id,
                Documento.expediente_id == expediente_id,
                Documento.deleted_at.is_(None),
            )
            .order_by(Documento.created_at, Documento.id)
        )
    )
    if not documentos:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "El expediente no contiene documentos"
        )

    # Cuota de exportación: evita agotar disco o memoria con expedientes excesivos.
    if len(documentos) > 200 or sum(d.tamano_bytes for d in documentos) > 500 * 1024 * 1024:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "Expediente demasiado grande para exportación",
        )

    nombre_carpeta = f"expediente-{expediente.id}"
    documentos_manifiesto: list[dict[str, str | None]] = []
    manifiesto = {
        "expediente": str(expediente.id),
        "emisor_ruc": expediente.emisor.ruc,
        "receptor_ruc": expediente.receptor.ruc,
        "comprobante": f"{expediente.tipo_comprobante} {expediente.serie}-{expediente.correlativo}",
        "documentos": documentos_manifiesto,
    }
    with tempfile.NamedTemporaryFile(
        prefix="fact-central-export-",
        suffix=".zip",
        delete=False,
    ) as temporal:
        ruta_temporal = temporal.name
    try:
        with zipfile.ZipFile(ruta_temporal, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for i, doc in enumerate(documentos, start=1):
                extension = Path(doc.nombre_original).suffix.lower()
                if not extension or len(extension) > 12 or not extension[1:].isalnum():
                    extension = ".bin"
                nombre = (
                    f"{nombre_carpeta}/{i:03d}_{doc.tipo_documento or 'OTRO'}_{doc.id}{extension}"
                )
                ruta = almacen.ruta_absoluta(doc.ruta_storage)
                zf.write(ruta, arcname=nombre)
                documentos_manifiesto.append(
                    {
                        "nombre_original": doc.nombre_original,
                        "archivo": nombre,
                        "tipo_documento": doc.tipo_documento,
                        "sha256": doc.sha256,
                        "fecha_carga": doc.created_at.isoformat(),
                    }
                )
            zf.writestr(
                f"{nombre_carpeta}/manifiesto.json",
                json.dumps(manifiesto, ensure_ascii=False, indent=2),
            )
    except (OSError, zipfile.BadZipFile):
        _borrar_temporal(ruta_temporal)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "No se pudo preparar la exportación"
        ) from None

    auditoria.registrar(
        session,
        tenant_id,
        "EXPEDIENTE_ZIP_DESCARGADO",
        "expediente",
        expediente_id,
        {"actor": auth.codigo, "documentos": len(documentos)},
    )
    session.commit()
    return FileResponse(
        ruta_temporal,
        media_type="application/zip",
        filename=f"fact-central-{expediente.serie}-{expediente.correlativo}.zip",
        background=BackgroundTask(_borrar_temporal, ruta_temporal),
    )


@router.post("/recalcular", response_model=Recalculo)
def recalcular(
    session: SessionDep,
    settings: SettingsDep,
    hoy: HoyDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> Recalculo:
    if auth.rol not in (RolMiembro.SUPERADMIN, RolMiembro.ADMINISTRADOR, RolMiembro.SECRETARIA):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "No tiene permiso para recalcular expedientes",
        )
    actualizados = recalcular_expedientes(session, tenant_id, hoy, settings)
    session.commit()
    return Recalculo(actualizados=actualizados)


class CorreccionImporteCpeIn(BaseModel):
    documento_id: uuid.UUID
    importe_total: Decimal = Field(ge=0, max_digits=14, decimal_places=2)


@router.post("/{expediente_id}/corregir-importe-cpe")
def corregir_importe_cpe(
    session: SessionDep,
    settings: SettingsDep,
    hoy: HoyDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    expediente_id: uuid.UUID,
    datos: CorreccionImporteCpeIn,
) -> dict[str, str | None]:
    if auth.rol not in ROLES_CORRECCION_CPE:
        raise HTTPException(403, "No puedes corregir este expediente.")
    expediente = session.scalar(
        select(Expediente)
        .where(
            Expediente.id == expediente_id,
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
            Expediente.tipo_comprobante == TipoComprobante.FACT,
        )
        .with_for_update()
    )
    if expediente is None or not _visible_para_auth(expediente, auth, session):
        raise no_encontrado("Expediente")
    documento = session.scalar(
        select(Documento).where(
            Documento.id == datos.documento_id,
            Documento.tenant_id == tenant_id,
            Documento.expediente_id == expediente_id,
            Documento.deleted_at.is_(None),
            Documento.tipo_documento == TipoDocumento.FACT,
        )
    )
    if documento is None:
        raise no_encontrado("Factura")
    anterior = expediente.importe_total
    if anterior != datos.importe_total:
        pago_asignado = session.scalar(
            select(AsignacionPagoDocumental.id)
            .where(
                AsignacionPagoDocumental.tenant_id == tenant_id,
                AsignacionPagoDocumental.expediente_id == expediente_id,
            )
            .limit(1)
        )
        if pago_asignado is not None:
            raise HTTPException(409, "Revisa el pago asignado antes de cambiar el importe.")
        expediente.importe_total = datos.importe_total
        actual = dict(documento.datos_extraidos or {})
        guardada = actual.get("extraccion_confirmada")
        confirmacion = guardada if isinstance(guardada, dict) else {}
        guardados = confirmacion.get("campos")
        campos = dict(guardados) if isinstance(guardados, dict) else {}
        campos["importe_total"] = str(datos.importe_total)
        actual["extraccion_confirmada"] = {**confirmacion, "version": 2, "campos": campos}
        documento.datos_extraidos = actual
        actualizar_expediente(session, expediente, hoy, settings)
    if expediente.cpe_estado == "INVALIDO":
        expediente.cpe_estado = "PENDIENTE"
    pausa = validacion_cpe.consultar_factura(session, settings, expediente)
    auditoria.registrar(
        session,
        tenant_id,
        "EXPEDIENTE_IMPORTE_CPE_CORREGIDO",
        "expediente",
        expediente.id,
        {
            "actor": auth.codigo,
            "documento_id": str(documento.id),
            "importe_anterior": str(anterior),
            "importe_confirmado": str(datos.importe_total),
            "cpe_estado": expediente.cpe_estado,
        },
    )
    session.commit()
    return {"estado": expediente.cpe_estado, "pausa": pausa}


@router.post("/verificar-cpe-pendiente")
def verificar_cpe_pendiente(
    session: SessionDep,
    settings: SettingsDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    despues_de: uuid.UUID | None = None,
    seleccionado: uuid.UUID | None = None,
) -> dict[str, object]:
    roles = ROLES_CORRECCION_CPE
    if seleccionado is not None:
        roles = roles | {RolMiembro.GERENTE, RolMiembro.SECRETARIA}
    if auth.rol not in roles:
        raise HTTPException(403, "No puedes verificar el historial CPE.")

    consulta = select(Expediente).where(
        Expediente.tenant_id == tenant_id,
        _alcance_navegacion(tenant_id, auth),
        Expediente.deleted_at.is_(None),
        Expediente.tipo_comprobante == TipoComprobante.FACT,
        or_(Expediente.cpe_estado.is_(None), Expediente.cpe_estado == "PENDIENTE"),
        Expediente.documentos.any(
            (Documento.tenant_id == tenant_id)
            & Documento.deleted_at.is_(None)
            & (Documento.tipo_documento == TipoDocumento.FACT)
        ),
    )
    if seleccionado is not None:
        consulta = consulta.where(Expediente.id == seleccionado)
    elif despues_de is not None:
        consulta = consulta.where(Expediente.id > despues_de)
    expediente = session.scalar(consulta.order_by(Expediente.id).limit(1).with_for_update())
    if expediente is None:
        return {"finalizado": True}
    pausa = validacion_cpe.consultar_factura(session, settings, expediente)
    session.commit()
    return {
        "finalizado": False,
        "expediente_id": str(expediente.id),
        "estado": expediente.cpe_estado,
        "pausa": pausa,
    }


@router.get("/periodo-inicial")
def periodo_inicial(
    session: SessionDep,
    hoy: HoyDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    inicio = hoy.replace(day=1)
    if hoy.day <= 6:
        factura_actual = session.scalar(
            select(Expediente.id)
            .where(
                Expediente.tenant_id == tenant_id,
                _alcance_navegacion(tenant_id, auth),
                Expediente.deleted_at.is_(None),
                Expediente.tipo_comprobante == TipoComprobante.FACT,
                Expediente.fecha_emision >= inicio,
                Expediente.fecha_emision <= hoy,
                Expediente.documentos.any(
                    (Documento.tenant_id == tenant_id)
                    & Documento.deleted_at.is_(None)
                    & (Documento.tipo_documento == TipoDocumento.FACT)
                ),
            )
            .limit(1)
        )
        if factura_actual is None:
            inicio = date.fromordinal(inicio.toordinal() - 1)
    return {"mes": inicio.strftime("%Y-%m")}


@router.get("/{expediente_id}", response_model=ExpedienteDetalle)
def detalle(
    session: SessionDep,
    settings: SettingsDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    expediente_id: uuid.UUID,
) -> ExpedienteDetalle:
    expediente = session.get(Expediente, expediente_id)
    if expediente is None or expediente.tenant_id != tenant_id or expediente.deleted_at:
        raise no_encontrado("Expediente")
    if (
        session.scalar(
            select(Documento.id)
            .where(
                Documento.tenant_id == tenant_id,
                Documento.expediente_id == expediente.id,
                Documento.deleted_at.is_(None),
            )
            .limit(1)
        )
        is None
    ):
        raise no_encontrado("Expediente")
    if auth.rol == "GESTOR" and expediente.gestor_id != auth.gestor_id:
        raise no_encontrado("Expediente")
    if not _visible_para_auth(expediente, auth, session):
        raise no_encontrado("Expediente")
    base = ExpedienteOut.model_validate(expediente)
    if auth.rol in (
        RolMiembro.ADMINISTRADOR,
        RolMiembro.SUPERADMIN,
        RolMiembro.SECRETARIA,
        RolMiembro.GERENTE,
        RolMiembro.RESPONSABLE,
    ):
        ruta = nombres_jerarquia(session, tenant_id, [expediente])[expediente.id]
        base = base.model_copy(update=ruta)
    base = base.model_copy(
        update={"documentos_count": sum(1 for d in expediente.documentos if d.deleted_at is None)}
    )
    vecinos = select(Expediente.id).where(
        Expediente.tenant_id == tenant_id,
        Expediente.deleted_at.is_(None),
        expediente_tiene_documentos_activos(),
        _alcance_navegacion(tenant_id, auth),
    )
    fecha = Expediente.fecha_emision
    creado = Expediente.created_at
    identificador = Expediente.id
    misma_fecha = fecha == expediente.fecha_emision
    misma_creacion = creado == expediente.created_at
    anterior = session.scalar(
        vecinos.where(
            or_(
                fecha > expediente.fecha_emision,
                misma_fecha & (creado > expediente.created_at),
                misma_fecha & misma_creacion & (identificador < expediente.id),
            )
        )
        .order_by(fecha, creado, identificador.desc())
        .limit(1)
    )
    siguiente = session.scalar(
        vecinos.where(
            or_(
                fecha < expediente.fecha_emision,
                misma_fecha & (creado < expediente.created_at),
                misma_fecha & misma_creacion & (identificador > expediente.id),
            )
        )
        .order_by(fecha.desc(), creado.desc(), identificador)
        .limit(1)
    )
    return ExpedienteDetalle(
        **base.model_dump(),
        anterior_id=anterior,
        siguiente_id=siguiente,
        documentos=[d for d in expediente.documentos if d.deleted_at is None],
        alertas=expediente.alertas,
        faltantes=documentos_faltantes(expediente, settings),
        fecha_limite=fecha_limite(expediente.fecha_emision, settings.dia_limite_expediente),
    )


@router.patch("/{expediente_id}/guia-no-aplica", response_model=ExpedienteDetalle)
def confirmar_guia_no_aplica(
    session: SessionDep,
    settings: SettingsDep,
    hoy: HoyDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    expediente_id: uuid.UUID,
    datos: GuiaNoAplicaIn,
) -> ExpedienteDetalle:
    expediente = session.scalar(
        select(Expediente)
        .where(
            Expediente.id == expediente_id,
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if expediente is None or expediente.tipo_comprobante != "FACT":
        raise no_encontrado("Expediente")
    if not _visible_para_auth(expediente, auth, session):
        raise no_encontrado("Expediente")
    if auth.rol not in {
        RolMiembro.ADMINISTRADOR,
        RolMiembro.GERENTE,
        RolMiembro.RESPONSABLE,
        RolMiembro.USUARIO,
        "GESTOR",
    }:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No puedes actualizar este expediente")

    anterior = expediente.guia_no_aplica_confirmada
    expediente.guia_no_aplica_confirmada = datos.confirmado
    actualizar_expediente(session, expediente, hoy, settings)
    auditoria.registrar(
        session,
        tenant_id,
        "EXPEDIENTE_GUIA_NO_APLICA_ACTUALIZADA",
        "expediente",
        expediente.id,
        {"actor": auth.codigo, "confirmado_anterior": anterior, "confirmado": datos.confirmado},
    )
    session.commit()
    session.refresh(expediente)
    base = ExpedienteOut.model_validate(expediente)
    base = base.model_copy(
        update={"documentos_count": sum(1 for d in expediente.documentos if d.deleted_at is None)}
    )
    return ExpedienteDetalle(
        **base.model_dump(),
        documentos=[d for d in expediente.documentos if d.deleted_at is None],
        alertas=expediente.alertas,
        faltantes=documentos_faltantes(expediente, settings),
        fecha_limite=fecha_limite(expediente.fecha_emision, settings.dia_limite_expediente),
    )


@router.patch("/{expediente_id}/retencion-excepcion", response_model=ExpedienteDetalle)
def gestionar_excepcion_retencion(
    session: SessionDep,
    settings: SettingsDep,
    hoy: HoyDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    expediente_id: uuid.UUID,
    datos: RetencionExcepcionIn,
) -> ExpedienteDetalle:
    expediente = session.scalar(
        select(Expediente)
        .where(
            Expediente.id == expediente_id,
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if expediente is None or expediente.tipo_comprobante != "FACT":
        raise no_encontrado("Expediente")
    if not _visible_para_auth(expediente, auth, session):
        raise no_encontrado("Expediente")
    if auth.rol not in {
        RolMiembro.ADMINISTRADOR,
        RolMiembro.GERENTE,
        RolMiembro.RESPONSABLE,
        RolMiembro.USUARIO,
        "GESTOR",
    }:
        raise HTTPException(403, "No puedes actualizar este expediente")
    anterior = expediente.retencion_excepcion_motivo
    confirmada_anterior = expediente.retencion_no_aplica_confirmada
    if datos.accion == "SOLICITAR":
        if not expediente.receptor.agente_retencion:
            raise HTTPException(422, "El receptor no figura como agente de retención")
        sustento = (datos.sustento or "").strip()
        if not datos.causal or len(sustento) < 20:
            raise HTTPException(422, "Indique causal legal y sustento de al menos 20 caracteres")
        if confirmada_anterior and auth.rol != RolMiembro.ADMINISTRADOR:
            raise HTTPException(403, "La excepción aprobada requiere revisión administrativa")
        expediente.retencion_excepcion_motivo = f"{datos.causal}: {sustento}"
        expediente.retencion_no_aplica_confirmada = False
    elif datos.accion == "CONFIRMAR":
        if auth.rol != RolMiembro.ADMINISTRADOR:
            raise HTTPException(403, "Solo Administración puede confirmar la excepción")
        if not anterior:
            raise HTTPException(422, "Primero registre el sustento de la excepción")
        expediente.retencion_no_aplica_confirmada = True
    else:
        if confirmada_anterior and auth.rol != RolMiembro.ADMINISTRADOR:
            raise HTTPException(403, "Solo Administración puede retirar una excepción aprobada")
        expediente.retencion_excepcion_motivo = None
        expediente.retencion_no_aplica_confirmada = False
    actualizar_expediente(session, expediente, hoy, settings)
    auditoria.registrar(
        session,
        tenant_id,
        "EXPEDIENTE_RETENCION_EXCEPCION",
        "expediente",
        expediente.id,
        {
            "actor": auth.codigo,
            "accion": datos.accion,
            "motivo_anterior": anterior,
            "motivo": expediente.retencion_excepcion_motivo,
            "confirmada_anterior": confirmada_anterior,
            "confirmada": expediente.retencion_no_aplica_confirmada,
        },
    )
    session.commit()
    session.refresh(expediente)
    base = ExpedienteOut.model_validate(expediente)
    return ExpedienteDetalle(
        **base.model_dump(),
        documentos=[d for d in expediente.documentos if d.deleted_at is None],
        alertas=expediente.alertas,
        faltantes=documentos_faltantes(expediente, settings),
        fecha_limite=fecha_limite(expediente.fecha_emision, settings.dia_limite_expediente),
    )


@router.delete("/{expediente_id}")
def eliminar(
    session: SessionDep,
    settings: SettingsDep,
    almacen: AlmacenDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    expediente_id: uuid.UUID,
) -> dict[str, object]:
    expediente = session.scalar(
        select(Expediente)
        .where(
            Expediente.id == expediente_id,
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if expediente is None:
        raise no_encontrado("Expediente")
    if auth.rol == "GESTOR" and expediente.gestor_id != auth.gestor_id:
        raise no_encontrado("Expediente")
    if auth.rol == RolMiembro.USUARIO:
        gestor_de_usuario = bool(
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
        if expediente.usuario_id != auth.usuario_id and not gestor_de_usuario:
            raise no_encontrado("Expediente")
    if auth.rol == RolMiembro.RESPONSABLE and not _visible_para_auth(expediente, auth, session):
        raise no_encontrado("Expediente")
    if auth.rol == RolMiembro.RESPONSABLE:
        raise HTTPException(409, "El Responsable debe solicitar aprobación a Administración")
    if auth.rol == RolMiembro.SUPERADMIN or not permiso_habilitado(
        session,
        tenant_id,
        auth.rol,
        PERMISO_ELIMINAR_REGISTROS,
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "No tiene permiso para eliminar registros",
        )

    documentos = list(
        session.scalars(
            select(Documento)
            .where(Documento.tenant_id == tenant_id, Documento.expediente_id == expediente.id)
            .with_for_update()
        )
    )
    from app.item_models import LineaComprobanteItem
    from app.services.cache_ocr import eliminar_cache_ocr

    documento_ids = {documento.id for documento in documentos}
    sha_archivos = {documento.sha256 for documento in documentos}
    solicitudes_carga = (
        list(
            session.scalars(
                select(SolicitudCargaEmisor).where(
                    SolicitudCargaEmisor.tenant_id == tenant_id,
                    SolicitudCargaEmisor.sha256_archivo.in_(sha_archivos),
                )
            )
        )
        if sha_archivos
        else []
    )
    ids_solicitudes_carga = {solicitud.id for solicitud in solicitudes_carga}
    sha_por_ruta = {documento.ruta_storage: documento.sha256 for documento in documentos}
    for solicitud in solicitudes_carga:
        if solicitud.ruta_temporal:
            sha_por_ruta[solicitud.ruta_temporal] = solicitud.sha256_archivo
        session.execute(
            delete(AlertaManual).where(
                AlertaManual.tenant_id == tenant_id,
                AlertaManual.mensaje.contains(str(solicitud.id)),
            )
        )
        session.delete(solicitud)
    solicitudes_ids = set(
        session.scalars(
            select(SolicitudRetiroMISD.id).where(
                SolicitudRetiroMISD.tenant_id == tenant_id,
                SolicitudRetiroMISD.expediente_id == expediente.id,
            )
        )
    )
    if documento_ids:
        session.execute(
            delete(RelacionDocumento).where(
                RelacionDocumento.origen_id.in_(documento_ids)
                | RelacionDocumento.destino_id.in_(documento_ids)
            )
        )
        session.execute(delete(ReferenciaGRE).where(ReferenciaGRE.documento_id.in_(documento_ids)))
        session.execute(delete(CorreccionIA).where(CorreccionIA.documento_id.in_(documento_ids)))
        session.execute(
            delete(LineaComprobanteItem).where(LineaComprobanteItem.documento_id.in_(documento_ids))
        )
        session.execute(
            update(PagoERP)
            .where(
                PagoERP.tenant_id == tenant_id,
                PagoERP.voucher_documento_id.in_(documento_ids),
            )
            .values(voucher_documento_id=None)
        )
    session.execute(
        delete(Auditoria).where(
            Auditoria.tenant_id == tenant_id,
            Auditoria.entidad_id.in_(
                documento_ids | solicitudes_ids | ids_solicitudes_carga | {expediente.id}
            ),
            Auditoria.entidad.in_(
                {"documento", "solicitud_retiro", "solicitud_carga_emisor", "expediente"}
            ),
        )
    )
    session.execute(
        delete(ChatMensaje).where(
            ChatMensaje.tenant_id == tenant_id,
            ChatMensaje.texto.contains(str(expediente.id)),
        )
    )
    session.execute(
        delete(SolicitudRetiroMISD).where(
            SolicitudRetiroMISD.tenant_id == tenant_id,
            SolicitudRetiroMISD.expediente_id == expediente.id,
        )
    )
    rutas = [documento.ruta_storage for documento in documentos] + [
        solicitud.ruta_temporal for solicitud in solicitudes_carga if solicitud.ruta_temporal
    ]
    pendientes = [
        EliminacionArchivoPendiente(tenant_id=tenant_id, ruta_storage=ruta) for ruta in rutas
    ]
    session.add_all(pendientes)
    session.execute(
        delete(Alerta).where(
            Alerta.tenant_id == tenant_id,
            Alerta.expediente_id == expediente.id,
        )
    )
    session.execute(
        delete(AlertaManual).where(
            AlertaManual.tenant_id == tenant_id,
            AlertaManual.expediente_id == expediente.id,
        )
    )
    for documento in documentos:
        session.delete(documento)
    session.delete(expediente)
    session.commit()
    for sha_archivo in set(sha_por_ruta.values()):
        eliminar_cache_ocr(
            sha_archivo,
            str(tenant_id),
            settings.storage_dir / "_ocr_cache",
            settings.max_extracted_chars,
            settings.max_ocr_pdf_pages,
        )
    archivos_eliminados = 0
    for pendiente in pendientes:
        if procesar_archivo_pendiente(session, almacen, pendiente):
            archivos_eliminados += 1
            session.delete(pendiente)
    session.commit()
    return {
        "documentos_eliminados": len(documentos),
        "archivos_eliminados": archivos_eliminados,
        "archivos_pendientes": len(pendientes) - archivos_eliminados,
    }


@router.post("/{expediente_id}/restaurar")
def restaurar_expediente(expediente_id: uuid.UUID) -> None:
    """La eliminación es definitiva; cree un expediente nuevo al reingresar."""
    raise HTTPException(
        status.HTTP_410_GONE,
        "La restauración fue retirada. Vuelva a cargar los documentos "
        "para crear un expediente nuevo.",
    )
