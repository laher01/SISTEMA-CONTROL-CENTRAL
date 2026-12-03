import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { conParametros, useDatos } from "../api";
import { agrupacionInicial, controlesDashboard } from "../dashboardRoles";
import { GraficoMontos, GraficoVistaOrdenada, VistasGraficosDashboard } from "../componentes/GraficosDashboard";
import { etiquetaFilaDashboard, MESES_DASHBOARD, type VistaGrafico } from "../dashboardGraficos";
import { Estado } from "../componentes";
import { ETIQUETA_ALERTA, ETIQUETA_ESTADO, formatearMonto } from "../formato";
import {
  ESTADOS_EXPEDIENTE,
  TIPOS_ALERTA,
  type AgrupacionDashboard,
  type DashboardDesglose,
  type DashboardResumen,
  type SesionActual,
} from "../tipos";

export default function Dashboard({ sesion }: { sesion: SesionActual }) {
  const periodo = useDatos<{ mes: string }>("/api/v1/expedientes/periodo-inicial");

  if (periodo.error) return <div>
    <p role="alert">{periodo.error}</p>
    <button type="button" onClick={periodo.recargar}>Reintentar</button>
  </div>;
  if (!periodo.datos) return <p role="status">Cargando período del Dashboard…</p>;

  return <DashboardPeriodo sesion={sesion} mesInicial={periodo.datos.mes} />;
}

function DashboardPeriodo({ sesion, mesInicial }: { sesion: SesionActual; mesInicial: string }) {
  const { responsable: esAdministracion, usuario: mostrarUsuario, gestor: mostrarGestor } = controlesDashboard(sesion.rol);

  const [agruparPor, setAgruparPor] = useState<AgrupacionDashboard>(agrupacionInicial(sesion.rol));
  const [vistaGrafico, setVistaGrafico] = useState<VistaGrafico>("barras");
  const [orden, setOrden] = useState<"asc" | "desc">("desc");
  const [responsableId, setResponsableId] = useState("");
  const [usuarioId, setUsuarioId] = useState("");
  const [gestorId, setGestorId] = useState("");
  const [mes, setMes] = useState(mesInicial);
  const [anioMes, setAnioMes] = useState(mesInicial.slice(0, 4));
  const [emisorId, setEmisorId] = useState("");
  const [receptorId, setReceptorId] = useState("");
  const [tipoEmpresa, setTipoEmpresa] = useState<"" | "A" | "B">("");
  const [fechaDesde, setFechaDesde] = useState("");
  const [fechaHasta, setFechaHasta] = useState("");

  const filtros = useMemo(() => {
    const params = new URLSearchParams();
    if (responsableId) params.set("responsable_id", responsableId);
    if (usuarioId) params.set("usuario_id", usuarioId);
    if (gestorId) params.set("gestor_id", gestorId);
    if (emisorId) params.set("emisor_id", emisorId);
    if (receptorId) params.set("receptor_id", receptorId);
    if (tipoEmpresa) params.set("tipo_empresa", tipoEmpresa);
    if (fechaDesde) params.set("fecha_desde", fechaDesde);
    if (fechaHasta) params.set("fecha_hasta", fechaHasta);
    if (mes) params.set("mes", mes);
    return params.toString();
  }, [responsableId, usuarioId, gestorId, emisorId, receptorId, tipoEmpresa, fechaDesde, fechaHasta, mes]);

  const rutaDesglose = `/api/v1/dashboard/desglose?agrupar_por=${agruparPor}&orden=${orden}&${filtros}`;
  const { datos, error, cargando } = useDatos<DashboardResumen>(`/api/v1/dashboard/resumen?${filtros}`);
  const { datos: opciones } = useDatos<{
    responsables: { id: string; nombre: string }[];
    usuarios: { id: string; nombre: string }[];
    gestores: { id: string; nombre: string }[];
    emisores: { id: string; nombre: string }[];
    receptores: { id: string; nombre: string }[];
  }>(`/api/v1/dashboard/opciones?${filtros}`);

  const {
    datos: desglose,
    error: errorDesglose,
    cargando: cargandoDesglose,
  } = useDatos<DashboardDesglose>(rutaDesglose);

  const pendientes =
    (datos?.documentos_pendientes.PENDIENTE_CLASIFICACION ?? 0) +
    (datos?.documentos_pendientes.PENDIENTE_RELACION ?? 0);

  const periodoExpedientes = { mes, fecha_desde: fechaDesde, fecha_hasta: fechaHasta };

  const limpiarFiltros = () => {
    setResponsableId("");
    setUsuarioId("");
    setGestorId("");
    setMes(mesInicial);
    setAnioMes(mesInicial.slice(0, 4));
    setEmisorId("");
    setReceptorId("");
    setTipoEmpresa("");
    setFechaDesde("");
    setFechaHasta("");
  };

  return (
    <>
      <h2>Dashboard</h2>
      {sesion.rol === "USUARIO" && <section aria-label="Seguimiento de mis Gestores">
        <h3>Mis Gestores · Seguimiento documental</h3>
        <p className="tenue">Seleccione un Gestor para consultar sus expedientes y receptoras. El porcentaje de ejecución de pedidos se incorporará cuando el presupuesto y las asignaciones estén vinculados a la documentación.</p>
        <div className="filtros" style={{ display: "flex", flexWrap: "wrap", gap: "0.65rem" }}>
          <button type="button" onClick={() => { setGestorId(""); setAgruparPor("receptor"); }}
            aria-pressed={!gestorId}>Todos mis Gestores</button>
          {(opciones?.gestores ?? []).map(g => <button key={g.id} type="button"
            aria-pressed={gestorId === g.id} onClick={() => {
              setGestorId(g.id); setEmisorId(""); setReceptorId(""); setAgruparPor("receptor");
            }} style={{ fontWeight: gestorId === g.id ? 700 : 400 }}>
            {g.nombre}
          </button>)}
        </div>
        {gestorId && <p><strong>Gestor seleccionado:</strong> {(opciones?.gestores ?? []).find(g => g.id === gestorId)?.nombre ?? "Seleccionado"}. El desglose inferior muestra sus empresas receptoras.</p>}
        {opciones && opciones.gestores.length === 0 && <p className="tenue">No hay Gestores vinculados a su acceso actual.</p>}
      </section>}

      <Estado cargando={cargando} error={error} vacio={!datos}>
        {datos && (
          <>
            <section className="tarjetas">
              <div className="tarjeta">
                <span className="cifra">{datos.expedientes_total}</span>
                <span>Expedientes</span>
              </div>
              {ESTADOS_EXPEDIENTE.map((estado) => (
                <Link
                  key={estado}
                  to={conParametros("/expedientes", { ...periodoExpedientes, estado })}
                  className={`tarjeta borde-${estado.toLowerCase()}`}
                >
                  <span className="cifra">{datos.por_estado[estado]}</span>
                  <span>{ETIQUETA_ESTADO[estado]}</span>
                </Link>
              ))}
              <Link to={conParametros("/expedientes", { ...periodoExpedientes, pendiente_aprobacion: "true" })} className="tarjeta">
                <span className="cifra">{datos.pendientes_aprobacion}</span>
                <span>Pendientes de aprobación</span>
              </Link>
              <Link to="/pendientes" className="tarjeta">
                <span className="cifra">{pendientes}</span>
                <span>Documentos sin expediente</span>
              </Link>
            </section>

            <section className="dashboard-vista">
              <h3>Vista ordenada</h3>
              <div className="filtros dashboard-filtros">
                <label>
                  Agrupar por
                  <select
                    aria-label="Agrupar por"
                    value={agruparPor}
                    onChange={(e) => setAgruparPor(e.target.value as AgrupacionDashboard)}
                  >
                    {esAdministracion && <option value="responsable">Responsable</option>}
                    {mostrarUsuario && <option value="usuario">Usuario</option>}
                    {mostrarGestor && <option value="gestor">Gestor</option>}
                    <option value="tipo_empresa">Tipo de empresa</option>
                    <option value="emisor">Empresa emisora</option>
                    <option value="receptor">Empresa receptora</option>
                    <option value="dia">Día</option>
                    <option value="mes">Mes</option>
                    <option value="anio">Año</option>
                  </select>
                </label>
                <label>
                  Orden
                  <select aria-label="Orden" value={orden} onChange={(e) => setOrden(e.target.value as "asc" | "desc")}>
                    <option value="desc">Mayor / más reciente</option>
                    <option value="asc">Menor / más antiguo</option>
                  </select>
                </label>
                {esAdministracion && <label>
                  Responsable
                  <select value={responsableId} onChange={(e) => {
                    setResponsableId(e.target.value);
                    setUsuarioId(""); setGestorId(""); setEmisorId(""); setReceptorId("");
                  }}>
                    <option value="">Todos</option>
                    {(opciones?.responsables ?? []).map((x) => <option key={x.id} value={x.id}>{x.nombre}</option>)}
                  </select>
                </label>}
                {mostrarUsuario && <label>
                  Usuario
                  <select value={usuarioId} onChange={(e) => {
                    setUsuarioId(e.target.value);
                    setGestorId(""); setEmisorId(""); setReceptorId("");
                  }}>
                    <option value="">Todos</option>
                    {(opciones?.usuarios ?? []).map((x) => <option key={x.id} value={x.id}>{x.nombre}</option>)}
                  </select>
                </label>}
                {mostrarGestor && <label>
                  Gestor
                  <select value={gestorId} onChange={(e) => {
                    setGestorId(e.target.value); setEmisorId(""); setReceptorId("");
                  }}>
                    <option value="">Todos</option>
                    {(opciones?.gestores ?? []).map((x) => <option key={x.id} value={x.id}>{x.nombre}</option>)}
                  </select>
                </label>}
                <label>
                  Emisor
                  <select value={emisorId} onChange={(e) => {setEmisorId(e.target.value); setReceptorId("");}}>
                    <option value="">Todos</option>
                    {(opciones?.emisores ?? []).map((x) => <option key={x.id} value={x.id}>{x.nombre}</option>)}
                  </select>
                </label>
                <label>
                  Receptor
                  <select value={receptorId} onChange={(e) => setReceptorId(e.target.value)}>
                    <option value="">Todos</option>
                    {(opciones?.receptores ?? []).map((x) => <option key={x.id} value={x.id}>{x.nombre}</option>)}
                  </select>
                </label>
                <label>
                  Tipo de empresa (emisor / proveedor)
                  <select
                    value={tipoEmpresa}
                    onChange={(e) => setTipoEmpresa(e.target.value as "" | "A" | "B")}
                  >
                    <option value="">Todas</option>
                    <option value="A">Tipo A</option>
                    <option value="B">Tipo B</option>
                  </select>
                </label>
                <label>
                  Mes de emisión
                  <select aria-label="Mes de emisión" disabled={!/^[1-9]\d{3}$/.test(anioMes)} value={mes ? mes.slice(5) : ""} onChange={(e) => {
                    setMes(e.target.value ? `${anioMes}-${e.target.value}` : "");
                    if (e.target.value) { setFechaDesde(""); setFechaHasta(""); }
                  }}>
                    <option value="">Todos los meses</option>
                    {MESES_DASHBOARD.map((nombre, indice) => (
                      <option key={nombre} value={String(indice + 1).padStart(2, "0")}>{nombre}/{anioMes}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Año del mes
                  <input type="number" min="1000" max="9999" step="1" value={anioMes}
                    onChange={(e) => {
                      const anio = e.target.value;
                      setAnioMes(anio);
                      if (/^[1-9]\d{3}$/.test(anio)) setMes(mes ? `${anio}-${mes.slice(5)}` : "");
                      else setMes("");
                    }} />
                </label>
                <label>
                  Desde
                  <input
                    type="date"
                    value={fechaDesde}
                    onChange={(e) => { setFechaDesde(e.target.value); if (e.target.value) setMes(""); }}
                  />
                </label>
                <label>
                  Hasta
                  <input
                    type="date"
                    value={fechaHasta}
                    onChange={(e) => { setFechaHasta(e.target.value); if (e.target.value) setMes(""); }}
                  />
                </label>
                <button onClick={limpiarFiltros}>Limpiar filtros</button>
              </div>

              <Estado
                cargando={cargandoDesglose}
                error={errorDesglose}
                vacio={!desglose || desglose.filas.length === 0}
              >
                {desglose && desglose.filas.length > 0 && (
                  <div className="dashboard-tabla-scroll"><table>
                    <thead>
                      <tr>
                        <th>{etiquetaAgrupacion(agruparPor)}</th>
                        <th>RUC</th>
                        <th className="num">Expedientes</th>
                        <th className="num">Total PEN</th>
                        <th className="num">Total USD</th>
                      </tr>
                    </thead>
                    <tbody>
                      {desglose.filas.map((fila) => (
                        <tr key={fila.clave}>
                          <td>{etiquetaFilaDashboard(fila, agruparPor)}</td>
                          <td>{fila.ruc ?? "—"}</td>
                          <td className="num">{fila.expedientes}</td>
                          <td className="num">{formatearMonto("PEN", fila.total_pen)}</td>
                          <td className="num">{formatearMonto("USD", fila.total_usd)}</td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot>
                      <tr>
                        <th>Total filtrado</th><th>—</th>
                        <th className="num">{desglose.filas.reduce((sum, fila) => sum + fila.expedientes, 0)}</th>
                        <th className="num">{formatearMonto("PEN", desglose.filas.reduce((sum, fila) => sum + Number(fila.total_pen), 0))}</th>
                        <th className="num">{formatearMonto("USD", desglose.filas.reduce((sum, fila) => sum + Number(fila.total_usd), 0))}</th>
                      </tr>
                    </tfoot>
                  </table></div>
                )}
              </Estado>
            </section>

            <div className="columnas dashboard-datos">
              <section>
                <h3>Alertas abiertas</h3>
                <div className="dashboard-tabla-scroll"><table>
                  <tbody>
                    {TIPOS_ALERTA.map((tipo) => (
                      <tr key={tipo}>
                        <td>
                          <Link to={`/alertas?tipo=${tipo}`}>{ETIQUETA_ALERTA[tipo]}</Link>
                        </td>
                        <td className="num">{datos.alertas_abiertas[tipo]}</td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              </section>
              <section>
                <h3>Montos</h3>
                <div className="dashboard-tabla-scroll"><table>
                  <thead>
                    <tr>
                      <th>Moneda</th>
                      <th className="num">Bancarizable</th>
                      <th className="num">No bancarizable</th>
                      <th className="num">Con agente de retención</th>
                      <th className="num">Sin agente de retención</th>
                    </tr>
                  </thead>
                  <tbody>
                    {datos.montos.map((m) => (
                      <tr key={m.moneda}>
                        <td>{m.moneda}</td>
                        <td className="num">{formatearMonto(m.moneda, m.bancarizable)} · {m.cantidad_bancarizable}</td>
                        <td className="num">{formatearMonto(m.moneda, m.no_bancarizable)} · {m.cantidad_no_bancarizable}</td>
                        <td className="num">{formatearMonto(m.moneda, m.con_agente_retencion)} · {m.cantidad_con_agente_retencion}</td>
                        <td className="num">{formatearMonto(m.moneda, m.sin_agente_retencion)} · {m.cantidad_sin_agente_retencion}</td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              </section>
            </div>
            <VistasGraficosDashboard vista={vistaGrafico} alCambiar={setVistaGrafico}>
              <Estado cargando={cargandoDesglose} error={errorDesglose} vacio={false}>
                {desglose && <GraficoVistaOrdenada filas={desglose.filas} agrupacion={desglose.agrupar_por} vista={vistaGrafico} />}
              </Estado>
              <GraficoMontos montos={datos.montos} vista={vistaGrafico} />
            </VistasGraficosDashboard>

          </>
        )}
      </Estado>
    </>
  );
}

function etiquetaAgrupacion(agruparPor: AgrupacionDashboard): string {
  const etiquetas: Record<AgrupacionDashboard, string> = {
    responsable: "Responsable",
    usuario: "Usuario",
    gestor: "Gestor",
    tipo_empresa: "Tipo de empresa",
    emisor: "Empresa emisora",
    receptor: "Empresa receptora",
    dia: "Día",
    mes: "Mes",
    anio: "Año",
  };
  return etiquetas[agruparPor];
}
