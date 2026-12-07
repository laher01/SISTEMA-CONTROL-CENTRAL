import { useState, type FormEvent } from "react";

import { enviarJson, useDatos } from "../api";
import type { SesionActual } from "../tipos";

export function Login({ alIngresar, plataforma = false }: {
  alIngresar: () => void;
  plataforma?: boolean;
}) {
  const [espacio, setEspacio] = useState("");
  const [login, setLogin] = useState("");
  const [clave, setClave] = useState("");
  const [error, setError] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [solicitar, setSolicitar] = useState(false);
  const [correo, setCorreo] = useState("");
  const [nombre, setNombre] = useState("");
  const [codigo, setCodigo] = useState("");
  const [mensajeSolicitud, setMensajeSolicitud] = useState("");
  const { datos: administracion } = useDatos<{ por_subdominio: boolean; nombre: string; codigo: string }>("/api/v1/auth/administracion-publica");
  const { datos: accesoPublico } = useDatos<{ registro_publico: boolean }>(
    "/api/v1/auth/acceso-publico",
  );

  const ingresar = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setEnviando(true);
    try {
      await enviarJson<SesionActual>("/api/v1/auth/login", "POST", { plataforma, espacio: plataforma || administracion?.por_subdominio ? null : espacio.trim() || null, login, clave });
      alIngresar();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setEnviando(false);
    }
  };


  const enviarSolicitud = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setMensajeSolicitud("");
    try {
      await enviarJson("/api/v1/auth/solicitar-acceso", "POST", {
        email: correo,
        nombre,
        codigo_solicitado: codigo,
      });
      setMensajeSolicitud("Solicitud enviada. Debe ser aprobada por SUPERADMIN.");
      setCorreo("");
      setNombre("");
      setCodigo("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <main className={plataforma ? "login-contenedor login-plataforma" : "login-contenedor"}>
      {plataforma && <aside className="login-marca">
        <a href="/">FACT CENTRAL</a>
        <p>Consola de plataforma</p>
      </aside>}
      <section className="login-tarjeta">
        <h1>{plataforma ? "Acceso SUPERADMIN" : "FACT CENTRAL"}</h1>
        <p className="tenue">{plataforma ? "Usa tu cuenta de plataforma." : administracion?.por_subdominio ? `Administración: ${administracion.nombre}` : "Ingresa con la cuenta asignada por Administración."}</p>
        <form onSubmit={ingresar} className="login-formulario">
          {!plataforma && !administracion?.por_subdominio && <label>
            Espacio administrativo
            <input value={espacio} onChange={(e) => setEspacio(e.target.value)} placeholder="Código o nombre de Administración" autoComplete="organization" />
          </label>}
          <label>
            Usuario o correo
            <input
              value={login}
              onChange={(e) => setLogin(e.target.value)}
              autoComplete="username"
              required
            />
          </label>
          <label>
            Clave
            <input
              type="password"
              value={clave}
              onChange={(e) => setClave(e.target.value)}
              autoComplete="current-password"
              required
            />
          </label>
          <button type="submit" disabled={enviando}>
            {enviando ? "Ingresando…" : "Iniciar sesión"}
          </button>
          {error && <p className="error">{error}</p>}
        </form>

        {!plataforma && accesoPublico?.registro_publico && (
          <button
            type="button"
            className="enlace-boton"
            onClick={() => setSolicitar((v) => !v)}
          >
            {solicitar ? "Volver al inicio de sesión" : "Solicitar acceso"}
          </button>
        )}

        {!plataforma && accesoPublico?.registro_publico && solicitar && (
          <form onSubmit={enviarSolicitud} className="login-formulario">
            <h3>Solicitar acceso</h3>
            <input
              type="text"
              placeholder="Nombre completo"
              value={nombre}
              onChange={(e) => setNombre(e.target.value)}
              required
            />
            <input
              type="email"
              placeholder="Correo autorizado"
              value={correo}
              onChange={(e) => setCorreo(e.target.value)}
              required
            />
            <input
              type="text"
              placeholder="Código solicitado, por ejemplo LUIS01"
              value={codigo}
              onChange={(e) => setCodigo(e.target.value.toUpperCase())}
              required
            />
            <button type="submit">Enviar solicitud</button>
            {mensajeSolicitud && <p>{mensajeSolicitud}</p>}
          </form>
        )}
        {plataforma && <a href="/acceso-empresas">Ingresar a mi empresa</a>}
      </section>
    </main>
  );
}

export function CambiarClave({
  sesion,
  alCambiar,
}: {
  sesion: SesionActual;
  alCambiar: () => void;
}) {
  const [actual, setActual] = useState("");
  const [nueva, setNueva] = useState("");
  const [repetir, setRepetir] = useState("");
  const [error, setError] = useState("");

  const [guardando, setGuardando] = useState(false);
  const [mensaje, setMensaje] = useState("");
  const obligatorio = sesion.cambio_clave_obligatorio;

  const cambiar = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setMensaje("");
    if (nueva !== repetir) {
      setError("Las claves nuevas no coinciden");
      return;
    }
    setGuardando(true);
    try {
      await enviarJson<SesionActual>("/api/v1/auth/cambiar-clave", "POST", {
        clave_actual: actual,
        clave_nueva: nueva,
      });
      setActual("");
      setNueva("");
      setRepetir("");
      if (obligatorio) alCambiar();
      else setMensaje("Contraseña actualizada.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setGuardando(false);
    }
  };

  const formulario = (
      <section className="login-tarjeta">
        <h2>{obligatorio ? "Cambiar clave temporal" : "Cambiar contraseña"}</h2>
        <p>
          {sesion.codigo} · {sesion.nombre}
        </p>
        {obligatorio && <p className="tenue">Por seguridad debes reemplazar la clave temporal antes de usar FACT CENTRAL.</p>}
        <form onSubmit={cambiar} className="login-formulario">
          <input
            type="password"
            placeholder={obligatorio ? "Clave temporal" : "Contraseña actual"}
            aria-label={obligatorio ? "Clave temporal" : "Contraseña actual"}
            autoComplete="current-password"
            value={actual}
            onChange={(e) => setActual(e.target.value)}
            required
          />
          <input
            type="password"
            placeholder="Nueva clave"
            aria-label="Nueva clave"
            autoComplete="new-password"
            value={nueva}
            onChange={(e) => setNueva(e.target.value)}
            required
          />
          <input
            type="password"
            placeholder="Repetir nueva clave"
            aria-label="Repetir nueva clave"
            autoComplete="new-password"
            value={repetir}
            onChange={(e) => setRepetir(e.target.value)}
            required
          />
          <button type="submit" disabled={guardando}>Guardar nueva clave</button>
          {mensaje && <p role="status">{mensaje}</p>}
          {error && <p role="alert" className="error">{error}</p>}
        </form>
      </section>
  );
  return obligatorio ? <main className="login-contenedor">{formulario}</main> : formulario;
}
