/**
 * Validación y arbitraje de comandos de voz (sin DOM ni red: recibe un adaptador de envío).
 *
 * Estados:
 *   DESARMADO      reposo; modo local o envío a AWS no habilitado (estado inicial).
 *   LISTO          reposo con envío a AWS habilitado explícitamente.
 *   GRABANDO       capturando audio.
 *   INTERPRETANDO  esperando al servicio de IA.
 *   PROPUESTA      la IA propuso un comando válido; espera confirmación explícita (caduca).
 *   CONFIRMADO     la persona confirmó; se envió UNA orden (o se simuló en modo local).
 *   ERROR          fallo de IA, red, WSS o REST: propuesta invalidada y envío desarmado. Rearme manual.
 *
 * Reglas de seguridad:
 *   - La IA solo propone. Cada propuesta vigente requiere confirmación; una confirmación = una orden.
 *   - DETENER nunca depende de la IA: detener() envía DETENER directo e ignora respuestas tardías.
 *     Si la IA propone DETENER, se ejecuta de inmediato (solo puede reducir el riesgo).
 *   - Un solo movimiento activo: no se confirma otro hasta que termine su duración o se detenga.
 *   - Fallo de IA/429/timeout/JSON inválido/WSS/REST → se invalida la propuesta y se desarma; no se reenvía nada.
 */
import { CONTROL } from './config.js';

export const ESTADOS = Object.freeze({
  DESARMADO: 'DESARMADO', LISTO: 'LISTO', GRABANDO: 'GRABANDO', INTERPRETANDO: 'INTERPRETANDO',
  PROPUESTA: 'PROPUESTA', CONFIRMADO: 'CONFIRMADO', ERROR: 'ERROR',
});
export const MODOS = Object.freeze({ LOCAL: 'LOCAL', AWS: 'AWS' });

/** Catálogo real → Map nombre → { nombre, codigo } (solo activos y no excluidos). */
export function mapaCatalogo(lista, excluidos = CONTROL.EXCLUIDOS) {
  const m = new Map();
  for (const c of lista || []) {
    if (!c || c.activo === false || typeof c.nombre !== 'string' || !Number.isInteger(c.codigo)) continue;
    if (excluidos.includes(c.nombre)) continue;
    m.set(c.nombre, { nombre: c.nombre, codigo: c.codigo, descripcion: c.descripcion || '' });
  }
  return m;
}

/** Validación independiente del servidor y del modelo. */
export function validarPropuesta(p, catalogo, { min = CONTROL.DURACION_MIN_MS, max = CONTROL.DURACION_MAX_MS } = {}) {
  const no = (motivo) => ({ ok: false, motivo });
  if (!p || typeof p !== 'object') return no('Propuesta vacía.');
  if (p.valido !== true) return no(typeof p.motivo === 'string' && p.motivo ? p.motivo : 'La IA no reconoció un movimiento válido.');
  if (typeof p.codigo !== 'string' || !/^[A-Z][A-Z0-9_]{1,39}$/.test(p.codigo)) return no('Código con formato inválido.');
  const cmd = catalogo.get(p.codigo);
  if (!cmd) return no(`${p.codigo} no está en el catálogo real autorizado.`);
  if (p.codigo_numero !== cmd.codigo) return no(`El código numérico (${p.codigo_numero}) no coincide con el catálogo (${cmd.codigo}).`);
  const esDetener = cmd.nombre === 'DETENER';
  if (!Number.isInteger(p.duracion_ms) || (!esDetener && (p.duracion_ms < min || p.duracion_ms > max))) {
    return no(`Duración fuera de rango (${p.duracion_ms} ms; permitido ${min}–${max}).`);
  }
  return { ok: true, comando: { nombre: cmd.nombre, codigo: cmd.codigo, duracion_ms: esDetener ? 500 : p.duracion_ms }, detener: esDetener };
}

export function crearControlador({ adaptador = null, alEvento = () => {}, ahora = () => performance.now(), temporizador = globalThis } = {}) {
  let estado = ESTADOS.DESARMADO;
  let modo = MODOS.LOCAL;
  let catalogo = new Map();
  let propuesta = null;           // { comando, transcripcion, expira, datos }
  let ticket = 0;                 // interpretación vigente (las respuestas de tickets viejos se ignoran)
  let epoca = 0;                  // cambia con cada DETENER/fallo: invalida respuestas REST tardías
  let enVuelo = false;
  let movimientoHasta = 0;
  let relojMovimiento = null;

  const emitir = (ev) => alEvento(ev);
  const reposo = () => (modo === MODOS.AWS ? ESTADOS.LISTO : ESTADOS.DESARMADO);
  function cambiar(nuevo, motivo = '') {
    if (nuevo === estado) return;
    const anterior = estado;
    estado = nuevo;
    emitir({ tipo: 'estado', estado, anterior, motivo, modo });
  }
  function limpiarMovimiento() { temporizador.clearTimeout(relojMovimiento); relojMovimiento = null; movimientoHasta = 0; }
  function descartarPropuesta(motivo) {
    if (propuesta) emitir({ tipo: 'propuesta_descartada', motivo });
    propuesta = null;
  }
  const detenerCodigo = () => catalogo.get('DETENER')?.codigo;

  async function enviarDetener(motivo) {
    const codigo = detenerCodigo();
    if (codigo === undefined || !adaptador) { emitir({ tipo: 'error', mensaje: 'No se pudo enviar DETENER: sin catálogo o sin sesión.' }); return; }
    emitir({ tipo: 'accion', comando: 'DETENER', codigo, duracion_ms: 500, motivo, simulado: false, directo: true });
    const r = await adaptador.enviar({ codigo, duracion_ms: 500 });
    emitir({ tipo: 'respuesta', comando: 'DETENER', ...r, tardia: false });
  }

  function desarmar(motivo, { error = false } = {}) {
    ticket += 1; epoca += 1; enVuelo = false;
    limpiarMovimiento();
    descartarPropuesta(motivo);
    if (error && modo === MODOS.AWS) { modo = MODOS.LOCAL; cambiar(ESTADOS.ERROR, motivo); return; }
    modo = MODOS.LOCAL;
    if (estado !== ESTADOS.ERROR) cambiar(ESTADOS.DESARMADO, motivo); else emitir({ tipo: 'estado', estado, anterior: estado, motivo, modo });
  }

  const api = {
    get estado() { return estado; },
    get modo() { return modo; },
    get propuesta() { return propuesta; },
    get enVuelo() { return enVuelo; },
    get movimientoActivo() { return movimientoHasta > ahora(); },
    get catalogo() { return catalogo; },

    configurarCatalogo(lista) { catalogo = mapaCatalogo(lista); },

    /** Habilitación explícita del envío a AWS (la app verifica sesión, catálogo, API y WSS). */
    habilitar() {
      if (estado === ESTADOS.ERROR) { emitir({ tipo: 'aviso', mensaje: 'Primero pulsa «Rearmar» para reconocer el error.' }); return false; }
      if (!catalogo.size || !adaptador) { emitir({ tipo: 'aviso', mensaje: 'Sin catálogo o sin sesión: no se puede habilitar el envío.' }); return false; }
      if (modo === MODOS.AWS) return true;
      descartarPropuesta('cambio de modo');
      ticket += 1;
      modo = MODOS.AWS;
      cambiar(ESTADOS.LISTO, 'envío a AWS habilitado');
      return true;
    },

    /** Vuelve a modo local (cambiar de modo cancela propuestas). */
    deshabilitar(motivo = 'envío deshabilitado') { desarmar(motivo); },

    /** Recuperación manual tras ERROR: queda en modo local, desarmado. */
    rearmar() {
      if (estado !== ESTADOS.ERROR) return;
      modo = MODOS.LOCAL;
      cambiar(ESTADOS.DESARMADO, 'rearme manual');
    },

    puedeGrabar() { return [ESTADOS.DESARMADO, ESTADOS.LISTO, ESTADOS.PROPUESTA, ESTADOS.CONFIRMADO].includes(estado); },

    iniciarGrabacion() {
      if (!api.puedeGrabar()) return false;
      descartarPropuesta('nueva grabación');
      ticket += 1;
      cambiar(ESTADOS.GRABANDO);
      return true;
    },

    cancelarGrabacion(motivo = 'grabación cancelada') {
      if (estado !== ESTADOS.GRABANDO) return;
      ticket += 1;
      cambiar(reposo(), motivo);
    },

    /** Desde GRABANDO (audio) o desde reposo (texto de prueba). Devuelve el ticket a usar en la respuesta. */
    iniciarInterpretacion() {
      if (estado !== ESTADOS.GRABANDO && !api.puedeGrabar()) return null;
      descartarPropuesta('nueva interpretación');
      ticket += 1;
      cambiar(ESTADOS.INTERPRETANDO);
      return ticket;
    },

    cancelarInterpretacion(motivo = 'interpretación cancelada') {
      if (estado !== ESTADOS.INTERPRETANDO) return;
      ticket += 1;
      cambiar(reposo(), motivo);
    },

    recibirPropuesta(datos, t) {
      if (t !== ticket || estado !== ESTADOS.INTERPRETANDO) { emitir({ tipo: 'aviso', mensaje: 'Propuesta tardía ignorada.' }); return null; }
      const v = validarPropuesta(datos, catalogo.size ? catalogo : new Map());
      if (!v.ok) {
        emitir({ tipo: 'rechazo', motivo: v.motivo, datos });
        cambiar(reposo(), 'propuesta rechazada');
        return v;
      }
      if (v.detener) {                              // DETENER no espera confirmación
        emitir({ tipo: 'aviso', mensaje: 'La IA propuso DETENER: se ejecuta de inmediato (no requiere confirmación).' });
        cambiar(reposo(), 'DETENER por voz');
        api.detener('DETENER por voz');
        return v;
      }
      propuesta = { comando: v.comando, transcripcion: datos.transcripcion, datos, expira: ahora() + CONTROL.PROPUESTA_VIGENTE_MS };
      cambiar(ESTADOS.PROPUESTA);
      emitir({ tipo: 'propuesta', propuesta });
      return v;
    },

    /** Error de IA (429, timeout, JSON inválido, red…): invalida y desarma. */
    falloIA(error, t, { restAccesible = false } = {}) {
      if (t !== ticket) return;
      const motivo = `${error.codigo || 'ERROR_IA'}: ${error.message}`;
      const estabaAws = modo === MODOS.AWS;
      desarmar(motivo, { error: true });
      if (!estabaAws) emitir({ tipo: 'error', mensaje: `IA: ${error.message}` });
      if (estabaAws && restAccesible) enviarDetener('STOP tras fallo de IA');
    },

    /** Confirmación explícita de la propuesta vigente: una sola orden. */
    async confirmar() {
      if (estado !== ESTADOS.PROPUESTA || !propuesta) { emitir({ tipo: 'aviso', mensaje: 'No hay una propuesta vigente que confirmar.' }); return false; }
      if (ahora() > propuesta.expira) { descartarPropuesta('caducó'); cambiar(reposo(), 'la propuesta caducó'); return false; }
      if (enVuelo || api.movimientoActivo) { emitir({ tipo: 'aviso', mensaje: 'Hay un movimiento activo: espera o pulsa DETENER.' }); return false; }
      const { comando } = propuesta;
      propuesta = null;
      cambiar(ESTADOS.CONFIRMADO, `${comando.nombre} confirmado`);
      const terminar = () => {
        relojMovimiento = temporizador.setTimeout(() => {
          movimientoHasta = 0; relojMovimiento = null;
          if (estado === ESTADOS.CONFIRMADO) cambiar(reposo(), 'movimiento terminado');
        }, comando.duracion_ms);
        movimientoHasta = ahora() + comando.duracion_ms;
      };
      if (modo === MODOS.LOCAL) {
        emitir({ tipo: 'accion', comando: comando.nombre, codigo: comando.codigo, duracion_ms: comando.duracion_ms, simulado: true, motivo: 'confirmado (modo local)' });
        terminar();
        return true;
      }
      const miEpoca = epoca;
      enVuelo = true;
      emitir({ tipo: 'accion', comando: comando.nombre, codigo: comando.codigo, duracion_ms: comando.duracion_ms, simulado: false, motivo: 'confirmado' });
      const r = await adaptador.enviar({ codigo: comando.codigo, duracion_ms: comando.duracion_ms });
      if (miEpoca !== epoca) { emitir({ tipo: 'respuesta', comando: comando.nombre, ...r, tardia: true }); return false; }
      enVuelo = false;
      emitir({ tipo: 'respuesta', comando: comando.nombre, ...r, tardia: false });
      if (!r.ok) {
        desarmar(`REST: ${r.status ? `HTTP ${r.status}` : 'sin red'} ${r.error || ''}`.trim(), { error: true });
        if (r.status) enviarDetener('STOP tras fallo REST');   // la API responde: se intenta detener
        return false;
      }
      terminar();
      return true;
    },

    /** Descarta la propuesta sin enviar nada. */
    cancelar(motivo = 'propuesta cancelada') {
      if (estado === ESTADOS.PROPUESTA) { descartarPropuesta(motivo); cambiar(reposo(), motivo); }
    },

    /** STOP directo, sin IA. Ignora respuestas tardías y no reanuda nada. */
    detener(motivo = 'DETENER', { enviar = true } = {}) {
      ticket += 1; epoca += 1; enVuelo = false;
      limpiarMovimiento();
      descartarPropuesta(motivo);
      if ([ESTADOS.PROPUESTA, ESTADOS.CONFIRMADO, ESTADOS.INTERPRETANDO, ESTADOS.GRABANDO].includes(estado)) cambiar(reposo(), motivo);
      if (!enviar) return;
      if (adaptador && detenerCodigo() !== undefined) enviarDetener(motivo);
      else emitir({ tipo: 'accion', comando: 'DETENER', codigo: null, duracion_ms: 500, simulado: true, motivo: `${motivo} (sin sesión: simulado)`, directo: true });
    },

    /** Fallo de comunicación (WSS caído, API caída, sin red). Desarma; STOP solo si REST sigue accesible. */
    fallo(motivo, { restAccesible = false } = {}) {
      const estabaAws = modo === MODOS.AWS;
      desarmar(motivo, { error: estabaAws });
      if (estabaAws && restAccesible) enviarDetener(`STOP: ${motivo}`);
    },

    /** Página oculta o cambio de pestaña: cancela todo y desarma (sin marcar error). */
    ocultar(restAccesible) {
      const estabaAws = modo === MODOS.AWS;
      desarmar('página oculta');
      if (estabaAws && restAccesible) enviarDetener('STOP: página oculta');
    },

    /** Caducidad de la propuesta. Llamar periódicamente. */
    revisar() {
      if (estado === ESTADOS.PROPUESTA && propuesta && ahora() > propuesta.expira) {
        descartarPropuesta('caducó sin confirmar');
        cambiar(reposo(), 'la propuesta caducó sin confirmar');
      }
    },
  };
  return api;
}
