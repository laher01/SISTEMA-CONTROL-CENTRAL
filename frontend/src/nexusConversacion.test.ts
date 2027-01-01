import { describe, expect, it } from "vitest";
import { claveNexus, guardarConversacion, leerConversacion } from "./nexusConversacion";
import type { SesionActual } from "./tipos";

const sesion: SesionActual = {
  rol: "USUARIO", codigo: "U01", nombre: "Prueba", miembro_id: "u1", usuario_id: "u1",
  gestor_id: null, cambio_clave_obligatorio: false, jerarquia: [],
};

describe("identificador privado de conversación", () => {
  it("no reutiliza la clave entre usuarios ni roles", () => {
    expect(claveNexus(sesion)).not.toBe(claveNexus({ ...sesion, rol: "ADMINISTRADOR" }));
    expect(claveNexus(sesion)).not.toBe(claveNexus({ ...sesion, usuario_id: "u2" }));
  });

  it("solo conserva el UUID del servidor", () => {
    const mapa = new Map<string, string>();
    const storage = {
      getItem: (k: string) => mapa.get(k) ?? null,
      setItem: (k: string, v: string) => { mapa.set(k, v); },
      removeItem: (k: string) => { mapa.delete(k); },
    };
    const clave = claveNexus(sesion);
    const id = "11111111-1111-4111-8111-111111111111";
    guardarConversacion(clave, id, storage);
    expect(leerConversacion(clave, storage)).toBe(id);
    expect(leerConversacion(claveNexus({ ...sesion, codigo: "U02" }), storage)).toBeNull();
    storage.setItem(clave, "texto privado o inválido");
    expect(leerConversacion(clave, storage)).toBeNull();
    guardarConversacion(clave, null, storage);
    expect(mapa.size).toBe(0);
  });
});
