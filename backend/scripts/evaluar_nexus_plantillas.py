"""Banco reproducible de evaluación documental; nunca escribe datos de FACT CENTRAL.

Fuente de ensayo: Hyperbots, Synthetic Varied-Template Documents (CC BY 4.0).
La colección está publicada como conjunto de prueba, no de entrenamiento.
"""

import argparse
import hashlib
import json
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.services.extraccion_campos import extraer_campos

REVISION = "8a7c1e4923baefcfc4f75d1882ee91bccb554906"
SHA256_METADATA = "d9dbacc492c4897e1fd2bc4ace3b7eab10f361a4d4b4d443fb64c9b2c9fff0db"
CAMPOS = {"total": "importe_total", "date": "fecha_emision"}


def validar_corpus(filas: list[dict[str, Any]], cantidad: int) -> dict[str, int]:
    """Exige una pareja limpia/deteriorada por firma única, sin duplicados."""
    parejas: dict[str, dict[str, tuple[str, str]]] = {}
    for fila in filas:
        plantilla = str(fila["template_id"])
        version = str(fila["version"])
        firma = str(fila["layout_signature"])
        tipo = str(fila["doc_type"])
        versiones = parejas.setdefault(plantilla, {})
        if version not in {"clean", "failure"} or version in versiones:
            raise ValueError("Versión ausente, desconocida o duplicada")
        if not firma or not tipo:
            raise ValueError("Firma o tipo vacío")
        versiones[version] = (firma, tipo)
    if len(parejas) != cantidad:
        raise ValueError("Cantidad inesperada de plantillas")
    firmas = set()
    tipos: Counter[str] = Counter()
    for versiones in parejas.values():
        if set(versiones) != {"clean", "failure"} or versiones["clean"] != versiones["failure"]:
            raise ValueError("Pareja incompleta o inconsistente")
        firma, tipo = versiones["clean"]
        if firma in firmas:
            raise ValueError("Firma duplicada entre plantillas")
        firmas.add(firma)
        tipos[tipo] += 1
    return dict(sorted(tipos.items()))


def comparar(campo: str, esperado: str, extraido: object) -> str:
    if extraido is None or str(extraido).strip() == "":
        return "ausente"
    if campo == "total":
        try:
            normalizado = Decimal(str(extraido))
            referencia = Decimal(esperado)
            if normalizado.is_finite() and referencia.is_finite() and normalizado == referencia:
                return "correcto"
        except InvalidOperation:
            pass
        return "incorrecto"
    return "correcto" if str(extraido) == esperado else "incorrecto"


def evaluar(filas: list[dict[str, Any]], textos_ocr: Path | None = None) -> dict[str, Any]:
    """Compara únicamente fecha e importe; no evalúa aceptación fiscal ni conciliación."""
    grupos: dict[str, Counter[str]] = {}
    total: Counter[str] = Counter()
    for fila in filas:
        metodo = "TEXTO_PDF"
        if textos_ocr is not None:
            identificador = str(fila["id"])
            if not identificador.startswith("vt-") or any(
                c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in identificador
            ):
                raise ValueError("Identificador de muestra incompatible")
            archivo = textos_ocr / f"{identificador}.txt"
            if not archivo.is_file():
                continue
            texto = archivo.read_text(encoding="utf-8")
            metodo = "OCR_IMAGEN"
        else:
            # El texto anotado no simula el resultado real del OCR de la imagen.
            texto = str(fila["ocr_text"])
        tipo = str(fila["doc_type"])
        contador = grupos.setdefault(tipo, Counter())
        extraido = extraer_campos(texto, metodo, 1.0) or {}
        campos = extraido.get("campos", {})
        esperados = {f["key"]: str(f["value_normalized"]) for f in fila["fields"]}
        contador["documentos"] += 1
        for campo, destino in CAMPOS.items():
            if campo not in esperados:
                continue
            valor = campos.get(destino, {}).get("valor")
            contador[f"{campo}_esperado"] += 1
            contador[f"{campo}_{comparar(campo, esperados[campo], valor)}"] += 1
    for contador in grupos.values():
        total.update(contador)
    return {
        "modo": "ocr_real" if textos_ocr is not None else "texto_anotado",
        "total": dict(total),
        "por_tipo": {tipo: dict(c) for tipo, c in sorted(grupos.items())},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path, help="metadata.jsonl de la revisión fijada")
    parser.add_argument("--ocr-dir", type=Path, help="Textos .txt de OCR real, opcional")
    args = parser.parse_args()
    datos = args.metadata.read_bytes()
    if hashlib.sha256(datos).hexdigest() != SHA256_METADATA:
        raise SystemExit("El SHA256 no coincide con la revisión examinada")
    filas = [json.loads(linea) for linea in datos.splitlines() if linea.strip()]
    tipos = validar_corpus(filas, 100)
    resultado = {
        "revision": REVISION,
        "plantillas": sum(tipos.values()),
        "tipos": tipos,
        "limpias": evaluar([f for f in filas if f["version"] == "clean"], args.ocr_dir),
        "deterioradas": evaluar([f for f in filas if f["version"] == "failure"], args.ocr_dir),
    }
    print(json.dumps(resultado, indent=2, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
