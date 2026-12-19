"""Planes de depósito: importe vigente, aislamiento y conservación de liquidaciones."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Auditoria, Miembro, PagoERP, PlanDepositosERP, Tenant
from tests.conftest import AuthPrueba
from tests.test_pagos_responsables import _preparar

URL = "/api/v1/responsable/cuentas-depositar"
PERIODO = {"mes": "2026-09-01", "moneda": "PEN"}


def _pago(
    tenant_id: uuid.UUID,
    usuario_id: uuid.UUID,
    saldo: str,
    *,
    estado: str = "PROGRAMADO",
    desde: date = date(2026, 9, 1),
    hasta: date = date(2026, 9, 30),
    moneda: str = "PEN",
) -> PagoERP:
    return PagoERP(
        tenant_id=tenant_id,
        usuario_id=usuario_id,
        periodo_desde=desde,
        periodo_hasta=hasta,
        moneda=moneda,
        produccion_total=Decimal("1000"),
        porcentaje=Decimal("2"),
        bruto=Decimal(saldo),
        adelantos=Decimal("0"),
        saldo=Decimal(saldo),
        estado=estado,
    )


def _cuenta(monto: str) -> dict[str, str]:
    return {
        "banco": "Banco sintético",
        "titular": "Titular sintético",
        "tipo": "AHORROS",
        "numero": "00000001",
        "cci": "00000000000000000001",
        "monto": monto,
    }


def _equipo(session: Session, auth_prueba: AuthPrueba) -> tuple[uuid.UUID, uuid.UUID]:
    responsable_str, _ = _preparar(session, auth_prueba)
    responsable_id = uuid.UUID(responsable_str)
    usuario = session.scalar(select(Miembro).where(Miembro.responsable_id == responsable_id))
    assert usuario is not None
    auth_prueba.contexto = replace(
        auth_prueba.contexto, miembro_id=responsable_id, rol="RESPONSABLE", codigo="RESP-01"
    )
    return responsable_id, usuario.id


def test_distribucion_mes_y_montos_decimales(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    responsable, usuario = _equipo(session, auth_prueba)
    tid = auth_prueba.contexto.tenant_id
    pago = _pago(tid, usuario, "20.00")
    session.add_all(
        [
            pago,
            _pago(tid, usuario, "500.00", estado="ANULADO", hasta=date(2026, 9, 29)),
            _pago(tid, usuario, "3.00", estado="PAGADO", hasta=date(2026, 9, 28)),
            _pago(tid, usuario, "100.00", moneda="USD"),
            _pago(tid, usuario, "200.00", desde=date(2026, 8, 1), hasta=date(2026, 8, 31)),
        ]
    )
    session.commit()
    pago_id = pago.id
    response = client.get(URL, params=PERIODO)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["comision_cobrar"] == "35.00"
    assert data["pagos_programados"] == "20.00"
    assert data["pagos_confirmados"] == "3.00"
    assert data["diferencia_estimada"] == "12.00"
    assert len(data["usuarios"]) == 1
    assert data["usuarios"][0]["total"] == "20.00"
    assert data["responsable"]["total"] == "12.00"
    for beneficiario, total, monto in [(responsable, "12.00", "5.25"), (usuario, "20.00", "10.01")]:
        resultado = client.put(
            f"{URL}/{beneficiario}",
            params=PERIODO,
            json={"version": 0, "cuentas": [_cuenta(monto)]},
        )
        assert resultado.status_code == 200, resultado.text
        assert resultado.json()["version"] == 1
        exceso = client.put(
            f"{URL}/{beneficiario}",
            params=PERIODO,
            json={"version": 1, "cuentas": [_cuenta(str(Decimal(total) + Decimal("0.01")))]},
        )
        assert exceso.status_code == 422
        assert (
            client.put(
                f"{URL}/{beneficiario}",
                params=PERIODO,
                json={"version": 0, "cuentas": [_cuenta(monto)]},
            ).status_code
            == 409
        )
    data = client.get(URL, params=PERIODO).json()
    assert data["responsable"]["pendiente"] == "6.75"
    assert data["usuarios"][0]["pendiente"] == "9.99"
    assert data["usuarios"][0]["cuentas"][0]["numero"] == "00000001"
    # Ningún cambio a las liquidaciones ni datos bancarios en auditoría.
    session.expire_all()
    assert session.get(PagoERP, pago_id).estado == "PROGRAMADO"
    assert session.get(PagoERP, pago_id).saldo == Decimal("20.00")
    auditorias = list(
        session.scalars(select(Auditoria).where(Auditoria.accion == "PLAN_DEPOSITOS_GUARDADO"))
    )
    assert len(auditorias) == 2
    assert all(
        "00000001" not in str(a.datos) and "Titular sintético" not in str(a.datos)
        for a in auditorias
    )

    siguiente = client.get(URL, params={"mes": "2026-10-01", "moneda": "PEN"}).json()
    assert siguiente["responsable"]["sugeridas"] is True
    assert siguiente["responsable"]["cuentas"][0]["monto"] == "0.00"
    assert siguiente["responsable"]["version"] == 0
    assert siguiente["usuarios"] == []
    dolares = client.get(URL, params={**PERIODO, "moneda": "USD"}).json()
    assert dolares["usuarios"][0]["cuentas"] == []
    assert dolares["usuarios"][0]["total"] == "100.00"


def test_solo_rol_responsable_y_su_equipo(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    responsable, usuario = _equipo(session, auth_prueba)
    tid = auth_prueba.contexto.tenant_id
    ajeno = Miembro(tenant_id=tid, codigo="RESP-OTRO", nombre="Otro", rol="RESPONSABLE")
    otro_tenant = Tenant(nombre="Tenant sintético aislado")
    session.add_all([ajeno, otro_tenant])
    session.flush()
    externo = Miembro(
        tenant_id=otro_tenant.id, codigo="RESP-EXT", nombre="Externo", rol="RESPONSABLE"
    )
    session.add(externo)
    session.add(_pago(tid, usuario, "20.00"))
    session.commit()
    otid, externo_id, ajeno_id = otro_tenant.id, externo.id, ajeno.id
    contexto = auth_prueba.contexto
    payload = {"version": 0, "cuentas": [_cuenta("1.00")]}
    assert client.put(f"{URL}/{usuario}", params=PERIODO, json=payload).status_code == 200
    assert client.put(f"{URL}/{ajeno_id}", params=PERIODO, json=payload).status_code == 404
    assert client.put(f"{URL}/{externo_id}", params=PERIODO, json=payload).status_code == 404
    auth_prueba.contexto = replace(contexto, miembro_id=ajeno_id, codigo="RESP-OTRO")
    assert client.get(URL, params=PERIODO).json()["usuarios"] == []
    assert client.put(f"{URL}/{usuario}", params=PERIODO, json=payload).status_code == 404
    # Incluso un contexto incorrecto de tenant/miembro no expone información.
    auth_prueba.contexto = replace(contexto, tenant_id=otid)
    assert client.get(URL, params=PERIODO).status_code == 403
    auth_prueba.contexto = replace(contexto, miembro_id=externo_id, tenant_id=otid)
    response = client.get(URL, params=PERIODO)
    assert response.status_code == 200, response.text
    assert response.json()["responsable"]["cuentas"] == []
    assert response.json()["usuarios"] == []
    for rol in ["ADMINISTRADOR", "GERENTE", "USUARIO", "GESTOR", "SUPERADMIN"]:
        auth_prueba.contexto = replace(contexto, rol=rol)
        assert client.get(URL, params=PERIODO).status_code == 403
        assert client.put(f"{URL}/{responsable}", params=PERIODO, json=payload).status_code == 403
    assert len(list(session.scalars(select(PlanDepositosERP)))) == 1


def test_validacion_mes_moneda_cuentas_y_cambio_liquidacion(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    _, usuario = _equipo(session, auth_prueba)
    tid = auth_prueba.contexto.tenant_id
    pago = _pago(tid, usuario, "20.00")
    session.add(pago)
    session.commit()
    assert client.get(URL, params={"mes": "2026-09-15"}).status_code == 422
    assert client.get(URL, params={**PERIODO, "moneda": "XXX"}).status_code == 422
    for cuentas in [
        [_cuenta("-1.00")],
        [_cuenta("1.001")],
        [_cuenta("NaN")],
        [_cuenta("1.00"), _cuenta("2.00")],
        [{**_cuenta("1.00"), "numero": "----"}],
        [{**_cuenta("1.00"), "cci": "1234"}],
    ]:
        assert (
            client.put(
                f"{URL}/{usuario}",
                params=PERIODO,
                json={"version": 0, "cuentas": cuentas},
            ).status_code
            == 422
        )
    assert (
        client.put(
            f"{URL}/{usuario}",
            params=PERIODO,
            json={"version": 0, "cuentas": [_cuenta("20.00")]},
        ).status_code
        == 200
    )
    pago.estado = "ANULADO"
    session.commit()
    assert client.get(URL, params=PERIODO).json()["usuarios"][0]["pendiente"] == "-20.00"
    assert (
        client.put(
            f"{URL}/{usuario}",
            params=PERIODO,
            json={"version": 1, "cuentas": [_cuenta("20.00")]},
        ).status_code
        == 422
    )
