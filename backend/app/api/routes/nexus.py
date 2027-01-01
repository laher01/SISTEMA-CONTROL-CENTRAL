from fastapi import APIRouter

from app.api.deps import OperativeAuthDep, SessionDep, SettingsDep
from app.schemas import NexusChatIn, NexusChatOut, NexusEstadoOut, NexusMensajeHistorial
from app.services import auditoria
from app.services.nexus import responder
from app.services.nexus_agente import TEMAS
from app.services.nexus_limites import disponible
from app.services.nexus_memoria import cargar

router = APIRouter(prefix="/nexus", tags=["nexus"])


@router.get("/estado", response_model=NexusEstadoOut)
def estado(settings: SettingsDep, auth: OperativeAuthDep) -> NexusEstadoOut:
    from app.services.nexus_knowledge import knowledge_disponible

    return NexusEstadoOut(
        asistente_activo=True,
        consulta_ruc_externa=bool(settings.nexus_ruc_url_template),
        busqueda_internet=bool(settings.nexus_search_url),
        motor_conversacional=disponible(settings),
        knowledge_base=knowledge_disponible(settings, rol=str(auth.rol)),
        fuente_oficial_preferida="SUNAT",
    )


@router.post("/chat", response_model=NexusChatOut)
def chat(
    datos: NexusChatIn,
    session: SessionDep,
    settings: SettingsDep,
    auth: OperativeAuthDep,
) -> NexusChatOut:
    memoria = cargar(session, auth, datos.conversacion_id)
    estado_memoria = dict(memoria.estado)
    permiso = bool(disponible(settings) and datos.permitir_ia_externa)
    # Historial externo solo bajo consentimiento y solo turnos conversacionales
    # registrados por el servidor. No se copian respuestas de especialistas.
    historial: list[NexusMensajeHistorial] = []
    previo = estado_memoria.get("dialogo", [])
    if permiso and isinstance(previo, list):
        historial = [NexusMensajeHistorial.model_validate(item) for item in previo][-6:]
    else:
        estado_memoria.pop("dialogo", None)
    respuesta = responder(
        session,
        settings,
        auth,
        datos.mensaje,
        datos.ruta,
        datos.expediente_id,
        historial,
        estado=estado_memoria,
        permitir_ia_externa=permiso,
    )
    if respuesta.accion in TEMAS:
        estado_memoria["tema"] = respuesta.accion
    if respuesta.accion == "REVISAR_EXPEDIENTE":
        estado_memoria["expediente_id"] = respuesta.datos.get("expediente_id")
    elif respuesta.accion == "EXPEDIENTE_NO_DISPONIBLE":
        estado_memoria.pop("expediente_id", None)
    if respuesta.llm_usado and permiso:
        historial.extend(
            [
                NexusMensajeHistorial(autor="usuario", texto=datos.mensaje[:2000]),
                NexusMensajeHistorial(autor="nexus", texto=respuesta.respuesta[:2000]),
            ]
        )
        estado_memoria["dialogo"] = [item.model_dump() for item in historial[-6:]]
    memoria.estado = estado_memoria
    respuesta.conversacion_id = memoria.id
    auditoria.registrar(
        session,
        auth.tenant_id,
        "NEXUS_CONSULTA",
        "nexus",
        auth.cuenta_id,
        {
            "actor": auth.codigo,
            "rol": auth.rol,
            "ruta": datos.ruta,
            "expediente_id": str(datos.expediente_id) if datos.expediente_id else None,
            "accion": respuesta.accion,
            "motor": respuesta.motor,
            "seccion": respuesta.seccion,
            "internet_usado": respuesta.internet_usado,
            "llm_usado": respuesta.llm_usado,
            "uso_llm": respuesta.datos.get("uso_llm"),
        },
    )
    session.commit()
    return respuesta
