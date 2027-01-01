"""Intenciones, memoria semántica y catálogo cerrado de herramientas de lectura."""

import re
import unicodedata
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.enums import EstadoDocumento, RolMiembro
from app.models import Documento, Expediente, Miembro, PerfilDocumentalNexus
from app.schemas import NexusChatOut
from app.security import ContextoAcceso
from app.services.ambito_gerencia import alcance_expedientes_gerente
from app.services.nexus_context import _seccion


def normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto.casefold())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", texto).split())


TEMAS = {
    "SALUDO": "nuestra presentación",
    "CONVERSAR": "conversar y conocer las capacidades de NEXUS",
    "CAPACIDADES": "las funciones de NEXUS",
    "TOTAL_COMPRAS_MES": "las compras del mes",
    "REVISAR_EXPEDIENTE": "los documentos de un expediente",
    "VERIFICAR_RUC": "la consulta de RUC",
    "EXPLICAR_PANTALLA": "la pantalla de FACT CENTRAL",
    "PROPONER_REVISION": "la revisión supervisada de pendientes",
    "PROPONER_COMPRAS": "la consulta supervisada de compras",
    "REVISAR_PENDIENTES": "los documentos pendientes",
    "APRENDIZAJE_DOCUMENTAL": "el aprendizaje documental",
    "RESPUESTA_CONTEXTUAL": "una conversación con el motor externo",
}


def previa(
    session: Session,
    auth: ContextoAcceso,
    texto: str,
    ruta: str,
    estado: dict[str, object],
) -> NexusChatOut | None:
    n = normalizar(texto)
    seccion = _seccion(urlsplit(ruta).path)

    def local(respuesta: str, accion: str, **datos: object) -> NexusChatOut:
        return NexusChatOut(
            respuesta=respuesta,
            accion=accion,
            motor="CONVERSACIONAL_LOCAL",
            seccion=seccion,
            datos=datos,
        )

    if n in {"olvida la conversacion", "nueva conversacion", "borra mi memoria"}:
        estado.clear()
        return local("De acuerdo, he reiniciado el contexto de esta conversación.", "REINICIAR")

    plan = estado.pop("plan", None)
    vigencia = estado.pop("plan_expira", None)
    if not isinstance(vigencia, str) or vigencia <= datetime.now(UTC).isoformat():
        plan = None
    if n in {"si", "si por favor", "confirmo", "adelante", "acepto", "de acuerdo", "hazlo"}:
        if plan == "REVISAR_PENDIENTES":
            return _pendientes(session, auth, seccion)
        if plan == "TOTAL_COMPRAS_MES":
            return local("Confirmación recibida.", "CONFIRMAR_COMPRAS")
        return local(
            "¿Qué quieres que haga? No hay ninguna acción pendiente de confirmación.", "ACLARAR"
        )
    if n in {"no", "no gracias", "cancelar", "cancela", "no lo hagas"}:
        return local("De acuerdo, no ejecutaré ninguna acción.", "CANCELAR")

    if n in {
        "hola",
        "hola nexus",
        "buenos dias",
        "buenas tardes",
        "buenas noches",
        "que tal como esta hoy",
        "que tal como estas hoy",
        "como estas",
        "que tal",
        "hola como estas",
        "hola nexus como estas",
    }:
        nombre = auth.nombre.strip().split(" ")[0]
        saludo = f"¡Hola, {nombre}!" if nombre else "¡Hola!"
        return local(
            f"{saludo} Soy NEXUS, tu asistente de FACT CENTRAL. Puedo ayudarte a consultar "
            "tus expedientes, revisar documentos y resolver dudas sobre el sistema. "
            "¿En qué necesitas ayuda?",
            "SALUDO",
        )
    if n in {
        "podemos hablar",
        "podemos conversar",
        "quiero hablar contigo",
        "quiero conversar",
        "hablemos",
        "conversemos",
        "puedo hablar contigo",
        "podemos hablar nexus",
        "puedes hablar conmigo",
        "podemos seguir conversando",
        "quisiera hablar contigo",
        "podemos continuar hablando",
        "quiero conversar un momento",
        "quiero conversar contigo",
        "estas ahi",
        "me escuchas",
    }:
        return local(
            "¡Claro que sí! Podemos conversar. Cuéntame qué tienes en mente; "
            "si necesitas consultar FACT CENTRAL, te ayudaré dentro de tu acceso.",
            "CONVERSAR",
        )
    if n in {"gracias", "muchas gracias", "perfecto gracias", "gracias nexus"}:
        return local("¡De nada! Aquí estoy si necesitas algo más.", "AGRADECIMIENTO")
    if n in {"adios", "hasta luego", "hasta manana", "buenas noches nexus"}:
        return local("Hasta luego. Cuando vuelvas podremos seguir trabajando.", "DESPEDIDA")
    if n in {
        "que puedes hacer",
        "que puedes hacer aqui",
        "como me puedes ayudar",
        "que sabes hacer",
        "que eres",
        "quien eres",
        "que es nexus",
    }:
        if auth.rol == RolMiembro.SECRETARIA:
            return local(
                "Puedo conversar contigo y explicar cómo funciona FACT CENTRAL y su "
                "aprendizaje documental. Para acceder a expedientes, registros o cifras, "
                "utiliza los módulos habilitados para tu rol de Secretaría. "
                "No ejecutaré modificaciones ni ampliaré tus permisos.",
                "CAPACIDADES",
            )
        return local(
            "Puedo consultar compras del mes, explicar tu pantalla, revisar faltantes de "
            "expedientes, buscar RUC e ítems, y revisar documentos pendientes con tu "
            "confirmación. También explico cómo aprende el extractor. No cambio pagos "
            "ni documentos por mi cuenta.",
            "CAPACIDADES",
        )
    if n in {
        "de que estabamos hablando",
        "que estabamos haciendo",
        "recuerdas lo anterior",
        "que te pregunte",
        "recuerdas nuestra conversacion",
    }:
        tema = TEMAS.get(str(estado.get("tema")))
        if tema:
            return local(
                f"En esta conversación estábamos tratando {tema}. ¿Continuamos?", "RECORDAR"
            )
        return local(
            "No tengo un tema anterior en esta conversación. ¿Por dónde empezamos?", "RECORDAR"
        )

    # Las solicitudes de mutación nunca llegan al modelo como si fueran herramientas.
    if not n.startswith(("como ", "explicame ", "que significa ", "por que ")) and (
        re.search(
            r"\b(reproces\w*|elimin\w*|borr\w*|anul\w*|modific\w*|"
            r"cambi\w*|aprob\w*|despleg\w*|integr\w*)\b",
            n,
        )
        or n.startswith(("paga ", "pagar ", "actualiza ", "actualizar "))
    ):
        return local(
            "No realizaré cambios automáticos en documentos, pagos ni configuración. "
            "Puedo ayudarte a revisar pendientes y explicar el procedimiento; "
            "los cambios se realizan en el módulo correspondiente con sus permisos.",
            "ACCION_RESTRINGIDA",
        )

    if any(
        frase in n
        for frase in (
            "como funciona la extraccion",
            "que es ocr",
            "como funciona el ocr",
            "por que no lee una factura",
        )
    ) or (
        ("aprend" in n or "plantilla" in n or "perfil documental" in n)
        and any(
            palabra in n
            for palabra in ("document", "factura", "formato", "plantilla", "perfil", "ocr")
        )
    ):
        return _aprendizaje(session, auth, seccion)

    if ("pendiente" in n or "necesitan atencion" in n) and any(
        palabra in n for palabra in ("document", "factura", "revisa", "expediente")
    ):
        return proponer("REVISAR_PENDIENTES", estado, seccion)
    return None


PLANES = {
    "REVISAR_PENDIENTES": (
        "PROPONER_REVISION",
        "Puedo consultar cuántos documentos pendientes de clasificación o relación tienes "
        "dentro de tu ámbito. No reprocesaré ni modificaré archivos. ¿Confirmas la revisión?",
    ),
    "TOTAL_COMPRAS_MES": (
        "PROPONER_COMPRAS",
        "Puedo consultar los totales de compras del mes dentro de tu ámbito, sin modificar "
        "datos. ¿Confirmas la consulta?",
    ),
}


def proponer(
    herramienta: str, estado: dict[str, object], seccion: str, *, llm: bool = False
) -> NexusChatOut | None:
    plan = PLANES.get(herramienta)
    if plan is None:
        return None
    accion, mensaje = plan
    estado["plan"] = herramienta
    estado["plan_expira"] = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    return NexusChatOut(
        respuesta=mensaje,
        accion=accion,
        seccion=seccion,
        motor="LLM_CONTEXTUAL" if llm else "CONVERSACIONAL_LOCAL",
        llm_usado=llm,
        datos={"confirmacion_pendiente": True, "herramienta": herramienta},
    )


def _pendientes(session: Session, auth: ContextoAcceso, seccion: str) -> NexusChatOut:
    # Mismo perímetro documental que la operación existente, cerrado para roles
    # no reconocidos y para actores sin identificador efectivo.
    filtros = [
        Documento.tenant_id == auth.tenant_id,
        Documento.deleted_at.is_(None),
        Documento.estado.in_(
            [EstadoDocumento.PENDIENTE_CLASIFICACION, EstadoDocumento.PENDIENTE_RELACION]
        ),
    ]
    if auth.rol == "GESTOR" and auth.gestor_id:
        filtros.append(Documento.gestor_id == auth.gestor_id)
    elif auth.rol == RolMiembro.USUARIO and auth.usuario_id:
        filtros.append(Documento.usuario_id == auth.usuario_id)
    elif auth.rol == RolMiembro.RESPONSABLE and auth.miembro_id:
        filtros.append(
            Documento.usuario_id.in_(
                select(Miembro.id).where(
                    Miembro.tenant_id == auth.tenant_id,
                    Miembro.responsable_id == auth.miembro_id,
                    Miembro.rol == RolMiembro.USUARIO,
                    Miembro.activo.is_(True),
                    Miembro.deleted_at.is_(None),
                )
            )
        )
    elif auth.rol == RolMiembro.GERENTE and auth.miembro_id:
        filtros.append(
            Documento.expediente.has(
                (Expediente.tenant_id == auth.tenant_id)
                & Expediente.deleted_at.is_(None)
                & alcance_expedientes_gerente(auth)
            )
        )
    elif auth.rol != RolMiembro.ADMINISTRADOR:
        return NexusChatOut(
            respuesta="No dispongo de un ámbito documental válido para esta revisión.",
            accion="SIN_AMBITO",
            motor="ESPECIALISTA_DOCUMENTAL",
            seccion=seccion,
        )
    filas = session.execute(
        select(Documento.estado, func.count(Documento.id))
        .where(*filtros)
        .group_by(Documento.estado)
    ).all()
    conteos = {str(estado): int(cantidad) for estado, cantidad in filas}
    clasificar = conteos.get(EstadoDocumento.PENDIENTE_CLASIFICACION, 0)
    relacionar = conteos.get(EstadoDocumento.PENDIENTE_RELACION, 0)
    return NexusChatOut(
        respuesta=f"Revisión completada: {clasificar + relacionar} documentos pendientes "
        f"en tu ámbito ({clasificar} por clasificar y {relacionar} por relacionar). "
        "No he modificado ningún archivo. Puedes revisarlos en Documentos pendientes.",
        accion="REVISAR_PENDIENTES",
        motor="ESPECIALISTA_DOCUMENTAL",
        seccion=seccion,
        datos={
            "clasificacion": clasificar,
            "relacion": relacionar,
            "total": clasificar + relacionar,
            "ejecucion": "SOLO_LECTURA",
        },
    )


def _aprendizaje(session: Session, auth: ContextoAcceso, seccion: str) -> NexusChatOut:
    respuesta = (
        "FACT CENTRAL clasifica los documentos, extrae campos mediante sus lectores y OCR, "
        "y verifica datos antes de relacionarlos. El extractor existente aprende perfiles "
        "estructurales de documentos del tenant "
        "a partir de confirmaciones administrativas de comprobantes distintos. "
        "Las reglas validadas se reutilizan con controles fiscales; si hay ambigüedad, "
        "el documento sigue pendiente de revisión. No aprende importes ni inventa valores."
    )
    datos: dict[str, object] = {}
    if auth.rol == RolMiembro.ADMINISTRADOR:
        filas = session.execute(
            select(PerfilDocumentalNexus.estado, func.count(PerfilDocumentalNexus.id))
            .where(PerfilDocumentalNexus.tenant_id == auth.tenant_id)
            .group_by(PerfilDocumentalNexus.estado)
        ).all()
        conteos = {str(estado): int(cantidad) for estado, cantidad in filas}
        datos["perfiles_por_estado_registrado"] = conteos
        respuesta += (
            f" En tu tenant hay {conteos.get('CANDIDATO', 0)} perfiles candidatos, "
            f"{conteos.get('VALIDADO', 0)} marcados como validados y "
            f"{conteos.get('BLOQUEADO', 0)} bloqueados. La vigencia de las evidencias "
            "se comprueba al reutilizarlos."
        )
    return NexusChatOut(
        respuesta=respuesta,
        accion="APRENDIZAJE_DOCUMENTAL",
        datos=datos,
        motor="ESPECIALISTA_DOCUMENTAL",
        seccion=seccion,
    )


def expediente_recordado(estado: dict[str, object]) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(estado.get("expediente_id")))
    except ValueError:
        return None
