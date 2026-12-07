/**
 * Orquestación del control por voz: une captura de audio, servicio de IA, validación/arbitraje,
 * REST, WSS e interfaz. Cada módulo es reemplazable (el controlador recibe un adaptador de envío).
 */
import { CONFIG, PROVEEDORES, ESCUCHA } from './config.js';
import { crearClienteApi } from './api-client.js';
import { crearClienteWs } from './ws-client.js';
import { crearClienteIA } from './ai-client.js';
import { crearEscucha, disponibilidad as audioDisponible } from './audio-manager.js';
import { crearControlador, ESTADOS, MODOS } from './command-controller.js';
import * as ui from './ui.js';

const $ = (id) => document.getElementById(id);
const CLAVE_SESION = 'v53_sesion';
const CLAVE_PROVEEDOR = 'v53_proveedor';

const S = {
  sesion: null,
  catalogo: null,
  apiOk: false,
  iaProveedores: PROVEEDORES.map((p) => ({ ...p, configurado: null })),
  ultimoHttp: null,          // { id_evento, codigo, tAccion }
  eventosRecientes: [],      // eventos «movimiento» recientes: el WSS puede llegar ANTES que la respuesta HTTP
  tAccion: 0,
  escuchando: false,        // micrófono abierto (manos libres)
  cola: null,               // frase que llegó mientras se interpretaba otra (se conserva la última)
  tFrase: 0,
};

// ------------------------------------------------------------------ módulos
const api = crearClienteApi({
  token: () => S.sesion?.token,
  alNoAutorizado: () => cerrarSesion('La sesión venció o fue invalidada. Vuelve a iniciar sesión.', { remoto: false }),
});
const ia = crearClienteIA({ token: () => S.sesion?.token });
const ws = crearClienteWs({ alEvento: eventoWs, alEstado: estadoWs });
const controlador = crearControlador({
  adaptador: {
    // Adaptador de comandos: reutiliza el cliente REST (misma interfaz que puede usar CONTROL).
    enviar: (orden) => (S.sesion ? api.adaptadorComandos(S.sesion.idVehiculo).enviar(orden)
      : Promise.resolve({ ok: false, status: 0, error: 'sin sesión' })),
  },
  alEvento: eventoControl,
});
const escucha = crearEscucha({
  alNivel: (onda, nivel, umbral) => ui.onda(onda, nivel, umbral),
  alEstado: (fase, info) => {
    if (fase === 'hablando') {
      S.tFrase = performance.now();
      if (controlador.iniciarGrabacion()) ui.estadoGrabacion('Te escucho…');
      else ui.estadoGrabacion('Te escucho… (se interpretará al terminar la anterior)');
    } else if (fase === 'esperando') {
      S.tFrase = 0;
      ui.tiempo(0);
      if (info.motivo === 'inicio') ui.estadoGrabacion(`Escuchando: di «${capital(ESCUCHA.PALABRA_CLAVE)}» y la orden`);
      else if (controlador.estado === ESTADOS.GRABANDO && info.entregar === false) {
        controlador.cancelarGrabacion('sonido corto ignorado');
        ui.estadoGrabacion(`Escuchando: di «${capital(ESCUCHA.PALABRA_CLAVE)}» y la orden`);
      }
    }
    actualizarControles();
  },
  alFrase: (r) => {
    ui.log(`Frase detectada: ${(r.duracionMs / 1000).toFixed(1)} s (voz ${(r.vozMs / 1000).toFixed(1)} s) · ${(r.bytes / 1024).toFixed(1)} KB · ${r.mime}${r.motivo === 'limite_tiempo' ? ' · cortada a los 8 s' : ''}`);
    if (controlador.estado === ESTADOS.INTERPRETANDO) { S.cola = r; return; }
    interpretar({ audio: r });
  },
});
const capital = (t) => t.charAt(0).toUpperCase() + t.slice(1);

const proveedorElegido = () => $('sel-proveedor').value;
const restAccesible = () => S.apiOk && navigator.onLine && Boolean(S.sesion);
const iaLista = () => S.iaProveedores.some((p) => p.configurado);

// ------------------------------------------------------------------ eventos del controlador
function eventoControl(ev) {
  switch (ev.tipo) {
    case 'estado':
      ui.estadoControl(ev.estado, ev.modo, ev.motivo);
      if (ev.anterior !== ev.estado) ui.log(`Estado: ${ev.anterior} → ${ev.estado}${ev.motivo ? ` (${ev.motivo})` : ''}`, ev.estado === ESTADOS.ERROR ? 'error' : '');
      $('sw-envio').checked = controlador.modo === MODOS.AWS;
      $('btn-rearmar').hidden = ev.estado !== ESTADOS.ERROR;
      if (ev.estado === ESTADOS.ERROR) { pausarEscucha('error: se desarmó'); $('btn-rearmar').focus(); }
      break;
    case 'propuesta': {
      const c = ev.propuesta.comando;
      ui.cadena('propuesta', `${c.nombre} · código ${c.codigo} · ${c.duracion_ms} ms · espera confirmación`, 'ok');
      ui.log(`Propuesta: ${c.nombre} (código ${c.codigo}, ${c.duracion_ms} ms). Confírmala para ${controlador.modo === MODOS.AWS ? 'enviarla' : 'simularla'}.`, 'ia');
      $('btn-confirmar').focus();
      break;
    }
    case 'rechazo':
      ui.propuesta(ev.datos, { valido: false, motivo: ev.motivo });
      ui.cadena('propuesta', `Rechazada · ${ev.motivo}`, 'mal');
      ui.log(`Propuesta rechazada: ${ev.motivo}`, 'aviso');
      break;
    case 'propuesta_descartada':
      ui.caducidad(0);
      ui.propuesta(null);
      ui.cadena('propuesta', `Descartada (${ev.motivo})`);
      ui.log(`Propuesta descartada (${ev.motivo}).`, 'aviso');
      break;
    case 'accion': {
      const texto = `${ev.comando} · código ${ev.codigo ?? '—'} · ${ev.duracion_ms} ms`;
      if (ev.simulado) {
        ui.cadena('http', `SIMULADO (modo local): ${texto} · no se envió`, '');
        ui.log(`LOCAL ${texto} (${ev.motivo})`, 'local');
      } else {
        S.tAccion = performance.now();
        S.ultimoHttp = null;
        ui.cadena('http', `POST /vehiculos/${S.sesion?.idVehiculo}/movimientos · ${texto} · origen ${CONFIG.ORIGEN}…`);
        ui.cadena('wss', 'Esperando evento…');
        ui.cadena('correlacion', '—');
        ui.latencia('http', NaN); ui.latencia('wss', NaN);
        ui.log(`POST ${texto} (${ev.motivo})${ev.directo ? ' · DETENER directo, sin IA' : ''}`);
      }
      break;
    }
    case 'respuesta':
      if (ev.tardia) { ui.log(`Respuesta tardía de ${ev.comando} ignorada (llegó después de DETENER)`, 'aviso'); break; }
      if (ev.ok) {
        S.ultimoHttp = { id_evento: ev.datos?.id_evento, codigo: ev.datos?.codigo, tAccion: S.tAccion };
        ui.latencia('http', ev.ms);
        { const previo = S.eventosRecientes.find((x) => x.ev.id_evento && x.ev.id_evento === S.ultimoHttp.id_evento); if (previo) correlacionar(previo.ev, previo.t); }
        ui.cadena('http', `HTTP ${ev.status} aceptado · ${ev.comando} · id_evento ${String(ev.datos?.id_evento || '').slice(0, 8)} · ${ev.datos?.clientes_notificados ?? '?'} suscriptores`, 'ok');
        ui.log(`HTTP ${ev.status} aceptado: ${ev.comando} (id_evento ${String(ev.datos?.id_evento || '').slice(0, 8)}, ${ev.ms} ms)`, 'ok');
      } else {
        ui.cadena('http', `${ev.status ? `HTTP ${ev.status}` : 'Sin red'} · ${ev.error || 'rechazado'}`, 'mal');
        ui.log(`${ev.comando} no aceptado: ${ev.status ? `HTTP ${ev.status}` : 'sin red'} ${ev.error || ''}`, 'error');
      }
      break;
    case 'error': ui.log(ev.mensaje, 'error'); break;
    case 'ignorado': break;
    case 'aviso': ui.log(ev.mensaje, 'aviso'); break;
    default: break;
  }
  actualizarControles();
}

// ------------------------------------------------------------------ escucha manos libres
async function alternarEscucha() {
  if (S.escuchando) { pausarEscucha('escucha pausada por el usuario'); return; }
  if (!S.sesion) { ui.log('Inicia sesión: la IA y la API exigen el token de tu cuenta.', 'aviso'); $('btn-sesion').focus(); return; }
  if (!iaLista()) { ui.log('No hay proveedor de IA configurado en el servidor.', 'error'); return; }
  if (controlador.estado === ESTADOS.ERROR) { ui.log('Primero pulsa «Rearmar».', 'aviso'); return; }
  ui.avisoMicrofono('');
  try {
    const r = await escucha.iniciar();
    S.escuchando = true;
    ui.log(`Escucha manos libres activa (${r.mime || 'formato del navegador'}). Di «${capital(ESCUCHA.PALABRA_CLAVE)}, …»; para confirmar: «${capital(ESCUCHA.PALABRA_CLAVE)}, confirma».`, 'ok');
  } catch (e) {
    ui.estadoGrabacion('Micrófono no disponible');
    ui.avisoMicrofono(`${e.message} Puedes usar la entrada de texto de prueba.`);
    ui.log(e.message, 'error');
    if (['denegado', 'sin_microfono', 'sin_soporte', 'inseguro'].includes(e.codigo)) $('caja-texto').open = true;
  }
  marcarEscucha();
  actualizarControles();
}

function pausarEscucha(motivo) {
  if (!S.escuchando) return;
  escucha.detener();
  S.escuchando = false;
  S.cola = null;
  controlador.cancelarGrabacion(motivo);
  ui.onda(null);
  ui.tiempo(0);
  ui.estadoGrabacion('Escucha en pausa');
  ui.log(`Micrófono cerrado (${motivo}).`, 'aviso');
  marcarEscucha();
  actualizarControles();
}

function marcarEscucha() {
  const b = $('btn-escucha');
  b.dataset.grabando = String(S.escuchando);
  b.querySelector('i').className = S.escuchando ? 'bi bi-mic-fill' : 'bi bi-mic';
  b.querySelector('span').textContent = S.escuchando ? 'Pausar escucha' : 'Activar escucha';
  b.setAttribute('aria-pressed', String(S.escuchando));
}

function cancelarInterpretacionActual() {
  S.cola = null;
  if (controlador.estado === ESTADOS.INTERPRETANDO) {
    ia.cancelar();
    controlador.cancelarInterpretacion('interpretación cancelada por el usuario');
  } else if (controlador.estado === ESTADOS.GRABANDO) {
    controlador.cancelarGrabacion('frase descartada por el usuario');
  }
  actualizarControles();
}

// ------------------------------------------------------------------ interpretación
async function interpretar({ audio: grabacion = null, texto = '' }) {
  const ticket = controlador.iniciarInterpretacion();
  if (ticket === null) { ui.log('Frase descartada: hay una acción en curso.', 'aviso'); return; }
  const proveedor = proveedorElegido();
  ui.estadoGrabacion(`Interpretando con ${proveedor}…`);
  ui.cadena('transcripcion', grabacion ? 'Enviando audio al servicio de IA…' : `Texto de prueba: «${texto}»`);
  ui.log(`→ IA (${proveedor}): ${grabacion ? `audio ${(grabacion.bytes / 1024).toFixed(1)} KB` : `texto de PRUEBA «${texto}»`}`, 'ia');
  actualizarControles();
  try {
    const r = await ia.interpretar({ proveedor, idVehiculo: S.sesion.idVehiculo, audio: grabacion, texto, palabraClave: ESCUCHA.PALABRA_CLAVE });
    ui.latencia('ia', r.latencia_total_ms);
    if (r.intencion === 'IGNORADO') {
      ui.log(`Ignorado: ${r.transcripcion ? `«${r.transcripcion}»` : '(sin voz)'} · ${r.motivo || ''}`, '');
      ui.estadoGrabacion(`Escuchando: di «${capital(ESCUCHA.PALABRA_CLAVE)}» y la orden`);
      controlador.recibirPropuesta(r, ticket);
      return;
    }
    ui.cadena('transcripcion', r.transcripcion ? `«${r.transcripcion}» (${r.entrada}, ${r.proveedor})` : '(sin voz reconocida)', r.transcripcion ? 'ok' : 'mal');
    const resultado = r.intencion === 'CONFIRMAR' ? 'confirmar' : r.intencion === 'CANCELAR' ? 'cancelar' : r.valido ? r.codigo : 'rechazo';
    ui.log(`← IA ${r.proveedor} · ${r.modelo} · ${r.latencia_total_ms} ms (servidor ${r.latencia_ms} ms) · «${r.transcripcion}» → ${resultado}`, 'ia');
    ui.estadoGrabacion(S.escuchando ? `Escuchando: di «${capital(ESCUCHA.PALABRA_CLAVE)}» y la orden` : 'Interpretación recibida');
    const v = controlador.recibirPropuesta(r, ticket);
    if (v?.ok && !v.intencion) ui.propuesta(r, { valido: true });
  } catch (e) {
    if (e.codigo === 'CANCELADO') return;
    ui.estadoGrabacion('Error de IA');
    ui.cadena('propuesta', `${e.codigo}: ${e.message}`, 'mal');
    ui.log(`IA ${e.codigo}: ${e.message}`, 'error');
    if (e.codigo === 'CUOTA_AGOTADA') ui.indicador('ia', 'cuota', proveedor);
    controlador.falloIA(e, ticket, { restAccesible: restAccesible() });
    if (e.codigo === 'SESION_INVALIDA' || e.codigo === 'SIN_SESION') cerrarSesion('La sesión no es válida para el servicio de IA. Vuelve a iniciar sesión.', { remoto: false });
  } finally {
    actualizarControles();
    if (S.cola && S.escuchando && controlador.puedeGrabar()) {
      const siguiente = S.cola;
      S.cola = null;
      interpretar({ audio: siguiente });
    }
  }
}

// ------------------------------------------------------------------ WSS
function eventoWs(ev) {
  const partes = [ev.tipo, ev.comando, ev.codigo !== undefined ? `código ${ev.codigo}` : '', ev.origen ? `origen ${ev.origen}` : '',
    ev.timestamp ? new Date(ev.timestamp).toLocaleTimeString('es-MX', { hour12: false }) : ''].filter(Boolean);
  ui.log(`WSS ← ${partes.join(' · ')}${ev.id_evento ? ` (evento ${String(ev.id_evento).slice(0, 8)})` : ''}`, 'wss');
  if (ev.tipo === 'movimiento') {
    ui.cadena('wss', partes.join(' · '), 'ok');
    const t = performance.now();
    S.eventosRecientes = [...S.eventosRecientes.slice(-19), { ev, t }];
    if (S.ultimoHttp) correlacionar(ev, t);
  }
  if (ev.tipo === 'acceso_revocado' || (ev.tipo === 'sesion_invitado' && ev.estado === 'finalizada')) {
    cerrarSesion(ev.tipo === 'acceso_revocado' ? 'El servidor revocó el acceso a la unidad.' : `La prueba de Invitado terminó (${ev.motivo || 'fin'}).`, { remoto: false });
  }
}

/** Compara la respuesta HTTP aceptada con el evento WSS (mismo id_evento, vehículo, código). */
function correlacionar(ev, tLlegada) {
  const mismo = ev.id_evento && ev.id_evento === S.ultimoHttp?.id_evento;
  if (mismo) ui.latencia('wss', tLlegada - S.ultimoHttp.tAccion);
  const codigoIgual = Number(ev.codigo) === Number(S.ultimoHttp?.codigo);
  ui.cadena('correlacion', mismo
    ? `✓ Mismo id_evento (${String(ev.id_evento).slice(0, 8)}), vehículo ${ev.id_vehiculo}, comando ${ev.comando}, código ${ev.codigo}${codigoIgual ? '' : ' (¡código distinto!)'}, origen ${ev.origen}`
    : `Evento de otra solicitud (${ev.origen || '¿?'}: ${ev.comando})`, mismo ? 'ok' : '');
}

function estadoWs(estado, detalle) {
  ui.indicador('wss', estado, estado === 'en_linea' ? '' : detalle);
  if (estado === 'en_linea') ui.log('WSS conectado (sesión real del navegador)', 'wss');
  else if (estado !== 'conectando' && estado !== 'inactivo') ui.log(`WSS ${estado}${detalle ? `: ${detalle}` : ''}`, 'aviso');
  if (controlador.modo === MODOS.AWS && estado !== 'en_linea' && estado !== 'conectando') {
    controlador.fallo(`WSS ${estado}`, { restAccesible: restAccesible() });
  }
  if (estado === 'rechazado') cerrarSesion('El servidor rechazó la conexión WSS (sesión o permiso).', { remoto: false });
  actualizarControles();
}

// ------------------------------------------------------------------ salud: API, RDS e IA
async function verificarSalud() {
  try {
    const r = await api.salud();
    S.apiOk = true;
    ui.indicador('api', 'ok', `${r.ms} ms`);
  } catch (e) {
    S.apiOk = false;
    ui.indicador('api', 'mal', e.message);
    if (controlador.modo === MODOS.AWS) controlador.fallo('API no disponible', { restAccesible: false });
  }
  if (S.apiOk) {
    try {
      const r = await api.saludBD();
      ui.indicador('rds', 'ok', r.datos?.latencia_ms !== undefined ? `${r.datos.latencia_ms} ms` : '');
    } catch (e) {
      ui.indicador('rds', e.status ? 'mal' : 'sin_verificar', e.message);
    }
  } else ui.indicador('rds', 'sin_verificar');
  try {
    const r = await ia.salud();
    S.iaProveedores = PROVEEDORES.map((p) => {
      const remoto = r.proveedores.find((x) => x.id === p.id);
      return { ...p, configurado: Boolean(remoto?.configurado), modelo: remoto?.modelo || '' };
    });
    for (const x of r.proveedores) {                       // proveedores extra del servidor (p. ej. simulado en pruebas)
      if (!S.iaProveedores.some((p) => p.id === x.id) && /^[a-z]{2,20}$/.test(x.id)) S.iaProveedores.push({ id: x.id, nombre: x.nombre, configurado: Boolean(x.configurado), modelo: x.modelo || '' });
    }
    const n = S.iaProveedores.filter((p) => p.configurado).length;
    if ($('ind-ia').dataset.estado !== 'mal' || n) ui.indicador('ia', n ? 'ok' : 'sin_proveedor', n ? `${n} proveedor${n > 1 ? 'es' : ''} · ${r.ms} ms` : 'configura .env');
  } catch (e) {
    S.iaProveedores = S.iaProveedores.map((p) => ({ ...p, configurado: false }));
    ui.indicador('ia', 'mal', e.message);
  }
  const antes = proveedorElegido() || leerPreferencia();
  ui.proveedores(S.iaProveedores, antes);
  actualizarControles();
}

function leerPreferencia() { try { return localStorage.getItem(CLAVE_PROVEEDOR) || ''; } catch { return ''; } }

// ------------------------------------------------------------------ sesión
function leerSesion() {
  try {
    const s = JSON.parse(sessionStorage.getItem(CLAVE_SESION) || 'null');
    return s && typeof s.token === 'string' && Number.isInteger(s.idVehiculo) && s.expira > Date.now() ? s : null;
  } catch { return null; }
}

async function iniciarSesion(sesion) {
  S.sesion = sesion;
  try { sessionStorage.setItem(CLAVE_SESION, JSON.stringify(sesion)); } catch { /* sin almacenamiento */ }
  $('sesion-chip').hidden = false;
  $('sesion-texto').textContent = `${sesion.tipo === 'invitado' ? 'Invitado' : sesion.usuario} · unidad ${sesion.idVehiculo}`;
  $('btn-sesion').querySelector('span').textContent = sesion.tipo === 'invitado' ? 'Terminar prueba' : 'Salir';
  ui.log(`Sesión iniciada como ${sesion.tipo} (unidad ${sesion.idVehiculo})`, 'ok');
  await cargarCatalogo();
  ws.conectar(sesion.idVehiculo, sesion.token);
  actualizarControles();
}

async function cargarCatalogo() {
  try {
    const lista = await api.catalogo(S.sesion.idVehiculo);
    S.catalogo = lista;
    controlador.configurarCatalogo(lista);
    ui.frases(lista);
    ui.log(`Catálogo real: ${lista.filter((c) => c.activo !== false).map((c) => `${c.nombre}=${c.codigo}`).join(', ')}`, 'ok');
  } catch (e) {
    S.catalogo = null;
    controlador.configurarCatalogo([]);
    ui.frases(null);
    ui.log(`No se pudo leer el catálogo: ${e.message}`, 'error');
  }
}

async function cerrarSesion(motivo, { remoto = true } = {}) {
  pausarEscucha('cierre de sesión');
  ia.cancelar();
  if (controlador.modo === MODOS.AWS) controlador.detener('cierre de sesión', { enviar: restAccesible() });
  controlador.deshabilitar('cierre de sesión');
  const anterior = S.sesion;
  ws.cerrar();
  if (remoto && anterior) {
    try { anterior.tipo === 'invitado' ? await api.terminarInvitado() : await api.logout(); } catch { /* el token vence solo */ }
  }
  S.sesion = null; S.catalogo = null; S.ultimoHttp = null;
  try { sessionStorage.removeItem(CLAVE_SESION); } catch { /* sin almacenamiento */ }
  controlador.configurarCatalogo([]);
  ui.frases(null);
  $('sesion-chip').hidden = true;
  $('btn-sesion').querySelector('span').textContent = 'Iniciar sesión';
  if (motivo) ui.log(motivo, 'aviso');
  actualizarControles();
}

function prepararDialogo() {
  const dialogo = $('dialogo-sesion');
  const form = $('form-sesion');
  const error = $('sesion-error');
  const abrir = () => { error.textContent = ''; form.password.value = ''; dialogo.showModal(); form.username.focus(); };
  const cerrar = () => dialogo.close();
  $('btn-sesion').addEventListener('click', () => (S.sesion ? cerrarSesion('Sesión cerrada.') : abrir()));
  $('btn-sesion-cancelar').addEventListener('click', cerrar);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const usuario = form.username.value.trim();
    const clave = form.password.value;
    if (!usuario || !clave) { error.textContent = 'Escribe usuario y contraseña.'; return; }
    $('btn-sesion-entrar').disabled = true;
    try {
      const r = await api.login(usuario, clave);
      cerrar();
      await iniciarSesion({ tipo: r.rol, usuario: r.usuario || usuario, token: r.access_token,
        expira: Date.now() + (Number(r.expira_en_segundos) || 3600) * 1000 - 30000, idVehiculo: CONFIG.VEHICULO_ID });
    } catch (err) {
      error.textContent = err.status === 401 ? 'Usuario o contraseña incorrectos.' : err.message;
    } finally {
      form.password.value = '';
      $('btn-sesion-entrar').disabled = false;
    }
  });
  $('btn-invitado').addEventListener('click', async () => {
    try {
      const r = await api.iniciarInvitado(CONFIG.VEHICULO_ID);
      cerrar();
      await iniciarSesion({ tipo: 'invitado', usuario: 'invitado', token: r.access_token,
        expira: Date.now() + Number(r.expira_en_segundos) * 1000, idVehiculo: r.id_vehiculo });
      ui.log(`Prueba de Invitado: ${Math.round(r.expira_en_segundos)} s, máximo ${r.duracion_max_ms} ms por movimiento`, 'aviso');
    } catch (err) {
      error.textContent = err.status === 409 ? 'La unidad está ocupada por otra prueba. Intenta en unos minutos.' : err.message;
    }
  });
}

// ------------------------------------------------------------------ habilitación del envío
function requisitosEnvio() {
  const faltan = [];
  if (!S.sesion) faltan.push('sesión');
  if (!S.catalogo?.length) faltan.push('catálogo');
  if (!S.apiOk) faltan.push('API');
  if (ws.estado !== 'en_linea') faltan.push('WSS');
  return faltan;
}

function cambiarEnvio(activar) {
  if (!activar) { controlador.deshabilitar('envío deshabilitado por el usuario'); return; }
  const faltan = requisitosEnvio();
  if (faltan.length) { ui.log(`No se puede habilitar el envío: falta ${faltan.join(', ')}.`, 'aviso'); $('sw-envio').checked = false; return; }
  if (controlador.habilitar()) ui.log('Envío a AWS habilitado explícitamente. Cada propuesta necesita confirmación.', 'ok');
  else $('sw-envio').checked = false;
}

// ------------------------------------------------------------------ controles
function actualizarControles() {
  const e = controlador.estado;
  const audioOk = audioDisponible().listo;
  const conSesion = Boolean(S.sesion);
  $('btn-escucha').disabled = !S.escuchando && !(conSesion && iaLista() && audioOk && e !== ESTADOS.ERROR);
  $('btn-cancelar-grabacion').disabled = !(e === ESTADOS.GRABANDO || e === ESTADOS.INTERPRETANDO);
  $('btn-texto').disabled = !(conSesion && iaLista() && controlador.puedeGrabar());
  $('btn-confirmar').disabled = !(controlador.propuesta && [ESTADOS.PROPUESTA, ESTADOS.GRABANDO, ESTADOS.INTERPRETANDO].includes(e)
    && !controlador.enVuelo && !controlador.movimientoActivo);
  $('btn-cancelar-propuesta').disabled = e !== ESTADOS.PROPUESTA;
  $('sel-proveedor').disabled = e === ESTADOS.GRABANDO || e === ESTADOS.INTERPRETANDO;
  const faltan = requisitosEnvio();
  const sw = $('sw-envio');
  sw.disabled = e === ESTADOS.ERROR || (controlador.modo !== MODOS.AWS && faltan.length > 0);
  sw.checked = controlador.modo === MODOS.AWS;
  $('ayuda-envio').textContent = controlador.modo === MODOS.AWS
    ? 'Activado: cada propuesta confirmada se envía a la API (una orden por confirmación).'
    : e === ESTADOS.ERROR ? 'Pulsa «Rearmar» para reconocer el error antes de volver a habilitar.'
      : faltan.length ? `Desactivado = modo local. Para habilitarlo falta: ${faltan.join(', ')}.` : 'Desactivado = modo local (simulado). Actívalo para enviar a AWS.';
  $('btn-caida-wss').disabled = ws.estado !== 'en_linea';
}

function tic() {
  controlador.revisar();
  const p = controlador.propuesta;
  ui.caducidad(p ? Math.max(0, Math.ceil((p.expira - performance.now()) / 1000)) : 0);
  if (S.tFrase) ui.tiempo(performance.now() - S.tFrase);
}

// ------------------------------------------------------------------ eventos de la página
function prepararEventos() {
  $('btn-escucha').addEventListener('click', alternarEscucha);
  $('btn-cancelar-grabacion').addEventListener('click', cancelarInterpretacionActual);
  $('btn-confirmar').addEventListener('click', () => controlador.confirmar());
  $('btn-cancelar-propuesta').addEventListener('click', () => { controlador.cancelar('propuesta cancelada por el usuario'); ui.propuesta(null); });
  $('btn-rearmar').addEventListener('click', () => { controlador.rearmar(); ui.indicador('ia', iaLista() ? 'ok' : 'sin_proveedor'); actualizarControles(); });
  $('sw-envio').addEventListener('change', (ev) => cambiarEnvio(ev.target.checked));
  $('sel-proveedor').addEventListener('change', (ev) => {
    try { localStorage.setItem(CLAVE_PROVEEDOR, ev.target.value); } catch { /* sin almacenamiento */ }
    controlador.cancelar('cambio de proveedor');
    ui.log(`Proveedor de IA: ${ev.target.value}`);
  });
  $('form-texto').addEventListener('submit', (ev) => {
    ev.preventDefault();
    const texto = $('texto-prueba').value.trim();
    if (!texto) return;
    if (!S.sesion) { ui.log('Inicia sesión para usar la IA.', 'aviso'); return; }
    ui.propuesta(null);
    interpretar({ texto });
  });
  const detenerTodo = (motivo) => {
    S.cola = null;
    ia.cancelar();
    controlador.detener(motivo, { enviar: Boolean(S.sesion) });
    ui.propuesta(null);
    actualizarControles();
  };
  $('btn-detener').addEventListener('click', () => detenerTodo('DETENER (botón)'));
  $('btn-detener-flotante').addEventListener('click', () => detenerTodo('DETENER (botón flotante)'));
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !$('dialogo-sesion').open) { ev.preventDefault(); detenerTodo('DETENER (Esc)'); } });
  $('btn-limpiar').addEventListener('click', ui.limpiarConsola);
  $('btn-caida-wss').addEventListener('click', () => { ui.log('Prueba: se simula la caída del WSS.', 'aviso'); ws.simularCaida(); });

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'hidden') return;
    pausarEscucha('página oculta');
    ia.cancelar();
    if (controlador.estado !== ESTADOS.DESARMADO || controlador.modo === MODOS.AWS) {
      controlador.ocultar(restAccesible());
      ui.log('Página oculta: se cancelaron grabación y propuestas y se desarmó el envío.', 'aviso');
    }
  });
  window.addEventListener('offline', () => {
    ui.log('Sin conexión a Internet.', 'error');
    if (controlador.modo === MODOS.AWS) controlador.fallo('sin red', { restAccesible: false });
    ia.cancelar();
  });
  window.addEventListener('online', () => { ui.log('Conexión recuperada (no se reenvía nada; rearme manual).', 'aviso'); ws.reintentar(); verificarSalud(); });
  window.addEventListener('pagehide', () => { if (controlador.modo === MODOS.AWS && S.sesion) controlador.detener('cierre de página'); });
}

// ------------------------------------------------------------------ arranque
async function arrancar() {
  prepararDialogo();
  prepararEventos();
  ui.onda(null);
  ui.tiempo(0);
  ui.frases(null);
  ui.proveedores(S.iaProveedores, leerPreferencia());
  ui.estadoControl(controlador.estado, controlador.modo);
  const d = audioDisponible();
  ui.log(`Control por voz listo · API ${CONFIG.API_BASE_URL} · IA ${CONFIG.IA_BASE_URL} · unidad ${CONFIG.VEHICULO_ID} · inicia DESARMADO en modo local`);
  ui.log(`Navegador: HTTPS ${d.seguro ? 'sí' : 'NO'} · getUserMedia ${d.api ? 'sí' : 'no'} · MediaRecorder ${d.grabador ? 'sí' : 'no'}`);
  if (!d.listo) {
    ui.avisoMicrofono(!d.seguro ? 'El micrófono requiere HTTPS. Usa la URL de GitHub Pages o localhost.' : 'Este navegador no permite grabar audio. Usa la entrada de texto de prueba.');
    $('caja-texto').open = true;
  }
  const previa = leerSesion();
  if (previa) await iniciarSesion(previa);
  await verificarSalud();
  setInterval(verificarSalud, CONFIG.SALUD_CADA_MS);
  setInterval(tic, 250);
  actualizarControles();
}

arrancar();
