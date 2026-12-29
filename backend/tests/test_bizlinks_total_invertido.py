"""Regresión de una representación Bizlinks con columnas PDF invertidas."""

import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.services.cache_ocr import VERSION_CACHE, procesar_con_cache
from app.services.extraccion_campos import extraer_campos
from app.services.facturas_estaciones import extraer_factura_estacion


def factura(monto: str) -> str:
    return (
        "R.U.C.\nELECTRÓNICA\n20999999991\nFACTURA\nF001-00000123\n"
        "EMISOR DE PRUEBA SAC\n20999999992Cliente:\nR.U.C:RECEPTOR DE PRUEBA SAC\n"
        "Fecha de Emisión:\n01/12/2025\n"
        "Operación Inafectas:\n100.00\n0.00Operación Gratuitas:\n"
        f"{monto}IMPORTE TOTAL\nRedondeo\nOperación\n18.00\n"
        "0.00\nSub Total:\nOperación Gravadas:\nI.G.V 18%\nS/\nS/\n"
        "Representación Impresa de la Factura Electrónica Powered by Bizlinks\n"
    )


class TestBizlinksTotalInvertido(unittest.TestCase):
    def test_total_fiscal_y_no_subtotal(self) -> None:
        for monto, esperado in (("1,234.56", "1234.56"), ("876.54", "876.54"), ("0.00", "0.00")):
            with self.subTest(monto=monto):
                resultado = extraer_campos(factura(monto), "TEXTO_PDF", 1.0)
                assert resultado is not None
                campos = resultado["campos"]
                assert campos["importe_total"]["valor"] == esperado
                assert campos["importe_total"]["evidencia"] == f"{monto}IMPORTE TOTAL"
                assert campos["moneda"]["valor"] == "PEN"
                assert campos["serie"]["valor"] == "F001"
                assert campos["correlativo"]["valor"] == "00000123"

    def test_no_deduce_total_sin_evidencia_inequivoca(self) -> None:
        texto = factura("1,234.56")
        casos = (
            texto.replace("Powered by Bizlinks", "Otro proveedor"),
            texto.replace("\nFACTURA\n", "\nVOUCHER\n"),
            texto.replace("S/\n", "USD\n"),
            texto.replace("1,234.56IMPORTE TOTAL", "1,234.56\nIMPORTE TOTAL"),
            texto.replace("1,234.56IMPORTE TOTAL", "1,234.56IMPORTE TOTAL\n999.99IMPORTE TOTAL"),
            texto.replace("1,234.56IMPORTE TOTAL", "1,234.56SUB TOTAL"),
            texto.replace("1,234.56IMPORTE TOTAL", "12,34.56IMPORTE TOTAL"),
        )
        for caso in casos:
            with self.subTest(caso=caso):
                assert "importe_total" not in extraer_factura_estacion(caso)

    def test_cache_previa_no_impide_reprocesar(self) -> None:
        contenido = b"%PDF-1.4 synthetic"
        antiguo = "ocr-core-v7-ruc15"
        huella = hashlib.sha256(contenido).hexdigest()
        clave = hashlib.sha256(f"{antiguo}:{huella}:10000:50".encode()).hexdigest()
        with TemporaryDirectory() as directorio:
            carpeta = Path(directorio)
            anterior = carpeta / "tenant-prueba" / clave[:2] / f"{clave}.json"
            anterior.parent.mkdir(parents=True)
            anterior.write_text(json.dumps({"_cache_version": antiguo, "texto": "anterior"}))
            resultado = procesar_con_cache(
                contenido,
                "tenant-prueba",
                carpeta,
                10000,
                50,
                lambda: {"texto": "corregido"},
            )
            assert VERSION_CACHE != antiguo
            assert resultado["texto"] == "corregido"
            assert anterior.exists()
            otro = procesar_con_cache(
                contenido, "otro-tenant", carpeta, 10000, 50, lambda: {"texto": "otro"}
            )
            assert otro["texto"] == "otro"
