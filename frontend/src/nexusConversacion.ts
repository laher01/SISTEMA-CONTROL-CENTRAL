import type { SesionActual } from "./tipos";

export function claveNexus(sesion: SesionActual): string {
  return "factcentral:nexus:" + JSON.stringify([
    sesion.rol, sesion.codigo, sesion.miembro_id, sesion.usuario_id, sesion.gestor_id,
  ]);
}

export function leerConversacion(clave: string, storage: Pick<Storage, "getItem">): string | null {
  try {
    const id = storage.getItem(clave);
    return id && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)
      ? id : null;
  } catch {
    return null;
  }
}

export function guardarConversacion(
  clave: string, id: string | null, storage: Pick<Storage, "setItem" | "removeItem">,
): void {
  try {
    if (id) storage.setItem(clave, id);
    else storage.removeItem(clave);
  } catch {
    // La memoria en la sesión React continúa aunque el navegador bloquee el almacenamiento.
  }
}
