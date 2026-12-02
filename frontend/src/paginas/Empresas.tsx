import { formatearFecha } from "../formato";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { enviarJson, useDatos } from "../api";
import "./EmpresasConsultas.css";
import ConsultaProveedor from "../componentes/ConsultaProveedor";
import ConsultaRucSunat from "../componentes/ConsultaRucSunat";
import { Estado } from "../componentes";
import type {
  ClasificacionProveedor,
  Empresa,
  SesionActual,
} from "../tipos";

type Campo = "autorizada" | "agente_retencion";
type PestanaEmpresa = "PROVEEDORES" | "CLIENTES";
type OrdenEmpresas = "ruc" | "razon_social" | "usuario" | "tipo" | "autorizada";

export function ordenarEmpresas(
  empresas: Empresa[],
  orden: OrdenEmpresas,
  direccion: "asc" | "desc",
): Empresa[] {
  const compararTexto = (a: string, b: string) =>
    a.localeCompare(b, "es", { numeric: true, sensitivity: "base" });
  return [...empresas].sort((a, b) => {
    let comparacion = 0;
    if (orden === "ruc") comparacion = compararTexto(a.ruc, b.ruc);
    if (orden === "razon_social") comparacion = compararTexto(a.razon_social, b.razon_social);
    if (orden === "usuario") comparacion = compararTexto(
      (a.usuarios ?? []).map((u) => `${u.codigo} ${u.nombre}`).join(" "),
      (b.usuarios ?? []).map((u) => `${u.codigo} ${u.nombre}`).join(" "),
    );
    if (orden === "tipo") comparacion = compararTexto(
      a.clasificacion_proveedor ?? "",
      b.clasificacion_proveedor ?? "",
    );
    if (orden === "autorizada") comparacion = Number(a.autorizada) - Number(b.autorizada);
    return (direccion === "asc" ? 1 : -1) * comparacion || compararTexto(a.ruc, b.ruc);
  });
}

export default function Empresas({ sesion }: { sesion: SesionActual }) {
  const puedeEliminar = sesion.rol === "ADMINISTRADOR";
  const puedeClasificar = sesion.rol === "SUPERADMIN" || sesion.rol === "ADMINISTRADOR";
  const puedeAutorizar = puedeClasificar || sesion.rol === "SECRETARIA" || sesion.rol === "RESPONSABLE" || sesion.rol === "GERENTE";
  const { datos, error, cargando, recargar } = useDatos<Empresa[]>("/api/v1/empresas");
  const [params] = useSearchParams();
  const rucFiltro = params.get("ruc") ?? "";
  const [pestana, setPestana] = useState<PestanaEmpresa | "SIN_CLASIFICAR">(
    params.get("pendientes") === "1" ? "SIN_CLASIFICAR" : "PROVEEDORES",
  );
  const [seleccionEliminar, setSeleccionEliminar] = useState<string[]>([]);
  const [seleccion, setSeleccion] = useState<string[]>([]);
  const [clasificacionMasiva, setClasificacionMasiva] = useState<"A" | "B">("B");
  const [operando, setOperando] = useState(false);
  const [mensaje, setMensaje] = useState("");
  const [errorCambio, setErrorCambio] = useState("");
  const [fechaEditada, setFechaEditada] = useState<{ id: string; valor: string } | null>(null);
  const [guardandoFecha, setGuardandoFecha] = useState(false);
  const [editandoRazonId, setEditandoRazonId] = useState<string | null>(null);
  const [razonEditada, setRazonEditada] = useState("");
  const [orden, setOrden] = useState<OrdenEmpresas>("ruc");
  const [direccionOrden, setDireccionOrden] = useState<"asc" | "desc">("asc");

  const proveedores =
    datos?.filter(
      (empresa) =>
        empresa.tipo_relacion === "PROVEEDOR" || empresa.tipo_relacion === "AMBOS",
    ) ?? [];
  const clientes =
    datos?.filter(
      (empresa) => empresa.tipo_relacion === "CLIENTE" || empresa.tipo_relacion === "AMBOS",
    ) ?? [];
  const sinClasificar =
    datos?.filter((empresa) => empresa.tipo_relacion === "SIN_CLASIFICAR") ?? [];
  const empresasVisibles = (pestana === "PROVEEDORES" ? proveedores : pestana === "CLIENTES" ? clientes :
    datos?.filter((e) => e.tipo_relacion === "SIN_CLASIFICAR" ||
      ((e.tipo_relacion === "PROVEEDOR" || e.tipo_relacion === "AMBOS") && !e.clasificacion_proveedor)) ?? []
  ).filter((e) => !rucFiltro || e.ruc === rucFiltro);
  const idsParaEliminar = empresasVisibles.filter(e => seleccionEliminar.includes(e.id)).map(e => e.id);
  const esProveedor = pestana !== "CLIENTES";
  const pendientes = empresasVisibles.filter((e) => e.tipo_relacion === "SIN_CLASIFICAR" ||
    ((e.tipo_relacion === "PROVEEDOR" || e.tipo_relacion === "AMBOS") && !e.clasificacion_proveedor));
  const empresasOrdenadas = useMemo(
    () => ordenarEmpresas(empresasVisibles, orden, direccionOrden),
    [empresasVisibles, orden, direccionOrden],
  );

  const ordenarPor = (campo: OrdenEmpresas) => {
    if (orden === campo) setDireccionOrden((actual) => actual === "asc" ? "desc" : "asc");
    else {
      setOrden(campo);
      setDireccionOrden("asc");
    }
  };

  const encabezadoOrdenable = (texto: string, campo: OrdenEmpresas) => (
    <th aria-sort={orden === campo ? (direccionOrden === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" className="empresas-ordenar" onClick={() => ordenarPor(campo)}>
        {texto}{orden === campo ? (direccionOrden === "asc" ? " ↑" : " ↓") : " ↕"}
      </button>
    </th>
  );

  const gestionarProveedor = async (
    empresa: Empresa, accion: "ELIMINAR" | "DESACTIVAR" | "REACTIVAR",
  ) => {
    if (!puedeEliminar || operando) return;
    if (accion === "ELIMINAR" && !window.confirm(
      `¿Eliminar el proveedor ${empresa.razon_social} (${empresa.ruc}) si está libre de movimientos vinculados?`,
    )) return;
    setOperando(true);
    setErrorCambio("");
    setMensaje("");
    try {
      await enviarJson(`/api/v1/empresas/${empresa.id}/proveedor`, "POST", { accion });
      setMensaje("Estado del proveedor actualizado.");
      recargar();
    } catch (e) {
      setErrorCambio(e instanceof Error ? e.message : String(e));
    } finally {
      setOperando(false);
    }
  };

  const eliminarSeleccionadas = async () => {
    if (!puedeEliminar || operando || !idsParaEliminar.length) return;
    if (!window.confirm(`¿Retirar ${idsParaEliminar.length} empresa(s) seleccionada(s)? Se omite el retiro si alguna está en uso.`)) return;
    setOperando(true);
    setMensaje("");
    setErrorCambio("");
    try {
      const respuesta = await enviarJson<{ eliminadas: number }>(
        "/api/v1/empresas/eliminar-seleccion", "POST",
        { empresa_ids: idsParaEliminar, solo_sin_uso: true },
      );
      setSeleccionEliminar([]);
      setSeleccion([]);
      setMensaje(`Empresas retiradas: ${respuesta.eliminadas}`);
      recargar();
    } catch (e) {
      setErrorCambio(e instanceof Error ? e.message : String(e));
    } finally {
      setOperando(false);
    }
  };

  const notificar = async () => {
    if (!seleccion.length) return;
    setOperando(true);
    setErrorCambio("");
    try {
      const respuesta = await enviarJson<{ empresas: number; administradores: number }>(
        "/api/v1/empresas/notificar-clasificacion", "POST", { empresa_ids: seleccion },
      );
      setMensaje(`Aviso enviado: ${respuesta.empresas} empresa(s) a ${respuesta.administradores} administrador(es).`);
    } catch (e) { setErrorCambio(e instanceof Error ? e.message : String(e)); }
    finally { setOperando(false); }
  };

  const actualizarSeleccionadas = async () => {
    if (!seleccion.length) return;
    setOperando(true);
    setErrorCambio("");
    let actualizadas = 0;
    try {
      for (const empresa of pendientes.filter((e) => seleccion.includes(e.id))) {
        await enviarJson(`/api/v1/empresas/${empresa.id}`, "PATCH", {
          tipo_relacion: empresa.tipo_relacion === "SIN_CLASIFICAR" ? "PROVEEDOR" : empresa.tipo_relacion,
          clasificacion_proveedor: clasificacionMasiva,
        });
        actualizadas += 1;
      }
      setMensaje(`${actualizadas} empresa(s) clasificadas; autorización pendiente de revisión individual.`);
      setSeleccion([]);
      recargar();
    } catch (e) { setErrorCambio(`Actualizadas ${actualizadas}; error: ${e instanceof Error ? e.message : String(e)}`); recargar(); }
    finally { setOperando(false); }
  };

  const cambiar = async (empresa: Empresa, campo: Campo, valor: boolean) => {
    setErrorCambio("");
    try {
      await enviarJson(`/api/v1/empresas/${empresa.id}`, "PATCH", { [campo]: valor });
      if (campo === "autorizada") {
        setMensaje(
          valor
            ? (sesion.rol === "ADMINISTRADOR"
              ? "Receptora autorizada. Sus expedientes pendientes de autorización quedan aprobados."
              : "Autorización activada para los expedientes que ingresen desde ahora.")
            : "Autorización desactivada para los expedientes que ingresen desde ahora; los expedientes anteriores conservan su estado.",
        );
      }
      recargar();
    } catch (e) {
      setErrorCambio(e instanceof Error ? e.message : String(e));
    }
  };

  const guardarFechaInscripcion = async () => {
    if (!fechaEditada || guardandoFecha) return;
    setGuardandoFecha(true);
    setErrorCambio("");
    try {
      await enviarJson<Empresa>(`/api/v1/empresas/${fechaEditada.id}`, "PATCH", {
        fecha_inscripcion: fechaEditada.valor || null,
      });
      setFechaEditada(null);
      recargar();
    } catch (e) {
      setErrorCambio(e instanceof Error ? e.message : String(e));
    } finally {
      setGuardandoFecha(false);
    }
  };

  const iniciarEdicionRazon = (empresa: Empresa) => {
    setEditandoRazonId(empresa.id);
    setRazonEditada(empresa.razon_social);
    setErrorCambio("");
  };

  const cancelarEdicionRazon = () => {
    setEditandoRazonId(null);
    setRazonEditada("");
  };

  const guardarRazonSocial = async (empresa: Empresa) => {
    setErrorCambio("");
    const razon = razonEditada.trim();

    if (!razon) {
      setErrorCambio("La razón social no puede quedar vacía.");
      return;
    }

    try {
      await enviarJson<Empresa>(`/api/v1/empresas/${empresa.id}`, "PATCH", {
        razon_social: razon,
      });
      cancelarEdicionRazon();
      recargar();
    } catch (e) {
      setErrorCambio(e instanceof Error ? e.message : String(e));
    }
  };

  const clasificarProveedor = async (
    empresa: Empresa,
    clasificacion: ClasificacionProveedor,
  ) => {
    setErrorCambio("");
    try {
      await enviarJson<Empresa>(`/api/v1/empresas/${empresa.id}`, "PATCH", {
        tipo_relacion:
          empresa.tipo_relacion === "SIN_CLASIFICAR"
            ? "PROVEEDOR"
            : empresa.tipo_relacion,
        clasificacion_proveedor: clasificacion,
      });
      recargar();
    } catch (e) {
      setErrorCambio(e instanceof Error ? e.message : String(e));
    }
  };

  const usuariosEmpresa = (empresa: Empresa) =>
    (empresa.usuarios ?? []).length > 0
      ? (empresa.usuarios ?? [])
          .map((usuario) => `${usuario.codigo} · ${usuario.nombre}`)
          .join(", ")
      : "—";

  return (
    <>
      <h2>Empresas</h2>
      {sesion.rol !== "SUPERADMIN" && <nav className="acciones" aria-label="Consultas de empresas">
        <Link to="/empresas/coactiva">Consulta Coactiva</Link>
        <Link to="/empresas/ssco">Consulta SSCO</Link>
      </nav>}
      <p className="tenue">
        Proveedores y clientes se administran por separado. Si un mismo RUC cumple ambos roles,
        aparecerá en las dos pestañas. La clasificación Tipo A / Tipo B aplica únicamente a
        proveedores.
      </p>
      <p className="tenue">Al autorizar una receptora desde Administración, también se aprueban sus expedientes pendientes de autorización.</p>

      <div className="acciones">
        <button
          className={pestana === "PROVEEDORES" ? "activo" : undefined}
          onClick={() => {
            setPestana("PROVEEDORES");
            setSeleccionEliminar([]);
            cancelarEdicionRazon();
          }}
        >
          Proveedores ({proveedores.length})
        </button>
        <button
          className={pestana === "CLIENTES" ? "activo" : undefined}
          onClick={() => {
            setPestana("CLIENTES");
            setSeleccionEliminar([]);
            cancelarEdicionRazon();
          }}
        >
          Clientes ({clientes.length})
        </button>
      </div>

      <div className="acciones">
        <button type="button" className={pestana === "SIN_CLASIFICAR" ? "activo" : undefined}
          onClick={() => { setPestana("SIN_CLASIFICAR"); setSeleccionEliminar([]); setSeleccion([]); cancelarEdicionRazon(); }}>
          Sin clasificar ({(datos ?? []).filter((e) => e.tipo_relacion === "SIN_CLASIFICAR" ||
            ((e.tipo_relacion === "PROVEEDOR" || e.tipo_relacion === "AMBOS") && !e.clasificacion_proveedor)).length})
        </button>
        <button type="button" disabled={!seleccion.length || operando} onClick={() => void notificar()}>
          Notificar inmediatamente a Administrador ({seleccion.length})
        </button>
        {pestana === "SIN_CLASIFICAR" && puedeClasificar && <>
          <select aria-label="Clasificación a aplicar" value={clasificacionMasiva}
            onChange={(e) => setClasificacionMasiva(e.target.value as "A" | "B")}>
            <option value="A">Tipo A</option><option value="B">Tipo B</option>
          </select>
          <button type="button" disabled={!seleccion.length || operando} onClick={() => void actualizarSeleccionadas()}>
            Actualizar solo seleccionadas ({seleccion.length})
          </button>
        </>}
      </div>
      {puedeEliminar && pestana !== "PROVEEDORES" && <div className="acciones">
        <button type="button" disabled={operando || !idsParaEliminar.length} onClick={() => void eliminarSeleccionadas()}>
          Eliminar seleccionadas ({idsParaEliminar.length})
        </button>
      </div>}
      {mensaje && <p role="status">{mensaje}</p>}
      {sinClasificar.length > 0 && (
        <p className="tenue">
          Hay {sinClasificar.length} empresa(s) sin clasificar. Puedes asignarles su relación desde
          esta lista; al asignarles Tipo A o Tipo B se registrarán como proveedores.
        </p>
      )}

      {errorCambio && <p className="error">{errorCambio}</p>}

      <Estado cargando={cargando} error={error} vacio={empresasVisibles.length === 0}>
        <table>
          <thead>
            <tr>
              <th><input type="checkbox" aria-label="Seleccionar pendientes visibles"
                checked={pendientes.length > 0 && pendientes.every((e) => seleccion.includes(e.id))}
                onChange={(ev) => setSeleccion(ev.target.checked ? pendientes.map((e) => e.id) : [])}/></th>
              {puedeEliminar && <th scope="col">{pestana === "PROVEEDORES" ? "Acciones del proveedor" : "Retiro"}</th>}
              {encabezadoOrdenable("RUC", "ruc")}
              {encabezadoOrdenable("Razón social", "razon_social")}
              <th>Fecha de inscripción</th>
              {encabezadoOrdenable("Usuario", "usuario")}
              {esProveedor && encabezadoOrdenable("Tipo proveedor", "tipo")}
              {encabezadoOrdenable("Autorizada", "autorizada")}
              <th>Agente de retención</th>
            </tr>
          </thead>
          <tbody>
            {empresasOrdenadas.map((empresa) => {
              const editandoRazon = editandoRazonId === empresa.id;

              return (
                <tr key={empresa.id}>
                  <td><input type="checkbox" aria-label={`Seleccionar ${empresa.ruc}`}
                    disabled={!pendientes.some((e) => e.id === empresa.id)}
                    checked={seleccion.includes(empresa.id)}
                    onChange={(ev) => setSeleccion((prev) => ev.target.checked ? [...prev, empresa.id] : prev.filter((id) => id !== empresa.id))}/></td>
                  {puedeEliminar && pestana === "PROVEEDORES" && <td>
                    <div className="acciones">
                      <button type="button" disabled={operando}
                        onClick={() => void gestionarProveedor(empresa, "ELIMINAR")}>
                        Eliminar proveedor
                      </button>
                      <button type="button" disabled={operando} onClick={() => void gestionarProveedor(
                        empresa, empresa.proveedor_activo === false ? "REACTIVAR" : "DESACTIVAR",
                      )}>
                        {empresa.proveedor_activo === false ? "Reactivar proveedor" : "Desactivar proveedor"}
                      </button>
                      <Link to={`/expedientes?emisor_ruc=${empresa.ruc}`}>Ver expedientes</Link>
                    </div>
                    {empresa.proveedor_activo === false && <span className="etiqueta">Proveedor inactivo</span>}
                  </td>}
                  {puedeEliminar && pestana !== "PROVEEDORES" && <td><input type="checkbox" aria-label={`Seleccionar ${empresa.ruc} para eliminar`}
                    disabled={operando} checked={seleccionEliminar.includes(empresa.id)}
                    onChange={ev => {
                      const marcada = ev.target.checked;
                      setSeleccionEliminar(prev => marcada ? [...prev, empresa.id] : prev.filter(id => id !== empresa.id));
                    }} /></td>}
                  <td>
                    {empresa.ruc}
                    {sesion.rol !== "SUPERADMIN" && <div className="empresas-consultas">
                      <ConsultaRucSunat ruc={empresa.ruc} />
                      {pestana === "PROVEEDORES" && <ConsultaProveedor ruc={empresa.ruc} razon={empresa.razon_social} />}
                    </div>}
                  </td>
                  <td>
                    {editandoRazon ? (
                      <div className="acciones empresas-razon-social-edicion">
                        <input
                          value={razonEditada}
                          onChange={(ev) => setRazonEditada(ev.target.value)}
                          maxLength={300}
                          aria-label={`Editar razón social ${empresa.ruc}`}
                          autoFocus
                        />
                        <button type="button" onClick={() => void guardarRazonSocial(empresa)}>
                          Guardar
                        </button>
                        <button type="button" onClick={cancelarEdicionRazon}>
                          Cancelar
                        </button>
                      </div>
                    ) : (
                      <>
                        {puedeClasificar ? (
                          <button
                            type="button"
                            className="empresas-razon-social-enlace"
                            aria-label={`Editar razón social ${empresa.ruc}`}
                            onClick={() => iniciarEdicionRazon(empresa)}
                          >
                            {empresa.razon_social}
                          </button>
                        ) : (
                          empresa.razon_social
                        )}
                        {!empresa.clasificacion_proveedor && (empresa.tipo_relacion === "PROVEEDOR" || empresa.tipo_relacion === "AMBOS" || empresa.tipo_relacion === "SIN_CLASIFICAR") && <span className="etiqueta">Sin clasificar</span>}
                        {empresa.tipo_relacion === "AMBOS" && (
                          <span className="etiqueta">Proveedor y cliente</span>
                        )}
                      </>
                    )}
                  </td>
                  <td>
                    {sesion.rol === "ADMINISTRADOR" && fechaEditada?.id === empresa.id ? (
                      <>
                        <input type="date" aria-label={`Fecha de inscripción de ${empresa.ruc}`}
                          value={fechaEditada.valor} disabled={guardandoFecha}
                          onChange={(evento) => setFechaEditada({ id: empresa.id, valor: evento.target.value })} />
                        <button type="button" disabled={guardandoFecha}
                          onClick={() => void guardarFechaInscripcion()}>Guardar</button>
                        <button type="button" disabled={guardandoFecha}
                          onClick={() => setFechaEditada(null)}>Cancelar</button>
                      </>
                    ) : (
                      <>
                        {empresa.fecha_inscripcion ? formatearFecha(empresa.fecha_inscripcion) : "—"}
                        {sesion.rol === "ADMINISTRADOR" && (
                          <button type="button" disabled={guardandoFecha}
                            onClick={() => setFechaEditada({ id: empresa.id, valor: empresa.fecha_inscripcion ?? "" })}>
                            {empresa.fecha_inscripcion ? "Editar fecha" : "Ingresar fecha"}
                          </button>
                        )}
                      </>
                    )}
                  </td>
                  <td>{usuariosEmpresa(empresa)}</td>

                  {esProveedor && (
                    <td>
                      <fieldset className="empresas-tipo-proveedor" disabled={!puedeClasificar || operando}>
                        <legend className="solo-lectores">Tipo de proveedor para {empresa.ruc}</legend>
                        {(["A", "B"] as const).map((tipo) => (
                          <label key={tipo}>
                            <input
                              type="radio"
                              name={`tipo-proveedor-${empresa.id}`}
                              value={tipo}
                              checked={empresa.clasificacion_proveedor === tipo}
                              onChange={() => void clasificarProveedor(empresa, tipo)}
                            />
                            <span>Tipo {tipo}</span>
                          </label>
                        ))}
                      </fieldset>
                    </td>
                  )}
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Autorizada ${empresa.ruc}`}
                      checked={empresa.autorizada}
                      disabled={!puedeAutorizar}
                      onChange={(ev) => cambiar(empresa, "autorizada", ev.target.checked)}
                    />
                    <span className={empresa.autorizada ? "estado-autorizacion-activa" : "estado-autorizacion-desactivada"}>
                      {empresa.autorizada ? "Autorizada" : "Desactivada"}
                    </span>
                  {sesion.rol === "ADMINISTRADOR" && empresa.autorizada && !esProveedor && (
                      <button type="button" onClick={() => void cambiar(empresa, "autorizada", true)}>
                        Activar pendientes
                      </button>
                    )}
                  </td>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Agente de retención ${empresa.ruc}`}
                      checked={empresa.agente_retencion}
                      disabled={!puedeClasificar}
                      onChange={(ev) => cambiar(empresa, "agente_retencion", ev.target.checked)}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Estado>
    </>
  );
}
