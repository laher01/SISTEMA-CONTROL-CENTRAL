import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { urlArchivo, useDatos } from "../api";
import type { Documento, ExpedienteDetalle } from "../tipos";
import "./DocumentosEmpresa.css";

const POR_PAGINA = 20;
const ESPERA_DOBLE_CLIC = 500;

export default function DocumentosEmpresa({ nombre, filtros, cerrar }: {
  nombre: string;
  filtros: string;
  cerrar: () => void;
}) {
  const dialogo = useRef<HTMLDialogElement>(null);
  const [pagina, setPagina] = useState(1);
  const { datos: resumen, error: errorResumen } = useDatos<{ total_documentos: number }>(
    "/api/v1/documentos/resumen?" + filtros,
  );
  const paginas = Math.max(1, Math.ceil((resumen?.total_documentos ?? 0) / POR_PAGINA));
  const actual = resumen ? Math.min(pagina, paginas) : pagina;
  const consulta = new URLSearchParams(filtros);
  consulta.set("limit", String(POR_PAGINA));
  consulta.set("offset", String((actual - 1) * POR_PAGINA));
  const { datos, error, cargando } = useDatos<Documento[]>("/api/v1/documentos?" + consulta);

  useEffect(() => {
    const ventana = dialogo.current;
    ventana?.showModal();
    return () => ventana?.close();
  }, []);

  return (
    <dialog ref={dialogo} className="documentos-empresa" aria-labelledby="titulo-documentos-empresa"
      onCancel={(evento) => { evento.preventDefault(); cerrar(); }}>
      <header>
        <h3 id="titulo-documentos-empresa">Documentos de {nombre}</h3>
        <button type="button" onClick={cerrar}>Cerrar</button>
      </header>
      <p>Pasa el puntero sobre el comprobante para verlo. Un clic abre el archivo y dos clics abren el expediente.</p>
      <div className="documentos-empresa-tabla" aria-busy={cargando}>
        {cargando && <p role="status">Cargando documentos…</p>}
        {error && <p role="alert">{error}</p>}
        <table>
          <thead><tr><th>Archivo</th><th>Tipo</th><th>Estado</th><th>Fecha emisión</th><th>Comprobante</th></tr></thead>
          <tbody>
            {(datos ?? []).map((documento) => (
              <tr key={documento.id}>
                <td>{documento.nombre_original}</td>
                <td>{documento.tipo_documento ?? "—"}</td>
                <td>{documento.estado}</td>
                <td>{documento.fecha_emision ?? "—"}</td>
                <td><Comprobante documento={documento} /></td>
              </tr>
            ))}
            {!cargando && !error && !datos?.length && (
              <tr><td colSpan={5}>Sin documentos para los filtros seleccionados.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {errorResumen && <p role="alert">No se pudo consultar el total de documentos.</p>}
      {paginas > 1 && (
        <nav className="documentos-empresa-paginas" aria-label="Páginas de documentos">
          <button type="button" disabled={actual === 1} onClick={() => setPagina(actual - 1)}>Anterior</button>
          <label>Página <select value={actual} onChange={(evento) => setPagina(Number(evento.target.value))}>
            {Array.from({ length: paginas }, (_, indice) => (
              <option key={indice + 1} value={indice + 1}>{indice + 1}</option>
            ))}
          </select> de {paginas}</label>
          <button type="button" disabled={actual === paginas} onClick={() => setPagina(actual + 1)}>Siguiente</button>
        </nav>
      )}
    </dialog>
  );
}

function esComprobante(documento: Documento) {
  return documento.tipo_documento === "FACT" || documento.tipo_documento === "RHE";
}

function Comprobante({ documento }: { documento: Documento }) {
  const [vista, setVista] = useState(false);
  const [consultado, setConsultado] = useState(false);
  const aperturaPendiente = useRef(false);
  const [posicion, setPosicion] = useState({ top: 0, left: 0 });
  const urlActual = useRef<string | null>(null);
  const temporizador = useRef<number | undefined>(undefined);
  const enlaceExpediente = documento.expediente_id
    ? "/expedientes/" + encodeURIComponent(documento.expediente_id)
    : null;
  const { datos: expediente, cargando } = useDatos<ExpedienteDetalle>(
    consultado && enlaceExpediente && !esComprobante(documento) ? "/api/v1" + enlaceExpediente : null,
  );
  const comprobantes = expediente?.documentos.filter(esComprobante) ?? [];
  const relacionado = comprobantes.find((candidato) =>
    candidato.serie === expediente?.serie && candidato.correlativo === expediente?.correlativo,
  ) ?? (comprobantes.length === 1 ? comprobantes[0] : undefined);
  const archivo = esComprobante(documento) ? documento : relacionado;
  const url = archivo ? urlArchivo(archivo.id) : null;
  const etiqueta = [documento.serie, documento.correlativo].filter(Boolean).join("-") || "Comprobante";

  useEffect(() => () => window.clearTimeout(temporizador.current), []);

  useEffect(() => {
    urlActual.current = url;
    if (aperturaPendiente.current && url) {
      aperturaPendiente.current = false;
      window.open(url, "_blank", "noopener,noreferrer");
    }
  }, [url]);

  function mostrar(elemento: HTMLElement) {
    const rectangulo = elemento.getBoundingClientRect();
    setPosicion({
      top: Math.max(8, Math.min(rectangulo.bottom + 6, window.innerHeight - 288)),
      left: Math.max(8, Math.min(rectangulo.right, window.innerWidth - 336)),
    });
    setConsultado(true);
    setVista(true);
  }

  if (!enlaceExpediente && !url) return etiqueta;

  return (
    <span className="documentos-empresa-comprobante">
      <button type="button" className="boton-archivo"
        aria-label={`${etiqueta}: abrir comprobante, doble clic para abrir expediente`}
        onMouseEnter={(evento) => mostrar(evento.currentTarget)}
        onMouseLeave={() => setVista(false)}
        onFocus={(evento) => mostrar(evento.currentTarget)}
        onBlur={() => setVista(false)}
        onClick={(evento) => {
          if (evento.detail > 1) return;
          if (url && (!enlaceExpediente || evento.detail === 0)) {
            window.open(url, "_blank", "noopener,noreferrer");
            return;
          }
          if (!url) mostrar(evento.currentTarget);
          window.clearTimeout(temporizador.current);
          temporizador.current = window.setTimeout(() => {
            if (urlActual.current) window.open(urlActual.current, "_blank", "noopener,noreferrer");
            else aperturaPendiente.current = true;
          }, ESPERA_DOBLE_CLIC);
        }}
        onDoubleClick={() => {
          if (!enlaceExpediente) return;
          window.clearTimeout(temporizador.current);
          aperturaPendiente.current = false;
          window.open(enlaceExpediente, "_blank", "noopener,noreferrer");
        }}
      >{etiqueta}</button>
      {url && <a href={url} target="_blank" rel="noopener noreferrer">Archivo</a>}
      {enlaceExpediente && <Link to={enlaceExpediente} target="_blank" rel="noopener noreferrer">Expediente</Link>}
      {vista && (
        <span className="documentos-empresa-vista" style={posicion}>
          {url && archivo?.mime_type === "application/pdf" ? (
            <iframe src={url} title={`Vista previa de ${etiqueta}`} tabIndex={-1} />
          ) : url && archivo?.mime_type.startsWith("image/") ? (
            <img src={url} alt={`Vista previa de ${etiqueta}`} />
          ) : <span>{cargando ? "Cargando comprobante…" : "Vista previa no disponible."}</span>}
        </span>
      )}
    </span>
  );
}
