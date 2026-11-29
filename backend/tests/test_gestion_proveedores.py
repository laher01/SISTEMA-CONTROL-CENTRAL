from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Empresa, Expediente
from tests.conftest import AuthPrueba


def test_retiro_proveedor_preserva_cliente_e_historial(
    client: TestClient, auth_prueba: AuthPrueba, session: Session
) -> None:
    auth_prueba.como_admin()
    tenant_id = auth_prueba.contexto.tenant_id
    proveedor = Empresa(
        tenant_id=tenant_id, ruc="20599990001", razon_social="Proveedor", tipo_relacion="PROVEEDOR"
    )
    ambos = Empresa(
        tenant_id=tenant_id, ruc="20599990002", razon_social="Ambos", tipo_relacion="AMBOS"
    )
    session.add_all([proveedor, ambos])
    session.flush()
    session.add(
        Expediente(
            tenant_id=tenant_id,
            receptor_id=ambos.id,
            emisor_id=proveedor.id,
            tipo_comprobante="FACT",
            serie="F001",
            correlativo="999",
            fecha_emision=date(2025, 1, 1),
            moneda="PEN",
            importe_total=Decimal("150"),
        )
    )
    session.commit()

    url = f"/api/v1/empresas/{proveedor.id}/proveedor"
    assert client.post(url, json={"accion": "ELIMINAR"}).status_code == 409
    assert client.post(url, json={"accion": "DESACTIVAR"}).status_code == 200
    session.refresh(proveedor)
    assert proveedor.proveedor_activo is False
    assert proveedor.deleted_at is None
    assert client.post(url, json={"accion": "REACTIVAR"}).status_code == 200
    session.refresh(proveedor)
    assert proveedor.proveedor_activo is True

    url = f"/api/v1/empresas/{ambos.id}/proveedor"
    assert client.post(url, json={"accion": "ELIMINAR"}).status_code == 200
    session.refresh(ambos)
    assert ambos.tipo_relacion == "CLIENTE"
    assert ambos.deleted_at is None
    assert client.post(url, json={"accion": "DESACTIVAR"}).status_code == 404
