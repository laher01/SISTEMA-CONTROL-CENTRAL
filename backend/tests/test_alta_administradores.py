from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import CuentaAcceso, Miembro, SesionAcceso, Tenant
from tests.conftest import AuthPrueba


def test_alta_administrador_desde_superadmin(
    client: TestClient,
    auth_prueba: AuthPrueba,
    session: Session,
    engine: Engine,
    settings: Settings,
) -> None:
    if engine.dialect.name == "postgresql":
        with engine.begin() as conexion:
            conexion.execute(text("CREATE SEQUENCE IF NOT EXISTS secuencia_administraciones"))
    settings.tenant_domain = "nexomarnegocioseirl.online"
    settings.tenant_default_url = "https://app.nexomarnegocioseirl.online/ingresar"
    datos = {
        "nombre_administrador": "Luis Arevalo Herrera",
        "nombre_espacio": "Administración Luis Arévalo Herrera",
        "origen": "SUPERADMIN",
        "subdominio": "arevalo",
    }
    assert client.post("/api/v1/configuracion/administraciones", json=datos).status_code == 403
    auth_prueba.como_superadmin()
    r = client.post("/api/v1/configuracion/administraciones", json=datos)
    assert r.status_code == 201, r.text
    cuerpo = r.json()
    assert cuerpo["codigo"] == "LAH-001-AD"
    assert cuerpo["login"] == "ADMIN01"
    assert cuerpo["clave_temporal"]
    tenant = session.scalar(select(Tenant).where(Tenant.codigo == "LAH-001-AD"))
    assert tenant is not None
    assert tenant.id != auth_prueba.contexto.tenant_id
    assert (
        session.scalar(
            select(Miembro).where(Miembro.tenant_id == tenant.id, Miembro.rol == "ADMINISTRADOR")
        )
        is not None
    )
    cuenta_nueva = session.scalar(
        select(CuentaAcceso).where(
            CuentaAcceso.tenant_id == tenant.id,
            CuentaAcceso.login == "ADMIN01",
        )
    )
    assert cuenta_nueva is not None
    assert cuenta_nueva.miembro_id is not None
    assert cuenta_nueva.tenant_id != auth_prueba.contexto.tenant_id

    inventario = client.get("/api/v1/configuracion/administraciones")
    assert inventario.status_code == 200, inventario.text
    tenants = inventario.json()
    assert {item["id"] for item in tenants} == {
        str(auth_prueba.contexto.tenant_id),
        str(tenant.id),
    }
    por_id = {item["id"]: item for item in tenants}
    assert por_id[str(tenant.id)]["documentos"] == 0
    assert (
        por_id[str(tenant.id)]["url_ingreso"]
        == "https://arevalo.nexomarnegocioseirl.online/ingresar"
    )
    assert por_id[str(auth_prueba.contexto.tenant_id)]["url_ingreso"] == settings.tenant_default_url

    # Comprobar inicio de sesión real: el ADMIN01 nuevo pertenece a su tenant.
    login_nuevo = client.post(
        "/api/v1/auth/login",
        json={
            "espacio": cuerpo["codigo"],
            "login": cuerpo["login"],
            "clave": cuerpo["clave_temporal"],
        },
    )
    assert login_nuevo.status_code == 200, login_nuevo.text
    assert login_nuevo.json()["rol"] == "ADMINISTRADOR"
    assert login_nuevo.json()["codigo"] == "ADMIN01"
    assert login_nuevo.json()["cambio_clave_obligatorio"] is True

    # Las mismas credenciales no deben autenticar en el tenant original.
    login_cruzado = client.post(
        "/api/v1/auth/login",
        json={
            "espacio": "pruebas",
            "login": cuerpo["login"],
            "clave": cuerpo["clave_temporal"],
        },
    )
    assert login_cruzado.status_code == 401, login_cruzado.text

    assert client.post("/api/v1/configuracion/administraciones", json=datos).status_code == 409

    ruta_estado = f"/api/v1/configuracion/administraciones/{tenant.id}/estado"
    auth_prueba.como_admin()
    assert client.patch(ruta_estado, json={"estado": "SUSPENDIDO"}).status_code == 403
    auth_prueba.como_superadmin()
    plataforma = auth_prueba.contexto.tenant_id
    assert (
        client.patch(
            f"/api/v1/configuracion/administraciones/{plataforma}/estado",
            json={"estado": "SUSPENDIDO"},
        ).status_code
        == 409
    )
    assert client.patch(ruta_estado, json={"estado": "SUSPENDIDO"}).json() == {
        "estado": "SUSPENDIDO"
    }
    session.expire_all()
    assert (
        session.scalar(
            select(SesionAcceso).where(
                SesionAcceso.cuenta_id == cuenta_nueva.id, SesionAcceso.revocada_at.is_(None)
            )
        )
        is None
    )
    credenciales = {
        "espacio": cuerpo["codigo"],
        "login": cuerpo["login"],
        "clave": cuerpo["clave_temporal"],
    }
    assert client.post("/api/v1/auth/login", json=credenciales).status_code == 401
    assert client.patch(ruta_estado, json={"estado": "ACTIVO"}).json() == {"estado": "ACTIVO"}
    assert client.post("/api/v1/auth/login", json=credenciales).status_code == 200

    ruta_acceso = f"/api/v1/configuracion/administraciones/{tenant.id}/acceso-administrador"
    cambio = {"login_actual": "ADMIN01", "nuevo_login": "AREVALO-ADMIN"}
    auth_prueba.como_admin()
    assert client.post(ruta_acceso, json=cambio).status_code == 403
    auth_prueba.como_superadmin()
    assert client.post(ruta_acceso, json=cambio).json() == {"login": "AREVALO-ADMIN"}
    assert client.post("/api/v1/auth/login", json=credenciales).status_code == 401
    credenciales["login"] = "AREVALO-ADMIN"
    assert client.post("/api/v1/auth/login", json=credenciales).status_code == 200
    reset = client.post(ruta_acceso, json={"login_actual": "AREVALO-ADMIN"})
    assert reset.status_code == 200, reset.text
    assert reset.json()["login"] == "AREVALO-ADMIN"
    assert client.post("/api/v1/auth/login", json=credenciales).status_code == 401
    credenciales["clave"] = reset.json()["clave_temporal"]
    ingreso = client.post("/api/v1/auth/login", json=credenciales)
    assert ingreso.status_code == 200
    assert ingreso.json()["cambio_clave_obligatorio"] is True

    ruta_suscripcion = f"/api/v1/configuracion/administraciones/{tenant.id}/suscripcion"
    ampliar = {"accion": "AMPLIAR_PRUEBA", "dias": 5}
    auth_prueba.como_admin()
    assert client.patch(ruta_suscripcion, json=ampliar).status_code == 403
    auth_prueba.como_superadmin()
    assert client.patch(ruta_suscripcion, json={**ampliar, "dias": 0}).status_code == 422
    ampliada = client.patch(ruta_suscripcion, json=ampliar)
    assert ampliada.status_code == 200, ampliada.text
    assert ampliada.json()["estado"] == "EN_PRUEBA"
    assert (date.fromisoformat(ampliada.json()["prueba_hasta"]) - settings.hoy()).days == 5
    segunda = client.patch(ruta_suscripcion, json=ampliar)
    assert (date.fromisoformat(segunda.json()["prueba_hasta"]) - settings.hoy()).days == 10

    tenant.prueba_hasta = settings.hoy() - timedelta(days=1)
    session.commit()
    assert client.post("/api/v1/auth/login", json=credenciales).status_code == 403
    activada = client.patch(ruta_suscripcion, json={"accion": "ACTIVAR_SUSCRIPCION"})
    assert activada.status_code == 200
    assert activada.json()["estado"] == "ACTIVA"
    assert activada.json()["suscripcion_activada"] == settings.hoy().isoformat()
    assert client.post("/api/v1/auth/login", json=credenciales).status_code == 200
