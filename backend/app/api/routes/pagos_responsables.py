"""Comisiones auditables y pagos exclusivamente a Responsables por Gerencia."""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import Subquery

from app.api.deps import OperativeAuthDep, SessionDep, SettingsDep, TenantDep
from app.enums import RolMiembro
from app.models import (
    Auditoria,
    ChatMensaje,
    ComisionResponsableRegla,
    CuentaAcceso,
    Empresa,
    Expediente,
    GerenteEmpresa,
    GerenteResponsable,
    Miembro,
    MovimientoPagoResponsable,
    PagoResponsableERP,
    PedidoGerencia,
    SolicitudCobroResponsableERP,
)
from app.services import auditoria
from app.services.bloqueo_financiero_misd import bloquear_tenant_financiero
from app.services.expedientes import expediente_tiene_documentos_activos

router = APIRouter(prefix="/pagos-responsables", tags=["pagos-responsables"])
MONEDAS = {"PEN", "USD"}
CENTIMO = Decimal("0.01")
ROLES_LECTURA = (
    RolMiembro.SUPERADMIN,
    RolMiembro.ADMINISTRADOR,
    RolMiembro.GERENTE,
    RolMiembro.RESPONSABLE,
)


class ReglaComisionIn(BaseModel):
    responsable_id: uuid.UUID
    cliente_id: uuid.UUID
    porcentaje: Decimal = Field(ge=0, le=100, max_digits=7, decimal_places=4)
    motivo: str = Field(min_length=5, max_length=500)


class ProgramarPagoResponsableIn(BaseModel):
    responsable_id: uuid.UUID
    desde: date
    hasta: date
    moneda: str = Field(pattern="^(PEN|USD)$")
    observacion: str | None = Field(default=None, max_length=500)


class ConfirmarPagoResponsableIn(BaseModel):
    fecha_pago: date
    referencia_pago: str = Field(min_length=4, max_length=160)


def _ambito(auth: OperativeAuthDep, responsable_id: uuid.UUID | None = None) -> None:
    if auth.rol not in ROLES_LECTURA:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin acceso al resumen de responsables")
    if auth.rol == RolMiembro.RESPONSABLE and (
        auth.miembro_id is None
        or (responsable_id is not None and responsable_id != auth.miembro_id)
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Fuera de su equipo")


def _responsable(session: SessionDep, tenant_id: uuid.UUID, responsable_id: uuid.UUID) -> Miembro:
    r = session.get(Miembro, responsable_id)
    if (
        r is None
        or r.tenant_id != tenant_id
        or r.rol != RolMiembro.RESPONSABLE
        or not r.activo
        or r.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Responsable inválido")
    return r


def _periodo(desde: date, hasta: date, moneda: str) -> None:
    if hasta < desde or (hasta - desde).days > 366:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Periodo inválido: máximo 367 días"
        )
    if moneda not in MONEDAS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Moneda inválida")


def _redondear(valor: Decimal) -> Decimal:
    return valor.quantize(CENTIMO, rounding=ROUND_HALF_UP)


def _candidatos_gerencia(tenant_id: uuid.UUID, desde: date, hasta: date, moneda: str) -> Subquery:
    gerente = aliased(Miembro)
    return (
        select(
            Expediente.id.label("expediente_id"),
            GerenteResponsable.gerente_id.label("gerente_id"),
        )
        .join(Miembro, Miembro.id == Expediente.usuario_id)
        .join(
            GerenteResponsable,
            and_(
                GerenteResponsable.tenant_id == tenant_id,
                GerenteResponsable.responsable_id == Miembro.responsable_id,
                GerenteResponsable.activo.is_(True),
            ),
        )
        .join(
            GerenteEmpresa,
            and_(
                GerenteEmpresa.tenant_id == tenant_id,
                GerenteEmpresa.gerente_id == GerenteResponsable.gerente_id,
                GerenteEmpresa.empresa_id == Expediente.receptor_id,
                GerenteEmpresa.activo.is_(True),
            ),
        )
        .join(
            gerente,
            and_(
                gerente.id == GerenteResponsable.gerente_id,
                gerente.tenant_id == tenant_id,
                gerente.rol == RolMiembro.GERENTE,
                gerente.activo.is_(True),
                gerente.deleted_at.is_(None),
            ),
        )
        .where(
            Expediente.tenant_id == tenant_id,
            Expediente.fecha_emision.between(desde, hasta),
            Expediente.moneda == moneda,
            Expediente.deleted_at.is_(None),
            Miembro.tenant_id == tenant_id,
            Miembro.rol == RolMiembro.USUARIO,
            Miembro.deleted_at.is_(None),
            Miembro.responsable_id.is_not(None),
        )
        .distinct()
        .subquery()
    )


def _gerencia_resuelta(tenant_id: uuid.UUID, desde: date, hasta: date, moneda: str) -> Subquery:
    """Resuelve el Gerente desde Organización y no exige que exista un pedido.

    Una relación compartida solo se resuelve cuando el expediente ya tiene un
    gerente explícito que sigue siendo candidato; el resto queda para revisión.
    Se preservan también asignaciones explícitas históricas hechas antes de que
    la Organización tuviera estas relaciones.
    """
    candidatos = _candidatos_gerencia(tenant_id, desde, hasta, moneda)
    candidatos_contados = select(
        candidatos.c.expediente_id,
        candidatos.c.gerente_id,
        func.count().over(partition_by=candidatos.c.expediente_id).label("cantidad"),
    ).subquery()
    gerente_guardado = aliased(Miembro)
    # Expediente.gerente_id is a prior explicit financial attribution. Keep it
    # stable even if the current portfolio changes, so settled production is
    # never reassigned to another Gerente and offered for a second payment.
    asignacion_guardada = and_(
        Expediente.gerente_id.is_not(None),
        gerente_guardado.tenant_id == tenant_id,
        gerente_guardado.rol == RolMiembro.GERENTE,
        gerente_guardado.deleted_at.is_(None),
    )
    return (
        select(
            Expediente.id.label("expediente_id"),
            case(
                (asignacion_guardada, Expediente.gerente_id),
                (candidatos_contados.c.cantidad == 1, candidatos_contados.c.gerente_id),
                else_=Expediente.gerente_id,
            ).label("gerente_id"),
        )
        .select_from(Expediente)
        .outerjoin(
            candidatos_contados,
            and_(
                Expediente.id == candidatos_contados.c.expediente_id,
                candidatos_contados.c.cantidad == 1,
            ),
        )
        .outerjoin(gerente_guardado, gerente_guardado.id == Expediente.gerente_id)
        .where(
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
            Expediente.fecha_emision.between(desde, hasta),
            Expediente.moneda == moneda,
            or_(
                asignacion_guardada,
                and_(
                    Expediente.gerente_id.is_(None),
                    candidatos_contados.c.cantidad == 1,
                ),
            ),
        )
        .subquery()
    )


def _tasa_responsable(responsable: Miembro | None, es_agente: bool) -> Decimal:
    tasa = None
    if responsable is not None:
        tasa = responsable.porcentaje_con_agente if es_agente else responsable.porcentaje_sin_agente
    return tasa if tasa is not None else Decimal("3.0" if es_agente else "3.5")


def _calculo(
    session: SessionDep,
    tenant_id: uuid.UUID,
    desde: date,
    hasta: date,
    moneda: str,
    responsable_id: uuid.UUID | None,
    gerente_id: uuid.UUID | None = None,
) -> dict[str, object]:
    _periodo(desde, hasta, moneda)
    usuario = Miembro
    gerente_resuelto = _gerencia_resuelta(tenant_id, desde, hasta, moneda)
    consulta = (
        select(
            usuario.responsable_id,
            Empresa.id,
            Empresa.ruc,
            Empresa.razon_social,
            Empresa.agente_retencion,
            func.sum(Expediente.importe_total).label("produccion"),
        )
        .join(usuario, Expediente.usuario_id == usuario.id)
        .join(Empresa, Expediente.receptor_id == Empresa.id)
        .join(gerente_resuelto, gerente_resuelto.c.expediente_id == Expediente.id)
        .where(
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
            expediente_tiene_documentos_activos(),
            Expediente.fecha_emision >= desde,
            Expediente.fecha_emision <= hasta,
            Expediente.moneda == moneda,
            usuario.tenant_id == tenant_id,
            usuario.rol == RolMiembro.USUARIO,
            usuario.deleted_at.is_(None),
            usuario.responsable_id.is_not(None),
            Empresa.tenant_id == tenant_id,
            Empresa.deleted_at.is_(None),
            Expediente.pendiente_aprobacion.is_(False),
        )
    )
    if responsable_id is not None:
        consulta = consulta.where(usuario.responsable_id == responsable_id)
    if gerente_id is not None:
        consulta = consulta.where(gerente_resuelto.c.gerente_id == gerente_id)
    consulta = consulta.group_by(
        usuario.responsable_id,
        Empresa.id,
        Empresa.ruc,
        Empresa.razon_social,
        Empresa.agente_retencion,
    )
    agrupados = list(session.execute(consulta))
    ids_responsables = {r[0] for r in agrupados}
    ids_clientes = {r[1] for r in agrupados}
    responsables = {
        r.id: r
        for r in session.scalars(
            select(Miembro).where(
                Miembro.tenant_id == tenant_id,
                Miembro.id.in_(ids_responsables),
                Miembro.rol == RolMiembro.RESPONSABLE,
                Miembro.deleted_at.is_(None),
            )
        )
    }
    reglas = {
        (r.responsable_id, r.cliente_id): r
        for r in session.scalars(
            select(ComisionResponsableRegla).where(
                ComisionResponsableRegla.tenant_id == tenant_id,
                ComisionResponsableRegla.responsable_id.in_(ids_responsables),
                ComisionResponsableRegla.cliente_id.in_(ids_clientes),
            )
        )
    }
    # Se comparan los pedidos de meses incluidos; un rango parcial compara
    # igualmente el pedido mensual, explicitado en el frontend.
    primer_mes = desde.replace(day=1)
    ultimo_mes = hasta.replace(day=1)
    pedidos: dict[tuple[uuid.UUID | None, uuid.UUID], Decimal] = {}
    for pedido_item in session.scalars(
        select(PedidoGerencia).where(
            PedidoGerencia.tenant_id == tenant_id,
            PedidoGerencia.periodo_mes >= primer_mes,
            PedidoGerencia.periodo_mes <= ultimo_mes,
            PedidoGerencia.moneda == moneda,
            PedidoGerencia.estado != "CANCELADO",
            PedidoGerencia.gerente_id == gerente_id
            if gerente_id is not None
            else PedidoGerencia.gerente_id.is_not(None),
        )
    ):
        llave = (pedido_item.responsable_id, pedido_item.cliente_id)
        pedidos[llave] = pedidos.get(llave, Decimal("0")) + Decimal(pedido_item.monto_solicitado)
    filas: list[dict[str, object]] = []
    total_produccion = Decimal("0")
    total_comisiones = Decimal("0")
    for rid, cid, ruc, empresa, es_agente, base in agrupados:
        responsable = responsables.get(rid)
        if responsable is None:
            continue
        importe = Decimal(base)
        regla = reglas.get((rid, cid))
        porcentaje = (
            Decimal(regla.porcentaje) if regla else _tasa_responsable(responsable, es_agente)
        )
        comision = _redondear(importe * porcentaje / Decimal("100"))
        pedido_base = pedidos.get((rid, cid), Decimal("0"))
        exceso = max(importe - pedido_base, Decimal("0"))
        filas.append(
            {
                "responsable_id": str(rid),
                "responsable_codigo": responsable.codigo,
                "responsable_nombre": responsable.nombre,
                "cliente_id": str(cid),
                "cliente_ruc": ruc,
                "cliente_nombre": empresa,
                "agente_retencion": bool(es_agente),
                "produccion": str(_redondear(importe)),
                "porcentaje": str(porcentaje),
                "porcentaje_personalizado": regla is not None,
                "comision": str(comision),
                "pedido": str(_redondear(pedido_base)),
                "exceso": str(_redondear(exceso)),
            }
        )
        total_produccion += importe
        total_comisiones += comision
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "moneda": moneda,
        "total_produccion": str(_redondear(total_produccion)),
        "total_comisiones": str(_redondear(total_comisiones)),
        "filas": filas,
    }


@router.get("/resumen")
def resumen(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    desde: date,
    hasta: date,
    moneda: str = "PEN",
) -> dict[str, object]:
    _ambito(auth)
    responsable_id = auth.miembro_id if auth.rol == RolMiembro.RESPONSABLE else None
    gerente_id = auth.miembro_id if auth.rol == RolMiembro.GERENTE else None
    if auth.rol == RolMiembro.GERENTE and gerente_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Gerente sin identidad")
    resultado = _calculo(session, tenant_id, desde, hasta, moneda, responsable_id, gerente_id)
    if auth.rol == RolMiembro.GERENTE and auth.codigo == "GRTEGLOBAL":
        # Solo informativo: sin pedido/gerente verificados no genera comisiones pagables.
        consulta_historica = (
            select(
                Miembro.responsable_id,
                func.sum(Expediente.importe_total),
                func.count(Expediente.id),
            )
            .outerjoin(Miembro, Expediente.usuario_id == Miembro.id)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.pendiente_aprobacion.is_(False),
                Expediente.gerente_id.is_(None),
                Expediente.fecha_emision.between(desde, hasta),
                Expediente.moneda == moneda,
            )
            .group_by(Miembro.responsable_id)
        )
        historicos = list(session.execute(consulta_historica))
        responsables = {
            m.id: m
            for m in session.scalars(
                select(Miembro).where(
                    Miembro.tenant_id == tenant_id,
                    Miembro.id.in_([fila[0] for fila in historicos]),
                )
            )
        }
        resultado["pendientes_atribucion"] = [
            {
                "responsable_id": str(rid) if rid else "sin-responsable",
                "responsable": responsables[rid].codigo
                if rid in responsables
                else "SIN RESPONSABLE",
                "registros": n,
                "produccion": str(_redondear(Decimal(total))),
            }
            for rid, total, n in historicos
        ]
        # Desglose de consulta por cliente; nunca se utiliza para programar pagos.
        detalle = list(
            session.execute(
                select(
                    Miembro.responsable_id,
                    Empresa.id,
                    Empresa.ruc,
                    Empresa.razon_social,
                    Empresa.agente_retencion,
                    func.sum(Expediente.importe_total),
                )
                .join(Miembro, Expediente.usuario_id == Miembro.id)
                .join(Empresa, Expediente.receptor_id == Empresa.id)
                .where(
                    Expediente.tenant_id == tenant_id,
                    Expediente.deleted_at.is_(None),
                    expediente_tiene_documentos_activos(),
                    Expediente.pendiente_aprobacion.is_(False),
                    Expediente.gerente_id.is_(None),
                    Expediente.fecha_emision.between(desde, hasta),
                    Expediente.moneda == moneda,
                    Miembro.tenant_id == tenant_id,
                    Miembro.responsable_id.is_not(None),
                    Empresa.tenant_id == tenant_id,
                )
                .group_by(
                    Miembro.responsable_id,
                    Empresa.id,
                    Empresa.ruc,
                    Empresa.razon_social,
                    Empresa.agente_retencion,
                )
            )
        )
        reglas = {
            (r.responsable_id, r.cliente_id): Decimal(r.porcentaje)
            for r in session.scalars(
                select(ComisionResponsableRegla).where(
                    ComisionResponsableRegla.tenant_id == tenant_id
                )
            )
        }
        resultado["detalle_historico_clientes"] = [
            {
                "responsable_id": str(rid),
                "cliente_id": str(cid),
                "cliente_ruc": ruc,
                "cliente_nombre": nombre,
                "produccion": str(_redondear(Decimal(importe))),
                "porcentaje": str(
                    reglas.get((rid, cid), _tasa_responsable(responsables.get(rid), retencion))
                ),
                "comision_referencial": str(
                    _redondear(
                        Decimal(importe)
                        * reglas.get(
                            (rid, cid), _tasa_responsable(responsables.get(rid), retencion)
                        )
                        / Decimal("100")
                    )
                ),
            }
            for rid, cid, ruc, nombre, retencion, importe in detalle
        ]
        resultado["total_pendiente_atribucion"] = str(
            _redondear(sum((Decimal(total) for _, total, _ in historicos), Decimal("0")))
        )
    return resultado


def _gerentes_de_responsable(
    session: SessionDep, tenant_id: uuid.UUID, responsable_id: uuid.UUID
) -> list[Miembro]:
    ids = list(
        session.scalars(
            select(GerenteResponsable.gerente_id)
            .join(Miembro, Miembro.id == GerenteResponsable.gerente_id)
            .where(
                GerenteResponsable.tenant_id == tenant_id,
                GerenteResponsable.responsable_id == responsable_id,
                GerenteResponsable.activo.is_(True),
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.GERENTE,
                Miembro.activo.is_(True),
                Miembro.deleted_at.is_(None),
            )
        )
    )
    return list(
        session.scalars(
            select(Miembro)
            .where(
                Miembro.tenant_id == tenant_id,
                Miembro.id.in_(ids),
                Miembro.rol == RolMiembro.GERENTE,
                Miembro.activo.is_(True),
                Miembro.deleted_at.is_(None),
            )
            .order_by(Miembro.nombre)
        )
    )


@router.get("/equipo-resumen")
def resumen_equipo_responsable(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    desde: date,
    hasta: date,
    moneda: str = "PEN",
    gerente_ids: list[uuid.UUID] = Query(default=[]),
    responsable_id: uuid.UUID | None = None,
) -> dict[str, object]:
    """Consulta por gerente, clientes, proveedores y Usuarios de referencia."""
    vista_pago = auth.rol in (RolMiembro.ADMINISTRADOR, RolMiembro.GERENTE)
    if vista_pago:
        if responsable_id is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Seleccione un Responsable")
        _responsable(session, tenant_id, responsable_id)
    elif auth.rol == RolMiembro.RESPONSABLE and auth.miembro_id is not None:
        if responsable_id is not None and responsable_id != auth.miembro_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Fuera de su equipo")
        responsable_id = auth.miembro_id
    else:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Rol sin acceso a este resumen")
    _periodo(desde, hasta, moneda)
    disponibles = _gerentes_de_responsable(session, tenant_id, responsable_id)
    if auth.rol == RolMiembro.GERENTE:
        disponibles = [g for g in disponibles if g.id == auth.miembro_id]
    by_id = {g.id: g for g in disponibles}
    elegidos = gerente_ids or list(by_id)
    if (
        (not elegidos and not vista_pago)
        or len(elegidos) != len(set(elegidos))
        or any(gid not in by_id for gid in elegidos)
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Seleccione Gerentes vinculados y activos",
        )
    clientes: list[dict[str, object]] = []
    gerentes: list[dict[str, object]] = []
    for gerente_id in elegidos:
        calculo = _calculo(session, tenant_id, desde, hasta, moneda, responsable_id, gerente_id)
        filas = calculo["filas"]
        assert isinstance(filas, list)
        gerentes.append(
            {
                "gerente_id": str(gerente_id),
                "gerente_codigo": by_id[gerente_id].codigo,
                "gerente_nombre": by_id[gerente_id].nombre,
                "produccion": calculo["total_produccion"],
                "comision": calculo["total_comisiones"],
            }
        )
        for fila in filas:
            clientes.append(
                {
                    **fila,
                    "gerente_id": str(gerente_id),
                    "gerente_codigo": by_id[gerente_id].codigo,
                    "gerente_nombre": by_id[gerente_id].nombre,
                }
            )

    gerente_proveedor = _gerencia_resuelta(tenant_id, desde, hasta, moneda)
    resumen_proveedores = list(
        session.execute(
            select(
                gerente_proveedor.c.gerente_id,
                Empresa.id,
                Empresa.ruc,
                Empresa.razon_social,
                func.count(Expediente.id),
                func.sum(Expediente.importe_total),
            )
            .join(Miembro, Miembro.id == Expediente.usuario_id)
            .join(gerente_proveedor, gerente_proveedor.c.expediente_id == Expediente.id)
            .join(Empresa, Empresa.id == Expediente.emisor_id)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.fecha_emision.between(desde, hasta),
                Expediente.moneda == moneda,
                gerente_proveedor.c.gerente_id.in_(elegidos),
                Expediente.pendiente_aprobacion.is_(False),
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.responsable_id == responsable_id,
                Miembro.deleted_at.is_(None),
                Empresa.tenant_id == tenant_id,
                Empresa.deleted_at.is_(None),
            )
            .group_by(gerente_proveedor.c.gerente_id, Empresa.id, Empresa.ruc, Empresa.razon_social)
        )
    )
    proveedores = [
        {
            "gerente_id": str(gid),
            "gerente_codigo": by_id[gid].codigo,
            "gerente_nombre": by_id[gid].nombre,
            "proveedor_id": str(pid),
            "ruc": ruc,
            "razon_social": nombre,
            "documentos": int(cantidad),
            "produccion": str(_redondear(Decimal(total or 0))),
        }
        for gid, pid, ruc, nombre, cantidad, total in resumen_proveedores
        if gid in by_id
    ]

    if vista_pago:
        return {"gerentes": gerentes, "clientes": clientes, "proveedores": proveedores}

    # Hacer visibles expedientes sin atribución única y receptores aún no
    # autorizados. Ninguno se suma hasta que la causa esté resuelta.
    receptor_pendiente = aliased(Empresa)
    gerente_pendiente = _gerencia_resuelta(tenant_id, desde, hasta, moneda)
    candidatos = _candidatos_gerencia(tenant_id, desde, hasta, moneda)
    conteo_candidatos = (
        select(
            candidatos.c.expediente_id,
            func.count(candidatos.c.gerente_id).label("cantidad"),
        )
        .group_by(candidatos.c.expediente_id)
        .subquery()
    )
    pendientes_crudos = list(
        session.execute(
            select(
                Expediente.id,
                Expediente.tipo_comprobante,
                Expediente.serie,
                Expediente.correlativo,
                Expediente.fecha_emision,
                Expediente.importe_total,
                Miembro.codigo,
                Miembro.nombre,
                receptor_pendiente.ruc,
                receptor_pendiente.razon_social,
                Expediente.pendiente_aprobacion.is_(False).label("autorizada"),
                gerente_pendiente.c.gerente_id,
                conteo_candidatos.c.cantidad,
            )
            .join(Miembro, Miembro.id == Expediente.usuario_id)
            .join(receptor_pendiente, receptor_pendiente.id == Expediente.receptor_id)
            .outerjoin(gerente_pendiente, gerente_pendiente.c.expediente_id == Expediente.id)
            .outerjoin(
                conteo_candidatos,
                conteo_candidatos.c.expediente_id == Expediente.id,
            )
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                or_(
                    gerente_pendiente.c.gerente_id.is_(None),
                    and_(
                        gerente_pendiente.c.gerente_id.in_(elegidos),
                        Expediente.pendiente_aprobacion.is_(True),
                    ),
                ),
                Expediente.fecha_emision.between(desde, hasta),
                Expediente.moneda == moneda,
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.responsable_id == responsable_id,
                Miembro.deleted_at.is_(None),
                receptor_pendiente.tenant_id == tenant_id,
                receptor_pendiente.deleted_at.is_(None),
            )
            .order_by(Expediente.fecha_emision, Expediente.serie, Expediente.correlativo)
        )
    )
    ids_pendientes = [fila.id for fila in pendientes_crudos]
    gerentes_por_expediente: dict[uuid.UUID, list[str]] = {}
    if ids_pendientes:
        gerente_candidato = aliased(Miembro)
        for expediente_id, codigo in session.execute(
            select(candidatos.c.expediente_id, gerente_candidato.codigo)
            .join(gerente_candidato, gerente_candidato.id == candidatos.c.gerente_id)
            .where(candidatos.c.expediente_id.in_(ids_pendientes))
        ):
            gerentes_por_expediente.setdefault(expediente_id, []).append(codigo)
    pendientes_atribucion = []
    for fila in pendientes_crudos:
        # Los vínculos resueltos con otro gerente no pertenecen a la selección.
        if fila.gerente_id is not None and fila.gerente_id not in elegidos:
            continue
        motivo = (
            "RECEPTOR_NO_AUTORIZADO"
            if not fila.autorizada
            else "GERENCIA_AMBIGUA"
            if (fila.cantidad or 0) > 1
            else "GERENCIA_SIN_VINCULO"
        )
        pendientes_atribucion.append(
            {
                "id": fila.id,
                "tipo_comprobante": fila.tipo_comprobante,
                "serie": fila.serie,
                "correlativo": fila.correlativo,
                "fecha_emision": fila.fecha_emision,
                "importe_total": fila.importe_total,
                "codigo": fila.codigo,
                "nombre": fila.nombre,
                "ruc": fila.ruc,
                "razon_social": fila.razon_social,
                "autorizada": fila.autorizada,
                "motivo": motivo,
                "gerentes_candidatos": gerentes_por_expediente.get(fila.id, []),
            }
        )
    total_pendiente = _redondear(
        sum((Decimal(fila["importe_total"]) for fila in pendientes_atribucion), Decimal("0"))
    )

    gerente_usuario = _gerencia_resuelta(tenant_id, desde, hasta, moneda)
    resumen_usuarios = list(
        session.execute(
            select(
                gerente_usuario.c.gerente_id,
                Miembro.id,
                Miembro.codigo,
                Miembro.nombre,
                Empresa.agente_retencion,
                Miembro.porcentaje_con_agente,
                Miembro.porcentaje_sin_agente,
                func.count(Expediente.id),
                func.sum(Expediente.importe_total),
            )
            .join(Miembro, Miembro.id == Expediente.usuario_id)
            .join(gerente_usuario, gerente_usuario.c.expediente_id == Expediente.id)
            .join(Empresa, Empresa.id == Expediente.receptor_id)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.fecha_emision.between(desde, hasta),
                Expediente.moneda == moneda,
                gerente_usuario.c.gerente_id.in_(elegidos),
                Expediente.pendiente_aprobacion.is_(False),
                Empresa.deleted_at.is_(None),
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.responsable_id == responsable_id,
                Miembro.deleted_at.is_(None),
            )
            .group_by(
                gerente_usuario.c.gerente_id,
                Miembro.id,
                Miembro.codigo,
                Miembro.nombre,
                Empresa.agente_retencion,
                Miembro.porcentaje_con_agente,
                Miembro.porcentaje_sin_agente,
            )
        )
    )
    usuarios_agrupados: dict[tuple[uuid.UUID, uuid.UUID], dict[str, object]] = {}
    for (
        gid,
        uid,
        codigo,
        nombre,
        agente,
        tasa_agente,
        tasa_sin,
        cantidad,
        total,
    ) in resumen_usuarios:
        if gid not in by_id:
            continue
        tasa_aplicable = tasa_agente if agente else tasa_sin
        tasa = Decimal(tasa_aplicable) if tasa_aplicable is not None else None
        importe = Decimal(total or 0)
        llave = (gid, uid)
        agregado = usuarios_agrupados.setdefault(
            llave,
            {
                "gerente_id": str(gid),
                "gerente_codigo": by_id[gid].codigo,
                "gerente_nombre": by_id[gid].nombre,
                "usuario_id": str(uid),
                "usuario_codigo": codigo,
                "usuario_nombre": nombre,
                "documentos": 0,
                "produccion_decimal": Decimal("0"),
                "comision_decimal": Decimal("0"),
                "tasa_completa": True,
            },
        )
        agregado["documentos"] = int(str(agregado["documentos"])) + int(cantidad)
        agregado["produccion_decimal"] = Decimal(str(agregado["produccion_decimal"])) + importe
        if tasa is None:
            agregado["tasa_completa"] = False
        else:
            agregado["comision_decimal"] = Decimal(str(agregado["comision_decimal"])) + _redondear(
                importe * tasa / Decimal("100")
            )
    usuarios = []
    for agregado in usuarios_agrupados.values():
        produccion = Decimal(str(agregado.pop("produccion_decimal")))
        comision = Decimal(str(agregado.pop("comision_decimal")))
        tasa_completa = bool(agregado.pop("tasa_completa"))
        porcentaje = (
            _redondear(comision / produccion * Decimal("100"))
            if tasa_completa and produccion
            else None
        )
        usuarios.append(
            {
                **agregado,
                "produccion": str(_redondear(produccion)),
                "porcentaje_usuario": str(porcentaje) if porcentaje is not None else None,
                "comision_referencial_usuario": (
                    str(_redondear(comision)) if tasa_completa else None
                ),
            }
        )
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "moneda": moneda,
        "gerentes": gerentes,
        "clientes": clientes,
        "proveedores": proveedores,
        "usuarios": usuarios,
        "pendientes_revision": {
            "cantidad": len(pendientes_atribucion),
            "produccion": str(total_pendiente),
            "expedientes": [
                {
                    "expediente_id": str(fila["id"]),
                    "comprobante": (
                        f"{fila['tipo_comprobante']} {fila['serie']}-{fila['correlativo']}"
                    ),
                    "fecha": fila["fecha_emision"].isoformat(),
                    "usuario_codigo": fila["codigo"],
                    "usuario_nombre": fila["nombre"],
                    "cliente_ruc": fila["ruc"],
                    "cliente_nombre": fila["razon_social"],
                    "produccion": str(_redondear(Decimal(fila["importe_total"]))),
                    "motivo": fila["motivo"],
                    "gerentes_candidatos": fila["gerentes_candidatos"],
                }
                for fila in pendientes_atribucion
            ],
        },
    }


class SolicitudCobroIn(BaseModel):
    gerente_id: uuid.UUID
    desde: date
    hasta: date
    moneda: str = Field(pattern="^(PEN|USD)$")
    observacion: str | None = Field(default=None, max_length=500)


@router.post("/solicitudes-cobro", status_code=status.HTTP_201_CREATED)
def solicitar_cobro_a_gerente(
    datos: SolicitudCobroIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    if auth.rol != RolMiembro.RESPONSABLE or auth.miembro_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Responsable")
    gerente = next(
        (
            g
            for g in _gerentes_de_responsable(session, tenant_id, auth.miembro_id)
            if g.id == datos.gerente_id
        ),
        None,
    )
    if gerente is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Gerente no vinculado")
    resultado = _calculo(
        session, tenant_id, datos.desde, datos.hasta, datos.moneda, auth.miembro_id, gerente.id
    )
    filas = resultado["filas"]
    assert isinstance(filas, list)
    if not filas:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Sin producción autorizada en el periodo",
        )
    duplicada = session.scalar(
        select(SolicitudCobroResponsableERP.id).where(
            SolicitudCobroResponsableERP.tenant_id == tenant_id,
            SolicitudCobroResponsableERP.responsable_id == auth.miembro_id,
            SolicitudCobroResponsableERP.gerente_id == gerente.id,
            SolicitudCobroResponsableERP.periodo_desde == datos.desde,
            SolicitudCobroResponsableERP.periodo_hasta == datos.hasta,
            SolicitudCobroResponsableERP.moneda == datos.moneda,
            SolicitudCobroResponsableERP.estado == "SOLICITADA",
        )
    )
    if duplicada is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Ya existe una solicitud pendiente para ese Gerente y periodo",
        )
    solicitud = SolicitudCobroResponsableERP(
        tenant_id=tenant_id,
        gerente_id=gerente.id,
        responsable_id=auth.miembro_id,
        periodo_desde=datos.desde,
        periodo_hasta=datos.hasta,
        moneda=datos.moneda,
        produccion_total=Decimal(str(resultado["total_produccion"])),
        comision_total=Decimal(str(resultado["total_comisiones"])),
        detalle={"filas": filas},
        estado="SOLICITADA",
        observacion=datos.observacion,
        creado_por_cuenta_id=auth.cuenta_id,
    )
    session.add(solicitud)
    cuentas_gerente = session.scalars(
        select(CuentaAcceso).where(
            CuentaAcceso.tenant_id == tenant_id,
            CuentaAcceso.miembro_id == gerente.id,
            CuentaAcceso.activo.is_(True),
            CuentaAcceso.deleted_at.is_(None),
        )
    )
    for cuenta in cuentas_gerente:
        session.add(
            ChatMensaje(
                tenant_id=tenant_id,
                remitente_cuenta_id=auth.cuenta_id,
                destinatario_cuenta_id=cuenta.id,
                texto=(
                    f"Solicitud de cobro de {auth.codigo}: {datos.desde} al {datos.hasta}. "
                    f"Producción {datos.moneda} {resultado['total_produccion']}; "
                    f"comisión solicitada {datos.moneda} {resultado['total_comisiones']}."
                ),
            )
        )
    session.flush()
    auditoria.registrar(
        session,
        tenant_id,
        "COBRO_RESPONSABLE_SOLICITADO",
        "solicitud_cobro_responsable",
        solicitud.id,
        {
            "gerente_id": str(gerente.id),
            "periodo_desde": datos.desde.isoformat(),
            "periodo_hasta": datos.hasta.isoformat(),
            "moneda": datos.moneda,
            "produccion": str(solicitud.produccion_total),
            "comision": str(solicitud.comision_total),
            "actor": auth.codigo,
        },
    )
    session.commit()
    return {
        "id": str(solicitud.id),
        "estado": solicitud.estado,
        "produccion": str(solicitud.produccion_total),
        "comision": str(solicitud.comision_total),
    }


@router.get("/solicitudes-cobro")
def listar_solicitudes_cobro(
    session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep
) -> list[dict[str, object]]:
    if auth.rol not in (RolMiembro.RESPONSABLE, RolMiembro.GERENTE, RolMiembro.ADMINISTRADOR):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin acceso a solicitudes de cobro")
    consulta = select(SolicitudCobroResponsableERP).where(
        SolicitudCobroResponsableERP.tenant_id == tenant_id
    )
    if auth.rol == RolMiembro.RESPONSABLE:
        consulta = consulta.where(SolicitudCobroResponsableERP.responsable_id == auth.miembro_id)
    elif auth.rol == RolMiembro.GERENTE:
        consulta = consulta.where(SolicitudCobroResponsableERP.gerente_id == auth.miembro_id)
    filas = session.scalars(
        consulta.order_by(SolicitudCobroResponsableERP.created_at.desc()).limit(100)
    )
    return [
        {
            "id": str(f.id),
            "responsable_id": str(f.responsable_id),
            "gerente_id": str(f.gerente_id),
            "desde": f.periodo_desde.isoformat(),
            "hasta": f.periodo_hasta.isoformat(),
            "moneda": f.moneda,
            "produccion": str(f.produccion_total),
            "comision": str(f.comision_total),
            "estado": f.estado,
            "observacion": f.observacion or "",
        }
        for f in filas
    ]


class IncorporarHistoricosIn(BaseModel):
    responsable_id: uuid.UUID
    desde: date
    hasta: date
    moneda: str = Field(pattern="^(PEN|USD)$")


@router.post("/incorporar-historicos")
def incorporar_historicos(
    datos: IncorporarHistoricosIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, object]:
    """Decisión explícita del Gerente global para asumir facturas antiguas sin origen.

    La operación nunca traslada facturas ya asignadas a otra Gerencia.
    """
    if auth.rol != RolMiembro.GERENTE or auth.codigo != "GRTEGLOBAL" or auth.miembro_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Operación reservada a GRTEGLOBAL")
    _periodo(datos.desde, datos.hasta, datos.moneda)
    _responsable(session, tenant_id, datos.responsable_id)
    # Los periodos con liquidación existente, incluso legada, requieren revisión
    # antes de incorporar más facturas: nunca reabrir pagos ya abonados.
    solape = session.scalar(
        select(PagoResponsableERP.id).where(
            PagoResponsableERP.tenant_id == tenant_id,
            PagoResponsableERP.responsable_id == datos.responsable_id,
            PagoResponsableERP.moneda == datos.moneda,
            PagoResponsableERP.periodo_desde <= datos.hasta,
            PagoResponsableERP.periodo_hasta >= datos.desde,
            PagoResponsableERP.estado != "ANULADO",
        )
    )
    if solape is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Ya existe liquidación en el periodo; revisar pagos antes de incorporar",
        )
    expedientes = list(
        session.scalars(
            select(Expediente)
            .join(Miembro, Miembro.id == Expediente.usuario_id)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.pendiente_aprobacion.is_(False),
                Expediente.gerente_id.is_(None),
                Expediente.fecha_emision.between(datos.desde, datos.hasta),
                Expediente.moneda == datos.moneda,
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.responsable_id == datos.responsable_id,
            )
            .with_for_update(of=Expediente)
        )
    )
    if not expedientes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Sin facturas pendientes")
    for expediente in expedientes:
        expediente.gerente_id = auth.miembro_id
    total = sum((Decimal(e.importe_total) for e in expedientes), Decimal("0"))
    auditoria.registrar(
        session,
        tenant_id,
        "GERENTE_INCORPORA_PRODUCCION_HISTORICA",
        "miembro",
        datos.responsable_id,
        {
            "gerente_id": str(auth.miembro_id),
            "responsable_id": str(datos.responsable_id),
            "desde": datos.desde.isoformat(),
            "hasta": datos.hasta.isoformat(),
            "moneda": datos.moneda,
            "expediente_ids": [str(e.id) for e in expedientes],
            "cantidad": len(expedientes),
            "produccion": str(_redondear(total)),
            "actor": auth.codigo,
        },
    )
    session.commit()
    return {"cantidad": len(expedientes), "produccion": str(_redondear(total))}


@router.put("/comision")
def modificar_comision(
    datos: ReglaComisionIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    _ambito(auth, datos.responsable_id)
    if auth.rol not in (RolMiembro.ADMINISTRADOR, RolMiembro.SUPERADMIN):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Las comisiones personalizadas globales requieren Administración",
        )
    responsable = _responsable(session, tenant_id, datos.responsable_id)
    cliente = session.get(Empresa, datos.cliente_id)
    if cliente is None or cliente.tenant_id != tenant_id or cliente.deleted_at is not None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Cliente inválido")
    regla = session.scalar(
        select(ComisionResponsableRegla).where(
            ComisionResponsableRegla.tenant_id == tenant_id,
            ComisionResponsableRegla.responsable_id == datos.responsable_id,
            ComisionResponsableRegla.cliente_id == datos.cliente_id,
        )
    )
    anterior = (
        Decimal(regla.porcentaje)
        if regla is not None
        else _tasa_responsable(responsable, cliente.agente_retencion)
    )
    if regla is None:
        regla = ComisionResponsableRegla(
            tenant_id=tenant_id,
            responsable_id=datos.responsable_id,
            cliente_id=datos.cliente_id,
            porcentaje=datos.porcentaje,
            creado_por_cuenta_id=auth.cuenta_id,
            actualizado_por_cuenta_id=auth.cuenta_id,
        )
        session.add(regla)
        session.flush()
    else:
        regla.porcentaje = datos.porcentaje
        regla.actualizado_por_cuenta_id = auth.cuenta_id
    auditoria.registrar(
        session,
        tenant_id,
        "COMISION_RESPONSABLE_MODIFICADA",
        "comision_responsable",
        regla.id,
        {
            "responsable_id": str(datos.responsable_id),
            "cliente_id": str(datos.cliente_id),
            "anterior": str(anterior),
            "nuevo": str(datos.porcentaje),
            "actor": auth.codigo,
            "motivo": datos.motivo,
        },
    )
    session.commit()
    return {"porcentaje": str(datos.porcentaje)}


@router.get("/comision/{responsable_id}/{cliente_id}/historial")
def historial_comision(
    responsable_id: uuid.UUID,
    cliente_id: uuid.UUID,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[dict[str, object]]:
    _ambito(auth, responsable_id)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Historial reservado a Administración")
    regla = session.scalar(
        select(ComisionResponsableRegla).where(
            ComisionResponsableRegla.tenant_id == tenant_id,
            ComisionResponsableRegla.responsable_id == responsable_id,
            ComisionResponsableRegla.cliente_id == cliente_id,
        )
    )
    if regla is None:
        return []
    eventos = session.scalars(
        select(Auditoria)
        .where(
            Auditoria.tenant_id == tenant_id,
            Auditoria.entidad == "comision_responsable",
            Auditoria.entidad_id == regla.id,
        )
        .order_by(Auditoria.created_at.desc())
        .limit(100)
    )
    return [{"fecha": e.created_at.isoformat(), "datos": e.datos or {}} for e in eventos]


@router.post("/programar", status_code=status.HTTP_201_CREATED)
def programar(
    datos: ProgramarPagoResponsableIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    bloquear_tenant_financiero(session, tenant_id)
    if auth.rol not in (RolMiembro.SUPERADMIN, RolMiembro.ADMINISTRADOR, RolMiembro.GERENTE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No puede programar pagos a Responsables")
    _responsable(session, tenant_id, datos.responsable_id)
    if auth.rol != RolMiembro.GERENTE or auth.miembro_id is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "La liquidación de Gerencia requiere Gerente pagador identificado",
        )
    resumen_calculado = _calculo(
        session,
        tenant_id,
        datos.desde,
        datos.hasta,
        datos.moneda,
        datos.responsable_id,
        auth.miembro_id,
    )
    filas = resumen_calculado["filas"]
    assert isinstance(filas, list)
    if not filas:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Sin producción en el periodo")
    # Rechaza solapamientos aunque se intente pagar con otro rango.
    solape = session.scalar(
        select(PagoResponsableERP.id).where(
            PagoResponsableERP.tenant_id == tenant_id,
            PagoResponsableERP.responsable_id == datos.responsable_id,
            PagoResponsableERP.gerente_id == auth.miembro_id,
            PagoResponsableERP.moneda == datos.moneda,
            PagoResponsableERP.periodo_desde <= datos.hasta,
            PagoResponsableERP.periodo_hasta >= datos.desde,
            PagoResponsableERP.estado != "ANULADO",
        )
    )
    if solape is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe pago en periodo solapado")
    pago = session.scalar(
        select(PagoResponsableERP)
        .where(
            PagoResponsableERP.tenant_id == tenant_id,
            PagoResponsableERP.gerente_id == auth.miembro_id,
            PagoResponsableERP.responsable_id == datos.responsable_id,
            PagoResponsableERP.periodo_desde == datos.desde,
            PagoResponsableERP.periodo_hasta == datos.hasta,
            PagoResponsableERP.moneda == datos.moneda,
            PagoResponsableERP.estado == "ANULADO",
        )
        .with_for_update()
    )
    if pago is None:
        pago = PagoResponsableERP(
            tenant_id=tenant_id,
            gerente_id=auth.miembro_id,
            responsable_id=datos.responsable_id,
            periodo_desde=datos.desde,
            periodo_hasta=datos.hasta,
            moneda=datos.moneda,
        )
        session.add(pago)
    pago.produccion_total = Decimal(str(resumen_calculado["total_produccion"]))
    pago.comision_total = Decimal(str(resumen_calculado["total_comisiones"]))
    pago.detalle = {"filas": filas}
    pago.estado = "PROGRAMADO"
    pago.observacion = datos.observacion
    pago.fecha_reprogramada = None
    pago.creado_por_cuenta_id = auth.cuenta_id
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "El pago ya existe") from exc
    auditoria.registrar(
        session,
        tenant_id,
        "PAGO_RESPONSABLE_PROGRAMADO",
        "pago_responsable",
        pago.id,
        {
            "responsable_id": str(datos.responsable_id),
            "periodo": f"{datos.desde} / {datos.hasta}",
            "importe": str(pago.comision_total),
            "actor": auth.codigo,
        },
    )
    session.commit()
    return {"id": str(pago.id), "estado": pago.estado, "comision_total": str(pago.comision_total)}


@router.get("")
def listar_pagos(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    moneda_historial: Literal["PEN", "USD"] | None = None,
) -> list[dict[str, object]]:
    _ambito(auth)
    consulta = select(PagoResponsableERP).where(PagoResponsableERP.tenant_id == tenant_id)
    if auth.rol == RolMiembro.RESPONSABLE:
        consulta = consulta.where(PagoResponsableERP.responsable_id == auth.miembro_id)
    if auth.rol == RolMiembro.GERENTE:
        consulta = consulta.where(PagoResponsableERP.gerente_id == auth.miembro_id)
    consulta = consulta.order_by(PagoResponsableERP.created_at.desc())
    if moneda_historial is None:
        consulta = consulta.limit(150)
    else:
        if auth.rol not in (RolMiembro.ADMINISTRADOR, RolMiembro.GERENTE):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin acceso al historial de pagos")
        consulta = consulta.where(PagoResponsableERP.moneda == moneda_historial)
    pagos = list(session.scalars(consulta))
    ids = [p.id for p in pagos]
    abonos = {
        pid: Decimal(str(total or 0))
        for pid, total in session.execute(
            select(
                MovimientoPagoResponsable.pago_id,
                func.sum(MovimientoPagoResponsable.monto),
            )
            .where(
                MovimientoPagoResponsable.tenant_id == tenant_id,
                MovimientoPagoResponsable.pago_id.in_(ids),
            )
            .group_by(MovimientoPagoResponsable.pago_id)
        )
    }
    return [
        {
            "id": str(p.id),
            "responsable_id": str(p.responsable_id),
            "gerente_id": str(p.gerente_id) if p.gerente_id else None,
            "periodo_desde": p.periodo_desde.isoformat(),
            "periodo_hasta": p.periodo_hasta.isoformat(),
            "moneda": p.moneda,
            "produccion_total": str(p.produccion_total),
            "comision_total": str(p.comision_total),
            "estado": p.estado,
            "fecha_pago": p.fecha_pago.isoformat() if p.fecha_pago else None,
            "referencia_pago": p.referencia_pago,
            "abonado": str(
                p.comision_total if p.estado == "PAGADO" else abonos.get(p.id, Decimal("0"))
            ),
            "saldo": str(
                Decimal("0")
                if p.estado in ("PAGADO", "ANULADO")
                else max(Decimal("0"), p.comision_total - abonos.get(p.id, Decimal("0")))
            ),
            "fecha_reprogramada": (
                p.fecha_reprogramada.isoformat() if p.fecha_reprogramada else None
            ),
        }
        for p in pagos
    ]


class AnularProgramacionIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=500)


@router.post("/{pago_id}/anular")
def anular_programacion(
    pago_id: uuid.UUID,
    datos: AnularProgramacionIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    if auth.rol != RolMiembro.GERENTE or auth.miembro_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Gerencia anula su programación")
    motivo = datos.motivo.strip()
    if len(motivo) < 5:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Indique el motivo de anulación")
    bloquear_tenant_financiero(session, tenant_id)
    pago = session.scalar(
        select(PagoResponsableERP)
        .where(
            PagoResponsableERP.id == pago_id,
            PagoResponsableERP.tenant_id == tenant_id,
            PagoResponsableERP.gerente_id == auth.miembro_id,
        )
        .with_for_update()
    )
    if pago is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    movimiento = session.scalar(
        select(MovimientoPagoResponsable.id)
        .where(
            MovimientoPagoResponsable.tenant_id == tenant_id,
            MovimientoPagoResponsable.pago_id == pago.id,
        )
        .limit(1)
    )
    if (
        pago.estado not in ("PROGRAMADO", "REPROGRAMADO")
        or pago.fecha_pago is not None
        or movimiento is not None
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Solo se anulan programaciones sin pagos")
    pago.estado = "ANULADO"
    auditoria.registrar(
        session,
        tenant_id,
        "PAGO_RESPONSABLE_PROGRAMACION_ANULADA",
        "pago_responsable",
        pago.id,
        {
            "motivo": motivo,
            "actor": auth.codigo,
            "comision_total": str(pago.comision_total),
            "produccion_total": str(pago.produccion_total),
            "detalle": pago.detalle,
        },
    )
    session.commit()
    return {"id": str(pago.id), "estado": pago.estado}


@router.post("/{pago_id}/confirmar")
def confirmar(
    pago_id: uuid.UUID,
    datos: ConfirmarPagoResponsableIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    if auth.rol != RolMiembro.GERENTE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Gerencia confirma pagos")
    pago = session.get(PagoResponsableERP, pago_id, with_for_update=True)
    if pago is None or pago.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pago no encontrado")
    if auth.rol == RolMiembro.GERENTE and pago.gerente_id != auth.miembro_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pago no encontrado")
    if pago.estado != "PROGRAMADO":
        raise HTTPException(status.HTTP_409_CONFLICT, "Pago ya registrado o anulado")
    pago.estado = "PAGADO"
    pago.fecha_pago = datos.fecha_pago
    pago.referencia_pago = datos.referencia_pago.strip()
    pago.pagado_por_cuenta_id = auth.cuenta_id
    auditoria.registrar(
        session,
        tenant_id,
        "PAGO_RESPONSABLE_CONFIRMADO",
        "pago_responsable",
        pago.id,
        {
            "importe": str(pago.comision_total),
            "fecha_pago": datos.fecha_pago.isoformat(),
            "referencia": datos.referencia_pago.strip(),
            "actor": auth.codigo,
        },
    )
    session.commit()
    return {"id": str(pago.id), "estado": pago.estado}


class ReprogramarPagoIn(BaseModel):
    fecha: date
    motivo: str = Field(min_length=5, max_length=500)


@router.post("/{pago_id}/reprogramar")
def reprogramar_pago(
    pago_id: uuid.UUID,
    datos: ReprogramarPagoIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, str]:
    if auth.rol != RolMiembro.GERENTE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Gerencia reprograma")
    pago = session.get(PagoResponsableERP, pago_id, with_for_update=True)
    if pago is None or pago.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    if auth.rol == RolMiembro.GERENTE and pago.gerente_id != auth.miembro_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    if pago.estado in ("PAGADO", "ANULADO"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Liquidación cerrada")
    if datos.fecha <= date.today():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Indique una fecha futura para el pago postergado",
        )
    pago.fecha_reprogramada = datos.fecha
    pago.observacion = datos.motivo
    pago.estado = "REPROGRAMADO"
    auditoria.registrar(
        session,
        tenant_id,
        "PAGO_RESPONSABLE_REPROGRAMADO",
        "pago_responsable",
        pago.id,
        {"fecha": datos.fecha.isoformat(), "motivo": datos.motivo, "actor": auth.codigo},
    )
    session.commit()
    return {"id": str(pago.id), "estado": pago.estado}


@router.post("/{pago_id}/abonar")
async def abonar_responsable(
    pago_id: uuid.UUID,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    settings: SettingsDep,
    accion: Literal["TOTAL", "ADELANTO"] = Form(...),
    monto: Decimal | None = Form(None),
    fecha: date = Form(...),
    referencia: str = Form(...),
    comprobante: UploadFile = File(...),
) -> dict[str, str]:
    if auth.rol != RolMiembro.GERENTE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Gerencia registra abonos")
    pago = session.scalar(
        select(PagoResponsableERP)
        .where(
            PagoResponsableERP.id == pago_id,
            PagoResponsableERP.tenant_id == tenant_id,
        )
        .with_for_update()
    )
    if pago is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    if auth.rol == RolMiembro.GERENTE and pago.gerente_id != auth.miembro_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    if pago.estado in ("PAGADO", "ANULADO"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Liquidación cerrada")
    abonado = Decimal(
        session.scalar(
            select(func.coalesce(func.sum(MovimientoPagoResponsable.monto), 0)).where(
                MovimientoPagoResponsable.tenant_id == tenant_id,
                MovimientoPagoResponsable.pago_id == pago.id,
            )
        )
        or 0
    )
    saldo = pago.comision_total - abonado
    valor = saldo if accion == "TOTAL" else monto
    if valor is None or not valor.is_finite() or valor <= 0 or valor > saldo:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Importe fuera del saldo")
    if valor != valor.quantize(CENTIMO):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Importe con más de dos decimales"
        )
    referencia = referencia.strip()
    if len(referencia) < 4 or len(referencia) > 160:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Referencia inválida")
    repetido = session.scalar(
        select(MovimientoPagoResponsable.id).where(
            MovimientoPagoResponsable.pago_id == pago.id,
            MovimientoPagoResponsable.referencia == referencia,
        )
    )
    if repetido is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Referencia ya registrada")
    tipos = {"image/png": ".png", "image/jpeg": ".jpg", "application/pdf": ".pdf"}
    extension = tipos.get(comprobante.content_type or "")
    if extension is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Solo PDF, JPG o PNG")
    datos_archivo = await comprobante.read(10 * 1024 * 1024 + 1)
    if not datos_archivo or len(datos_archivo) > 10 * 1024 * 1024:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Comprobante vacío o muy grande")
    firma_valida = (
        (extension == ".pdf" and datos_archivo.startswith(b"%PDF-"))
        or (extension == ".png" and datos_archivo.startswith(b"\x89PNG\r\n\x1a\n"))
        or (extension == ".jpg" and datos_archivo.startswith(b"\xff\xd8\xff"))
    )
    if not firma_valida:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Contenido de comprobante inválido"
        )
    carpeta = Path(settings.storage_dir) / "pagos-responsables" / str(tenant_id) / str(pago.id)
    carpeta.mkdir(parents=True, exist_ok=True)
    archivo = uuid.uuid4().hex + extension
    ruta = carpeta / archivo
    ruta.write_bytes(datos_archivo)
    try:
        movimiento = MovimientoPagoResponsable(
            tenant_id=tenant_id,
            pago_id=pago.id,
            monto=valor,
            fecha=fecha,
            referencia=referencia,
            comprobante_archivo=archivo,
            creado_por_cuenta_id=auth.cuenta_id,
        )
        session.add(movimiento)
        session.flush()
        pago.estado = "PAGADO" if valor == saldo else "PARCIAL"
        if pago.estado == "PAGADO":
            pago.fecha_pago = fecha
            pago.referencia_pago = referencia
            pago.pagado_por_cuenta_id = auth.cuenta_id
        auditoria.registrar(
            session,
            tenant_id,
            "PAGO_RESPONSABLE_ABONADO",
            "pago_responsable",
            pago.id,
            {"monto": str(valor), "saldo": str(saldo - valor), "actor": auth.codigo},
        )
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        ruta.unlink(missing_ok=True)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Conflicto al registrar el movimiento; verifique la referencia y reconsulte el saldo",
        ) from exc
    except Exception:
        session.rollback()
        ruta.unlink(missing_ok=True)
        raise
    return {
        "id": str(pago.id),
        "estado": pago.estado,
        "abonado": str(abonado + valor),
        "saldo": str(saldo - valor),
    }


@router.get("/{pago_id}/movimientos")
def movimientos_responsable(
    pago_id: uuid.UUID,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[dict[str, str]]:
    _ambito(auth)
    pago = session.get(PagoResponsableERP, pago_id)
    if pago is None or pago.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    if auth.rol == RolMiembro.GERENTE and pago.gerente_id != auth.miembro_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    _ambito(auth, pago.responsable_id)
    movimientos = session.scalars(
        select(MovimientoPagoResponsable)
        .where(
            MovimientoPagoResponsable.tenant_id == tenant_id,
            MovimientoPagoResponsable.pago_id == pago_id,
        )
        .order_by(MovimientoPagoResponsable.created_at)
    )
    return [
        {
            "id": str(m.id),
            "fecha": m.fecha.isoformat(),
            "monto": str(m.monto),
            "referencia": m.referencia,
        }
        for m in movimientos
    ]


@router.get("/{pago_id}/movimientos/{movimiento_id}/comprobante")
def descargar_comprobante_responsable(
    pago_id: uuid.UUID,
    movimiento_id: uuid.UUID,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    settings: SettingsDep,
) -> FileResponse:
    _ambito(auth)
    pago = session.get(PagoResponsableERP, pago_id)
    if pago is None or pago.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    if auth.rol == RolMiembro.GERENTE and pago.gerente_id != auth.miembro_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Liquidación no encontrada")
    _ambito(auth, pago.responsable_id)
    movimiento = session.get(MovimientoPagoResponsable, movimiento_id)
    if movimiento is None or movimiento.tenant_id != tenant_id or movimiento.pago_id != pago.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Movimiento no encontrado")
    archivo = Path(settings.storage_dir) / "pagos-responsables" / str(tenant_id)
    ruta = archivo / str(pago.id) / movimiento.comprobante_archivo
    if not ruta.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Comprobante no disponible")
    return FileResponse(ruta, filename=movimiento.comprobante_archivo)
