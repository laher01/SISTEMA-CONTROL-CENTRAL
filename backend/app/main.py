from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import (
    administraciones,
    alertas,
    asignaciones_emisores,
    auth,
    chat,
    comisiones,
    configuracion,
    configuracion_acceso,
    contabilidad_items,
    contabilidad_items_catalogo,
    correo,
    dashboard,
    depositos_responsable,
    documentos,
    empresas,
    expedientes,
    gerencias,
    gestores,
    mantenimiento,
    mensajes_alerta,
    miembros,
    nexus,
    pagina_web,
    pagos,
    pagos_documentales,
    pagos_gestores,
    pagos_responsables,
    produccion,
    registros,
    responsable,
    solicitudes_carga_emisor,
    solicitudes_retiro_misd,
)
from app.core.config import get_settings

app = FastAPI(
    title="FACT CENTRAL",
    description="MVP: ingesta documental, expedientes digitales y alertas tributarias.",
    version="0.1.0",
)

cors_origins = get_settings().cors_origins
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

api = APIRouter(prefix="/api/v1")
api.include_router(auth.router)
for modulo in (
    administraciones,
    asignaciones_emisores,
    solicitudes_carga_emisor,
    solicitudes_retiro_misd,
    correo,
    documentos,
    chat,
    comisiones,
    contabilidad_items,
    contabilidad_items_catalogo,
    expedientes,
    registros,
    empresas,
    miembros,
    gestores,
    gerencias,
    alertas,
    mensajes_alerta,
    nexus,
    dashboard,
    produccion,
    pagos,
    pagos_documentales,
    pagos_gestores,
    pagos_responsables,
    responsable,
    depositos_responsable,
    configuracion,
    configuracion_acceso,
    pagina_web,
    mantenimiento,
):
    api.include_router(modulo.router)
app.include_router(api)


@app.get("/health", tags=["sistema"])
def health() -> dict[str, str]:
    return {"status": "ok"}
