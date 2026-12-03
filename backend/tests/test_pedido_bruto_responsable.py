from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Empresa, Expediente, Miembro
from app.security import ContextoAcceso
from tests.conftest import AuthPrueba, completar_facturas_de_prueba


def test_gerencia_entrega_bruto_y_responsable_distribuye(
    client: TestClient, auth_prueba: AuthPrueba, session: Session
) -> None:
    tenant_id = auth_prueba.contexto.tenant_id
    resp = Miembro(
        tenant_id=tenant_id,
        codigo="RESPBRUTO",
        nombre="Responsable",
        rol="RESPONSABLE",
        activo=True,
    )
    propio = Miembro(
        tenant_id=tenant_id,
        codigo="USBRUTO",
        nombre="Usuario propio",
        rol="USUARIO",
        activo=True,
    )
    ajeno = Miembro(
        tenant_id=tenant_id,
        codigo="USAJENO",
        nombre="Usuario ajeno",
        rol="USUARIO",
        activo=True,
    )
    cliente = Empresa(
        tenant_id=tenant_id,
        ruc="20599990001",
        razon_social="Cliente presupuesto",
        tipo_relacion="CLIENTE",
    )
    session.add_all([resp, propio, ajeno, cliente])
    session.flush()
    propio.responsable_id = resp.id
    session.commit()

    auth_prueba.como_admin()
    pedido = client.post(
        "/api/v1/pagos/pedidos",
        json={
            "cliente_id": str(cliente.id),
            "responsable_id": str(resp.id),
            "periodo_mes": date(2026, 10, 1).isoformat(),
            "moneda": "PEN",
            "monto_solicitado": "1500.00",
            "modo_distribucion": "MANUAL",
        },
    )
    assert pedido.status_code == 201, pedido.text
    pedido_id = pedido.json()["id"]
    assert pedido.json()["asignaciones"] == []
    assert pedido.json()["responsable_id"] == str(resp.id)
    indebido = client.post(
        "/api/v1/pagos/pedidos",
        json={
            "cliente_id": str(cliente.id),
            "responsable_id": str(resp.id),
            "periodo_mes": "2026-11-01",
            "moneda": "PEN",
            "monto_solicitado": "1000.00",
            "modo_distribucion": "AUTOMATICA",
        },
    )
    assert indebido.status_code == 422

    auth_prueba.contexto = ContextoAcceso(
        cuenta_id=auth_prueba.contexto.cuenta_id,
        tenant_id=tenant_id,
        rol="RESPONSABLE",
        miembro_id=resp.id,
        gestor_id=None,
        usuario_id=None,
        codigo=resp.codigo,
        nombre=resp.nombre,
        cambio_clave_obligatorio=False,
    )
    resumen = client.get("/api/v1/responsable/resumen")
    assert resumen.status_code == 200, resumen.text
    assert len(resumen.json()["pedidos"]) == 1
    assert resumen.json()["pedidos"][0]["monto_solicitado"] == "1500.00"
    url = f"/api/v1/responsable/pedidos/{pedido_id}/distribuir"
    assert (
        client.post(url, json={"usuario_id": str(ajeno.id), "monto": "100.00"}).status_code == 403
    )
    assert (
        client.post(url, json={"usuario_id": str(propio.id), "monto": "1500.01"}).status_code == 422
    )
    registrado = client.post(url, json={"usuario_id": str(propio.id), "monto": "900.00"})
    assert registrado.status_code == 200, registrado.text
    resumen = client.get("/api/v1/responsable/resumen")
    assert resumen.json()["pedidos"][0]["monto_asignado"] == "900.00"
    assert resumen.json()["pedidos"][0]["pendiente_distribuir"] == "600.00"

    proveedores = {
        tipo: Empresa(
            tenant_id=tenant_id,
            ruc=ruc,
            razon_social=f"Proveedor {tipo or 'sin tipo'}",
            tipo_relacion="PROVEEDOR",
            clasificacion_proveedor=tipo,
        )
        for tipo, ruc in (("A", "20599990002"), ("B", "20599990003"), (None, "20599990004"))
    }
    session.add_all(proveedores.values())
    session.flush()
    for numero, fecha, moneda, importe, vinculado, tipo in (
        ("000001", date(2026, 10, 1), "PEN", "400.25", True, "A"),
        ("000002", date(2026, 10, 31), "PEN", "250.50", True, "B"),
        ("000003", date(2026, 11, 1), "PEN", "100.00", True, "A"),
        ("000004", date(2026, 10, 10), "USD", "100.00", True, "B"),
        ("000005", date(2026, 10, 10), "PEN", "100.00", False, "A"),
        ("000006", date(2026, 10, 10), "PEN", "49.25", True, None),
    ):
        session.add(
            Expediente(
                tenant_id=tenant_id,
                receptor_id=cliente.id,
                emisor_id=proveedores[tipo].id,
                tipo_comprobante="FACT",
                serie="F001",
                correlativo=numero,
                fecha_emision=fecha,
                moneda=moneda,
                importe_total=Decimal(importe),
                usuario_id=propio.id,
                pedido_gerencia_id=UUID(pedido_id) if vinculado else None,
            )
        )
    completar_facturas_de_prueba(session)

    resumen = client.get("/api/v1/responsable/resumen")
    assert resumen.status_code == 200, resumen.text
    avance = resumen.json()["pedidos"][0]
    assert avance["monto_ejecutado"] == "700.00"
    assert avance["monto_tipo_a"] == "400.25"
    assert avance["monto_tipo_b"] == "250.50"
    assert avance["saldo_por_ejecutar"] == "800.00"
    assert avance["saldo_tipo_b"] == "1249.50"
    assert avance["pendiente_distribuir"] == "600.00"
    assert avance["avance_usuarios"] == [
        {
            "usuario_id": str(propio.id),
            "codigo": propio.codigo,
            "monto": "700.00",
            "monto_tipo_a": "400.25",
            "monto_tipo_b": "250.50",
        }
    ]

    parametros = {"mes": "2026-10", "moneda": "PEN"}
    produccion = client.get("/api/v1/dashboard/produccion-pedidos", params=parametros)
    assert produccion.status_code == 200, produccion.text
    filas = produccion.json()
    assert {(f["pedido_id"], f["tipo"]): Decimal(f["importe"]) for f in filas} == {
        (pedido_id, "A"): Decimal("400.25"),
        (pedido_id, "B"): Decimal("250.50"),
        (pedido_id, None): Decimal("49.25"),
        (None, "A"): Decimal("100.00"),
    }
    dashboard = client.get(
        "/api/v1/dashboard/desglose", params={"mes": "2026-10", "agrupar_por": "tipo_empresa"}
    )
    assert dashboard.status_code == 200, dashboard.text
    assert sum(Decimal(f["importe"]) for f in filas) == sum(
        Decimal(f["total_pen"]) for f in dashboard.json()["filas"]
    )
    auth_prueba.como_admin()
    assert client.get("/api/v1/dashboard/produccion-pedidos", params=parametros).status_code == 200
    auth_prueba.como_usuario(propio.id)
    assert client.get("/api/v1/dashboard/produccion-pedidos", params=parametros).status_code == 403
