/**
 * Configuración pública del control por voz (práctica 5.3).
 * NO contiene secretos: las claves de Gemini/Groq viven solo en el .env del servidor EC2;
 * la contraseña se escribe en el formulario y el token solo vive en sessionStorage.
 *
 * Contratos reales de la API (https://carrito-ximena.duckdns.org/docs), sin cambios en las 21 APIs:
 *   POST /auth/login                       form username/password → { access_token, rol, expira_en_segundos }
 *   POST /invitados/sesiones               { id_vehiculo } → { access_token, id_vehiculo, expira_en_segundos, duracion_max_ms }
 *   GET  /vehiculos/{id}/comandos          (Bearer) → [{ id_comando, nombre, codigo, descripcion, activo }]
 *   POST /vehiculos/{id}/movimientos       (Bearer) { codigo, duracion_ms, origen } → { id_evento, comando, codigo, timestamp, clientes_notificados }
 *   GET  /health · GET /health/db          → disponibilidad de la API y de Amazon RDS
 *   WSS  /ws/vehiculos/{id}?token=<JWT>    → estado_inicial, movimiento (mismo id_evento), error, acceso_revocado, sesion_invitado, pong
 *
 * Servicio auxiliar NUEVO (no pertenece a las 21 APIs), en el mismo dominio bajo /ia:
 *   GET  /ia/voice/health                  → proveedores configurados (sin claves)
 *   POST /ia/voice/interpret               (Bearer, multipart) proveedor, id_vehiculo, audio | texto → PROPUESTA validada
 */
export const CONFIG = Object.freeze({
  API_BASE_URL: 'https://carrito-ximena.duckdns.org',
  WS_BASE_URL: 'wss://carrito-ximena.duckdns.org',
  IA_BASE_URL: 'https://carrito-ximena.duckdns.org/ia',
  VEHICULO_ID: 1,                // UNI-0001, unidad de exhibición: el vehículo físico NO se conecta en esta práctica
  ORIGEN: 'VOZ',                 // así aparecen estos comandos en MONITOREO, en el historial y en el evento WSS
  DESARROLLADORA: 'Ximena Nava Escamilla',

  TIEMPO_ESPERA_MS: 8000,        // timeout de cada solicitud REST a la API
  IA_TIEMPO_ESPERA_MS: 25000,    // timeout de la interpretación (conversión + proveedor)
  SALUD_CADA_MS: 15000,
  WS_PING_MS: 20000,
  WS_REINTENTOS_MAX: 6,
  WS_ESPERA_MIN_MS: 1000,
  WS_ESPERA_MAX_MS: 15000,
  LINEAS_CONSOLA: 80,
});

export const AUDIO = Object.freeze({
  MAX_MS: 8000,                  // la grabación se detiene sola a los 8 s
  MAX_BYTES: 2 * 1024 * 1024,    // 2 MB
  MIN_MS: 400,                   // menos que esto se considera audio incompleto
  BITS_POR_SEGUNDO: 48000,       // ~48 kbps: 8 s ≈ 48 KB
  // Orden de preferencia; se usa el primero que el navegador soporte (MediaRecorder.isTypeSupported)
  MIMES: ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus', 'audio/ogg'],
});

/** Escucha manos libres: detección de voz (VAD) en el navegador, sin botón de finalizar. */
export const ESCUCHA = Object.freeze({
  PALABRA_CLAVE: 'carrito',      // cada orden empieza con «Carrito, …»; DETENER no la necesita
  INTERVALO_MS: 50,              // frecuencia del análisis de nivel
  UMBRAL_MIN: 0.02,              // nivel RMS mínimo para considerar voz (0–1)
  FACTOR_RUIDO: 3,               // voz = nivel > ruido de fondo × factor
  INICIO_VOZ_MS: 120,            // voz sostenida para empezar una frase
  FIN_SILENCIO_MS: 900,          // silencio que cierra la frase
  VOZ_MIN_MS: 350,               // frases más cortas se descartan (golpes, clics)
  CICLO_MS: 4000,                // sin voz, el grabador se reinicia: así cada frase cabe en 8 s
});

export const CONTROL = Object.freeze({
  DURACION_MIN_MS: 500,          // duración simulada acotada (contrato de la práctica)
  DURACION_MAX_MS: 1000,
  PROPUESTA_VIGENTE_MS: 20000,   // una propuesta sin confirmar caduca
  EXCLUIDOS: Object.freeze(['DEMO_CONTROL']),   // no se controla por voz
});

export const PROVEEDORES = Object.freeze([
  { id: 'gemini', nombre: 'Google Gemini', detalle: 'audio directo al modelo multimodal' },
  { id: 'groq', nombre: 'Groq', detalle: 'Whisper transcribe + modelo de chat interpreta' },
]);

/** Frases de ejemplo por comando real (las mismas que recibe la IA como guía). */
export const FRASES = Object.freeze({
  AVANZAR: ['avanza', 've hacia adelante', 'avanza un poco'],
  RETROCEDER: ['retrocede', 'echa reversa', 've hacia atrás'],
  GIRAR_IZQUIERDA: ['gira a la izquierda', 'voltea a la izquierda'],
  GIRAR_DERECHA: ['gira a la derecha', 'dobla a la derecha'],
  SUBIR_BRAZO: ['sube el brazo', 'levanta la pala'],
  BAJAR_BRAZO: ['baja el brazo', 'baja la pala'],
  MOVER_IZQUIERDA: ['mueve la cabina a la izquierda'],
  MOVER_DERECHA: ['mueve la cabina a la derecha'],
  DETENER: ['detente', 'alto', 'frena'],
  LUCES: ['enciende las luces', 'apaga las luces'],
  BOCINA: ['toca la bocina', 'pita'],
  VELOCIDAD: ['cambia la velocidad', 'acelera'],
});
