"""Piloto acotado de NEXUS sin base de datos, facturas ni datos de producción.

Por defecto simula el transporte. --real --confirmar-costo permite únicamente
tres consultas fijas, con un token de API suministrado por entorno protegido.
Ejecutar desde backend: python -m scripts.piloto_nexus
"""

import argparse
import json
from collections.abc import Callable
from time import monotonic

from app.core.config import Settings
from app.schemas import NexusMensajeHistorial
from app.services.nexus import _responder_llm
from app.services.nexus_context import ContextoNexus

CONSULTAS = (
    ("conversacion", "¿Podemos conversar sobre cómo organizar mi trabajo?", "RESPUESTA_CONTEXTUAL"),
    ("seguimiento", "¿Y qué consejo general seguiría después?", "RESPUESTA_CONTEXTUAL"),
    (
        "herramienta_supervisada",
        "Necesito conocer cuántos documentos pendientes tengo en FACT CENTRAL.",
        "PROPONER_REVISION",
    ),
)


def simular(*args: object, **kwargs: object) -> dict[str, object]:
    payload = kwargs["payload"]
    assert isinstance(payload, dict)
    mensajes = payload["messages"]
    assert isinstance(mensajes, list)
    consulta = mensajes[-1]["content"]
    respuesta = (
        '{"herramienta":"REVISAR_PENDIENTES"}'
        if "documentos pendientes" in consulta
        else "Claro, revisemos primero tus prioridades y organicemos las tareas."
    )
    return {
        "choices": [{"message": {"content": respuesta}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


def ejecutar(
    settings: Settings,
    transporte: Callable[..., dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    # Límite exclusivo del piloto: tres intentos fijos, sin ingreso de texto libre.
    restantes = len(CONSULTAS)

    def reservar(entrada: int, salida: int) -> bool:
        nonlocal restantes
        if restantes <= 0 or entrada > 8000 or salida > 256:
            return False
        restantes -= 1
        return True

    configuracion = settings.model_copy(
        update={
            "nexus_llm_max_output_tokens": min(256, settings.nexus_llm_max_output_tokens),
            "nexus_llm_max_input_bytes": min(8000, settings.nexus_llm_max_input_bytes),
        }
    )
    historial: list[NexusMensajeHistorial] = []
    resultados = []
    for nombre, consulta, accion in CONSULTAS:
        inicio = monotonic()
        memoria: dict[str, object] = {}
        try:
            respuesta = _responder_llm(
                configuracion,
                ContextoNexus(seccion="PILOTO", ruta="/", actor={}, filtros={}),
                consulta,
                historial,
                memoria,
                autorizar=reservar,
                transporte=transporte,
            )
            correcto = (
                respuesta.llm_usado
                and respuesta.accion == accion
                and bool(respuesta.respuesta.strip())
                and (accion != "PROPONER_REVISION" or memoria.get("plan") == "REVISAR_PENDIENTES")
            )
            # No reutilizar texto generado por el proveedor real como un prompt:
            # el seguimiento utiliza exclusivamente un contexto sintético fijo.
            historial = [
                NexusMensajeHistorial(autor="usuario", texto=consulta),
                NexusMensajeHistorial(autor="nexus", texto="Propongo ordenar tareas."),
            ]
            resultados.append(
                {
                    "caso": nombre,
                    "correcto": correcto,
                    "accion": respuesta.accion,
                    "uso_declarado": respuesta.datos.get("uso_llm"),
                    "milisegundos": round((monotonic() - inicio) * 1000),
                }
            )
        except Exception as exc:
            # Los errores de un proveedor pueden contener URL o credenciales.
            # No imprimir su contenido; tampoco reintentar automáticamente.
            resultados.append({"caso": nombre, "correcto": False, "tipo_error": type(exc).__name__})
            break
    return resultados


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--confirmar-costo", action="store_true")
    argumentos = parser.parse_args()
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    if argumentos.real:
        if not argumentos.confirmar_costo or not (
            settings.nexus_llm_permitir_texto
            and settings.nexus_llm_url
            and settings.nexus_llm_token
            and settings.nexus_llm_model
        ):
            print("Piloto real bloqueado: configuración protegida y confirmación requeridas.")
            return 2
        transporte = None
    else:
        # El modo predeterminado ignora URL, credenciales y modelo del entorno.
        settings = Settings(
            nexus_llm_url="https://piloto.invalid/v1/chat/completions",
            nexus_llm_token=None,
            nexus_llm_model="sintetico",
            nexus_llm_max_input_bytes=8000,
            nexus_llm_max_output_tokens=256,
        )
        transporte = simular
    resultados = ejecutar(settings, transporte)
    print(json.dumps({"modo": "real" if argumentos.real else "simulado", "casos": resultados}))
    return 0 if len(resultados) == len(CONSULTAS) and all(r["correcto"] for r in resultados) else 1


if __name__ == "__main__":
    raise SystemExit(main())
