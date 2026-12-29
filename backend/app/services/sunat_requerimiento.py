"""Interpretación conservadora de requerimientos; no determina cumplimiento tributario."""

import hashlib
import re
import unicodedata
import uuid
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session, aliased

from app.enums import EstadoDocumento, RolMiembro, TipoComprobante, TipoDocumento
from app.models import Documento, Empresa, Expediente
from app.security import ContextoAcceso
from app.services.ambito_gerencia import alcance_expedientes_gerente
from app.services.sunat_observaciones import leer_paginas_sunat, resumir_paginas_sunat

# Esta lista clasifica únicamente menciones documentales explícitas, no reglas de SUNAT.
_TIPOS = (
    (TipoDocumento.FACT, r"\bfacturas?\b"),
    (TipoDocumento.RHE, r"\brecibos? por honorarios\b"),
    (TipoDocumento.GRR, r"\bguias? de remision(?: electronica[s]?)? (?:del )?remitente\b"),
    (TipoDocumento.GRT, r"\bguias? de remision(?: electronica[s]?)? (?:del )?transportista\b"),
    (TipoDocumento.VCHR, r"\b(?:vouchers?|constancias? de transferencia bancaria)\b"),
    (TipoDocumento.OC, r"\borden(?:es)? de compra\b"),
    (TipoDocumento.COT, r"\bcotizaciones?\b"),
    (TipoDocumento.RET, r"\bcomprobantes? de retencion\b"),
)
_SOLICITUD = re.compile(
    r"\b(?:se requiere|se solicita|debera[n]?|presente[n]?|exhiba[n]?|adjunte[n]?|"
    r"proporcione[n]?|remita[n]?|entregue[n]?|presentar|exhibir|adjuntar|"
    r"proporcionar|remitir|entregar)\b"
)
_CONDICIONAL = re.compile(
    r"\b(?:no|excepto|salvo|si|cuando|segun corresponda|de ser el caso|"
    r"de corresponder|o|alternativamente|en caso de)\b"
)
_OTROS_DOCUMENTOS = re.compile(
    r"\b(?:contratos?|libros?|registros? contables?|estados? de cuenta|boletas?|"
    r"tickets?|comprobantes? de pago|medios? de pago|documentacion sustentatoria)\b"
)
_ANEXO = re.compile(r"^\s*anexo\s+(\d{1,2}(?:\.\d{1,2})?)\b")
_ITEM = re.compile(r"^(\d{2})\s+(proporcionar|exhibir|presentar|adjuntar|entregar)\b", re.I)
_RUC_ETIQUETA = re.compile(r"\bruc\s*:\s*(\d{11})\b")
_MONTO = r"-?(?:\d+|\d{1,3}(?:,\d{3})+)\.\d{2}"
_CANDIDATO = re.compile(r"^20\d{4}\s+6\s+\d{11}\b")
# Solo se reconoce el formato ya ensayado del Anexo 01.2 del PR #479.
_FACTURA = re.compile(
    r"^(20\d{2}(?:0[1-9]|1[0-2]))\s+6\s+(\d{11})\s+.+?\s+"
    r"0?1\s+Factura\s+([A-Z0-9]{4})\s+(\d{1,16})\s+"
    r"(\d{1,2}/\d{1,2}/(?:20\d{2}|\d{2}))\s+"
    rf"({_MONTO})\s+{_MONTO}\s+({_MONTO})$",
    re.IGNORECASE,
)
_RUC_CONTRIBUYENTE = re.compile(r"\bruc\s+(?:del\s+)?contribuyente\s*[:\-]?\s*(\d{11})\b")
_MAX_SOLICITUDES = 100
_MAX_REFERENCIAS = 250


@dataclass(frozen=True)
class Solicitud:
    id: str
    pagina: int
    texto: str
    tipo: str | None
    requiere_revision: bool
    motivo: str
    # El operador debe confirmar la aplicación a las facturas del Anexo 01.2.
    menciona_anexo: bool
    item_anexo: str | None = None


@dataclass(frozen=True)
class Referencia:
    pagina: int
    periodo: str
    emisor_ruc: str
    serie: str
    correlativo: str
    fecha_emision: date
    base: Decimal
    total: Decimal


def _normalizar(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c)
    )


def _items_anexo02(paginas: list[str]) -> tuple[list[Solicitud], bool, set[int]]:
    """Reconstruye filas numeradas del Anexo 02, sin confundir menciones con solicitudes."""
    resultados: list[Solicitud] = []
    paginas_tabla: set[int] = set()
    top10 = False
    for pagina, texto in enumerate(paginas, 1):
        normales = [" ".join(linea.split()) for linea in texto.splitlines()]
        inicios = [i for i, linea in enumerate(normales) if _normalizar(linea) == "anexo 02"]
        if not inicios:
            continue
        inicio = inicios[0]
        bloque: list[str] = []
        for linea in normales[inicio + 1 :]:
            if _ANEXO.match(_normalizar(linea)):
                break
            bloque.append(linea)
        encabezado = _normalizar(" ".join(bloque))
        if "detalle de la documentacion" not in encabezado:
            continue
        paginas_tabla.add(pagina)
        top10 = top10 or bool(
            re.search(
                r"diez\s*\(10\)\s+comprobantes de mayor precio de venta.+?"
                r"cada uno de los proveedores.+?anexo 01\.2",
                encabezado,
            )
        )
        filas: list[tuple[str, str, list[str]]] = []
        for linea in bloque:
            if not linea:
                continue
            if linea.startswith("___") or re.match(r"^3\s+En los casos", linea):
                break
            item = _ITEM.match(linea)
            if item:
                filas.append((item.group(1), item.group(2), [linea[item.end() :].strip()]))
            elif filas:
                filas[-1][2].append(linea)
        for numero, accion, cuerpo in filas:
            literal = " ".join(cuerpo).strip()
            normal = _normalizar(literal)
            tipos: list[str | None] = []
            # Solo estos patrones documentales explícitos se ofrecen como candidatos.
            # La condición de cada fila debe ser confirmada por el operador.
            if not re.search(r"\b(?:no|excepto|salvo)\b", normal) and len(literal) <= 4000:
                if accion.lower() == "exhibir" and normal.startswith("vouchers de los depositos"):
                    tipos = [TipoDocumento.VCHR.value]
                elif accion.lower() == "exhibir" and (
                    "comprobantes de pago fisicos" in normal
                    and "exhibir los comprobantes de pago seleccionados" in normal
                    and "guias de remision fisicas" in normal
                    and "remitente y transportista" in normal
                ):
                    tipos = [
                        TipoDocumento.FACT.value,
                        TipoDocumento.GRR.value,
                        TipoDocumento.GRT.value,
                        None,
                    ]
                elif accion.lower() == "proporcionar" and (
                    normal.startswith("copias de medios de pagos")
                    and "constancias de transferencia" in normal
                ):
                    tipos = [TipoDocumento.VCHR.value, None]
            for tipo in tipos or [None]:
                resultados.append(
                    Solicitud(
                        f"A{len(resultados) + 1:03d}",
                        pagina,
                        f"{accion}: {literal[:4000]}",
                        tipo,
                        tipo is None,
                        "Revisar el requerimiento completo de forma manual."
                        if tipo is None
                        else "Candidato documental: confirma la condición y aplicabilidad; "
                        "no acredita cumplimiento.",
                        True,
                        numero,
                    )
                )
    return resultados, top10, paginas_tabla


def _fecha_de_fila(fecha: str, periodo: str, formatos: set[str]) -> date | None:
    primero, segundo, anio = fecha.split("/")
    a, b = int(primero), int(segundo)
    if len(anio) == 2:
        # No adivinar el siglo ni el orden de día/mes de fechas ambiguas.
        if anio != periodo[2:4]:
            return None
        anio = periodo[:4]
        if a > 12 and b <= 12:
            orden = "DM"
        elif b > 12 and a <= 12:
            orden = "MD"
        elif a == b:
            orden = "DM"
        elif len(formatos) == 1:
            orden = next(iter(formatos))
        else:
            return None
    else:
        # Compatibilidad histórica DD/MM/AAAA; MM/DD/AAAA solo si inequívoco.
        orden = "MD" if b > 12 and a <= 12 else "DM"
    dia, mes = (a, b) if orden == "DM" else (b, a)
    try:
        return date(int(anio), mes, dia)
    except ValueError:
        return None


def _leer_contenido(
    paginas: list[str],
) -> tuple[list[Solicitud], list[Referencia], set[str], list[int], int, bool, bool]:
    solicitudes, top10, paginas_tabla = _items_anexo02(paginas)
    estructurado = bool(paginas_tabla)
    referencias: list[Referencia] = []
    pendientes: list[tuple[int, tuple[str, ...]]] = []
    sujetos: set[str] = set()
    sin_texto: list[int] = []
    no_identificadas = 0
    truncado = len(solicitudes) > _MAX_SOLICITUDES
    solicitudes = solicitudes[:_MAX_SOLICITUDES]
    en_anexo = ""
    referencias_vistas: dict[tuple[str, str, str, date], tuple[Decimal, Decimal]] = {}
    for pagina, texto in enumerate(paginas, 1):
        lista = lista_condicional = lista_anexo = False
        if not texto.strip():
            sin_texto.append(pagina)
            continue
        lineas = [" ".join(linea.split()) for linea in texto.splitlines()]
        encabezados = [
            (i, m.group(1))
            for i, linea in enumerate(lineas)
            if (m := _ANEXO.match(_normalizar(linea)))
        ]
        # Algunos PDF dibujan la tabla rotada antes de su encabezado en el stream.
        # Solo admitir las filas anteriores cuando el primer encabezado explícito
        # de esa página es el Anexo 01.2 de detalle de comprobantes.
        if encabezados:
            indice, nombre = encabezados[0]
            if (
                nombre == "01.2"
                and "detalle de comprobantes" in _normalizar(lineas[indice])
                and any(_CANDIDATO.match(linea) for linea in lineas[:indice])
            ):
                en_anexo = "01.2"
        pagina_identificada = bool(encabezados) or any(
            _normalizar(linea).startswith("esquela de citacion") for linea in lineas
        )
        for literal in lineas:
            if not literal:
                continue
            normal = _normalizar(literal)
            sujetos.update(_RUC_CONTRIBUYENTE.findall(normal))
            if pagina_identificada and normal.startswith("ruc"):
                sujetos.update(_RUC_ETIQUETA.findall(normal))
            encabezado = _ANEXO.match(normal)
            if encabezado:
                en_anexo = encabezado.group(1)
                lista = False
                continue
            if en_anexo:
                if en_anexo != "01.2" or not _CANDIDATO.match(literal):
                    continue
                coincidencia = _FACTURA.fullmatch(literal)
                if coincidencia is None:
                    no_identificadas += 1
                    continue
                if len(pendientes) >= _MAX_REFERENCIAS:
                    truncado = True
                    continue
                pendientes.append((pagina, coincidencia.groups()))
                continue
            # Cuando hay tabla explícita, la narrativa exterior no se interpreta
            # como obligación adicional. El operador revisa el oficio completo.
            if estructurado:
                continue
            es_lista = bool(re.match(r"^(?:\d+[.)]|[a-z]\)|[-•])\s+", normal))
            heredada = lista and es_lista
            if not _SOLICITUD.search(normal) and not heredada:
                # No continuar interpretando texto narrativo como una lista de solicitudes.
                if not es_lista:
                    lista = lista_condicional = lista_anexo = False
                continue
            # Solo continuar listas después de un encabezado explícito acabado en dos puntos.
            condicional = bool(_CONDICIONAL.search(normal)) or (heredada and lista_condicional)
            menciona_anexo = bool(re.search(r"\banexo\s+01\.2\b", normal)) or (
                heredada and lista_anexo
            )
            lista = heredada or (bool(_SOLICITUD.search(normal)) and normal.endswith(":"))
            lista_condicional = lista and condicional
            lista_anexo = lista and menciona_anexo
            tipos = [tipo.value for tipo, patron in _TIPOS if re.search(patron, normal)]
            if normal.endswith(":") and not tipos and not condicional:
                continue
            if len(literal) > 800:
                motivo = "Texto extenso: contraste el párrafo completo."
            elif condicional:
                motivo = "Condición, negación o alternativa: interpretación manual necesaria."
            elif not tipos:
                motivo = "Solicitud sin tipo documental inequívoco; verificación manual."
            else:
                motivo = ""
            # Un tipo no soportado no debe desaparecer si comparte línea con uno reconocido.
            otros = bool(_OTROS_DOCUMENTOS.search(normal)) or (
                bool(re.search(r"\bguias?\b", normal))
                and not any(t in (TipoDocumento.GRR.value, TipoDocumento.GRT.value) for t in tipos)
            )
            clasificados: list[str | None] = list(tipos)
            if otros or not tipos:
                clasificados.append(None)
            for tipo in clasificados:
                if len(solicitudes) >= _MAX_SOLICITUDES:
                    truncado = True
                    break
                solicitudes.append(
                    Solicitud(
                        f"R{len(solicitudes) + 1:03d}",
                        pagina,
                        literal[:800],
                        tipo,
                        bool(motivo) or tipo is None,
                        motivo or ("Tipo no reconocido; revisión manual." if tipo is None else ""),
                        menciona_anexo,
                    )
                )

    formatos: set[str] = set()
    for _, (_, _, _, _, fecha, _, _) in pendientes:
        a, b, anio = fecha.split("/")
        if len(anio) == 2:
            if int(a) > 12 >= int(b):
                formatos.add("DM")
            elif int(b) > 12 >= int(a):
                formatos.add("MD")
    for pagina, (periodo, emisor, serie, numero, fecha, base, total) in pendientes:
        fecha_emision = _fecha_de_fila(fecha, periodo, formatos)
        if fecha_emision is None or int(numero) <= 0:
            no_identificadas += 1
            continue
        clave = (emisor, serie.upper(), str(int(numero)), fecha_emision)
        importes = (Decimal(base.replace(",", "")), Decimal(total.replace(",", "")))
        if clave in referencias_vistas:
            if referencias_vistas[clave] != importes:
                no_identificadas += 1
            continue
        referencias_vistas[clave] = importes
        referencias.append(Referencia(pagina, periodo, *clave, *importes))
    return solicitudes, referencias, sujetos, sin_texto, no_identificadas, truncado, top10


def _alcance_top10(referencias: list[Referencia]) -> set[Referencia] | None:
    """Top diez por proveedor solo cuando base y total coinciden en la selección.

    Ante empate al corte o distinta ordenación, no elegir documentos por suposición.
    """
    grupos: dict[str, list[Referencia]] = {}
    for ref in referencias:
        grupos.setdefault(ref.emisor_ruc, []).append(ref)
    alcance: set[Referencia] = set()
    for grupo in grupos.values():
        if len(grupo) <= 10:
            alcance.update(grupo)
            continue
        por_base = sorted(grupo, key=lambda r: r.base, reverse=True)
        por_total = sorted(grupo, key=lambda r: r.total, reverse=True)
        if (
            por_base[9].base == por_base[10].base
            or por_total[9].total == por_total[10].total
            or set(por_base[:10]) != set(por_total[:10])
        ):
            return None
        alcance.update(por_total[:10])
    return alcance


def analizar_requerimiento(
    session: Session,
    auth: ContextoAcceso,
    contenido: bytes,
    *,
    ruc_receptor: str | None = None,
    confirmados: set[str] | None = None,
    huella_confirmada: str | None = None,
) -> dict[str, object]:
    """Devuelve fuentes literales y candidatos autorizados, sin escritura ni envío exterior."""
    if auth.rol not in (RolMiembro.ADMINISTRADOR, RolMiembro.GERENTE, RolMiembro.SECRETARIA):
        raise PermissionError("Ámbito documental no autorizado")
    if auth.rol == RolMiembro.GERENTE and auth.miembro_id is None:
        raise PermissionError("Gerente sin identidad")
    if ruc_receptor and not re.fullmatch(r"[0-9]{11}", ruc_receptor):
        raise ValueError("RUC de contribuyente inválido")

    huella = hashlib.sha256(contenido).hexdigest()
    paginas = leer_paginas_sunat(contenido)
    solicitudes, referencias, sujetos, sin_texto, no_identificadas, truncado, top10 = (
        _leer_contenido(paginas)
    )
    if confirmados:
        if huella != huella_confirmada:
            raise ValueError("El PDF cambió; vuelve a leer el requerimiento")
        elegibles = {s.id for s in solicitudes if s.tipo and not s.requiere_revision}
        if not confirmados <= elegibles:
            raise ValueError("Hay solicitudes no reconocidas o que requieren revisión")
    seleccion = [s for s in solicitudes if s.id in (confirmados or set())]

    advertencias: list[str] = []
    sujeto_pdf = next(iter(sujetos)) if len(sujetos) == 1 else None
    if len(sujetos) > 1 or (sujeto_pdf and ruc_receptor and sujeto_pdf != ruc_receptor):
        receptor = None
        advertencias.append("RUC del contribuyente ambiguo o contradictorio; no se cruza.")
    else:
        receptor = ruc_receptor or sujeto_pdf
    if receptor is None:
        advertencias.append("Confirma el RUC del contribuyente antes de contrastar.")
    if sin_texto:
        advertencias.append("Hay páginas sin texto legible; revisar PDF original o aplicar OCR.")
    if no_identificadas:
        advertencias.append("Hay filas del anexo no conciliables con identidad completa.")
    if truncado:
        advertencias.append("Se alcanzó el límite de revisión; divide el requerimiento.")
    if not solicitudes:
        advertencias.append("No se reconocieron solicitudes explícitas; revisa el texto original.")
    if not referencias:
        advertencias.append("No se reconocieron facturas con identidad completa en Anexo 01.2.")
    if not seleccion:
        advertencias.append(
            "Selecciona las solicitudes aplicables al anexo antes de preparar archivos."
        )

    resumen: dict[str, object] | None
    try:
        resumen = resumir_paginas_sunat(paginas)
    except ValueError:
        resumen = None

    if any(s.item_anexo for s in solicitudes):
        advertencias.append(
            "Verifica las condiciones de cada ítem del Anexo 02 y el resto del oficio original."
        )
    alcance = set(referencias)
    bloqueado = False
    if top10:
        candidatos = _alcance_top10(referencias)
        if (
            candidatos is None
            or truncado
            or no_identificadas
            or sin_texto
            or resumen is None
            or resumen.get("filas_no_leidas") != 0
            or resumen.get("filas_leidas") != len(referencias)
        ):
            alcance = set()
            bloqueado = True
            advertencias.append(
                "Alcance de los diez comprobantes por proveedor no verificable; "
                "se requiere revisión antes de contrastar."
            )
        else:
            alcance = candidatos
            advertencias.append(
                "Anexo 02: hasta diez comprobantes de mayor precio de venta por proveedor; "
                "base y total coinciden en la selección. Confirma el alcance."
            )
    # Solo consultar archivos después de confirmar alcance e identidad; no afirmar cumplimiento.
    resultados = _contrastar(session, auth, referencias, receptor, seleccion, alcance, bloqueado)
    return {
        "estado": "REVISION_SUPERVISADA",
        "huella_pdf": huella,
        "ruc_detectado": sujeto_pdf,
        "ruc_contrastado": receptor if seleccion and alcance else None,
        "solicitudes": [asdict(s) for s in solicitudes],
        "confirmados": [s.id for s in seleccion],
        "referencias_detectadas": len(referencias),
        "referencias_en_alcance": len(alcance),
        "contraste_bloqueado": bloqueado,
        "top10_por_proveedor": top10,
        "filas_no_identificadas": no_identificadas,
        "paginas_sin_texto": sin_texto,
        "lectura_limitada": truncado,
        "advertencias": advertencias,
        "resumen_observaciones": resumen,
        "resultados": resultados,
        "requiere_verificacion": True,
    }


def _contrastar(
    session: Session,
    auth: ContextoAcceso,
    referencias: list[Referencia],
    receptor_ruc: str | None,
    solicitudes: list[Solicitud],
    alcance: set[Referencia],
    bloqueado: bool,
) -> list[dict[str, object]]:
    encontrados: dict[tuple[str, str, str, date], list[Expediente]] = {}
    documentos: dict[uuid.UUID | None, list[Documento]] = {}
    if receptor_ruc and solicitudes and alcance:
        emisor, receptor = aliased(Empresa), aliased(Empresa)
        claves = [(r.emisor_ruc, r.serie, r.correlativo, r.fecha_emision) for r in alcance]
        consulta = (
            select(Expediente, emisor.ruc)
            .join(emisor, Expediente.emisor_id == emisor.id)
            .join(receptor, Expediente.receptor_id == receptor.id)
            .where(
                Expediente.tenant_id == auth.tenant_id,
                Expediente.deleted_at.is_(None),
                Expediente.tipo_comprobante == TipoComprobante.FACT,
                emisor.tenant_id == auth.tenant_id,
                emisor.deleted_at.is_(None),
                receptor.tenant_id == auth.tenant_id,
                receptor.deleted_at.is_(None),
                receptor.ruc == receptor_ruc,
                tuple_(
                    emisor.ruc, Expediente.serie, Expediente.correlativo, Expediente.fecha_emision
                ).in_(claves),
            )
        )
        if auth.rol == RolMiembro.GERENTE:
            consulta = consulta.where(alcance_expedientes_gerente(auth))
        ids: list[uuid.UUID] = []
        for e, emisor_ruc in session.execute(consulta):
            clave = (emisor_ruc, e.serie, e.correlativo, e.fecha_emision)
            encontrados.setdefault(clave, []).append(e)
            if not e.pendiente_aprobacion:
                ids.append(e.id)
        if ids:
            for doc in session.scalars(
                select(Documento)
                .where(
                    Documento.tenant_id == auth.tenant_id,
                    Documento.expediente_id.in_(ids),
                    Documento.deleted_at.is_(None),
                    Documento.estado == EstadoDocumento.RELACIONADO,
                    Documento.tipo_documento.in_([s.tipo for s in solicitudes if s.tipo]),
                )
                .order_by(Documento.nombre_original, Documento.id)
            ):
                documentos.setdefault(doc.expediente_id, []).append(doc)

    resultados: list[dict[str, object]] = []
    for r in referencias:
        base: dict[str, object] = {
            "pagina": r.pagina,
            "periodo": r.periodo,
            "emisor_ruc": r.emisor_ruc,
            "serie": r.serie,
            "correlativo": r.correlativo,
            "fecha_emision": r.fecha_emision.isoformat(),
            "monto_total": str(r.total),
            "estado": "PENDIENTE_CONFIRMACION",
            "expediente_id": None,
            "documentos": [],
        }
        if r not in alcance:
            base["estado"] = "ALCANCE_REQUIERE_REVISION" if bloqueado else "FUERA_ALCANCE_TOP10"
        elif receptor_ruc and solicitudes:
            coincidencias = encontrados.get(
                (r.emisor_ruc, r.serie, r.correlativo, r.fecha_emision), []
            )
            if len(coincidencias) != 1:
                base["estado"] = "AMBIGUO" if coincidencias else "NO_LOCALIZADO_EN_AMBITO"
            else:
                e = coincidencias[0]
                if e.pendiente_aprobacion:
                    base["estado"] = "EXPEDIENTE_PENDIENTE_APROBACION"
                else:
                    base["estado"] = "LOCALIZADO_PARA_REVISION"
                    base["expediente_id"] = str(e.id)
                    por_tipo = documentos.get(e.id, [])
                    filas = []
                    for s in solicitudes:
                        candidatos = [
                            {"id": str(d.id), "nombre": d.nombre_original}
                            for d in por_tipo
                            if d.tipo_documento == s.tipo
                        ]
                        filas.append(
                            {
                                "solicitud_id": s.id,
                                "tipo": s.tipo,
                                "estado": "ARCHIVOS_PARA_REVISION"
                                if candidatos
                                else "SIN_ARCHIVOS_DEL_TIPO",
                                "archivos": candidatos,
                            }
                        )
                    base["documentos"] = filas
        resultados.append(base)
    return resultados
