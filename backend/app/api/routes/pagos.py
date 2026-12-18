import calendar
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import OperativeAuthDep, SessionDep, TenantDep
from app.enums import RolMiembro
from app.models import (
    AbonoClienteERP,
    AdelantoERP,
    AsignacionPedidoGerencia,
    CuentaPagoERP,
    Empresa,
    Expediente,
    GerenteEmpresa,
    GerenteResponsable,
    Gestor,
    Miembro,
    PagoERP,
    PedidoGerencia,
    PlanLiquidacion,
    Tenant,
)
from app.schemas import (
    AbonoClienteERPIn,
    AbonoClienteERPOut,
    AdelantoERPIn,
    AdelantoERPOut,
    AgenteRetencionIn,
    AsignacionPedidoGerenciaIn,
    AsignacionPedidoGerenciaOut,
    CarteraClienteFila,
    CarteraClientesResumen,
    CuentaPagoERPIn,
    CuentaPagoERPOut,
    FiltroOpcion,
    PagoERPActualizarIn,
    PagoERPOut,
    PagoERPProgramarIn,
    PedidoGerenciaActualizarIn,
    PedidoGerenciaIn,
    PedidoGerenciaOut,
    PlanLiquidacionIn,
    PlanLiquidacionOut,
)
from app.security import cuenta_administradora_responsable
from app.services import auditoria
from app.services.ambito_gerencia import alcance_expedientes_gerente
from app.services.distribucion_jonatan import calcular_distribucion_jonatan
from app.services.expedientes import expediente_tiene_documentos_activos

router = APIRouter(prefix="/pagos", tags=["pagos"])


def _validar_acceso(rol: str) -> None:
    if rol not in (RolMiembro.SUPERADMIN, RolMiembro.ADMINISTRADOR, RolMiembro.GERENTE):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Pagos ERP está disponible solo para Administración y Gerencia",
        )


def _usuario_valido(
    session: SessionDep,
    tenant_id: uuid.UUID,
    usuario_id: uuid.UUID,
) -> Miembro:
    usuario = session.get(Miembro, usuario_id)
    if (
        usuario is None
        or usuario.tenant_id != tenant_id
        or usuario.deleted_at is not None
        or usuario.rol != RolMiembro.USUARIO
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Usuario inválido")
    return usuario


class SimulacionJonatanIn(BaseModel):
    total_emitido: Decimal = Field(ge=0)
    base_autorizada: Decimal | None = Field(default=None, gt=0)
    usar_total_emitido: bool = False


class SimulacionJonatanOut(BaseModel):
    base: Decimal
    bruto_referencial: Decimal
    neto_pagable: Decimal
    gente_lima: Decimal
    javier: Decimal
    jonatan: Decimal
    porcentaje_excluido_alex: Decimal
    modo_base: str


@router.post("/simular-jonatan", response_model=SimulacionJonatanOut)
def simular_jonatan(
    datos: SimulacionJonatanIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> SimulacionJonatanOut:
    # Regla privada de la Administración Luis Arévalo Herrera; no forma parte
    # del comportamiento SaaS estándar de otros tenants.
    if auth.rol not in (RolMiembro.SUPERADMIN, RolMiembro.ADMINISTRADOR):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sin permiso de simulación")
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.codigo != "LAH-001-AD":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Regla especial no habilitada")
    try:
        resultado = calcular_distribucion_jonatan(
            total_emitido=datos.total_emitido,
            base_autorizada=datos.base_autorizada,
            usar_total_emitido=datos.usar_total_emitido,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return SimulacionJonatanOut(
        base=resultado.base,
        bruto_referencial=resultado.bruto,
        neto_pagable=resultado.neto,
        gente_lima=resultado.gente_lima,
        javier=resultado.javier,
        jonatan=resultado.jonatan,
        porcentaje_excluido_alex=resultado.excluido_alex,
        modo_base=resultado.modo_base,
    )


@router.get("/responsables", response_model=list[FiltroOpcion])
def responsables_pedido(
    session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep
) -> list[FiltroOpcion]:
    _validar_acceso(auth.rol)
    consulta = select(Miembro).where(
        Miembro.tenant_id == tenant_id,
        Miembro.rol == RolMiembro.RESPONSABLE,
        Miembro.activo.is_(True),
        Miembro.deleted_at.is_(None),
    )
    if auth.rol == RolMiembro.GERENTE:
        consulta = consulta.join(
            GerenteResponsable, GerenteResponsable.responsable_id == Miembro.id
        ).where(
            GerenteResponsable.tenant_id == tenant_id,
            GerenteResponsable.gerente_id == auth.miembro_id,
            GerenteResponsable.activo.is_(True),
        )
    if auth.rol == RolMiembro.GERENTE and auth.codigo == "GRTEGLOBAL":
        # El gerente global consulta todo el padrón activo, incluso los nuevos
        # responsables sin producción. No concede derechos de pago ni atribución.
        consulta = select(Miembro).where(
            Miembro.tenant_id == tenant_id,
            Miembro.rol == RolMiembro.RESPONSABLE,
            Miembro.activo.is_(True),
            Miembro.deleted_at.is_(None),
        )
    return [
        FiltroOpcion(id=r.id, codigo=r.codigo, nombre=r.nombre)
        for r in session.scalars(consulta.order_by(Miembro.codigo))
    ]


@router.get("/usuarios", response_model=list[FiltroOpcion])
def usuarios_pago(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[FiltroOpcion]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        return []
    return [
        FiltroOpcion(
            id=u.id,
            codigo=u.codigo,
            nombre=u.nombre,
            porcentaje_produccion=u.porcentaje_produccion,
        )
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


@router.get("/clientes", response_model=list[FiltroOpcion])
def clientes_pago(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[FiltroOpcion]:
    _validar_acceso(auth.rol)
    consulta = select(Empresa).where(
        Empresa.tenant_id == tenant_id,
        Empresa.deleted_at.is_(None),
        Empresa.tipo_relacion.in_(["CLIENTE", "AMBOS"]),
    )
    if auth.rol == RolMiembro.GERENTE:
        consulta = consulta.join(GerenteEmpresa, GerenteEmpresa.empresa_id == Empresa.id).where(
            GerenteEmpresa.tenant_id == tenant_id,
            GerenteEmpresa.gerente_id == auth.miembro_id,
            GerenteEmpresa.activo.is_(True),
        )
    if auth.rol == RolMiembro.GERENTE and auth.codigo == "GRTEGLOBAL":
        consulta = select(Empresa).where(
            Empresa.tenant_id == tenant_id,
            Empresa.deleted_at.is_(None),
            Empresa.tipo_relacion.in_(["CLIENTE", "AMBOS"]),
            Empresa.id.in_(
                select(Expediente.receptor_id).where(
                    Expediente.tenant_id == tenant_id,
                    Expediente.deleted_at.is_(None),
                    expediente_tiene_documentos_activos(),
                    alcance_expedientes_gerente(auth),
                )
            )
            | Empresa.id.in_(
                select(GerenteEmpresa.empresa_id).where(
                    GerenteEmpresa.tenant_id == tenant_id,
                    GerenteEmpresa.gerente_id == auth.miembro_id,
                    GerenteEmpresa.activo.is_(True),
                )
            ),
        )
    return [
        FiltroOpcion(id=e.id, codigo=e.ruc, nombre=e.razon_social)
        for e in session.scalars(consulta.order_by(Empresa.razon_social))
    ]


@router.get("/proveedores", response_model=list[FiltroOpcion])
def proveedores_pago(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[FiltroOpcion]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        return []
    return [
        FiltroOpcion(id=e.id, codigo=e.ruc, nombre=e.razon_social)
        for e in session.scalars(
            select(Empresa)
            .where(
                Empresa.tenant_id == tenant_id,
                Empresa.deleted_at.is_(None),
                Empresa.tipo_relacion.in_(["PROVEEDOR", "AMBOS"]),
                Empresa.proveedor_activo.is_(True),
            )
            .order_by(Empresa.razon_social)
        )
    ]


@router.get("/gestores", response_model=list[FiltroOpcion])
def gestores_pago(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[FiltroOpcion]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        return []
    return [
        FiltroOpcion(
            id=g.id,
            codigo=g.codigo,
            nombre=g.nombre,
            usuario_id=g.usuario_id,
        )
        for g in session.scalars(
            select(Gestor)
            .where(
                Gestor.tenant_id == tenant_id,
                Gestor.deleted_at.is_(None),
            )
            .order_by(Gestor.codigo)
        )
    ]


def _rango_mes(mes: str) -> tuple[date, date]:
    try:
        anio_texto, mes_texto = mes.split("-", 1)
        anio = int(anio_texto)
        numero_mes = int(mes_texto)
        ultimo = calendar.monthrange(anio, numero_mes)[1]
        return date(anio, numero_mes, 1), date(anio, numero_mes, ultimo)
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Mes inválido. Use formato AAAA-MM",
        ) from exc


def _cliente_valido(
    session: SessionDep,
    tenant_id: uuid.UUID,
    cliente_id: uuid.UUID,
) -> Empresa:
    cliente = session.get(Empresa, cliente_id)
    if (
        cliente is None
        or cliente.tenant_id != tenant_id
        or cliente.deleted_at is not None
        or cliente.tipo_relacion not in {"CLIENTE", "AMBOS"}
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "La empresa seleccionada no es un Cliente activo",
        )
    return cliente


@router.get("/consolidado")
def consolidado_compras(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    desde: date,
    hasta: date,
    moneda: str = "PEN",
    agrupar: str = "CLIENTE",
) -> dict[str, object]:
    """Compras brutas del periodo, por receptor o Responsable; no son cobros bancarios."""
    if auth.rol != RolMiembro.SECRETARIA:
        _validar_acceso(auth.rol)
    if hasta < desde or (hasta - desde).days > 366:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Rango inválido")
    if moneda not in ("PEN", "USD") or agrupar not in ("CLIENTE", "RESPONSABLE"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Filtros inválidos")
    monto_tipo_a, monto_tipo_b = (
        func.sum(Expediente.importe_total).filter(
            Expediente.emisor.has(
                (Empresa.tenant_id == tenant_id) & (Empresa.clasificacion_proveedor == tipo)
            )
        )
        for tipo in ("A", "B")
    )
    if agrupar == "CLIENTE":
        consulta = (
            select(
                Empresa.id,
                Empresa.ruc,
                Empresa.razon_social,
                func.count(Expediente.id),
                func.sum(Expediente.importe_total),
                monto_tipo_a,
                monto_tipo_b,
            )
            .join(Empresa, Expediente.receptor_id == Empresa.id)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.fecha_emision.between(desde, hasta),
                Expediente.moneda == moneda,
                Empresa.tenant_id == tenant_id,
                Empresa.deleted_at.is_(None),
            )
            .group_by(Empresa.id, Empresa.ruc, Empresa.razon_social)
        )
    else:
        consulta = (
            select(
                Miembro.id,
                Miembro.codigo,
                Miembro.nombre,
                func.count(Expediente.id),
                func.sum(Expediente.importe_total),
                monto_tipo_a,
                monto_tipo_b,
            )
            .join(Miembro, Expediente.usuario_id == Miembro.id)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.fecha_emision.between(desde, hasta),
                Expediente.moneda == moneda,
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.responsable_id.is_not(None),
                Miembro.deleted_at.is_(None),
            )
        )
        responsable = Miembro.__table__.alias("responsable")
        consulta = (
            consulta.join(responsable, Miembro.responsable_id == responsable.c.id)
            .with_only_columns(
                responsable.c.id,
                responsable.c.codigo,
                responsable.c.nombre,
                func.count(Expediente.id),
                func.sum(Expediente.importe_total),
                monto_tipo_a,
                monto_tipo_b,
            )
            .where(
                responsable.c.tenant_id == tenant_id,
                responsable.c.deleted_at.is_(None),
                responsable.c.rol == RolMiembro.RESPONSABLE,
            )
            .group_by(responsable.c.id, responsable.c.codigo, responsable.c.nombre)
        )
    if auth.rol == RolMiembro.GERENTE:
        consulta = consulta.where(alcance_expedientes_gerente(auth))
    filas = [
        {
            "id": str(id_),
            "codigo": codigo,
            "nombre": nombre,
            "registros": cantidad,
            "monto": str(monto or 0),
            "monto_tipo_a": str(tipo_a or 0),
            "monto_tipo_b": str(tipo_b or 0),
        }
        for id_, codigo, nombre, cantidad, monto, tipo_a, tipo_b in session.execute(consulta)
    ]
    incluye_sin_responsable = auth.rol in (RolMiembro.ADMINISTRADOR, RolMiembro.SECRETARIA) or (
        auth.rol == RolMiembro.GERENTE and auth.codigo == "GRTEGLOBAL"
    )
    if agrupar == "RESPONSABLE" and incluye_sin_responsable:
        # Facturas sin Usuario o Responsable también forman parte del consolidado,
        # pero no pueden asignarse a un Responsable ni generar comisiones.
        consulta_sin_responsable = (
            select(
                func.count(Expediente.id),
                func.coalesce(func.sum(Expediente.importe_total), 0),
                monto_tipo_a,
                monto_tipo_b,
            )
            .outerjoin(Miembro, Expediente.usuario_id == Miembro.id)
            .where(
                Expediente.tenant_id == tenant_id,
                Expediente.deleted_at.is_(None),
                expediente_tiene_documentos_activos(),
                Expediente.fecha_emision.between(desde, hasta),
                Expediente.moneda == moneda,
                Miembro.responsable_id.is_(None),
            )
        )
        if auth.rol == RolMiembro.GERENTE:
            consulta_sin_responsable = consulta_sin_responsable.where(
                alcance_expedientes_gerente(auth)
            )
        sin_responsable = session.execute(consulta_sin_responsable).one()
        if sin_responsable[0]:
            cantidad, monto, tipo_a, tipo_b = sin_responsable
            filas.append(
                {
                    "id": "sin-responsable",
                    "codigo": "PENDIENTE",
                    "nombre": "Expedientes sin Responsable identificado",
                    "registros": cantidad,
                    "monto": str(monto),
                    "monto_tipo_a": str(tipo_a or 0),
                    "monto_tipo_b": str(tipo_b or 0),
                }
            )
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "moneda": moneda,
        "agrupar": agrupar,
        "total": str(sum((Decimal(f["monto"]) for f in filas), Decimal("0"))),
        "filas": filas,
    }


@router.get("/consolidado-flujos")
def consolidado_flujos(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    desde: date,
    hasta: date,
    moneda: str = "PEN",
) -> dict[str, str]:
    """Flujos de un periodo, sin confundir abonos registrados con conciliación bancaria.

    Los importes de facturación se agrupan por fecha de emisión; los abonos por
    fecha de registro. Su diferencia NO constituye saldo de cartera.
    """
    if auth.rol != RolMiembro.ADMINISTRADOR:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Resumen financiero solo para Administración"
        )
    if hasta < desde or (hasta - desde).days > 366:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Rango inválido")
    if moneda not in ("PEN", "USD"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Moneda inválida")
    producido = session.scalar(
        select(func.coalesce(func.sum(Expediente.importe_total), 0))
        .join(Empresa, Expediente.receptor_id == Empresa.id)
        .where(
            Expediente.tenant_id == tenant_id,
            Expediente.deleted_at.is_(None),
            expediente_tiene_documentos_activos(),
            Expediente.fecha_emision.between(desde, hasta),
            Expediente.moneda == moneda,
            Empresa.tenant_id == tenant_id,
            Empresa.deleted_at.is_(None),
        )
    )
    abonos = session.scalar(
        select(func.coalesce(func.sum(AbonoClienteERP.monto), 0))
        .join(Empresa, AbonoClienteERP.cliente_id == Empresa.id)
        .where(
            AbonoClienteERP.tenant_id == tenant_id,
            AbonoClienteERP.fecha.between(desde, hasta),
            AbonoClienteERP.moneda == moneda,
            Empresa.tenant_id == tenant_id,
            Empresa.deleted_at.is_(None),
        )
    )
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "moneda": moneda,
        "produccion_periodo": str(Decimal(producido or 0)),
        "abonos_registrados_periodo": str(Decimal(abonos or 0)),
        "advertencia": (
            "Los abonos registrados no acreditan conciliación bancaria. "
            "La diferencia entre flujos del periodo no equivale al saldo pendiente."
        ),
    }


@router.get("/clientes/resumen", response_model=CarteraClientesResumen)
def resumen_clientes(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    mes: str | None = None,
    moneda: str = "PEN",
    desde: date | None = None,
    hasta: date | None = None,
    incluir_arrastre: bool = True,
) -> CarteraClientesResumen:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    if moneda not in {"PEN", "USD"}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Moneda inválida")
    if desde is None and hasta is None and mes is not None:
        desde, hasta = _rango_mes(mes)
    if desde is None or hasta is None or hasta < desde or (hasta - desde).days > 366:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Periodo inválido")

    clientes = list(
        session.scalars(
            select(Empresa)
            .where(
                Empresa.tenant_id == tenant_id,
                Empresa.deleted_at.is_(None),
                Empresa.tipo_relacion.in_(["CLIENTE", "AMBOS"]),
            )
            .order_by(Empresa.razon_social)
        )
    )

    filas: list[CarteraClienteFila] = []
    total_compras = Decimal("0")
    total_anterior = Decimal("0")
    total_abonos = Decimal("0")
    total_saldo = Decimal("0")

    for cliente in clientes:
        compras_mes = Decimal(
            session.scalar(
                select(func.coalesce(func.sum(Expediente.importe_total), 0)).where(
                    Expediente.tenant_id == tenant_id,
                    Expediente.deleted_at.is_(None),
                    expediente_tiene_documentos_activos(),
                    Expediente.receptor_id == cliente.id,
                    Expediente.moneda == moneda,
                    Expediente.fecha_emision >= desde,
                    Expediente.fecha_emision <= hasta,
                )
            )
            or 0
        )
        compras_previas = Decimal("0")
        abonos_previos = Decimal("0")
        if incluir_arrastre:
            compras_previas = Decimal(
                session.scalar(
                    select(func.coalesce(func.sum(Expediente.importe_total), 0)).where(
                        Expediente.tenant_id == tenant_id,
                        Expediente.deleted_at.is_(None),
                        expediente_tiene_documentos_activos(),
                        Expediente.receptor_id == cliente.id,
                        Expediente.moneda == moneda,
                        Expediente.fecha_emision < desde,
                    )
                )
                or 0
            )
            abonos_previos = Decimal(
                session.scalar(
                    select(func.coalesce(func.sum(AbonoClienteERP.monto), 0)).where(
                        AbonoClienteERP.tenant_id == tenant_id,
                        AbonoClienteERP.cliente_id == cliente.id,
                        AbonoClienteERP.moneda == moneda,
                        AbonoClienteERP.fecha < desde,
                    )
                )
                or 0
            )
        abonos_mes = Decimal(
            session.scalar(
                select(func.coalesce(func.sum(AbonoClienteERP.monto), 0)).where(
                    AbonoClienteERP.tenant_id == tenant_id,
                    AbonoClienteERP.cliente_id == cliente.id,
                    AbonoClienteERP.moneda == moneda,
                    AbonoClienteERP.fecha >= desde,
                    AbonoClienteERP.fecha <= hasta,
                )
            )
            or 0
        )

        saldo_anterior = compras_previas - abonos_previos
        saldo_total = saldo_anterior + compras_mes - abonos_mes
        if compras_mes == 0 and saldo_anterior == 0 and abonos_mes == 0:
            continue

        filas.append(
            CarteraClienteFila(
                cliente_id=cliente.id,
                ruc=cliente.ruc,
                razon_social=cliente.razon_social,
                agente_retencion=cliente.agente_retencion,
                moneda=moneda,
                compras_mes=compras_mes,
                saldo_anterior=saldo_anterior,
                abonos_mes=abonos_mes,
                saldo_total=saldo_total,
            )
        )
        total_compras += compras_mes
        total_anterior += saldo_anterior
        total_abonos += abonos_mes
        total_saldo += saldo_total

    return CarteraClientesResumen(
        mes=mes or desde.strftime("%Y-%m"),
        moneda=moneda,
        filas=filas,
        total_compras_mes=total_compras,
        total_saldo_anterior=total_anterior,
        total_abonos_mes=total_abonos,
        total_saldo=total_saldo,
    )


@router.post(
    "/clientes/abonos",
    response_model=AbonoClienteERPOut,
    status_code=status.HTTP_201_CREATED,
)
def registrar_abono_cliente(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: AbonoClienteERPIn,
) -> AbonoClienteERP:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    cliente = _cliente_valido(session, tenant_id, datos.cliente_id)
    abono = AbonoClienteERP(
        tenant_id=tenant_id,
        cliente_id=cliente.id,
        fecha=datos.fecha,
        moneda=datos.moneda,
        monto=datos.monto,
        descripcion=datos.descripcion.strip() if datos.descripcion else None,
        referencia=datos.referencia.strip() if datos.referencia else None,
        creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
    )
    session.add(abono)
    session.flush()
    auditoria.registrar(
        session,
        tenant_id,
        "ABONO_CLIENTE_REGISTRADO",
        "abono_cliente_erp",
        abono.id,
        {
            "cliente_id": str(cliente.id),
            "ruc": cliente.ruc,
            "moneda": datos.moneda,
            "monto": str(datos.monto),
            "fecha": datos.fecha.isoformat(),
        },
    )
    session.commit()
    return abono


@router.get("/clientes/abonos", response_model=list[AbonoClienteERPOut])
def listar_abonos_cliente(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    cliente_id: uuid.UUID | None = None,
) -> list[AbonoClienteERP]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    consulta = select(AbonoClienteERP).where(AbonoClienteERP.tenant_id == tenant_id)
    if cliente_id is not None:
        consulta = consulta.where(AbonoClienteERP.cliente_id == cliente_id)
    return list(session.scalars(consulta.order_by(AbonoClienteERP.fecha.desc())))


@router.patch("/clientes/{cliente_id}/agente-retencion", response_model=bool)
def actualizar_agente_retencion(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    cliente_id: uuid.UUID,
    datos: AgenteRetencionIn,
) -> bool:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    cliente = _cliente_valido(session, tenant_id, cliente_id)
    anterior = cliente.agente_retencion
    cliente.agente_retencion = datos.agente_retencion
    auditoria.registrar(
        session,
        tenant_id,
        "CLIENTE_AGENTE_RETENCION_ACTUALIZADO",
        "empresa",
        cliente.id,
        {
            "ruc": cliente.ruc,
            "anterior": anterior,
            "nuevo": datos.agente_retencion,
            "actor": auth.codigo,
        },
    )
    session.commit()
    return cliente.agente_retencion


def _pedido_valido(
    session: SessionDep,
    tenant_id: uuid.UUID,
    pedido_id: uuid.UUID,
    auth: OperativeAuthDep | None = None,
) -> PedidoGerencia:
    pedido = session.get(PedidoGerencia, pedido_id)
    if pedido is None or pedido.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pedido de Gerencia no encontrado")
    if (
        auth is not None
        and auth.rol == RolMiembro.GERENTE
        and (auth.miembro_id is None or pedido.gerente_id != auth.miembro_id)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pedido no encontrado")
    return pedido


def _generar_distribucion_usuario(
    session: SessionDep,
    tenant_id: uuid.UUID,
    auth: OperativeAuthDep,
    pedido: PedidoGerencia,
) -> None:
    usuarios = list(
        session.scalars(
            select(Miembro)
            .where(
                Miembro.tenant_id == tenant_id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.activo.is_(True),
                Miembro.deleted_at.is_(None),
            )
            .order_by(Miembro.codigo)
        )
    )
    if not usuarios:
        return

    existentes = list(
        session.scalars(
            select(AsignacionPedidoGerencia).where(
                AsignacionPedidoGerencia.tenant_id == tenant_id,
                AsignacionPedidoGerencia.pedido_id == pedido.id,
            )
        )
    )
    for asignacion in existentes:
        session.delete(asignacion)

    total = Decimal(pedido.monto_solicitado).quantize(Decimal("0.01"))
    base = (total / Decimal(len(usuarios))).quantize(Decimal("0.01"))
    acumulado = Decimal("0")
    for indice, usuario in enumerate(usuarios):
        monto = total - acumulado if indice == len(usuarios) - 1 else base
        acumulado += monto
        session.add(
            AsignacionPedidoGerencia(
                tenant_id=tenant_id,
                pedido_id=pedido.id,
                usuario_id=usuario.id,
                gestor_id=None,
                proveedor_id=None,
                monto_asignado=monto,
                creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
            )
        )


def _resumen_pedido(
    session: SessionDep,
    tenant_id: uuid.UUID,
    pedido: PedidoGerencia,
) -> PedidoGerenciaOut:
    cliente = session.get(Empresa, pedido.cliente_id)
    if cliente is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "El Cliente del pedido ya no existe")

    desde, hasta = _rango_mes(pedido.periodo_mes.strftime("%Y-%m"))
    base_filtros = (
        Expediente.tenant_id == tenant_id,
        Expediente.deleted_at.is_(None),
        expediente_tiene_documentos_activos(),
        Expediente.receptor_id == pedido.cliente_id,
        Expediente.moneda == pedido.moneda,
        Expediente.fecha_emision >= desde,
        Expediente.fecha_emision <= hasta,
        Expediente.pedido_gerencia_id == pedido.id,
    )
    ejecutado = Decimal(
        session.scalar(
            select(func.coalesce(func.sum(Expediente.importe_total), 0)).where(*base_filtros)
        )
        or 0
    )

    asignaciones_db = list(
        session.scalars(
            select(AsignacionPedidoGerencia)
            .where(
                AsignacionPedidoGerencia.tenant_id == tenant_id,
                AsignacionPedidoGerencia.pedido_id == pedido.id,
            )
            .order_by(AsignacionPedidoGerencia.created_at, AsignacionPedidoGerencia.id)
        )
    )
    asignaciones: list[AsignacionPedidoGerenciaOut] = []
    asignado = Decimal("0")
    for asignacion in asignaciones_db:
        usuario = session.get(Miembro, asignacion.usuario_id)
        gestor = session.get(Gestor, asignacion.gestor_id) if asignacion.gestor_id else None
        proveedor = (
            session.get(Empresa, asignacion.proveedor_id) if asignacion.proveedor_id else None
        )
        consulta = select(func.coalesce(func.sum(Expediente.importe_total), 0)).where(
            *base_filtros,
            Expediente.usuario_id == asignacion.usuario_id,
        )
        if asignacion.gestor_id is not None:
            consulta = consulta.where(Expediente.gestor_id == asignacion.gestor_id)
        if asignacion.proveedor_id is not None:
            consulta = consulta.where(Expediente.emisor_id == asignacion.proveedor_id)
        ejecutado_asignacion = Decimal(session.scalar(consulta) or 0)
        monto_asignado = Decimal(asignacion.monto_asignado)
        asignado += monto_asignado
        asignaciones.append(
            AsignacionPedidoGerenciaOut(
                id=asignacion.id,
                usuario_id=asignacion.usuario_id,
                usuario_codigo=usuario.codigo if usuario else "—",
                usuario_nombre=usuario.nombre if usuario else "Usuario no disponible",
                gestor_id=asignacion.gestor_id,
                gestor_codigo=gestor.codigo if gestor else None,
                gestor_nombre=gestor.nombre if gestor else None,
                proveedor_id=asignacion.proveedor_id,
                proveedor_ruc=proveedor.ruc if proveedor else None,
                proveedor_razon_social=proveedor.razon_social if proveedor else None,
                monto_asignado=monto_asignado,
                ejecutado=ejecutado_asignacion,
                saldo=monto_asignado - ejecutado_asignacion,
            )
        )

    concentraciones = list(
        session.execute(
            select(
                Expediente.emisor_id,
                func.coalesce(func.sum(Expediente.importe_total), 0),
            )
            .where(*base_filtros)
            .group_by(Expediente.emisor_id)
        )
    )
    proveedor_mayor = None
    concentracion = Decimal("0")
    if ejecutado > 0 and concentraciones:
        proveedor_id, mayor = max(concentraciones, key=lambda fila: Decimal(fila[1] or 0))
        mayor_decimal = Decimal(mayor or 0)
        concentracion = (mayor_decimal * Decimal("100") / ejecutado).quantize(Decimal("0.01"))
        proveedor_obj = session.get(Empresa, proveedor_id) if proveedor_id else None
        if proveedor_obj is not None:
            proveedor_mayor = f"{proveedor_obj.ruc} · {proveedor_obj.razon_social}"

    solicitado = Decimal(pedido.monto_solicitado)
    diferencia = solicitado - ejecutado
    pendiente = max(diferencia, Decimal("0"))
    exceso = max(-diferencia, Decimal("0"))
    avance = (
        (ejecutado * Decimal("100") / solicitado).quantize(Decimal("0.01"))
        if solicitado > 0
        else Decimal("0")
    )

    return PedidoGerenciaOut(
        id=pedido.id,
        gerente_id=pedido.gerente_id,
        responsable_id=pedido.responsable_id,
        cliente_id=pedido.cliente_id,
        cliente_ruc=cliente.ruc,
        cliente_razon_social=cliente.razon_social,
        periodo_mes=pedido.periodo_mes,
        moneda=pedido.moneda,
        monto_solicitado=solicitado,
        monto_asignado=asignado,
        monto_ejecutado=ejecutado,
        saldo_pendiente=pendiente,
        exceso=exceso,
        avance_porcentaje=avance,
        modalidad=pedido.modalidad,
        modo_distribucion=pedido.modo_distribucion,
        estado=pedido.estado,
        observacion=pedido.observacion,
        concentracion_maxima_proveedor=concentracion,
        proveedor_mayor_concentracion=proveedor_mayor,
        asignaciones=asignaciones,
    )



class PedidoMasivoItem(BaseModel):
    cliente_id: uuid.UUID
    monto_solicitado: Decimal = Field(gt=0, max_digits=14, decimal_places=2)


class PedidoMasivoIn(BaseModel):
    gerente_id: uuid.UUID | None = None
    responsable_id: uuid.UUID
    periodo_mes: date
    moneda: str = Field(pattern="^(PEN|USD)$")
    modalidad: str = Field(
        default="POR_PEDIDO", pattern="^(POR_PEDIDO|SIN_RESTRICCION)$"
    )
    observacion: str | None = Field(default=None, max_length=500)
    items: list[PedidoMasivoItem] = Field(min_length=1, max_length=200)


@router.post("/pedidos/masivo", status_code=status.HTTP_201_CREATED)
def crear_pedidos_masivos(
    datos: PedidoMasivoIn,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> dict[str, object]:
    """Lote atómico: varias receptoras, un Responsable; sin alterar la unicidad existente."""
    _validar_acceso(auth.rol)
    gerente_id = auth.miembro_id if auth.rol == RolMiembro.GERENTE else datos.gerente_id
    if auth.rol == RolMiembro.GERENTE and datos.gerente_id not in (None, gerente_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Gerencia ajena")
    if gerente_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Se requiere Gerente")
    gerente = session.get(Miembro, gerente_id)
    if (
        not gerente
        or gerente.tenant_id != tenant_id
        or gerente.rol != RolMiembro.GERENTE
        or not gerente.activo
        or gerente.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Gerente inválido")
    responsable = session.get(Miembro, datos.responsable_id)
    if (
        not responsable
        or responsable.tenant_id != tenant_id
        or responsable.rol != RolMiembro.RESPONSABLE
        or not responsable.activo
        or responsable.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Responsable inválido")
    vinculo = session.scalar(
        select(GerenteResponsable.id).where(
            GerenteResponsable.tenant_id == tenant_id,
            GerenteResponsable.gerente_id == gerente_id,
            GerenteResponsable.responsable_id == responsable.id,
            GerenteResponsable.activo.is_(True),
        )
    )
    if vinculo is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable no vinculado")
    cliente_ids = [item.cliente_id for item in datos.items]
    if len(cliente_ids) != len(set(cliente_ids)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Cliente repetido en lote")
    periodo = datos.periodo_mes.replace(day=1)
    nuevos: list[PedidoGerencia] = []
    for item in datos.items:
        cliente = _cliente_valido(session, tenant_id, item.cliente_id)
        cartera = session.scalar(
            select(GerenteEmpresa.id).where(
                GerenteEmpresa.tenant_id == tenant_id,
                GerenteEmpresa.gerente_id == gerente_id,
                GerenteEmpresa.empresa_id == cliente.id,
                GerenteEmpresa.activo.is_(True),
            )
        )
        if cartera is None:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Cliente fuera de la cartera del Gerente"
            )
        duplicado = session.scalar(
            select(PedidoGerencia.id).where(
                PedidoGerencia.tenant_id == tenant_id,
                PedidoGerencia.gerente_id == gerente_id,
                PedidoGerencia.cliente_id == cliente.id,
                PedidoGerencia.periodo_mes == periodo,
                PedidoGerencia.moneda == datos.moneda,
            )
        )
        if duplicado is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "El lote contiene un Cliente con pedido existente"
            )
        nuevos.append(
            PedidoGerencia(
                tenant_id=tenant_id,
                gerente_id=gerente_id,
                cliente_id=cliente.id,
                responsable_id=responsable.id,
                periodo_mes=periodo,
                moneda=datos.moneda,
                monto_solicitado=item.monto_solicitado,
                modalidad=datos.modalidad,
                modo_distribucion="MANUAL",
                estado="ACTIVO",
                observacion=datos.observacion.strip() if datos.observacion else None,
                creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
            )
        )
    try:
        session.add_all(nuevos)
        session.flush()
        lote_id = str(uuid.uuid4())
        auditoria.registrar(
            session,
            tenant_id,
            "PEDIDOS_GERENCIA_MASIVOS_CREADOS",
            "pedido_gerencia",
            nuevos[0].id,
            {
                "lote_id": lote_id,
                "gerente_id": str(gerente_id),
                "responsable_id": str(responsable.id),
                "pedido_ids": [str(p.id) for p in nuevos],
                "moneda": datos.moneda,
                "periodo": periodo.isoformat(),
                "total": str(
                    sum((Decimal(p.monto_solicitado) for p in nuevos), Decimal("0"))
                ),
            },
        )
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Hay pedidos existentes o concurrentes; no se creó ningún lote",
        ) from exc
    except Exception:
        session.rollback()
        raise
    return {
        "lote_id": lote_id,
        "pedidos_creados": len(nuevos),
        "total": str(sum((Decimal(p.monto_solicitado) for p in nuevos), Decimal("0"))),
        "pedido_ids": [str(p.id) for p in nuevos],
    }


@router.post(
    "/pedidos",
    response_model=PedidoGerenciaOut,
    status_code=status.HTTP_201_CREATED,
)
def crear_pedido_gerencia(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: PedidoGerenciaIn,
) -> PedidoGerenciaOut:
    _validar_acceso(auth.rol)
    cliente = _cliente_valido(session, tenant_id, datos.cliente_id)
    gerente_id = auth.miembro_id if auth.rol == RolMiembro.GERENTE else datos.gerente_id
    if auth.rol == RolMiembro.GERENTE and datos.gerente_id not in (None, auth.miembro_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No puede crear pedidos de otro Gerente")
    if auth.rol == RolMiembro.GERENTE and gerente_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Gerente sin identidad")
    if gerente_id is not None:
        gerente = session.get(Miembro, gerente_id)
        if (
            gerente is None
            or gerente.tenant_id != tenant_id
            or gerente.rol != RolMiembro.GERENTE
            or gerente.deleted_at is not None
            or not gerente.activo
        ):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Gerente inválido")
        cartera = session.scalar(
            select(GerenteEmpresa.id).where(
                GerenteEmpresa.tenant_id == tenant_id,
                GerenteEmpresa.gerente_id == gerente_id,
                GerenteEmpresa.empresa_id == cliente.id,
                GerenteEmpresa.activo.is_(True),
            )
        )
        if cartera is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Cliente no asignado a Gerencia")
    if auth.rol == RolMiembro.GERENTE and datos.responsable_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Gerencia debe asignar un Responsable"
        )
    if datos.responsable_id is not None:
        responsable = session.get(Miembro, datos.responsable_id)
        if (
            responsable is None
            or responsable.tenant_id != tenant_id
            or responsable.rol != RolMiembro.RESPONSABLE
            or not responsable.activo
            or responsable.deleted_at is not None
        ):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Responsable inválido")
        if gerente_id is not None:
            vinculo = session.scalar(
                select(GerenteResponsable.id).where(
                    GerenteResponsable.tenant_id == tenant_id,
                    GerenteResponsable.gerente_id == gerente_id,
                    GerenteResponsable.responsable_id == datos.responsable_id,
                    GerenteResponsable.activo.is_(True),
                )
            )
            if vinculo is None:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable no vinculado")
        if datos.modo_distribucion != "MANUAL":
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "El Responsable distribuye el pedido manualmente",
            )
    periodo = datos.periodo_mes.replace(day=1)
    pedido = PedidoGerencia(
        tenant_id=tenant_id,
        gerente_id=gerente_id,
        cliente_id=cliente.id,
        responsable_id=datos.responsable_id,
        periodo_mes=periodo,
        moneda=datos.moneda,
        monto_solicitado=datos.monto_solicitado,
        modalidad=datos.modalidad,
        modo_distribucion=datos.modo_distribucion,
        estado="ACTIVO",
        observacion=datos.observacion.strip() if datos.observacion else None,
        creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
    )
    session.add(pedido)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Ya existe un Pedido de Gerencia para ese Cliente, mes y moneda",
        ) from exc

    if pedido.responsable_id is None and pedido.modo_distribucion in {"SEMIASISTIDA", "AUTOMATICA"}:
        _generar_distribucion_usuario(session, tenant_id, auth, pedido)

    auditoria.registrar(
        session,
        tenant_id,
        "PEDIDO_GERENCIA_CREADO",
        "pedido_gerencia",
        pedido.id,
        {
            "cliente_id": str(cliente.id),
            "ruc": cliente.ruc,
            "periodo": periodo.isoformat(),
            "moneda": pedido.moneda,
            "monto_solicitado": str(pedido.monto_solicitado),
            "modalidad": pedido.modalidad,
            "modo_distribucion": pedido.modo_distribucion,
        },
    )
    session.commit()
    return _resumen_pedido(session, tenant_id, pedido)


@router.get("/pedidos", response_model=list[PedidoGerenciaOut])
def listar_pedidos_gerencia(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    mes: str | None = None,
    moneda: str | None = None,
) -> list[PedidoGerenciaOut]:
    _validar_acceso(auth.rol)
    consulta = select(PedidoGerencia).where(PedidoGerencia.tenant_id == tenant_id)
    if auth.rol == RolMiembro.GERENTE:
        if auth.miembro_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Gerente sin identidad")
        consulta = consulta.where(PedidoGerencia.gerente_id == auth.miembro_id)
    if mes:
        desde, _ = _rango_mes(mes)
        consulta = consulta.where(PedidoGerencia.periodo_mes == desde)
    if moneda:
        if moneda not in {"PEN", "USD"}:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Moneda inválida")
        consulta = consulta.where(PedidoGerencia.moneda == moneda)
    pedidos = list(
        session.scalars(
            consulta.order_by(PedidoGerencia.periodo_mes.desc(), PedidoGerencia.created_at.desc())
        )
    )
    return [_resumen_pedido(session, tenant_id, pedido) for pedido in pedidos]


@router.delete("/pedidos/{pedido_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_pedido_sin_movimientos(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    pedido_id: uuid.UUID,
) -> None:
    """Elimina un pedido sin asignaciones ni ejecución, conservando auditoría."""
    _validar_acceso(auth.rol)
    pedido = _pedido_valido(session, tenant_id, pedido_id, auth)
    asignacion = session.scalar(
        select(AsignacionPedidoGerencia.id)
        .where(
            AsignacionPedidoGerencia.tenant_id == tenant_id,
            AsignacionPedidoGerencia.pedido_id == pedido.id,
        )
        .limit(1)
    )
    if asignacion is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Este pedido tiene asignaciones. Debe regularizarlas antes de eliminarlo.",
        )
    resumen = _resumen_pedido(session, tenant_id, pedido)
    if resumen.monto_ejecutado != Decimal("0"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Este pedido tiene ejecución; no se puede eliminar.",
        )
    auditoria.registrar(
        session,
        tenant_id,
        "PEDIDO_GERENCIA_ELIMINADO",
        "pedido_gerencia",
        pedido.id,
        {
            "cliente_id": str(pedido.cliente_id),
            "responsable_id": str(pedido.responsable_id) if pedido.responsable_id else None,
            "periodo_mes": pedido.periodo_mes.isoformat(),
            "moneda": pedido.moneda,
            "monto_solicitado": str(pedido.monto_solicitado),
            "estado_anterior": pedido.estado,
            "actor": auth.codigo,
        },
    )
    session.delete(pedido)
    session.commit()


class AnulacionPedidoIn(BaseModel):
    motivo: str = Field(min_length=10, max_length=500)


@router.post("/pedidos/{pedido_id}/anular", response_model=PedidoGerenciaOut)
def anular_pedido_gerencia(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    pedido_id: uuid.UUID,
    datos: AnulacionPedidoIn,
) -> PedidoGerenciaOut:
    """Anula sin borrado físico, con motivo y sin afectar pedidos ejecutados."""
    _validar_acceso(auth.rol)
    pedido = _pedido_valido(session, tenant_id, pedido_id, auth)
    if pedido.estado == "CANCELADO":
        raise HTTPException(status.HTTP_409_CONFLICT, "Pedido ya anulado")
    if pedido.estado not in ("ACTIVO", "CERRADO"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Estado incompatible con anulación")
    tiene_asignaciones = session.scalar(
        select(AsignacionPedidoGerencia.id).where(
            AsignacionPedidoGerencia.tenant_id == tenant_id,
            AsignacionPedidoGerencia.pedido_id == pedido.id,
        )
    )
    if tiene_asignaciones is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "El pedido tiene asignaciones. Revise y revierta las distribuciones antes de anular.",
        )
    resumen = _resumen_pedido(session, tenant_id, pedido)
    if resumen.monto_ejecutado != Decimal("0"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "No se puede anular un pedido con ejecución. Requiere regularización contable.",
        )
    pedido.estado = "CANCELADO"
    pedido.observacion = (
        (pedido.observacion + " | " if pedido.observacion else "")
        + "ANULACIÓN: "
        + datos.motivo.strip()
    )[:500]
    auditoria.registrar(
        session,
        tenant_id,
        "PEDIDO_GERENCIA_ANULADO",
        "pedido_gerencia",
        pedido.id,
        {"motivo": datos.motivo.strip(), "actor": auth.codigo},
    )
    session.commit()
    return _resumen_pedido(session, tenant_id, pedido)


@router.patch("/pedidos/{pedido_id}", response_model=PedidoGerenciaOut)
def actualizar_pedido_gerencia(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    pedido_id: uuid.UUID,
    datos: PedidoGerenciaActualizarIn,
) -> PedidoGerenciaOut:
    _validar_acceso(auth.rol)
    pedido = _pedido_valido(session, tenant_id, pedido_id, auth)
    if pedido.estado == "CANCELADO":
        raise HTTPException(status.HTTP_409_CONFLICT, "Pedido cancelado; no puede reabrirse")
    if "responsable_id" in datos.model_fields_set:
        nuevo = session.get(Miembro, datos.responsable_id) if datos.responsable_id else None
        if datos.responsable_id is not None and (
            nuevo is None
            or nuevo.tenant_id != tenant_id
            or nuevo.rol != RolMiembro.RESPONSABLE
            or not nuevo.activo
            or nuevo.deleted_at is not None
        ):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Responsable inválido")
        if pedido.responsable_id != datos.responsable_id:
            tiene_asignaciones = session.scalar(
                select(AsignacionPedidoGerencia.id).where(
                    AsignacionPedidoGerencia.tenant_id == tenant_id,
                    AsignacionPedidoGerencia.pedido_id == pedido.id,
                )
            )
            if tiene_asignaciones is not None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Quite asignaciones anteriores antes de transferir",
                )
        if pedido.gerente_id is not None and datos.responsable_id is not None:
            vinculo = session.scalar(
                select(GerenteResponsable.id).where(
                    GerenteResponsable.tenant_id == tenant_id,
                    GerenteResponsable.gerente_id == pedido.gerente_id,
                    GerenteResponsable.responsable_id == datos.responsable_id,
                    GerenteResponsable.activo.is_(True),
                )
            )
            if vinculo is None:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable fuera de Gerencia")
        pedido.responsable_id = datos.responsable_id
    if pedido.responsable_id is not None and datos.modo_distribucion in {
        "SEMIASISTIDA",
        "AUTOMATICA",
    }:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Distribución reservada al Responsable"
        )
    anterior = {
        "monto_solicitado": str(pedido.monto_solicitado),
        "modalidad": pedido.modalidad,
        "modo_distribucion": pedido.modo_distribucion,
        "estado": pedido.estado,
        "observacion": pedido.observacion,
    }
    if datos.monto_solicitado is not None:
        pedido.monto_solicitado = datos.monto_solicitado
    if datos.modalidad is not None:
        pedido.modalidad = datos.modalidad
    if datos.modo_distribucion is not None:
        pedido.modo_distribucion = datos.modo_distribucion
    if datos.estado is not None:
        pedido.estado = datos.estado
    if "observacion" in datos.model_fields_set:
        pedido.observacion = datos.observacion.strip() if datos.observacion else None

    if pedido.responsable_id is None and (
        datos.modo_distribucion in {"SEMIASISTIDA", "AUTOMATICA"}
        or (
            datos.monto_solicitado is not None
            and pedido.modo_distribucion in {"SEMIASISTIDA", "AUTOMATICA"}
        )
    ):
        _generar_distribucion_usuario(session, tenant_id, auth, pedido)

    auditoria.registrar(
        session,
        tenant_id,
        "PEDIDO_GERENCIA_ACTUALIZADO",
        "pedido_gerencia",
        pedido.id,
        {
            "anterior": anterior,
            "nuevo": datos.model_dump(exclude_unset=True),
            "actor": auth.codigo,
        },
    )
    session.commit()
    return _resumen_pedido(session, tenant_id, pedido)


@router.post(
    "/pedidos/{pedido_id}/asignaciones",
    response_model=PedidoGerenciaOut,
)
def agregar_asignacion_pedido(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    pedido_id: uuid.UUID,
    datos: AsignacionPedidoGerenciaIn,
) -> PedidoGerenciaOut:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Distribución reservada al Responsable")
    pedido = _pedido_valido(session, tenant_id, pedido_id, auth)
    if pedido.responsable_id is not None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "El pedido corresponde al Responsable asignado"
        )
    usuario = _usuario_valido(session, tenant_id, datos.usuario_id)

    gestor = None
    if datos.gestor_id is not None:
        gestor = session.get(Gestor, datos.gestor_id)
        if (
            gestor is None
            or gestor.tenant_id != tenant_id
            or gestor.deleted_at is not None
            or gestor.usuario_id != usuario.id
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "El Gestor no pertenece al Usuario seleccionado",
            )

    proveedor = None
    if datos.proveedor_id is not None:
        proveedor = session.get(Empresa, datos.proveedor_id, with_for_update=True)
        if (
            proveedor is None
            or proveedor.tenant_id != tenant_id
            or proveedor.deleted_at is not None
            or not proveedor.proveedor_activo
            or proveedor.tipo_relacion not in {"PROVEEDOR", "AMBOS"}
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "La empresa seleccionada no es un Proveedor activo",
            )

    duplicada = session.scalar(
        select(AsignacionPedidoGerencia).where(
            AsignacionPedidoGerencia.tenant_id == tenant_id,
            AsignacionPedidoGerencia.pedido_id == pedido.id,
            AsignacionPedidoGerencia.usuario_id == usuario.id,
            AsignacionPedidoGerencia.gestor_id == datos.gestor_id,
            AsignacionPedidoGerencia.proveedor_id == datos.proveedor_id,
        )
    )
    if duplicada is not None:
        duplicada.monto_asignado = datos.monto_asignado
        asignacion = duplicada
    else:
        asignacion = AsignacionPedidoGerencia(
            tenant_id=tenant_id,
            pedido_id=pedido.id,
            usuario_id=usuario.id,
            gestor_id=gestor.id if gestor else None,
            proveedor_id=proveedor.id if proveedor else None,
            monto_asignado=datos.monto_asignado,
            creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
        )
        session.add(asignacion)

    session.flush()
    auditoria.registrar(
        session,
        tenant_id,
        "PEDIDO_GERENCIA_ASIGNACION",
        "asignacion_pedido_gerencia",
        asignacion.id,
        {
            "pedido_id": str(pedido.id),
            "usuario_id": str(usuario.id),
            "gestor_id": str(gestor.id) if gestor else None,
            "proveedor_id": str(proveedor.id) if proveedor else None,
            "monto": str(datos.monto_asignado),
        },
    )
    session.commit()
    return _resumen_pedido(session, tenant_id, pedido)


@router.delete(
    "/pedidos/{pedido_id}/asignaciones/{asignacion_id}",
    response_model=PedidoGerenciaOut,
)
def eliminar_asignacion_pedido(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    pedido_id: uuid.UUID,
    asignacion_id: uuid.UUID,
) -> PedidoGerenciaOut:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Distribución reservada al Responsable")
    pedido = _pedido_valido(session, tenant_id, pedido_id, auth)
    asignacion = session.get(AsignacionPedidoGerencia, asignacion_id)
    if asignacion is None or asignacion.tenant_id != tenant_id or asignacion.pedido_id != pedido.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Asignación no encontrada")
    session.delete(asignacion)
    auditoria.registrar(
        session,
        tenant_id,
        "PEDIDO_GERENCIA_ASIGNACION_ELIMINADA",
        "asignacion_pedido_gerencia",
        asignacion.id,
        {"pedido_id": str(pedido.id), "actor": auth.codigo},
    )
    session.commit()
    return _resumen_pedido(session, tenant_id, pedido)


@router.post("/planes", response_model=PlanLiquidacionOut, status_code=status.HTTP_201_CREATED)
def crear_plan(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: PlanLiquidacionIn,
) -> PlanLiquidacion:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    _usuario_valido(session, tenant_id, datos.usuario_id)
    plan = PlanLiquidacion(
        tenant_id=tenant_id,
        usuario_id=datos.usuario_id,
        nombre=datos.nombre.strip(),
        porcentaje=datos.porcentaje,
        vigencia_desde=datos.vigencia_desde,
        vigencia_hasta=datos.vigencia_hasta,
        activo=True,
        creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
    )
    session.add(plan)
    session.commit()
    return plan


@router.get("/planes", response_model=list[PlanLiquidacionOut])
def listar_planes(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[PlanLiquidacion]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    return list(
        session.scalars(
            select(PlanLiquidacion)
            .where(PlanLiquidacion.tenant_id == tenant_id)
            .order_by(PlanLiquidacion.vigencia_desde.desc())
        )
    )


@router.post("/cuentas", response_model=CuentaPagoERPOut, status_code=status.HTTP_201_CREATED)
def crear_cuenta(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: CuentaPagoERPIn,
) -> CuentaPagoERP:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    _usuario_valido(session, tenant_id, datos.usuario_id)
    cuenta = CuentaPagoERP(
        tenant_id=tenant_id,
        usuario_id=datos.usuario_id,
        titular=datos.titular.strip(),
        banco=datos.banco.strip(),
        tipo_cuenta=datos.tipo_cuenta.strip(),
        moneda=datos.moneda,
        numero_cuenta=datos.numero_cuenta,
        cci=datos.cci,
        porcentaje_distribucion=datos.porcentaje_distribucion,
        activa=True,
        creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
    )
    session.add(cuenta)
    session.commit()
    return cuenta


@router.get("/cuentas", response_model=list[CuentaPagoERPOut])
def listar_cuentas(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[CuentaPagoERP]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    return list(
        session.scalars(
            select(CuentaPagoERP)
            .where(CuentaPagoERP.tenant_id == tenant_id)
            .order_by(CuentaPagoERP.created_at.desc())
        )
    )


@router.post("/adelantos", response_model=AdelantoERPOut, status_code=status.HTTP_201_CREATED)
def crear_adelanto(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: AdelantoERPIn,
) -> AdelantoERP:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    _usuario_valido(session, tenant_id, datos.usuario_id)
    adelanto = AdelantoERP(
        tenant_id=tenant_id,
        usuario_id=datos.usuario_id,
        fecha=datos.fecha,
        moneda=datos.moneda,
        monto=datos.monto,
        descripcion=datos.descripcion,
        aplicado=False,
        creado_por_cuenta_id=cuenta_administradora_responsable(session, auth),
    )
    session.add(adelanto)
    session.commit()
    return adelanto


@router.get("/adelantos", response_model=list[AdelantoERPOut])
def listar_adelantos(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[AdelantoERP]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    return list(
        session.scalars(
            select(AdelantoERP)
            .where(AdelantoERP.tenant_id == tenant_id)
            .order_by(AdelantoERP.fecha.desc())
        )
    )


@router.post("", response_model=PagoERPOut, status_code=status.HTTP_201_CREATED)
def programar_pago(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    datos: PagoERPProgramarIn,
) -> PagoERP:
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        "La programación corresponde exclusivamente al Responsable del Usuario",
    )


@router.get("", response_model=list[PagoERPOut])
def listar_pagos(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
) -> list[PagoERP]:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    return list(
        session.scalars(
            select(PagoERP)
            .where(PagoERP.tenant_id == tenant_id)
            .order_by(PagoERP.created_at.desc())
        )
    )


@router.patch("/{pago_id}", response_model=PagoERPOut)
def actualizar_pago(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    pago_id: uuid.UUID,
    datos: PagoERPActualizarIn,
) -> PagoERP:
    _validar_acceso(auth.rol)
    if auth.rol == RolMiembro.GERENTE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Operación fuera de las atribuciones financieras de Gerencia",
        )
    pago = session.get(PagoERP, pago_id)
    if pago is None or pago.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pago no encontrado")

    if datos.estado is not None:
        estado = datos.estado.upper()
        permitidos = {"PROGRAMADO", "APROBADO", "PAGADO", "CONCILIADO"}
        if estado not in permitidos:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Estado inválido")
        if estado in {"PAGADO", "CONCILIADO"} and auth.rol != RolMiembro.GERENTE:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Solo Gerencia puede confirmar pago o conciliación",
            )
        pago.estado = estado
    if datos.fecha_pago is not None:
        pago.fecha_pago = datos.fecha_pago
    if datos.voucher_documento_id is not None:
        pago.voucher_documento_id = datos.voucher_documento_id
    if datos.conciliado is not None:
        if datos.conciliado and auth.rol != RolMiembro.GERENTE:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Solo Gerencia puede conciliar pagos",
            )
        pago.conciliado = datos.conciliado
        if datos.conciliado:
            pago.estado = "CONCILIADO"

    auditoria.registrar(
        session,
        tenant_id,
        "PAGO_ERP_ACTUALIZADO",
        "pago_erp",
        pago.id,
        {"estado": pago.estado, "conciliado": pago.conciliado},
    )
    session.commit()
    return pago


@router.delete("/{pago_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_programacion(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    pago_id: uuid.UUID,
) -> None:
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        "La anulación corresponde exclusivamente al Responsable del Usuario",
    )
