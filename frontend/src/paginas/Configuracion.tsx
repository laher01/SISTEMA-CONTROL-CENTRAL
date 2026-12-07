import ConfiguracionApiEmpresas from "../componentes/ConfiguracionApiEmpresas";
import InspeccionTenant from "./InspeccionTenant";
import PanelPaginaWeb from "./PanelPaginaWeb";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { eliminar, enviarJson, obtener, useDatos } from "../api";
import type {
  ConfiguracionAcceso as ConfiguracionAccesoTipo,
  CorreoAutorizado,
  CuentaAccesoAdmin,
  Empresa,
  MantenimientoAdministrador,
  MantenimientoResultado,
  MantenimientoVistaPrevia,
  PermisoConfigurado,
  RolMiembro,
  SesionAccesoAdmin,
  SesionActual,
  SolicitudAcceso,
} from "../tipos";

const ROLES = ["GERENTE", "RESPONSABLE", "SECRETARIA", "USUARIO"] as const;
const PERMISO = "ELIMINAR_REGISTROS";

export default function Configuracion({ sesion }: { sesion: SesionActual }) {
  const [seccion, setSeccion] = useState<
    "permisos" | "acceso" | "empresas" | "mantenimiento" | "administraciones" | "correos" | "pagina-web" | "notificaciones" | "apiperu" | "suscripciones"
  >(sesion.rol === "SUPERADMIN" ? "administraciones" : window.location.search.includes("seccion=correos") ? "correos" : "permisos");
  const { datos, error, cargando, recargar } = useDatos<PermisoConfigurado[]>(
    "/api/v1/configuracion/permisos",
  );

  const estado = useMemo(() => {
    const mapa = new Map<string, boolean>();
    for (const permiso of datos ?? []) {
      if (permiso.permiso === PERMISO) mapa.set(permiso.rol, permiso.habilitado);
    }
    return mapa;
  }, [datos]);

  return (
    <>
      <h2>{sesion.rol === "SUPERADMIN" ? "Consola SaaS · Administración de tenants" : "Configuración de Administración"}</h2>
      <div className="acciones">
        {sesion.rol !== "SUPERADMIN" && (
          <button onClick={() => setSeccion("permisos")}>Permisos operativos</button>
        )}
        {sesion.rol === "ADMINISTRADOR" && (
          <>
            <button onClick={() => setSeccion("acceso")}>Configuración de acceso</button>
            <button onClick={() => setSeccion("empresas")}>Empresas registradas</button>
            <button onClick={() => setSeccion("notificaciones")}>Configuración de notificaciones</button>
            <button onClick={() => setSeccion("mantenimiento")}>Mantenimiento</button>
            <button onClick={() => setSeccion("correos")}>Recepción Automática</button>
          </>
        )}
        {sesion.rol === "SUPERADMIN" && (
          <>
            <button onClick={() => setSeccion("administraciones")}>Administraciones SaaS</button>
            <button onClick={() => setSeccion("pagina-web")}>Página web</button>
            <button onClick={() => setSeccion("apiperu")}>Modificación de API</button>
            <button onClick={() => setSeccion("suscripciones")}>Suscripciones</button>
          </>
        )}
      </div>

      {seccion === "permisos" && sesion.rol !== "SUPERADMIN" && (
        <>
          <p className="tenue">
            La Administración controla los permisos operativos de su tenant.
            SUPERADMIN administra únicamente la plataforma SaaS.
          </p>
          {cargando && <p>Cargando…</p>}
          {error && <p className="error">{error}</p>}
          <section className="panel-configuracion">
            <h3>Catálogo de roles y responsabilidades</h3>
            <p className="tenue">Este catálogo muestra capacidades actuales y objetivos pendientes; el control efectivo depende siempre del backend.</p>
            <table><thead><tr><th>Rol</th><th>Ámbito de acceso</th><th>Estado técnico</th></tr></thead><tbody>
              <tr><td>SUPERADMIN</td><td>Inventario global SaaS sin acceso operativo a tenants</td><td>Implementado parcialmente</td></tr>
              <tr><td>ADMINISTRADOR</td><td>Su propia Administración</td><td>Implementado</td></tr>
              <tr><td>GERENTE</td><td>Presupuestos y cobros del tenant</td><td>Falta restringir detalle subordinado</td></tr>
              <tr><td>SECRETARIA</td><td>Control documental transversal del tenant</td><td>Implementado parcialmente</td></tr>
              <tr><td>RESPONSABLE</td><td>Sus Usuarios y sus pedidos</td><td>Pendiente de implementar</td></tr>
              <tr><td>USUARIO</td><td>Sus Gestores y operaciones</td><td>Implementado parcialmente</td></tr>
              <tr><td>GESTOR</td><td>Sus documentos y asignaciones</td><td>Acceso independiente implementado</td></tr>
            </tbody></table>
            <h3>Activaciones · Menús de Secretaría</h3>
            <p className="tenue">Administración define cuáles menús puede consultar Secretaría. Expedientes permanece activado por seguridad documental.</p>
            <div className="panel-configuracion">
              {([
                ["registros", "Registros", "SECRETARIA_MENU_REGISTROS"],
                ["control_documental", "Control documental", "SECRETARIA_MENU_CONTROL_DOCUMENTAL"],
                ["documentos", "Documentos", "SECRETARIA_MENU_DOCUMENTOS"],
              ] as const).map(([, etiqueta, permiso]) => (
                <label key={permiso} className="bloque">
                  <input type="checkbox"
                    checked={datos?.find((fila) => fila.rol === "SECRETARIA" && fila.permiso === permiso)?.habilitado ?? true}
                    onChange={async (e) => {
                      await enviarJson<PermisoConfigurado>("/api/v1/configuracion/permisos", "PUT", {
                        rol: "SECRETARIA", permiso, habilitado: e.target.checked,
                      });
                      recargar();
                    }}
                  /> {etiqueta}
                </label>
              ))}
              <label className="bloque">
                <input type="checkbox" checked disabled /> Expedientes · obligatorio
              </label>
            </div>
            <h3>Eliminar registros</h3>
            <table>
              <thead><tr><th>Rol</th><th>Permiso</th></tr></thead>
              <tbody>
                <tr><td>SUPERADMIN</td><td>Activo por defecto</td></tr>
                <tr><td>ADMINISTRADOR</td><td>Activo por defecto</td></tr>
                <tr><td>GESTOR</td><td>Activo para sus propios registros</td></tr>
                {ROLES.map((rol) => (
                  <tr key={rol}>
                    <td>{rol}</td>
                    <td>
                      <label>
                        <input
                          type="checkbox"
                          checked={estado.get(rol) ?? false}
                          onChange={async (e) => {
                            await enviarJson<PermisoConfigurado>(
                              "/api/v1/configuracion/permisos",
                              "PUT",
                              { rol, permiso: PERMISO, habilitado: e.target.checked },
                            );
                            recargar();
                          }}
                        />
                        Habilitar eliminación lógica
                      </label>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}

      {seccion === "administraciones" && sesion.rol === "SUPERADMIN" && <AdministracionesPanel />}
      {seccion === "pagina-web" && sesion.rol === "SUPERADMIN" && <PanelPaginaWeb />}
      {seccion === "suscripciones" && sesion.rol === "SUPERADMIN" && <SuscripcionesPanel />}
      {seccion === "apiperu" && sesion.rol === "SUPERADMIN" && <ConfiguracionApiperuGlobal />}
      {seccion === "acceso" && sesion.rol === "ADMINISTRADOR" && <ConfiguracionAccesoPanel />}
      {seccion === "notificaciones" && sesion.rol === "ADMINISTRADOR" && <NotificacionesPanel />}
      {seccion === "empresas" && sesion.rol === "ADMINISTRADOR" && <EmpresasRegistradasPanel />}
      {seccion === "mantenimiento" && sesion.rol === "ADMINISTRADOR" && <MantenimientoPanel />}
      {seccion === "correos" && sesion.rol === "ADMINISTRADOR" && <RecepcionAutomaticaPanel />}
    </>
  );
}

function ConfiguracionAccesoPanel() {
  const { datos: config, error, cargando, recargar } = useDatos<ConfiguracionAccesoTipo>(
    "/api/v1/configuracion/acceso",
  );
  const {
    datos: correos, error: errorCorreos,
    recargar: recargarCorreos,
  } = useDatos<CorreoAutorizado[]>("/api/v1/configuracion/acceso/correos");
  const {
    datos: solicitudes, error: errorSolicitudes,
    recargar: recargarSolicitudes,
  } = useDatos<SolicitudAcceso[]>("/api/v1/configuracion/acceso/solicitudes");
  const {
    datos: cuentas, error: errorCuentas,
    recargar: recargarCuentas,
  } = useDatos<CuentaAccesoAdmin[]>("/api/v1/configuracion/acceso/cuentas");
  const {
    datos: sesiones, error: errorSesiones,
    recargar: recargarSesiones,
  } = useDatos<SesionAccesoAdmin[]>("/api/v1/configuracion/acceso/sesiones");

  const [email, setEmail] = useState("");
  const [rol, setRol] = useState<RolMiembro>("USUARIO");
  const [mensaje, setMensaje] = useState("");
  const [desbloqueando, setDesbloqueando] = useState<string | null>(null);
  const [ahora, setAhora] = useState(() => Date.now());
  useEffect(() => {
    const reloj = window.setInterval(() => setAhora(Date.now()), 5000);
    return () => window.clearInterval(reloj);
  }, []);
  const [nuevoNombre, setNuevoNombre] = useState("");
  const [nuevoCodigo, setNuevoCodigo] = useState("");
  const [nuevoRol, setNuevoRol] = useState<"GERENTE" | "SECRETARIA">("GERENTE");
  const [creandoCuenta, setCreandoCuenta] = useState(false);
  const [credencial, setCredencial] = useState<{ login: string; clave_temporal: string } | null>(null);

  const crearCuentaRol = async (e: FormEvent) => {
    e.preventDefault();
    if (!nuevoNombre.trim() || creandoCuenta) return;
    setCreandoCuenta(true);
    setMensaje("");
    setCredencial(null);
    try {
      const resultado = await enviarJson<{
        credencial: { login: string; clave_temporal: string };
      }>("/api/v1/miembros", "POST", {
        nombre: nuevoNombre.trim(),
        codigo: nuevoCodigo.trim() || null,
        rol: nuevoRol,
      });
      setCredencial(resultado.credencial);
      setNuevoNombre("");
      setNuevoCodigo("");
      recargarCuentas();
      setMensaje("Cuenta creada. Entrega la clave temporal por un canal seguro; se cambiará en el primer acceso.");
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
    } finally {
      setCreandoCuenta(false);
    }
  };

  const guardar = async (cambios: Partial<ConfiguracionAccesoTipo>) => {
    if (!config) return;
    setMensaje("");
    try {
      await enviarJson<ConfiguracionAccesoTipo>("/api/v1/configuracion/acceso", "PUT", {
        registro_publico: cambios.registro_publico ?? config.registro_publico,
        requiere_aprobacion: cambios.requiere_aprobacion ?? config.requiere_aprobacion,
        solo_correos_autorizados:
          cambios.solo_correos_autorizados ?? config.solo_correos_autorizados,
        requiere_email_verificado:
          cambios.requiere_email_verificado ?? config.requiere_email_verificado,
        acceso_cloudflare_activo:
          cambios.acceso_cloudflare_activo ?? config.acceso_cloudflare_activo,
        duracion_sesion_horas:
          cambios.duracion_sesion_horas ?? config.duracion_sesion_horas,
        intentos_fallidos_max:
          cambios.intentos_fallidos_max ?? config.intentos_fallidos_max,
        bloqueo_minutos: cambios.bloqueo_minutos ?? config.bloqueo_minutos,
        clave_min_longitud: cambios.clave_min_longitud ?? config.clave_min_longitud,
        clave_requiere_letra:
          cambios.clave_requiere_letra ?? config.clave_requiere_letra,
        clave_requiere_numero:
          cambios.clave_requiere_numero ?? config.clave_requiere_numero,
      });
      recargar();
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
    }
  };

  const agregarCorreo = async (e: FormEvent) => {
    e.preventDefault();
    setMensaje("");
    try {
      await enviarJson<CorreoAutorizado>("/api/v1/configuracion/acceso/correos", "POST", {
        email,
        rol_sugerido: rol,
      });
      setEmail("");
      recargarCorreos();
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <section className="panel-configuracion">
      <h3>Configuración de acceso</h3>
      <p className="tenue">
        Exclusivo del ADMINISTRADOR del tenant. Aquí se controla quién puede solicitar acceso y qué
        protección externa está vigente.
      </p>
      {cargando && <p>Cargando…</p>}
      {(error || errorCorreos || errorSolicitudes || errorCuentas || errorSesiones) && (
        <p role="alert" className="error">
          {[error && "Política de acceso", errorCorreos && "Correos autorizados",
            errorSolicitudes && "Solicitudes", errorCuentas && "Cuentas", errorSesiones && "Sesiones"]
            .filter(Boolean).join(", ")}. {error || errorCorreos || errorSolicitudes || errorCuentas || errorSesiones}
          {" "}<button type="button" onClick={() => {
            if (error) recargar();
            if (errorCorreos) recargarCorreos();
            if (errorSolicitudes) recargarSolicitudes();
            if (errorCuentas) recargarCuentas();
            if (errorSesiones) recargarSesiones();
          }}>Reintentar</button>
        </p>
      )}
      {mensaje && <p className="error">{mensaje}</p>}

      {config && (
        <div className="config-grid">
          <label>
            <input
              type="checkbox"
              checked={config.registro_publico}
              onChange={(e) => void guardar({ registro_publico: e.target.checked })}
            />
            Permitir “Solicitar acceso” desde el login
          </label>
          <label>
            <input
              type="checkbox"
              checked={config.requiere_aprobacion}
              onChange={(e) => void guardar({ requiere_aprobacion: e.target.checked })}
            />
            Requerir aprobación del SUPERADMIN
          </label>
          <label>
            <input
              type="checkbox"
              checked={config.solo_correos_autorizados}
              onChange={(e) => void guardar({ solo_correos_autorizados: e.target.checked })}
            />
            Solo permitir correos previamente autorizados
          </label>
          <label title={!config.proveedor_email_configurado ? "Falta proveedor de email" : ""}>
            <input
              type="checkbox"
              disabled={!config.proveedor_email_configurado}
              checked={config.requiere_email_verificado}
              onChange={(e) => void guardar({ requiere_email_verificado: e.target.checked })}
            />
            Exigir correo verificado
          </label>
          <div className="acciones">
            <label>
              Sesión (horas)
              <input
                type="number"
                min={1}
                max={168}
                value={config.duracion_sesion_horas}
                onChange={(e) =>
                  void guardar({ duracion_sesion_horas: Number(e.target.value) })
                }
              />
            </label>
            <label>
              Intentos fallidos
              <input
                type="number"
                min={1}
                max={20}
                value={config.intentos_fallidos_max}
                onChange={(e) =>
                  void guardar({ intentos_fallidos_max: Number(e.target.value) })
                }
              />
            </label>
            <label>
              Bloqueo (minutos)
              <input
                type="number"
                min={1}
                max={1440}
                value={config.bloqueo_minutos}
                onChange={(e) => void guardar({ bloqueo_minutos: Number(e.target.value) })}
              />
            </label>
            <label>
              Longitud mínima de clave
              <input
                type="number"
                min={8}
                max={128}
                value={config.clave_min_longitud}
                onChange={(e) =>
                  void guardar({ clave_min_longitud: Number(e.target.value) })
                }
              />
            </label>
          </div>
          <label>
            <input
              type="checkbox"
              checked={config.clave_requiere_letra}
              onChange={(e) => void guardar({ clave_requiere_letra: e.target.checked })}
            />
            La clave debe incluir letras
          </label>
          <label>
            <input
              type="checkbox"
              checked={config.clave_requiere_numero}
              onChange={(e) => void guardar({ clave_requiere_numero: e.target.checked })}
            />
            La clave debe incluir números
          </label>
          <p className="tenue">
            Proveedor de email: {config.proveedor_email_configurado ? "configurado" : "pendiente"} ·
            Cloudflare Access: {config.acceso_cloudflare_activo ? "activo" : "desactivado"}
          </p>
        </div>
      )}

      <h4>Correos autorizados</h4>
      <form onSubmit={agregarCorreo} className="acciones">
        <input
          type="email"
          placeholder="correo@empresa.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
        />
        <select value={rol} onChange={(e) => setRol(e.target.value as RolMiembro)}>
          <option value="USUARIO">USUARIO</option>
          <option value="GERENTE">GERENTE</option>
          <option value="SECRETARIA">SECRETARIA</option>
          <option value="ADMINISTRADOR">ADMINISTRADOR</option>
        </select>
        <button type="submit">Autorizar correo</button>
      </form>
      <table>
        <thead><tr><th>Correo</th><th>Rol sugerido</th><th></th></tr></thead>
        <tbody>
          {(correos ?? []).map((correo) => (
            <tr key={correo.id}>
              <td>{correo.email}</td>
              <td>{correo.rol_sugerido ?? "—"}</td>
              <td>
                <button
                  onClick={async () => {
                    await eliminar(`/api/v1/configuracion/acceso/correos/${correo.id}`);
                    recargarCorreos();
                  }}
                >
                  Revocar
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <h4>Solicitudes de acceso</h4>
      <table>
        <thead><tr><th>Nombre</th><th>Correo</th><th>Código</th><th>Estado</th><th>Acciones</th></tr></thead>
        <tbody>
          {(solicitudes ?? []).map((solicitud) => (
            <tr key={solicitud.id}>
              <td>{solicitud.nombre}</td>
              <td>{solicitud.email}</td>
              <td>{solicitud.codigo_solicitado}</td>
              <td>{solicitud.estado}</td>
              <td>
                {solicitud.estado === "PENDIENTE" && (
                  <>
                    <button
                      onClick={async () => {
                        const respuesta = await enviarJson<Record<string, unknown>>(
                          `/api/v1/configuracion/acceso/solicitudes/${solicitud.id}/resolver`,
                          "POST",
                          { aprobar: true, rol: null },
                        );
                        if (respuesta.clave_temporal) {
                          setMensaje(`Cuenta creada. Clave temporal: ${String(respuesta.clave_temporal)}`);
                        }
                        recargarSolicitudes();
                      }}
                    >
                      Aprobar según autorización
                    </button>
                    <button
                      onClick={async () => {
                        await enviarJson<Record<string, unknown>>(
                          `/api/v1/configuracion/acceso/solicitudes/${solicitud.id}/resolver`,
                          "POST",
                          { aprobar: false },
                        );
                        recargarSolicitudes();
                      }}
                    >
                      Rechazar
                    </button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <h4>Crear acceso de Gerencia o Secretaría</h4>
      <p className="tenue">
        Crea un miembro y su cuenta asociada en una sola operación. Se genera una clave
        temporal que deberá cambiarse al iniciar sesión. No se muestran contraseñas existentes.
      </p>
      <form className="formulario-linea" onSubmit={(e) => void crearCuentaRol(e)}>
        <input aria-label="Nombre del nuevo miembro" placeholder="Nombre completo" required
          value={nuevoNombre} onChange={(e) => setNuevoNombre(e.target.value)} />
        <input aria-label="Código opcional de acceso" placeholder="Código de acceso (opcional)"
          value={nuevoCodigo} onChange={(e) => setNuevoCodigo(e.target.value)} />
        <select aria-label="Rol de la nueva cuenta" value={nuevoRol}
          onChange={(e) => setNuevoRol(e.target.value as "GERENTE" | "SECRETARIA")}>
          <option value="GERENTE">Gerencia</option>
          <option value="SECRETARIA">Secretaría</option>
        </select>
        <button type="submit" disabled={creandoCuenta}>
          {creandoCuenta ? "Creando…" : "Crear miembro y cuenta"}
        </button>
      </form>
      {credencial && <div role="status" className="panel-configuracion">
        <strong>Credencial temporal — mostrar una sola vez</strong>
        <p>Usuario: <code>{credencial.login}</code></p>
        <p>Clave temporal: <code>{credencial.clave_temporal}</code></p>
        <button type="button" onClick={() => setCredencial(null)}>Ocultar clave</button>
      </div>}
      <h4>Cuentas de acceso</h4>
      <table>
        <thead>
          <tr>
            <th>Login</th><th>Correo</th><th>Activo</th><th>Bloqueo</th><th>Acciones</th>
          </tr>
        </thead>
        <tbody>
          {(cuentas ?? []).map((cuenta) => (
            <tr key={cuenta.id}>
              <td>{cuenta.login}</td>
              <td>{cuenta.email ?? "—"}</td>
              <td>{cuenta.activo ? "Sí" : "No"}</td>
              <td>
                {cuenta.bloqueado_hasta
                  ? new Date(cuenta.bloqueado_hasta).toLocaleString()
                  : "—"}
              </td>
              <td>
                <button
                  onClick={async () => {
                    await enviarJson<CuentaAccesoAdmin>(
                      `/api/v1/configuracion/acceso/cuentas/${cuenta.id}`,
                      "PATCH",
                      { activo: !cuenta.activo },
                    );
                    recargarCuentas();
                  }}
                >
                  {cuenta.activo ? "Desactivar" : "Activar"}
                </button>
                <button
                  onClick={async () => {
                    const respuesta = await enviarJson<{ clave_temporal: string }>(
                      `/api/v1/configuracion/acceso/cuentas/${cuenta.id}/restablecer-clave`,
                      "POST",
                    );
                    setMensaje(
                      `Clave temporal para ${cuenta.login}: ${respuesta.clave_temporal}`,
                    );
                    recargarCuentas();
                  }}
                >
                  Restablecer clave
                </button>
                <button type="button" className="desbloquear-cuenta"
                  disabled={desbloqueando !== null || !cuenta.bloqueado_hasta || Date.parse(cuenta.bloqueado_hasta) <= ahora}
                  onClick={async () => {
                    setDesbloqueando(cuenta.id);
                    setMensaje("");
                    try {
                      await enviarJson<CuentaAccesoAdmin>(
                        `/api/v1/configuracion/acceso/cuentas/${cuenta.id}/desbloquear`,
                        "POST",
                      );
                      setMensaje(`Bloqueo temporal retirado para ${cuenta.login}.`);
                      recargarCuentas();
                    } catch (err) {
                      setMensaje(err instanceof Error ? err.message : String(err));
                    } finally {
                      setDesbloqueando(null);
                    }
                  }}>
                  {desbloqueando === cuenta.id ? "Desbloqueando…" : "Quitar bloqueo temporal"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <h4>Sesiones</h4>
      <table>
        <thead>
          <tr><th>Login</th><th>Rol</th><th>Última actividad</th><th>Estado</th><th></th></tr>
        </thead>
        <tbody>
          {(sesiones ?? []).map((sesion) => (
            <tr key={sesion.id}>
              <td>{sesion.login}</td>
              <td>{sesion.rol_activo}</td>
              <td>{new Date(sesion.ultima_actividad).toLocaleString()}</td>
              <td>{sesion.revocada_at ? "Revocada" : "Activa"}</td>
              <td>
                {!sesion.revocada_at && (
                  <button
                    onClick={async () => {
                      await eliminar(`/api/v1/configuracion/acceso/sesiones/${sesion.id}`);
                      recargarSesiones();
                    }}
                  >
                    Cerrar sesión
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}


const TIPOS_MANTENIMIENTO = [
  ["documentos", "Documentos"],
  ["expedientes", "Expedientes"],
  ["pagos", "Pagos programados"],
  ["adelantos", "Adelantos"],
  ["planes", "Planes de liquidación"],
  ["cuentas_pago", "Cuentas de pago"],
] as const;

function MantenimientoPanel() {
  const administradores = useDatos<MantenimientoAdministrador[]>(
    "/api/v1/configuracion/mantenimiento/administradores",
  );
  const [todosLosDocumentos, setTodosLosDocumentos] = useState(false);
  const [cuentas, setCuentas] = useState<string[]>([]);
  const [historicos, setHistoricos] = useState(false);
  const [tipos, setTipos] = useState<string[]>([
    "documentos",
    "expedientes",
    "pagos",
    "adelantos",
    "planes",
    "cuentas_pago",
  ]);
  const [desde, setDesde] = useState("");
  const [hasta, setHasta] = useState("");
  const [vista, setVista] = useState<MantenimientoVistaPrevia | null>(null);
  const [confirmacion, setConfirmacion] = useState("");
  const [mensaje, setMensaje] = useState("");
  const [errorLimpieza, setErrorLimpieza] = useState("");
  const [vistaSeleccion, setVistaSeleccion] = useState("");
  const [ocupado, setOcupado] = useState<"vista" | "limpieza" | null>(null);
  const solicitudActiva = useRef(false);
  const [diagnostico, setDiagnostico] = useState<{
    documentos_revisados: number;
    documentos_sin_original: number;
    archivos_pendientes: number;
    archivos_bloqueados: number;
    limite_revision: number;
  } | null>(null);
  const [errorDiagnostico, setErrorDiagnostico] = useState("");
  const consultarDiagnostico = async () => {
    setErrorDiagnostico("");
    try {
      setDiagnostico(
        await obtener("/api/v1/configuracion/mantenimiento/diagnostico-documental?limit=500"),
      );
    } catch (error) {
      setErrorDiagnostico(error instanceof Error ? error.message : String(error));
    }
  };

  const fraseConfirmacion = todosLosDocumentos
    ? "ELIMINAR-TODOS-LOS-DOCUMENTOS"
    : "ELIMINAR-DATOS-OPERATIVOS";
  const seleccion = todosLosDocumentos
    ? { todos_los_documentos: true, tipos: ["documentos"] }
    : {
      cuenta_ids: cuentas,
      incluir_sin_trazabilidad: historicos,
      tipos,
      fecha_desde: desde || null,
      fecha_hasta: hasta || null,
    };
  const claveSeleccion = JSON.stringify(seleccion);

  const previsualizar = async () => {
    if (solicitudActiva.current) return;
    solicitudActiva.current = true;
    setOcupado("vista");
    setMensaje("");
    setErrorLimpieza("");
    setVista(null);
    setConfirmacion("");
    try {
      const datos = await enviarJson<MantenimientoVistaPrevia>(
        "/api/v1/configuracion/mantenimiento/vista-previa",
        "POST",
        seleccion,
      );
      setVista(datos);
      setVistaSeleccion(claveSeleccion);
    } catch (err) {
      setErrorLimpieza(err instanceof Error ? err.message : String(err));
    } finally {
      solicitudActiva.current = false;
      setOcupado(null);
    }
  };

  const ejecutar = async () => {
    if (solicitudActiva.current || !vista || vistaSeleccion !== claveSeleccion
      || confirmacion !== fraseConfirmacion) return;
    solicitudActiva.current = true;
    setOcupado("limpieza");
    setMensaje("");
    setErrorLimpieza("");
    try {
      const resultado = await enviarJson<MantenimientoResultado>(
        "/api/v1/configuracion/mantenimiento/limpiar",
        "POST",
        { ...seleccion, confirmacion },
      );
      setMensaje(
        "Limpieza completada: " +
          Object.entries(resultado.eliminados)
            .map(([tipo, total]) => `${tipo}: ${total}`)
            .join(" · ") +
          ` · archivos: ${resultado.archivos_eliminados}`,
      );
      setVista(null);
      setConfirmacion("");
      administradores.recargar();
    } catch (err) {
      setErrorLimpieza(err instanceof Error ? err.message : String(err));
    } finally {
      solicitudActiva.current = false;
      setOcupado(null);
    }
  };

  return (
    <section className="panel-configuracion">
      <h3>Mantenimiento · Zona crítica</h3>
      <p className="tenue">
        Exclusivo del ADMINISTRADOR del tenant. Elige el alcance y revisa el conteo antes de eliminar.
      </p>

      <div className="panel-configuracion">
        <h4>Diagnóstico documental (solo lectura)</h4>
        <button type="button" className="secundario" onClick={() => void consultarDiagnostico()}>
          Revisar originales y cola de limpieza
        </button>
        {errorDiagnostico && <p role="alert" className="error">{errorDiagnostico}</p>}
        {diagnostico && (
          <p role="status">
            Revisados: {diagnostico.documentos_revisados} de hasta {diagnostico.limite_revision}
            {" · "}Sin original: {diagnostico.documentos_sin_original}
            {" · "}Trabajos pendientes: {diagnostico.archivos_pendientes}
            {" · "}Trabajos bloqueados: {diagnostico.archivos_bloqueados}
          </p>
        )}
      </div>
      {administradores.error && <p className="error">{administradores.error}</p>}


      <fieldset disabled={ocupado !== null} style={{ border: 0, padding: 0, margin: 0 }}>
      <label>
        Alcance
        <select value={todosLosDocumentos ? "documentos" : "selectiva"} onChange={(e) => {
          setTodosLosDocumentos(e.target.value === "documentos");
          setVista(null);
          setConfirmacion("");
          setErrorLimpieza("");
          setMensaje("");
        }}>
          <option value="selectiva">Limpieza selectiva</option>
          <option value="documentos">Todos los documentos del tenant</option>
        </select>
      </label>
      {todosLosDocumentos ? (
        <p>Incluye todas las cuentas, los registros sin trazabilidad y todas las fechas. El borrado es definitivo.</p>
      ) : <>
      <h4>Administradores</h4>
      <table>
        <thead>
          <tr>
            <th>Seleccionar</th><th>Administrador</th><th>Rol</th><th>Registros</th>
          </tr>
        </thead>
        <tbody>
          {(administradores.datos ?? []).map((admin) => {
            const esHistorico = admin.cuenta_id === null;
            const seleccionado = esHistorico
              ? historicos
              : cuentas.includes(admin.cuenta_id as string);
            return (
              <tr key={admin.cuenta_id ?? "historico"}>
                <td>
                  <input
                    type="checkbox"
                    checked={seleccionado}
                    onChange={(e) => {
                      if (esHistorico) {
                        setHistoricos(e.target.checked);
                      } else if (e.target.checked) {
                        setCuentas((actual) => [...actual, admin.cuenta_id as string]);
                      } else {
                        setCuentas((actual) =>
                          actual.filter((id) => id !== admin.cuenta_id),
                        );
                      }
                    }}
                  />
                </td>
                <td>{admin.login}</td>
                <td>{admin.rol}</td>
                <td>
                  {Object.entries(admin.registros)
                    .map(([tipo, total]) => `${tipo}: ${total}`)
                    .join(" · ")}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <h4>Qué se eliminará</h4>
      <div className="acciones">
        {TIPOS_MANTENIMIENTO.map(([valor, etiqueta]) => (
          <label key={valor}>
            <input
              type="checkbox"
              checked={tipos.includes(valor)}
              onChange={(e) =>
                setTipos((actual) =>
                  e.target.checked
                    ? [...actual, valor]
                    : actual.filter((tipo) => tipo !== valor),
                )
              }
            />
            {etiqueta}
          </label>
        ))}
      </div>

      <div className="acciones">
        <label>
          Desde
          <input type="date" value={desde} onChange={(e) => setDesde(e.target.value)} />
        </label>
        <label>
          Hasta
          <input type="date" value={hasta} onChange={(e) => setHasta(e.target.value)} />
        </label>
      </div>
      </>}
      <button onClick={() => void previsualizar()}>{ocupado === "vista" ? "Preparando vista previa…" : "Previsualizar limpieza"}</button>

      </fieldset>

      {vista && vistaSeleccion === claveSeleccion && (
        <>
          <h4>Vista previa</h4>
          <table>
            <thead><tr><th>Tipo</th><th>Total seleccionado</th></tr></thead>
            <tbody>
              {Object.entries(vista.totales).map(([tipo, total]) => (
                <tr key={tipo}><td>{tipo}</td><td>{total}</td></tr>
              ))}
            </tbody>
          </table>

          <p className="tenue">
            Para ejecutar escribe exactamente: <strong>{fraseConfirmacion}</strong>
          </p>
          <div className="acciones">
            <input
              disabled={ocupado !== null}
              value={confirmacion}
              onChange={(e) => setConfirmacion(e.target.value)}
              aria-label="Frase de confirmación"
              placeholder={fraseConfirmacion}
            />
            <button
              disabled={ocupado !== null || confirmacion !== fraseConfirmacion || (todosLosDocumentos && !vista.totales.documentos)}
              onClick={() => void ejecutar()}
            >
              {ocupado === "limpieza" ? "Limpieza en curso…" : todosLosDocumentos ? "Eliminar todos los documentos" : "Eliminar registros seleccionados"}
            </button>
          </div>
        </>
      )}
      {ocupado === "limpieza" && (
        <div role="status">
          <label>
            Esperando la respuesta del servidor <progress />
          </label>
        </div>
      )}
      {errorLimpieza && <p role="alert" className="error">{errorLimpieza}</p>}
      {mensaje && <p role="status" className="resumen-carga">{mensaje}</p>}
    </section>
  );
}


const ROLES_NOTIFICACIONES = {
  ADMINISTRADOR: "Administrador",
  GERENTE: "Gerente",
  SECRETARIA: "Secretaria",
  RESPONSABLE: "Responsable",
  USUARIO: "Usuario",
  GESTOR: "Gestor",
};

function NotificacionesPanel() {
  const { datos, cargando, error, recargar } = useDatos<Record<string, boolean>>(
    "/api/v1/configuracion/permisos/notificaciones",
  );
  const [guardando, setGuardando] = useState(false);
  const [errorGuardado, setErrorGuardado] = useState("");

  const cambiar = async (rol: string, habilitado: boolean) => {
    setGuardando(true);
    setErrorGuardado("");
    try {
      await enviarJson("/api/v1/configuracion/permisos", "PUT", {
        rol, permiso: "AVISO_SSCO_COACTIVA", habilitado,
      });
      recargar();
    } catch (e) {
      setErrorGuardado(e instanceof Error ? e.message : String(e));
    } finally {
      setGuardando(false);
    }
  };

  return <section className="panel-configuracion">
    <h3>Configuración de notificaciones</h3>
    <p>El aviso se aplica la próxima vez que cada rol inicie sesión.</p>
    {(cargando || guardando) && <p role="status">{guardando ? "Guardando…" : "Cargando…"}</p>}
    {(errorGuardado || error) && <p role="alert">{errorGuardado || error}</p>}
    {datos && <fieldset disabled={guardando || cargando}>
      <legend>Aviso de SSCO y deuda coactiva</legend>
      {Object.entries(ROLES_NOTIFICACIONES).map(([rol, etiqueta]) => <p key={rol}>
        <label><input type="checkbox" checked={datos[rol] === true}
          onChange={e => void cambiar(rol, e.target.checked)} /> {etiqueta}</label>
      </p>)}
    </fieldset>}
  </section>;
}

function EmpresasRegistradasPanel() {
  const { datos, error, cargando, recargar } = useDatos<Empresa[]>("/api/v1/empresas/registradas");
  const [seleccionadas, setSeleccionadas] = useState<string[]>([]);
  const [buscar, setBuscar] = useState("");
  const [mensaje, setMensaje] = useState("");

  const filtradas = useMemo(() => {
    const termino = buscar.trim().toLowerCase();
    if (!termino) return datos ?? [];
    return (datos ?? []).filter(
      (empresa) =>
        empresa.ruc.includes(termino) ||
        empresa.razon_social.toLowerCase().includes(termino),
    );
  }, [buscar, datos]);

  const todasSeleccionadas =
    filtradas.length > 0 &&
    filtradas.every((empresa) => seleccionadas.includes(empresa.id));

  const alternarTodas = (valor: boolean) => {
    if (valor) {
      setSeleccionadas((actual) => [
        ...new Set([...actual, ...filtradas.map((empresa) => empresa.id)]),
      ]);
    } else {
      const visibles = new Set(filtradas.map((empresa) => empresa.id));
      setSeleccionadas((actual) => actual.filter((id) => !visibles.has(id)));
    }
  };

  const eliminarSeleccionadas = async () => {
    if (seleccionadas.length === 0) return;
    const confirmar = window.confirm(
      `¿Eliminar ${seleccionadas.length} empresa(s) seleccionada(s)? ` +
        "Solo se pueden retirar empresas sin uso. Si un Gestor vuelve a cargar ese RUC, " +
        "la empresa reaparecerá para revisión administrativa.",
    );
    if (!confirmar) return;

    setMensaje("");
    try {
      const resultado = await enviarJson<{ eliminadas: number }>(
        "/api/v1/empresas/eliminar-seleccion",
        "POST",
        { empresa_ids: seleccionadas, solo_sin_uso: true },
      );
      setMensaje(`Empresas retiradas del padrón activo: ${resultado.eliminadas}`);
      setSeleccionadas([]);
      recargar();
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <section className="panel-configuracion">
      <h3>Empresas registradas</h3>
      <p className="tenue">
        Las emisoras y receptoras detectadas quedan registradas aunque provengan de pruebas.
        No forman parte de la limpieza general. Solo el ADMINISTRADOR del tenant puede retirarlas manualmente
        desde esta pantalla.
      </p>

      <div className="acciones">
        <input
          type="search"
          placeholder="Buscar por RUC o razón social"
          value={buscar}
          onChange={(e) => setBuscar(e.target.value)}
        />
        <button
          disabled={seleccionadas.length === 0}
          onClick={() => void eliminarSeleccionadas()}
        >
          Eliminar seleccionadas ({seleccionadas.length})
        </button>
      </div>

      {cargando && <p>Cargando…</p>}
      {error && <p role="alert" className="error">{error} <button type="button" onClick={recargar}>Reintentar</button></p>}
      {mensaje && <p>{mensaje}</p>}

      <table>
        <thead>
          <tr>
            <th>
              <input
                type="checkbox"
                aria-label="Seleccionar todas las empresas visibles"
                checked={todasSeleccionadas}
                onChange={(e) => alternarTodas(e.target.checked)}
              />
            </th>
            <th>RUC</th>
            <th>Razón social</th>
            <th>Autorizada</th>
            <th>Agente de retención</th>
          </tr>
        </thead>
        <tbody>
          {filtradas.map((empresa) => (
            <tr key={empresa.id}>
              <td>
                <input
                  type="checkbox"
                  aria-label={`Seleccionar ${empresa.ruc}`}
                  checked={seleccionadas.includes(empresa.id)}
                  onChange={(e) =>
                    setSeleccionadas((actual) =>
                      e.target.checked
                        ? [...actual, empresa.id]
                        : actual.filter((id) => id !== empresa.id),
                    )
                  }
                />
              </td>
              <td>{empresa.ruc}</td>
              <td>{empresa.razon_social}</td>
              <td>{empresa.autorizada ? "Sí" : "No"}</td>
              <td>{empresa.agente_retencion ? "Sí" : "No"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}


interface AdministracionGlobal {
  url_ingreso?: string;
  login_administrador: string;
  modo_apiperu?: "GLOBAL" | "TENANT";
  documentos: number;
  expedientes: number;
  empresas: number;
  proveedores: number;
  receptores: number;
  responsables: number;
  subdominio: string;
  id: string;
  nombre: string;
  administradores: number;
  gerentes: number;
  secretarias: number;
  usuarios: number;
  gestores: number;
  cuentas_activas: number;
  estado_suscripcion: string;
  prueba_hasta?: string;
  suscripcion_activada?: string;
  codigo: string;
  origen: string;
  estado: string;
}

const ESTADOS_SUSCRIPCION: Record<string, string> = {
  SIN_ASIGNAR: "Sin período asignado",
  EN_PRUEBA: "En prueba",
  PRUEBA_VENCIDA: "Prueba vencida",
  ACTIVA: "Suscripción activa",
};

function SuscripcionesPanel() {
  const { datos, error, cargando, recargar } = useDatos<AdministracionGlobal[]>(
    "/api/v1/configuracion/administraciones",
  );
  const [tenantId, setTenantId] = useState("");
  const [dias, setDias] = useState("");
  const [guardando, setGuardando] = useState(false);
  const [mensaje, setMensaje] = useState("");
  const [fallo, setFallo] = useState("");
  const activos = (datos ?? []).filter(a => a.estado === "ACTIVO" && a.codigo.toUpperCase() !== "PLATFORM");
  const tenant = activos.find(a => a.id === tenantId);

  async function actualizar(accion: "AMPLIAR_PRUEBA" | "ACTIVAR_SUSCRIPCION") {
    if (!tenant || guardando) return;
    const texto = accion === "AMPLIAR_PRUEBA" ? `Agregar ${dias} días de prueba` : "Activar la suscripción";
    if (!window.confirm(`¿${texto} para ${tenant.nombre}?`)) return;
    setGuardando(true);
    setMensaje("");
    setFallo("");
    try {
      const estado = await enviarJson<{ estado: string; prueba_hasta: string }>(
        `/api/v1/configuracion/administraciones/${tenant.id}/suscripcion`, "PATCH",
        accion === "AMPLIAR_PRUEBA" ? { accion, dias: Number(dias) } : { accion },
      );
      setMensaje(accion === "AMPLIAR_PRUEBA" ? `Prueba vigente hasta el ${estado.prueba_hasta}.` : "Suscripción activada.");
      setDias("");
      recargar();
    } catch (e) {
      setFallo(e instanceof Error ? e.message : "No se pudo actualizar la suscripción.");
    } finally {
      setGuardando(false);
    }
  }

  return <section className="panel-configuracion">
    <h3>Suscripciones</h3>
    <label>Administración activa{" "}
      <select value={tenantId} disabled={cargando || guardando} onChange={e => {
        setTenantId(e.target.value);
        setDias("");
        setMensaje("");
        setFallo("");
      }}>
        <option value="">Seleccionar administración</option>
        {activos.map(a => <option key={a.id} value={a.id}>{a.nombre}</option>)}
      </select>
    </label>
    {(error || fallo) && <p role="alert">{fallo || error}</p>}
    {mensaje && <p role="status">{mensaje}</p>}
    {tenant && <>
      <p><strong>{ESTADOS_SUSCRIPCION[tenant.estado_suscripcion] ?? tenant.estado_suscripcion}</strong></p>
      {tenant.prueba_hasta && <p>Vencimiento de prueba: {tenant.prueba_hasta}</p>}
      {tenant.suscripcion_activada && <p>Suscripción activada el {tenant.suscripcion_activada}</p>}
      {tenant.estado_suscripcion !== "ACTIVA" && <>
        <form className="acciones" onSubmit={e => { e.preventDefault(); void actualizar("AMPLIAR_PRUEBA"); }}>
          <label>Días adicionales{" "}
            <input type="number" min={1} step={1} value={dias} required
              disabled={guardando || cargando} onChange={e => setDias(e.target.value)} />
          </label>
          <button type="submit" disabled={guardando || cargando}>Ampliar prueba</button>
        </form>
        <button type="button" disabled={guardando || cargando}
          onClick={() => void actualizar("ACTIVAR_SUSCRIPCION")}>Activar suscripción</button>
        <p className="tenue">La activación es manual y no genera un cobro.</p>
      </>}
    </>}
  </section>;
}

function ConfiguracionApiperuGlobal() {
  const { datos, error, cargando, recargar } = useDatos<AdministracionGlobal[]>(
    "/api/v1/configuracion/administraciones",
  );
  const [mensaje, setMensaje] = useState("");
  const [ocupado, setOcupado] = useState(false);
  const cambiarModo = async (a: AdministracionGlobal, modo: string) => {
    setOcupado(true);
    setMensaje("");
    try {
      await enviarJson(`/api/v1/empresas/consultas/configuracion-global/${a.id}/modo`, "PATCH", { modo });
      recargar();
    } catch (e) {
      setMensaje(e instanceof Error ? e.message : "No se pudo cambiar el modo");
    } finally {
      setOcupado(false);
    }
  };

  return <section className="panel-configuracion">
    <h3>APIPERU</h3>
    <ConfiguracionApiEmpresas global />
    <h4>Gestión por administración</h4>
    {cargando && <p>Cargando administraciones…</p>}
    {(error || mensaje) && <p role="alert">{mensaje || error}</p>}
    {(datos ?? []).filter(a => a.codigo.toUpperCase() !== "PLATFORM").map(a =>
      <p key={a.id}><label>{a.nombre}{" "}
        <select value={a.modo_apiperu ?? "GLOBAL"} disabled={ocupado || cargando}
          onChange={e => void cambiarModo(a, e.target.value)}>
          <option value="GLOBAL">Gestión global</option>
          <option value="TENANT">Gestión del subdominio</option>
        </select>
      </label></p>
    )}
  </section>;
}

function AdministracionesPanel() {
  const [inspeccionId, setInspeccionId] = useState<string | null>(null);
  const { datos, error, cargando, recargar } = useDatos<AdministracionGlobal[]>(
    "/api/v1/configuracion/administraciones",
  );
  const [texto, setTexto] = useState("");
  const [nombreAdministrador, setNombreAdministrador] = useState("Luis Arevalo Herrera");
  const [nombreEspacio, setNombreEspacio] = useState("Administración Luis Arévalo Herrera");
  const [subdominio, setSubdominio] = useState("");
  const [nuevaCuenta, setNuevaCuenta] = useState<{ codigo: string; login: string; clave_temporal: string } | null>(null);
  const [mensaje, setMensaje] = useState("");
  const crear = async (evento: FormEvent) => {
    evento.preventDefault();
    setMensaje("");
    if (!window.confirm(`¿Crear una Administración independiente para ${nombreAdministrador}?`)) return;
    try {
      const r = await enviarJson<{ codigo: string; login: string; clave_temporal: string }>(
        "/api/v1/configuracion/administraciones", "POST", {
          nombre_administrador: nombreAdministrador,
          nombre_espacio: nombreEspacio,
          subdominio: subdominio.trim().toLowerCase() || null,
          origen: "SUPERADMIN",
        },
      );
      setNuevaCuenta(r);
      recargar();
    } catch (error) {
      setMensaje(error instanceof Error ? error.message : String(error));
    }
  };
  const [cambiandoEstado, setCambiandoEstado] = useState<string | null>(null);
  const cambiarEstado = async (administracion: AdministracionGlobal) => {
    const suspender = administracion.estado === "ACTIVO";
    const accion = suspender ? "Dar de baja" : "Reactivar";
    const aviso = suspender ? " Se cerrarán las sesiones y se conservarán los datos." : "";
    if (!window.confirm(`¿${accion} a ${administracion.nombre}?${aviso}`)) return;
    setCambiandoEstado(administracion.id);
    setMensaje("");
    try {
      await enviarJson(`/api/v1/configuracion/administraciones/${administracion.id}/estado`, "PATCH", {
        estado: suspender ? "SUSPENDIDO" : "ACTIVO",
      });
      recargar();
    } catch (error) {
      setMensaje(error instanceof Error ? error.message : String(error));
    } finally {
      setCambiandoEstado(null);
    }
  };
  const [gestionandoAcceso, setGestionandoAcceso] = useState(false);
  const gestionarAcceso = async (a: AdministracionGlobal, restablecer: boolean) => {
    const nuevo = restablecer
      ? null
      : window.prompt(`Nuevo usuario para ${a.nombre}`, a.login_administrador)?.trim();
    if (!restablecer && !nuevo) return;
    const accion = restablecer ? "Restablecer la clave" : `Cambiar el usuario a ${nuevo}`;
    if (!window.confirm(`¿${accion} en ${a.nombre}? Se cerrarán las sesiones de esta cuenta.`)) return;
    setGestionandoAcceso(true);
    setNuevaCuenta(null);
    setMensaje("");
    try {
      const acceso = await enviarJson<{ login: string; clave_temporal?: string }>(
        `/api/v1/configuracion/administraciones/${a.id}/acceso-administrador`, "POST",
        { login_actual: a.login_administrador, nuevo_login: nuevo },
      );
      if (acceso.clave_temporal) {
        setNuevaCuenta({ codigo: a.codigo || a.nombre, login: acceso.login, clave_temporal: acceso.clave_temporal });
      } else {
        setMensaje(`Usuario de ${a.nombre} actualizado a ${acceso.login}.`);
      }
      recargar();
    } catch (error) {
      setMensaje(error instanceof Error ? error.message : String(error));
    } finally {
      setGestionandoAcceso(false);
    }
  };
  const visibles = (datos ?? []).filter((a) =>
    [a.nombre, a.id, a.codigo, a.subdominio, a.login_administrador, a.url_ingreso].some(
      (valor) => valor?.toLowerCase().includes(texto.trim().toLowerCase()),
    ),
  );
  return (
    <section className="panel-configuracion">
      <h3>Administradores / Administraciones SaaS</h3>
      <form onSubmit={(e) => void crear(e)} className="filtros">
        <label>Nombre del Administrador
          <input required value={nombreAdministrador} onChange={(e) => setNombreAdministrador(e.target.value)} />
        </label>
        <label>Nombre del espacio
          <input required value={nombreEspacio} onChange={(e) => setNombreEspacio(e.target.value)} />
        </label>
        <label>Subdominio (opcional)
          <input value={subdominio} onChange={(e) => setSubdominio(e.target.value.toLowerCase())} placeholder="nexomar" pattern="[a-z][a-z0-9-]{1,61}[a-z0-9]" />
        </label>
        <button type="submit">Crear Administración independiente</button>
      </form>
      {mensaje && <p role="alert">{mensaje}</p>}
      {nuevaCuenta && <div className="panel-configuracion">
        <h4>Credenciales temporales — guárdalas ahora</h4>
        <p>Código: <strong>{nuevaCuenta.codigo}</strong></p>
        <p>Usuario: <strong>{nuevaCuenta.login}</strong></p>
        <p>Contraseña temporal: <strong>{nuevaCuenta.clave_temporal}</strong></p>
        <p className="tenue">La contraseña no volverá a mostrarse. Se exigirá cambiarla al ingresar.</p>
      </div>}
      <p className="tenue">
        Exclusivo de SUPERADMIN. Cada Administración conserva su propio espacio y datos.
        Las cuentas activas son credenciales habilitadas, no sesiones conectadas actualmente.
      </p>
      <div className="acciones">
        <input value={texto} onChange={(e) => setTexto(e.target.value)} placeholder="Buscar nombre, código, subdominio o usuario" />
        <button onClick={() => recargar()}>Actualizar</button>
      </div>
      {cargando && <p>Cargando Administraciones…</p>}
      {error && <p role="alert">{error}</p>}
      <p>Total de Administraciones registradas: <strong>{datos?.length ?? 0}</strong></p>
      {inspeccionId && <InspeccionTenant tenantId={inspeccionId} cerrar={() => setInspeccionId(null)} />}

      <table>
        <thead><tr><th>Consulta</th><th>Administración</th><th>Código</th><th>URL de ingreso</th><th>Login administrador</th><th>Suscripción</th><th>Origen</th><th>Estado</th><th>Identificador</th><th>Documentos</th><th>Expedientes</th><th>Proveedores</th><th>Receptores</th><th>Responsables</th><th>Administradores</th><th>Gerentes</th><th>Secretaría</th><th>Usuarios</th><th>Gestores</th><th>Cuentas habilitadas</th></tr></thead>
        <tbody>{visibles.map((a) => (
          <tr key={a.id}>
            <td><button type="button" aria-label={`Inspeccionar ${a.nombre}`} onClick={() => setInspeccionId(a.id)}>Inspeccionar</button>
              {a.codigo.toUpperCase() !== "PLATFORM" && ["ACTIVO", "SUSPENDIDO"].includes(a.estado) &&
                <button type="button" disabled={cambiandoEstado !== null}
                  onClick={() => void cambiarEstado(a)}>
                  {a.estado === "ACTIVO" ? "Dar de baja" : "Reactivar"}
                </button>}
            </td>
            <td>{a.nombre}</td><td>{a.codigo || "Legado"}</td><td>{a.url_ingreso ? <>
              <a href={a.url_ingreso} target="_blank" rel="noopener noreferrer">{a.url_ingreso}</a>
              <small className="bloque tenue">{a.subdominio ? "Disponibilidad por verificar" : "Acceso compartido"}</small>
            </> : a.subdominio ? `${a.subdominio} · Dominio base sin configurar` : "Sin asignar"}</td><td>{a.login_administrador || "Sin cuenta"}
              {a.login_administrador && a.estado === "ACTIVO" && a.codigo.toUpperCase() !== "PLATFORM" && (
                <div className="acciones">
                  <button type="button" disabled={gestionandoAcceso} onClick={() => void gestionarAcceso(a, false)}>Cambiar usuario</button>
                  <button type="button" disabled={gestionandoAcceso} onClick={() => void gestionarAcceso(a, true)}>Restablecer clave</button>
                </div>
              )}
            </td><td>{ESTADOS_SUSCRIPCION[a.estado_suscripcion] ?? a.estado_suscripcion}</td><td>{a.origen}</td><td>{a.estado}</td><td>{a.id}</td><td>{a.documentos}</td><td>{a.expedientes}</td><td>{a.proveedores}</td><td>{a.receptores}</td><td>{a.responsables}</td><td>{a.administradores}</td>
            <td>{a.gerentes}</td><td>{a.secretarias}</td><td>{a.usuarios}</td>
            <td>{a.gestores}</td><td>{a.cuentas_activas}</td>
          </tr>
        ))}</tbody>
      </table>
      <p className="tenue">
        Dar de baja cierra las sesiones y suspende el acceso. Los datos se conservan para una posible reactivación.
      </p>
    </section>
  );
}


type BuzonCorreo = {
  id: string;
  direccion: string;
  proveedor: string;
  activo: boolean;
  ultimo_error: string | null;
  importar_desde: string | null;
};
type RemitenteGestor = { id: string; direccion: string; gestor_id: string; gestor: string };
type GestorCorreo = { id: string; codigo: string; nombre: string };
type EstadoProveedores = { google_configurado: boolean; microsoft_configurado: boolean; worker_google_habilitado: boolean };
type IncidenciaCorreo = { id: string; fecha: string; buzon: string; remitente: string; gestor: string | null; estado: string; motivo: string | null };

function RecepcionAutomaticaPanel() {
  const { datos: buzones, error: errorBuzones, recargar: recargarBuzones } =
    useDatos<BuzonCorreo[]>("/api/v1/correo/buzones");
  const { datos: remitentes, error: errorRemitentes, recargar: recargarRemitentes } =
    useDatos<RemitenteGestor[]>("/api/v1/correo/remitentes");
  const { datos: gestores } = useDatos<GestorCorreo[]>("/api/v1/gestores");
  const { datos: estadoProveedores } =
    useDatos<EstadoProveedores>("/api/v1/correo/estado-proveedores");
  const { datos: incidencias, error: errorIncidencias, recargar: recargarIncidencias } =
    useDatos<IncidenciaCorreo[]>("/api/v1/correo/incidencias");
  const [direccionBuzon, setDireccionBuzon] = useState("");
  const [proveedor, setProveedor] = useState("GOOGLE");
  const [periodoInicial, setPeriodoInicial] = useState("MES");
  const [direccionRemitente, setDireccionRemitente] = useState("");
  const [gestorId, setGestorId] = useState("");
  const [guardando, setGuardando] = useState(false);
  const [mensaje, setMensaje] = useState("");

  const conectarGoogle = async (id: string) => {
    setGuardando(true);
    setMensaje("");
    try {
      const respuesta = await enviarJson<{ authorization_url: string }>(
        `/api/v1/correo/buzones/${id}/google/iniciar`, "POST",
      );
      window.location.assign(respuesta.authorization_url);
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
      setGuardando(false);
    }
  };

  const crearBuzon = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setGuardando(true);
    setMensaje("");
    try {
      await enviarJson("/api/v1/correo/buzones", "POST", {
        direccion: direccionBuzon.trim().toLowerCase(),
        proveedor,
        periodo_inicial: periodoInicial,
      });
      setDireccionBuzon("");
      setMensaje("Buzón registrado. Pendiente de autorizar OAuth antes de activar la lectura.");
      recargarBuzones();
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
    } finally {
      setGuardando(false);
    }
  };

  const crearRemitente = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setGuardando(true);
    setMensaje("");
    try {
      await enviarJson("/api/v1/correo/remitentes", "POST", {
        direccion: direccionRemitente.trim().toLowerCase(),
        gestor_id: gestorId,
      });
      setDireccionRemitente("");
      setMensaje("Remitente vinculado al Gestor seleccionado.");
      recargarRemitentes();
    } catch (err) {
      setMensaje(err instanceof Error ? err.message : String(err));
    } finally {
      setGuardando(false);
    }
  };

  return <section className="panel-configuracion">
    <h3>Recepción Automática de documentos</h3>
    <p className="tenue">
      Solo Administración registra los buzones y vincula remitentes a Gestores de este tenant.
      La conexión a Gmail y Outlook requiere autorización OAuth independiente;
      registrar una dirección no activa la lectura automática.
    </p>
    <h4>Preparación de conexiones OAuth</h4>
    {estadoProveedores && <p>Google: {estadoProveedores.google_configurado ? "OAuth disponible" : "Falta configurar OAuth"} · {estadoProveedores.worker_google_habilitado ? "Lectura automática habilitada en el servidor" : "Lectura automática deshabilitada en el servidor"}</p>}
    <p>Microsoft: {estadoProveedores?.microsoft_configurado ? "Configuración de aplicación disponible; autorización de buzón pendiente" : "Falta configurar la aplicación OAuth"}</p>
    {window.location.search.includes("oauth=conectado") &&
      <p role="status">Autorización Google completada. Buzón conectado.</p>}
    <h4>Buzones receptores</h4>
    <form className="filtros" onSubmit={(e) => void crearBuzon(e)}>
      <label>Correo receptor
        <input type="email" required value={direccionBuzon}
          onChange={(e) => setDireccionBuzon(e.target.value)}
          placeholder="factura.central.2023@gmail.com" />
      </label>
      <label>Proveedor
        <select value={proveedor} onChange={(e) => setProveedor(e.target.value)}>
          <option value="GOOGLE">Gmail / Google</option>
          <option value="MICROSOFT">Outlook / Microsoft</option>
          <option value="IMAP">IMAP corporativo</option>
        </select>
      </label>
      <label>Importación inicial
        <select value={periodoInicial} onChange={(e) => setPeriodoInicial(e.target.value)}>
          <option value="DIA">Último día</option>
          <option value="SEMANA">Última semana</option>
          <option value="MES">Último mes (30 días)</option>
        </select>
      </label>
      <button type="submit" disabled={guardando}>Registrar buzón</button>
    </form>
    {errorBuzones && <p role="alert">{errorBuzones}</p>}
    <table>
      <thead><tr><th>Dirección</th><th>Proveedor</th><th>Historial desde</th><th>Estado</th><th>Autorización</th></tr></thead>
      <tbody>{(buzones ?? []).map((b) => <tr key={b.id}>
        <td>{b.direccion}</td><td>{b.proveedor}</td>
        <td>{b.importar_desde ?? "Configuración anterior"}</td>
        <td>{b.activo ? "Autorizado" : "Pendiente de conexión"}{b.ultimo_error && <div role="status">{b.ultimo_error}</div>}</td>
        <td>{b.proveedor === "GOOGLE" && !b.activo ?
          <button type="button" disabled={guardando || !estadoProveedores?.google_configurado}
            onClick={() => void conectarGoogle(b.id)}>Conectar con Google</button>
          : b.activo ? "Autorizado; revisar sincronización" : "OAuth pendiente"}</td>
      </tr>)}</tbody>
    </table>
    <h4>Remitentes asociados a Gestores</h4>
    <form className="filtros" onSubmit={(e) => void crearRemitente(e)}>
      <label>Correo remitente
        <input type="email" required value={direccionRemitente}
          onChange={(e) => setDireccionRemitente(e.target.value)}
          placeholder="jenny2026@gmail.com" />
      </label>
      <label>Gestor propietario
        <select required value={gestorId} onChange={(e) => setGestorId(e.target.value)}>
          <option value="">Seleccionar Gestor</option>
          {(gestores ?? []).map((g) =>
            <option key={g.id} value={g.id}>{g.codigo} · {g.nombre}</option>)}
        </select>
      </label>
      <button type="submit" disabled={guardando || !gestorId}>Registrar remitente</button>
    </form>
    {errorRemitentes && <p role="alert">{errorRemitentes}</p>}
    <table>
      <thead><tr><th>Remitente autorizado</th><th>Gestor</th></tr></thead>
      <tbody>{(remitentes ?? []).map((r) => <tr key={r.id}>
        <td>{r.direccion}</td><td>{r.gestor}</td>
      </tr>)}</tbody>
    </table>
    <h4>Incidencias pendientes de revisión</h4>
    <button type="button" onClick={recargarIncidencias}>Actualizar incidencias</button>
    {errorIncidencias && <p role="alert">{errorIncidencias}</p>}
    <table>
      <thead><tr><th>Fecha</th><th>Buzón receptor</th><th>Remitente</th><th>Gestor</th><th>Estado</th><th>Motivo</th></tr></thead>
      <tbody>{(incidencias ?? []).map((i) => <tr key={i.id}>
        <td>{new Date(i.fecha).toLocaleString("es-PE")}</td>
        <td>{i.buzon}</td><td>{i.remitente}</td><td>{i.gestor ?? "Sin asignar"}</td>
        <td>{i.estado}</td><td>{i.motivo ?? "Pendiente"}</td>
      </tr>)}</tbody>
    </table>
    {incidencias?.length === 0 && <p>No hay incidencias pendientes registradas.</p>}
    {mensaje && <p role="status">{mensaje}</p>}
  </section>;
}
