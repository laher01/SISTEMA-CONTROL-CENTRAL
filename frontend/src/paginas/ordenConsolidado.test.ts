import { describe, expect, it } from "vitest";
import { ordenarConsolidado, type FilaConsolidado } from "./ordenConsolidado";

const filas: FilaConsolidado[] = [
  { id: "2", codigo: "R2", nombre: "Zeta", registros: 9, monto: "9.90", monto_tipo_a: "0", monto_tipo_b: "9.90" },
  { id: "1", codigo: "R1", nombre: "Álamo", registros: 100, monto: "100.01", monto_tipo_a: "100.01", monto_tipo_b: "0" },
];

describe("Orden del consolidado", () => {
  it.each([
    ["nombre", ["1", "2"]],
    ["registros", ["2", "1"]],
    ["monto", ["2", "1"]],
    ["monto_tipo_a", ["2", "1"]],
    ["monto_tipo_b", ["1", "2"]],
  ])("ordena %s en ambos sentidos sin alterar los datos", (campo, ids) => {
    expect(ordenarConsolidado(filas, campo).map(f => f.id)).toEqual(ids);
    expect(ordenarConsolidado(filas, `-${campo}`).map(f => f.id)).toEqual([...ids].reverse());
    expect(filas.map(f => f.id)).toEqual(["2", "1"]);
  });

  it("resuelve empates de manera estable y admite resultados vacíos", () => {
    const iguales = filas.map(f => ({ ...f, monto: "0.00" }));
    expect(ordenarConsolidado(iguales, "monto").map(f => f.id)).toEqual(["1", "2"]);
    expect(ordenarConsolidado(iguales, "-monto").map(f => f.id)).toEqual(["1", "2"]);
    expect(ordenarConsolidado([], "nombre")).toEqual([]);
  });
});
