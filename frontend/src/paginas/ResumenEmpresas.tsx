import { useState, type CSSProperties } from "react";

import { enviarJson, useDatos } from "../api";
import DocumentosEmpresa from "../componentes/DocumentosEmpresa";
import { formatearFecha, formatearMonto } from "../formato";
import type { SesionActual } from "../tipos";

type Fila = {
  empresa_id: string; ruc: string; razon_social: string; moneda: "PEN" | "USD";
  expedientes: number; total: string; fecha_inicio_actividades: string | null;
};
type Resumen = { proveedores: Fila[]; clientes: Fila[] };
type UsuarioEquipo = { id: string; codigo?: string; nombre: string };
type GestorEquipo = { id: string; usuario_id: string; codigo: string; nombre: string };

export default function ResumenEmpresas({
  rol, documentosHabilitados,
}: { rol: SesionActual["rol"]; documentosHabilitados: boolean }) {
  const puedeActualizarFecha = rol === "ADMINISTRADOR";
  const [seleccionadas, setSeleccionadas] = useState<Set<string>>(new Set());
  const [actualizando, setActualizando] = useState(false);
  const [resultadoFechas, setResultadoFechas] = useState("");
  const esResponsable = rol === "RESPONSABLE";
  const filtrarUsuario = ["ADMINISTRADOR", "SECRETARIA", "GERENTE", "RESPONSABLE"].includes(rol);
  const filtrarGestor = filtrarUsuario || rol === "USUARIO";
  const [pestana, setPestana] = useState<"proveedores" | "clientes">("proveedores");
  const [desde, setDesde] = useState("");
  const [hasta, setHasta] = useState("");
  const [mes, setMes] = useState("");
  const [moneda, setMoneda] = useState("");
  const [buscar, setBuscar] = useState("");
  const [usuario, setUsuario] = useState("");
  const [gestor, setGestor] = useState("");
  const [empresaDetalle, setEmpresaDetalle] = useState<{ ruc: string; nombre: string; pestana: "proveedores" | "clientes" } | null>(null);
  const { datos: usuarios } = useDatos<UsuarioEquipo[]>(esResponsable ? "/api/v1/miembros/mis-usuarios" : null);
  const { datos: gestores } = useDatos<GestorEquipo[]>(esResponsable ? "/api/v1/gestores" : null);
  const { datos: opciones } = useDatos<{ usuarios: UsuarioEquipo[]; gestores: UsuarioEquipo[] }>(
    filtrarGestor && !esResponsable ? "/api/v1/dashboard/opciones" : null,
  );
  const { datos: opcionesGestores } = useDatos<{ gestores: UsuarioEquipo[] }>(
    filtrarUsuario && !esResponsable && usuario
      ? "/api/v1/dashboard/opciones?usuario_id=" + encodeURIComponent(usuario)
      : null,
  );
  const usuariosVisibles = esResponsable ? usuarios ?? [] : opciones?.usuarios ?? [];
  const gestoresDelUsuario = esResponsable
    ? (gestores ?? []).filter((g) => !usuario || g.usuario_id === usuario)
    : (usuario ? opcionesGestores?.gestores : opciones?.gestores) ?? [];
  const params = new URLSearchParams();
  if (desde) params.set("fecha_desde", desde);
  if (hasta) params.set("fecha_hasta", hasta);
  if (moneda) params.set("moneda", moneda);
  if (filtrarUsuario && usuario) params.set("usuario_id", usuario);
  if (filtrarGestor && gestor) params.set("gestor_id", gestor);
  const url = "/api/v1/expedientes/resumen-empresas" + (params.size ? "?" + params.toString() : "");
  const { datos, error, cargando, recargar } = useDatos<Resumen>(url);
  const detalleParams = new URLSearchParams();
  if (empresaDetalle) detalleParams.set(empresaDetalle.pestana === "proveedores" ? "emisor_ruc" : "receptor_ruc", empresaDetalle.ruc);
  if (usuario) detalleParams.set("usuario_id", usuario);
  if (gestor) detalleParams.set("gestor_id", gestor);
  if (desde) detalleParams.set("fecha_desde", desde);
  if (hasta) detalleParams.set("fecha_hasta", hasta);
  const filas = (datos?.[pestana] ?? []).filter((fila) =>
    (fila.ruc + " " + fila.razon_social).toLocaleLowerCase("es").includes(buscar.trim().toLocaleLowerCase("es")),
  );
  const seleccionVisible = [...new Map(filas.filter((fila) => seleccionadas.has(fila.empresa_id))
    .map((fila) => [fila.empresa_id, fila])).values()];

  async function actualizarFechas(empresas: Fila[]) {
    setActualizando(true);
    setResultadoFechas("");
    let actualizadas = 0;
    let sinFecha = 0;
    let fallo = "";
    try {
      for (const empresa of empresas) {
        const respuesta = await enviarJson<{ fecha_inicio_actividades: string | null }>(
          `/api/v1/empresas/${empresa.empresa_id}/actualizar-fecha-inicio`, "POST",
        );
        if (respuesta.fecha_inicio_actividades) actualizadas++;
        else sinFecha++;
        setResultadoFechas(`${actualizadas + sinFecha} de ${empresas.length} consultadas…`);
      }
    } catch (error) {
      fallo = error instanceof Error ? error.message : "No se pudo consultar la fecha.";
    } finally {
      setResultadoFechas(`${actualizadas} actualizadas · ${sinFecha} sin fecha informada${fallo ? ` · ${fallo}` : ""}`);
      setActualizando(false);
      if (actualizadas) recargar();
    }
  }

  const empresasDistintas = new Set(filas.map((fila) => fila.empresa_id)).size;
  const expedientes = filas.reduce((total, fila) => total + fila.expedientes, 0);
  const periodo = mes || (desde || hasta ? (desde || "Inicio") + " → " + (hasta || "Hoy") : "Todo el historial");
  const resumenPorMoneda = filas.reduce<Record<string, { total: number; cantidad: number }>>((a, f) => {
    const previo = a[f.moneda] ?? { total: 0, cantidad: 0 };
    a[f.moneda] = { total: previo.total + Number(f.total), cantidad: previo.cantidad + f.expedientes };
    return a;
  }, {});
  const tarjeta: CSSProperties = { border: "1px solid #cbd5e1", borderRadius: 12, padding: 16, minWidth: 0 };
  return <section className="panel-configuracion" style={{ width: "100%", maxWidth: "none" }}>
    <h2>Resumen de empresas</h2>
    <p>Acumulados según los expedientes visibles para tu usuario y sus permisos.</p>
    <div className="acciones" role="tablist" aria-label="Empresas por función">
      <button type="button" role="tab" aria-selected={pestana === "proveedores"}
        onClick={() => { setPestana("proveedores"); setEmpresaDetalle(null); setSeleccionadas(new Set()); }}>Proveedores</button>
      <button type="button" role="tab" aria-selected={pestana === "clientes"}
        onClick={() => { setPestana("clientes"); setEmpresaDetalle(null); setSeleccionadas(new Set()); }}>Clientes</button>
    </div>
    {filtrarGestor && <div className="filtros">
      {filtrarUsuario && <label>{esResponsable ? "Usuario de mi equipo" : "Usuario"}
        <select value={usuario} onChange={(e) => { setUsuario(e.target.value); setGestor(""); }}>
          <option value="">{esResponsable ? "Todos mis Usuarios" : "Todos los Usuarios"}</option>
          {usuariosVisibles.map((u) => <option key={u.id} value={u.id}>{u.codigo ? u.codigo + " — " : ""}{u.nombre}</option>)}
        </select>
      </label>}
      <label>{rol === "USUARIO" ? "Gestor de mi equipo" : "Gestor"}
        <select value={gestor} onChange={(e) => setGestor(e.target.value)}>
          <option value="">Todos los Gestores</option>
          {gestoresDelUsuario.map((g) => <option key={g.id} value={g.id}>{g.codigo ? g.codigo + " — " : ""}{g.nombre}</option>)}
        </select>
      </label>
    </div>}
    <div className="filtros">
      <label>Buscar RUC o razón social
        <input type="search" aria-label="Buscar empresa por RUC o razón social" value={buscar}
          placeholder="RUC o empresa" onChange={(e) => setBuscar(e.target.value)} />
      </label>
      <label>Mes
        <input type="month" value={mes} onChange={(e) => {
          const m = e.target.value;
          setMes(m);
          if (!m) { setDesde(""); setHasta(""); return; }
          const [anio = 2000, numero = 1] = m.split("-").map(Number);
          setDesde(m + "-01");
          setHasta(new Date(Date.UTC(anio, numero, 0)).toISOString().slice(0, 10));
        }} />
      </label>
      <label>Desde
        <input type="date" value={desde} onChange={(e) => { setDesde(e.target.value); setMes(""); }} />
      </label>
      <label>Hasta
        <input type="date" value={hasta} onChange={(e) => { setHasta(e.target.value); setMes(""); }} />
      </label>
      <label>Moneda
        <select value={moneda} onChange={(e) => setMoneda(e.target.value)}>
          <option value="">Todas (separadas)</option>
          <option value="PEN">Soles</option>
          <option value="USD">Dólares</option>
        </select>
      </label>
      <button type="button" onClick={() => { setMes(""); setDesde(""); setHasta(""); setMoneda(""); setBuscar(""); setUsuario(""); setGestor(""); }}>
        Limpiar filtros
      </button>
      {puedeActualizarFecha && (
        <button type="button" disabled={actualizando || seleccionVisible.length < 2}
          onClick={() => void actualizarFechas(seleccionVisible)}>
          Actualizar fecha seleccionados ({seleccionVisible.length})
        </button>
      )}
    </div>
    {resultadoFechas && <p role="status">{resultadoFechas}</p>}
    {cargando && <p>Cargando resumen…</p>}
    {error && <p role="alert">{error}</p>}
    <div aria-label="Indicadores de resumen" style={{
      display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
      gap: 12, margin: "16px 0",
    }}>
      <div style={tarjeta}><small>Empresas</small><h3>{empresasDistintas}</h3></div>
      <div style={tarjeta}><small>Expedientes</small><h3>{expedientes}</h3></div>
      <div style={tarjeta}><small>Total facturado</small>
        {Object.entries(resumenPorMoneda).length ? Object.entries(resumenPorMoneda).map(([divisa, valor]) =>
          <h3 key={divisa}>{formatearMonto(divisa === "USD" ? "USD" : "PEN", valor.total)}</h3>
        ) : <h3>Sin registros</h3>}
      </div>
      <div style={tarjeta}><small>Periodo</small><h3>{periodo}</h3></div>
    </div>
    <p>Los indicadores responden a los filtros de búsqueda; las monedas no se mezclan.</p>
    <div className="tabla-responsive" style={{ width: "100%", overflowX: "auto" }}><table style={{ width: "100%", minWidth: 660 }}>
      <thead><tr>{puedeActualizarFecha && <th>Selección</th>}<th>RUC</th><th>Fecha Inicio</th><th>Empresa</th><th>Moneda</th><th>Expedientes</th><th>Total acumulado</th>{(documentosHabilitados || puedeActualizarFecha) && <th>Detalle</th>}</tr></thead>
      <tbody>{filas.map((f) => <tr key={f.empresa_id + "-" + f.moneda}>
        {puedeActualizarFecha && <td><input type="checkbox" disabled={actualizando}
          aria-label={`Seleccionar ${f.razon_social} (${f.ruc}, ${f.moneda})`}
          checked={seleccionadas.has(f.empresa_id)} onChange={(evento) => {
            const marcado = evento.target.checked;
            setSeleccionadas((actual) => {
              const siguiente = new Set(actual);
              if (marcado) siguiente.add(f.empresa_id);
              else siguiente.delete(f.empresa_id);
              return siguiente;
            });
          }} /></td>}
        <td>{f.ruc}</td><td>{f.fecha_inicio_actividades ? formatearFecha(f.fecha_inicio_actividades) : "—"}</td><td>{f.razon_social}</td><td>{f.moneda}</td>
        <td>{f.expedientes}</td><td>{formatearMonto(f.moneda, Number(f.total))}</td>
        {(documentosHabilitados || puedeActualizarFecha) && <td>{documentosHabilitados && <button type="button" onClick={() => setEmpresaDetalle({ ruc: f.ruc, nombre: f.razon_social, pestana })}>Ver documentos</button>}{" "}
          {puedeActualizarFecha && <button type="button" disabled={actualizando}
            onClick={() => void actualizarFechas([f])}>Actualizar fecha</button>}
        </td>}
      </tr>)}{!filas.length && <tr><td colSpan={puedeActualizarFecha ? 8 : documentosHabilitados ? 7 : 6}>No hay empresas para los filtros seleccionados.</td></tr>}</tbody>
    </table></div>
    {documentosHabilitados && empresaDetalle && (
      <DocumentosEmpresa
        key={detalleParams.toString()}
        nombre={empresaDetalle.nombre}
        filtros={detalleParams.toString()}
        cerrar={() => setEmpresaDetalle(null)}
      />
    )}
  </section>;
}
