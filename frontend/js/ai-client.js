/**
 * Cliente del servicio auxiliar de IA (POST /ia/voice/interpret). Independiente del proveedor:
 * envía audio o texto de prueba con FormData (el navegador pone el Content-Type multipart)
 * y valida la forma de la respuesta antes de entregarla. La respuesta es una PROPUESTA.
 */
import { CONFIG } from './config.js';

export class ErrorIA extends Error {
  /** codigo: CUOTA_AGOTADA | LIMITE_LOCAL | TIMEOUT_IA | JSON_INVALIDO | SIN_CONEXION | SESION_INVALIDA | ... */
  constructor(codigo, mensaje, status = 0) {
    super(mensaje);
    this.name = 'ErrorIA';
    this.codigo = codigo;
    this.status = status;
  }
}

const EXT = { 'audio/webm': 'webm', 'audio/mp4': 'm4a', 'audio/ogg': 'ogg', 'audio/mpeg': 'mp3', 'audio/wav': 'wav' };

/** Valida la forma de la respuesta (no se confía en el servidor ni en la IA). */
export function validarForma(d) {
  const esTexto = (v) => typeof v === 'string';
  const entOpc = (v) => v === null || Number.isInteger(v);
  if (!d || typeof d !== 'object' || typeof d.valido !== 'boolean' || !esTexto(d.transcripcion)
    || !(d.codigo === null || esTexto(d.codigo)) || !entOpc(d.codigo_numero) || !entOpc(d.duracion_ms)
    || !esTexto(d.proveedor) || !Number.isInteger(d.latencia_ms)
    || !(d.intencion === undefined || ['COMANDO', 'CONFIRMAR', 'CANCELAR', 'IGNORADO'].includes(d.intencion))) {
    throw new ErrorIA('JSON_INVALIDO', 'La respuesta del servicio de IA no tiene la forma esperada.');
  }
  return d;
}

export function crearClienteIA({ base = CONFIG.IA_BASE_URL, timeout = CONFIG.IA_TIEMPO_ESPERA_MS, token = () => null, fetchFn = (...a) => fetch(...a) } = {}) {
  let pendiente = null;                // una sola interpretación a la vez

  async function solicitar(ruta, { metodo = 'GET', cuerpo, autenticado = false, espera = timeout } = {}) {
    const control = new AbortController();
    const reloj = setTimeout(() => control.abort(new DOMException('tiempo', 'TimeoutError')), espera);
    pendiente = control;
    const encabezados = { Accept: 'application/json' };
    if (autenticado) {
      const t = token();
      if (!t) { clearTimeout(reloj); throw new ErrorIA('SIN_SESION', 'Inicia sesión primero.', 401); }
      encabezados.Authorization = `Bearer ${t}`;
    }
    const inicio = performance.now();
    let r;
    try {
      r = await fetchFn(base + ruta, { method: metodo, headers: encabezados, body: cuerpo, signal: control.signal, cache: 'no-store', credentials: 'omit' });
    } catch (e) {
      if (control.signal.aborted && control.signal.reason?.name === 'TimeoutError') throw new ErrorIA('TIMEOUT_IA', `El servicio de IA no respondió en ${Math.round(espera / 1000)} s.`);
      if (control.signal.aborted) throw new ErrorIA('CANCELADO', 'Interpretación cancelada.');
      throw new ErrorIA('SIN_CONEXION', 'Sin conexión con el servicio de IA.');
    } finally {
      clearTimeout(reloj);
      if (pendiente === control) pendiente = null;
    }
    const ms = Math.round(performance.now() - inicio);
    let datos = null;
    const texto = await r.text();
    if (texto) {
      try { datos = JSON.parse(texto); } catch {
        const codigo = r.ok ? 'JSON_INVALIDO' : r.status === 504 ? 'TIMEOUT_IA' : r.status === 429 ? 'CUOTA_AGOTADA' : 'ERROR_IA';
        throw new ErrorIA(codigo, r.status === 502 || r.status === 503 ? 'El servicio de IA no está disponible (¿servicio detenido en EC2?).' : `Respuesta no válida (HTTP ${r.status}).`, r.status);
      }
    }
    if (!r.ok) {
      const codigo = typeof datos?.codigo === 'string' ? datos.codigo : r.status === 429 ? 'CUOTA_AGOTADA' : r.status === 504 ? 'TIMEOUT_IA' : 'ERROR_IA';
      const detalle = typeof datos?.detail === 'string' ? datos.detail : `HTTP ${r.status}`;
      throw new ErrorIA(codigo, detalle, r.status);
    }
    return { datos, ms, status: r.status };
  }

  return {
    async salud() {
      const { datos, ms } = await solicitar('/voice/health', { espera: 6000 });
      if (!Array.isArray(datos?.proveedores)) throw new ErrorIA('JSON_INVALIDO', 'Salud del servicio de IA no válida.');
      return { ...datos, ms };
    },

    /**
     * @param {{ proveedor: string, idVehiculo: number, audio?: {blob: Blob, mime: string, duracionMs: number}, texto?: string }} p
     */
    async interpretar({ proveedor, idVehiculo, audio = null, texto = '', palabraClave = '' }) {
      if (!/^[a-z]{2,20}$/.test(proveedor || '')) throw new ErrorIA('ENTRADA_INVALIDA', 'Proveedor no válido.');
      if (!Number.isInteger(idVehiculo)) throw new ErrorIA('ENTRADA_INVALIDA', 'Vehículo no válido.');
      if (Boolean(audio) === Boolean(texto)) throw new ErrorIA('ENTRADA_INVALIDA', 'Envía audio o texto de prueba.');
      const fd = new FormData();
      fd.append('proveedor', proveedor);
      fd.append('id_vehiculo', String(idVehiculo));
      if (palabraClave) fd.append('palabra_clave', palabraClave);
      if (audio) {
        const base = audio.mime.split(';')[0];
        fd.append('audio', audio.blob, `voz.${EXT[base] || 'webm'}`);
        fd.append('duracion_ms', String(Math.round(audio.duracionMs)));
      } else {
        fd.append('texto', texto.slice(0, 200));
      }
      const { datos, ms } = await solicitar('/voice/interpret', { metodo: 'POST', cuerpo: fd, autenticado: true });
      return { ...validarForma(datos), latencia_total_ms: ms };
    },

    /** Aborta la interpretación en curso (la respuesta tardía se ignora). */
    cancelar() { pendiente?.abort(new DOMException('cancelado', 'AbortError')); pendiente = null; },
  };
}
