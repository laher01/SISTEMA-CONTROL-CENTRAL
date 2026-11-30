import PeriodoInicialListado from "../componentes/PeriodoInicialListado";
import { ROLES_CORRECCION_CPE } from "../componentes/ReprocesarFactura";
import CeldaCpe from "../componentes/CeldaCpe";
import FiltroImportes, { parametrosImportes } from "../componentes/FiltroImportes";
import EncabezadoOrden, { parametrosOrden } from "../componentes/EncabezadoOrden";
import ExportarExcel from "../ExportarExcel";
import { useEffect, useMemo, useState, type ChangeEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { conParametros, eliminar, enviarFormulario, enviarJson, obtener, urlPdfExpediente, urlZipExpediente, useDatos } from "../api";
import { Estado, Paginacion, Semaforo } from "../componentes";
import FiltroJerarquia from "../componentes/FiltroJerarquia";
import { ETIQUETA_TIPO_DOCUMENTO, formatearFecha, formatearMonto } from "../formato";
import type {
  Documento,
  ExpedienteDetalle,
  RegistroFila,
  RegistroOpciones,
  RegistroResumen,
  SesionActual,
  TipoDocumento,
} from "../tipos";

const POR_PAGINA = 100;

export default function Registros({ sesion }: { sesion: SesionActual }) {
  return <PeriodoInicialListado><ListadoRegistros sesion={sesion} /></PeriodoInicialListado>;
}

function ListadoRegistros({ sesion }: { sesion: SesionActual }) {
  const [parametros, setParametros] = useSearchParams();
  const [seleccionados, setSeleccionados] = useState<Set<string>>(new Set());
  const [eliminandoLote, setEliminandoLote] = useState(false);
  const [mensajeLote, setMensajeLote] = useState("");
  const tipoEmpresa = parametros.get("tipo_empresa") ?? "";
  const responsableId = parametros.get("responsable_id") ?? "";
  const usuarioId = parametros.get("usuario_id") ?? "";
  const gestorId = parametros.get("gestor_id") ?? "";
  const emisor = parametros.get("emisor") ?? "";
  const receptor = parametros.get("receptor") ?? "";
  const dia = parametros.get("dia") ?? "";
  const desde = parametros.get("fecha_desde") ?? "";
  const hasta = parametros.get("fecha_hasta") ?? "";
  const mes = parametros.get("mes") ?? "";
  const ultimoDiaMes = mes ? new Date(Date.UTC(Number(mes.slice(0, 4)), Number(mes.slice(5, 7)), 0)).getUTCDate() : 0;
  const inicioMes = mes ? `${mes}-01` : "";
  const finMes = mes ? `${mes}-${String(ultimoDiaMes).padStart(2, "0")}` : "";
  const orden = parametros.get("orden") ?? "";
  const pagina = Number(parametros.get("pagina") ?? "0");

  const ruta = conParametros("/api/v1/registros", {
    responsable_id: responsableId,
    usuario_id: usuarioId,
    gestor_id: gestorId,
    tipo_empresa: tipoEmpresa,
    emisor,
    receptor,
    dia,
    fecha_desde: desde,
    fecha_hasta: hasta,
    ...parametrosImportes(parametros),
    mes,
    ...parametrosOrden(orden),
    limit: String(POR_PAGINA),
    offset: String(pagina * POR_PAGINA),
  });
  const { datos, error, cargando, recargar } = useDatos<RegistroResumen>(ruta);
  const { datos: opciones } = useDatos<RegistroOpciones>("/api/v1/registros/opciones");
  const { datos: capacidades } = useDatos<{ puede_retirar: boolean }>("/api/v1/documentos/capacidades");

  useEffect(() => {
    const actualizarAlVolver = () => {
      if (document.visibilityState === "visible") recargar();
    };
    const intervalo = window.setInterval(actualizarAlVolver, 30_000);
    document.addEventListener("visibilitychange", actualizarAlVolver);
    return () => {
      window.clearInterval(intervalo);
      document.removeEventListener("visibilitychange", actualizarAlVolver);
    };
  }, [recargar]);

  const puedeVerJerarquia = ["SUPERADMIN", "ADMINISTRADOR", "GERENTE", "SECRETARIA"].includes(
    sesion.rol,
  );
  const mostrarUsuario = puedeVerJerarquia;
  const mostrarGestor = sesion.rol !== "GESTOR";
  const mostrarResponsable = puedeVerJerarquia;
  const etiquetaFiltro = useMemo(() => {
    const partes: string[] = [];
    if (responsableId) {
      const responsable = opciones?.responsables?.find((item) => item.id === responsableId);
      if (responsable) partes.push(`Responsable: ${responsable.codigo} · ${responsable.nombre}`);
    }
    if (usuarioId) {
      const usuario = opciones?.usuarios.find((item) => item.id === usuarioId);
      if (usuario) partes.push(`Usuario: ${usuario.codigo} · ${usuario.nombre}`);
    }
    if (gestorId) {
      const gestor = opciones?.gestores.find((item) => item.id === gestorId);
      if (gestor) partes.push(`Gestor: ${gestor.codigo} · ${gestor.nombre}`);
    }
    if (tipoEmpresa) partes.push(`Empresa tipo ${tipoEmpresa}`);
    if (emisor) partes.push(`Emisor: ${emisor}`);
    if (receptor) partes.push(`Receptor: ${receptor}`);
    if (dia) partes.push(`Día: ${dia}`);
    else if (mes) partes.push(`Mes: ${mes}`);
    else if (desde || hasta) partes.push(`Periodo: ${desde || "inicio"} → ${hasta || "hoy"}`);
    return partes.length > 0 ? partes.join(" · ") : "Todos los registros visibles para este rol";
  }, [desde, dia, emisor, gestorId, hasta, mes, opciones, receptor, responsableId, tipoEmpresa, usuarioId]);

  const cambiar = (clave: string, valor: string) => {
    const siguiente = new URLSearchParams(parametros);
    if (valor) siguiente.set(clave, valor);
    else siguiente.delete(clave);

    if (clave === "responsable_id") {
      siguiente.delete("usuario_id");
      siguiente.delete("gestor_id");
    }
    if (clave === "usuario_id") {
      const gestorActual = opciones?.gestores.find((item) => item.id === gestorId);
      if (!valor || (gestorActual && gestorActual.usuario_id !== valor)) {
        siguiente.delete("gestor_id");
      }
    }

    if (clave === "dia" && valor) {
      siguiente.delete("fecha_desde");
      siguiente.delete("fecha_hasta");
      siguiente.delete("mes");
    }
    if ((clave === "fecha_desde" || clave === "fecha_hasta") && valor) {
      siguiente.delete("dia");
      siguiente.delete("mes");
    }
    if (clave === "mes" && valor) {
      siguiente.delete("dia");
      siguiente.delete("fecha_desde");
      siguiente.delete("fecha_hasta");
    }

    if (clave !== "pagina") {
      siguiente.delete("pagina");
      setSeleccionados(new Set());
      setMensajeLote("");
    }
    if (clave === "mes" && !valor) siguiente.set("mes", "");
    setParametros(siguiente);
  };

  const limpiar = () => setParametros({});
  const alternarPagina = (seleccionar: boolean) => setSeleccionados((actual) => {
    const siguiente = new Set(actual);
    for (const fila of datos?.filas ?? []) {
      if (seleccionar) siguiente.add(fila.expediente_id);
      else siguiente.delete(fila.expediente_id);
    }
    return siguiente;
  });
  const seleccionarFiltro = async () => {
    const ids = await obtener<string[]>(conParametros("/api/v1/expedientes/ids", {
      responsable_id: responsableId,
      usuario_id: usuarioId,
      gestor_id: gestorId,
      tipo_empresa: tipoEmpresa,
      dia: mes ? "" : dia,
      fecha_desde: inicioMes || desde,
      fecha_hasta: finMes || hasta,
      ...parametrosImportes(parametros),
      empresa_emisora: emisor.length === 11 ? undefined : emisor,
      emisor_ruc: emisor.length === 11 ? emisor : undefined,
      empresa_receptora: receptor.length === 11 ? undefined : receptor,
      receptor_ruc: receptor.length === 11 ? receptor : undefined,
      limit: "1000",
    }));
    setSeleccionados(new Set(ids));
    const total = datos?.total_registros ?? 0;
    setMensajeLote(ids.length < total
      ? `Seleccionados ${ids.length} expedientes de ${total}. El filtro supera el máximo seleccionable por operación; reduce el rango para abarcarlo completo.`
      : `Seleccionados ${ids.length} expedientes del filtro actual.`);
  };
  const eliminarSeleccion = async () => {
    if (!seleccionados.size || eliminandoLote || !capacidades?.puede_retirar) return;
    const ids = [...seleccionados];
    const responsable = sesion.rol === "RESPONSABLE";
    const motivo = responsable ? window.prompt(`Motivo para solicitar a Administración el retiro de ${ids.length} expediente(s) (mínimo 8 caracteres):`) : null;
    if (responsable && (motivo === null || motivo.trim().length < 8)) {
      if (motivo !== null) setMensajeLote("Escribe un motivo de al menos 8 caracteres.");
      return;
    }
    const confirmar = window.confirm(responsable
      ? `Se enviarán ${ids.length} solicitudes MISD. Administración deberá aprobarlas y tú completar la ejecución. ¿Continuar?`
      : `Se eliminarán definitivamente ${ids.length} expedientes y todos sus documentos vinculados. ¿Continuar?`);
    if (!confirmar) return;
    setEliminandoLote(true);
    const procesados: string[] = [];
    const fallidos: string[] = [];
    let archivosPendientes = 0;
    try {
      for (const id of ids) {
        try {
          if (responsable) {
            await enviarJson("/api/v1/misd/solicitudes", "POST", { expediente_id: id, motivo: motivo?.trim() });
          } else {
            const resultado = await eliminar(`/api/v1/expedientes/${id}`) as { archivos_pendientes?: number };
            archivosPendientes += resultado.archivos_pendientes ?? 0;
          }
          procesados.push(id);
        } catch (error) {
          fallidos.push(`${id}: ${error instanceof Error ? error.message : String(error)}`);
        }
      }
      setSeleccionados((actual) => new Set([...actual].filter((id) => !procesados.includes(id))));
      setMensajeLote(responsable
        ? `${procesados.length} solicitud(es) MISD enviadas; ${fallidos.length} fallida(s).`
        : `${procesados.length} de ${ids.length} expedientes eliminados; ${fallidos.length} fallida(s).${archivosPendientes ? ` ${archivosPendientes} archivo(s) esperan limpieza física.` : ""}`);
      if (fallidos.length) setMensajeLote((actual) => `${actual} ${fallidos.slice(0, 3).join(" · ")}`);
      if (procesados.length) recargar();
    } finally {
      setEliminandoLote(false);
    }
  };

  return (
    <>
      <div className="encabezado-pagina">
        <div>
          <h2>Base de registros</h2>
          <ExportarExcel listado="registros" ruta={ruta} />
          <p className="tenue">
            Compras con totales, propiedad, emisor, receptor y documentación del expediente.
          </p>
        </div>
        <button type="button" className="secundario" onClick={recargar} disabled={cargando}>
          {cargando ? "Actualizando…" : "Actualizar registros"}
        </button>
      </div>

      <section className="panel-configuracion">
        <strong>Resumen del filtro actual</strong>
        <p className="tenue">{etiquetaFiltro}</p>
        <div className="tarjetas registros-resumen">
          <div className="tarjeta borde-verde">
            <span className="cifra">{datos?.total_registros ?? 0}</span>
            <span>Registros filtrados</span>
          </div>
          <div className="tarjeta borde-verde">
            <span className="cifra">{formatearMonto("PEN", datos?.total_pen ?? "0")}</span>
            <span>Total PEN del filtro</span>
          </div>
          <div className="tarjeta borde-verde">
            <span className="cifra">{formatearMonto("USD", datos?.total_usd ?? "0")}</span>
            <span>Total USD del filtro</span>
          </div>
        </div>
      </section>

      <div className="filtros filtros-documentos">
        <select aria-label="Tipo de empresa" value={tipoEmpresa} onChange={(e) => cambiar("tipo_empresa", e.target.value)}>
          <option value="">Todas las empresas</option>
          <option value="A">Tipo A</option>
          <option value="B">Tipo B</option>
        </select>
        <FiltroJerarquia sesion={sesion} responsableId={responsableId} usuarioId={usuarioId} gestorId={gestorId} cambiar={cambiar} />
        <input
          placeholder="Emisor: RUC o razón social"
          value={emisor}
          onChange={(e) => cambiar("emisor", e.target.value)}
        />
        <input
          placeholder="Receptor: RUC o razón social"
          value={receptor}
          onChange={(e) => cambiar("receptor", e.target.value)}
        />
        <label className="filtro-fecha">
          Día
          <input type="date" value={dia} onChange={(e) => cambiar("dia", e.target.value)} />
        </label>
        <label className="filtro-fecha">
          Desde
          <input type="date" value={desde} onChange={(e) => cambiar("fecha_desde", e.target.value)} />
        </label>
        <label className="filtro-fecha">
          Hasta
          <input type="date" value={hasta} onChange={(e) => cambiar("fecha_hasta", e.target.value)} />
        </label>
        <label className="filtro-fecha">
          Mes
          <input type="month" value={mes} onChange={(e) => cambiar("mes", e.target.value)} />
        </label>
        <button className="secundario" onClick={limpiar}>Limpiar filtros</button>
      </div>
      <FiltroImportes parametros={parametros} aplicar={(siguiente) => {
        setSeleccionados(new Set()); setMensajeLote("");
        setParametros(siguiente);
      }} />

      {capacidades?.puede_retirar && <div className="acciones" aria-label="Eliminación de expedientes seleccionados">
        <label>
          <input type="checkbox" aria-label="Seleccionar registros de esta página" checked={(datos?.filas.length ?? 0) > 0 && (datos?.filas ?? []).every((f) => seleccionados.has(f.expediente_id))} onChange={(e) => alternarPagina(e.target.checked)} />
          Seleccionar página
        </label>
        <button type="button" onClick={() => void seleccionarFiltro()}>Seleccionar todo el filtro (máximo 1000)</button>
        <button type="button" disabled={!seleccionados.size || eliminandoLote} className="peligro" onClick={() => void eliminarSeleccion()}>
          {eliminandoLote ? "Procesando…" : sesion.rol === "RESPONSABLE" ? `Solicitar retiro MISD (${seleccionados.size})` : `Eliminar seleccionados (${seleccionados.size})`}
        </button>
        {seleccionados.size > 0 && <button type="button" onClick={() => setSeleccionados(new Set())}>Limpiar selección</button>}
      </div>}
      {mensajeLote && <p role="status" className="tenue">{mensajeLote}</p>}

      <Estado cargando={cargando} error={error} vacio={datos?.filas.length === 0}>
        <div className="tabla-responsive">
          <table className="tabla-registros">
            <thead>
              <tr>
                <th>Estado</th>
              <th>Seleccionar</th>
                {mostrarResponsable && <EncabezadoOrden campo="responsable" orden={orden} cambiar={cambiar}>Responsable</EncabezadoOrden>}
                {mostrarUsuario && <EncabezadoOrden campo="usuario" orden={orden} cambiar={cambiar}>Usuario</EncabezadoOrden>}
                {mostrarGestor && <EncabezadoOrden campo="gestor" orden={orden} cambiar={cambiar}>Gestor</EncabezadoOrden>}
                <EncabezadoOrden campo="fecha_documento" orden={orden} cambiar={cambiar}>Fecha documento</EncabezadoOrden>
                <EncabezadoOrden campo="fecha_carga" orden={orden} cambiar={cambiar}>Fecha de carga</EncabezadoOrden>
                <EncabezadoOrden campo="tipo_empresa" orden={orden} cambiar={cambiar}>Tipo empresa</EncabezadoOrden>
                <EncabezadoOrden campo="correlativo" orden={orden} cambiar={cambiar}>Correlativo</EncabezadoOrden>
                <EncabezadoOrden className="columna-empresa" campo="emisor" orden={orden} cambiar={cambiar}>Emisor</EncabezadoOrden>
                <EncabezadoOrden className="columna-empresa" campo="receptor" orden={orden} cambiar={cambiar}>Receptor</EncabezadoOrden>
                <EncabezadoOrden className="num" campo="monto" orden={orden} cambiar={cambiar}>Monto</EncabezadoOrden>
                <th scope="col">CPE</th>
                <th>Documentación / opciones</th>
              </tr>
            </thead>
            <tbody>
              {datos?.filas.map((fila) => (
                <FilaRegistro
                  key={fila.expediente_id}
                  fila={fila}
                  sesion={sesion}
                  mostrarResponsable={mostrarResponsable}
                  mostrarUsuario={mostrarUsuario}
                  mostrarGestor={mostrarGestor}
                  alCambiar={recargar}
                  alSeleccionar={(activo) => setSeleccionados((actual) => {
                    const siguiente = new Set(actual);
                    if (activo) siguiente.add(fila.expediente_id);
                    else siguiente.delete(fila.expediente_id);
                    return siguiente;
                  })}
                  seleccionado={seleccionados.has(fila.expediente_id)}
                  puedeSolicitarMisd={sesion.rol === "RESPONSABLE" && (capacidades?.puede_retirar ?? false)}
                />
              ))}
            </tbody>
          </table>
        </div>
      </Estado>

      <Paginacion
        pagina={pagina}
        hayMas={(datos?.filas.length ?? 0) === POR_PAGINA}
        total={datos?.total_registros}
        porPagina={POR_PAGINA}
        alCambiar={(p) => cambiar("pagina", String(p))}
      />
    </>
  );
}

function FilaRegistro({
  fila,
  sesion,
  mostrarResponsable,
  mostrarUsuario,
  mostrarGestor,
  alCambiar,
  alSeleccionar,
  seleccionado,
  puedeSolicitarMisd,
}: {
  fila: RegistroFila;
  sesion: SesionActual;
  mostrarResponsable: boolean;
  mostrarUsuario: boolean;
  mostrarGestor: boolean;
  alCambiar: () => void;
  alSeleccionar: (activo: boolean) => void;
  seleccionado: boolean;
  puedeSolicitarMisd: boolean;
}) {
  const [tipo, setTipo] = useState<TipoDocumento>("COT");
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState("");
  const puedeAdjuntar =
    sesion.rol === "GESTOR" || sesion.rol === "USUARIO" || sesion.rol === "SECRETARIA";

  const opciones = useMemo(() => {
    const todos = [...fila.documentos_requeridos, ...fila.documentos_opcionales];
    return [...new Set(todos)].filter((t) => t !== "FACT" && t !== "RHE");
  }, [fila.documentos_requeridos, fila.documentos_opcionales]);

  const adjuntar = async (e: ChangeEvent<HTMLInputElement>) => {
    const archivo = e.target.files?.[0];
    e.target.value = "";
    if (!archivo) return;
    setOcupado(true);
    setError("");
    try {
      const form = new FormData();
      form.append("archivo", archivo);
      form.append("tipo_documento", tipo);
      form.append("expediente_id", fila.expediente_id);
      await enviarFormulario<Documento>("/api/v1/documentos", form);
      alCambiar();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setOcupado(false);
    }
  };

  const retirar = async () => {
    setOcupado(true);
    setError("");
    try {
      if (sesion.rol === "RESPONSABLE") {
        const motivo = window.prompt("Motivo para solicitar a Administración la eliminación del expediente (mínimo 8 caracteres):");
        if (motivo === null) return;
        if (motivo.trim().length < 8) throw new Error("Escribe un motivo de al menos 8 caracteres.");
        await enviarJson("/api/v1/misd/solicitudes", "POST", { expediente_id: fila.expediente_id, motivo: motivo.trim() });
        alCambiar();
        return;
      }
      const detalle = await obtener<ExpedienteDetalle>(
        `/api/v1/expedientes/${fila.expediente_id}`,
      );
      const nombres = detalle.documentos.slice(0, 20)
        .map((documento) => `• ${documento.nombre_original}`).join("\n");
      const mas = detalle.documentos.length > 20
        ? `\n…y ${detalle.documentos.length - 20} más`
        : "";
      const confirmacion = [
        `Eliminar ${detalle.tipo_comprobante} ${detalle.serie}-${detalle.correlativo}?`,
        `${detalle.documentos.length} archivo(s):`, nombres, mas,
        "Se borrarán los archivos físicos y los datos de la lógica contable. No se puede restaurar.",
      ].filter(Boolean).join("\n");
      if (!window.confirm(confirmacion)) return;
      const resultado = (await eliminar("/api/v1/expedientes/" + fila.expediente_id)) as {
        archivos_pendientes?: number;
      };
      if (resultado.archivos_pendientes) {
        setError(`${resultado.archivos_pendientes} archivo(s) esperan borrado físico.`);
      }
      alCambiar();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setOcupado(false);
    }
  };

  return (
    <tr className={fila.cpe_estado === "INVALIDO" ? "cpe-invalido" : undefined}>
      <td><Semaforo estado={fila.estado} /></td>
      <td><input type="checkbox" aria-label={`Seleccionar expediente ${fila.serie}-${fila.correlativo}`} checked={seleccionado} onChange={(e) => alSeleccionar(e.target.checked)} /></td>
      {mostrarResponsable && (
        <td>{fila.responsable_codigo ? (
          <><strong>{fila.responsable_codigo}</strong><small className="bloque tenue">{fila.responsable_nombre ?? "Sin nombre"}</small></>
        ) : "Sin asignar"}</td>
      )}
      {mostrarUsuario && (
        <td>
          {fila.usuario_codigo ? (
            <><strong>{fila.usuario_codigo}</strong><small className="bloque tenue">{fila.usuario_nombre ?? "Sin nombre"}</small></>
          ) : "—"}
        </td>
      )}
      {mostrarGestor && (
        <td>
          {fila.gestor_codigo ? (
            <><strong>{fila.gestor_codigo}</strong><small className="bloque tenue">{fila.gestor_nombre ?? "Sin nombre"}</small></>
          ) : "Sin gestor"}
        </td>
      )}
      <td>{formatearFecha(fila.fecha_emision)}</td>
      <td>{fila.fecha_carga ? formatearFecha(fila.fecha_carga) : "Sin carga"}</td>
      <td>{fila.tipo_empresa ? `Tipo ${fila.tipo_empresa}` : "Sin clasificar"}</td>
      <td>
        <Link to={"/expedientes/" + fila.expediente_id}>
          {fila.tipo_comprobante + " " + fila.serie + "-" + fila.correlativo}
        </Link>
      </td>
      <td className="columna-empresa"><strong>{fila.emisor_razon_social || "Sin razón social"}</strong><small className="bloque tenue">RUC {fila.emisor_ruc}</small></td>
      <td className="columna-empresa"><strong>{fila.receptor_razon_social || "Sin razón social"}</strong><small className="bloque tenue">RUC {fila.receptor_ruc}</small></td>
      <td className="num">{formatearMonto(fila.moneda, fila.importe_total)}</td>
      <CeldaCpe estado={fila.cpe_estado}>
        {fila.cpe_estado === "INVALIDO" && ROLES_CORRECCION_CPE.includes(sesion.rol) && (
          <Link to={`/expedientes/${fila.expediente_id}`}>Revisar y reprocesar</Link>
        )}
      </CeldaCpe>
      <td>
        <div className="acciones-registro">
          <a href={urlZipExpediente(fila.expediente_id)}>Descargar ZIP</a>
          <a href={urlPdfExpediente(fila.expediente_id)}>Descargar PDF</a>
          <small>
            Presentes: {fila.documentos_presentes.map((t) => ETIQUETA_TIPO_DOCUMENTO[t]).join(", ") || "ninguno"}
          </small>
          {fila.documentos_faltantes.length > 0 && (
            <small className="resultado-error">
              Faltan: {fila.documentos_faltantes.map((t) => ETIQUETA_TIPO_DOCUMENTO[t]).join(", ")}
            </small>
          )}
          {puedeAdjuntar && opciones.length > 0 && (
            <div className="adjuntar-registro">
              <select value={tipo} onChange={(e) => setTipo(e.target.value as TipoDocumento)}>
                {opciones.map((t) => {
                  const obligatorio = fila.documentos_requeridos.includes(t);
                  return (
                    <option key={t} value={t}>
                      {ETIQUETA_TIPO_DOCUMENTO[t]} · {obligatorio ? "obligatorio" : "opcional"}
                    </option>
                  );
                })}
              </select>
              <label className="boton-enlace">
                {ocupado ? "Procesando…" : "Adjuntar"}
                <input type="file" hidden disabled={ocupado} onChange={adjuntar} />
              </label>
            </div>
          )}
          <div>
            <Link to={"/expedientes/" + fila.expediente_id}>Ver expediente</Link>
            {fila.puede_eliminar ? (
              <>
                {" · "}
                <button className="peligro enlace-boton" disabled={ocupado} onClick={retirar}>Eliminar expediente</button>
              </>
            ) : puedeSolicitarMisd ? <><br /><button className="peligro enlace-boton" disabled={ocupado} onClick={retirar}>Solicitar aprobación MISD</button></> : null}
          </div>
          {error && <small className="error bloque">{error}</small>}
        </div>
      </td>
    </tr>
  );
}
