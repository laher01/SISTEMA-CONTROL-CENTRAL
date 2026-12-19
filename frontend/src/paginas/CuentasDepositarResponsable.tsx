import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { conParametros, enviarJson, useDatos } from "../api";
import { formatearMonto } from "../formato";
import "./cuentasDepositarResponsable.css";

type Moneda = "PEN" | "USD";
type Cuenta = {
  banco: string;
  titular: string;
  tipo: "AHORROS" | "CORRIENTE" | "OTRA";
  numero: string;
  cci: string;
  monto: string;
};
type Beneficiario = {
  id: string; codigo: string; nombre: string; total: string;
  version: number; sugeridas: boolean; cuentas: Cuenta[]; asignado: string; pendiente: string;
};
type Resumen = {
  mes: string; moneda: Moneda; comision_cobrar: string | null;
  pagos_programados: string; pagos_confirmados: string; diferencia_estimada: string | null;
  responsable: Beneficiario; usuarios: Beneficiario[];
};
const API = "/api/v1/responsable/cuentas-depositar";
const nuevaCuenta = (): Cuenta => ({
  banco: "", titular: "", tipo: "AHORROS", numero: "", cci: "", monto: "",
});

// Los importes válidos se convierten a céntimos antes de operar. El backend
// vuelve a comprobar con Decimal, contra los saldos vigentes.
export function centimos(valor: string): number | null {
  if (!/^\d{1,12}(\.\d{1,2})?$/.test(valor)) return null;
  const [entero, decimales = ""] = valor.split(".");
  return Number(entero) * 100 + Number(decimales.padEnd(2, "0"));
}
export function saldoDistribucion(total: string, montos: string[]) {
  const limite = centimos(total);
  const importes = montos.map((monto) => centimos(monto || "0"));
  if (limite === null || importes.some((monto) => monto === null)) return null;
  const asignado = importes.reduce<number>((suma, monto) => suma + (monto ?? 0), 0);
  return { asignado, pendiente: limite - asignado };
}
const mesActual = () => new Date().toLocaleDateString("sv-SE", { timeZone: "America/Lima" }).slice(0, 7);

function EditorCuentas({ fila, moneda, mes, recargar, bloqueado }: {
  fila: Beneficiario; moneda: Moneda; mes: string; recargar: () => void; bloqueado: boolean;
}) {
  const [cuentas, setCuentas] = useState<Cuenta[]>(fila.cuentas);
  const [guardando, setGuardando] = useState(false);
  const [mensaje, setMensaje] = useState("");
  const [error, setError] = useState("");
  const [editando, setEditando] = useState(fila.version === 0);
  const saldo = saldoDistribucion(fila.total, cuentas.map((cuenta) => cuenta.monto));
  const actualizar = (indice: number, cambio: Partial<Cuenta>) => {
    setMensaje(""); setError("");
    setCuentas((actual) => actual.map((cuenta, i) => i === indice ? { ...cuenta, ...cambio } : cuenta));
  };
  const guardar = async (evento: React.FormEvent<HTMLFormElement>) => {
    evento.preventDefault();
    if (bloqueado || !saldo || saldo.pendiente < 0 || guardando) return;
    setGuardando(true); setError(""); setMensaje("");
    try {
      await enviarJson(conParametros(API + "/" + fila.id, { mes, moneda }), "PUT", {
        version: fila.version,
        cuentas: cuentas.map((cuenta) => ({ ...cuenta, monto: cuenta.monto || "0.00" })),
      });
      setEditando(false);
      setMensaje("Distribución guardada. No se ha efectuado ningún depósito.");
      recargar();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setGuardando(false);
    }
  };
  return <section className="panel-configuracion deposito-beneficiario">
    <header className="deposito-encabezado">
      <div><h3>{fila.codigo} · {fila.nombre}</h3><span className="tenue">Monto a distribuir</span></div>
      <strong className="deposito-importe">{formatearMonto(moneda, fila.total)}</strong>
    </header>
    <div className="deposito-totales">
      <div><span>Asignado{editando ? " (borrador)" : ""}</span><strong>{saldo ? formatearMonto(moneda, saldo.asignado / 100) : "—"}</strong></div>
      <div><span>Por asignar</span><strong>{saldo ? formatearMonto(moneda, Math.max(0, saldo.pendiente) / 100) : "—"}</strong></div>
    </div>
    {saldo && saldo.pendiente < 0 && <p role="alert" className="deposito-error">Exceso de asignación: {formatearMonto(moneda, -saldo.pendiente / 100)}. Ajuste los importes antes de guardar.</p>}
    {fila.sugeridas && <p className="tenue">Cuentas sugeridas del último mes registrado; confirme sus datos y asigne los importes de este mes.</p>}
    {!editando ? <>
      {cuentas.length === 0 && <p className="tenue">Sin cuentas asignadas.</p>}
      {cuentas.map((cuenta, i) => <div className="deposito-cuenta-lectura" key={i}>
        <div><strong>{cuenta.banco} · {cuenta.tipo}</strong><span>{cuenta.titular}</span><span>Cuenta: {cuenta.numero}</span>{cuenta.cci && <span>CCI: {cuenta.cci}</span>}</div>
        <strong>{formatearMonto(moneda, cuenta.monto || "0")}</strong>
      </div>)}
      <button type="button" disabled={bloqueado} onClick={() => setEditando(true)}>{cuentas.length ? "Editar distribución" : "Asignar cuenta"}</button>
    </> : <form onSubmit={(evento) => void guardar(evento)}>
      {cuentas.length === 0 && <p className="tenue">Sin cuentas asignadas. Agregue una cuenta para este beneficiario.</p>}
      {cuentas.map((cuenta, i) => <fieldset key={i} className="deposito-cuenta" disabled={guardando || bloqueado}>
        <legend>Cuenta {i + 1}</legend>
        <label>Banco<input required maxLength={120} value={cuenta.banco} onChange={(e) => actualizar(i, { banco: e.target.value })} placeholder="Banco" /></label>
        <label>Titular<input required maxLength={120} value={cuenta.titular} onChange={(e) => actualizar(i, { titular: e.target.value })} /></label>
        <label>Tipo de cuenta<select value={cuenta.tipo} onChange={(e) => actualizar(i, { tipo: e.target.value as Cuenta["tipo"] })}><option value="AHORROS">Ahorros</option><option value="CORRIENTE">Corriente</option><option value="OTRA">Otra</option></select></label>
        <label>Número de cuenta<input required inputMode="numeric" pattern={String.raw`[0-9 \-]{4,34}`} maxLength={34} value={cuenta.numero} onChange={(e) => actualizar(i, { numero: e.target.value })} /></label>
        <label>CCI (opcional)<input inputMode="numeric" pattern="[0-9]{20}" maxLength={20} value={cuenta.cci} onChange={(e) => actualizar(i, { cci: e.target.value })} /></label>
        <label>Monto a depositar<input type="number" min="0" step="0.01" value={cuenta.monto} onChange={(e) => actualizar(i, { monto: e.target.value })} placeholder="0.00" /></label>
        <div className="deposito-acciones">
          <button type="button" disabled={!saldo || saldo.pendiente <= 0} onClick={() => {
            if (saldo) actualizar(i, { monto: (((centimos(cuenta.monto || "0") ?? 0) + saldo.pendiente) / 100).toFixed(2) });
          }}>Asignar restante</button>
          <button type="button" onClick={() => setCuentas((actual) => actual.filter((_, indice) => indice !== i))}>Quitar cuenta</button>
        </div>
      </fieldset>)}
      <div className="deposito-acciones">
        <button type="button" disabled={guardando || bloqueado || cuentas.length >= 20} onClick={() => setCuentas((actual) => [...actual, nuevaCuenta()])}>+ Agregar cuenta</button>
        <button type="submit" disabled={guardando || bloqueado || !saldo || saldo.pendiente < 0}>{guardando ? "Guardando…" : "Guardar distribución"}</button>
        {fila.version > 0 && <button type="button" disabled={guardando || bloqueado} onClick={() => { setCuentas(fila.cuentas); setError(""); setEditando(false); }}>Cancelar edición</button>}
      </div>
    </form>}
    {error && <p role="alert">{error}</p>}
    {mensaje && <p role="status">{mensaje}</p>}
  </section>;
}

export default function CuentasDepositarResponsable() {
  const [parametros, setParametros] = useSearchParams();
  const paramMes = parametros.get("mes") ?? "";
  const mes = /^\d{4}-(0[1-9]|1[0-2])$/.test(paramMes) ? paramMes : mesActual();
  const moneda: Moneda = parametros.get("moneda") === "USD" ? "USD" : "PEN";
  const [vista, setVista] = useState<"RESPONSABLE" | "USUARIOS">("RESPONSABLE");
  const { datos, error, cargando, recargar } = useDatos<Resumen>(conParametros(API, { mes: mes + "-01", moneda }));
  const cambiar = (nuevoMes: string, nuevaMoneda: Moneda) => setParametros({ mes: nuevoMes, moneda: nuevaMoneda });
  const fmt = (monto: string | null) => monto === null ? "No disponible" : formatearMonto(moneda, monto);
  const bloqueado = cargando || !!error;
  const usuariosVigentes = datos?.usuarios.filter((u) => Number(u.total) > 0) ?? [];
  const usuariosSinSaldo = datos?.usuarios.filter((u) => Number(u.total) === 0) ?? [];
  const totalUsuarios = usuariosVigentes.reduce((total, u) => total + (centimos(u.asignado) ?? 0), 0);
  return <div className="depositos-responsable">
    <h2>Cuentas a depositar</h2>
    <p className="tenue">Distribuya por cuenta bancaria las liquidaciones del mes. Guardar una distribución no confirma ni realiza pagos.</p>
    <div className="filtros">
      <label>Mes<input type="month" value={mes} onChange={(e) => { if (e.target.value) cambiar(e.target.value, moneda); }} /></label>
      <label>Moneda<select value={moneda} onChange={(e) => cambiar(mes, e.target.value as Moneda)}><option value="PEN">Soles</option><option value="USD">Dólares</option></select></label>
      <button type="button" onClick={recargar} disabled={cargando}>Actualizar</button>
    </div>
    <nav className="filtros" aria-label="Beneficiarios de depósitos">
      <button type="button" aria-pressed={vista === "RESPONSABLE"} onClick={() => setVista("RESPONSABLE")}>Responsable</button>
      <button type="button" aria-pressed={vista === "USUARIOS"} onClick={() => setVista("USUARIOS")}>Usuarios</button>
    </nav>
    {cargando && <p role="status">Cargando liquidaciones del mes…</p>}
    {error && <p role="alert">{error}</p>}
    {datos && <>
      <div className="deposito-resumen">
        <div className="tarjeta"><span>Comisión a cobrar</span><strong>{fmt(datos.comision_cobrar)}</strong></div>
        <div className="tarjeta"><span>Pagos a usuarios programados</span><strong>{fmt(datos.pagos_programados)}</strong></div>
        <div className="tarjeta"><span>Pagos a usuarios confirmados</span><strong>{fmt(datos.pagos_confirmados)}</strong></div>
        <div className="tarjeta"><span>Neto estimado del Responsable</span><strong>{fmt(datos.diferencia_estimada)}</strong></div>
      </div>
      <p className="tenue">Usuarios activos del equipo. Mes según fecha de fin de la liquidación; el neto estimado incluye los pagos programados y confirmados, y usa el cálculo vigente de Cobros de todos los gerentes vinculados. No representa caja disponible ni cobros efectuados.</p>
      {vista === "RESPONSABLE" && <>
        {datos.comision_cobrar === null && <p role="alert">No hay gerentes activos vinculados para estimar el monto del Responsable.</p>}
        <EditorCuentas key={`${mes}-${moneda}-${datos.responsable.id}-${datos.responsable.version}`} fila={datos.responsable} moneda={moneda} mes={datos.mes} recargar={recargar} bloqueado={bloqueado || datos.comision_cobrar === null} />
      </>}
      {vista === "USUARIOS" && <>
        <div className="deposito-totales">
          <div><span>Total programado</span><strong>{fmt(datos.pagos_programados)}</strong></div>
          <div><span>Total asignado</span><strong>{formatearMonto(moneda, totalUsuarios / 100)}</strong></div>
          <div><span>Diferencia por asignar</span><strong>{formatearMonto(moneda, ((centimos(datos.pagos_programados) ?? 0) - totalUsuarios) / 100)}</strong></div>
        </div>
        {usuariosVigentes.length === 0 && <p>No hay liquidaciones de Usuarios programadas para este mes y moneda.</p>}
        {usuariosVigentes.map((fila) => <EditorCuentas key={`${mes}-${moneda}-${fila.id}-${fila.version}`} fila={fila} moneda={moneda} mes={datos.mes} recargar={recargar} bloqueado={bloqueado} />)}
        {usuariosSinSaldo.length > 0 && <section className="panel-configuracion">
          <h3>Planes sin saldo pendiente</h3>
          <p className="tenue">Las liquidaciones ya no están programadas. Se conserva la distribución del mes como referencia; no vuelva a depositar con ella.</p>
          {usuariosSinSaldo.map((fila) => <p key={fila.id}>{fila.codigo} · {fila.nombre} · Plan anterior: {fmt(fila.asignado)}</p>)}
        </section>}
      </>}
    </>}
  </div>;
}
