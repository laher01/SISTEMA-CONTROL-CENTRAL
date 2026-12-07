from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from app.api.deps import AuthDep, SessionDep, SettingsDep
from app.models import (
    ConfiguracionAcceso,
    CorreoAutorizado,
    CuentaAcceso,
    Gestor,
    Miembro,
    SolicitudAcceso,
    Tenant,
)
from app.schemas import (
    CambioClaveIn,
    JerarquiaSesionOut,
    LoginIn,
    SesionOut,
    SolicitudAccesoIn,
    SolicitudAccesoOut,
)
from app.security import crear_sesion, hash_clave, revocar_sesion, verificar_clave
from app.services import auditoria
from app.tenant_host import tenant_de_host

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=SesionOut)
def login(
    datos: LoginIn,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
) -> SesionOut:
    tenant_host = tenant_de_host(request, session, settings)
    if datos.plataforma and tenant_host is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas")
    if (
        tenant_host is not None
        and datos.espacio
        and datos.espacio.strip().lower()
        not in {tenant_host.nombre.lower(), (tenant_host.codigo or "").lower()}
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas")
    espacio = (
        (tenant_host.codigo or tenant_host.nombre)
        if tenant_host
        else (datos.espacio or settings.tenant_default).strip()
    )
    if datos.plataforma:
        espacio = "PLATFORM"
    tenant_codigo = session.scalar(
        select(Tenant).where(func.upper(Tenant.codigo) == espacio.upper())
    )
    tenant_nombre = session.scalar(
        select(Tenant).where(func.lower(Tenant.nombre) == espacio.lower())
    )
    if (
        tenant_codigo is not None
        and tenant_nombre is not None
        and tenant_codigo.id != tenant_nombre.id
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas")
    tenant = tenant_codigo or tenant_nombre
    if tenant is None or tenant.estado != "ACTIVO":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas")

    config = session.scalar(
        select(ConfiguracionAcceso).where(ConfiguracionAcceso.tenant_id == tenant.id)
    )
    cuenta = session.scalar(
        select(CuentaAcceso).where(
            CuentaAcceso.tenant_id == tenant.id,
            or_(
                CuentaAcceso.login == datos.login.strip().upper(),
                func.lower(CuentaAcceso.email) == datos.login.strip().lower(),
            ),
            CuentaAcceso.deleted_at.is_(None),
            CuentaAcceso.activo.is_(True),
        )
    )
    if cuenta is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas")

    ahora = datetime.now(UTC)
    if cuenta.bloqueado_hasta is not None and cuenta.bloqueado_hasta > ahora:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Acceso temporalmente bloqueado por intentos fallidos",
        )

    if not verificar_clave(datos.clave, cuenta.password_hash):
        cuenta.intentos_fallidos += 1
        max_intentos = config.intentos_fallidos_max if config else 5
        if cuenta.intentos_fallidos >= max_intentos:
            minutos = config.bloqueo_minutos if config else 15
            cuenta.bloqueado_hasta = ahora + timedelta(minutes=minutos)
        session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas")

    if config and config.requiere_email_verificado and not cuenta.email_verificado:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "La cuenta requiere un correo verificado",
        )

    if tenant.estado_suscripcion(settings.hoy()) == "PRUEBA_VENCIDA":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "El período de prueba ha vencido")

    cuenta.intentos_fallidos = 0
    cuenta.bloqueado_hasta = None
    rol = _rol_de_cuenta(session, cuenta)
    if rol is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "La cuenta no tiene un rol activo")

    if datos.plataforma and rol != "SUPERADMIN":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas")

    horas_sesion = config.duracion_sesion_horas if config else settings.session_hours
    sesion, token = crear_sesion(session, cuenta, rol, horas_sesion)
    auditoria.registrar(
        session,
        cuenta.tenant_id,
        "SESION_INICIADA",
        "sesion",
        sesion.id,
        {"cuenta_id": str(cuenta.id), "rol": rol},
    )
    session.commit()
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        httponly=True,
        secure=True,
        samesite="strict",
        max_age=horas_sesion * 3600,
        path="/",
    )
    return _salida_sesion(session, cuenta, rol)


@router.get("/administracion-publica")
def administracion_publica(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, str | bool]:
    tenant = tenant_de_host(request, session, settings)
    if tenant is None:
        return {"por_subdominio": False, "nombre": "", "codigo": ""}
    return {
        "por_subdominio": True,
        "nombre": tenant.nombre,
        "codigo": tenant.codigo or "",
    }


@router.get("/acceso-publico")
def acceso_publico(
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, bool]:
    tenant = session.scalar(select(Tenant).where(Tenant.nombre == settings.tenant_default))
    if tenant is None:
        return {"registro_publico": False}
    config = session.scalar(
        select(ConfiguracionAcceso).where(ConfiguracionAcceso.tenant_id == tenant.id)
    )
    return {"registro_publico": bool(config and config.registro_publico)}


@router.post(
    "/solicitar-acceso",
    response_model=SolicitudAccesoOut,
    status_code=status.HTTP_201_CREATED,
)
def solicitar_acceso(
    datos: SolicitudAccesoIn,
    session: SessionDep,
    settings: SettingsDep,
) -> SolicitudAcceso:
    tenant = session.scalar(select(Tenant).where(Tenant.nombre == settings.tenant_default))
    if tenant is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Acceso no disponible")

    config = session.scalar(
        select(ConfiguracionAcceso).where(ConfiguracionAcceso.tenant_id == tenant.id)
    )
    if config is None or not config.registro_publico:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "La solicitud pública de acceso está desactivada",
        )

    email = datos.email.strip().lower()
    if "@" not in email:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Correo inválido")

    if config.solo_correos_autorizados:
        permitido = session.scalar(
            select(CorreoAutorizado.id).where(
                CorreoAutorizado.tenant_id == tenant.id,
                func.lower(CorreoAutorizado.email) == email,
                CorreoAutorizado.activo.is_(True),
            )
        )
        if permitido is None:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Este correo no está autorizado para solicitar acceso",
            )

    existente = session.scalar(
        select(SolicitudAcceso).where(
            SolicitudAcceso.tenant_id == tenant.id,
            func.lower(SolicitudAcceso.email) == email,
        )
    )
    if existente is not None:
        if existente.estado == "PENDIENTE":
            return existente
        raise HTTPException(status.HTTP_409_CONFLICT, "El correo ya tiene una solicitud resuelta")

    solicitud = SolicitudAcceso(
        tenant_id=tenant.id,
        email=email,
        nombre=datos.nombre.strip(),
        codigo_solicitado=datos.codigo_solicitado.strip().upper(),
        estado="PENDIENTE",
    )
    session.add(solicitud)
    session.commit()
    return solicitud


class PreferenciasVisualesIn(BaseModel):
    tema: str = "CLARO"
    color: str = "AZUL"
    densidad: str = "NORMAL"
    barra: str = "AUTOMATICO"


def _validar_apariencia(datos: PreferenciasVisualesIn) -> None:
    opciones = {
        "tema": {"CLARO", "OSCURO", "SISTEMA"},
        "color": {"AZUL", "VERDE", "VIOLETA", "GRIS", "NARANJA"},
        "densidad": {"COMPACTO", "NORMAL", "AMPLIO"},
        "barra": {"AUTOMATICO", "MANUAL"},
    }
    for campo, valores in opciones.items():
        if getattr(datos, campo) not in valores:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Opción visual inválida")


@router.get("/mi-apariencia", response_model=PreferenciasVisualesIn)
def leer_apariencia(contexto: AuthDep, session: SessionDep) -> PreferenciasVisualesIn:
    cuenta = session.get(CuentaAcceso, contexto.cuenta_id)
    if cuenta is None or cuenta.tenant_id != contexto.tenant_id or cuenta.deleted_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Cuenta no disponible")
    return PreferenciasVisualesIn.model_validate(cuenta.preferencias_visuales or {})


@router.put("/mi-apariencia", response_model=PreferenciasVisualesIn)
def guardar_apariencia(
    datos: PreferenciasVisualesIn, contexto: AuthDep, session: SessionDep
) -> PreferenciasVisualesIn:
    _validar_apariencia(datos)
    cuenta = session.get(CuentaAcceso, contexto.cuenta_id)
    if cuenta is None or cuenta.tenant_id != contexto.tenant_id or cuenta.deleted_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Cuenta no disponible")
    cuenta.preferencias_visuales = datos.model_dump()
    session.commit()
    return datos


@router.get("/me", response_model=SesionOut)
def me(contexto: AuthDep, session: SessionDep) -> SesionOut:
    """Reconstruye en cada consulta la jerarquía real del usuario autenticado."""
    cuenta = session.get(CuentaAcceso, contexto.cuenta_id)
    if cuenta is None or cuenta.tenant_id != contexto.tenant_id or cuenta.deleted_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sesión inválida")
    return _salida_sesion(session, cuenta, contexto.rol)


@router.post("/cambiar-clave", response_model=SesionOut)
def cambiar_clave(
    datos: CambioClaveIn,
    contexto: AuthDep,
    session: SessionDep,
) -> SesionOut:
    cuenta = session.get(CuentaAcceso, contexto.cuenta_id)
    if cuenta is None or not verificar_clave(datos.clave_actual, cuenta.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "La clave actual no es correcta")
    if datos.clave_actual == datos.clave_nueva:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "La nueva clave debe ser diferente")
    config = session.scalar(
        select(ConfiguracionAcceso).where(ConfiguracionAcceso.tenant_id == contexto.tenant_id)
    )
    if not _clave_valida(datos.clave_nueva, config):
        minimo = config.clave_min_longitud if config else 10
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"La nueva clave no cumple la política de seguridad (mínimo {minimo} caracteres)",
        )
    cuenta.password_hash = hash_clave(datos.clave_nueva)
    cuenta.cambio_clave_obligatorio = False
    auditoria.registrar(
        session,
        cuenta.tenant_id,
        "CLAVE_CAMBIADA",
        "cuenta_acceso",
        cuenta.id,
        {"cambio_obligatorio": contexto.cambio_clave_obligatorio},
    )
    session.commit()
    return SesionOut(
        rol=contexto.rol,
        codigo=contexto.codigo,
        nombre=contexto.nombre,
        miembro_id=contexto.miembro_id,
        gestor_id=contexto.gestor_id,
        usuario_id=contexto.usuario_id,
        cambio_clave_obligatorio=False,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> Response:
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        revocar_sesion(session, token)
        session.commit()
    response.delete_cookie(settings.session_cookie_name, path="/")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


def _rol_de_cuenta(session: SessionDep, cuenta: CuentaAcceso) -> str | None:
    if cuenta.gestor_id is not None:
        gestor = session.get(Gestor, cuenta.gestor_id)
        if gestor is None or gestor.deleted_at is not None:
            return None
        return "GESTOR"
    if cuenta.miembro_id is not None:
        miembro = session.get(Miembro, cuenta.miembro_id)
        if miembro is None or miembro.deleted_at is not None or not miembro.activo:
            return None
        return miembro.rol
    return None


def _cadena_de_responsabilidad(
    session: SessionDep,
    cuenta: CuentaAcceso,
    usuario: Miembro | None,
) -> list[JerarquiaSesionOut]:
    """Solo miembros ascendentes del mismo tenant; nunca extrapola por nombre."""
    cadena: list[JerarquiaSesionOut] = []
    visitados: set[object] = set()
    actual = usuario
    while actual is not None and actual.id not in visitados and len(cadena) < 8:
        visitados.add(actual.id)
        if actual.tenant_id != cuenta.tenant_id or actual.deleted_at is not None:
            break
        cadena.append(
            JerarquiaSesionOut(rol=actual.rol, codigo=actual.codigo, nombre=actual.nombre)
        )
        if actual.responsable_id is None:
            break
        actual = session.get(Miembro, actual.responsable_id)
    return cadena


def _salida_sesion(session: SessionDep, cuenta: CuentaAcceso, rol: str) -> SesionOut:
    if cuenta.gestor_id is not None:
        gestor = session.get(Gestor, cuenta.gestor_id)
        if gestor is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Gestor no disponible")
        usuario = session.get(Miembro, gestor.usuario_id) if gestor.usuario_id else None
        return SesionOut(
            rol=rol,
            codigo=gestor.codigo,
            nombre=gestor.nombre,
            miembro_id=None,
            gestor_id=gestor.id,
            usuario_id=gestor.usuario_id,
            jerarquia=_cadena_de_responsabilidad(session, cuenta, usuario),
            cambio_clave_obligatorio=cuenta.cambio_clave_obligatorio,
        )
    miembro = session.get(Miembro, cuenta.miembro_id)
    if miembro is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Miembro no disponible")
    return SesionOut(
        rol=rol,
        codigo=miembro.codigo,
        nombre=miembro.nombre,
        miembro_id=miembro.id,
        gestor_id=None,
        usuario_id=miembro.id if miembro.rol == "USUARIO" else None,
        jerarquia=_cadena_de_responsabilidad(session, cuenta, miembro)
        if miembro.rol == "USUARIO"
        else [],
        cambio_clave_obligatorio=cuenta.cambio_clave_obligatorio,
        es_administracion_demo=bool(
            (tenant := session.get(Tenant, cuenta.tenant_id))
            and tenant.origen_alta == "DEMO_AUTORIZADA"
        ),
    )


def _clave_valida(clave: str, config: ConfiguracionAcceso | None = None) -> bool:
    minimo = config.clave_min_longitud if config else 10
    requiere_letra = config.clave_requiere_letra if config else True
    requiere_numero = config.clave_requiere_numero if config else True
    if len(clave) < minimo:
        return False
    if requiere_letra and not any(c.isalpha() for c in clave):
        return False
    return not requiere_numero or any(c.isdigit() for c in clave)
