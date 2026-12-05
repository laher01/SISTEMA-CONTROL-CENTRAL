import { conParametros, useDatos } from "../api";
import { formatearMonto } from "../formato";
import type { Moneda } from "../tipos";

interface Movimiento {
  pedido_id: string | null;
  receptor_id: string;
  ruc: string;
  empresa: string;
  usuario_id: string | null;
  usuario: string;
  tipo: string | null;
  expedientes: number;
  importe: string;
}

export function usePeriodoPedidos(visible: boolean) {
  return useDatos<{ mes: string }>(visible ? "/api/v1/expedientes/periodo-inicial" : null);
}

export function useProduccionPedidos(mes: string, moneda: string, visible: boolean) {
  return useDatos<Movimiento[]>(
    visible && mes ? conParametros("/api/v1/dashboard/produccion-pedidos", { mes, moneda }) : null,
  );
}

function acumular(filas: Movimiento[]) {
  const total = { a: 0, b: 0, sinTipo: 0, expedientes: 0 };
  for (const fila of filas) {
    const campo = fila.tipo === "A" ? "a" : fila.tipo === "B" ? "b" : "sinTipo";
    total[campo] += Math.round(Number(fila.importe) * 100);
    total.expedientes += fila.expedientes;
  }
  return total;
}

export function TarjetasProduccion({ produccion, moneda, pedido, saldo }: {
  produccion: ReturnType<typeof useProduccionPedidos>;
  moneda: Moneda;
  pedido: number;
  saldo: number;
}) {
  if (produccion.error) return <p role="alert">{produccion.error}</p>;
  if (produccion.cargando || !produccion.datos) return <p>Cargando producción del mes…</p>;
  const { a, b, sinTipo } = acumular(produccion.datos);
  const tarjetas: [string, number][] = [
    ["Tipo A real", a / 100],
    ["Tipo B real", b / 100],
  ];
  if (sinTipo !== 0) tarjetas.push(["Sin clasificación", sinTipo / 100]);
  tarjetas.push(
    ["Total real del mes", (a + b + sinTipo) / 100],
    ["Pedido Tipo B", pedido],
    ["Saldo del pedido Tipo B", saldo],
  );
  return <div className="tarjetas" aria-label="Resumen mensual"
    style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 13rem), 1fr))" }}>
    {tarjetas.map(([titulo, monto]) => <div key={titulo} className="tarjeta">
      <span>{titulo}</span>
      <strong className="cifra">{formatearMonto(moneda, monto)}</strong>
    </div>)}
  </div>;
}

export function TarjetasPedidosGerencia({ filas, moneda, pedido, saldo }: {
  filas: Movimiento[];
  moneda: Moneda;
  pedido: number;
  saldo: number;
}) {
  const { a, b, sinTipo } = acumular(filas);
  const dentro = pedido - saldo;
  const fuera = b - dentro;
  const monto = (centimos: number) => formatearMonto(moneda, centimos / 100);

  return <section aria-label="Resumen mensual de pedidos">
    <div className="tarjetas tarjetas-pedidos-gerencia">
      <div className="tarjeta">
        <h3>Tipo B · avance del pedido</h3>
        <dl>
          <div><dt>Monto pedido</dt><dd>{monto(pedido)}</dd></div>
          <div><dt>Ingresado dentro de los pedidos</dt><dd>{monto(dentro)}</dd></div>
          <div><dt>{saldo < 0 ? "Exceso del pedido" : "Saldo por cubrir"}</dt><dd>{monto(Math.abs(saldo))}</dd></div>
          <div className="tarjetas-pedidos-desglose">
            <dt>Fuera de pedido</dt><dd>{fuera > 0 ? "+ " : ""}{monto(fuera)}</dd>
          </div>
          <div><dt>Total Tipo B del mes</dt><dd>{monto(b)}</dd></div>
        </dl>
      </div>
      <div className="tarjeta">
        <h3>Tipo A · producción del mes</h3>
        <strong className="cifra">{monto(a)}</strong>
      </div>
    </div>
    <div className="tarjeta tarjetas-pedidos-total">
      {sinTipo !== 0 && <span>Sin clasificación · {monto(sinTipo)}</span>}
      <span>{sinTipo === 0 ? "Total del mes · Tipo A + Tipo B" : "Total del mes · incluye sin clasificación"}</span>
      <strong className="cifra">{monto(a + b + sinTipo)}</strong>
    </div>
  </section>;
}

export function TablaProduccion({ filas, moneda, porUsuario, titulo }: {
  filas: Movimiento[];
  moneda: Moneda;
  porUsuario: boolean;
  titulo: string;
}) {
  const grupos = new Map<string, [Movimiento, ...Movimiento[]]>();
  for (const fila of filas) {
    const clave = porUsuario ? (fila.usuario_id ?? "") : fila.receptor_id;
    const grupo = grupos.get(clave);
    if (grupo) grupo.push(fila);
    else grupos.set(clave, [fila]);
  }
  const ordenados = [...grupos.values()].sort(([a], [b]) =>
    (porUsuario ? a.usuario.localeCompare(b.usuario, "es-PE", { numeric: true }) : 0)
    || a.empresa.localeCompare(b.empresa, "es-PE"),
  );
  const mostrarSinTipo = filas.some((fila) => fila.tipo !== "A" && fila.tipo !== "B");
  function celdas(grupo: Movimiento[]) {
    const { a, b, sinTipo, expedientes } = acumular(grupo);
    return <>
      <td className="num">{expedientes}</td>
      <td className="num">{formatearMonto(moneda, a / 100)}</td>
      <td className="num">{formatearMonto(moneda, b / 100)}</td>
      {mostrarSinTipo && <td className="num">{formatearMonto(moneda, sinTipo / 100)}</td>}
      <td className="num">{formatearMonto(moneda, (a + b + sinTipo) / 100)}</td>
    </>;
  }
  return <section className="panel-configuracion">
    <h3>{titulo}</h3>
    {filas.length === 0 ? <p>Sin movimiento en este bloque.</p> :
      <div style={{ overflowX: "auto" }}><table>
        <thead><tr><th>{porUsuario ? "Usuario" : "Empresa receptora"}</th>
          <th className="num">Expedientes</th><th className="num">Tipo A</th><th className="num">Tipo B</th>
          {mostrarSinTipo && <th className="num">Sin clasificación</th>}<th className="num">Total real</th>
        </tr></thead>
        <tbody>{ordenados.map((grupo) => {
          const [fila] = grupo;
          return <tr key={porUsuario ? (fila.usuario_id ?? "") : fila.receptor_id}>
            <td>{porUsuario ? fila.usuario : `${fila.ruc} · ${fila.empresa}`}</td>{celdas(grupo)}
          </tr>;
        })}</tbody>
        <tfoot><tr><th scope="row">Subtotal</th>{celdas(filas)}</tr></tfoot>
      </table></div>}
  </section>;
}
