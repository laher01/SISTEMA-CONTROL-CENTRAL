import { ROLES_CORRECCION_CPE } from "../componentes/ReprocesarFactura";
import VerificarCpeHistorico from "../componentes/VerificarCpeHistorico";
import CeldaCpe from "../componentes/CeldaCpe";
import FiltroImportes, { parametrosImportes } from "../componentes/FiltroImportes";
import EncabezadoOrden, { parametrosOrden } from "../componentes/EncabezadoOrden";
import ExportarExcel from "../ExportarExcel";
import { useState } from "react";
import { Link, Navigate, useLocation, useSearchParams } from "react-router-dom";

import { conParametros, descargarPdfExpedientes, eliminar, enviarJson, imprimirExpedientes, obtener, urlPdfExpediente, urlZipExpediente, useDatos } from "../api";
import { Estado, Paginacion, Semaforo } from "../componentes";
import FiltroJerarquia from "../componentes/FiltroJerarquia";
import ResumenClasificacion, { type FilaClasificacion } from "../componentes/ResumenClasificacion";
import { ETIQUETA_ESTADO, formatearFecha, formatearMonto, numeroExpediente } from "../formato";
import {
  ESTADOS_EXPEDIENTE,
  type ComprobantePagoExpediente,
  type Expediente,
  type ExpedienteDetalle,
  type SesionActual,
} from "../tipos";
import { formatearMonto as monto } from "../formato";

const POR_PAGINA = 50;
type GreProvisional = {
  documento_id: string;
  factura: string;
  emisor_ruc: string;
  receptor_ruc: string;
  estado: string;
  monto_contabilizable: string;
};

function etiquetaTipoOperacion(tipo: string): string {
  const normalizado = tipo.trim().toUpperCase();
  if (normalizado.includes("TRANSFER")) return "Transferencia";
  if (normalizado.includes("DEPOS")) return "Depósito";
  if (!normalizado || normalizado === "OTRO") return "Pendiente de lectura";
  return normalizado.replaceAll("_", " ");
}

function detalleLecturaPago(pago: ComprobantePagoExpediente): string {
  const partes = [pago.tipo_operacion_evidencia, pago.numero_operacion_evidencia].filter(Boolean);
  const confianzas = [pago.tipo_operacion_confianza, pago.numero_operacion_confianza]
    .filter((valor): valor is string => Boolean(valor))
    .map((valor) => `${Math.round(Number(valor) * 100)}%`);
  return [partes.join(" · "), confianzas.length ? `Confianza OCR: ${confianzas.join(" / ")}` : ""]
    .filter(Boolean)
    .join(" — ");
}

export default function Expedientes({ sesion }: { sesion: SesionActual }) {
  const [parametros] = useSearchParams();
  const periodoExplicito = ["mes", "dia", "fecha_desde", "fecha_hasta"].some(
    (clave) => parametros.has(clave),
  );
  const periodo = useDatos<{ mes: string }>(
    periodoExplicito ? null : "/api/v1/expedientes/periodo-inicial",
  );

  if (periodoExplicito) return <ListadoExpedientes sesion={sesion} />;
  if (periodo.error) return <div>
    <p role="alert">{periodo.error}</p>
    <button type="button" onClick={periodo.recargar}>Reintentar</button>
  </div>;
  if (!periodo.datos) return <p role="status">Cargando período de expedientes…</p>;

  const siguiente = new URLSearchParams(parametros);
  siguiente.set("mes", periodo.datos.mes);
  return <Navigate to={{ search: siguiente.toString() }} replace />;
}

function ListadoExpedientes({ sesion }: { sesion: SesionActual }) {
  const [parametros, setParametros] = useSearchParams();
  const ubicacion = useLocation();
  const [seleccionados, setSeleccionados] = useState<Set<string>>(new Set());
  const [mensaje, setMensaje] = useState("");
  const [imprimiendo, setImprimiendo] = useState(false);
  const [actualizacionSolicitada, setActualizacionSolicitada] = useState(false);
  const [descargando, setDescargando] = useState(false);
  const [eliminando, setEliminando] = useState(false);

  const responsableId = parametros.get("responsable_id") ?? "";
  const usuarioId = parametros.get("usuario_id") ?? "";
  const gestorId = parametros.get("gestor_id") ?? "";
  const estado = parametros.get("estado") ?? "";
  const pendiente = parametros.get("pendiente_aprobacion") ?? "";
  const receptor = parametros.get("receptor_ruc") ?? "";
  const emisor = parametros.get("emisor_ruc") ?? "";
  const tipoEmpresa = parametros.get("tipo_empresa") ?? "";
  const dia = parametros.get("dia") ?? "";
  const desde = parametros.get("fecha_desde") ?? "";
  const hasta = parametros.get("fecha_hasta") ?? "";
  const mes = parametros.get("mes") ?? "";
  const ultimoDiaMes = mes ? new Date(Date.UTC(Number(mes.slice(0, 4)), Number(mes.slice(5, 7)), 0)).getUTCDate() : 0;
  const inicioMes = mes ? `${mes}-01` : "";
  const finMes = mes ? `${mes}-${String(ultimoDiaMes).padStart(2, "0")}` : "";
  const buscar = parametros.get("buscar") ?? "";
  const orden = parametros.get("orden") ?? "";
  const pagina = Number(parametros.get("pagina") ?? "0");

  const filtrosBase = {
    estado,
    responsable_id: responsableId,
    usuario_id: usuarioId,
    gestor_id: gestorId,
    pendiente_aprobacion: pendiente,
    receptor_ruc: receptor.length === 11 ? receptor : undefined,
    emisor_ruc: emisor.length === 11 ? emisor : undefined,
    empresa_emisora: emisor.length === 11 ? undefined : emisor,
    empresa_receptora: receptor.length === 11 ? undefined : receptor,
    tipo_empresa: tipoEmpresa,
    dia: mes ? "" : dia,
    fecha_desde: inicioMes || desde,
    fecha_hasta: finMes || hasta,
    ...parametrosImportes(parametros),
    buscar: buscar.trim(),
  };

  const ruta = conParametros("/api/v1/expedientes", {
    ...filtrosBase,
    ...parametrosOrden(orden),
    limit: String(POR_PAGINA),
    offset: String(pagina * POR_PAGINA),
  });
  const rutaIds = conParametros("/api/v1/expedientes/ids", {
    ...filtrosBase,
    limit: "1000",
  });
  const { datos, error, cargando, recargar } = useDatos<Expediente[]>(ruta);
  const { datos: capacidades } = useDatos<{ puede_retirar: boolean }>("/api/v1/documentos/capacidades");
  const puedeSolicitarMisd = sesion.rol === "RESPONSABLE" && (capacidades?.puede_retirar ?? false);
  const hrefExpediente = (expedienteId: string, indice: number) => {
    const contexto = new URLSearchParams({
      lista: (datos ?? []).map((item) => item.id).join(","),
      pos: String(indice),
      retorno: `${ubicacion.pathname}${ubicacion.search}`,
    });
    return `/expedientes/${expedienteId}?${contexto.toString()}`;
  };
  const retirarExpediente = async (id: string) => {
    setMensaje("");
    try {
      if (sesion.rol === "RESPONSABLE") {
        if (!puedeSolicitarMisd) {
          setMensaje("Tu cuenta no tiene habilitada la solicitud MISD.");
          return;
        }
        const motivo = window.prompt("Motivo para solicitar a Administración la eliminación del expediente (mínimo 8 caracteres):");
        if (motivo === null) return;
        if (motivo.trim().length < 8) {
          setMensaje("Escribe un motivo de al menos 8 caracteres.");
          return;
        }
        await enviarJson("/api/v1/misd/solicitudes", "POST", { expediente_id: id, motivo: motivo.trim() });
        setMensaje("Solicitud MISD enviada. Administración debe aprobarla; luego podrás ejecutar el retiro desde Solicitudes MISD.");
        recargar();
        return;
      }
      const detalle = await obtener<ExpedienteDetalle>(`/api/v1/expedientes/${id}`);
      const listado = detalle.documentos.slice(0, 20)
        .map((documento) => `• ${documento.nombre_original}`).join("\n");
      const mas = detalle.documentos.length > 20 ? `\n…y ${detalle.documentos.length - 20} más` : "";
      const confirmacion = [
        `Eliminar definitivamente ${detalle.tipo_comprobante} ${detalle.serie}-${detalle.correlativo}?`,
        `${detalle.documentos.length} archivo(s):`,
        listado,
        mas,
        "Se borrarán del almacenamiento físico y de la lógica contable. No se pueden restaurar.",
        "Se eliminará el expediente completo y sus documentos vinculados.",
      ].filter(Boolean).join("\n");
      if (!window.confirm(confirmacion)) return;
      const resultado = (await eliminar("/api/v1/expedientes/" + id)) as {
        archivos_pendientes?: number;
      };
      setMensaje(
        resultado.archivos_pendientes
          ? `Expediente eliminado; ${resultado.archivos_pendientes} archivo(s) esperan borrado físico.`
          : "Expediente y archivos eliminados definitivamente.",
      );
      recargar();
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
    }
  };

  const { datos: greProvisionales, error: errorGre } = useDatos<GreProvisional[]>(
    "/api/v1/documentos/provisionales-gre?limit=2000",
  );
  const greFiltradas = (greProvisionales ?? []).filter((guia) =>
    (!receptor || guia.receptor_ruc.includes(receptor.trim())) &&
    (!emisor || guia.emisor_ruc.includes(emisor.trim())) &&
    (!buscar.trim() || guia.factura.toLowerCase().includes(buscar.trim().toLowerCase()) ||
      guia.emisor_ruc.includes(buscar.trim()) || guia.receptor_ruc.includes(buscar.trim()))
  );
  const { datos: resumen, error: errorResumen, cargando: cargandoResumen, recargar: recargarResumen } = useDatos<{ total_expedientes: number; total_pen: string; total_usd: string; distribucion: FilaClasificacion[] }>(
    conParametros("/api/v1/expedientes/resumen", filtrosBase),
  );

  const actualizandoLista = cargando || cargandoResumen;

  const cambiar = (clave: string, valor: string) => {
    const siguiente = new URLSearchParams(parametros);
    if (valor) siguiente.set(clave, valor);
    else siguiente.delete(clave);
    if (clave === "mes" && valor) { siguiente.delete("dia"); siguiente.delete("fecha_desde"); siguiente.delete("fecha_hasta"); }
    if (["dia", "fecha_desde", "fecha_hasta"].includes(clave) && valor) siguiente.delete("mes");
    if (["mes", "dia", "fecha_desde", "fecha_hasta"].includes(clave)
      && !["mes", "dia", "fecha_desde", "fecha_hasta"].some((filtro) => siguiente.get(filtro))) {
      siguiente.set("mes", "");
    }
    if (clave === "usuario_id") siguiente.delete("gestor_id");
    if (clave === "responsable_id") { siguiente.delete("usuario_id"); siguiente.delete("gestor_id"); }
    if (clave !== "pagina") siguiente.delete("pagina");
    setSeleccionados(new Set());
    setMensaje("");
    setParametros(siguiente);
  };

  const visibles = datos ?? [];
  const todosVisibles =
    visibles.length > 0 && visibles.every((item) => seleccionados.has(item.id));

  const alternarVisible = (id: string, marcado: boolean) => {
    setSeleccionados((actual) => {
      const siguiente = new Set(actual);
      if (marcado) siguiente.add(id);
      else siguiente.delete(id);
      return siguiente;
    });
  };

  const alternarTodosVisibles = (marcado: boolean) => {
    setSeleccionados((actual) => {
      const siguiente = new Set(actual);
      for (const item of visibles) {
        if (marcado) siguiente.add(item.id);
        else siguiente.delete(item.id);
      }
      return siguiente;
    });
  };

  const seleccionarTodosFiltrados = async () => {
    try {
      const ids = await obtener<string[]>(rutaIds);
      setSeleccionados(new Set(ids));
      const total = resumen?.total_expedientes ?? ids.length;
      setMensaje(ids.length < total
        ? `Seleccionados ${ids.length} de ${total} expedientes. El límite por operación es 1000; reduce el filtro para incluir todos.`
        : `Seleccionados ${ids.length} expedientes del filtro actual.`);
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    }
  };

  const imprimirSeleccion = async () => {
    if (seleccionados.size === 0) return;
    setImprimiendo(true);
    setMensaje("");
    try {
      const ordenFiltro = await obtener<string[]>(rutaIds);
      const idsOrdenados = ordenFiltro.filter((id) => seleccionados.has(id));
      const resultado = await imprimirExpedientes(idsOrdenados);
      setMensaje(
        `Impresión preparada: ${resultado.expedientes} expediente(s), ${resultado.pdfs} PDF(s)` +
          (resultado.sinPdf > 0 ? ` · sin PDF: ${resultado.sinPdf}` : ""),
      );
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    } finally {
      setImprimiendo(false);
    }
  };

  const descargarSeleccion = async () => {
    if (seleccionados.size === 0) return;
    setDescargando(true);
    setMensaje("");
    try {
      const ordenFiltro = await obtener<string[]>(rutaIds);
      const idsOrdenados = ordenFiltro.filter((id) => seleccionados.has(id));
      if (idsOrdenados.length === 0) throw new Error("No hay expedientes seleccionados en el filtro actual.");
      const resultado = await descargarPdfExpedientes(idsOrdenados);
      setMensaje(
        `Descarga preparada: ${resultado.expedientes} expediente(s), ${resultado.pdfs} PDF(s)` +
          (resultado.sinPdf > 0 ? ` · sin PDF: ${resultado.sinPdf}` : ""),
      );
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : String(e));
    } finally {
      setDescargando(false);
    }
  };

  const eliminarSeleccion = async () => {
    if (!seleccionados.size || eliminando || !capacidades?.puede_retirar) return;
    const ids = [...seleccionados];
    const esResponsable = sesion.rol === "RESPONSABLE";
    const motivo = esResponsable
      ? window.prompt(`Motivo para solicitar el retiro de ${ids.length} expediente(s) a Administración (mínimo 8 caracteres):`)
      : null;
    if (esResponsable && (motivo === null || motivo.trim().length < 8)) {
      if (motivo !== null) setMensaje("Escribe un motivo de al menos 8 caracteres.");
      return;
    }
    if (!esResponsable && ids.some((id) => visibles.some((e) => e.id === id && !e.puede_eliminar))) {
      setMensaje("Actualiza el listado: hay expedientes seleccionados que no están habilitados para eliminación directa.");
      return;
    }
    const confirmado = window.confirm(esResponsable
      ? `Se enviarán ${ids.length} solicitudes MISD. No se borrará nada hasta que Administración las apruebe y tú ejecutes el retiro. ¿Continuar?`
      : `Se eliminarán definitivamente ${ids.length} expedientes y todos sus documentos. No se pueden restaurar. ¿Continuar?`);
    if (!confirmado) return;

    setEliminando(true);
    setMensaje("");
    const completados: string[] = [];
    const errores: string[] = [];
    let archivosPendientes = 0;
    try {
      for (const id of ids) {
        try {
          if (esResponsable) {
            await enviarJson("/api/v1/misd/solicitudes", "POST", { expediente_id: id, motivo: motivo?.trim() });
          } else {
            const resultado = await eliminar(`/api/v1/expedientes/${id}`) as { archivos_pendientes?: number };
            archivosPendientes += resultado.archivos_pendientes ?? 0;
          }
          completados.push(id);
        } catch (e) {
          errores.push(`${id}: ${e instanceof Error ? e.message : String(e)}`);
        }
      }
      setSeleccionados((actual) => new Set([...actual].filter((id) => !completados.includes(id))));
      setMensaje(esResponsable
        ? `${completados.length} solicitud(es) MISD enviadas; Administración debe resolverlas. ${errores.length ? `${errores.length} no se enviaron.` : ""}`
        : `${completados.length} de ${ids.length} expedientes eliminados.${archivosPendientes ? ` ${archivosPendientes} archivo(s) quedaron pendientes de limpieza física.` : ""}${errores.length ? ` ${errores.length} no se eliminaron.` : ""}`);
      if (errores.length) setMensaje((actual) => `${actual} ${errores.slice(0, 3).join(" · ")}`);
      if (completados.length) {
        recargar();
        recargarResumen();
      }
    } finally {
      setEliminando(false);
    }
  };

  return (
    <>
      <h2>Expedientes</h2>
          <ExportarExcel listado="expedientes" ruta={ruta} />
      <div className="acciones">
        <button type="button" disabled={actualizandoLista} onClick={() => {
          setActualizacionSolicitada(true);
          recargar();
          recargarResumen();
        }}>
          {actualizacionSolicitada && actualizandoLista ? "Actualizando…" : "Actualizar lista y totales"}
        </button>
        {actualizacionSolicitada && !actualizandoLista && (
          <span role="status">
            {error || errorResumen ? "No se pudo completar la actualización." : "Lista y totales actualizados."}
          </span>
        )}
      </div>
      {ROLES_CORRECCION_CPE.includes(sesion.rol) && <VerificarCpeHistorico recargar={recargar} />}
      <div className="filtros">
        <FiltroJerarquia sesion={sesion} responsableId={responsableId} usuarioId={usuarioId} gestorId={gestorId} cambiar={cambiar} />
        <select aria-label="Tipo de empresa" value={tipoEmpresa} onChange={(e) => cambiar("tipo_empresa", e.target.value)}>
          <option value="">Todas las empresas</option>
          <option value="A">Tipo A</option>
          <option value="B">Tipo B</option>
        </select>
        <label>Día <input type="date" value={dia} onChange={(e) => cambiar("dia", e.target.value)} /></label>
        <label>Desde <input type="date" value={desde} onChange={(e) => cambiar("fecha_desde", e.target.value)} /></label>
        <label>Hasta <input type="date" value={hasta} onChange={(e) => cambiar("fecha_hasta", e.target.value)} /></label>
        <label>Mes de emisión <input type="month" aria-label="Mes de emisión" value={mes} onChange={(e) => cambiar("mes", e.target.value)} /></label>
        <input aria-label="Empresa emisora o proveedora" placeholder="Proveedor: RUC o razón social" value={emisor} maxLength={100} onChange={(e) => cambiar("emisor_ruc", e.target.value)} />
        <input aria-label="Empresa receptora o cliente" placeholder="Cliente: RUC o razón social" value={receptor} maxLength={100} onChange={(e) => cambiar("receptor_ruc", e.target.value)} />
        <input
          placeholder="Buscar F001-123, RHE-E001-15, RUC o proveedor"
          value={buscar}
          maxLength={100}
          onChange={(e) => cambiar("buscar", e.target.value)}
        />
        <select value={estado} onChange={(e) => cambiar("estado", e.target.value)}>
          <option value="">Todos los estados</option>
          {ESTADOS_EXPEDIENTE.map((e) => (
            <option key={e} value={e}>
              {ETIQUETA_ESTADO[e]}
            </option>
          ))}
        </select>
        <select value={pendiente} onChange={(e) => cambiar("pendiente_aprobacion", e.target.value)}>
          <option value="">Aprobación: todos</option>
          <option value="true">Pendientes de aprobación</option>
          <option value="false">Receptor autorizado</option>
        </select>
        <input
          placeholder="RUC receptor (11 dígitos)"
          value={receptor}
          maxLength={11}
          onChange={(e) => cambiar("receptor_ruc", e.target.value.replace(/\D/g, ""))}
        />
      </div>
      <FiltroImportes parametros={parametros} aplicar={(siguiente) => {
        setSeleccionados(new Set()); setMensaje("");
        setParametros(siguiente);
      }} />

      <section className="panel-configuracion">
        <strong>Total del filtro completo (todas las páginas)</strong>
        <p>{resumen?.total_expedientes ?? "…"} expedientes · {monto("PEN", resumen?.total_pen ?? "0")} · {monto("USD", resumen?.total_usd ?? "0")}</p>
        {resumen?.distribucion && <ResumenClasificacion filas={resumen.distribucion} />}
        {errorResumen && <p role="alert">No se pudo calcular el total del filtro: {errorResumen}</p>}
      </section>

      <section className="panel-configuracion" aria-label="GRE en espera de factura">
        <h3>GRE provisionales — esperando factura ({greFiltradas.length})</h3>
        <p className="tenue">
          Son documentos pendientes, no expedientes fiscales completos. Importe contabilizable
          S/ 0.00 hasta vincular la factura. No se suman a los totales del Dashboard.
        </p>
        {errorGre && <p role="alert">No se pudieron consultar las GRE provisionales: {String(errorGre)}</p>}
        {greFiltradas.length > 0 && (
          <table>
            <thead><tr>
              <th>Factura indicada en GRE</th><th>RUC emisor factura</th>
              <th>RUC destinatario</th><th>Estado</th><th>Monto</th><th>Documento</th>
            </tr></thead>
            <tbody>
              {greFiltradas.map((guia) => (
                <tr key={guia.documento_id}>
                  <td>{guia.factura}</td>
                  <td>{guia.emisor_ruc}</td>
                  <td>{guia.receptor_ruc}</td>
                  <td>Pendiente de factura</td>
                  <td>S/ {guia.monto_contabilizable}</td>
                  <td><Link to="/pendientes">Ver GRE en Pendientes</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <div className="acciones">
        <button onClick={() => void seleccionarTodosFiltrados()}>
          Seleccionar resultados del filtro (máximo 1000)
        </button>
        <button
          disabled={seleccionados.size === 0 || imprimiendo}
          onClick={() => void imprimirSeleccion()}
        >
          {imprimiendo ? "Preparando impresión…" : `Imprimir seleccionados (${seleccionados.size})`}
        </button>
        <button
          disabled={seleccionados.size === 0 || descargando || imprimiendo}
          onClick={() => void descargarSeleccion()}
        >
          {descargando ? "Preparando PDF…" : `Descargar PDF (${seleccionados.size})`}
        </button>
        <VerificarCpeHistorico recargar={recargar} seleccionados={seleccionados} />
        {capacidades?.puede_retirar && (
          <button className="peligro" disabled={seleccionados.size === 0 || eliminando} onClick={() => void eliminarSeleccion()}>
            {eliminando ? "Procesando…" : sesion.rol === "RESPONSABLE" ? `Solicitar retiro MISD (${seleccionados.size})` : `Eliminar seleccionados (${seleccionados.size})`}
          </button>
        )}
        {seleccionados.size > 0 && (
          <button onClick={() => setSeleccionados(new Set())}>Limpiar selección</button>
        )}
      </div>
      {mensaje && <p className="tenue">{mensaje}</p>}

      <Estado cargando={cargando} error={error} vacio={datos?.length === 0}>
        <table>
          <thead>
            <tr>
              <th>
                <input
                  type="checkbox"
                  aria-label="Seleccionar expedientes visibles"
                  checked={todosVisibles}
                  onChange={(e) => alternarTodosVisibles(e.target.checked)}
                />
              </th>
              {!responsableId && <EncabezadoOrden campo="responsable" orden={orden} cambiar={cambiar}>Responsable</EncabezadoOrden>}
              {!usuarioId && <EncabezadoOrden campo="usuario" orden={orden} cambiar={cambiar}>Usuario</EncabezadoOrden>}
              {!gestorId && <EncabezadoOrden campo="gestor" orden={orden} cambiar={cambiar}>Gestor</EncabezadoOrden>}
              <th>Estado</th>
              <EncabezadoOrden campo="tipo_empresa" orden={orden} cambiar={cambiar}>Tipo empresa</EncabezadoOrden>
              <EncabezadoOrden campo="correlativo" orden={orden} cambiar={cambiar}>Comprobante</EncabezadoOrden>
              <EncabezadoOrden campo="fecha_documento" orden={orden} cambiar={cambiar}>Fecha documento</EncabezadoOrden>
               <EncabezadoOrden campo="fecha_carga" orden={orden} cambiar={cambiar}>Fecha de carga</EncabezadoOrden>
              <EncabezadoOrden campo="emisor" orden={orden} cambiar={cambiar}>Emisor</EncabezadoOrden>
              <EncabezadoOrden campo="receptor" orden={orden} cambiar={cambiar}>Receptor</EncabezadoOrden>
              <th>N° Doc</th>
              <th>TIP-COMP-PGO</th>
              <th>DTS-COMP-PGO</th>
              <th>Vínculo de pago</th>
              <EncabezadoOrden className="num" campo="monto" orden={orden} cambiar={cambiar}>Importe</EncabezadoOrden>
                <th scope="col">CPE</th>
              <th>Descarga</th>
        {(capacidades?.puede_retirar ?? false) && <th>Acciones</th>}
            </tr>
          </thead>
          <tbody>
            {datos?.map((e, indice) => (
              <tr key={e.id} className={e.cpe_estado === "INVALIDO" ? "cpe-invalido" : undefined}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Seleccionar ${e.serie}-${e.correlativo}`}
                    checked={seleccionados.has(e.id)}
                    onChange={(ev) => alternarVisible(e.id, ev.target.checked)}
                  />
                </td>
                {!responsableId && <td>{e.responsable_nombre ?? "Sin asignar"}<small className="bloque tenue">{e.responsable_codigo}</small></td>}
                {!usuarioId && <td>{e.usuario_nombre ?? "Sin asignar"}<small className="bloque tenue">{e.usuario_codigo}</small></td>}
                {!gestorId && <td>{e.gestor_nombre ?? "Sin asignar"}<small className="bloque tenue">{e.gestor_codigo}</small></td>}
                <td>
                  <Semaforo estado={e.estado} />
                </td>
                <td>{e.emisor.clasificacion_proveedor ? `Tipo ${e.emisor.clasificacion_proveedor}` : "Sin clasificar"}</td>
                <td>
                  <Link to={hrefExpediente(e.id, indice)}>
                    {e.tipo_comprobante === "RHE"
                      ? numeroExpediente(e.tipo_comprobante, e.serie, e.correlativo_original ?? e.correlativo)
                      : "FACT " + numeroExpediente(e.tipo_comprobante, e.serie, e.correlativo_original ?? e.correlativo)}
                  </Link>
                </td>
                <td>{formatearFecha(e.fecha_emision)}</td>
                 <td>{e.fecha_carga ? formatearFecha(e.fecha_carga) : "Sin carga"}</td>
                <td><strong>{e.emisor.razon_social}</strong><small className="bloque tenue">RUC {e.emisor.ruc}</small></td>
                <td>
                  <strong>{e.receptor.razon_social}</strong>
                  <small className="bloque tenue">RUC {e.receptor.ruc}</small>
                  {e.pendiente_aprobacion && <strong className="bloque" style={{ color: "#b91c1c" }}>NO VÁLIDO — CLIENTE NO AUTORIZADO AL INGRESAR · NO CONTABILIZA</strong>}
                </td>
                <td className="num">{e.documentos_count}</td>
                <td>
                  {e.comprobantes_pago.length ? e.comprobantes_pago.map((pago) => (
                    <Link
                      className="bloque"
                      key={pago.pago_id}
                      title={detalleLecturaPago(pago)}
                      to={`/pagos-documentales/${pago.documento_id}?expediente=${e.id}`}
                    >
                      {etiquetaTipoOperacion(pago.tipo_operacion)}
                      {` · ${formatearMonto(e.moneda, pago.importe_asignado)} asignado`}
                    </Link>
                  )) : <span className="tenue">—</span>}
                </td>
                <td>
                  {e.comprobantes_pago.length ? e.comprobantes_pago.map((pago) => (
                    <Link
                      className="bloque"
                      key={pago.pago_id}
                      title={detalleLecturaPago(pago)}
                      to={`/pagos-documentales/${pago.documento_id}?expediente=${e.id}`}
                    >
                      {pago.numero_operacion || "Sin número leído"}
                    </Link>
                  )) : <span className="tenue">—</span>}
                </td>
                <td>
                  {e.comprobantes_pago.length ? e.comprobantes_pago.map((pago) => (
                    <span
                      className="bloque"
                      key={pago.pago_id}
                      title={pago.estado_vinculo === "COMPARTIDO"
                        ? `Este comprobante está distribuido entre ${pago.facturas_vinculadas} facturas.`
                        : "Este comprobante está asignado a una factura."}
                    >
                      {pago.estado_vinculo === "COMPARTIDO"
                        ? `Compartido · ${pago.facturas_vinculadas} facturas`
                        : "Individual"}
                    </span>
                  )) : <span className="tenue">Sin pago vinculado</span>}
                </td>
                <td className="num">{formatearMonto(e.moneda, e.importe_total)}</td>
      <CeldaCpe estado={e.cpe_estado}>
        {e.cpe_estado === "INVALIDO" && ROLES_CORRECCION_CPE.includes(sesion.rol) && (
          <Link to={`/expedientes/${e.id}`}>Revisar y reprocesar</Link>
        )}
      </CeldaCpe>
                <td>
                  <a href={urlPdfExpediente(e.id)} download={`expediente-${e.serie}-${e.correlativo}.pdf`}>
                    Descargar PDF
                  </a>
                  {" · "}
                  <a href={urlZipExpediente(e.id)}>ZIP completo</a>
                </td>
                {capacidades?.puede_retirar && (
                  <td>
                    {e.puede_eliminar ? (
                      <button type="button" disabled={eliminando} onClick={() => void retirarExpediente(e.id)}>Eliminar expediente</button>
                    ) : puedeSolicitarMisd ? (
                      <button type="button" disabled={eliminando} onClick={() => void retirarExpediente(e.id)}>Solicitar aprobación MISD</button>
                    ) : <span title="La eliminación directa no está autorizada o está bloqueada">Bloqueado</span>}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </Estado>
      <Paginacion
        pagina={pagina}
        hayMas={(datos?.length ?? 0) === POR_PAGINA}
        total={resumen?.total_expedientes}
        porPagina={POR_PAGINA}
        alCambiar={(p) => cambiar("pagina", String(p))}
      />
    </>
  );
}
