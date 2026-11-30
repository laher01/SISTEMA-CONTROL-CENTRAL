import { useEffect, useRef, useState, type FormEvent } from "react";

import { enviarJson, urlArchivo } from "../api";
import type { Documento } from "../tipos";

export const ROLES_CORRECCION_CPE = ["ADMINISTRADOR", "RESPONSABLE", "USUARIO", "GESTOR"];

function importeLeido(documento: Documento): string | undefined {
  const datos = documento.datos_extraidos as {
    procesamiento_documental?: {
      extraccion_estructurada?: { campos?: { importe_total?: { valor?: unknown } } };
    };
  } | null;
  const valor = datos?.procesamiento_documental?.extraccion_estructurada?.campos?.importe_total?.valor;
  return typeof valor === "string" && /^\d+(\.\d{1,2})?$/.test(valor) ? valor : undefined;
}

export default function ReprocesarFactura({ expedienteId, documento, importe, moneda, alGuardar }: {
  expedienteId: string;
  documento: Documento;
  importe: string;
  moneda: string;
  alGuardar: () => void;
}) {
  const dialogo = useRef<HTMLDialogElement>(null);
  const [abierto, setAbierto] = useState(false);
  const [leyendo, setLeyendo] = useState(false);
  const [guardando, setGuardando] = useState(false);
  const [valor, setValor] = useState("");
  const [sugerencia, setSugerencia] = useState<string>();
  const [error, setError] = useState("");
  const [resultado, setResultado] = useState("");

  useEffect(() => {
    if (abierto) dialogo.current?.showModal();
  }, [abierto]);

  async function reprocesar() {
    setAbierto(true);
    setLeyendo(true);
    setError("");
    setValor("");
    setSugerencia(undefined);
    setResultado("");
    try {
      const leido = await enviarJson<Documento>(
        `/api/v1/documentos/${documento.id}/procesar?forzar=true`, "POST",
      );
      const total = importeLeido(leido);
      setSugerencia(total);
      setValor(total ?? "");
    } catch (fallo) {
      setError("No se pudo releer el PDF. Puedes cotejarlo e ingresar el total. " +
        (fallo instanceof Error ? fallo.message : ""));
    } finally {
      setLeyendo(false);
    }
  }

  async function guardar(evento: FormEvent<HTMLFormElement>) {
    evento.preventDefault();
    setGuardando(true);
    setError("");
    try {
      const respuesta = await enviarJson<{ estado: string | null; pausa: string | null }>(
        `/api/v1/expedientes/${expedienteId}/corregir-importe-cpe`, "POST",
        { documento_id: documento.id, importe_total: valor.replace(",", ".") },
      );
      setResultado(respuesta.estado === "VALIDO" ? "Importe confirmado. CPE válido."
        : respuesta.estado === "INVALIDO" ? "Importe confirmado. El CPE sigue figurando como inválido."
        : respuesta.pausa ?? "Importe confirmado. La consulta CPE quedó pendiente.");
      dialogo.current?.close();
      alGuardar();
    } catch (fallo) {
      setError(fallo instanceof Error ? fallo.message : "No se pudo confirmar el importe.");
    } finally {
      setGuardando(false);
    }
  }

  return (
    <div>
      <button type="button" onClick={() => void reprocesar()} disabled={leyendo || guardando}>Reprocesar factura</button>
      {resultado && <p role="status">{resultado}</p>}
      {abierto && <dialog ref={dialogo} aria-labelledby="titulo-reprocesar-factura"
        onCancel={(evento) => { if (guardando) evento.preventDefault(); }}
        onClose={() => setAbierto(false)}>
        <h3 id="titulo-reprocesar-factura">Revisar importe de la factura</h3>
        <p><a href={urlArchivo(documento.id)} target="_blank" rel="noopener noreferrer">Abrir PDF original</a></p>
        <p>Importe registrado: {moneda} {importe}. {sugerencia && `Importe leído: ${moneda} ${sugerencia}.`}</p>
        {error && <p role="alert">{error}</p>}
        {leyendo ? <p role="status">Releyendo factura…</p> : (
          <form onSubmit={(evento) => void guardar(evento)}>
            <label>Importe total confirmado
              <input required inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?"
                value={valor} onChange={(evento) => setValor(evento.target.value)} />
            </label>
            <button type="submit" disabled={guardando}>Guardar y verificar CPE</button>
          </form>
        )}
        <button type="button" disabled={guardando} onClick={() => dialogo.current?.close()}>Cerrar</button>
      </dialog>}
    </div>
  );
}
