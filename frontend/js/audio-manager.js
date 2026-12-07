/**
 * Captura de audio reutilizable (sin DOM): getUserMedia + MediaRecorder.
 * - Se inicia SOLO desde un gesto del usuario (clic en Grabar).
 * - MIME compatible comprobado con MediaRecorder.isTypeSupported.
 * - Se detiene sola a los 8 s; corta antes si supera 2 MB; libera las pistas del micrófono siempre.
 * - Entrega la onda (dominio del tiempo) para dibujarla, sin conocer la interfaz.
 * No guarda el audio: el Blob se entrega a quien lo pidió y se descarta.
 */
import { AUDIO } from './config.js';

export class ErrorAudio extends Error {
  constructor(codigo, mensaje) {
    super(mensaje);
    this.name = 'ErrorAudio';
    this.codigo = codigo;   // inseguro | sin_soporte | denegado | sin_microfono | ocupado | vacio | grande | corto
  }
}

/** Primer MIME soportado de la lista (o '' para que el navegador elija). */
export function elegirMime(esSoportado, lista = AUDIO.MIMES) {
  for (const m of lista) {
    try { if (esSoportado(m)) return m; } catch { /* navegador sin isTypeSupported */ }
  }
  return '';
}

export function disponibilidad(entorno = globalThis) {
  const seguro = Boolean(entorno.isSecureContext);
  const api = Boolean(entorno.navigator?.mediaDevices?.getUserMedia);
  const grabador = typeof entorno.MediaRecorder === 'function';
  return { seguro, api, grabador, listo: seguro && api && grabador };
}

function traducirError(e) {
  switch (e?.name) {
    case 'NotAllowedError': case 'SecurityError': return new ErrorAudio('denegado', 'Permiso de micrófono denegado. Actívalo en el candado de la barra de direcciones.');
    case 'NotFoundError': case 'OverconstrainedError': return new ErrorAudio('sin_microfono', 'No se encontró un micrófono.');
    case 'NotReadableError': case 'AbortError': return new ErrorAudio('ocupado', 'El micrófono está en uso por otra aplicación.');
    default: return new ErrorAudio('sin_soporte', `No se pudo abrir el micrófono (${e?.name || 'error'}).`);
  }
}

/**
 * @param {{ alNivel?: (onda: Uint8Array, nivel: number) => void, alTerminar?: (r) => void, alError?: (e) => void, entorno?: object }} op
 * alTerminar recibe { blob, mime, duracionMs, bytes, motivo: 'usuario'|'limite_tiempo'|'limite_tamano' }.
 */
export function crearGestorAudio({ alNivel = () => {}, alTerminar = () => {}, alError = () => {}, entorno = globalThis } = {}) {
  let grabador = null;
  let flujo = null;
  let contexto = null;
  let analizador = null;
  let cuadro = 0;
  let reloj = null;
  let partes = [];
  let bytes = 0;
  let inicio = 0;
  let cancelado = false;
  let motivoFin = 'usuario';

  function liberar() {
    clearTimeout(reloj); reloj = null;
    if (cuadro) entorno.cancelAnimationFrame?.(cuadro);
    cuadro = 0;
    flujo?.getTracks().forEach((p) => p.stop());       // apaga el indicador de micrófono del sistema
    flujo = null;
    try { contexto?.close(); } catch { /* ya cerrado */ }
    contexto = null; analizador = null;
  }

  function dibujar() {
    if (!analizador) return;
    const onda = new Uint8Array(analizador.fftSize);
    analizador.getByteTimeDomainData(onda);
    let suma = 0;
    for (const v of onda) { const x = (v - 128) / 128; suma += x * x; }
    alNivel(onda, Math.sqrt(suma / onda.length));
    cuadro = entorno.requestAnimationFrame?.(dibujar) || 0;
  }

  return {
    get grabando() { return grabador?.state === 'recording'; },
    get transcurridoMs() { return grabador ? Math.round(entorno.performance.now() - inicio) : 0; },

    async iniciar() {
      if (grabador) throw new ErrorAudio('ocupado', 'Ya hay una grabación en curso.');
      const d = disponibilidad(entorno);
      if (!d.seguro) throw new ErrorAudio('inseguro', 'El micrófono requiere HTTPS (o localhost).');
      if (!d.api || !d.grabador) throw new ErrorAudio('sin_soporte', 'Este navegador no permite grabar audio.');
      try {
        flujo = await entorno.navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
      } catch (e) { liberar(); throw traducirError(e); }

      const mime = elegirMime((m) => entorno.MediaRecorder.isTypeSupported(m));
      try {
        grabador = new entorno.MediaRecorder(flujo, { ...(mime ? { mimeType: mime } : {}), audioBitsPerSecond: AUDIO.BITS_POR_SEGUNDO });
      } catch { liberar(); throw new ErrorAudio('sin_soporte', 'MediaRecorder no admite el formato de audio.'); }

      partes = []; bytes = 0; cancelado = false; motivoFin = 'usuario';
      grabador.addEventListener('dataavailable', (e) => {
        if (!e.data?.size) return;
        partes.push(e.data);
        bytes += e.data.size;
        if (bytes > AUDIO.MAX_BYTES * 0.95 && grabador?.state === 'recording') { motivoFin = 'limite_tamano'; grabador.stop(); }
      });
      grabador.addEventListener('stop', () => {
        const duracionMs = Math.round(entorno.performance.now() - inicio);
        const tipo = grabador?.mimeType || mime || 'audio/webm';
        const fin = motivoFin;
        grabador = null;
        liberar();
        if (cancelado) { partes = []; return; }
        const blob = new Blob(partes, { type: tipo });
        partes = [];
        if (!blob.size) { alError(new ErrorAudio('vacio', 'La grabación quedó vacía.')); return; }
        if (blob.size > AUDIO.MAX_BYTES) { alError(new ErrorAudio('grande', 'La grabación supera 2 MB.')); return; }
        if (duracionMs < AUDIO.MIN_MS) { alError(new ErrorAudio('corto', 'Grabación demasiado corta (audio incompleto).')); return; }
        alTerminar({ blob, mime: tipo, duracionMs: Math.min(duracionMs, AUDIO.MAX_MS), bytes: blob.size, motivo: fin });
      });

      // Onda de audio (solo visual)
      try {
        const Ctx = entorno.AudioContext || entorno.webkitAudioContext;
        if (Ctx) {
          contexto = new Ctx();
          analizador = contexto.createAnalyser();
          analizador.fftSize = 1024;
          contexto.createMediaStreamSource(flujo).connect(analizador);
        }
      } catch { analizador = null; }

      inicio = entorno.performance.now();
      grabador.start(250);                                   // fragmentos cada 250 ms para vigilar el tamaño
      reloj = setTimeout(() => { if (grabador?.state === 'recording') { motivoFin = 'limite_tiempo'; grabador.stop(); } }, AUDIO.MAX_MS);
      dibujar();
      return { mime: grabador.mimeType || mime };
    },

    /** Termina y entrega el audio por alTerminar. */
    finalizar() {
      if (grabador?.state === 'recording') { motivoFin = 'usuario'; grabador.stop(); return true; }
      return false;
    },

    /** Descarta la grabación y libera el micrófono. */
    cancelar() {
      cancelado = true;
      if (grabador?.state === 'recording') grabador.stop(); else { grabador = null; liberar(); }
    },
  };
}
