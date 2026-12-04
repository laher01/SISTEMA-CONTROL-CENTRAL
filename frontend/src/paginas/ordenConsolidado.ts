export type FilaConsolidado = {
  id: string;
  codigo: string;
  nombre: string;
  registros: number;
  monto: string;
  monto_tipo_a: string;
  monto_tipo_b: string;
};

export function ordenarConsolidado(filas: FilaConsolidado[], orden: string) {
  const descendente = orden.startsWith("-");
  const campo = orden.replace(/^-/, "");
  const compararTexto = (a: string, b: string) =>
    a.localeCompare(b, "es", { numeric: true, sensitivity: "base" });

  return [...filas].sort((a, b) => {
    let diferencia: number;
    switch (campo) {
      case "registros":
        diferencia = a.registros - b.registros;
        break;
      case "monto":
      case "monto_tipo_a":
      case "monto_tipo_b":
        diferencia = Number(a[campo]) - Number(b[campo]);
        break;
      default:
        diferencia = compararTexto(a.nombre, b.nombre) || compararTexto(a.codigo, b.codigo);
    }
    return (descendente ? -diferencia : diferencia) || compararTexto(a.id, b.id);
  });
}
