/**
 * Interfaz: indicadores, onda de audio, propuesta, estado, cadena, latencias, tabla y consola.
 * Todo texto que viene de la red o de la IA se inserta con textContent (nunca innerHTML).
 */
import { CONFIG, FRASES, AUDIO } from './config.js';

const $ = (id) => document.getElementById(id);
const hora = () => {
  const d = new Date();
  return `${d.toLocaleTimeString('es-MX', { hour12: false })}.${String(d.getMilliseconds()).padStart(3, '0')}`;
};

// ------------------------------------------------------------------ indicadores
const TEXTOS = {
  ia: { sin_verificar: ['sin_verificar', 'Sin verificar'], comprobando: ['espera', 'Comprobando'], ok: ['ok', 'Disponible'],
    sin_proveedor: ['mal', 'Sin proveedor'], mal: ['mal', 'No disponible'], cuota: ['mal', 'Cuota agotada'] },
  wss: { inactivo: ['inactivo', 'Sin sesión'], conectando: ['espera', 'Conectando'], en_linea: ['ok', 'En línea'], reconectando: ['espera', 'Reconectando'],
    desconectado: ['mal', 'Desconectado'], rechazado: ['mal', 'Rechazado'] },
  api: { sin_verificar: ['sin_verificar', 'Sin verificar'], comprobando: ['espera', 'Comprobando'], ok: ['ok', 'Disponible'], mal: ['mal', 'No disponible'] },
  rds: { sin_verificar: ['sin_verificar', 'Sin verificar'], comprobando: ['espera', 'Comprobando'], ok: ['ok', 'Disponible'], mal: ['mal', 'No disponible'] },
};

export function indicador(nombre, clave, extra = '') {
  const el = $(`ind-${nombre}`);
  const [estado, texto] = TEXTOS[nombre][clave] || ['inactivo', clave];
  el.dataset.estado = estado;
  el.querySelector('.ind-valor').textContent = extra ? `${texto} · ${extra}` : texto;
  el.title = extra || texto;
}

// ------------------------------------------------------------------ estado de control
const MOTIVOS = {
  DESARMADO: 'Modo local: la IA interpreta y la confirmación se simula, sin enviar.',
  LISTO: 'Envío a AWS habilitado: graba una instrucción y confirma la propuesta.',
  GRABANDO: 'Grabando (máx. 8 s). Pulsa Finalizar al terminar de hablar.',
  INTERPRETANDO: 'Esperando la interpretación de la IA…',
  PROPUESTA: 'Revisa la propuesta y confírmala para enviar UNA orden.',
  CONFIRMADO: 'Orden confirmada: un movimiento activo.',
  ERROR: 'Se desarmó por un fallo y se invalidó la propuesta. Pulsa «Rearmar» y vuelve a habilitar el envío.',
};
export function estadoControl(estado, modo, motivo) {
  const el = $('estado-control');
  el.textContent = estado;
  el.dataset.estado = estado;
  const base = estado === 'CONFIRMADO' && modo === 'LOCAL' ? 'Confirmado en modo local: movimiento SIMULADO, no se envió nada.' : MOTIVOS[estado] || '';
  $('estado-motivo').textContent = motivo ? `${base} (${motivo})` : base;
}

// ------------------------------------------------------------------ onda y tiempo
let contextoOnda = null;
export function onda(datos, nivel = 0, umbral = 0) {
  const lienzo = $('onda');
  if (!contextoOnda) contextoOnda = lienzo.getContext('2d');
  const ctx = contextoOnda;
  const { width: an, height: al } = lienzo;
  ctx.clearRect(0, 0, an, al);
  ctx.strokeStyle = 'rgba(255,255,255,.08)';
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(0, al / 2); ctx.lineTo(an, al / 2); ctx.stroke();
  if (!datos) return;
  const grad = ctx.createLinearGradient(0, 0, an, 0);
  grad.addColorStop(0, '#ff4fa3'); grad.addColorStop(1, '#a855f7');
  ctx.strokeStyle = grad;
  ctx.lineWidth = 3;
  ctx.beginPath();
  const paso = an / datos.length;
  for (let i = 0; i < datos.length; i += 1) {
    const y = (datos[i] / 255) * al;
    if (i === 0) ctx.moveTo(0, y); else ctx.lineTo(i * paso, y);
  }
  ctx.stroke();
  const escala = an * 3;
  ctx.fillStyle = umbral && nivel > umbral ? 'rgba(52,211,153,.9)' : 'rgba(139,130,148,.8)';
  ctx.fillRect(8, al - 10, Math.min(an - 16, nivel * escala), 4);
  if (umbral) {                                   // línea del umbral de voz (adaptativo al ruido)
    ctx.fillStyle = '#facc15';
    ctx.fillRect(8 + Math.min(an - 18, umbral * escala), al - 14, 2, 12);
  }
}

export function tiempo(ms) {
  const p = Math.min(1, ms / AUDIO.MAX_MS);
  $('tiempo-barra').style.width = `${p * 100}%`;
  $('tiempo-texto').textContent = `${(ms / 1000).toFixed(1)} / ${(AUDIO.MAX_MS / 1000).toFixed(1)} s`;
}

export function estadoGrabacion(texto) { $('estado-grabacion').textContent = texto; }

export function avisoMicrofono(texto) {
  const el = $('mic-aviso');
  el.hidden = !texto;
  el.textContent = texto || '';
}

// ------------------------------------------------------------------ propuesta
export function propuesta(datos, { valido = null, motivo = '' } = {}) {
  const set = (id, texto, estado) => { const el = $(id); el.textContent = texto; if (estado) el.dataset.estado = estado; else delete el.dataset.estado; };
  if (!datos) {
    ['p-transcripcion', 'p-intencion', 'p-codigo', 'p-duracion'].forEach((id) => set(id, '—'));
    $('p-json').textContent = '—';
    $('p-motivo').hidden = true;
    return;
  }
  set('p-transcripcion', datos.transcripcion ? `«${datos.transcripcion}»` : '(sin voz reconocida)');
  set('p-intencion', valido ? datos.codigo : 'Rechazada', valido ? 'ok' : 'mal');
  set('p-codigo', valido && Number.isInteger(datos.codigo_numero) ? `${datos.codigo_numero} (${datos.codigo})` : '—', valido ? 'ok' : '');
  set('p-duracion', valido && Number.isInteger(datos.duracion_ms) ? `${datos.duracion_ms} ms` : '—');
  const visible = { valido: datos.valido, transcripcion: datos.transcripcion, codigo: datos.codigo, codigo_numero: datos.codigo_numero,
    duracion_ms: datos.duracion_ms, motivo: datos.motivo, proveedor: datos.proveedor, modelo: datos.modelo, entrada: datos.entrada,
    latencia_ms: datos.latencia_ms, id_solicitud: datos.id_solicitud };
  $('p-json').textContent = JSON.stringify(visible, null, 2);
  $('p-motivo').hidden = !motivo;
  $('p-motivo').textContent = motivo;
}

export function caducidad(segundos) { $('propuesta-caduca').textContent = segundos > 0 ? `caduca en ${segundos} s` : ''; }

// ------------------------------------------------------------------ cadena y latencias
export function cadena(campo, texto, estado = '') {
  const el = $(`cad-${campo}`);
  el.textContent = texto;
  el.title = texto;
  if (estado) el.dataset.estado = estado; else delete el.dataset.estado;
}
export function latencia(campo, ms) { $(`lat-${campo}`).textContent = Number.isFinite(ms) ? `${Math.round(ms)} ms` : '—'; }

// ------------------------------------------------------------------ proveedores
export function proveedores(lista, seleccionado) {
  const sel = $('sel-proveedor');
  const opciones = lista.map((p) => {
    const o = document.createElement('option');
    o.value = p.id;
    o.textContent = `${p.nombre}${p.configurado === false ? ' (no configurado)' : p.modelo ? ` · ${p.modelo}` : ''}`;
    o.disabled = p.configurado === false;
    return o;
  });
  sel.replaceChildren(...opciones);
  const preferido = lista.find((p) => p.id === seleccionado && p.configurado !== false) || lista.find((p) => p.configurado !== false);
  if (preferido) sel.value = preferido.id;
}

// ------------------------------------------------------------------ tabla de frases
export function frases(catalogo) {
  const porNombre = new Map((catalogo || []).map((c) => [c.nombre, c]));
  const filas = Object.entries(FRASES).map(([comando, ejemplos]) => {
    const c = porNombre.get(comando);
    const tr = document.createElement('tr');
    tr.dataset.disponible = String(!catalogo || Boolean(c && c.activo !== false));
    const td1 = document.createElement('td'); td1.textContent = ejemplos.map((e) => `«${e}»`).join(', ');
    const td2 = document.createElement('td'); const code = document.createElement('code'); code.textContent = comando; td2.append(code);
    const td3 = document.createElement('td'); td3.textContent = c ? String(c.codigo) : catalogo ? 'inactivo' : '—';
    tr.append(td1, td2, td3);
    return tr;
  });
  $('frases-cuerpo').replaceChildren(...filas);
}

// ------------------------------------------------------------------ consola acotada
export function log(texto, tipo = '') {
  const ol = $('consola');
  const li = document.createElement('li');
  const t = document.createElement('time');
  t.textContent = hora();
  li.append(t, document.createTextNode(texto));
  if (tipo) li.dataset.tipo = tipo;
  ol.append(li);
  while (ol.children.length > CONFIG.LINEAS_CONSOLA) ol.firstElementChild.remove();
  ol.scrollTop = ol.scrollHeight;
}
export function limpiarConsola() { $('consola').replaceChildren(); }
