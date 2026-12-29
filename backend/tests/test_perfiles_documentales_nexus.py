"""Aprendizaje real sobre documentos sintéticos distintos; nunca sobre datos de producción."""

import hashlib
import os
from copy import deepcopy
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Auditoria, Base, Documento, MuestraPerfilNexus, PerfilDocumentalNexus, Tenant
from app.services import perfiles_documentales_nexus as nexus
from app.services.aprendizaje_documental import registrar_correccion_y_aprender

RUC = "20999999991"


@pytest.fixture
def db(request):
    # La CI usa la base PostgreSQL desechable del conftest oficial.
    if os.environ.get("FC_TEST_DATABASE_URL", "").startswith("postgresql"):
        session = request.getfixturevalue("session")
        session.add_all([Tenant(nombre="NEXUS A"), Tenant(nombre="NEXUS B")])
        session.commit()
        yield session
        return
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def fk(conn, record):
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([Tenant(nombre="NEXUS A"), Tenant(nombre="NEXUS B")])
        session.commit()
        yield session
    engine.dispose()


def documento(
    db,
    n,
    *,
    tenant="NEXUS A",
    importe="120.75",
    texto=None,
    ruc=RUC,
    tipo="FACT",
    metodo="TEXTO_PDF",
    sufijo="",
):
    tenant_id = db.scalar(select(Tenant.id).where(Tenant.nombre == tenant))
    fecha = f"2026-12-{n % 28 + 1:02}"
    campos = {
        "ruc_emisor": {"valor": ruc, "fuente": metodo},
        "serie": {"valor": "F001", "fuente": metodo},
        "correlativo": {"valor": str(n), "fuente": metodo},
    }
    texto = (
        texto
        if texto is not None
        else (
            f"FACTURA ELECTRONICA\nRUC EMISOR: {ruc}\nF001-{n}\n"
            f"FECHA DE EMISION: {fecha}\nSUBTOTAL: 100.00\n{importe}IMPORTE TOTAL"
        )
    )
    procesamiento = {
        "texto": texto,
        "metodo": metodo,
        "paginas": 1,
        "requiere_ocr": False,
        "clasificacion_sugerida": {"tipo": tipo, "confianza": 0.95},
        "extraccion_estructurada": {"campos": campos, "formato_documental": "PRUEBA"},
    }
    doc = Documento(
        tenant_id=tenant_id,
        estado="PENDIENTE_RELACION",
        tipo_documento=tipo,
        sha256=hashlib.sha256((texto + sufijo).encode()).hexdigest(),
        nombre_original="sintetico.pdf",
        mime_type="application/pdf",
        tamano_bytes=1,
        ruta_storage="prueba/sintetico.pdf",
        datos_extraidos={"procesamiento_documental": deepcopy(procesamiento)},
    )
    db.add(doc)
    db.flush()
    confirmados = {
        "ruc_emisor": ruc,
        "serie": "F001",
        "correlativo": str(n),
        "importe_total": importe.replace(",", ""),
        "fecha_emision": fecha,
    }
    return doc, procesamiento, confirmados


def entrenar(db):
    muestras = []
    for n, importe in enumerate(("120.75", "2,303.00", "781.29"), 1):
        doc, _, c = documento(db, n, importe=importe)
        registrar_correccion_y_aprender(db, doc, "ADMIN01", "ADMINISTRADOR", c)
        db.commit()
        muestras.append(doc)
    return muestras


def test_tres_identidades_y_nuevo_importe_no_memorizado(db):
    for n in (1, 2):
        doc, _, c = documento(db, n, importe=f"{n}.25")
        nexus.aprender(db, doc, "ADMINISTRADOR", c)
        db.commit()
    doc3, p3, c3 = documento(db, 3, importe="8.54")
    assert not nexus.aplicar(db, doc3, p3)
    assert {p.estado for p in db.scalars(select(PerfilDocumentalNexus))} == {"CANDIDATO"}
    nexus.aprender(db, doc3, "ADMINISTRADOR", c3)
    db.commit()
    doc, p, _ = documento(db, 4, importe="9,999.87")
    assert nexus.aplicar(db, doc, p)
    campos = p["extraccion_estructurada"]["campos"]
    assert campos["importe_total"]["valor"] == "9999.87"
    assert campos["fecha_emision"]["valor"] == "2026-12-05"
    assert campos["importe_total"]["requiere_confirmacion"] is True
    assert nexus.requiere_revision(p)
    assert not nexus.aplicar(db, doc, p)  # idempotente
    assert {p.estado for p in db.scalars(select(PerfilDocumentalNexus))} == {"VALIDADO"}
    assert db.scalar(select(func.count()).select_from(MuestraPerfilNexus)) == 6
    assert (
        db.scalar(
            select(func.count())
            .select_from(Auditoria)
            .where(Auditoria.accion == "NEXUS_PERFIL_VALIDADO")
        )
        == 2
    )


def test_aislamiento_y_no_sobrescribir(db):
    entrenar(db)
    otro, p, _ = documento(db, 4, tenant="NEXUS B")
    assert not nexus.aplicar(db, otro, p)
    doc, p, _ = documento(db, 4, ruc="20999999992")
    assert not nexus.aplicar(db, doc, p)
    doc, p, _ = documento(db, 5)
    original = {"valor": "0.00", "confianza": 1.0, "fuente": "TEXTO_PDF"}
    p["extraccion_estructurada"]["campos"]["importe_total"] = original
    nexus.aplicar(db, doc, p)
    assert p["extraccion_estructurada"]["campos"]["importe_total"] == original


def test_confirmacion_gestor_y_duplicados_no_validan(db):
    doc, p, c = documento(db, 1)
    nexus.aprender(db, doc, "GESTOR", c)
    assert not list(db.scalars(select(PerfilDocumentalNexus)))
    nexus.aprender(db, doc, "ADMINISTRADOR", c)
    nexus.aprender(db, doc, "ADMINISTRADOR", c)
    mismo, _, c2 = documento(db, 1, sufijo="copia")
    c2["correlativo"] = "000001"
    nexus.aprender(db, mismo, "ADMINISTRADOR", c2)
    assert db.scalar(select(func.count()).select_from(MuestraPerfilNexus)) == 2
    assert not nexus.aplicar(db, doc, p)


def test_discrepancia_bloquea_y_revoca_sugerencia_persistida(db):
    entrenar(db)
    doc, p, c = documento(db, 4)
    assert nexus.aplicar(db, doc, p)
    # Corrección humana de una sugerencia errónea.
    doc.datos_extraidos = {"procesamiento_documental": deepcopy(p)}
    c["importe_total"] = "121.99"
    nexus.aprender(db, doc, "ADMINISTRADOR", c)
    db.commit()
    assert nexus.aplicar(db, doc, p)
    assert "importe_total" not in p["extraccion_estructurada"]["campos"]
    assert (
        db.scalar(
            select(PerfilDocumentalNexus.estado).where(
                PerfilDocumentalNexus.campo == "importe_total"
            )
        )
        == "BLOQUEADO"
    )
    doc2, p2, _ = documento(db, 5)
    nexus.aplicar(db, doc2, p2)
    assert "importe_total" not in p2["extraccion_estructurada"]["campos"]


def test_misd_excluye_muestras_retiradas(db):
    muestras = entrenar(db)
    doc, p, _ = documento(db, 4)
    assert nexus.aplicar(db, doc, p)
    muestras[0].deleted_at = datetime.now(UTC)
    db.commit()
    assert nexus.aplicar(db, doc, p)  # revoca ambas sugerencias guardadas
    assert not nexus.requiere_revision(p)
    assert "importe_total" not in p["extraccion_estructurada"]["campos"]


@pytest.mark.parametrize(
    "alteracion",
    [
        "repetida",
        "boleta",
        "multipagina",
        "ocr_pendiente",
        "conflicto",
        "subtotal",
        "negativo",
        "coma_mal",
    ],
)
def test_rechaza_casos_ambiguos(db, alteracion):
    entrenar(db)
    doc, p, _ = documento(db, 4)
    texto = p["texto"]
    if alteracion == "repetida":
        p["texto"] += "\n99.00IMPORTE TOTAL"
    elif alteracion == "boleta":
        p["texto"] += "\nBOLETA DE VENTA"
    elif alteracion == "multipagina":
        p["paginas"] = 2
    elif alteracion == "ocr_pendiente":
        p["requiere_ocr"] = True
    elif alteracion == "conflicto":
        p["extraccion_estructurada"]["alertas"] = ["TIPO_COMPROBANTE_CONFLICTIVO"]
    elif alteracion == "subtotal":
        p["texto"] = texto.replace("IMPORTE TOTAL", "SUBTOTAL")
    elif alteracion == "negativo":
        p["texto"] = texto.replace("120.75", "-120.75")
    else:
        p["texto"] = texto.replace("120.75", "12,0.75")
    nexus.aplicar(db, doc, p)
    assert "importe_total" not in p["extraccion_estructurada"]["campos"]


def test_fk_impide_muestra_de_otro_tenant(db):
    muestras = entrenar(db)
    otro, _, _ = documento(db, 4, tenant="NEXUS B")
    perfil = db.scalar(select(PerfilDocumentalNexus))
    db.add(
        MuestraPerfilNexus(
            tenant_id=otro.tenant_id,
            perfil_id=perfil.id,
            documento_id=muestras[0].id,
            sha256="a" * 64,
            hash_identidad="b" * 64,
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_ocr_plano_estructurado_como_candidato(db):
    for n in range(1, 5):
        importe = f"{n}00.00"
        texto = (
            f"FACTURA ELECTRONICA RUC EMISOR: {RUC} F001-{n} IMPORTE TOTAL: {importe} MONEDA: PEN"
        )
        doc, p, c = documento(db, n, importe=importe, texto=texto, metodo="OCR_IMAGEN")
        if n <= 3:
            nexus.aprender(db, doc, "ADMINISTRADOR", c)
            db.commit()
        else:
            assert nexus.aplicar(db, doc, p)
            assert p["extraccion_estructurada"]["campos"]["importe_total"]["valor"] == "400.00"


def test_no_aprende_identidad_fiscal_alterada(db):
    doc, _, c = documento(db, 1)
    c["correlativo"] = "99999"
    nexus.aprender(db, doc, "ADMINISTRADOR", c)
    assert not list(db.scalars(select(PerfilDocumentalNexus)))


def test_identidad_corregida_invalida_perfiles_preexistentes(db):
    muestras = entrenar(db)
    nexus.aprender(db, muestras[0], "ADMINISTRADOR", {"ruc_emisor": "20999999992"})
    db.commit()
    assert {p.estado for p in db.scalars(select(PerfilDocumentalNexus))} == {"BLOQUEADO"}


def test_guardia_fiscal_independiente_del_umbral(db):
    from datetime import date

    from app.core.config import Settings
    from app.models import Expediente
    from app.services.automatizacion_documental import aplicar_automaticamente

    entrenar(db)
    doc, p, _ = documento(db, 4)
    assert nexus.aplicar(db, doc, p)
    p["extraccion_estructurada"]["campos"].update(
        {
            "ruc_receptor": {"valor": "20999999992", "confianza": 1.0},
            "moneda": {"valor": "PEN", "confianza": 1.0},
        }
    )
    for dato in p["extraccion_estructurada"]["campos"].values():
        dato.setdefault("confianza", 1.0)
    # Hasta un umbral configurado inferior a la confianza de NEXUS no puede
    # materializar una factura que contiene un campo aprendido.
    settings = Settings(confianza_minima_expediente=0.5)
    r = aplicar_automaticamente(db, settings, date(2026, 12, 28), doc, p)
    assert r.estado == "REVISION_REQUERIDA"
    assert "NEXUS: campos aprendidos requieren confirmación humana" in r.motivos
    assert doc.expediente_id is None
    assert db.scalar(select(func.count()).select_from(Expediente)) == 0


def test_migracion_0055_reversible_sin_tocar_tenants():
    import importlib.util
    import uuid
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect

    archivo = (
        Path(__file__).resolve().parents[1]
        / "alembic/versions/20261228_0055_perfiles_documentales_nexus.py"
    )
    spec = importlib.util.spec_from_file_location("revision_0055", archivo)
    assert spec is not None and spec.loader is not None
    migracion = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migracion)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        Tenant.__table__.create(conn)
        tenant_id = uuid.uuid4()
        conn.execute(Tenant.__table__.insert().values(id=tenant_id, nombre="conservar"))
        with Operations.context(MigrationContext.configure(conn)):
            migracion.upgrade()
            assert {"perfiles_documentales_nexus", "muestras_perfil_nexus"}.issubset(
                inspect(conn).get_table_names()
            )
            migracion.downgrade()
        assert inspect(conn).get_table_names() == ["tenants"]
        assert conn.scalar(select(Tenant.nombre)) == "conservar"
    engine.dispose()


def test_extractor_real_aprende_posicion_invertida(db):
    from app.services.procesamiento_documental import ResultadoProcesamiento, sugerir_tipo

    for n, total in enumerate(("123.45", "567.89", "987.65", "4,321.09"), 1):
        texto = (
            f"FACTURA ELECTRONICA\nRUC EMISOR: {RUC}\nF001-{n:08}\n"
            "RUC RECEPTOR: 20999999992\nFECHA DE EMISION: 12/12/2026\n"
            f"MONEDA: PEN\n{total}IMPORTE TOTAL"
        )
        doc, _, c = documento(db, n, importe=total, texto=texto)
        p = ResultadoProcesamiento(
            texto, "TEXTO_PDF", "prueba", 1, 1.0, sugerencia=sugerir_tipo(texto)
        ).a_dict()
        campos = p["extraccion_estructurada"]["campos"]
        assert "importe_total" not in campos
        fecha_nativa = deepcopy(campos["fecha_emision"])
        doc.datos_extraidos = {"procesamiento_documental": deepcopy(p)}
        c["fecha_emision"] = "2026-12-12"
        if n <= 3:
            registrar_correccion_y_aprender(db, doc, "ADMIN01", "ADMINISTRADOR", c)
            db.commit()
        else:
            assert nexus.aplicar(db, doc, p)
            assert campos["importe_total"]["valor"] == "4321.09"
            assert campos["fecha_emision"] == fecha_nativa
            assert nexus.requiere_revision(p)
