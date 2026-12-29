import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Documento, Empresa, Expediente, PermisoConfigurado, Tenant
from tests.conftest import AuthPrueba

RUTA = "/api/v1/registros/sunat/requerimiento"
RUC = "20000000009"
EMISOR = "20000000001"
FILA = f"202511 6 {EMISOR} PROVEEDOR 1 Factura F001 0001 01/11/2025 100.00 18.00 118.00"
CABECERA = [
    f"RUC del contribuyente: {RUC}",
    "Se requiere presentar facturas y vouchers del Anexo 01.2.",
    "Se requiere presentar contratos y ordenes de compra.",
    "No debera presentar:",
    "- Guia de remision remitente",
    "ANEXO 01.2 - DETALLE DE COMPROBANTES",
    FILA,
]


def pdf(*paginas: list[str]) -> bytes:
    """PDF real sintético con texto nativo, no se sustituye el lector."""
    escritor = PdfWriter()
    for lineas in paginas:
        pagina = escritor.add_blank_page(width=800, height=900)
        pagina[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Type"): NameObject("/Font"),
                                NameObject("/Subtype"): NameObject("/Type1"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                            }
                        )
                    }
                )
            }
        )
        operadores = ["BT /F1 10 Tf 20 850 Td"]
        for linea in lineas:
            segura = linea.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            operadores.append(f"({segura}) Tj 0 -16 Td")
        operadores.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(operadores).encode("ascii"))
        pagina.replace_contents(ContentStream(stream, escritor))
    salida = BytesIO()
    escritor.write(salida)
    return salida.getvalue()


def consultar(client: TestClient, contenido: bytes, **datos: str) -> Response:
    return client.post(
        RUTA,
        files={"archivo": ("sintetico.pdf", contenido, "application/pdf")},
        data=datos,
    )


def confirmar(
    client: TestClient, contenido: bytes, respuesta: dict[str, Any], tipos: set[str]
) -> Response:
    ids = [
        s["id"]
        for s in respuesta["solicitudes"]
        if s["tipo"] in tipos and not s["requiere_revision"]
    ]
    return consultar(
        client,
        contenido,
        confirmados=",".join(ids),
        huella_confirmada=respuesta["huella_pdf"],
    )


def empresa(session: Session, tenant_id: uuid.UUID, ruc: str) -> Empresa:
    dato = Empresa(tenant_id=tenant_id, ruc=ruc, razon_social=f"PRUEBA {ruc}")
    session.add(dato)
    session.flush()
    return dato


def expediente(
    session: Session,
    tenant_id: uuid.UUID,
    emisor: Empresa,
    receptor: Empresa,
    *,
    gerente: uuid.UUID | None = None,
    numero: str = "1",
    fecha: date | None = None,
) -> Expediente:
    dato = Expediente(
        tenant_id=tenant_id,
        emisor_id=emisor.id,
        receptor_id=receptor.id,
        tipo_comprobante="FACT",
        serie="F001",
        correlativo=numero,
        fecha_emision=fecha or date(2025, 11, 1),
        moneda="PEN",
        importe_total=Decimal("118"),
        gerente_id=gerente,
    )
    session.add(dato)
    session.flush()
    return dato


def documento(
    session: Session,
    tenant_id: uuid.UUID,
    exp: Expediente,
    nombre: str,
    tipo: str = "FACT",
    *,
    eliminado: bool = False,
    estado: str = "RELACIONADO",
) -> Documento:
    dato = Documento(
        tenant_id=tenant_id,
        expediente_id=exp.id,
        tipo_documento=tipo,
        estado=estado,
        sha256=uuid.uuid4().hex * 2,
        nombre_original=nombre,
        mime_type="application/pdf",
        tamano_bytes=12,
        ruta_storage=f"test/{uuid.uuid4()}",
        deleted_at=datetime.now(UTC) if eliminado else None,
    )
    session.add(dato)
    session.flush()
    return dato


def test_lectura_real_y_contraste_solo_documentos_elegidos(
    client: TestClient,
    session: Session,
    auth_prueba: AuthPrueba,
) -> None:
    auth_prueba.como_admin()
    tenant_id = auth_prueba.contexto.tenant_id
    emisor = empresa(session, tenant_id, EMISOR)
    receptor = empresa(session, tenant_id, RUC)
    otro_receptor = empresa(session, tenant_id, "20000000008")
    exp = expediente(session, tenant_id, emisor, receptor)
    factura = documento(session, tenant_id, exp, "factura.pdf")
    voucher = documento(session, tenant_id, exp, "voucher.pdf", "VCHR")
    documento(session, tenant_id, exp, "guia.pdf", "GRR")
    documento(session, tenant_id, exp, "eliminado.pdf", eliminado=True)
    documento(session, tenant_id, exp, "pendiente.pdf", estado="PENDIENTE_RELACION")
    otro = expediente(session, tenant_id, emisor, otro_receptor)
    documento(session, tenant_id, otro, "cliente-ajeno.pdf")
    otro_tenant = Tenant(nombre="Otra empresa sintetica")
    session.add(otro_tenant)
    session.flush()
    otro_emisor = empresa(session, otro_tenant.id, EMISOR)
    otro_sujeto = empresa(session, otro_tenant.id, RUC)
    exp_ajeno = expediente(session, otro_tenant.id, otro_emisor, otro_sujeto)
    documento(session, otro_tenant.id, exp_ajeno, "tenant-ajeno.pdf")
    documento(session, otro_tenant.id, exp, "vinculo-inconsistente.pdf")
    session.commit()
    antes = session.scalar(select(func.count(Documento.id)))
    contenido = pdf(CABECERA[:5], CABECERA[5:])
    primera = consultar(client, contenido)
    assert primera.status_code == 200, primera.text
    lectura = primera.json()
    assert lectura["ruc_detectado"] == RUC
    assert lectura["referencias_detectadas"] == 1
    assert lectura["resultados"][0]["estado"] == "PENDIENTE_CONFIRMACION"
    assert lectura["resultados"][0]["documentos"] == []
    assert lectura["resumen_observaciones"]["total_observado"] == "118.00"
    assert any(s["tipo"] is None and "contratos" in s["texto"] for s in lectura["solicitudes"])
    assert any(s["tipo"] == "GRR" and s["requiere_revision"] for s in lectura["solicitudes"])
    solo_factura = confirmar(client, contenido, lectura, {"FACT"})
    assert solo_factura.status_code == 200, solo_factura.text
    grupos = solo_factura.json()["resultados"][0]["documentos"]
    assert len(grupos) == 1
    assert grupos[0]["archivos"] == [{"id": str(factura.id), "nombre": "factura.pdf"}]
    ambos = confirmar(client, contenido, lectura, {"FACT", "VCHR"}).json()
    assert ambos["resultados"][0]["expediente_id"] == str(exp.id)
    assert {a["id"] for g in ambos["resultados"][0]["documentos"] for a in g["archivos"]} == {
        str(factura.id),
        str(voucher.id),
    }
    assert session.scalar(select(func.count(Documento.id))) == antes


def test_gerencia_fecha_y_expediente_pendiente(client, session, auth_prueba):
    auth_prueba.como_gerente()
    tenant = auth_prueba.contexto.tenant_id
    emisor, receptor = empresa(session, tenant, EMISOR), empresa(session, tenant, RUC)
    propio = expediente(session, tenant, emisor, receptor, gerente=auth_prueba.contexto.miembro_id)
    documento(session, tenant, propio, "propia.pdf")
    ajeno = expediente(session, tenant, emisor, receptor, numero="2")
    documento(session, tenant, ajeno, "gerencia-ajena.pdf")
    pendiente = expediente(
        session,
        tenant,
        emisor,
        receptor,
        numero="3",
        gerente=auth_prueba.contexto.miembro_id,
    )
    pendiente.pendiente_aprobacion = True
    documento(session, tenant, pendiente, "pendiente.pdf")
    session.commit()
    contenido = pdf(
        CABECERA[:2],
        CABECERA[5:]
        + [
            FILA.replace("F001 0001", "F001 2"),
            FILA.replace("F001 0001", "F001 3"),
            FILA.replace("01/11/2025", "02/11/2025"),
        ],
    )
    lectura = consultar(client, contenido).json()
    respuesta = confirmar(client, contenido, lectura, {"FACT", "VCHR"})
    assert respuesta.status_code == 200, respuesta.text
    filas = respuesta.json()["resultados"]
    assert [f["estado"] for f in filas] == [
        "LOCALIZADO_PARA_REVISION",
        "NO_LOCALIZADO_EN_AMBITO",
        "EXPEDIENTE_PENDIENTE_APROBACION",
        "NO_LOCALIZADO_EN_AMBITO",
    ]
    assert filas[0]["documentos"][1]["estado"] == "SIN_ARCHIVOS_DEL_TIPO"
    assert all(not f["documentos"] for f in filas[1:])


def test_confirmacion_pdf_y_solicitudes_invalidas(client, auth_prueba):
    auth_prueba.como_admin()
    contenido = pdf(CABECERA)
    lectura = consultar(client, contenido).json()
    valido = next(s["id"] for s in lectura["solicitudes"] if s["tipo"] == "FACT")
    manual = next(s["id"] for s in lectura["solicitudes"] if s["requiere_revision"])
    assert consultar(client, contenido, confirmados=valido).status_code == 422
    assert (
        consultar(
            client,
            contenido,
            confirmados=manual,
            huella_confirmada=lectura["huella_pdf"],
        ).status_code
        == 422
    )
    assert (
        consultar(
            client,
            pdf(CABECERA + ["Otro texto"]),
            confirmados=valido,
            huella_confirmada=lectura["huella_pdf"],
        ).status_code
        == 422
    )
    assert consultar(client, b"no es un PDF").status_code == 422


@pytest.mark.parametrize("rol", ["USUARIO", "GESTOR", "RESPONSABLE", "SUPERADMIN"])
def test_roles_no_autorizados(client, auth_prueba, rol):
    auth_prueba.contexto = replace(auth_prueba.contexto, rol=rol)
    assert consultar(client, pdf(CABECERA)).status_code == 403


def test_secretaria_respeta_configuracion(client, session, auth_prueba):
    auth_prueba.contexto = replace(auth_prueba.contexto, rol="SECRETARIA")
    permiso = PermisoConfigurado(
        tenant_id=auth_prueba.contexto.tenant_id,
        rol="SECRETARIA",
        permiso="SECRETARIA_MENU_DOCUMENTOS",
        habilitado=False,
    )
    session.add(permiso)
    session.commit()
    contenido = pdf(CABECERA)
    lectura = consultar(client, contenido)
    assert lectura.status_code == 200
    assert confirmar(client, contenido, lectura.json(), {"FACT"}).status_code == 403
    permiso.permiso = "SECRETARIA_MENU_REGISTROS"
    session.commit()
    assert consultar(client, contenido).status_code == 403


def test_ruc_ambiguo_no_cruza_y_pdf_sin_texto(client, auth_prueba):
    auth_prueba.como_admin()
    contenido = pdf(CABECERA, ["RUC del contribuyente: 20000000008"], [])
    lectura = consultar(client, contenido).json()
    assert lectura["ruc_detectado"] is None
    assert lectura["paginas_sin_texto"] == [3]
    respuesta = confirmar(client, contenido, lectura, {"FACT"}).json()
    assert respuesta["ruc_contrastado"] is None
    assert respuesta["resultados"][0]["documentos"] == []
    assert any("ambiguo" in a for a in respuesta["advertencias"])


def test_no_confunde_mencion_y_solicitud_condicional(client, auth_prueba):
    auth_prueba.como_admin()
    contenido = pdf(
        [
            f"RUC del contribuyente: {RUC}",
            "Las facturas fueron observadas.",
            "Si corresponde, presentar:",
            "- Facturas",
            "- Vouchers",
            "ANEXO 01.2 - DETALLE DE COMPROBANTES",
            FILA,
            FILA.replace("F001 0001", "F001 0000"),
            "202511 6 20000000001 FILA INCOMPLETA",
            "ANEXO 01.3",
            FILA.replace("F001 0001", "F001 500"),
        ]
    )
    lectura = consultar(client, contenido).json()
    assert lectura["referencias_detectadas"] == 1
    assert lectura["filas_no_identificadas"] == 2
    assert all(s["requiere_revision"] for s in lectura["solicitudes"])
    assert not any("observadas" in s["texto"] for s in lectura["solicitudes"])


ANEXO02 = [
    "ANEXO 02",
    "Detalle de la documentacion y/o informacion a exhibir y/o proporcionar",
    "Se solicita la documentacion de los diez (10) comprobantes de mayor precio de venta",
    "correspondientes a cada uno de los proveedores detallados en el ANEXO 01.2:",
    "01 Proporcionar Un cuadro con el detalle de los comprobantes seleccionados.",
    "02 Exhibir En caso de tratarse de comprobantes de pago fisicos o guias de remision fisicas",
    "(remitente y transportista), exhibir los comprobantes de pago seleccionados,",
    "guias de remision y contratos, de corresponder.",
    "03 Exhibir Vouchers de los depositos en cuenta con los cuales se cancelaron",
    "los comprobantes seleccionados, de corresponder.",
    "04 Proporcionar Copias de medios de pagos con los cuales se cancelaron los",
    "comprobantes (cheques, constancias de transferencia, etc.), de corresponder.",
    "05 Proporcionar El archivo en formato PDF de los estados de cuenta bancarios.",
    "06 Exhibir Libros y registros.",
    "07 Exhibir Registro de Compras.",
    "__________",
    "3 En los casos de no corresponder indicar por escrito esta situacion.",
]


def fila_corta(numero: int, valor: int, fecha: str = "11/30/25", emisor: str = EMISOR) -> str:
    return (
        f"202511 6 {emisor} PROVEEDOR 1 Factura F001 {numero:04} "
        f"{fecha} {valor:.2f} {valor * 0.18:.2f} {valor * 1.18:.2f}"
    )


def esquela_tabular(filas: list[str]) -> bytes:
    return pdf(
        ["ESQUELA DE CITACION", f"RUC : {RUC}", "Se solicita revisar el anexo correspondiente."],
        ANEXO02,
        [*filas, "ANEXO 01.2 - DETALLE DE COMPROBANTES", f"RUC : {RUC}"],
        ["ANEXO 01.3 - OTROS DATOS"],
    )


def test_esquela_tabular_contraste_condicional(client, session, auth_prueba):
    auth_prueba.como_admin()
    tenant = auth_prueba.contexto.tenant_id
    emisor, receptor = empresa(session, tenant, EMISOR), empresa(session, tenant, RUC)
    exp = expediente(session, tenant, emisor, receptor, fecha=date(2025, 11, 30))
    factura = documento(session, tenant, exp, "factura.pdf")
    voucher = documento(session, tenant, exp, "voucher.pdf", "VCHR")
    session.commit()
    contenido = esquela_tabular([fila_corta(i, i * 100) for i in range(1, 9)])
    respuesta = consultar(client, contenido)
    assert respuesta.status_code == 200, respuesta.text
    lectura = respuesta.json()
    assert lectura["ruc_detectado"] == RUC
    assert lectura["referencias_detectadas"] == lectura["referencias_en_alcance"] == 8
    assert lectura["top10_por_proveedor"] and not lectura["contraste_bloqueado"]
    assert {s["item_anexo"] for s in lectura["solicitudes"]} == {
        "01",
        "02",
        "03",
        "04",
        "05",
        "06",
        "07",
    }
    assert all(r["fecha_emision"] == "2025-11-30" for r in lectura["resultados"])
    assert all(not r["documentos"] for r in lectura["resultados"])
    segunda = confirmar(client, contenido, lectura, {"VCHR"})
    assert segunda.status_code == 200, segunda.text
    grupos = segunda.json()["resultados"][0]["documentos"]
    assert len(grupos) == 2
    assert {a["id"] for g in grupos for a in g["archivos"]} == {str(voucher.id)}
    assert all(a["id"] != str(factura.id) for g in grupos for a in g["archivos"])


def test_top10_por_proveedor_y_empate(client, auth_prueba):
    auth_prueba.como_admin()
    filas = [fila_corta(i, i * 100) for i in range(1, 13)]
    filas += [fila_corta(i, i * 100, emisor="20000000002") for i in range(1, 3)]
    lectura = consultar(client, esquela_tabular(filas)).json()
    assert lectura["referencias_detectadas"] == 14
    assert lectura["referencias_en_alcance"] == 12
    assert {
        r["correlativo"] for r in lectura["resultados"] if r["estado"] == "FUERA_ALCANCE_TOP10"
    } == {"1", "2"}
    filas[1] = fila_corta(2, 300)
    contenido = esquela_tabular(filas)
    lectura = consultar(client, contenido).json()
    assert lectura["contraste_bloqueado"]
    assert lectura["referencias_en_alcance"] == 0
    assert all(r["estado"] == "ALCANCE_REQUIERE_REVISION" for r in lectura["resultados"])
    confirmacion = confirmar(client, contenido, lectura, {"VCHR"})
    assert confirmacion.status_code == 200
    assert confirmacion.json()["ruc_contrastado"] is None


def test_fecha_ambigua_no_se_adivina(client, auth_prueba):
    auth_prueba.como_admin()
    lectura = consultar(client, esquela_tabular([fila_corta(1, 100, "02/03/25")])).json()
    assert lectura["referencias_detectadas"] == 0
    assert lectura["filas_no_identificadas"] == 1
    assert lectura["contraste_bloqueado"]
