import AvisoEmpresasPanel from "./componentes/AvisoEmpresasPanel";
import ContabilidadItems from "./paginas/ContabilidadItems";
import CategoriasItems from "./paginas/CategoriasItems";
import CatalogoItems from "./paginas/CatalogoItems";
import ReescanearItems from "./paginas/ReescanearItems";
import { useCallback, useEffect, useRef, useState } from "react";
import { Navigate, NavLink, Route, Routes } from "react-router-dom";

import { enviarJson, obtener, useDatos } from "./api";
import { consultarAvisoEmpresas, type AvisoEmpresas } from "./avisoEmpresas";
import NexusFlotante from "./componentes/NexusFlotante";
import AparienciaPersonal from "./componentes/AparienciaPersonal";
import Alertas from "./paginas/Alertas";
import AprobacionesMISD from "./paginas/AprobacionesMISD";
import Configuracion from "./paginas/Configuracion";
import CarteraGerencia from "./paginas/CarteraGerencia";
import Chat from "./paginas/Chat";
import Comisiones from "./paginas/Comisiones";
import ComisionesResponsables from "./paginas/ComisionesResponsables";
import Dashboard from "./paginas/Dashboard";
import Documentos from "./paginas/Documentos";
import Empresas from "./paginas/Empresas";
import ConsultasEmpresas from "./paginas/ConsultasEmpresas";
import ExpedienteDetalle from "./paginas/ExpedienteDetalle";
import Expedientes from "./paginas/Expedientes";
import { CambiarClave, Login } from "./paginas/Login";
import Presentacion from "./paginas/Presentacion";
import LandingPublica from "./paginas/LandingPublica";
import PaginaLegal from "./paginas/PaginasPublicas";
import Organizacion from "./paginas/Organizacion";
import ObservacionesSunat from "./paginas/ObservacionesSunat";
import MiEquipoResponsable from "./paginas/MiEquipoResponsable";
import CuentasDepositarResponsable from "./paginas/CuentasDepositarResponsable";
import ConsolidadoGerencia from "./paginas/ConsolidadoGerencia";
import Pagos from "./paginas/Pagos";
import PagoDocumental from "./paginas/PagoDocumental";
import PagoGestores from "./paginas/PagoGestores";
import Pendientes from "./paginas/Pendientes";
import Produccion from "./paginas/Produccion";
import Registros from "./paginas/Registros";
import RecepcionGestor from "./paginas/RecepcionGestor";
import ResumenEmpresas from "./paginas/ResumenEmpresas";
import ResponsablesOperativos from "./paginas/ResponsablesOperativos";
import Secretaria from "./paginas/Secretaria";
import Subir from "./paginas/Subir";
import type { SesionActual } from "./tipos";

type RolSesion = SesionActual["rol"];

const MENU: { a: string; texto: string; icono: string; roles: RolSesion[] }[] = [
  {
    a: "/",
    texto: "Dashboard",
    icono: "⌂",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
  },
  { a: "/resumen-empresas", texto: "Resumen empresas", icono: "▤", roles: ["SUPERADMIN", "ADMINISTRADOR", "SECRETARIA", "GESTOR", "USUARIO", "RESPONSABLE", "GERENTE"] },
  { a: "/crear-gestores", texto: "Creador de Gestor", icono: "♙", roles: ["USUARIO"] },
  { a: "/responsables-operativos", texto: "Crear Responsables", icono: "♙", roles: ["GERENTE", "SECRETARIA"] },
  { a: "/crear-usuarios", texto: "Crear Usuarios", icono: "♙", roles: ["RESPONSABLE"] },
  { a: "/mi-cartera", texto: "Mi cartera comercial", icono: "▥", roles: ["GERENTE"] },
  { a: "/contabilidad-items", texto: "Contabilidad de Ítems", icono: "▦", roles: ["ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"] },
  { a: "/contabilidad-items/categorias", texto: "Categorías", icono: "↳", roles: ["ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"] },
  { a: "/contabilidad-items/catalogo", texto: "Ítems", icono: "↳", roles: ["ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"] },
  { a: "/contabilidad-items/reescanear", texto: "Reescanear", icono: "↳", roles: ["ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"] },
  { a: "/mi-equipo", texto: "Mis Usuarios", icono: "♙", roles: ["RESPONSABLE"] },
  { a: "/mi-equipo/pedidos", texto: "Pedidos", icono: "▤", roles: ["RESPONSABLE"] },
  { a: "/mi-equipo/cobros", texto: "Cobros y clientes", icono: "◈", roles: ["RESPONSABLE"] },
  { a: "/mi-equipo/pagos", texto: "Pago de Usuarios", icono: "▣", roles: ["RESPONSABLE"] },
  { a: "/mi-equipo/cuentas-depositar", texto: "Cuentas a depositar", icono: "▤", roles: ["RESPONSABLE"] },
  { a: "/pago-gestores", texto: "Pago de Gestores", icono: "▣", roles: ["USUARIO"] },
  { a: "/comisiones", texto: "Simular comisiones", icono: "◉", roles: ["RESPONSABLE", "USUARIO"] },
  { a: "/subir", texto: "Subir documentos", icono: "↑", roles: ["GESTOR"] },
  { a: "/mi-recepcion", texto: "Recepción Automática", icono: "✉", roles: ["GESTOR", "ADMINISTRADOR"] },
  {
    a: "/registros",
    texto: "Registros",
    icono: "▦",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
  },
  { a: "/registros/sunat", texto: "Fiscalización SUNAT", icono: "↳", roles: ["ADMINISTRADOR", "SECRETARIA", "GERENTE"] },
  {
    a: "/chat",
    texto: "Chat interno",
    icono: "◌",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
  },
  {
    a: "/secretaria",
    texto: "Control documental",
    icono: "▧",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "SECRETARIA"],
  },
  {
    a: "/documentos",
    texto: "Documentos",
    icono: "▤",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "SECRETARIA", "USUARIO", "GESTOR"],
  },
  {
    a: "/expedientes",
    texto: "Expedientes",
    icono: "▱",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
  },
  {
    a: "/aprobaciones-misd",
    texto: "Solicitudes MISD",
    icono: "✓",
    roles: ["ADMINISTRADOR", "RESPONSABLE"],
  },
  {
    a: "/pendientes",
    texto: "Pendientes",
    icono: "◷",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
  },
  {
    a: "/alertas",
    texto: "Alertas",
    icono: "⚑",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
  },
  {
    a: "/empresas",
    texto: "Empresas",
    icono: "▥",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"],
  },
  { a: "/organizacion", texto: "Organización", icono: "♧", roles: ["SUPERADMIN", "ADMINISTRADOR", "RESPONSABLE", "USUARIO"] },
  {
    a: "/produccion",
    texto: "Producción",
    icono: "▥",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "USUARIO", "GESTOR"],
  },
  {
    a: "/pagos",
    texto: "Pagos",
    icono: "▣",
    roles: ["SUPERADMIN", "ADMINISTRADOR", "GERENTE"],
  },
  {
    a: "/consolidado",
    texto: "Consolidado",
    icono: "▣",
    roles: ["SECRETARIA"],
  },
  {
    a: "/configuracion",
    texto: "Configuración",
    icono: "⚙",
    roles: ["SUPERADMIN", "ADMINISTRADOR"],
  },
];

export default function App() {
  const [modoBarra, setModoBarra] = useState<"AUTOMATICO" | "MANUAL">(() => window.localStorage.getItem("fc-sidebar-mode") === "MANUAL" ? "MANUAL" : "AUTOMATICO");
  const [barraAbierta, setBarraAbierta] = useState(false);
  const aplicarModoPersonal = useCallback((modo: "AUTOMATICO" | "MANUAL") => {
    setModoBarra(modo);
  }, []);
  const cambiarModo = (modo: "AUTOMATICO" | "MANUAL") => {
    setModoBarra(modo);
    window.localStorage.setItem("fc-sidebar-mode", modo);
    setBarraAbierta(false);
  };
  const { datos: sesion, error, cargando, recargar } = useDatos<SesionActual>("/api/v1/auth/me");
  const { datos: activaciones } = useDatos<{ registros: boolean; control_documental: boolean; documentos: boolean; expedientes: boolean }>("/api/v1/configuracion/permisos/secretaria");

  const [avisoEmpresas, setAvisoEmpresas] = useState<AvisoEmpresas>();
  const [consultandoEmpresas, setConsultandoEmpresas] = useState(false);
  const ingresoPendiente = useRef(false);
  const consultaAviso = useRef<AbortController | null>(null);
  const alIngresar = () => {
    consultaAviso.current?.abort();
    consultaAviso.current = null;
    setAvisoEmpresas(undefined);
    ingresoPendiente.current = true;
    recargar();
  };

  useEffect(() => {
    if (!ingresoPendiente.current || cargando || error || !sesion || sesion.cambio_clave_obligatorio
      || consultaAviso.current) return;
    if (sesion.rol === "SUPERADMIN") return;

    // Solo Login habilita este efecto. Una sesión recuperada tras recargar no lo habilita.
    const controlador = new AbortController();
    consultaAviso.current = controlador;
    ingresoPendiente.current = false;
    const mostrar = (aviso: AvisoEmpresas) => {
      if (!controlador.signal.aborted && (aviso.incompleta || aviso.hallazgos.length)) {
        setAvisoEmpresas(aviso);
      }
    };
    void Promise.resolve().then(async () => {
      if (controlador.signal.aborted) return;
      try {
        const configuracion = await obtener<Record<string, boolean>>(
          "/api/v1/configuracion/permisos/notificaciones", controlador.signal,
        );
        if (controlador.signal.aborted || configuracion[sesion.rol] !== true) return;
        setConsultandoEmpresas(true);
        mostrar(await consultarAvisoEmpresas(controlador.signal, mostrar));
      } catch {
        mostrar({ hallazgos: [], incompleta: true });
      } finally {
        if (!controlador.signal.aborted) setConsultandoEmpresas(false);
      }
    });
  }, [cargando, error, sesion]);

  if (window.location.pathname === "/privacidad") return <PaginaLegal tipo="privacidad" />;
  if (window.location.pathname === "/terminos") return <PaginaLegal tipo="terminos" />;
  if (window.location.pathname === "/bienvenida") return <LandingPublica />;
  // /ingresar es una ruta de autenticación, nunca una landing pública.
  // Priorizarla explícitamente para evitar regresiones en cambios de portada.
  const host = window.location.hostname;
  const esPortadaNexomar = host === "nexomarnegocioseirl.online" || host === "www.nexomarnegocioseirl.online";
  if (window.location.pathname.replace(/\/+$/, "") === "/ingresar") {
    if (cargando) return <main className="contenido"><p>Cargando sesión…</p></main>;
    if (!sesion || error || (esPortadaNexomar && sesion.rol !== "SUPERADMIN")) {
      return <Login alIngresar={alIngresar} plataforma={esPortadaNexomar} />;
    }
    if (sesion.cambio_clave_obligatorio) return <CambiarClave sesion={sesion} alCambiar={recargar} />;
    return <Navigate to={sesion.rol === "SUPERADMIN" ? "/configuracion" : "/"} replace />;
  }
  if (cargando) return <main className="contenido"><p>Cargando sesión…</p></main>;
  if (!sesion || error) {
    const esPortalOracle = window.location.hostname === "factcentral.online";
    return esPortalOracle ? <Presentacion /> : <Login alIngresar={alIngresar} />;
  }
  if (sesion.cambio_clave_obligatorio) {
    return <CambiarClave sesion={sesion} alCambiar={recargar} />;
  }

  const cerrarSesion = async () => {
    consultaAviso.current?.abort();
    consultaAviso.current = null;
    ingresoPendiente.current = false;
    setAvisoEmpresas(undefined);
    setConsultandoEmpresas(false);
    try {
      await enviarJson<unknown>("/api/v1/auth/logout", "POST");
    } finally {
      recargar();
    }
  };

  const menu = sesion.rol === "SUPERADMIN"
    ? [{ a: "/configuracion", texto: "Consola SaaS", icono: "⚙", roles: ["SUPERADMIN" as RolSesion] }]
    : MENU.filter((item) => item.roles.includes(sesion.rol) && (sesion.rol !== "SECRETARIA" || (
      (!["/registros", "/registros/sunat"].includes(item.a) || activaciones?.registros !== false) &&
      (item.a !== "/secretaria" || activaciones?.control_documental !== false) &&
      (item.a !== "/documentos" || activaciones?.documentos !== false)
    )));
  const cadena = sesion.rol === "GESTOR"
    ? [{ rol: "GESTOR", codigo: sesion.codigo, nombre: sesion.nombre }, ...(sesion.jerarquia ?? [])]
    : sesion.rol === "USUARIO"
      ? (sesion.jerarquia?.length ? sesion.jerarquia : [{ rol: "USUARIO", codigo: sesion.codigo, nombre: sesion.nombre }])
      : [{ rol: sesion.rol, codigo: sesion.codigo, nombre: sesion.nombre }];
  const dominio = window.location.hostname;

  return (
    <div className="app">
      <aside className={`menu menu-ajustable ${barraAbierta ? "menu-abierto" : "menu-cerrado"}`} onMouseEnter={() => { if (modoBarra === "AUTOMATICO") setBarraAbierta(true); }} onMouseLeave={() => { if (modoBarra === "AUTOMATICO") setBarraAbierta(false); }}>
        <div className="barra-controles"><button type="button" className="barra-toggle" aria-label={barraAbierta ? "Contraer menú" : "Expandir menú"} aria-expanded={barraAbierta} title={barraAbierta ? "Contraer menú" : "Expandir menú"} onClick={() => setBarraAbierta(!barraAbierta)}>☰</button><div className="barra-opciones"><label htmlFor="modo-menu">Modo</label><select id="modo-menu" aria-label="Comportamiento del menú lateral" value={modoBarra} onChange={(e) => cambiarModo(e.target.value as "AUTOMATICO" | "MANUAL")}><option value="AUTOMATICO">Automático</option><option value="MANUAL">Manual</option></select></div></div>
        <AparienciaPersonal onBarra={aplicarModoPersonal} />
        <h1 className="barra-texto">FACT CENTRAL</h1>
        <div className="sesion-resumen barra-texto">
          <strong>{sesion.codigo}</strong>
          <span>{sesion.nombre}</span>
          <small>{sesion.rol}</small>

        </div>
        <nav>
          {menu.map((item) => (
            <NavLink key={item.a} to={item.a} end={item.a === "/" || item.a === "/registros"} className={item.a.startsWith("/contabilidad-items/") || item.a.startsWith("/registros/") ? "menu-subitem" : undefined} title={item.texto} aria-label={item.texto}>
              <span className="menu-icono" aria-hidden="true">{item.icono}</span><span className="barra-texto menu-etiqueta">{item.texto}</span>
            </NavLink>
          ))}
          <NavLink to="/mi-clave" title="Cambiar contraseña" aria-label="Cambiar contraseña">
            <span className="menu-icono" aria-hidden="true">⚿</span><span className="barra-texto menu-etiqueta">Cambiar contraseña</span>
          </NavLink>
        </nav>
        <button className="cerrar-sesion" onClick={cerrarSesion} title="Cerrar sesión" aria-label="Cerrar sesión"><span aria-hidden="true">⇥</span><span className="barra-texto"> Cerrar sesión</span></button>
      </aside>
      <main className="contenido">
        <header className="ruta-organizacion" aria-label="Dominio y cadena de responsabilidad">
          <div className="ruta-dominio"><strong>FACT CENTRAL</strong><span>{dominio}</span></div>
          <div className="ruta-personas">
            {cadena.map((persona, indice) => (
              <span className="ruta-persona" key={persona.rol + persona.codigo}>
                {indice > 0 && <span className="ruta-flecha" aria-hidden="true">→</span>}
                <strong>{persona.rol}:</strong> {persona.codigo} · {persona.nombre}
              </span>
            ))}
          </div>
        </header>
        {(consultandoEmpresas || avisoEmpresas) && (
          <AvisoEmpresasPanel aviso={avisoEmpresas} consultando={consultandoEmpresas}
            cerrar={() => setAvisoEmpresas(undefined)} />
        )}
        <Routes>
          <Route path="/mi-clave" element={<CambiarClave key={sesion.codigo + sesion.rol} sesion={sesion} alCambiar={recargar} />} />
          {sesion.rol === "SUPERADMIN" ? (
            <>
              <Route path="/configuracion" element={<Configuracion sesion={sesion} />} />
              <Route path="*" element={<Navigate to="/configuracion" replace />} />
            </>
          ) : (
          <>
          <Route path="/" element={sesion.es_administracion_demo && sesion.rol === "ADMINISTRADOR" ? <Navigate to="/organizacion" replace /> : <Dashboard key={`${sesion.rol}-${sesion.codigo}`} sesion={sesion} />} />
          <Route path="/ingresar" element={<Navigate to="/" replace />} />
          <Route path="/subir" element={sesion.rol === "GESTOR" ? <Subir sesion={sesion} /> : <Navigate to="/" replace />} />
          <Route path="/registros/sunat" element={["ADMINISTRADOR", "SECRETARIA", "GERENTE"].includes(sesion.rol) && !(sesion.rol === "SECRETARIA" && activaciones?.registros === false) ? <ObservacionesSunat /> : <Navigate to="/" replace />} />
          <Route path="/registros" element={sesion.rol === "SECRETARIA" && activaciones?.registros === false ? <Navigate to="/expedientes" replace /> : <Registros sesion={sesion} />} />
          <Route path="/mi-recepcion" element={sesion.rol === "GESTOR" ? <RecepcionGestor /> : <Navigate to={sesion.rol === "ADMINISTRADOR" ? "/configuracion?seccion=correos" : "/"} replace />} />
          <Route path="/chat" element={<Chat />} />
          <Route path="/secretaria" element={["SUPERADMIN", "ADMINISTRADOR", "SECRETARIA"].includes(sesion.rol) && !(sesion.rol === "SECRETARIA" && activaciones?.control_documental === false) ? <Secretaria sesion={sesion} /> : <Navigate to="/expedientes" replace />} />
          <Route path="/contabilidad-items" element={<ContabilidadItems />} />
          <Route path="/contabilidad-items/categorias" element={["ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"].includes(sesion.rol) ? <CategoriasItems puedeAdministrar={sesion.rol === "ADMINISTRADOR"} /> : <Navigate to="/contabilidad-items" replace />} />
          <Route path="/contabilidad-items/catalogo" element={["ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"].includes(sesion.rol) ? <CatalogoItems puedeAdministrar={sesion.rol === "ADMINISTRADOR"} /> : <Navigate to="/contabilidad-items" replace />} />
          <Route path="/contabilidad-items/reescanear" element={["ADMINISTRADOR", "GERENTE", "SECRETARIA", "RESPONSABLE", "USUARIO", "GESTOR"].includes(sesion.rol) ? <ReescanearItems rol={sesion.rol} /> : <Navigate to="/contabilidad-items" replace />} />
          <Route path="/documentos" element={sesion.rol === "SECRETARIA" && activaciones?.documentos === false ? <Navigate to="/expedientes" replace /> : <Documentos sesion={sesion} />} />
          <Route path="/expedientes" element={<Expedientes sesion={sesion} />} />
          <Route path="/expedientes/:id" element={<ExpedienteDetalle sesion={sesion} />} />
          <Route path="/pendientes" element={<Pendientes rol={sesion.rol} />} />
          <Route path="/pagos-documentales/:documentoId" element={<PagoDocumental />} />
          <Route path="/aprobaciones-misd" element={sesion.rol === "ADMINISTRADOR" || sesion.rol === "RESPONSABLE" ? <AprobacionesMISD rol={sesion.rol} /> : <Navigate to="/expedientes" replace />} />
          <Route path="/alertas" element={<Alertas sesion={sesion} />} />
          <Route path="/empresas" element={<Empresas sesion={sesion} />} />
          {(["coactiva", "ssco"] as const).map(tipo => (
            <Route key={tipo} path={`/empresas/${tipo}`} element={sesion.rol !== "SUPERADMIN"
              ? <ConsultasEmpresas key={tipo} tipo={tipo} puedeConfigurar={sesion.rol === "ADMINISTRADOR"} />
              : <Navigate to="/empresas" replace />} />
          ))}
          <Route path="/mi-equipo" element={<MiEquipoResponsable />} />
          <Route path="/mi-equipo/pedidos" element={<MiEquipoResponsable inicial="PEDIDOS" />} />
          <Route path="/mi-equipo/cobros" element={<MiEquipoResponsable inicial="COBROS" />} />
          <Route path="/mi-equipo/pagos" element={<MiEquipoResponsable inicial="PAGOS" />} />
          <Route path="/mi-equipo/cuentas-depositar" element={sesion.rol === "RESPONSABLE" ? <CuentasDepositarResponsable /> : <Navigate to="/" replace />} />
          <Route path="/pago-gestores" element={<PagoGestores />} />
          <Route path="/comisiones" element={<Comisiones sesion={sesion} />} />
          <Route path="/organizacion" element={<Organizacion sesion={sesion} />} />
          <Route path="/crear-gestores" element={<Organizacion sesion={sesion} />} />
          <Route path="/crear-usuarios" element={<MiEquipoResponsable />} />
          <Route path="/resumen-empresas" element={<ResumenEmpresas rol={sesion.rol} documentosHabilitados={sesion.rol !== "SECRETARIA" || activaciones?.documentos !== false} />} />
          <Route path="/responsables-operativos" element={<ResponsablesOperativos />} />
          <Route path="/mi-cartera" element={<CarteraGerencia />} />
          <Route path="/produccion" element={sesion.rol === "GERENTE" ? <Navigate to="/mi-cartera" replace /> : <Produccion />} />
          <Route path="/pagos" element={["ADMINISTRADOR", "GERENTE"].includes(sesion.rol) ? <Pagos sesion={sesion} /> : <Navigate to="/" replace />} />
          <Route path="/consolidado" element={sesion.rol === "SECRETARIA" ? <ConsolidadoGerencia /> : <Navigate to="/" replace />} />
          <Route path="/comisiones-responsables" element={sesion.rol === "GERENTE" ? <ComisionesResponsables sesion={sesion} /> : <Navigate to="/expedientes" replace />} />
          <Route path="/configuracion" element={<Configuracion sesion={sesion} />} />
          <Route path="*" element={<p>Página no encontrada.</p>} />
          </>
          )}
        </Routes>
      </main>
      <NexusFlotante sesion={sesion} />
    </div>
  );
}
