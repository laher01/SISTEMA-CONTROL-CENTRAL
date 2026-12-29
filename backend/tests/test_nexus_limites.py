import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Auditoria, Tenant
from app.schemas import NexusMensajeHistorial
from app.services import nexus, nexus_limites
from app.services.nexus_context import ContextoNexus
from scripts.piloto_nexus import ejecutar, simular


@pytest.fixture
def externo(settings, monkeypatch):
    monkeypatch.setattr(settings, "nexus_llm_url", "https://llm.example.test/v1/chat/completions")
    monkeypatch.setattr(settings, "nexus_llm_permitir_texto", True)
    monkeypatch.setattr(settings, "nexus_llm_max_intentos_tenant_dia", 2)
    monkeypatch.setattr(settings, "nexus_llm_max_intentos_dia", 3)
    return settings


def hablar(client, texto="Ayúdame con una idea general de productividad"):
    respuesta = client.post(
        "/api/v1/nexus/chat", json={"mensaje": texto, "permitir_ia_externa": True}
    )
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def test_limite_tenant_cuenta_fallos_y_conserva_local(client, session, externo, monkeypatch):
    llamadas = []

    def proveedor(*args, **kwargs):
        llamadas.append(kwargs["payload"])
        if len(llamadas) == 1:
            raise TimeoutError()
        return {"answer": "Respuesta sintética", "usage": {"prompt_tokens": 50, "total_tokens": 60}}

    monkeypatch.setattr(nexus, "_http_json", proveedor)
    assert not hablar(client)["llm_usado"]
    assert hablar(client)["datos"]["uso_llm"] == {"prompt_tokens": 50, "total_tokens": 60}
    assert hablar(client)["accion"] == "LIMITE_MOTOR_EXTERNO"
    assert hablar(client, "Hola")["accion"] == "SALUDO"
    assert len(llamadas) == 2
    reservas = list(
        session.scalars(select(Auditoria).where(Auditoria.accion == nexus_limites.ACCION))
    )
    assert len(reservas) == 2
    assert all(
        set(reserva.datos or {}) == {"bytes_entrada", "max_tokens_salida"} for reserva in reservas
    )


def test_limite_tenant_global_y_reinicio_utc(session, externo, auth_prueba):
    otro = Tenant(nombre="Tenant sintético distinto")
    session.add(otro)
    session.commit()
    auth = auth_prueba.contexto
    auth_otro = replace(auth, tenant_id=otro.id)
    assert nexus_limites.reservar_intento(session, externo, auth, 800, 100)
    assert nexus_limites.reservar_intento(session, externo, auth, 800, 100)
    session.commit()
    assert not nexus_limites.reservar_intento(session, externo, auth, 800, 100)
    assert nexus_limites.reservar_intento(session, externo, auth_otro, 800, 100)
    session.commit()
    assert not nexus_limites.reservar_intento(session, externo, auth_otro, 800, 100)
    for registro in session.scalars(
        select(Auditoria).where(Auditoria.accion == nexus_limites.ACCION)
    ):
        registro.created_at = datetime.now(UTC) - timedelta(days=1)
    session.commit()
    assert nexus_limites.reservar_intento(session, externo, auth, 800, 100)


def test_cuota_cero_no_sale(client, externo, monkeypatch):
    monkeypatch.setattr(externo, "nexus_llm_max_intentos_dia", 0)
    monkeypatch.setattr(nexus, "_http_json", lambda *a, **kw: pytest.fail("Tráfico externo"))
    assert not client.get("/api/v1/nexus/estado").json()["motor_conversacional"]
    assert not hablar(client)["llm_usado"]


def test_exceso_entrada_no_reserva_ni_contacta(client, session, externo, monkeypatch):
    monkeypatch.setattr(externo, "nexus_llm_max_input_bytes", 100)
    monkeypatch.setattr(nexus, "_http_json", lambda *a, **kw: pytest.fail("Tráfico externo"))
    assert hablar(client)["accion"] == "LIMITE_MOTOR_EXTERNO"
    assert not session.scalar(
        select(func.count(Auditoria.id)).where(Auditoria.accion == nexus_limites.ACCION)
    )


def test_historial_antiguo_se_recorta_sin_alterar_consulta(externo, monkeypatch):
    monkeypatch.setattr(externo, "nexus_llm_max_input_bytes", 1800)
    historial = [
        NexusMensajeHistorial(autor="usuario", texto="a" * 1800),
        NexusMensajeHistorial(autor="nexus", texto="b" * 1800),
    ]
    reservados = []

    def autorizar(entrada, salida):
        reservados.append((entrada, salida))
        return True

    def proveedor(*args, **kwargs):
        payload = kwargs["payload"]
        assert len(json.dumps(payload).encode("utf-8")) <= 1800
        assert payload["messages"][-1]["content"] == "Consulta final."
        assert payload["messages"][0]["role"] == "system"
        return {"answer": "Respuesta", "usage": {"total_tokens": "secreto", "prompt_tokens": 60}}

    salida = nexus._responder_llm(
        externo,
        ContextoNexus(seccion="PILOTO", ruta="/", actor={}, filtros={}),
        "Consulta final.",
        historial,
        {},
        autorizar=autorizar,
        transporte=proveedor,
    )
    assert salida.datos["uso_llm"] == {"prompt_tokens": 60}
    assert reservados[0][0] <= 1800


def test_competencia_postgresql_reserva_independiente(engine, externo, auth_prueba):
    if engine.dialect.name != "postgresql":
        pytest.skip("Exclusión concurrente y reserva duradera se verifican con PostgreSQL en CI")
    auth = auth_prueba.contexto

    def intentar():
        with Session(engine) as session:
            # Simula caída de la petición posterior a reservar.
            autorizado = nexus_limites.reservar_intento(session, externo, auth, 700, 100)
            session.rollback()
            return autorizado

    with ThreadPoolExecutor(max_workers=4) as pool:
        resultados = list(pool.map(lambda _: intentar(), range(5)))
    assert resultados.count(True) == 2
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count(Auditoria.id)).where(Auditoria.accion == nexus_limites.ACCION)
            )
            == 2
        )


def test_piloto_sintetico_sin_base_de_datos(externo):
    resultados = ejecutar(externo, simular)
    assert len(resultados) == 3
    assert all(r["correcto"] for r in resultados)
    assert resultados[-1]["accion"] == "PROPONER_REVISION"
