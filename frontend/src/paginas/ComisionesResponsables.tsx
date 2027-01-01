import { rangoDelMes } from "./rangoDelMes";
import { useState } from "react";
import { usePeriodoPedidos } from "./ProduccionPedidos";

import { conParametros, enviarJson, useDatos } from "../api";
import { formatearMonto } from "../formato";
import type { FiltroOpcion, SesionActual } from "../tipos";

type Fila = {
  responsable_id: string;
  responsable_codigo: string;
  responsable_nombre: string;
  cliente_id: string;
  cliente_ruc: string;
  cliente_nombre: string;
  agente_retencion: boolean;
  produccion: string;
  porcentaje: string;
  porcentaje_personalizado: boolean;
  comision: string;
  pedido: string;
  exceso: string;
};
type Resumen = {
  desde: string;
  hasta: string;
  moneda: "PEN" | "USD";
  total_produccion: string;
  total_comisiones: string;
  filas: Fila[];
  detalle_historico_clientes?: Array<{ responsable_id: string; cliente_id: string; cliente_ruc: string; cliente_nombre: string; produccion: string; porcentaje: string; comision_referencial: string }>;
  total_pendiente_atribucion?: string;
  pendientes_atribucion?: Array<{ responsable_id: string; responsable: string; registros: number; produccion: string }>;
};
type EquipoPago = {
  gerentes: { gerente_id: string; gerente_codigo: string; gerente_nombre: string; produccion: string; comision: string }[];
  clientes: (Fila & { gerente_id: string })[];
  proveedores: { gerente_id: string; proveedor_id: string; gerente_nombre: string; ruc: string; razon_social: string; documentos: number; produccion: string }[];
};
const FILAS_RESUMIDAS = 8;

type Pago = {
  id: string;
  responsable_id: string;
  periodo_desde: string;
  periodo_hasta: string;
  moneda: string;
  produccion_total: string;
  comision_total: string;
  estado: string;
  fecha_pago: string | null;
  referencia_pago: string | null;
  abonado: string;
  saldo: string;
  fecha_reprogramada: string | null;
};
type Cambio = { fecha: string; datos: { actor?: string; anterior?: string; nuevo?: string; motivo?: string } };

function Historial({ fila }: { fila: Fila }) {
  const { datos, error } = useDatos<Cambio[]>(
    `/api/v1/pagos-responsables/comision/${fila.responsable_id}/${fila.cliente_id}/historial`,
  );
  return <div>
    <strong>Historial de modificaciones</strong>
    {error && <p role="alert">{error}</p>}
    {!datos?.length && <p>No hay modificaciones registradas.</p>}
    {(datos ?? []).map((c, i) => <p key={i}>
      {new Date(c.fecha).toLocaleString("es-PE")} · {c.datos.actor ?? "Sistema"}:
      {" "}{c.datos.anterior ?? "—"}% → {c.datos.nuevo ?? "—"}% · {c.datos.motivo ?? ""}
    </p>)}
  </div>;
}

export default function ComisionesResponsables({ sesion }: { sesion: SesionActual }) {
  const periodo = usePeriodoPedidos(true);
  const inicial = periodo.datos?.mes ? rangoDelMes(periodo.datos.mes) : { desde: "", hasta: "" };
  const [rango, setRango] = useState<{ desde: string; hasta: string } | null>(null);
  const { desde, hasta } = rango ?? inicial;
  const rangoValido = Boolean(desde && hasta && desde <= hasta);
  const [moneda, setMoneda] = useState<"PEN" | "USD">("PEN");
  const [responsableSeleccionado, setResponsableSeleccionado] = useState("");
  const [gerenteSeleccionado, setGerenteSeleccionado] = useState("");
  const [desglose, setDesglose] = useState<"CLIENTES" | "PROVEEDORES">("CLIENTES");
  const [verDetalle, setVerDetalle] = useState(false);
  const [accionPago, setAccionPago] = useState<"TOTAL" | "ADELANTO" | "POSTERGAR" | "">("");
  const [pagoSeleccionado, setPagoSeleccionado] = useState("");
  const { datos: responsablesActivos } = useDatos<FiltroOpcion[]>("/api/v1/pagos/responsables");
  const [editando, setEditando] = useState("");
  const [porcentaje, setPorcentaje] = useState("");
  const [motivo, setMotivo] = useState("");
  const [historial, setHistorial] = useState("");
  const [mensaje, setMensaje] = useState("");
  const [procesando, setProcesando] = useState(false);
  const [referenciaPago, setReferenciaPago] = useState("");
  const [comprobante, setComprobante] = useState<File | null>(null);
  const [montoAdelanto, setMontoAdelanto] = useState("");
  const [nuevaFecha, setNuevaFecha] = useState("");
  const [motivoReprogramacion, setMotivoReprogramacion] = useState("");
  const [movimientos, setMovimientos] = useState<Record<string, Array<{ id: string; fecha: string; monto: string; referencia: string }>>>({});
  const [fechaPago, setFechaPago] = useState(() => new Date().toLocaleDateString("en-CA"));
  const { datos, error, cargando, recargar } = useDatos<Resumen>(
    (sesion.rol !== "GERENTE" || responsableSeleccionado) && rangoValido ? conParametros("/api/v1/pagos-responsables/resumen", { desde, hasta, moneda }) : null,
  );
  const esGerente = sesion.rol === "GERENTE";
  const vistaResumida = (sesion.rol === "ADMINISTRADOR" || esGerente) && Boolean(responsableSeleccionado);
  const equipo = useDatos<EquipoPago>(vistaResumida && rangoValido
    ? conParametros("/api/v1/pagos-responsables/equipo-resumen", {
      desde, hasta, moneda, responsable_id: responsableSeleccionado,
    })
    : null);
  const pagos = useDatos<Pago[]>(sesion.rol !== "GERENTE" || responsableSeleccionado ? conParametros("/api/v1/pagos-responsables", { moneda_historial: moneda }) : null);
  const solicitudesCobro = useDatos<Array<{
    id: string; responsable_id: string; gerente_id: string; desde: string; hasta: string;
    moneda: string; produccion: string; comision: string; estado: string; observacion: string;
  }>>(sesion.rol !== "GERENTE" || responsableSeleccionado ? "/api/v1/pagos-responsables/solicitudes-cobro" : null);
  const solicitudesDelPeriodo = (solicitudesCobro.datos ?? []).filter(s =>
    s.estado === "SOLICITADA" && s.moneda === moneda &&
    s.desde >= desde && s.hasta <= hasta &&
    (!responsableSeleccionado || s.responsable_id === responsableSeleccionado)
  );
  const historialPagos = (pagos.datos ?? []).filter(p =>
    (!responsableSeleccionado || p.responsable_id === responsableSeleccionado) && p.moneda === moneda,
  );
  const pagosFiltrados = historialPagos.filter(p => p.periodo_desde >= desde && p.periodo_hasta <= hasta);
  const pagosPendientes = historialPagos
    .filter(p => p.estado !== "ANULADO" && p.estado !== "PAGADO" && Number(p.saldo) > 0)
    .sort((a, b) => a.periodo_desde.localeCompare(b.periodo_desde));
  const ultimoPago = historialPagos.filter(p => p.estado === "PAGADO")
    .sort((a, b) => b.periodo_hasta.localeCompare(a.periodo_hasta))[0];
  const filas = (datos?.filas ?? []).filter(f => !responsableSeleccionado || f.responsable_id === responsableSeleccionado);
  const clientesDetalle = vistaResumida && (esGerente || gerenteSeleccionado)
    ? (equipo.datos?.clientes ?? []).filter(fila => !gerenteSeleccionado || fila.gerente_id === gerenteSeleccionado)
    : filas;
  const proveedoresDetalle = (equipo.datos?.proveedores ?? []).filter(
    fila => !gerenteSeleccionado || fila.gerente_id === gerenteSeleccionado,
  );
  const muestraProveedores = vistaResumida && desglose === "PROVEEDORES";
  const totalDetalle = muestraProveedores ? proveedoresDetalle.length : clientesDetalle.length;
  const limiteDetalle = vistaResumida && !verDetalle ? FILAS_RESUMIDAS : totalDetalle;
  const detalleHistorico = (datos?.detalle_historico_clientes ?? []).filter(f => !responsableSeleccionado || f.responsable_id === responsableSeleccionado);
  const produccionResponsable = filas.reduce((total, f) => total + Number(f.produccion), 0);
  const comisionResponsable = filas.reduce((total, f) => total + Number(f.comision), 0);
  const produccionHistorica = detalleHistorico.reduce((total, f) => total + Number(f.produccion), 0);
  const comisionReferencial = detalleHistorico.reduce((total, f) => total + Number(f.comision_referencial), 0);
  const responsables = Array.from(
    new Map([
      ...(responsablesActivos ?? []).map((r): [string, string] => [r.id, r.nombre]),
      ...filas.map((f): [string, string] => [f.responsable_id, f.responsable_nombre]),
    ]).entries(),
  );
  const puedeProgramar = sesion.rol === "GERENTE";
  const puedePagar = sesion.rol === "GERENTE";
  const sinLiquidacion = datos && !error && !cargando && filas.some(fila =>
    Number(fila.comision) > 0 && !historialPagos.some(p =>
      p.estado !== "ANULADO" && p.responsable_id === fila.responsable_id &&
      p.periodo_desde <= hasta && p.periodo_hasta >= desde,
    ),
  );

  const incorporarHistoricos = async () => {
    if (!responsableSeleccionado || !window.confirm(
      "¿Confirmas que esta producción histórica corresponde a tu Gerencia? " +
      "La incorporación quedará auditada y no modificará facturas de otros Gerentes."
    )) return;
    setProcesando(true);
    setMensaje("");
    try {
      const resultado = await enviarJson<{ cantidad: number; produccion: string }>(
        "/api/v1/pagos-responsables/incorporar-historicos", "POST",
        { responsable_id: responsableSeleccionado, desde, hasta, moneda }
      );
      recargar();
      pagos.recargar();
      setMensaje(`Incorporadas ${resultado.cantidad} facturas por ${formatearMonto(moneda, resultado.produccion)}. Ya puedes programar la liquidación y decidir su pago.`);
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    } finally {
      setProcesando(false);
    }
  };

  const modificar = async (fila: Fila) => {
    setProcesando(true);
    setMensaje("");
    try {
      await enviarJson("/api/v1/pagos-responsables/comision", "PUT", {
        responsable_id: fila.responsable_id,
        cliente_id: fila.cliente_id,
        porcentaje: Number(porcentaje),
        motivo: motivo.trim(),
      });
      setEditando("");
      setMotivo("");
      recargar();
      setHistorial("");
      if (vistaResumida) equipo.recargar();
      setMensaje("Porcentaje actualizado y registrado en auditoría.");
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    } finally {
      setProcesando(false);
    }
  };

  const programar = async (responsableId: string) => {
    setProcesando(true);
    try {
      await enviarJson("/api/v1/pagos-responsables/programar", "POST", {
        responsable_id: responsableId, desde, hasta, moneda, observacion: null,
      });
      pagos.recargar();
      setMensaje("Liquidación de Responsable programada, pendiente de pago por Gerencia.");
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    } finally {
      setProcesando(false);
    }
  };
  const pagar = async (pagoId: string, accion: "TOTAL" | "ADELANTO") => {
    if (!referenciaPago.trim() || !fechaPago || !comprobante) {
      setMensaje("Indique fecha, referencia y adjunte el comprobante.");
      return;
    }
    if (accion === "ADELANTO" && !(Number(montoAdelanto) > 0)) {
      setMensaje("Indique el importe positivo del adelanto.");
      return;
    }
    setProcesando(true);
    try {
      const cuerpo = new FormData();
      cuerpo.set("accion", accion);
      cuerpo.set("fecha", fechaPago);
      cuerpo.set("referencia", referenciaPago.trim());
      cuerpo.set("comprobante", comprobante);
      if (accion === "ADELANTO") cuerpo.set("monto", montoAdelanto);
      const response = await fetch(`/api/v1/pagos-responsables/${pagoId}/abonar`, {
        method: "POST", credentials: "same-origin", body: cuerpo,
      });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(typeof error.detail === "string" ? error.detail : "Error al registrar abono");
      }
      pagos.recargar();
      setReferenciaPago("");
      setMontoAdelanto("");
      setComprobante(null);
      setMensaje("Movimiento registrado con comprobante y saldo actualizado.");
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    } finally {
      setProcesando(false);
    }
  };

  const anularProgramacion = async (pagoId: string) => {
    const motivo = window.prompt("Motivo para anular esta programación (mínimo 5 caracteres).")?.trim();
    if (!motivo || motivo.length < 5) return;
    setProcesando(true);
    try {
      await enviarJson(`/api/v1/pagos-responsables/${pagoId}/anular`, "POST", { motivo });
      setPagoSeleccionado("");
      pagos.recargar();
      setMensaje("Programación anulada. Puedes volver a calcular y programar el periodo.");
    } catch (error) {
      setMensaje(error instanceof Error ? error.message : String(error));
    } finally {
      setProcesando(false);
    }
  };

  const reprogramar = async (pagoId: string) => {
    if (!nuevaFecha || motivoReprogramacion.trim().length < 5) {
      setMensaje("Indique nueva fecha y motivo de al menos cinco caracteres.");
      return;
    }
    setProcesando(true);
    try {
      await enviarJson(`/api/v1/pagos-responsables/${pagoId}/reprogramar`, "POST", {
        fecha: nuevaFecha, motivo: motivoReprogramacion.trim(),
      });
      pagos.recargar();
      setMensaje("Fecha de pago reprogramada y registrada en auditoría.");
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    } finally {
      setProcesando(false);
    }
  };

  const verMovimientos = async (pagoId: string) => {
    const response = await fetch(`/api/v1/pagos-responsables/${pagoId}/movimientos`, {
      credentials: "same-origin",
    });
    if (!response.ok) {
      setMensaje("No se pudo consultar el historial de abonos.");
      return;
    }
    const datos = await response.json();
    setMovimientos(actual => ({ ...actual, [pagoId]: datos }));
  };

  return <>
    <h3>Producción y comisiones por Responsable</h3>
    <p className="tenue">
      Los importes se calculan a partir de los expedientes, según cliente receptor y
      periodo seleccionado. Los pedidos se comparan por meses comprendidos, incluso
      cuando el rango es parcial. Exceder un pedido genera aviso y no impide el pago.
    </p>
    <div className="filtros pagos-filtros-periodo">
      <label>Mes <input type="month" value={desde && hasta && desde.slice(0, 7) === hasta.slice(0, 7) ? desde.slice(0, 7) : ""}
        onChange={e => setRango(e.target.value ? rangoDelMes(e.target.value) : null)} /></label>
      <label>Desde <input type="date" value={desde} onChange={(e) => setRango({ desde: e.target.value, hasta })} /></label>
      <label>Hasta <input type="date" value={hasta} onChange={(e) => setRango({ desde, hasta: e.target.value })} /></label>
      <label>Moneda <select value={moneda} onChange={(e) => setMoneda(e.target.value as "PEN" | "USD")}>
        <option value="PEN">PEN</option><option value="USD">USD</option>
      </select></label>
      <label>Responsable activo
        <select aria-label="Seleccionar Responsable" value={responsableSeleccionado}
          onChange={e => {
            setResponsableSeleccionado(e.target.value);
            setGerenteSeleccionado("");
            setPagoSeleccionado("");
            setAccionPago("");
            setEditando("");
            setHistorial("");
            setDesglose("CLIENTES");
            setVerDetalle(false);
          }}>
          <option value="">{esGerente ? "Seleccione un Responsable" : "Todos los Responsables"}</option>
          {(responsablesActivos ?? []).map(r => <option key={r.id} value={r.id}>
            {r.codigo} · {r.nombre}
          </option>)}
        </select>
      </label>
      <button type="button" disabled={!periodo.datos?.mes || rango === null} onClick={() => setRango(null)}>Volver al mes activo</button>
    </div>
    {periodo.cargando && rango === null && <p>Cargando mes activo…</p>}
    {periodo.error && <p role="alert">{periodo.error} <button type="button" onClick={periodo.recargar}>Reintentar</button></p>}
    {!periodo.cargando && !rangoValido && <p role="alert">Elige un rango de fechas válido.</p>}
    {esGerente && !responsableSeleccionado && <p className="tenue">Seleccione un Responsable para consultar sus pagos y producción.</p>}
    {rangoValido && (!esGerente || responsableSeleccionado) && <>
    <section className="panel-configuracion" aria-label="Seguimiento de liquidaciones">
      <h5>Periodos pendientes de pago</h5>
      {pagos.cargando ? <p>Cargando liquidaciones…</p> : pagos.error
        ? <p role="alert">{pagos.error} <button type="button" onClick={pagos.recargar}>Reintentar</button></p>
        : pagos.datos && <>
          {pagosPendientes.length > 0 ? <ul>
            {pagosPendientes.map(p => <li key={p.id}>
              {responsables.find(([id]) => id === p.responsable_id)?.[1] ?? p.responsable_id}
              {" · "}{p.periodo_desde} al {p.periodo_hasta}
              {" · Saldo "}<strong>{formatearMonto(moneda, p.saldo)}</strong>{" "}
              <button type="button" onClick={() => {
                setRango({ desde: p.periodo_desde, hasta: p.periodo_hasta });
                setPagoSeleccionado("");
                setAccionPago("");
              }}>Ver liquidación</button>
            </li>)}
          </ul> : <p>{sinLiquidacion ? "Sin liquidaciones con saldo pendiente." : ultimoPago ? "Estamos al día en las liquidaciones registradas." : "Aún no hay liquidaciones registradas."}</p>}
          {pagosPendientes.length === 0 && ultimoPago && <p>
            Último periodo pagado · {ultimoPago.periodo_desde} al {ultimoPago.periodo_hasta}
          </p>}
          {sinLiquidacion && <p role="status">
            Periodo por liquidar · {desde} al {hasta}.
          </p>}
        </>}
    </section>
    {cargando && <p>Cargando producción…</p>}
    {error && <p role="alert">{error} <button type="button" onClick={recargar}>Reintentar</button></p>}
    {datos && !error && !cargando && <div className="pagos-tarjetas-periodo">
      <div className="tarjeta">
        <span>Producción total</span>
        <strong>{formatearMonto(moneda, responsableSeleccionado ? produccionResponsable : datos.total_produccion)}</strong>
      </div>
      <div className="tarjeta pagos-tarjeta-destacada">
        <span>Total a pagar por comisiones</span>
        <strong>{formatearMonto(moneda, responsableSeleccionado ? comisionResponsable : datos.total_comisiones)}</strong>
      </div>
      {responsableSeleccionado && <>
        <div className="tarjeta">
          <span>Producción atribuida al Responsable</span>
          <strong>{formatearMonto(moneda, produccionResponsable)}</strong>
        </div>
        <div className="tarjeta">
          <span>Comisión autorizada del Responsable</span>
          <strong>{formatearMonto(moneda, comisionResponsable)}</strong>
        </div>
      </>}
    </div>}
  {solicitudesDelPeriodo.length > 0 && <section className="panel-configuracion">
    <h4>Solicitudes de cobro recibidas de Responsables</h4>
    <p className="tenue">Son solicitudes informativas de cobro; no programan ni confirman el pago automáticamente.</p>
    {solicitudesDelPeriodo.map((s) => <p key={s.id}>
      {responsables.find((r) => r[0] === s.responsable_id)?.[1] ?? "Responsable"} · {s.desde}–{s.hasta} ·
      {" "}Producción {formatearMonto(moneda, s.produccion)} · Comisión solicitada {formatearMonto(moneda, s.comision)}
    </p>)}
  </section>}
    {sesion.rol === "GERENTE" && Number(datos?.total_pendiente_atribucion ?? 0) > 0 && <section className="panel-configuracion">
      <h4>Producción histórica pendiente de atribución</h4>
      <p className="tenue">Desglose referencial por cliente. Las comisiones mostradas aquí NO son saldos
        pagables hasta que el Gerente confirme que pertenecen a su Gerencia.</p>
      {responsableSeleccionado ? <>
        <div className="tabla-responsive"><table>
          <thead><tr><th>Cliente receptor</th><th>Producción acumulada</th><th>% comisión</th><th>Comisión referencial</th></tr></thead>
          <tbody>{detalleHistorico.map(f => <tr key={f.cliente_id}>
            <td>{f.cliente_nombre}<small className="bloque tenue">{f.cliente_ruc}</small></td>
            <td>{formatearMonto(moneda, f.produccion)}</td><td>{f.porcentaje}%</td>
            <td>{formatearMonto(moneda, f.comision_referencial)}</td>
          </tr>)}</tbody>
          <tfoot><tr><th>Total referencial</th><th>{formatearMonto(moneda, produccionHistorica)}</th><th>—</th>
            <th>{formatearMonto(moneda, comisionReferencial)}</th></tr></tfoot>
        </table></div>
        {produccionHistorica > 0 && <button disabled={procesando} onClick={() => void incorporarHistoricos()}>
          Incorporar a mi Gerencia para liquidar
        </button>}
      </> : <>
        <strong>{formatearMonto(moneda, datos?.total_pendiente_atribucion ?? "0")}</strong>
        <p className="tenue">Seleccione un Responsable para ver el detalle por cliente.</p>
      </>}
    </section>}
    {mensaje && <p role="status">{mensaje}</p>}
    {vistaResumida && <section className="panel-configuracion">
      <h4>{esGerente ? "Mi Gerencia" : "Gerentes vinculados al Responsable"}</h4>
      {equipo.cargando && <p role="status">Cargando Gerentes vinculados…</p>}
      {equipo.error && <p role="alert">{equipo.error} <button type="button" onClick={equipo.recargar}>Reintentar</button></p>}
      {equipo.datos?.gerentes.length === 0 && <p>{esGerente ? "Este Responsable no tiene vínculo activo con tu Gerencia." : "El Responsable no tiene Gerentes vinculados activos."}</p>}
      {esGerente && equipo.datos?.gerentes.map(g => <p key={g.gerente_id}>
        {g.gerente_codigo} · {g.gerente_nombre}
      </p>)}
      {!esGerente && Boolean(equipo.datos?.gerentes.length) && (
        <div className="tabla-responsive"><table>
          <thead><tr><th>Gerente</th><th>Producción</th><th>Comisión del Responsable</th></tr></thead>
          <tbody>{equipo.datos?.gerentes.map(g => <tr key={g.gerente_id}>
            <td>{g.gerente_codigo} · {g.gerente_nombre}</td>
            <td>{formatearMonto(moneda, g.produccion)}</td>
            <td>{formatearMonto(moneda, g.comision)}</td>
          </tr>)}</tbody>
        </table></div>
      )}
      {!esGerente && Boolean(equipo.datos?.gerentes.length) && <label>Gerencia
        <select value={gerenteSeleccionado} onChange={e => {
          setGerenteSeleccionado(e.target.value);
          setVerDetalle(false);
        }}>
          <option value="">Resumen del Responsable</option>
          {equipo.datos?.gerentes.map(g => <option key={g.gerente_id} value={g.gerente_id}>
            {g.gerente_codigo} · {g.gerente_nombre}
          </option>)}
        </select>
      </label>}
      <div className="acciones" aria-label="Desglose del Responsable">
        <button type="button" aria-pressed={desglose === "PROVEEDORES"} onClick={() => {
          setDesglose("PROVEEDORES"); setVerDetalle(false);
        }}>Proveedores</button>
        <button type="button" aria-pressed={desglose === "CLIENTES"} onClick={() => {
          setDesglose("CLIENTES"); setVerDetalle(false);
        }}>Clientes</button>
      </div>
    </section>}
    {muestraProveedores ? <div className="tabla-responsive"><table>
      <thead><tr><th>Proveedor</th><th>Gerente</th><th>Expedientes</th><th>Producción</th></tr></thead>
      <tbody>{proveedoresDetalle.slice(0, limiteDetalle).map(fila => <tr key={`${fila.gerente_id}:${fila.proveedor_id}`}>
        <td>{fila.razon_social}<small className="bloque tenue">{fila.ruc}</small></td>
        <td>{fila.gerente_nombre}</td><td>{fila.documentos}</td>
        <td>{formatearMonto(moneda, fila.produccion)}</td>
      </tr>)}</tbody>
    </table></div> :
    <div className="tabla-responsive"><table>
      <thead><tr>
        <th>Responsable</th><th>Empresa receptora / Cliente</th><th>Producción</th>
        <th>% Comisión</th><th>Agente de retención</th><th>Total comisión</th>
        <th>Pedido</th><th>Exceso</th><th>Acciones</th>
      </tr></thead>
      <tbody>{clientesDetalle.slice(0, limiteDetalle).map((fila) => {
        const llave = `${fila.responsable_id}:${fila.cliente_id}`;
        const editar = editando === llave;
        return <tr key={llave}>
          <td>{fila.responsable_codigo} · {fila.responsable_nombre}</td>
          <td>{fila.cliente_nombre}<small className="bloque tenue">{fila.cliente_ruc}</small></td>
          <td>{formatearMonto(moneda, fila.produccion)}</td>
          <td>{editar ? <>
            <input aria-label="Nuevo porcentaje" type="number" min="0" max="100" step="0.0001"
              value={porcentaje} onChange={(e) => setPorcentaje(e.target.value)} />
            <input aria-label="Motivo del cambio" placeholder="Motivo obligatorio"
              value={motivo} onChange={(e) => setMotivo(e.target.value)} />
          </> : `${fila.porcentaje}%`}</td>
          <td>{fila.agente_retencion ? "Sí" : "No"}</td>
          <td>{formatearMonto(moneda, fila.comision)}</td>
          <td>{formatearMonto(moneda, fila.pedido)}</td>
          <td>{Number(fila.exceso) > 0 ? `Excedido: ${formatearMonto(moneda, fila.exceso)}` : "—"}</td>
          <td>
            {editar ? <>
              <button disabled={procesando || motivo.trim().length < 5 || porcentaje === ""}
                onClick={() => void modificar(fila)}>Guardar</button>
              <button onClick={() => setEditando("")}>Cancelar</button>
            </> : <button onClick={() => {
              setEditando(llave); setPorcentaje(fila.porcentaje); setMotivo("");
            }}>Editar %</button>}
            {" "}
            <button onClick={() => setHistorial(historial === llave ? "" : llave)}>Historial</button>
            {historial === llave && <Historial fila={fila}/>}
          </td>
        </tr>;
      })}</tbody>
    </table></div>}
    {vistaResumida && !equipo.cargando && !equipo.error && totalDetalle === 0 && <p>Sin registros para esta selección.</p>}
    {vistaResumida && totalDetalle > FILAS_RESUMIDAS && <button type="button" onClick={() => setVerDetalle(!verDetalle)}>
      {verDetalle ? "Ver resumen" : `Ver las ${totalDetalle} filas`}
    </button>}
    {datos && !error && !cargando && puedeProgramar && responsables.filter(([id]) => !responsableSeleccionado || id === responsableSeleccionado).map(([id, nombre]) => {
      const f = filas.filter((fila) => fila.responsable_id === id);
      const produccion = f.reduce((total, fila) => total + Number(fila.produccion), 0);
      const comision = f.reduce((total, fila) => total + Number(fila.comision), 0);
      return <p key={id}>Responsable {nombre}: {formatearMonto(moneda, produccion)} de producción
        {" · "}{formatearMonto(moneda, comision)} de comisión
        {" "}<button disabled={procesando || f.length === 0} title={f.length === 0 ? "Sin producción atribuida en este periodo" : undefined} onClick={() => void programar(id)}>
          Programar liquidación
        </button>
      </p>;
    })}
    <h4>Pagos a Responsables</h4>
    <p className="resumen-carga">Saldo global de las liquidaciones: {formatearMonto(moneda, pagosFiltrados.reduce((a, p) => a + Number(p.saldo ?? (p.estado === "PAGADO" ? 0 : p.comision_total)), 0))}</p>
    {puedePagar && pagoSeleccionado && <div className="panel-configuracion">
      <h4>{accionPago === "TOTAL" ? "Pagar saldo completo" :
        accionPago === "ADELANTO" ? "Registrar pago parcial" : "Postergar pago"}</h4>
      {accionPago === "POSTERGAR" ? <div className="filtros">
        <label>Nueva fecha <input type="date" value={nuevaFecha} onChange={e => setNuevaFecha(e.target.value)} /></label>
        <label>Motivo <input value={motivoReprogramacion} onChange={e => setMotivoReprogramacion(e.target.value)}
          placeholder="Motivo de postergación" /></label>
        <button disabled={procesando || !nuevaFecha || motivoReprogramacion.trim().length < 5}
          onClick={() => void reprogramar(pagoSeleccionado)}>Confirmar postergación</button>
      </div> : <div className="filtros">
        <label>Fecha de pago <input type="date" value={fechaPago} onChange={e => setFechaPago(e.target.value)} /></label>
        <label>Referencia bancaria <input value={referenciaPago} onChange={e => setReferenciaPago(e.target.value)} /></label>
        <label>Voucher PDF/JPG/PNG <input type="file" accept=".pdf,.jpg,.jpeg,.png"
          onChange={e => setComprobante(e.target.files?.[0] ?? null)} /></label>
        {accionPago === "ADELANTO" && <label>Importe parcial
          <input type="number" min="0.01" max={pagosFiltrados.find(p => p.id === pagoSeleccionado)?.saldo}
            step="0.01" value={montoAdelanto} onChange={e => setMontoAdelanto(e.target.value)} />
        </label>}
        <button disabled={procesando || !comprobante || referenciaPago.trim().length < 4 ||
          (accionPago === "ADELANTO" && !(Number(montoAdelanto) > 0))}
          onClick={() => void pagar(pagoSeleccionado, accionPago === "TOTAL" ? "TOTAL" : "ADELANTO")}>
          Confirmar {accionPago === "TOTAL" ? "pago completo" : "pago parcial"}
        </button>
      </div>}
    </div>}
    <div className="tabla-responsive"><table>
      <thead><tr><th>Responsable</th><th>Periodo</th><th>Comisión</th>
        <th>Abonado</th><th>Saldo</th><th>Estado</th><th>Referencia</th><th>Acción</th></tr></thead>
      <tbody>{pagosFiltrados.map((p) => <tr key={p.id}>
        <td>{responsables.find(([id]) => id === p.responsable_id)?.[1] ?? p.responsable_id}</td>
        <td>{p.periodo_desde} al {p.periodo_hasta}</td>
        <td>{formatearMonto(p.moneda as "PEN" | "USD", p.comision_total)}</td>
        <td>{formatearMonto(p.moneda as "PEN" | "USD", p.abonado ?? "0")}</td>
        <td>{formatearMonto(p.moneda as "PEN" | "USD", p.saldo ?? p.comision_total)}</td>
        <td>{p.estado}{p.fecha_reprogramada ? ` · ${p.fecha_reprogramada}` : ""}</td>
        <td>{p.referencia_pago ?? "—"}</td>
        <td>
          {puedePagar && !["PAGADO", "ANULADO"].includes(p.estado) && <>
            <select aria-label={`Decidir pago de ${p.responsable_id}`}
              value={pagoSeleccionado === p.id ? accionPago : ""}
              onChange={e => {
                setPagoSeleccionado(p.id);
                setAccionPago(e.target.value as "TOTAL" | "ADELANTO" | "POSTERGAR" | "");
                setMontoAdelanto("");
                setMensaje("");
              }}>
              <option value="">Decidir pago</option>
              <option value="TOTAL">Pagar completo</option>
              <option value="ADELANTO">Pagar parcial</option>
              <option value="POSTERGAR">Postergar</option>
            </select>{" "}
          </>}
          {puedePagar && ["PROGRAMADO", "REPROGRAMADO"].includes(p.estado) &&
            Number(p.abonado ?? "0") === 0 && (
              <button type="button" disabled={procesando} onClick={() => void anularProgramacion(p.id)}>
                Anular programación
              </button>
            )}{" "}
          <button onClick={() => void verMovimientos(p.id)}>Movimientos</button>
          {(movimientos[p.id] ?? []).map(m => <div key={m.id}><a href={`/api/v1/pagos-responsables/${p.id}/movimientos/${m.id}/comprobante`} target="_blank" rel="noreferrer">{m.fecha} · {formatearMonto(p.moneda as "PEN" | "USD", m.monto)} · {m.referencia}</a></div>)}
        </td>
      </tr>)}</tbody>
    </table></div>
    </>}
  </>;
}
