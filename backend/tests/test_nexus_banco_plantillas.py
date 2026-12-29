"""Pruebas del banco offline de NEXUS, sin llamadas de red ni acceso a tenants."""

import unittest

from scripts.evaluar_nexus_plantillas import comparar, evaluar, validar_corpus


def pareja(plantilla: str, firma: str) -> list[dict]:
    return [
        {
            "template_id": plantilla,
            "layout_signature": firma,
            "doc_type": "invoice",
            "version": version,
        }
        for version in ("clean", "failure")
    ]


class TestNexusBancoPlantillas(unittest.TestCase):
    def test_diferencia_diseno_de_variantes(self) -> None:
        assert validar_corpus(pareja("a", "1") + pareja("b", "2"), 2) == {"invoice": 2}

    def test_rechaza_duplicados_y_parejas_incompletas(self) -> None:
        for filas, cantidad in (
            (pareja("a", "1") + pareja("b", "1"), 2),
            (pareja("a", "1")[:1], 1),
            (pareja("a", "1") * 2, 1),
        ):
            with self.subTest(filas=filas), self.assertRaises(ValueError):
                validar_corpus(filas, cantidad)

    def test_comparacion_exacta_distingue_ausencia_error_y_cero(self) -> None:
        assert comparar("total", "0.00", "0") == "correcto"
        assert comparar("total", "12.34", "12.33") == "incorrecto"
        assert comparar("total", "12.34", None) == "ausente"
        assert comparar("date", "2026-01-02", "2026-02-01") == "incorrecto"

    def test_evaluacion_no_confunde_total_con_subtotal(self) -> None:
        filas = [
            {
                "doc_type": "invoice",
                "ocr_text": "FACTURA ELECTRONICA\nFECHA EMISION: 01/12/2025\n"
                "SUB TOTAL: S/ 100.00\nIMPORTE TOTAL: S/ 118.00",
                "fields": [
                    {"key": "date", "value_normalized": "2025-12-01"},
                    {"key": "total", "value_normalized": "118.00"},
                ],
            }
        ]
        resultado = evaluar(filas)["total"]
        assert resultado["documentos"] == 1
        assert resultado["total_correcto"] == 1
        assert resultado["date_correcto"] == 1
