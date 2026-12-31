"""Regresiones de pedidos múltiples, filtros y excepciones supervisadas."""

import uuid
from datetime import date
from decimal import Decimal

from app.models import Alerta, Empresa, Expediente, Miembro, Tenant
from app.services.ingesta import atribuir_gerencia_inequivoca
from tests.conftest import completar_facturas_de_prueba


def test_pedidos_multiples_no_duplican_expedientes(client, session, auth_prueba):
    from app.models import GerenteEmpresa, GerenteResponsable

    auth_prueba.como_admin()
    tid = auth_prueba.contexto.tenant_id
    gerente = Miembro(tenant_id=tid, codigo="G-MULT", nombre="Gerente", rol="GERENTE")
    resp = Miembro(tenant_id=tid, codigo="R-MULT", nombre="Responsable", rol="RESPONSABLE")
    emisor = Empresa(tenant_id=tid, ruc="20000000001", razon_social="Proveedor")
    receptor = Empresa(
        tenant_id=tid, ruc="20000000002", razon_social="Cliente", tipo_relacion="CLIENTE"
    )
    session.add_all([gerente, resp, emisor, receptor])
    session.flush()
    usuario = Miembro(
        tenant_id=tid, codigo="U-MULT", nombre="Usuario", rol="USUARIO", responsable_id=resp.id
    )
    session.add_all(
        [
            usuario,
            GerenteEmpresa(
                tenant_id=tid, gerente_id=gerente.id, empresa_id=receptor.id, activo=True
            ),
            GerenteResponsable(
                tenant_id=tid, gerente_id=gerente.id, responsable_id=resp.id, activo=True
            ),
        ]
    )
    session.commit()
    ids = []
    for monto in ("500000.00", "500000.00", "200000.00"):
        r = client.post(
            "/api/v1/pagos/pedidos",
            json={
                "gerente_id": str(gerente.id),
                "cliente_id": str(receptor.id),
                "responsable_id": str(resp.id),
                "periodo_mes": "2026-12-01",
                "moneda": "PEN",
                "monto_solicitado": monto,
            },
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    assert len(set(ids)) == 3
    factura = Expediente(
        tenant_id=tid,
        receptor_id=receptor.id,
        emisor_id=emisor.id,
        tipo_comprobante="FACT",
        serie="F001",
        correlativo="1",
        fecha_emision=date(2026, 12, 1),
        moneda="PEN",
        importe_total=Decimal("125"),
        usuario_id=usuario.id,
    )
    session.add(factura)
    session.flush()
    atribuir_gerencia_inequivoca(session, factura)
    assert factura.pedido_gerencia_id is None  # No se adivina un destino entre tres.
    completar_facturas_de_prueba(session)
    pedido = client.put(
        f"/api/v1/gerencias/facturas/{factura.id}/atribuir", json={"pedido_id": ids[0]}
    )
    assert pedido.status_code == 200, pedido.text
    otro = client.put(
        f"/api/v1/gerencias/facturas/{factura.id}/atribuir", json={"pedido_id": ids[1]}
    )
    assert otro.status_code == 409, otro.text
    filas = client.get("/api/v1/pagos/pedidos", params={"mes": "2026-12", "moneda": "PEN"}).json()
    assert len(filas) == 3
    assert sum(Decimal(f["monto_solicitado"]) for f in filas) == Decimal("1200000")
    assert sum(Decimal(f["monto_ejecutado"]) for f in filas) == Decimal("125")


def test_alertas_periodo_consolidado_y_excepcion(client, session, auth_prueba):
    auth_prueba.como_admin()
    tid = auth_prueba.contexto.tenant_id
    otro_tenant = Tenant(nombre="Tenant aislado")
    session.add(otro_tenant)
    session.flush()
    emisor = Empresa(tenant_id=tid, ruc="20000000003", razon_social="Proveedor")
    receptor = Empresa(
        tenant_id=tid, ruc="20000000004", razon_social="Cliente", agente_retencion=True
    )
    session.add_all([emisor, receptor])
    user2 = Miembro(tenant_id=tid, codigo="U-FILTRO", nombre="Otro usuario", rol="USUARIO")
    session.add(user2)
    session.flush()
    ids = []
    for i, mes, user, monto in (
        (1, 12, auth_prueba.usuario_id, "1976"),
        (2, 11, auth_prueba.usuario_id, "1353.80"),
        (3, 12, user2.id, "1204"),
    ):
        exp = Expediente(
            tenant_id=tid,
            emisor_id=emisor.id,
            receptor_id=receptor.id,
            tipo_comprobante="FACT",
            serie="F002",
            correlativo=str(i),
            fecha_emision=date(2026, mes, 10),
            moneda="PEN",
            importe_total=Decimal(monto),
            usuario_id=user,
        )
        session.add(exp)
        session.flush()
        ids.append(exp.id)
        for tipo in ("RETENCION_PENDIENTE", "BANCARIZACION_SIN_VOUCHER"):
            session.add(Alerta(tenant_id=tid, expediente_id=exp.id, tipo=tipo, mensaje="Prueba"))
    ajeno_emisor = Empresa(tenant_id=otro_tenant.id, ruc="20000000005", razon_social="Ajeno")
    ajeno_receptor = Empresa(tenant_id=otro_tenant.id, ruc="20000000006", razon_social="Ajeno")
    session.add_all([ajeno_emisor, ajeno_receptor])
    session.flush()
    ajeno = Expediente(
        tenant_id=otro_tenant.id,
        emisor_id=ajeno_emisor.id,
        receptor_id=ajeno_receptor.id,
        tipo_comprobante="FACT",
        serie="F002",
        correlativo="1",
        fecha_emision=date(2026, 12, 10),
        moneda="PEN",
        importe_total=Decimal("99999"),
    )
    session.add(ajeno)
    session.flush()
    session.add(
        Alerta(
            tenant_id=otro_tenant.id,
            expediente_id=ajeno.id,
            tipo="RETENCION_PENDIENTE",
            mensaje="Ajena",
        )
    )
    completar_facturas_de_prueba(session)
    for tipo in ("RETENCION_PENDIENTE", "BANCARIZACION_SIN_VOUCHER"):
        params = {"mes": "2026-12", "usuario_id": str(auth_prueba.usuario_id)}
        a = client.get("/api/v1/alertas", params={**params, "tipo": tipo})
        d = client.get("/api/v1/dashboard/resumen", params=params)
        assert a.status_code == d.status_code == 200
        assert len(a.json()) == d.json()["alertas_abiertas"][tipo] == 1
        assert a.json()[0]["expediente_id"] == str(ids[0])
    assert client.get("/api/v1/alertas", params={"mes": "2026-99"}).status_code == 422
    params = {"desde": "2026-12-01", "hasta": "2026-12-31"}
    assert Decimal(client.get("/api/v1/pagos/consolidado", params=params).json()["total"]) == 3180
    params["usuario_id"] = str(auth_prueba.usuario_id)
    assert Decimal(client.get("/api/v1/pagos/consolidado", params=params).json()["total"]) == 1976
    # Al cambiar el agrupamiento no se pierde la producción de usuarios sin Responsable.
    sin_responsable = client.get(
        "/api/v1/pagos/consolidado",
        params={**params, "usuario_id": str(user2.id), "agrupar": "RESPONSABLE"},
    )
    assert sin_responsable.status_code == 200
    assert Decimal(sin_responsable.json()["total"]) == 1204
    assert [fila["id"] for fila in sin_responsable.json()["filas"]] == ["sin-responsable"]
    params["usuario_id"] = str(uuid.uuid4())
    assert Decimal(client.get("/api/v1/pagos/consolidado", params=params).json()["total"]) == 0
    assert (
        client.patch(
            f"/api/v1/expedientes/{ajeno.id}/retencion-excepcion", json={"accion": "CONFIRMAR"}
        ).status_code
        == 404
    )
    ruta = f"/api/v1/expedientes/{ids[0]}/retencion-excepcion"
    auth_prueba.como_usuario(auth_prueba.usuario_id)
    assert client.patch(ruta, json={"accion": "CONFIRMAR"}).status_code == 403
    solicitud = client.patch(
        ruta,
        json={
            "accion": "SOLICITAR",
            "causal": "EXONERADA_INAFECTA",
            "sustento": "Operación exonerada de prueba, sustento verificado por Administración",
        },
    )
    assert solicitud.status_code == 200, solicitud.text
    assert "RET" in solicitud.json()["faltantes"]
    assert not solicitud.json()["retencion_no_aplica_confirmada"]
    auth_prueba.como_admin()
    confirmado = client.patch(ruta, json={"accion": "CONFIRMAR"})
    assert confirmado.status_code == 200, confirmado.text
    assert "RET" not in confirmado.json()["faltantes"]
    assert confirmado.json()["retencion_no_aplica_confirmada"]
    retirado = client.patch(ruta, json={"accion": "RETIRAR"})
    assert retirado.status_code == 200
    assert "RET" in retirado.json()["faltantes"]


def test_migracion_no_elimina_pedidos_y_bloquea_reversion_con_datos():
    import importlib.util
    from pathlib import Path

    import pytest
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text

    ruta = Path(__file__).parents[1] / "alembic/versions/20261231_0056_gerencia_retencion.py"
    spec = importlib.util.spec_from_file_location("migration_0056_ger", ruta)
    assert spec is not None and spec.loader is not None
    migracion = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migracion)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE pedidos_gerencia (id INTEGER PRIMARY KEY, tenant_id TEXT, "
                "gerente_id TEXT, cliente_id TEXT, periodo_mes TEXT, moneda TEXT, "
                "CONSTRAINT uq_pedidos_gerente_cliente_mes_moneda UNIQUE "
                "(tenant_id, gerente_id, cliente_id, periodo_mes, moneda))"
            )
        )
        conn.execute(text("CREATE TABLE expedientes (id INTEGER PRIMARY KEY)"))
        conn.execute(
            text("INSERT INTO pedidos_gerencia VALUES (1, 't', 'g', 'c', '2026-12', 'PEN')")
        )
        conn.execute(text("INSERT INTO expedientes VALUES (1)"))
        with Operations.context(MigrationContext.configure(conn)):
            migracion.upgrade()
            assert conn.scalar(text("SELECT COUNT(*) FROM pedidos_gerencia")) == 1
            assert conn.scalar(text("SELECT retencion_no_aplica_confirmada FROM expedientes")) == 0
            migracion.downgrade()
            assert inspect(conn).get_unique_constraints("pedidos_gerencia")
            migracion.upgrade()
            conn.execute(
                text("INSERT INTO pedidos_gerencia VALUES (2, 't', 'g', 'c', '2026-12', 'PEN')")
            )
            with pytest.raises(RuntimeError, match="restauración supervisada"):
                migracion.downgrade()
            assert conn.scalar(text("SELECT COUNT(*) FROM pedidos_gerencia")) == 2
