import type { ReactNode } from "react";
import "./CeldaCpe.css";

export default function CeldaCpe({ estado, children }: { estado?: string | null; children?: ReactNode }) {
  if (estado === "VALIDO") {
    return <td className="cpe-celda"><span role="img" aria-label="CPE válido" title="CPE válido">✓</span></td>;
  }
  if (estado === "INVALIDO") {
    return <td className="cpe-celda"><span role="img" aria-label="CPE no válido" title="CPE no válido">X</span>{children && <div>{children}</div>}</td>;
  }
  return <td className="cpe-celda">{estado === "PENDIENTE" ? "Pendiente" : "—"}</td>;
}
