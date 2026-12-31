import re
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import Settings
from app.enums import EstadoExpediente, Moneda, TipoAlerta, TipoComprobante, TipoDocumento
from app.models import (
    Alerta,
    AlertaManual,
    Auditoria,
    ChatMensaje,
    CorreccionIA,
    Documento,
    EliminacionArchivoPendiente,
    Empresa,
    Expediente,
    PagoERP,
    ReferenciaGRE,
    RelacionDocumento,
    SolicitudCargaEmisor,
    SolicitudRetiroMISD,
    Tenant,
    ahora,
)


def expediente_tiene_documentos_activos() -> ColumnElement[bool]:
    """Condición SQL compartida para excluir cascarones de todos los listados."""
    return Expediente.documentos.any(
        (Documento.tenant_id == Expediente.tenant_id) & Documento.deleted_at.is_(None)
    )


def obtener_tenant(session: Session, nombre: str) -> Tenant:
    tenant = session.scalar(select(Tenant).where(Tenant.nombre == nombre))
    if tenant is None:
        tenant = Tenant(nombre=nombre)
        session.add(tenant)
        session.flush()
    return tenant


def bloquear_empresas_ingesta(session: Session, tenant_id: uuid.UUID, *rucs: str) -> None:
    # El orden coincide con el retiro administrativo y es independiente de
    # cuál de las empresas actúa como emisor en el comprobante.
    list(
        session.scalars(
            select(Empresa.id)
            .where(Empresa.tenant_id == tenant_id, Empresa.ruc.in_(rucs))
            .order_by(Empresa.ruc)
            .with_for_update()
        )
    )


def obtener_o_crear_empresa(
    session: Session,
    tenant_id: uuid.UUID,
    ruc: str,
    razon_social: str,
    tipo_relacion: str = "SIN_CLASIFICAR",
    recuperar: bool = False,
) -> Empresa:
    empresa = session.scalar(
        select(Empresa).where(Empresa.tenant_id == tenant_id, Empresa.ruc == ruc).with_for_update()
    )
    if empresa is None:
        empresa = Empresa(
            tenant_id=tenant_id,
            ruc=ruc,
            razon_social=razon_social,
            tipo_relacion=tipo_relacion,
        )
        session.add(empresa)
        session.flush()
    else:
        if empresa.deleted_at is not None:
            if not recuperar or not empresa.recuperar_en_ingesta:
                return empresa
            empresa.deleted_at = None
            empresa.recuperar_en_ingesta = False
            empresa.autorizada = False
        actual = empresa.razon_social.strip()
        actual_compacto = "".join(ch for ch in actual.upper() if ch.isalnum())
        placeholder = (
            actual == empresa.ruc
            or actual_compacto in {"RUC", "NRO", "NUMERO", "ELECTRONICO"}
            or re.fullmatch(r"NRO[A-Z0-9]{4}\d{1,8}", actual_compacto) is not None
        )
        if placeholder and razon_social.strip() != ruc:
            empresa.razon_social = razon_social.strip()[:300]

        if tipo_relacion != "SIN_CLASIFICAR":
            actual_tipo = empresa.tipo_relacion
            if actual_tipo == "SIN_CLASIFICAR":
                empresa.tipo_relacion = tipo_relacion
            elif actual_tipo != tipo_relacion and actual_tipo != "AMBOS":
                empresa.tipo_relacion = "AMBOS"

        if empresa.tipo_relacion == "CLIENTE":
            empresa.clasificacion_proveedor = None
        session.flush()
    return empresa


def buscar_expediente(
    session: Session,
    tenant_id: uuid.UUID,
    tipo_comprobante: TipoComprobante,
    serie: str,
    correlativo: str,
    emisor_ruc: str,
    receptor_ruc: str | None = None,
) -> Expediente | None:
    emisor = Empresa.__table__.alias("emisor")
    receptor = Empresa.__table__.alias("receptor")
    consulta = (
        select(Expediente)
        .join(emisor, Expediente.emisor_id == emisor.c.id)
        .join(receptor, Expediente.receptor_id == receptor.c.id)
        .where(
            Expediente.tenant_id == tenant_id,
            Expediente.tipo_comprobante == tipo_comprobante,
            Expediente.serie == serie,
            Expediente.correlativo == str(int(correlativo)),
            Expediente.deleted_at.is_(None),
            emisor.c.ruc == emisor_ruc,
        )
    )
    # En RHE la identidad fiscal del comprobante pertenece al emisor:
    # tenant/administración + RUC emisor + RHE + serie + correlativo.
    # El receptor se conserva para validación, pero no forma parte de la
    # identidad canónica; si cambia, debe tratarse como contradicción del
    # mismo RHE y no como un expediente nuevo.
    if receptor_ruc is not None and tipo_comprobante != TipoComprobante.RHE:
        consulta = consulta.where(receptor.c.ruc == receptor_ruc)
    return session.scalars(consulta).first()


def eliminar_expediente_vacio(
    session: Session,
    expediente: Expediente,
    archivos_pendientes: list[EliminacionArchivoPendiente] | None = None,
) -> bool:
    """Purga un expediente sin documentos activos y sus restos históricos.

    Los documentos activos son una barrera estricta. Las filas ya eliminadas
    lógicamente se limpian junto con sus dependencias y se encolan sus archivos
    para que el borrado físico revalide que ningún documento activo los reutiliza.
    """
    documentos_activos = session.scalar(
        select(Documento.id)
        .where(
            Documento.tenant_id == expediente.tenant_id,
            Documento.expediente_id == expediente.id,
            Documento.deleted_at.is_(None),
        )
        .limit(1)
    )
    if documentos_activos is not None:
        return False

    from app.item_models import AuditoriaFacturaItem, LineaComprobanteItem

    documentos_historicos = list(
        session.scalars(
            select(Documento)
            .where(
                Documento.tenant_id == expediente.tenant_id,
                Documento.expediente_id == expediente.id,
            )
            .with_for_update()
        )
    )
    documento_ids = {documento.id for documento in documentos_historicos}
    solicitudes_carga = (
        list(
            session.scalars(
                select(SolicitudCargaEmisor).where(
                    SolicitudCargaEmisor.tenant_id == expediente.tenant_id,
                    SolicitudCargaEmisor.sha256_archivo.in_(
                        {documento.sha256 for documento in documentos_historicos}
                    ),
                )
            )
        )
        if documentos_historicos
        else []
    )
    solicitudes_carga_ids = {solicitud.id for solicitud in solicitudes_carga}
    solicitudes_misd = set(
        session.scalars(
            select(SolicitudRetiroMISD.id).where(
                SolicitudRetiroMISD.tenant_id == expediente.tenant_id,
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
                PagoERP.tenant_id == expediente.tenant_id,
                PagoERP.voucher_documento_id.in_(documento_ids),
            )
            .values(voucher_documento_id=None)
        )
        session.execute(
            delete(Auditoria).where(
                Auditoria.tenant_id == expediente.tenant_id,
                Auditoria.entidad == "documento",
                Auditoria.entidad_id.in_(documento_ids),
            )
        )
    if solicitudes_carga_ids:
        session.execute(
            delete(Auditoria).where(
                Auditoria.tenant_id == expediente.tenant_id,
                Auditoria.entidad == "solicitud_carga_emisor",
                Auditoria.entidad_id.in_(solicitudes_carga_ids),
            )
        )
        for solicitud_id in solicitudes_carga_ids:
            session.execute(
                delete(AlertaManual).where(
                    AlertaManual.tenant_id == expediente.tenant_id,
                    AlertaManual.mensaje.contains(str(solicitud_id)),
                )
            )
        for solicitud in solicitudes_carga:
            if solicitud.ruta_temporal:
                pendiente = EliminacionArchivoPendiente(
                    tenant_id=expediente.tenant_id,
                    ruta_storage=solicitud.ruta_temporal,
                )
                session.add(pendiente)
                if archivos_pendientes is not None:
                    archivos_pendientes.append(pendiente)
            session.delete(solicitud)
    if documento_ids:
        session.execute(
            delete(Auditoria).where(
                Auditoria.tenant_id == expediente.tenant_id,
                Auditoria.entidad == "solicitud_retiro",
                Auditoria.entidad_id.in_(solicitudes_misd),
            )
        )
        for documento in documentos_historicos:
            pendiente = EliminacionArchivoPendiente(
                tenant_id=expediente.tenant_id,
                ruta_storage=documento.ruta_storage,
            )
            session.add(pendiente)
            if archivos_pendientes is not None:
                archivos_pendientes.append(pendiente)
            session.delete(documento)

    session.execute(
        update(ReferenciaGRE)
        .where(
            ReferenciaGRE.tenant_id == expediente.tenant_id,
            ReferenciaGRE.expediente_id == expediente.id,
        )
        .values(expediente_id=None, resuelta_at=None)
    )
    session.execute(
        delete(Alerta).where(
            Alerta.tenant_id == expediente.tenant_id,
            Alerta.expediente_id == expediente.id,
        )
    )
    session.execute(
        delete(AlertaManual).where(
            AlertaManual.tenant_id == expediente.tenant_id,
            AlertaManual.expediente_id == expediente.id,
        )
    )
    session.execute(
        delete(SolicitudRetiroMISD).where(
            SolicitudRetiroMISD.tenant_id == expediente.tenant_id,
            SolicitudRetiroMISD.expediente_id == expediente.id,
        )
    )
    session.execute(
        delete(AuditoriaFacturaItem).where(
            AuditoriaFacturaItem.tenant_id == expediente.tenant_id,
            AuditoriaFacturaItem.expediente_id == expediente.id,
        )
    )
    session.execute(
        delete(Auditoria).where(
            Auditoria.tenant_id == expediente.tenant_id,
            Auditoria.entidad == "expediente",
            Auditoria.entidad_id == expediente.id,
        )
    )
    if solicitudes_misd:
        session.execute(
            delete(Auditoria).where(
                Auditoria.tenant_id == expediente.tenant_id,
                Auditoria.entidad == "solicitud_retiro",
                Auditoria.entidad_id.in_(solicitudes_misd),
            )
        )
    session.execute(
        delete(ChatMensaje).where(
            ChatMensaje.tenant_id == expediente.tenant_id,
            ChatMensaje.texto.contains(str(expediente.id)),
        )
    )
    session.delete(expediente)
    session.flush()
    return True


def documentos_principales(expediente: Expediente, settings: Settings) -> list[TipoDocumento]:
    requeridos = [TipoDocumento(expediente.tipo_comprobante)]
    supera_umbral = requiere_bancarizacion(expediente.moneda, expediente.importe_total, settings)
    if (
        expediente.tipo_comprobante == TipoComprobante.FACT
        and expediente.requiere_guia
        and not expediente.guia_no_aplica_confirmada
        and supera_umbral
    ):
        requeridos.append(TipoDocumento.GRR)
    if supera_umbral:
        requeridos.append(TipoDocumento.VCHR)
    return requeridos


def tipos_presentes(expediente: Expediente) -> set[str]:
    return {
        d.tipo_documento
        for d in expediente.documentos
        if d.deleted_at is None and d.tipo_documento is not None
    }


def documentos_faltantes(expediente: Expediente, settings: Settings) -> list[TipoDocumento]:
    presentes = tipos_presentes(expediente)
    faltantes = [t for t in documentos_principales(expediente, settings) if t not in presentes]
    if (
        expediente.receptor.agente_retencion
        and not expediente.retencion_no_aplica_confirmada
        and TipoDocumento.RET not in presentes
    ):
        faltantes.append(TipoDocumento.RET)
    return faltantes


def fecha_limite(fecha_emision: date, dia_limite: int) -> date:
    if fecha_emision.month == 12:
        return date(fecha_emision.year + 1, 1, dia_limite)
    return date(fecha_emision.year, fecha_emision.month + 1, dia_limite)


def requiere_bancarizacion(moneda: str, importe: Decimal, settings: Settings) -> bool:
    if moneda == Moneda.USD:
        return importe >= settings.umbral_bancarizacion_usd
    return importe >= settings.umbral_bancarizacion_pen


def calcular_estado(expediente: Expediente, hoy: date, settings: Settings) -> EstadoExpediente:
    presentes = tipos_presentes(expediente)
    falta_principal = any(t not in presentes for t in documentos_principales(expediente, settings))
    if falta_principal:
        if hoy > fecha_limite(expediente.fecha_emision, settings.dia_limite_expediente):
            return EstadoExpediente.ROJO
        return EstadoExpediente.NARANJA
    if (
        expediente.receptor.agente_retencion
        and not expediente.retencion_no_aplica_confirmada
        and TipoDocumento.RET not in presentes
    ):
        return EstadoExpediente.AMARILLO
    return EstadoExpediente.VERDE


def alertas_activas(
    expediente: Expediente, estado: EstadoExpediente, settings: Settings
) -> dict[TipoAlerta, str]:
    presentes = tipos_presentes(expediente)
    numero = f"{expediente.serie}-{expediente.correlativo}"
    activas: dict[TipoAlerta, str] = {}
    if (
        requiere_bancarizacion(expediente.moneda, expediente.importe_total, settings)
        and TipoDocumento.VCHR not in presentes
    ):
        activas[TipoAlerta.BANCARIZACION_SIN_VOUCHER] = (
            f"{numero}: importe {expediente.moneda} {expediente.importe_total} "
            "requiere bancarización y no tiene Voucher."
        )
    if (
        expediente.receptor.agente_retencion
        and not expediente.retencion_no_aplica_confirmada
        and TipoDocumento.RET not in presentes
    ):
        activas[TipoAlerta.RETENCION_PENDIENTE] = (
            f"{numero}: el receptor es agente de retención y falta la constancia."
        )
    if expediente.pendiente_aprobacion:
        activas[TipoAlerta.RECEPTOR_NO_AUTORIZADO] = (
            f"{numero}: el receptor {expediente.receptor.ruc} no está autorizado."
        )
    if estado == EstadoExpediente.ROJO:
        activas[TipoAlerta.EXPEDIENTE_VENCIDO] = (
            f"{numero}: venció el plazo y falta documentación principal."
        )
    return activas


def actualizar_expediente(
    session: Session, expediente: Expediente, hoy: date, settings: Settings
) -> None:
    session.flush()
    session.refresh(expediente, ["documentos", "alertas", "receptor"])
    if expediente.tipo_comprobante == TipoComprobante.FACT and not requiere_bancarizacion(
        expediente.moneda, expediente.importe_total, settings
    ):
        expediente.requiere_guia = False
    estado = calcular_estado(expediente, hoy, settings)
    expediente.estado = estado
    _sincronizar_alertas(session, expediente, alertas_activas(expediente, estado, settings))


def _sincronizar_alertas(
    session: Session, expediente: Expediente, activas: dict[TipoAlerta, str]
) -> None:
    momento: datetime = ahora()
    existentes = {a.tipo: a for a in expediente.alertas}
    for tipo, alerta in existentes.items():
        if tipo in activas:
            alerta.mensaje = activas[TipoAlerta(tipo)]
            alerta.resuelta = False
            alerta.resuelta_at = None
        elif not alerta.resuelta:
            alerta.resuelta = True
            alerta.resuelta_at = momento
    for tipo, mensaje in activas.items():
        if tipo not in existentes:
            session.add(
                Alerta(
                    tenant_id=expediente.tenant_id,
                    expediente_id=expediente.id,
                    tipo=tipo,
                    mensaje=mensaje,
                )
            )


def recalcular_expedientes(
    session: Session,
    tenant_id: uuid.UUID,
    hoy: date,
    settings: Settings,
    receptor_id: uuid.UUID | None = None,
) -> int:
    consulta = select(Expediente).where(
        Expediente.tenant_id == tenant_id,
        Expediente.deleted_at.is_(None),
        expediente_tiene_documentos_activos(),
    )
    if receptor_id is not None:
        consulta = consulta.where(Expediente.receptor_id == receptor_id)
    expedientes = list(session.scalars(consulta))
    for expediente in expedientes:
        actualizar_expediente(session, expediente, hoy, settings)
    return len(expedientes)
