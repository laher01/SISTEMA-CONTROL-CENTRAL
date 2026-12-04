import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import ConsolidadoGerencia from "./ConsolidadoGerencia";

vi.mock("../api", () => ({
  conParametros: (ruta: string) => ruta,
  useDatos: () => ({
    datos: { total: "150.00", filas: [
      { id: "1", codigo: "20100000001", nombre: "Cliente", registros: 2, monto: "150.00", monto_tipo_a: "100.00", monto_tipo_b: "50.00" },
    ] },
    error: null, cargando: false,
  }),
}));

it("presenta tarjetas A/B y los cinco encabezados ordenables en la vista compartida", () => {
  const html = renderToStaticMarkup(createElement(ConsolidadoGerencia));
  expect(html).toContain("Total Tipo A");
  expect(html).toContain("Total Tipo B");
  expect(html.match(/class="encabezado-orden"/g)).toHaveLength(5);
  expect(html).toContain('aria-sort="ascending"');
  for (const titulo of ["Cliente receptor", "Registros", "Tipo A", "Tipo B", "Producción del periodo"]) {
    expect(html).toContain(titulo);
  }
});
