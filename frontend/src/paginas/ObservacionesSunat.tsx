import { useState } from "react";
import { enviarFormulario, urlArchivo } from "../api";

interface Resumen {
  estado: string;
  filas_leidas: number;
  filas_no_leidas: number;
  proveedores: number;
  periodos: Record<string, number>;
  base_observada: string;
  igv_observado: string;
  total_observado: string;
  filas_con_diferencia_aritmetica: number;
  lectura_requiere_revision: boolean;
}

interface Solicitud {
  id: string;
  pagina: number;
  texto: string;
  tipo: string | null;
  requiere_revision: boolean;
  motivo: string;
  menciona_anexo: boolean;
  item_anexo?: string | null;
}
interface Archivo {
  id: string;
  nombre: string;
}
interface Grupo {
  solicitud_id: string;
  tipo: string;
  estado: string;
  archivos: Archivo[];
}
interface Referencia {
  pagina: number;
  periodo: string;
  emisor_ruc: string;
  serie: string;
  correlativo: string;
  fecha_emision: string;
  monto_total?: string;
  estado: string;
  expediente_id: string | null;
  documentos: Grupo[];
}
interface Resultado {
  huella_pdf: string;
  ruc_detectado: string | null;
  ruc_contrastado: string | null;
  solicitudes: Solicitud[];
  confirmados: string[];
  referencias_detectadas: number;
  referencias_en_alcance?: number;
  contraste_bloqueado?: boolean;
  top10_por_proveedor?: boolean;
  advertencias: string[];
  resumen_observaciones: Resumen | null;
  resultados: Referencia[];
}
const tipos: Record<string, string> = {
  FACT: "Factura", RHE: "Recibo por honorarios", GRR: "Guía remitente",
  GRT: "Guía transportista", VCHR: "Voucher", OC: "Orden de compra",
  COT: "Cotización", RET: "Retención",
};
const estados: Record<string, string> = {
  PENDIENTE_CONFIRMACION: "Pendiente de confirmar alcance",
  NO_LOCALIZADO_EN_AMBITO: "No localizado en el ámbito autorizado",
  AMBIGUO: "Coincidencia ambigua, revisar",
  EXPEDIENTE_PENDIENTE_APROBACION: "Expediente pendiente de aprobación",
  ALCANCE_REQUIERE_REVISION: "Alcance requiere revisión manual",
  FUERA_ALCANCE_TOP10: "Fuera de los diez comprobantes seleccionados",
  LOCALIZADO_PARA_REVISION: "Localizado, verificar original",
};
function estadoSinContraste(ref: Referencia) {
  return ["ALCANCE_REQUIERE_REVISION", "FUERA_ALCANCE_TOP10"].includes(ref.estado)
    ? ref.estado : "PENDIENTE_CONFIRMACION";
}
function clave(ref: Referencia) {
  return [ref.emisor_ruc, ref.serie, ref.correlativo, ref.fecha_emision].join("-");
}

export default function ObservacionesSunat() {
  const [archivo, setArchivo] = useState<File | null>(null);
  const [resultado, setResultado] = useState<Resultado | null>(null);
  const [ruc, setRuc] = useState("");
  const [solicitudes, setSolicitudes] = useState<string[]>([]);
  const [alcanceConfirmado, setAlcanceConfirmado] = useState(false);
  const [archivos, setArchivos] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [cargando, setCargando] = useState(false);

  function reiniciar() {
    setResultado(null);
    setSolicitudes([]);
    setArchivos([]);
    setAlcanceConfirmado(false);
    setError("");
  }
  function cambiarSolicitud(id: string, seleccionada: boolean) {
    setSolicitudes(prev => seleccionada ? [...prev, id] : prev.filter(x => x !== id));
    setArchivos([]);
    setAlcanceConfirmado(false);
    setResultado(prev => prev && {
      ...prev, confirmados: [], ruc_contrastado: null,
      resultados: prev.resultados.map(ref => ({
        ...ref, estado: estadoSinContraste(ref), expediente_id: null, documentos: [],
      })),
    });
  }
  async function revisar(contrastar: boolean) {
    if (!archivo || cargando || (contrastar && (!resultado || !alcanceConfirmado
      || resultado.contraste_bloqueado || !solicitudes.length || !/^\d{11}$/.test(ruc)))) return;
    if (!contrastar) reiniciar();
    setError("");
    setArchivos([]);
    if (archivo.size > 20 * 1024 * 1024) {
      setError("El PDF supera el límite de 20 MB.");
      return;
    }
    setCargando(true);
    try {
      const formulario = new FormData();
      formulario.append("archivo", archivo);
      if (ruc) formulario.append("ruc_receptor", ruc);
      if (contrastar && resultado) {
        formulario.append("confirmados", solicitudes.join(","));
        formulario.append("huella_confirmada", resultado.huella_pdf);
      }
      const respuesta = await enviarFormulario<Resultado>("/api/v1/registros/sunat/requerimiento", formulario);
      setResultado(respuesta);
      if (!ruc && respuesta.ruc_detectado) setRuc(respuesta.ruc_detectado);
    } catch (e: unknown) {
      if (contrastar) {
        setResultado(prev => prev && {
          ...prev, confirmados: [], ruc_contrastado: null,
          resultados: prev.resultados.map(ref => ({
            ...ref, estado: estadoSinContraste(ref), expediente_id: null, documentos: [],
          })),
        });
      }
      setError(e instanceof Error ? e.message : "No se pudo revisar el PDF.");
    } finally {
      setCargando(false);
    }
  }
  const seleccionados = resultado?.resultados.flatMap(ref =>
    ref.documentos.flatMap(grupo => grupo.archivos
      .filter(doc => archivos.includes(doc.id))
      .map(doc => ({ ref, grupo, doc }))
    )
  ) ?? [];
  function descargarLista() {
    if (!resultado?.ruc_contrastado || !seleccionados.length || !alcanceConfirmado || cargando) return;
    const plano = (s: string) => s.replace(/[\r\n\t]/g, " ");
    const lineas = seleccionados.map(({ ref, grupo, doc }) => {
      const solicitud = resultado.solicitudes.find(s => s.id === grupo.solicitud_id);
      return [
        clave(ref), grupo.tipo, plano(doc.nombre), doc.id,
        solicitud ? `p. ${solicitud.pagina}: ${plano(solicitud.texto)}` : grupo.solicitud_id,
      ].join("\t");
    });
    const contenido = [
      "FACT CENTRAL – Lista de documentos seleccionados para revisión",
      "No acredita cumplimiento tributario. No es un envío a SUNAT.",
      `RUC del contribuyente: ${resultado.ruc_contrastado}`,
      `SHA-256 del requerimiento: ${resultado.huella_pdf}`,
      "Referencia de factura\tTipo\tArchivo\tID documento\tSolicitud original",
      ...lineas,
    ].join("\n");
    const enlace = document.createElement("a");
    const url = URL.createObjectURL(new Blob([contenido], { type: "text/plain;charset=utf-8" }));
    enlace.href = url;
    enlace.download = "sunat-documentos-seleccionados.txt";
    enlace.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const resumen = resultado?.resumen_observaciones;
  return (
    <section>
      <h2>Fiscalización SUNAT</h2>
      <p>Lee el requerimiento y contrasta los documentos solicitados. No modifica expedientes ni envía archivos a SUNAT.</p>
      <label htmlFor="sunat-pdf">PDF de la esquela o requerimiento (máximo 20 MB)</label>
      <input id="sunat-pdf" type="file" accept=".pdf,application/pdf" disabled={cargando} onChange={(e) => {
        setArchivo(e.target.files?.[0] ?? null);
        setRuc("");
        reiniciar();
      }} />
      <label htmlFor="sunat-ruc">RUC del contribuyente (opcional al iniciar; obligatorio para contrastar)</label>
      <input id="sunat-ruc" inputMode="numeric" maxLength={11} value={ruc} disabled={cargando}
        onChange={e => { setRuc(e.target.value.replace(/\D/g, "")); reiniciar(); }} />
      <button type="button" disabled={!archivo || cargando} onClick={() => void revisar(false)}>
        {cargando ? "Revisando…" : "Leer requerimiento"}
      </button>
      {error && <p role="alert">{error}</p>}
      {resultado && (
        <div aria-live="polite">
          <h3>Solicitudes detectadas</h3>
          <p>Contrasta cada texto con el original. Solo se buscan facturas identificadas en el Anexo 01.2; otros formatos y condiciones requieren revisión.</p>
          <ul>{resultado.advertencias.map(aviso => <li key={aviso}>{aviso}</li>)}</ul>
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead><tr><th>Seleccionar</th><th>Página</th><th>Ítem</th><th>Texto solicitado</th><th>Tipo</th><th>Revisión</th></tr></thead>
              <tbody>{resultado.solicitudes.map(s => (
                <tr key={s.id}>
                  <td><input type="checkbox" aria-label={`Seleccionar ${s.id}`} checked={solicitudes.includes(s.id)}
                    disabled={cargando || s.requiere_revision || !s.tipo}
                    onChange={e => cambiarSolicitud(s.id, e.target.checked)} /></td>
                  <td>{s.pagina}</td><td>{s.item_anexo ?? "—"}</td><td>{s.texto}</td><td>{s.tipo ? tipos[s.tipo] ?? s.tipo : "Otro"}</td>
                  <td>{s.motivo || (s.menciona_anexo ? "Menciona Anexo 01.2" : "Confirmar relación con Anexo 01.2")}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <h3>Contraste con expedientes</h3>
          <p>Facturas identificadas: {resultado.referencias_detectadas}. En alcance: {resultado.referencias_en_alcance ?? resultado.referencias_detectadas}. RUC detectado: {resultado.ruc_detectado ?? "No identificado"}.</p>
          {resultado.top10_por_proveedor && <p>El Anexo 02 limita la búsqueda a hasta diez comprobantes por proveedor.</p>}
          {resultado.contraste_bloqueado && <p role="alert">Revisa el alcance en el PDF original antes de buscar documentos.</p>}
          <label><input type="checkbox" checked={alcanceConfirmado} disabled={cargando}
            onChange={e => { setAlcanceConfirmado(e.target.checked); setArchivos([]); }} />
            Confirmo el RUC, el alcance y que las condiciones de los ítems seleccionados aplican a las facturas del Anexo 01.2.</label>
          <button type="button" disabled={cargando || !alcanceConfirmado || !solicitudes.length
            || !/^\d{11}$/.test(ruc) || resultado.contraste_bloqueado
            || !(resultado.referencias_en_alcance ?? resultado.referencias_detectadas)} onClick={() => void revisar(true)}>
            Buscar documentos solicitados
          </button>
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead><tr><th>Factura del anexo</th><th>Fecha</th><th>Importe del anexo</th><th>Resultado</th><th>Documentos solicitados</th></tr></thead>
              <tbody>{resultado.resultados.map(ref => (
                <tr key={clave(ref)}>
                  <td>{ref.emisor_ruc} · {ref.serie}-{ref.correlativo} (p. {ref.pagina})</td>
                  <td>{ref.fecha_emision}</td><td>{ref.monto_total ?? "—"}</td><td>{estados[ref.estado] ?? ref.estado}</td>
                  <td>{ref.documentos.map(grupo => (
                    <div key={grupo.solicitud_id}>
                      <strong>{grupo.solicitud_id} · {tipos[grupo.tipo] ?? grupo.tipo}</strong>
                      {!grupo.archivos.length && <p>No hay archivo relacionado de este tipo.</p>}
                      {grupo.archivos.map(doc => (
                        <div key={doc.id}>
                          <label><input type="checkbox" checked={archivos.includes(doc.id)}
                            disabled={cargando || !alcanceConfirmado}
                            onChange={e => setArchivos(prev => e.target.checked ? [...new Set([...prev, doc.id])] : prev.filter(id => id !== doc.id))} />
                            Incluir archivo revisado</label>{" "}
                          <a href={urlArchivo(doc.id)} target="_blank" rel="noopener noreferrer">{doc.nombre}</a>
                        </div>
                      ))}
                    </div>
                  ))}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {resultado.ruc_contrastado && (
            <p>Archivos seleccionados: {new Set(seleccionados.map(x => x.doc.id)).size}. <button type="button"
              disabled={!seleccionados.length || !alcanceConfirmado || cargando} onClick={descargarLista}>Descargar lista de preparación</button></p>
          )}
          {resumen && <>
            <h3>Resumen de observaciones (Anexo 01.2)</h3>
            <p>La lectura no acredita operaciones ni determina crédito fiscal. Contraste con el original.</p>
            <dl>
              <dt>Filas leídas</dt><dd>{resumen.filas_leidas}</dd>
              <dt>Filas no leídas detectadas</dt><dd>{resumen.filas_no_leidas}</dd>
              <dt>Proveedores</dt><dd>{resumen.proveedores}</dd>
              <dt>Base observada</dt><dd>{resumen.base_observada}</dd>
              <dt>IGV observado</dt><dd>{resumen.igv_observado}</dd>
              <dt>Total observado</dt><dd>{resumen.total_observado}</dd>
              <dt>Filas con diferencia aritmética</dt><dd>{resumen.filas_con_diferencia_aritmetica}</dd>
            </dl>
            <table>
              <thead><tr><th>Periodo</th><th>Filas leídas</th></tr></thead>
              <tbody>{Object.entries(resumen.periodos).sort(([a], [b]) => a.localeCompare(b)).map(([periodo, filas]) => (
                <tr key={periodo}><td>{periodo}</td><td>{filas}</td></tr>
              ))}</tbody>
            </table>
          </>}
        </div>
      )}
    </section>
  );
}
