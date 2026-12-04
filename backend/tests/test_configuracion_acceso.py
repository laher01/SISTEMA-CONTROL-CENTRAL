from dataclasses import replace
from datetime import date
from decimal import Decimal
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import (
    CuentaAcceso,
    CuentaPagoERP,
    Documento,
    Miembro,
    PagoDocumental,
    PermisoConfigurado,
    PlanLiquidacion,
    ReferenciaGRE,
    RelacionDocumento,
    SolicitudRetiroMISD,
)
from app.services.expedientes import obtener_tenant
from app.storage import AlmacenLocal
from tests.conftest import AuthPrueba


def configuracion_payload(
    *,
    registro_publico: bool,
    requiere_aprobacion: bool = True,
) -> dict[str, object]:
    return {
        "registro_publico": registro_publico,
        "requiere_aprobacion": requiere_aprobacion,
        "solo_correos_autorizados": True,
        "requiere_email_verificado": False,
        "acceso_cloudflare_activo": True,
        "duracion_sesion_horas": 12,
        "intentos_fallidos_max": 5,
        "bloqueo_minutos": 15,
        "clave_min_longitud": 10,
        "clave_requiere_letra": True,
        "clave_requiere_numero": True,
    }


def test_configuracion_acceso_es_exclusiva_de_administrador(
    client: TestClient,
    auth_prueba: AuthPrueba,
) -> None:
    auth_prueba.como_superadmin()
    respuesta = client.get("/api/v1/configuracion/acceso")
    assert respuesta.status_code == 403

    auth_prueba.como_admin()
    respuesta = client.get("/api/v1/configuracion/acceso")
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["registro_publico"] is False
    assert datos["requiere_aprobacion"] is True
    assert datos["solo_correos_autorizados"] is True
    assert datos["proveedor_email_configurado"] is False


def test_mantenimiento_elimina_mil_documentos_gre_solo_del_tenant(
    client: TestClient,
    auth_prueba: AuthPrueba,
    session: Session,
    settings: Settings,
) -> None:
    auth_prueba.como_admin()
    tenant_id = auth_prueba.contexto.tenant_id
    otro_tenant = obtener_tenant(session, "otro-tenant-gre")
    almacen = AlmacenLocal(settings.storage_dir)
    documentos = []
    for indice in range(1001):
        propietario = tenant_id if indice < 1000 else otro_tenant.id
        contenido = str(indice % 1000).encode()
        huella = sha256(contenido).hexdigest()
        documento = Documento(
            tenant_id=propietario,
            creado_por_cuenta_id=auth_prueba.contexto.cuenta_id if indice == 0 else None,
            tipo_documento="GRE",
            estado="PENDIENTE",
            sha256=huella,
            nombre_original=f"guia-{indice}.xml",
            mime_type="application/xml",
            tamano_bytes=len(contenido),
            ruta_storage=almacen.guardar(propietario, huella, contenido),
        )
        documentos.append(documento)
    session.add_all(documentos)
    session.flush()
    session.add_all(
        ReferenciaGRE(
            tenant_id=documento.tenant_id,
            documento_id=documento.id,
            serie="T001",
            correlativo=str(indice),
            emisor_ruc="20000000001",
            receptor_ruc="20000000002",
        )
        for indice, documento in enumerate(documentos)
    )
    session.add(
        RelacionDocumento(
            tenant_id=tenant_id,
            origen_id=documentos[0].id,
            destino_id=documentos[1].id,
            tipo="PRUEBA",
            evidencia="Relación de prueba",
        )
    )
    session.commit()

    ruta = "/api/v1/configuracion/mantenimiento"
    seleccion = {
        "todos_los_documentos": True,
        "tipos": ["documentos"],
    }
    vista = client.post(f"{ruta}/vista-previa", json=seleccion)
    assert vista.status_code == 200, vista.text
    assert vista.json()["totales"] == {"documentos": 1000}

    invalida = client.post(f"{ruta}/vista-previa", json={**seleccion, "tipos": ["pagos"]})
    assert invalida.status_code == 422
    frase_anterior = client.post(
        f"{ruta}/limpiar", json={**seleccion, "confirmacion": "ELIMINAR-DATOS-OPERATIVOS"}
    )
    assert frase_anterior.status_code == 422

    pago = PagoDocumental(tenant_id=tenant_id, documento_id=documentos[0].id)
    session.add(pago)
    session.commit()
    confirmacion = {**seleccion, "confirmacion": "ELIMINAR-TODOS-LOS-DOCUMENTOS"}
    bloqueado = client.post(f"{ruta}/limpiar", json=confirmacion)
    assert bloqueado.status_code == 409, bloqueado.text
    assert "pagos_documentales" in bloqueado.json()["detail"]
    assert client.post(f"{ruta}/vista-previa", json=seleccion).json()["totales"] == {
        "documentos": 1000
    }
    assert almacen.ruta_absoluta(documentos[0].ruta_storage).exists()
    assert len(list(session.scalars(select(ReferenciaGRE.id)))) == 1001

    session.delete(pago)
    session.commit()
    respuesta = client.post(f"{ruta}/limpiar", json=confirmacion)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {
        "eliminados": {"documentos": 1000},
        "archivos_eliminados": 1000,
    }
    otro_documento = documentos[-1]
    assert list(session.scalars(select(Documento.id))) == [otro_documento.id]
    assert list(session.scalars(select(ReferenciaGRE.documento_id))) == [otro_documento.id]
    assert session.scalar(select(RelacionDocumento.id)) is None
    assert all(not almacen.ruta_absoluta(doc.ruta_storage).exists() for doc in documentos[:-1])
    assert almacen.leer(otro_documento.ruta_storage) == b"0"


def test_mantenimiento_preserva_expediente_con_historial_misd(
    client: TestClient,
    auth_prueba: AuthPrueba,
    session: Session,
) -> None:
    from tests.xml import factura

    session.add(
        PermisoConfigurado(
            tenant_id=auth_prueba.contexto.tenant_id,
            rol="USUARIO",
            permiso="ELIMINAR_REGISTROS",
            habilitado=True,
        )
    )
    session.commit()

    subida = client.post(
        "/api/v1/documentos",
        files={"archivo": ("misd-protegido.xml", factura())},
    )
    assert subida.status_code == 201, subida.text
    expediente_id = subida.json()["expediente_id"]
    usuario = session.get(Miembro, auth_prueba.usuario_id)
    assert usuario is not None
    responsable = Miembro(
        tenant_id=auth_prueba.contexto.tenant_id,
        codigo="RESP-MANTENIMIENTO",
        nombre="Responsable mantenimiento",
        rol="RESPONSABLE",
        activo=True,
    )
    session.add(responsable)
    session.flush()
    usuario.responsable_id = responsable.id
    cuenta_responsable = CuentaAcceso(
        tenant_id=auth_prueba.contexto.tenant_id,
        login="RESP-MANTENIMIENTO",
        password_hash="hash-pruebas",
        miembro_id=responsable.id,
        activo=True,
        cambio_clave_obligatorio=False,
    )
    session.add(cuenta_responsable)
    session.commit()
    auth_prueba.contexto = replace(
        auth_prueba.contexto,
        cuenta_id=cuenta_responsable.id,
        miembro_id=responsable.id,
        rol="RESPONSABLE",
        usuario_id=None,
        gestor_id=None,
    )
    solicitud = client.post(
        "/api/v1/misd/solicitudes",
        json={"expediente_id": expediente_id, "motivo": "Retiro sujeto a revisión"},
    )
    assert solicitud.status_code == 201, solicitud.text

    auth_prueba.como_admin()
    seleccion = {
        "cuenta_ids": [str(auth_prueba.contexto.cuenta_id)],
        "incluir_sin_trazabilidad": True,
        "tipos": ["documentos", "expedientes"],
        "fecha_desde": None,
        "fecha_hasta": None,
        "confirmacion": "ELIMINAR-DATOS-OPERATIVOS",
    }
    limpieza = client.post("/api/v1/configuracion/mantenimiento/limpiar", json=seleccion)
    assert limpieza.status_code == 409, limpieza.text
    assert "solicitudes MISD" in limpieza.text
    assert client.get(f"/api/v1/expedientes/{expediente_id}").status_code == 200
    assert session.query(SolicitudRetiroMISD).count() == 1


def test_superadmin_autoriza_correo_y_habilita_solicitudes(
    client: TestClient,
    auth_prueba: AuthPrueba,
) -> None:
    auth_prueba.como_admin()

    correo = client.post(
        "/api/v1/configuracion/acceso/correos",
        json={"email": "usuario@empresa.com", "rol_sugerido": "USUARIO"},
    )
    assert correo.status_code == 201, correo.text
    assert correo.json()["email"] == "usuario@empresa.com"

    config = client.put(
        "/api/v1/configuracion/acceso",
        json=configuracion_payload(registro_publico=True),
    )
    assert config.status_code == 200, config.text

    publico = client.get("/api/v1/auth/acceso-publico")
    assert publico.status_code == 200
    assert publico.json() == {"registro_publico": True}

    solicitud = client.post(
        "/api/v1/auth/solicitar-acceso",
        json={
            "email": "usuario@empresa.com",
            "nombre": "Usuario Nuevo",
            "codigo_solicitado": "USUARIO01",
        },
    )
    assert solicitud.status_code == 201, solicitud.text
    assert solicitud.json()["estado"] == "PENDIENTE"


def test_no_permite_solicitud_con_correo_no_autorizado(
    client: TestClient,
    auth_prueba: AuthPrueba,
) -> None:
    auth_prueba.como_admin()
    config = client.put(
        "/api/v1/configuracion/acceso",
        json=configuracion_payload(registro_publico=True),
    )
    assert config.status_code == 200, config.text

    respuesta = client.post(
        "/api/v1/auth/solicitar-acceso",
        json={
            "email": "noautorizado@empresa.com",
            "nombre": "No Autorizado",
            "codigo_solicitado": "NOAUT01",
        },
    )
    assert respuesta.status_code == 403


def test_no_permite_desactivar_aprobacion_sin_verificacion_email(
    client: TestClient,
    auth_prueba: AuthPrueba,
) -> None:
    auth_prueba.como_admin()
    respuesta = client.put(
        "/api/v1/configuracion/acceso",
        json=configuracion_payload(registro_publico=True, requiere_aprobacion=False),
    )
    assert respuesta.status_code == 409


def test_mantenimiento_es_exclusivo_de_administrador(
    client: TestClient,
    auth_prueba: AuthPrueba,
) -> None:
    auth_prueba.como_superadmin()
    respuesta = client.get("/api/v1/configuracion/mantenimiento/administradores")
    assert respuesta.status_code == 403
    seleccion = {"todos_los_documentos": True, "tipos": ["documentos"]}
    ruta = "/api/v1/configuracion/mantenimiento"
    assert client.post(f"{ruta}/vista-previa", json=seleccion).status_code == 403
    assert (
        client.post(
            f"{ruta}/limpiar",
            json={**seleccion, "confirmacion": "ELIMINAR-TODOS-LOS-DOCUMENTOS"},
        ).status_code
        == 403
    )
    auth_prueba.como_admin()
    respuesta = client.get("/api/v1/configuracion/mantenimiento/administradores")
    assert respuesta.status_code == 200, respuesta.text


def test_administrador_previsualiza_y_limpia_su_tenant(
    client: TestClient,
    session: Session,
    auth_prueba: AuthPrueba,
) -> None:
    tenant_id = auth_prueba.contexto.tenant_id
    administrador = Miembro(
        tenant_id=tenant_id,
        codigo="ADMIN02",
        nombre="Administrador dos",
        rol="ADMINISTRADOR",
        activo=True,
    )
    usuario = Miembro(
        tenant_id=tenant_id,
        codigo="USR-MANT",
        nombre="Usuario mantenimiento",
        rol="USUARIO",
        activo=True,
    )
    session.add_all([administrador, usuario])
    session.flush()
    cuenta = CuentaAcceso(
        tenant_id=tenant_id,
        login="ADMIN02",
        password_hash="test-hash",
        miembro_id=administrador.id,
        gestor_id=None,
        activo=True,
        cambio_clave_obligatorio=False,
    )
    session.add(cuenta)
    session.flush()
    plan = PlanLiquidacion(
        tenant_id=tenant_id,
        usuario_id=usuario.id,
        creado_por_cuenta_id=cuenta.id,
        nombre="Plan de prueba",
        porcentaje=Decimal("2.2"),
        vigencia_desde=date(2026, 10, 1),
        vigencia_hasta=None,
        activo=True,
    )
    cuenta_pago = CuentaPagoERP(
        tenant_id=tenant_id,
        usuario_id=usuario.id,
        creado_por_cuenta_id=cuenta.id,
        titular="Usuario mantenimiento",
        banco="Banco prueba",
        tipo_cuenta="AHORROS",
        moneda="PEN",
        numero_cuenta="123",
        cci=None,
        porcentaje_distribucion=Decimal("100"),
        activa=True,
    )
    session.add_all([plan, cuenta_pago])
    session.commit()

    auth_prueba.como_admin()
    listado = client.get("/api/v1/configuracion/mantenimiento/administradores")
    assert listado.status_code == 200, listado.text
    fila = next(item for item in listado.json() if item["login"] == "ADMIN02")
    assert fila["registros"]["planes"] == 1
    assert fila["registros"]["cuentas_pago"] == 1

    seleccion = {
        "cuenta_ids": [str(cuenta.id)],
        "incluir_sin_trazabilidad": False,
        "tipos": ["planes", "cuentas_pago"],
        "fecha_desde": None,
        "fecha_hasta": None,
    }
    previa = client.post(
        "/api/v1/configuracion/mantenimiento/vista-previa",
        json=seleccion,
    )
    assert previa.status_code == 200, previa.text
    assert previa.json()["totales"] == {"planes": 1, "cuentas_pago": 1}

    limpieza = client.post(
        "/api/v1/configuracion/mantenimiento/limpiar",
        json={**seleccion, "confirmacion": "ELIMINAR-DATOS-OPERATIVOS"},
    )
    assert limpieza.status_code == 200, limpieza.text
    assert limpieza.json()["eliminados"] == {"planes": 1, "cuentas_pago": 1}


def test_administrador_no_puede_modificar_cuenta_ni_revocar_sesion_de_otro_tenant(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.models import SesionAcceso, Tenant

    tenant_externo = Tenant(nombre="TENANT EXTERNO AISLADO", codigo="EXTERNO-E2E", estado="ACTIVO")
    session.add(tenant_externo)
    session.flush()
    miembro_externo = Miembro(
        tenant_id=tenant_externo.id,
        codigo="ADMIN-EXTERNO",
        nombre="Administrador externo",
        rol="ADMINISTRADOR",
        activo=True,
    )
    session.add(miembro_externo)
    session.flush()
    cuenta_externa = CuentaAcceso(
        tenant_id=tenant_externo.id,
        login="ADMIN-EXTERNO",
        password_hash="test-hash",
        miembro_id=miembro_externo.id,
        activo=True,
        cambio_clave_obligatorio=False,
    )
    session.add(cuenta_externa)
    session.flush()
    sesion_externa = SesionAcceso(
        tenant_id=tenant_externo.id,
        cuenta_id=cuenta_externa.id,
        token_hash="a" * 64,
        rol_activo="ADMINISTRADOR",
        expira_at=datetime.now(UTC) + timedelta(hours=1),
    )
    session.add(sesion_externa)
    session.commit()

    auth_prueba.como_admin()
    base = "/api/v1/configuracion/acceso"
    assert client.get(f"{base}/cuentas").status_code == 200
    assert all(
        item["id"] != str(cuenta_externa.id) for item in client.get(f"{base}/cuentas").json()
    )
    assert (
        client.patch(f"{base}/cuentas/{cuenta_externa.id}", json={"activo": False}).status_code
        == 404
    )
    assert client.post(f"{base}/cuentas/{cuenta_externa.id}/restablecer-clave").status_code == 404
    assert client.post(f"{base}/cuentas/{cuenta_externa.id}/desbloquear").status_code == 404
    assert client.delete(f"{base}/sesiones/{sesion_externa.id}").status_code == 404

    session.refresh(cuenta_externa)
    session.refresh(sesion_externa)
    assert cuenta_externa.activo is True
    assert sesion_externa.revocada_at is None


def test_administrador_no_modifica_ni_elimina_empresas_ajenas(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    from app.models import Empresa, Tenant

    ajeno = Tenant(nombre="OTRO ESPACIO EMPRESAS", codigo="OTRO-EMP", estado="ACTIVO")
    session.add(ajeno)
    session.flush()
    empresa = Empresa(
        tenant_id=ajeno.id,
        ruc="20123456789",
        razon_social="Empresa externa de prueba",
        tipo_relacion="PROVEEDOR",
    )
    session.add(empresa)
    session.commit()

    auth_prueba.como_admin()
    listado = client.get("/api/v1/empresas")
    assert listado.status_code == 200, listado.text
    assert all(fila["id"] != str(empresa.id) for fila in listado.json())

    respuesta = client.patch(
        f"/api/v1/empresas/{empresa.id}",
        json={"razon_social": "No debe aplicarse"},
    )
    assert respuesta.status_code == 404, respuesta.text

    respuesta = client.post(
        "/api/v1/empresas/eliminar-seleccion",
        json={"empresa_ids": [str(empresa.id)]},
    )
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["eliminadas"] == 0
    session.refresh(empresa)
    assert empresa.deleted_at is None
    assert empresa.razon_social == "Empresa externa de prueba"


def test_administrador_no_accede_a_documento_de_otro_tenant(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    from app.models import Documento, Tenant

    externo = Tenant(nombre="OTRO ESPACIO DOCUMENTAL", codigo="OTRO-DOC", estado="ACTIVO")
    session.add(externo)
    session.flush()
    documento = Documento(
        tenant_id=externo.id,
        sha256="b" * 64,
        nombre_original="externo.pdf",
        mime_type="application/pdf",
        tamano_bytes=10,
        ruta_storage="externo/no-accesible.pdf",
        estado="PENDIENTE",
    )
    session.add(documento)
    session.commit()

    auth_prueba.como_admin()
    for sufijo in ("", "/archivo"):
        respuesta = client.get(f"/api/v1/documentos/{documento.id}{sufijo}")
        assert respuesta.status_code == 404, respuesta.text

    respuesta = client.delete(f"/api/v1/documentos/{documento.id}")
    assert respuesta.status_code == 404, respuesta.text

    session.refresh(documento)
    assert documento.deleted_at is None


def test_limpieza_rechaza_confirmacion_invalida_sin_borrar_datos(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    from app.models import Documento

    auth_prueba.como_admin()
    documento = Documento(
        tenant_id=auth_prueba.contexto.tenant_id,
        creado_por_cuenta_id=auth_prueba.contexto.cuenta_id,
        sha256="c" * 64,
        nombre_original="conservar.pdf",
        mime_type="application/pdf",
        tamano_bytes=1,
        ruta_storage="pruebas/conservar.pdf",
        estado="PENDIENTE",
    )
    session.add(documento)
    session.commit()

    seleccion = {
        "cuenta_ids": [str(auth_prueba.contexto.cuenta_id)],
        "incluir_sin_trazabilidad": False,
        "tipos": ["documentos"],
        "fecha_desde": None,
        "fecha_hasta": None,
    }
    respuesta = client.post(
        "/api/v1/configuracion/mantenimiento/limpiar",
        json={**seleccion, "confirmacion": "CONFIRMACION-INCORRECTA"},
    )
    assert respuesta.status_code == 422, respuesta.text
    session.refresh(documento)
    assert documento.deleted_at is None
    assert session.get(Documento, documento.id) is not None


def test_limpieza_fallo_de_archivo_deja_pendiente_recuperacion(
    client: TestClient, session: Session, auth_prueba: AuthPrueba, settings, monkeypatch
) -> None:
    from pathlib import Path

    from app.models import Documento, EliminacionArchivoPendiente

    auth_prueba.como_admin()
    ruta = settings.storage_dir / "pruebas" / "pendiente.pdf"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(b"archivo ficticio")
    documento = Documento(
        tenant_id=auth_prueba.contexto.tenant_id,
        creado_por_cuenta_id=auth_prueba.contexto.cuenta_id,
        sha256="d" * 64,
        nombre_original="pendiente.pdf",
        mime_type="application/pdf",
        tamano_bytes=16,
        ruta_storage="pruebas/pendiente.pdf",
        estado="PENDIENTE",
    )
    session.add(documento)
    session.commit()
    documento_id = documento.id

    def fallar_borrado(self: Path, *args, **kwargs) -> None:
        raise OSError("fallo simulado del almacenamiento")

    monkeypatch.setattr(Path, "unlink", fallar_borrado)
    respuesta = client.post(
        "/api/v1/configuracion/mantenimiento/limpiar",
        json={
            "cuenta_ids": [str(auth_prueba.contexto.cuenta_id)],
            "incluir_sin_trazabilidad": False,
            "tipos": ["documentos"],
            "fecha_desde": None,
            "fecha_hasta": None,
            "confirmacion": "ELIMINAR-DATOS-OPERATIVOS",
        },
    )
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["eliminados"]["documentos"] == 1
    assert respuesta.json()["archivos_eliminados"] == 0
    assert ruta.exists()
    session.expire_all()
    assert session.get(Documento, documento_id) is None
    pendiente = (
        session.query(EliminacionArchivoPendiente)
        .filter_by(tenant_id=auth_prueba.contexto.tenant_id)
        .one()
    )
    assert pendiente.estado == "PENDIENTE"
    assert pendiente.intentos == 1
    assert pendiente.ultimo_error is not None

    monkeypatch.undo()
    reintento = client.post("/api/v1/configuracion/mantenimiento/reintentar-archivos")
    assert reintento.status_code == 200, reintento.text
    assert reintento.json() == {"procesados": 1, "completados": 1}
    session.refresh(pendiente)
    assert pendiente.estado == "COMPLETADO"
    assert pendiente.intentos == 2
    assert not ruta.exists()
    segundo = client.post("/api/v1/configuracion/mantenimiento/reintentar-archivos")
    assert segundo.json() == {"procesados": 0, "completados": 0}


def test_reintento_archivos_no_procesa_otro_tenant(
    client: TestClient, session: Session, auth_prueba: AuthPrueba, settings
) -> None:
    from app.models import EliminacionArchivoPendiente, Tenant

    externo = Tenant(nombre="TENANT REINTENTO EXTERNO", codigo="REINTENTO-OTRO", estado="ACTIVO")
    session.add(externo)
    session.flush()
    ruta = settings.storage_dir / "externo" / "pendiente.txt"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(b"archivo de otro tenant")
    pendiente = EliminacionArchivoPendiente(
        tenant_id=externo.id, ruta_storage="externo/pendiente.txt"
    )
    session.add(pendiente)
    session.commit()

    auth_prueba.como_admin()
    respuesta = client.post("/api/v1/configuracion/mantenimiento/reintentar-archivos")
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"procesados": 0, "completados": 0}
    session.refresh(pendiente)
    assert pendiente.estado == "PENDIENTE"
    assert pendiente.intentos == 0
    assert ruta.exists()


def test_reintento_protege_ruta_referenciada(
    client: TestClient, session: Session, auth_prueba: AuthPrueba, settings
) -> None:
    from app.models import Documento, EliminacionArchivoPendiente

    auth_prueba.como_admin()
    ruta_storage = "pruebas/original-compartido.pdf"
    ruta = settings.storage_dir / ruta_storage
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(b"contenido original de prueba")
    documento = Documento(
        tenant_id=auth_prueba.contexto.tenant_id,
        creado_por_cuenta_id=auth_prueba.contexto.cuenta_id,
        sha256="f" * 64,
        nombre_original="original-compartido.pdf",
        mime_type="application/pdf",
        tamano_bytes=27,
        ruta_storage=ruta_storage,
        estado="PENDIENTE",
    )
    pendiente = EliminacionArchivoPendiente(
        tenant_id=auth_prueba.contexto.tenant_id,
        ruta_storage=ruta_storage,
    )
    session.add_all([documento, pendiente])
    session.commit()
    respuesta = client.post("/api/v1/configuracion/mantenimiento/reintentar-archivos")
    assert respuesta.status_code == 200
    assert respuesta.json() == {"procesados": 1, "completados": 0}
    session.refresh(pendiente)
    assert pendiente.estado == "BLOQUEADO"
    assert ruta.is_file()


def test_notificaciones_empresas_por_rol(client, auth_prueba):
    permisos = "/api/v1/configuracion/permisos"
    ruta = f"{permisos}/notificaciones"
    usuario = auth_prueba.contexto
    assert client.get(ruta).json() == {"USUARIO": True}
    cambio = {"rol": "USUARIO", "permiso": "AVISO_SSCO_COACTIVA", "habilitado": False}
    assert client.put(permisos, json=cambio).status_code == 403

    auth_prueba.como_admin()
    original = client.get(ruta).json()
    assert set(original) == {
        "ADMINISTRADOR",
        "GERENTE",
        "SECRETARIA",
        "RESPONSABLE",
        "USUARIO",
        "GESTOR",
    }
    assert all(original.values())
    assert client.put(permisos, json=cambio).status_code == 200
    assert client.get(ruta).json() == {**original, "USUARIO": False}

    auth_prueba.contexto = usuario
    assert client.get(ruta).json() == {"USUARIO": False}


def test_desbloqueo_preserva_credenciales_y_requiere_administrador(
    client: TestClient, session: Session, auth_prueba: AuthPrueba
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.models import CuentaAcceso

    auth_prueba.como_admin()
    cuenta = session.get(CuentaAcceso, auth_prueba.contexto.cuenta_id)
    assert cuenta is not None
    cuenta.bloqueado_hasta = datetime.now(UTC) + timedelta(minutes=15)
    cuenta.intentos_fallidos = 5
    original = (cuenta.login, cuenta.password_hash, cuenta.activo, cuenta.cambio_clave_obligatorio)
    session.commit()
    url = f"/api/v1/configuracion/acceso/cuentas/{cuenta.id}/desbloquear"
    auth_prueba.como_gestor(auth_prueba.gestor_id, auth_prueba.usuario_id)
    assert client.post(url).status_code == 403
    auth_prueba.como_admin()
    respuesta = client.post(url)
    assert respuesta.status_code == 200, respuesta.text
    session.refresh(cuenta)
    assert cuenta.intentos_fallidos == 0
    assert cuenta.bloqueado_hasta is None
    assert (
        cuenta.login,
        cuenta.password_hash,
        cuenta.activo,
        cuenta.cambio_clave_obligatorio,
    ) == original


@pytest.mark.parametrize(
    "rol",
    ["SUPERADMIN", "ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
)
def test_cambio_voluntario_de_clave_en_sesion(
    client: TestClient, session: Session, auth_prueba: AuthPrueba, rol: str
) -> None:
    from dataclasses import replace

    from app.models import CuentaAcceso
    from app.security import hash_clave, verificar_clave

    cuenta = session.get(CuentaAcceso, auth_prueba.contexto.cuenta_id)
    assert cuenta is not None
    cuenta.password_hash = hash_clave("ClaveInicial!2026")
    cuenta.cambio_clave_obligatorio = False
    session.commit()
    auth_prueba.contexto = replace(auth_prueba.contexto, rol=rol)
    url = "/api/v1/auth/cambiar-clave"
    nueva = "OtraClave!2026"
    assert (
        client.post(url, json={"clave_actual": "incorrecta", "clave_nueva": nueva}).status_code
        == 400
    )
    respuesta = client.post(url, json={"clave_actual": "ClaveInicial!2026", "clave_nueva": nueva})
    assert respuesta.status_code == 200, respuesta.text
    session.refresh(cuenta)
    assert verificar_clave(nueva, cuenta.password_hash)
