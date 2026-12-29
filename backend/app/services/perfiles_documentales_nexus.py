"""Aprendizaje declarativo, acotado y auditable. No entrena modelos ni modifica OCR."""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Documento, MuestraPerfilNexus, PerfilDocumentalNexus, Tenant
from app.services import auditoria

FUENTE = "NEXUS_PERFIL_DOCUMENTAL"
VERSION = 1
MIN_MUESTRAS = 3
TIPOS = {"FACT", "RHE", "GRR", "GRT", "RET"}
CAMPOS = {
    "fecha_emision": ("FECHA DE EMISION", "FECHA EMISION", "FECHA DE EMISION DEL DOCUMENTO"),
    "importe_total": ("IMPORTE TOTAL", "MONTO TOTAL", "TOTAL DE LA FACTURA"),
}
TITULOS = (
    "FACTURA ELECTRONICA",
    "FACTURA DE VENTA",
    "RECIBO POR HONORARIOS",
    "GUIA DE REMISION REMITENTE",
    "GUIA DE REMISION TRANSPORTISTA",
    "GUIA DE REMISION ELECTRONICA",
    "COMPROBANTE DE RETENCION",
)
ANCLAS = tuple(
    sorted(
        set(
            TITULOS
            + (
                "RUC",
                "RUC EMISOR",
                "RUC RECEPTOR",
                "SUBTOTAL",
                "IGV",
                "FECHA DE VENCIMIENTO",
                "MONEDA",
                "TOTAL A PAGAR",
                "IMPORTE A PAGAR",
                "DESCUENTOS",
                "RAZON SOCIAL",
                "OP GRAVADA",
                "OP EXONERADA",
                "VALOR DE VENTA",
            )
            + tuple(a for grupo in CAMPOS.values() for a in grupo)
        ),
        key=lambda a: (-len(a), a),
    )
)
PATRON_ANCLAS = re.compile(r"(?<![A-Z])(?:" + "|".join(map(re.escape, ANCLAS)) + r")(?![A-Z])")
PATRONES = {
    "importe_total": r"(?:S/\.?|USD|US\$|PEN)?\s*(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})\.\d{2}",
    "fecha_emision": r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{4})",
}


@dataclass(frozen=True)
class Contexto:
    huella: str
    tipo: str
    lineas: tuple[str, ...]
    campos: dict[str, object]


def _hash(*partes: object) -> str:
    return hashlib.sha256(json.dumps(partes, ensure_ascii=True).encode()).hexdigest()


def _normalizar(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto.upper()) if not unicodedata.combining(c)
    )


def _valor(campos: dict[str, object], nombre: str) -> str:
    dato = campos.get(nombre)
    if not isinstance(dato, dict) or dato.get("fuente") == FUENTE:
        return ""
    return str(dato.get("valor") or "").strip()


def _contexto(procesamiento: dict[str, object]) -> Contexto | None:
    texto = procesamiento.get("texto")
    ext = procesamiento.get("extraccion_estructurada")
    clasificacion = procesamiento.get("clasificacion_sugerida")
    metodo = procesamiento.get("metodo")
    if (
        not isinstance(texto, str)
        or not texto
        or len(texto) > 100_000
        or not isinstance(ext, dict)
        or not isinstance(clasificacion, dict)
        or procesamiento.get("requiere_ocr") is True
        or procesamiento.get("paginas") != 1
        or metodo not in ("TEXTO_PDF", "OCR_PDF", "OCR_IMAGEN")
        or ext.get("alertas")
        or ext.get("requiere_revision")
    ):
        return None
    tipo = str(clasificacion.get("tipo", ""))
    campos = ext.get("campos")
    confianza = clasificacion.get("confianza")
    if (
        tipo not in TIPOS
        or not isinstance(campos, dict)
        or not isinstance(confianza, (int, float))
        or not 0.8 <= confianza <= 1
    ):
        return None
    # La identidad fiscal nativa restringe la reutilización al mismo emisor.
    ruc = _valor(campos, "ruc_emisor")
    if not re.fullmatch(r"\d{11}", ruc):
        return None
    lineas = tuple(
        " ".join(linea.split()) for linea in _normalizar(texto).splitlines() if linea.strip()
    )
    plano = " ".join(lineas)
    if "BOLETA DE VENTA" in plano:
        return None
    anclas = PATRON_ANCLAS.findall(plano)
    if not any(a in TITULOS for a in anclas) or len(set(anclas)) < 3:
        return None
    huella = _hash(VERSION, tipo, metodo, ext.get("formato_documental"), ruc, anclas)
    return Contexto(huella, tipo, lineas, campos)


def _normalizar_valor(campo: str, literal: object) -> str | None:
    valor = str(literal).strip()
    if campo == "importe_total":
        valor = re.sub(r"^(?:S/\.?|USD|US\$|PEN)\s*", "", valor).replace(",", "")
        if not re.fullmatch(r"\d{1,12}(?:\.\d{1,2})?", valor):
            return None
        return format(Decimal(valor), ".2f")
    if campo == "fecha_emision":
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor):
                return date.fromisoformat(valor).isoformat()
            dia, mes, anio = re.split(r"[/\-]", valor)
            if len(anio) != 4:
                return None
            return date(int(anio), int(mes), int(dia)).isoformat()
        except ValueError:
            return None
    return None


def _candidatos(ctx: Contexto, campo: str) -> dict[str, str]:
    if campo not in CAMPOS or (campo == "importe_total" and ctx.tipo not in ("FACT", "RHE")):
        return {}
    etiquetas = CAMPOS[campo]
    patron = "|".join(map(re.escape, sorted(etiquetas, key=len, reverse=True)))
    # Etiquetas repetidas son ambiguas incluso si sus importes coinciden.
    ocurrencias = re.findall(r"(?<![A-Z])(?:" + patron + r")(?![A-Z])", " ".join(ctx.lineas))
    if len(ocurrencias) != 1:
        return {}
    etiqueta = ocurrencias[0]
    valor = PATRONES[campo]
    # No se ejecutan expresiones almacenadas ni generadas por el documento.
    # Regla acotada: valor antes/después en una fila, o fila adyacente aislada.
    resultado: dict[str, str] = {}
    for i, linea in enumerate(ctx.lineas):
        for modo, expresion in (
            ("DESPUES", rf"{re.escape(etiqueta)}\s*:?\s*({valor})"),
            ("ANTES", rf"({valor})\s*{re.escape(etiqueta)}\s*:?"),
        ):
            m = re.fullmatch(expresion, linea)
            if m and (v := _normalizar_valor(campo, m.group(1))) is not None:
                resultado[f"{etiqueta}|{modo}"] = v
        if not resultado:
            # OCR plano: etiqueta explícita con dos puntos y valor delimitado
            # por otra etiqueta conocida o fin de línea. No usar texto libre.
            inline = re.search(
                rf"(?<![A-Z0-9]){re.escape(etiqueta)}\s*:\s*({valor})"
                rf"(?=\s+(?:{PATRON_ANCLAS.pattern})|$)",
                linea,
            )
            if inline and (v := _normalizar_valor(campo, inline.group(1))) is not None:
                resultado[f"{etiqueta}|INLINE"] = v
        if linea.rstrip(":").strip() != etiqueta:
            continue
        for modo, j in (("SIGUIENTE", i + 1), ("ANTERIOR", i - 1)):
            if (
                0 <= j < len(ctx.lineas)
                and re.fullmatch(valor, ctx.lineas[j])
                and (v := _normalizar_valor(campo, ctx.lineas[j])) is not None
            ):
                resultado[f"{etiqueta}|{modo}"] = v
    # Nunca escoger entre dos posiciones posibles, aunque la confirmación coincida.
    return resultado if len(resultado) == 1 else {}


def _identidad(ctx: Contexto, confirmados: dict[str, object]) -> str | None:
    ruc, serie, correlativo = (
        _valor(ctx.campos, c) for c in ("ruc_emisor", "serie", "correlativo")
    )
    if not (
        re.fullmatch(r"\d{11}", ruc)
        and re.fullmatch(r"[A-Z0-9]{4}", serie)
        and re.fullmatch(r"\d{1,32}", correlativo)
    ):
        return None
    # No aprender de una identidad corregida o de una sugerencia del propio NEXUS.
    for campo, nativo in (("ruc_emisor", ruc), ("serie", serie), ("correlativo", correlativo)):
        if campo not in confirmados:
            return None
        confirmado = str(confirmados[campo]).strip()
        if campo == "correlativo":
            if not re.fullmatch(r"\d{1,32}", confirmado) or int(confirmado) != int(nativo):
                return None
        elif confirmado != nativo:
            return None
    return _hash(ctx.tipo, ruc, serie, str(int(correlativo)))


def _muestras_vigentes(session: Session, perfil: PerfilDocumentalNexus) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(MuestraPerfilNexus)
            .join(
                Documento,
                (Documento.id == MuestraPerfilNexus.documento_id)
                & (Documento.tenant_id == MuestraPerfilNexus.tenant_id)
                & (Documento.sha256 == MuestraPerfilNexus.sha256),
            )
            .where(
                MuestraPerfilNexus.tenant_id == perfil.tenant_id,
                MuestraPerfilNexus.perfil_id == perfil.id,
                Documento.deleted_at.is_(None),
            )
        )
        or 0
    )


def aprender(
    session: Session,
    documento: Documento,
    actor_rol: str,
    confirmados: dict[str, object],
) -> None:
    # La confirmación operativa conserva sus permisos existentes, pero solamente
    # el administrador del tenant puede aportar evidencia para una regla de uso general.
    if actor_rol != "ADMINISTRADOR" or documento.deleted_at is not None:
        return
    procesamiento = (documento.datos_extraidos or {}).get("procesamiento_documental")
    if not isinstance(procesamiento, dict) or (ctx := _contexto(procesamiento)) is None:
        return
    if not re.fullmatch(r"[0-9a-f]{64}", documento.sha256):
        return
    identidad = _identidad(ctx, confirmados)
    # Serializar aprendizaje del tenant sin bloquear las FK (FOR NO KEY UPDATE).
    session.scalar(
        select(Tenant.id).where(Tenant.id == documento.tenant_id).with_for_update(key_share=True)
    )
    # Una identidad fiscal corregida invalida cualquier evidencia previa de esta
    # copia, incluso cuando la nueva corrección no incluye importe o fecha.
    identidad_incompatible = False
    for nombre in ("ruc_emisor", "serie", "correlativo"):
        if nombre not in confirmados:
            continue
        corregido = str(confirmados[nombre]).strip()
        nativo = _valor(ctx.campos, nombre)
        if nombre == "correlativo":
            corregido = corregido.lstrip("0")
            nativo = nativo.lstrip("0")
        if corregido != nativo:
            identidad_incompatible = True
            break
    if identidad_incompatible:
        anteriores = session.scalars(
            select(PerfilDocumentalNexus)
            .join(
                MuestraPerfilNexus,
                (MuestraPerfilNexus.perfil_id == PerfilDocumentalNexus.id)
                & (MuestraPerfilNexus.tenant_id == PerfilDocumentalNexus.tenant_id),
            )
            .where(
                PerfilDocumentalNexus.tenant_id == documento.tenant_id,
                MuestraPerfilNexus.documento_id == documento.id,
                PerfilDocumentalNexus.estado != "BLOQUEADO",
            )
        )
        for anterior in anteriores:
            anterior.estado = "BLOQUEADO"
            auditoria.registrar(
                session,
                documento.tenant_id,
                "NEXUS_PERFIL_BLOQUEADO",
                "documento",
                documento.id,
                {"campo": anterior.campo, "motivo": "IDENTIDAD_CORREGIDA"},
            )
        return
    for campo in CAMPOS:
        if campo not in confirmados:
            continue
        confirmado = _normalizar_valor(campo, confirmados[campo])
        candidatos = _candidatos(ctx, campo)
        perfil = session.scalar(
            select(PerfilDocumentalNexus).where(
                PerfilDocumentalNexus.tenant_id == documento.tenant_id,
                PerfilDocumentalNexus.huella == ctx.huella,
                PerfilDocumentalNexus.campo == campo,
            )
        )
        # Una discrepancia humana invalida la reutilización, aun sin identidad
        # completa. No se reactiva en silencio: requiere revisión futura explícita.
        if (
            perfil is not None
            and perfil.estado != "BLOQUEADO"
            and confirmado is not None
            and candidatos.get(perfil.regla) != confirmado
        ):
            perfil.estado = "BLOQUEADO"
            auditoria.registrar(
                session,
                documento.tenant_id,
                "NEXUS_PERFIL_BLOQUEADO",
                "documento",
                documento.id,
                {"campo": campo},
            )
            continue
        dato_previo = ctx.campos.get(campo)
        if (
            identidad is None
            or confirmado is None
            or len(candidatos) != 1
            or (isinstance(dato_previo, dict) and dato_previo.get("fuente") == FUENTE)
        ):
            continue
        regla, extraido = next(iter(candidatos.items()))
        if extraido != confirmado:
            continue
        if perfil is None:
            perfil = PerfilDocumentalNexus(
                tenant_id=documento.tenant_id,
                huella=ctx.huella,
                tipo_documento=ctx.tipo,
                campo=campo,
                regla=regla,
                estado="CANDIDATO",
            )
            session.add(perfil)
            session.flush()
            auditoria.registrar(
                session,
                documento.tenant_id,
                "NEXUS_PERFIL_CANDIDATO",
                "documento",
                documento.id,
                {"campo": campo},
            )
        if perfil.estado == "BLOQUEADO" or perfil.regla != regla:
            continue
        duplicada = session.scalar(
            select(MuestraPerfilNexus.id).where(
                MuestraPerfilNexus.tenant_id == documento.tenant_id,
                MuestraPerfilNexus.perfil_id == perfil.id,
                (MuestraPerfilNexus.hash_identidad == identidad)
                | (MuestraPerfilNexus.sha256 == documento.sha256)
                | (MuestraPerfilNexus.documento_id == documento.id),
            )
        )
        if duplicada is not None:
            continue
        session.add(
            MuestraPerfilNexus(
                tenant_id=documento.tenant_id,
                perfil_id=perfil.id,
                documento_id=documento.id,
                sha256=documento.sha256,
                hash_identidad=identidad,
            )
        )
        session.flush()
        if perfil.estado == "CANDIDATO" and _muestras_vigentes(session, perfil) >= MIN_MUESTRAS:
            perfil.estado = "VALIDADO"
            auditoria.registrar(
                session,
                documento.tenant_id,
                "NEXUS_PERFIL_VALIDADO",
                "documento",
                documento.id,
                {"campo": campo, "minimo": MIN_MUESTRAS},
            )


def aplicar(
    session: Session,
    documento: Documento,
    procesamiento: dict[str, object],
) -> bool:
    """Revalidar incluso resultados guardados. Solo sugerir campos ausentes."""
    ext = procesamiento.get("extraccion_estructurada")
    if not isinstance(ext, dict) or not isinstance(ext.get("campos"), dict):
        return False
    campos = ext["campos"]
    anteriores = {
        k: v for k, v in campos.items() if isinstance(v, dict) and v.get("fuente") == FUENTE
    }
    for k in anteriores:
        del campos[k]
    if documento.deleted_at is not None or documento.expediente_id is not None:
        return bool(anteriores)
    ctx = _contexto(procesamiento)
    if ctx is None:
        return bool(anteriores)
    perfiles = session.scalars(
        select(PerfilDocumentalNexus).where(
            PerfilDocumentalNexus.tenant_id == documento.tenant_id,
            PerfilDocumentalNexus.huella == ctx.huella,
            PerfilDocumentalNexus.estado == "VALIDADO",
        )
    )
    nuevos = {}
    for perfil in perfiles:
        if perfil.campo not in CAMPOS or perfil.campo in campos:
            continue
        if _muestras_vigentes(session, perfil) < MIN_MUESTRAS:
            continue
        valor = _candidatos(ctx, perfil.campo).get(perfil.regla)
        if valor is None:
            continue
        nuevos[perfil.campo] = {
            "valor": valor,
            "confianza": 0.7,
            "fuente": FUENTE,
            "evidencia": f"Perfil validado por {MIN_MUESTRAS} documentos: {perfil.regla}",
            "requiere_confirmacion": True,
        }
    campos.update(nuevos)
    return nuevos != anteriores


def requiere_revision(procesamiento: dict[str, object]) -> bool:
    ext = procesamiento.get("extraccion_estructurada")
    campos = ext.get("campos") if isinstance(ext, dict) else None
    return isinstance(campos, dict) and any(
        isinstance(v, dict) and v.get("fuente") == FUENTE for v in campos.values()
    )
