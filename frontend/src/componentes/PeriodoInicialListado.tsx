import type { ReactNode } from "react";
import { Navigate, useSearchParams } from "react-router-dom";

import { useDatos } from "../api";

const FILTROS_FECHA = ["mes", "dia", "fecha_emision", "fecha_desde", "fecha_hasta"];

export default function PeriodoInicialListado({ children }: { children: ReactNode }) {
  const [parametros] = useSearchParams();
  const periodoElegido = FILTROS_FECHA.some((clave) => parametros.has(clave));
  const periodo = useDatos<{ mes: string }>(
    periodoElegido ? null : "/api/v1/expedientes/periodo-inicial",
  );

  if (periodoElegido) return <>{children}</>;
  if (periodo.error) return <div>
    <p role="alert">{periodo.error}</p>
    <button type="button" onClick={periodo.recargar}>Reintentar</button>
  </div>;
  if (!periodo.datos) return <p role="status">Cargando período inicial…</p>;

  const siguiente = new URLSearchParams(parametros);
  siguiente.set("mes", periodo.datos.mes);
  return <Navigate to={{ search: siguiente.toString() }} replace />;
}
