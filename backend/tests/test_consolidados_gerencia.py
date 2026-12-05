"""Consolidado de expedientes por receptor y por Responsable."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Empresa, Expediente, Miembro
from tests.conftest import AuthPrueba, completar_facturas_de_prueba


def test_consolidado_clientes_y_responsables(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    tenant_id = auth_prueba.contexto.tenant_id
    responsable = Miembro(
        tenant_id=tenant_id, codigo="RESP-CONS", nombre="Responsable", rol="RESPONSABLE"
    )
    usuario = Miembro(tenant_id=tenant_id, codigo="USR-CONS", nombre="Usuario", rol="USUARIO")
    cliente_a = Empresa(
        tenant_id=tenant_id, ruc="20538821374", razon_social="Cliente A", tipo_relacion="CLIENTE"
    )
    cliente_b = Empresa(
        tenant_id=tenant_id, ruc="20524011353", razon_social="Cliente B", tipo_relacion="CLIENTE"
    )
    proveedores = [
        Empresa(
            tenant_id=tenant_id,
            ruc=ruc,
            razon_social=f"Proveedor {tipo}",
            tipo_relacion="PROVEEDOR",
            clasificacion_proveedor=tipo,
        )
        for ruc, tipo in (("20538821376", "A"), ("20538821377", "B"))
    ]
    session.add_all([responsable, usuario, cliente_a, cliente_b, *proveedores])
    session.flush()
    usuario.responsable_id = responsable.id
    for i, (receptor, monto, fecha) in enumerate(
        [
            (cliente_a, "100.00", date(2026, 10, 5)),
            (cliente_a, "150.00", date(2026, 10, 6)),
            (cliente_b, "200.00", date(2026, 10, 7)),
            (cliente_b, "1000.00", date(2026, 9, 20)),
        ]
    ):
        session.add(
            Expediente(
                tenant_id=tenant_id,
                emisor_id=proveedores[i % 2].id if i != 2 else cliente_a.id,
                receptor_id=receptor.id,
                tipo_comprobante="FACT",
                serie="F001",
                correlativo=str(i + 1),
                fecha_emision=fecha,
                moneda="PEN",
                importe_total=Decimal(monto),
                usuario_id=usuario.id,
                gerente_id=auth_prueba.contexto.miembro_id,
            )
        )
    completar_facturas_de_prueba(session)
    session.commit()
    auth_prueba.como_gerente()
    url = "/api/v1/pagos/consolidado"
    params = {"desde": "2026-10-01", "hasta": "2026-10-31", "moneda": "PEN"}
    clientes = client.get(url, params={**params, "agrupar": "CLIENTE"})
    assert clientes.status_code == 200, clientes.text
    assert Decimal(clientes.json()["total"]) == Decimal("450.00")
    filas = {f["id"]: f for f in clientes.json()["filas"]}
    assert len(filas) == 2
    assert Decimal(filas[str(cliente_a.id)]["monto_tipo_a"]) == Decimal("100.00")
    assert Decimal(filas[str(cliente_a.id)]["monto_tipo_b"]) == Decimal("150.00")
    assert Decimal(filas[str(cliente_b.id)]["monto"]) == Decimal("200.00")
    assert Decimal(filas[str(cliente_b.id)]["monto_tipo_a"]) == 0
    assert Decimal(filas[str(cliente_b.id)]["monto_tipo_b"]) == 0
    responsables = client.get(url, params={**params, "agrupar": "RESPONSABLE"})
    assert responsables.status_code == 200, responsables.text
    assert Decimal(responsables.json()["total"]) == Decimal("450.00")
    assert len(responsables.json()["filas"]) == 1
    assert responsables.json()["filas"][0]["registros"] == 3
    assert Decimal(responsables.json()["filas"][0]["monto_tipo_a"]) == Decimal("100.00")
    assert Decimal(responsables.json()["filas"][0]["monto_tipo_b"]) == Decimal("150.00")


@pytest.mark.parametrize(
    ("rol", "esperado"),
    [
        ("ADMINISTRADOR", 200),
        ("GERENTE", 200),
        ("SECRETARIA", 200),
        ("RESPONSABLE", 403),
        ("USUARIO", 403),
        ("GESTOR", 403),
        ("SUPERADMIN", 403),
    ],
)
def test_consolidado_solo_roles_autorizados(
    client: TestClient, auth_prueba: AuthPrueba, rol: str, esperado: int
) -> None:
    auth_prueba.contexto = replace(auth_prueba.contexto, rol=rol)
    respuesta = client.get(
        "/api/v1/pagos/consolidado",
        params={"desde": "2026-10-01", "hasta": "2026-10-31"},
    )
    assert respuesta.status_code == esperado, respuesta.text


def test_secretaria_no_accede_a_operaciones_de_pagos(
    client: TestClient, auth_prueba: AuthPrueba
) -> None:
    auth_prueba.contexto = replace(auth_prueba.contexto, rol="SECRETARIA")
    assert client.get("/api/v1/pagos/clientes").status_code == 403
