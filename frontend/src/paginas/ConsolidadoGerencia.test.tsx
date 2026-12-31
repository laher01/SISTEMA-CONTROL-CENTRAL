import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { rangoDelMes } from "./rangoDelMes";
import ConsolidadoGerencia from "./ConsolidadoGerencia";

vi.mock("../api", () => ({
  conParametros: (ruta: string) => ruta,
  useDatos: (ruta: string | null) => ({
    datos: ruta?.endsWith("/usuarios") ? [{ id: "u1", codigo: "USR01", nombre: "Usuario prueba" }] : { total: "150.00", filas: [
      { id: "1", codigo: "20100000001", nombre: "Cliente", registros: 2, monto: "150.00", monto_tipo_a: "100.00", monto_tipo_b: "50.00" },
    ] },
    error: null, cargando: false,
  }),
}));

it("presenta tarjetas A/B y los cinco encabezados ordenables en la vista compartida", () => {
  const html = renderToStaticMarkup(createElement(ConsolidadoGerencia));
  expect(html).toContain('type="month"');
  expect(html).toContain("Total Tipo A");
  expect(html).toContain("Todos los usuarios");
  expect(html).toContain("Usuario prueba");
  expect(html).toContain("Mostrar mes anterior");
  expect(html).not.toContain("<strong>Mes anterior</strong>");
  expect(html).toContain("Total Tipo B");
  expect(html.match(/class="encabezado-orden"/g)).toHaveLength(5);
  expect(html).toContain('aria-sort="ascending"');
  for (const titulo of ["Cliente receptor", "Registros", "Tipo A", "Tipo B", "Producción del periodo"]) {
    expect(html).toContain(titulo);
  }
});


it("convierte el mes seleccionado en el rango completo, incluso en febrero bisiesto", () => {
  expect(rangoDelMes("2026-11")).toEqual({ desde: "2026-11-01", hasta: "2026-11-30" });
  expect(rangoDelMes("2028-02")).toEqual({ desde: "2028-02-01", hasta: "2028-02-29" });
});
