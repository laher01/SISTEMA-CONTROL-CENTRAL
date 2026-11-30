import { useEffect, useRef, useState } from "react";
import { conParametros, enviarJson } from "../api";

type Resultado = {
  finalizado: boolean;
  expediente_id?: string;
  estado?: string;
  pausa?: string | null;
};

export default function VerificarCpeHistorico({ recargar, seleccionados }: {
  recargar: () => void;
  seleccionados?: ReadonlySet<string>;
}) {
  const esSeleccion = seleccionados !== undefined;
  const [limite, setLimite] = useState(25);
  const [ocupado, setOcupado] = useState(false);
  const [mensaje, setMensaje] = useState("");
  const [error, setError] = useState("");
  const detener = useRef(false);
  const cursor = useRef<string | undefined>(undefined);

  useEffect(() => () => { detener.current = true; }, []);

  const verificar = async () => {
    const seleccion = seleccionados ? [...seleccionados] : null;
    const maximo = seleccion?.length ?? limite;
    if (ocupado || !Number.isInteger(maximo) || maximo < 1 || maximo > 1000) return;
    const alcance = seleccion
      ? `${maximo} expedientes seleccionados. Solo se consultarán facturas sin resultado o pendientes.`
      : `hasta ${maximo} facturas sin resultado CPE a las que tienes acceso, en todas las páginas y sin aplicar los filtros.`;
    if (!window.confirm(`¿Verificar ${alcance} Cada consulta puede consumir una unidad de APIPERU.`)) return;

    detener.current = false;
    setOcupado(true);
    setMensaje("Consultando facturas pendientes…");
    setError("");
    let revisadas = 0;
    let validas = 0;
    let invalidas = 0;
    let pendientes = 0;
    let finalizado = false;
    let procesados = 0;
    let omitidos = 0;
    const resumen = () =>
      `${revisadas} revisadas · ${validas} válidas · ${invalidas} no válidas · ${pendientes} pendientes${esSeleccion ? ` · ${omitidos} omitidos` : ""}`;

    try {
      while (!detener.current && procesados < maximo) {
        const ruta = conParametros("/api/v1/expedientes/verificar-cpe-pendiente", {
          despues_de: seleccion ? undefined : cursor.current,
          seleccionado: seleccion?.[procesados],
        });
        const resultado = await enviarJson<Resultado>(ruta, "POST", {});
        if (resultado.finalizado && seleccion) {
          procesados++;
          omitidos++;
          setMensaje(resumen());
          continue;
        }
        if (resultado.finalizado) {
          cursor.current = undefined;
          finalizado = true;
          break;
        }
        if (resultado.pausa) {
          setError(resultado.pausa);
          break;
        }
        if (!resultado.expediente_id) throw new Error("Respuesta CPE incompleta.");
        if (!seleccion) cursor.current = resultado.expediente_id;
        procesados++;
        revisadas++;
        if (resultado.estado === "VALIDO") validas++;
        else if (resultado.estado === "INVALIDO") invalidas++;
        else pendientes++;
        setMensaje(resumen());
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setMensaje(finalizado && revisadas === 0 ? "No hay más facturas pendientes en este recorrido."
        : finalizado ? `Recorrido terminado · ${resumen()}` : resumen());
      setOcupado(false);
      if (revisadas) recargar();
    }
  };

  return <div className="acciones">
    {!esSeleccion && <label>Máximo de facturas
      <input type="number" min={1} max={1000} value={limite} disabled={ocupado}
        onChange={e => setLimite(Number(e.target.value))} />
    </label>}
    <button type="button" disabled={ocupado || (esSeleccion && !seleccionados?.size)} onClick={() => void verificar()}>
      {esSeleccion ? `Verificar CPE seleccionados (${seleccionados?.size ?? 0})` : "Verificar facturas pendientes de CPE"}
    </button>
    {ocupado && <button type="button" onClick={() => { detener.current = true; }}>Pausar</button>}
    {mensaje && <span role="status">{mensaje}</span>}
    {error && <span role="alert">{error}</span>}
  </div>;
}
