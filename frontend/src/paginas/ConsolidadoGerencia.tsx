import { rangoDelMes } from "./rangoDelMes";
import { useState } from "react";

import { conParametros, useDatos } from "../api";
import { formatearMonto } from "../formato";
import EncabezadoOrden from "../componentes/EncabezadoOrden";
import { ordenarConsolidado, type FilaConsolidado } from "./ordenConsolidado";

type Resumen = { total: string; filas: FilaConsolidado[] };
type Moneda = "PEN" | "USD";

function limiteMes(fecha: Date) {
  const y = fecha.getFullYear();
  const m = String(fecha.getMonth() + 1).padStart(2, "0");
  const ultimo = String(new Date(y, fecha.getMonth() + 1, 0).getDate()).padStart(2, "0");
  return { desde: `${y}-${m}-01`, hasta: `${y}-${m}-${ultimo}` };
}

export default function ConsolidadoGerencia() {
  const hoy = new Date();
  const actual = limiteMes(hoy);
  const anterior = limiteMes(new Date(hoy.getFullYear(), hoy.getMonth() - 1, 1));
  const [grupo, setGrupo] = useState<"CLIENTE" | "RESPONSABLE">("CLIENTE");
  const [desde, setDesde] = useState(actual.desde);
  const [hasta, setHasta] = useState(actual.hasta);
  const [moneda, setMoneda] = useState<Moneda>("PEN");
  const [filtrado, setFiltrado] = useState(false);
  const [orden, setOrden] = useState("nombre");
  const cambiarOrden = (_clave: string, valor: string) => setOrden(valor);
  const rangoValido = Boolean(desde && hasta && desde <= hasta);
  const mensajeRango = rangoValido ? "" : "Seleccione un rango de fechas válido: Desde no puede ser posterior a Hasta.";
  const resumen = useDatos<Resumen>(rangoValido ? conParametros("/api/v1/pagos/consolidado", { desde, hasta, moneda, agrupar: grupo }) : null);
  const actualGlobal = useDatos<Resumen>(conParametros("/api/v1/pagos/consolidado", { ...actual, moneda, agrupar: grupo }));
  const anteriorGlobal = useDatos<Resumen>(conParametros("/api/v1/pagos/consolidado", { ...anterior, moneda, agrupar: grupo }));
  const filas = rangoValido ? (resumen.datos?.filas ?? []) : [];
  const totalPorTipo = (campo: "monto_tipo_a" | "monto_tipo_b") =>
    filas.reduce((centimos, fila) => centimos + Math.round(Number(fila[campo]) * 100), 0) / 100;
  return <section>
    <h3>Consolidado de compras</h3>
    <p className="tenue">Montos brutos de expedientes registrados. El total incluye los expedientes de proveedores sin clasificación.</p>
    <div className="acciones">
      <button className={grupo === "CLIENTE" ? "activo" : undefined} onClick={() => setGrupo("CLIENTE")}>Por clientes / receptores</button>
      <button className={grupo === "RESPONSABLE" ? "activo" : undefined} onClick={() => setGrupo("RESPONSABLE")}>Por responsables</button>
    </div>
    <div className="filtros">
      <label>Mes <input type="month" value={desde && hasta && desde.slice(0, 7) === hasta.slice(0, 7) ? desde.slice(0, 7) : ""}
        onChange={e => {
          if (!e.target.value) return;
          const rango = rangoDelMes(e.target.value);
          setDesde(rango.desde);
          setHasta(rango.hasta);
          setFiltrado(true);
        }} /></label>
      <label>Desde <input type="date" value={desde} onChange={e => { setDesde(e.target.value); setFiltrado(true); }} /></label>
      <label>Hasta <input type="date" value={hasta} onChange={e => { setHasta(e.target.value); setFiltrado(true); }} /></label>
      <label>Moneda <select value={moneda} onChange={e => setMoneda(e.target.value as Moneda)}>
        <option value="PEN">PEN</option><option value="USD">USD</option>
      </select></label>
      <button type="button" onClick={() => { setDesde(actual.desde); setHasta(actual.hasta); setFiltrado(false); }}>Restablecer meses</button>
    </div>
    <div className="tarjetas" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 13rem), 1fr))" }}>
      {rangoValido && !resumen.cargando && !resumen.error && resumen.datos && <>
        <div className="tarjeta"><strong>Total Tipo A</strong><span className="cifra">{formatearMonto(moneda, totalPorTipo("monto_tipo_a"))}</span></div>
        <div className="tarjeta"><strong>Total Tipo B</strong><span className="cifra">{formatearMonto(moneda, totalPorTipo("monto_tipo_b"))}</span></div>
      </>}
      {filtrado ? <div className="tarjeta"><strong>Rango seleccionado</strong><span className="cifra">{formatearMonto(moneda, rangoValido ? (resumen.datos?.total ?? "0") : "0")}</span></div> : <>
        <div className="tarjeta"><strong>Mes actual</strong><span className="cifra">{formatearMonto(moneda, actualGlobal.datos?.total ?? "0")}</span></div>
        <div className="tarjeta"><strong>Mes anterior</strong><span className="cifra">{formatearMonto(moneda, anteriorGlobal.datos?.total ?? "0")}</span></div>
      </>}
    </div>
    {!rangoValido && <p className="error" role="alert">{mensajeRango}</p>}
    {rangoValido && resumen.error && <p className="error">{resumen.error}</p>}
    {rangoValido && !resumen.cargando && !resumen.error && resumen.datos && resumen.datos.filas.length === 0 && <p className="tenue">No hay expedientes registrados para el periodo y la agrupación seleccionados.</p>}
    <div className="tabla-responsive"><table><thead><tr>
      <EncabezadoOrden campo="nombre" orden={orden} cambiar={cambiarOrden}>{grupo === "CLIENTE" ? "Cliente receptor" : "Responsable"}</EncabezadoOrden>
      <EncabezadoOrden campo="registros" orden={orden} cambiar={cambiarOrden}>Registros</EncabezadoOrden>
      <EncabezadoOrden campo="monto_tipo_a" orden={orden} cambiar={cambiarOrden} className="num">Tipo A</EncabezadoOrden>
      <EncabezadoOrden campo="monto_tipo_b" orden={orden} cambiar={cambiarOrden} className="num">Tipo B</EncabezadoOrden>
      <EncabezadoOrden campo="monto" orden={orden} cambiar={cambiarOrden} className="num">Producción del periodo</EncabezadoOrden>
    </tr></thead><tbody>{ordenarConsolidado(filas, orden).map(f => <tr key={f.id}>
      <td>{f.codigo} · {f.nombre}</td><td>{f.registros}</td>
      <td className="num">{formatearMonto(moneda, f.monto_tipo_a)}</td>
      <td className="num">{formatearMonto(moneda, f.monto_tipo_b)}</td>
      <td className="num">{formatearMonto(moneda, f.monto)}</td>
    </tr>)}</tbody></table></div>
  </section>;
}
