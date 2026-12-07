/**
 * Cliente REST de la API existente (FastAPI en AWS), el mismo de las prácticas 5.1 y 5.2. Centraliza URL base, Fetch con
 * async/await, timeout, autenticación Bearer, validación de JSON y errores.
 * GET solo consulta; las órdenes se envían con POST y JSON según el Swagger. Nunca por GET.
 * Abortar por timeout NO garantiza que el servidor no haya ejecutado la orden.
 */
import { CONFIG } from './config.js';

export class ErrorApi extends Error {
  constructor(mensaje, { status = 0, datos = null } = {}) {
    super(mensaje);
    this.name = 'ErrorApi';
    this.status = status;
    this.datos = datos;
  }
}

const entero = (v, min = 1) => Number.isInteger(v) && v >= min;

export function crearClienteApi({ base = CONFIG.API_BASE_URL, timeout = CONFIG.TIEMPO_ESPERA_MS, token = () => null, alNoAutorizado = () => {} } = {}) {
  async function solicitar(ruta, { metodo = 'GET', json, formulario, autenticado = false, espera = timeout } = {}) {
    const control = new AbortController();
    const reloj = setTimeout(() => control.abort(), espera);
    const encabezados = { Accept: 'application/json' };
    let cuerpo;
    if (json !== undefined) { encabezados['Content-Type'] = 'application/json'; cuerpo = JSON.stringify(json); }
    if (formulario) { cuerpo = new URLSearchParams(formulario); }
    const t = token();
    if (autenticado && !t) throw new ErrorApi('Inicia sesión primero.', { status: 401 });
    if (t && autenticado) encabezados.Authorization = `Bearer ${t}`;
    const inicio = performance.now();
    let respuesta;
    try {
      respuesta = await fetch(base + ruta, { method: metodo, headers: encabezados, body: cuerpo, signal: control.signal, cache: 'no-store', credentials: 'omit' });
    } catch (e) {
      throw new ErrorApi(e?.name === 'AbortError' ? `Sin respuesta en ${espera / 1000} s` : 'Sin conexión con la API', { status: 0 });
    } finally {
      clearTimeout(reloj);
    }
    const ms = Math.round(performance.now() - inicio);
    let datos = null;
    const texto = await respuesta.text();
    if (texto) {
      try { datos = JSON.parse(texto); } catch { throw new ErrorApi(`Respuesta no válida (HTTP ${respuesta.status})`, { status: respuesta.status }); }
    }
    if (!respuesta.ok) {
      if (respuesta.status === 401 && autenticado) alNoAutorizado(datos);
      const detalle = typeof datos?.detail === 'string' ? datos.detail : `HTTP ${respuesta.status}`;
      throw new ErrorApi(detalle, { status: respuesta.status, datos });
    }
    return { datos, status: respuesta.status, ms };
  }

  const api = {
    salud: () => solicitar('/health', { espera: 6000 }),
    saludBD: () => solicitar('/health/db', { espera: 8000 }),

    async login(usuario, password) {
      const { datos } = await solicitar('/auth/login', { metodo: 'POST', formulario: { username: usuario, password } });
      if (typeof datos?.access_token !== 'string') throw new ErrorApi('Respuesta de inicio de sesión no válida');
      return datos;
    },

    async iniciarInvitado(idVehiculo) {
      if (!entero(idVehiculo)) throw new ErrorApi('Vehículo inválido');
      const { datos } = await solicitar('/invitados/sesiones', { metodo: 'POST', json: { id_vehiculo: idVehiculo } });
      if (typeof datos?.access_token !== 'string') throw new ErrorApi('Respuesta de prueba no válida');
      return datos;
    },

    terminarInvitado: () => solicitar('/invitados/sesion', { metodo: 'DELETE', autenticado: true, espera: 4000 }),
    logout: () => solicitar('/auth/logout', { metodo: 'POST', autenticado: true, espera: 4000 }),

    /** Catálogo real de la unidad. Se valida la forma antes de usarlo. */
    async catalogo(idVehiculo) {
      if (!entero(idVehiculo)) throw new ErrorApi('Vehículo inválido');
      const { datos } = await solicitar(`/vehiculos/${idVehiculo}/comandos`, { autenticado: true });
      if (!Array.isArray(datos)) throw new ErrorApi('El catálogo no es una lista');
      return datos.filter((c) => c && typeof c.nombre === 'string' && /^[A-Z0-9_]{1,60}$/.test(c.nombre) && entero(c.codigo, 0));
    },

    /** POST /vehiculos/{id}/movimientos con el código real del catálogo. */
    async enviarMovimiento(idVehiculo, { codigo, duracion_ms, origen = CONFIG.ORIGEN }) {
      if (!entero(idVehiculo) || !entero(codigo, 0)) throw new ErrorApi('Comando inválido');
      const duracion = Math.min(10000, Math.max(50, Math.round(duracion_ms || 500)));
      return solicitar(`/vehiculos/${idVehiculo}/movimientos`, {
        metodo: 'POST', autenticado: true, json: { codigo, duracion_ms: duracion, origen },
      });
    },
  };

  /** Adaptador para el controlador de comandos (misma interfaz que puede usar CONTROL). */
  api.adaptadorComandos = (idVehiculo) => ({
    async enviar({ codigo, duracion_ms }) {
      try {
        const r = await api.enviarMovimiento(idVehiculo, { codigo, duracion_ms });
        return { ok: true, status: r.status, datos: r.datos, ms: r.ms };
      } catch (e) {
        return { ok: false, status: e.status || 0, error: e.message, datos: e.datos };
      }
    },
  });

  return api;
}
