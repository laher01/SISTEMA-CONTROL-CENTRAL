"""Plan de depósitos del Responsable (sin transferencias ni confirmación de pagos)."""

import uuid
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select

from app.api.deps import OperativeAuthDep, SessionDep, TenantDep
from app.api.routes.pagos_responsables import _calculo, _gerentes_de_responsable
from app.enums import RolMiembro
from app.models import Miembro, PagoERP, PlanDepositosERP
from app.services import auditoria
from app.services.bloqueo_financiero_misd import bloquear_tenant_financiero

router = APIRouter(prefix="/responsable/cuentas-depositar", tags=["cuentas-depositar"])
Moneda = Literal["PEN", "USD"]
CERO = Decimal("0.00")
Texto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class CuentaDeposito(BaseModel):
    banco: Texto
    titular: Texto
    tipo: Literal["AHORROS", "CORRIENTE", "OTRA"]
    numero: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9 -]{4,34}$")]
    cci: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^([0-9]{20})?$")] = ""
    monto: Decimal = Field(ge=0, max_digits=14, decimal_places=2)

    @model_validator(mode="after")
    def validar_numero(self) -> "CuentaDeposito":
        self.numero = self.numero.replace(" ", "").replace("-", "")
        if not 4 <= len(self.numero) <= 34:
            raise ValueError("Número de cuenta inválido")
        self.monto = self.monto.quantize(Decimal("0.01"))
        return self


class Distribucion(BaseModel):
    cuentas: list[CuentaDeposito] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def sin_duplicados(self) -> "Distribucion":
        claves = [(c.banco.casefold(), c.numero) for c in self.cuentas]
        ccis = [c.cci for c in self.cuentas if c.cci]
        if len(claves) != len(set(claves)) or len(ccis) != len(set(ccis)):
            raise ValueError("No repita una cuenta en la misma distribución")
        return self


class GuardarDistribucion(Distribucion):
    version: int = Field(ge=0)


class Beneficiario(BaseModel):
    id: uuid.UUID
    codigo: str
    nombre: str
    total: Decimal
    version: int
    cuentas: list[CuentaDeposito]
    sugeridas: bool
    asignado: Decimal
    pendiente: Decimal


class ResumenDepositos(BaseModel):
    mes: date
    moneda: Moneda
    comision_cobrar: Decimal | None
    pagos_programados: Decimal
    pagos_confirmados: Decimal
    diferencia_estimada: Decimal | None
    responsable: Beneficiario
    usuarios: list[Beneficiario]


def _responsable(session: SessionDep, tenant_id: TenantDep, auth: OperativeAuthDep) -> Miembro:
    if auth.rol != RolMiembro.RESPONSABLE or auth.miembro_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo Responsable")
    miembro = session.get(Miembro, auth.miembro_id)
    if (
        miembro is None
        or miembro.tenant_id != tenant_id
        or miembro.rol != RolMiembro.RESPONSABLE
        or not miembro.activo
        or miembro.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Responsable fuera de su ámbito")
    return miembro


def _fin_mes(mes: date) -> date:
    if mes.day != 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Seleccione el inicio del mes")
    return mes.replace(day=monthrange(mes.year, mes.month)[1])


def _miembros(session: SessionDep, tenant_id: TenantDep, responsable: Miembro) -> list[Miembro]:
    return list(
        session.scalars(
            select(Miembro)
            .where(
                Miembro.tenant_id == tenant_id,
                Miembro.responsable_id == responsable.id,
                Miembro.rol == RolMiembro.USUARIO,
                Miembro.activo.is_(True),
                Miembro.deleted_at.is_(None),
            )
            .order_by(Miembro.codigo)
        )
    )


def _saldos(
    session: SessionDep,
    tenant_id: TenantDep,
    usuarios: list[Miembro],
    mes: date,
    fin: date,
    moneda: Moneda,
) -> tuple[dict[uuid.UUID, Decimal], Decimal]:
    # Cada liquidación pertenece al mes en que termina su periodo: sin doble conteo
    # en los casos multi-mes. Saldo histórico confirmado se conserva para el neto.
    pendientes: dict[uuid.UUID, Decimal] = {}
    confirmados = CERO
    for pago in session.scalars(
        select(PagoERP).where(
            PagoERP.tenant_id == tenant_id,
            PagoERP.usuario_id.in_([u.id for u in usuarios]),
            PagoERP.moneda == moneda,
            PagoERP.periodo_hasta >= mes,
            PagoERP.periodo_hasta <= fin,
            PagoERP.estado.in_(["PROGRAMADO", "PAGADO"]),
        )
    ):
        if pago.estado == "PROGRAMADO":
            pendientes[pago.usuario_id] = pendientes.get(pago.usuario_id, CERO) + pago.saldo
        else:
            confirmados += pago.saldo
    return pendientes, confirmados


def _comision(
    session: SessionDep,
    tenant_id: TenantDep,
    responsable: Miembro,
    mes: date,
    fin: date,
    moneda: Moneda,
) -> Decimal | None:
    gerentes = _gerentes_de_responsable(session, tenant_id, responsable.id)
    if not gerentes:
        return None
    return sum(
        (
            Decimal(
                str(
                    _calculo(session, tenant_id, mes, fin, moneda, responsable.id, g.id)[
                        "total_comisiones"
                    ]
                )
            )
            for g in gerentes
        ),
        CERO,
    )


def _planes(
    session: SessionDep, tenant_id: TenantDep, responsable: Miembro, mes: date, moneda: Moneda
) -> tuple[dict[uuid.UUID, PlanDepositosERP], dict[uuid.UUID, PlanDepositosERP]]:
    actuales: dict[uuid.UUID, PlanDepositosERP] = {}
    anteriores: dict[uuid.UUID, PlanDepositosERP] = {}
    for plan in session.scalars(
        select(PlanDepositosERP)
        .where(
            PlanDepositosERP.tenant_id == tenant_id,
            PlanDepositosERP.responsable_id == responsable.id,
            PlanDepositosERP.periodo_mes <= mes,
            PlanDepositosERP.moneda == moneda,
        )
        .order_by(PlanDepositosERP.periodo_mes.desc())
    ):
        if plan.periodo_mes == mes:
            actuales[plan.beneficiario_id] = plan
        else:
            anteriores.setdefault(plan.beneficiario_id, plan)
    return actuales, anteriores


def _fila(
    miembro: Miembro,
    total: Decimal,
    actuales: dict[uuid.UUID, PlanDepositosERP],
    anteriores: dict[uuid.UUID, PlanDepositosERP],
) -> Beneficiario:
    plan = actuales.get(miembro.id)
    anterior = anteriores.get(miembro.id) if plan is None else None
    fuente = plan or anterior
    cuentas = Distribucion.model_validate(fuente.distribucion).cuentas if fuente else []
    if anterior:
        cuentas = [cuenta.model_copy(update={"monto": CERO}) for cuenta in cuentas]
    asignado = sum((cuenta.monto for cuenta in cuentas), CERO)
    total = max(total, CERO)
    return Beneficiario(
        id=miembro.id,
        codigo=miembro.codigo,
        nombre=miembro.nombre,
        total=total,
        version=plan.version if plan else 0,
        cuentas=cuentas,
        sugeridas=bool(anterior and cuentas),
        asignado=asignado,
        pendiente=total - asignado,
    )


def _resumen(
    session: SessionDep, tenant_id: TenantDep, responsable: Miembro, mes: date, moneda: Moneda
) -> ResumenDepositos:
    fin = _fin_mes(mes)
    usuarios = _miembros(session, tenant_id, responsable)
    pendientes, confirmados = _saldos(session, tenant_id, usuarios, mes, fin, moneda)
    programados = sum(pendientes.values(), CERO)
    comision = _comision(session, tenant_id, responsable, mes, fin, moneda)
    diferencia = comision - programados - confirmados if comision is not None else None
    actuales, anteriores = _planes(session, tenant_id, responsable, mes, moneda)
    return ResumenDepositos(
        mes=mes,
        moneda=moneda,
        comision_cobrar=comision,
        pagos_programados=programados,
        pagos_confirmados=confirmados,
        diferencia_estimada=diferencia,
        responsable=_fila(
            responsable, diferencia if diferencia is not None else CERO, actuales, anteriores
        ),
        usuarios=[
            _fila(u, pendientes.get(u.id, CERO), actuales, anteriores)
            for u in usuarios
            if u.id in pendientes or u.id in actuales
        ],
    )


@router.get("")
def consultar(
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    response: Response,
    mes: date,
    moneda: Moneda = "PEN",
) -> ResumenDepositos:
    response.headers["Cache-Control"] = "no-store"
    responsable = _responsable(session, tenant_id, auth)
    return _resumen(session, tenant_id, responsable, mes, moneda)


@router.put("/{beneficiario_id}")
def guardar(
    beneficiario_id: uuid.UUID,
    datos: GuardarDistribucion,
    session: SessionDep,
    tenant_id: TenantDep,
    auth: OperativeAuthDep,
    response: Response,
    mes: date,
    moneda: Moneda = "PEN",
) -> dict[str, int]:
    response.headers["Cache-Control"] = "no-store"
    responsable = _responsable(session, tenant_id, auth)
    _fin_mes(mes)
    # Conserva el contrato común de escrituras financieras y evita dos altas simultáneas.
    # La asignación es solo previsión: nunca descuenta saldos reales ni confirma un pago.
    bloquear_tenant_financiero(session, tenant_id)
    resumen = _resumen(session, tenant_id, responsable, mes, moneda)
    fila = next(
        (f for f in [resumen.responsable, *resumen.usuarios] if f.id == beneficiario_id), None
    )
    if fila is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Beneficiario no disponible en el periodo")
    if datos.version != fila.version:
        raise HTTPException(status.HTTP_409_CONFLICT, "El plan cambió. Actualice antes de guardar")
    asignado = sum((cuenta.monto for cuenta in datos.cuentas), CERO)
    if asignado > fila.total:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "La asignación supera el saldo")
    plan = session.scalar(
        select(PlanDepositosERP).where(
            PlanDepositosERP.tenant_id == tenant_id,
            PlanDepositosERP.responsable_id == responsable.id,
            PlanDepositosERP.beneficiario_id == beneficiario_id,
            PlanDepositosERP.periodo_mes == mes,
            PlanDepositosERP.moneda == moneda,
        )
    )
    distribucion = Distribucion(cuentas=datos.cuentas).model_dump(mode="json")
    if plan is None:
        plan = PlanDepositosERP(
            tenant_id=tenant_id,
            responsable_id=responsable.id,
            beneficiario_id=beneficiario_id,
            periodo_mes=mes,
            moneda=moneda,
            distribucion=distribucion,
            version=1,
        )
        session.add(plan)
    else:
        plan.distribucion = distribucion
        plan.version += 1
    session.flush()
    # No incluir números de cuenta, CCI, titular ni datos bancarios en auditoría.
    auditoria.registrar(
        session,
        tenant_id,
        "PLAN_DEPOSITOS_GUARDADO",
        "plan_depositos_erp",
        plan.id,
        {
            "actor": auth.codigo,
            "beneficiario_id": str(beneficiario_id),
            "mes": mes.isoformat(),
            "moneda": moneda,
            "monto_asignado": str(asignado),
            "version": plan.version,
            "cantidad_cuentas": len(datos.cuentas),
        },
    )
    version = plan.version
    session.commit()
    return {"version": version}
