import { useState } from "react";
import type { AvisoEmpresas } from "../avisoEmpresas";
import "./AvisoEmpresasPanel.css";

export default function AvisoEmpresasPanel({ aviso, consultando, cerrar }: {
  aviso?: AvisoEmpresas;
  consultando: boolean;
  cerrar: () => void;
}) {
  const [pestana, setPestana] = useState<"ssco" | "coactiva">();
  const ssco = (aviso?.hallazgos ?? []).filter(empresa => empresa.ssco !== undefined);
  const coactiva = (aviso?.hallazgos ?? []).filter(empresa => empresa.deuda !== undefined);
  const vista = pestana ?? (ssco.length || !coactiva.length ? "ssco" : "coactiva");
  const esSsco = vista === "ssco";
  const filas = esSsco ? ssco : coactiva;

  return <section className="tarjeta aviso-empresas" aria-label="Aviso de empresas">
    <h2>Aviso de empresas</h2>
    <div className="acciones" role="group" aria-label="Tipo de aviso">
      <button type="button" aria-pressed={esSsco} onClick={() => setPestana("ssco")}>SSCO ({ssco.length})</button>
      <button type="button" aria-pressed={!esSsco} onClick={() => setPestana("coactiva")}>Coactiva ({coactiva.length})</button>
    </div>
    {consultando && <p role="status">Verificando SSCO y deuda coactiva…</p>}
    {aviso?.incompleta && <p role="status">Consulta incompleta. Algún resultado no pudo verificarse o usa un padrón anterior.</p>}
    {filas.length > 0 && <div className="tabla-contenedor aviso-empresas__tabla">
      <table aria-label={esSsco ? "Empresas que figuran en SSCO" : "Empresas con deuda coactiva"}>
        <thead><tr>
          <th scope="col">RUC</th><th scope="col">Razón social</th><th scope="col">Estado</th>
          <th scope="col">{esSsco ? "Corte del padrón" : "Deuda total"}</th>
          {!esSsco && <th scope="col">Registros</th>}
          <th scope="col">Tipo</th><th scope="col">Ruta de pertenencia</th>
        </tr></thead>
        <tbody>{filas.map(empresa => <tr key={empresa.ruc}>
          <td>{empresa.ruc}</td><td>{empresa.razon}</td>
          <td>{esSsco ? "Figura en SSCO" : "Con deuda coactiva"}</td>
          <td>{esSsco ? empresa.ssco || "—" : empresa.deuda ? `S/ ${empresa.deuda}` : "—"}</td>
          {!esSsco && <td>{empresa.registros ?? "—"}</td>}
          <td><span data-tipo={empresa.tipo}>{empresa.tipo ? `Tipo ${empresa.tipo}` : "—"}</span></td>
          <td className="aviso-empresas__ruta">{empresa.rutas.join(" · ") || "—"}</td>
        </tr>)}</tbody>
      </table>
    </div>}
    {!consultando && filas.length === 0 && <p>Sin hallazgos en esta pestaña.</p>}
    {!consultando && <button type="button" onClick={cerrar}>Cerrar aviso</button>}
  </section>;
}
