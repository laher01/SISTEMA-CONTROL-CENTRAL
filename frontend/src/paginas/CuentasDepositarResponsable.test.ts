import { describe, expect, it } from "vitest";
import { centimos, saldoDistribucion } from "./CuentasDepositarResponsable";

describe("plan de depósitos", () => {
  it("resta importes del mes con exactitud de céntimos", () => {
    expect(saldoDistribucion("11576.54", ["5000.00", "3000", "3576.54"])).toEqual({
      asignado: 1157654, pendiente: 0,
    });
    expect(saldoDistribucion("36469.27", ["14152.96", "14613.09", "5135.29", "1397.26", "785.56", "385.11"])?.pendiente).toBe(0);
    expect(saldoDistribucion("365.27", ["0.10", "0.20", ""])).toEqual({
      asignado: 30, pendiente: 36497,
    });
  });
  it("detecta exceso y evita montos inválidos", () => {
    expect(saldoDistribucion("100.00", ["100.01"])?.pendiente).toBe(-1);
    for (const invalido of ["-1", "1.001", "Infinity", "1e3", "1000000000000"]) {
      expect(centimos(invalido)).toBeNull();
      expect(saldoDistribucion("100.00", [invalido])).toBeNull();
    }
  });
});
