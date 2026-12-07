/**
 * Captura de audio reutilizable (sin DOM): getUserMedia + MediaRecorder.
 * - Se inicia SOLO desde un gesto del usuario (clic en Grabar).
 * - MIME compatible comprobado con MediaRecorder.isTypeSupported.
 * - Se detiene sola a los 8 s; corta antes si supera 2 MB; libera las pistas del micrófono siempre.
 * - Entrega la onda (dominio del tiempo) para dibujarla, sin conocer la interfaz.
 * No guarda el audio: el Blob se entrega a quien lo pidió y se descarta.
 */
import { AUDIO, ESCUCHA } from './config.js';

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


/**
 * Escucha manos libres: el micrófono queda abierto y cada frase se detecta sola por su energía (VAD),
 * sin botón de «Finalizar». Se graba en ciclos cortos para conservar el inicio de la frase
 * (la «C» de «Carrito») y para que ninguna grabación pase de 8 s.
 *
 * @param {{ alNivel?, alFrase?: (r) => void, alEstado?: (estado: 'esperando'|'hablando', info) => void, alError?, entorno? }} op
 * alFrase recibe { blob, mime, duracionMs, bytes, vozMs, motivo: 'silencio'|'limite_tiempo'|'limite_tamano' }.
 */
export function crearEscucha({ alNivel = () => {}, alFrase = () => {}, alEstado = () => {}, alError = () => {}, entorno = globalThis, p = ESCUCHA } = {}) {
  let flujo = null;
  let contexto = null;
  let analizador = null;
  let reloj = null;
  let mime = '';
  let actual = null;           // { grabador, partes, bytes, inicio }
  let fase = 'apagada';        // apagada | esperando | hablando
  let ruido = p.UMBRAL_MIN / p.FACTOR_RUIDO;
  let candidato = 0;           // desde cuándo hay voz (antes de confirmar el inicio)
  let inicioVoz = 0;
  let ultimaVoz = 0;
  const ahora = () => entorno.performance.now();

  function nuevoGrabador() {
    const grabador = new entorno.MediaRecorder(flujo, { ...(mime ? { mimeType: mime } : {}), audioBitsPerSecond: AUDIO.BITS_POR_SEGUNDO });
    const seg = { grabador, partes: [], bytes: 0, inicio: ahora(), entregar: false, motivo: 'silencio', vozMs: 0 };
    grabador.addEventListener('dataavailable', (e) => {
      if (!e.data?.size) return;
      seg.partes.push(e.data);
      seg.bytes += e.data.size;
      if (seg === actual && fase === 'hablando' && seg.bytes > AUDIO.MAX_BYTES * 0.9) cerrarFrase('limite_tamano');
    });
    grabador.addEventListener('stop', () => {
      if (!seg.entregar) return;                                   // ciclo sin voz: se descarta
      const blob = new Blob(seg.partes, { type: grabador.mimeType || mime || 'audio/webm' });
      seg.partes = [];
      if (blob.size && blob.size <= AUDIO.MAX_BYTES) {
        alFrase({ blob, mime: blob.type, duracionMs: Math.min(AUDIO.MAX_MS, Math.round(seg.fin - seg.inicio)), bytes: blob.size, vozMs: seg.vozMs, motivo: seg.motivo });
      }
    });
    grabador.start(250);
    actual = seg;
  }

  function reciclar() {                     // sin voz: descarta el ciclo y empieza otro
    const viejo = actual;
    nuevoGrabador();
    try { viejo?.grabador.stop(); } catch { /* ya detenido */ }
  }

  function cerrarFrase(motivo) {
    const seg = actual;
    const vozMs = ultimaVoz - inicioVoz;
    const entregar = vozMs >= p.VOZ_MIN_MS;
    fase = 'esperando';
    candidato = 0;
    alEstado('esperando', { motivo, entregar });
    if (!seg) return;
    seg.fin = ahora();
    seg.motivo = motivo;
    seg.vozMs = Math.round(vozMs);
    seg.entregar = entregar;
    nuevoGrabador();
    try { seg.grabador.stop(); } catch { /* ya detenido */ }
  }

  function analizar() {
    if (!analizador || fase === 'apagada') return;
    const onda = new Uint8Array(analizador.fftSize);
    analizador.getByteTimeDomainData(onda);
    let suma = 0;
    for (const v of onda) { const x = (v - 128) / 128; suma += x * x; }
    const nivel = Math.sqrt(suma / onda.length);
    const t = ahora();
    const umbral = Math.max(p.UMBRAL_MIN, ruido * p.FACTOR_RUIDO);
    const voz = nivel > (fase === 'hablando' ? umbral * 0.6 : umbral);   // histéresis
    alNivel(onda, nivel, umbral, fase);

    if (fase === 'esperando') {
      if (!voz) {
        candidato = 0;
        ruido = ruido * 0.95 + nivel * 0.05;                    // ruido de fondo (solo sin voz)
        if (t - actual.inicio > p.CICLO_MS) reciclar();
        return;
      }
      if (!candidato) candidato = t;
      if (t - candidato >= p.INICIO_VOZ_MS) {
        fase = 'hablando';
        inicioVoz = candidato;
        ultimaVoz = t;
        alEstado('hablando', {});
      }
      return;
    }
    // hablando
    if (voz) ultimaVoz = t;
    if (t - actual.inicio >= AUDIO.MAX_MS - 150) cerrarFrase('limite_tiempo');
    else if (t - ultimaVoz >= p.FIN_SILENCIO_MS) cerrarFrase('silencio');
  }

  function liberar() {
    entorno.clearInterval(reloj); reloj = null;
    const seg = actual; actual = null;
    if (seg) { seg.entregar = false; try { seg.grabador.stop(); } catch { /* */ } }
    flujo?.getTracks().forEach((pista) => pista.stop());
    flujo = null;
    try { contexto?.close(); } catch { /* */ }
    contexto = null; analizador = null;
  }

  return {
    get activa() { return fase !== 'apagada'; },
    get fase() { return fase; },

    /** Abre el micrófono (requiere un gesto del usuario la primera vez). */
    async iniciar() {
      if (fase !== 'apagada') return { mime };
      const d = disponibilidad(entorno);
      if (!d.seguro) throw new ErrorAudio('inseguro', 'El micrófono requiere HTTPS (o localhost).');
      if (!d.api || !d.grabador) throw new ErrorAudio('sin_soporte', 'Este navegador no permite grabar audio.');
      try {
        flujo = await entorno.navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
      } catch (e) { liberar(); throw traducirError(e); }
      mime = elegirMime((m) => entorno.MediaRecorder.isTypeSupported(m));
      const Ctx = entorno.AudioContext || entorno.webkitAudioContext;
      if (!Ctx) { liberar(); throw new ErrorAudio('sin_soporte', 'Este navegador no permite analizar el audio.'); }
      contexto = new Ctx();
      try { await contexto.resume(); } catch { /* */ }
      analizador = contexto.createAnalyser();
      analizador.fftSize = 1024;
      contexto.createMediaStreamSource(flujo).connect(analizador);
      try { nuevoGrabador(); } catch { liberar(); throw new ErrorAudio('sin_soporte', 'MediaRecorder no admite el formato de audio.'); }
      fase = 'esperando';
      candidato = 0;
      reloj = entorno.setInterval(analizar, p.INTERVALO_MS);
      alEstado('esperando', { motivo: 'inicio' });
      return { mime: actual.grabador.mimeType || mime };
    },

    /** Cierra el micrófono y descarta lo que se estuviera grabando. */
    detener() {
      if (fase === 'apagada') return;
      fase = 'apagada';
      liberar();
      alEstado('apagada', {});
    },
  };
}
