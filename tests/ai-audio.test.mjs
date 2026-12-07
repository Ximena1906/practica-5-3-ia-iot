import test from 'node:test';
import assert from 'node:assert/strict';
import { crearClienteIA, validarForma, ErrorIA } from '../frontend/js/ai-client.js';
import { elegirMime, disponibilidad } from '../frontend/js/audio-manager.js';

const OK = { valido: true, transcripcion: 'avanza', codigo: 'AVANZAR', codigo_numero: 1, duracion_ms: 700, proveedor: 'groq', modelo: 'm', entrada: 'audio', latencia_ms: 10, id_solicitud: 'x' };
const resp = (status, cuerpo) => new Response(typeof cuerpo === 'string' ? cuerpo : JSON.stringify(cuerpo), { status, headers: { 'Content-Type': 'application/json' } });

function cliente(fn) {
  const llamadas = [];
  const c = crearClienteIA({ base: 'https://x/ia', token: () => 'tok', timeout: 200, fetchFn: async (url, op) => { llamadas.push({ url, op }); return fn(op); } });
  return { c, llamadas };
}
const audio = { blob: new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm' }), mime: 'audio/webm;codecs=opus', duracionMs: 1200 };

test('envía FormData con audio, proveedor y Bearer sin fijar Content-Type', async () => {
  const { c, llamadas } = cliente(() => resp(200, OK));
  const r = await c.interpretar({ proveedor: 'groq', idVehiculo: 1, audio, palabraClave: 'carrito' });
  assert.equal(r.codigo, 'AVANZAR');
  const { url, op } = llamadas[0];
  assert.equal(url, 'https://x/ia/voice/interpret');
  assert.equal(op.method, 'POST');
  assert.equal(op.headers.Authorization, 'Bearer tok');
  assert.equal(op.headers['Content-Type'], undefined);
  assert.ok(op.body instanceof FormData);
  assert.equal(op.body.get('proveedor'), 'groq');
  assert.equal(op.body.get('duracion_ms'), '1200');
  assert.equal(op.body.get('audio').name, 'voz.webm');
  assert.equal(op.body.get('palabra_clave'), 'carrito');
});

for (const [status, cuerpo, codigo] of [
  [429, { detail: 'cuota', codigo: 'CUOTA_AGOTADA' }, 'CUOTA_AGOTADA'],
  [429, { detail: 'límite', codigo: 'LIMITE_LOCAL' }, 'LIMITE_LOCAL'],
  [502, { detail: 'json', codigo: 'JSON_INVALIDO' }, 'JSON_INVALIDO'],
  [504, 'gateway timeout', 'TIMEOUT_IA'],
  [502, '<html>Bad Gateway</html>', 'ERROR_IA'],
  [401, { detail: 'x', codigo: 'SESION_INVALIDA' }, 'SESION_INVALIDA'],
]) {
  test(`HTTP ${status} → ${codigo}`, async () => {
    const { c } = cliente(() => resp(status, cuerpo));
    await assert.rejects(c.interpretar({ proveedor: 'groq', idVehiculo: 1, texto: 'avanza' }), (e) => e instanceof ErrorIA && e.codigo === codigo);
  });
}

test('respuesta 200 con forma inválida → JSON_INVALIDO', async () => {
  const { c } = cliente(() => resp(200, { ...OK, codigo_numero: '1' }));
  await assert.rejects(c.interpretar({ proveedor: 'groq', idVehiculo: 1, texto: 'avanza' }), (e) => e.codigo === 'JSON_INVALIDO');
});

test('timeout del servicio de IA', async () => {
  const c = crearClienteIA({ base: 'https://x/ia', token: () => 't', timeout: 50,
    fetchFn: (u, op) => new Promise((_, rej) => op.signal.addEventListener('abort', () => rej(new DOMException('a', 'AbortError')))) });
  await assert.rejects(c.interpretar({ proveedor: 'groq', idVehiculo: 1, texto: 'avanza' }), (e) => e.codigo === 'TIMEOUT_IA');
});

test('cancelar aborta y se reporta como CANCELADO', async () => {
  const c = crearClienteIA({ base: 'https://x/ia', token: () => 't', timeout: 5000,
    fetchFn: (u, op) => new Promise((_, rej) => op.signal.addEventListener('abort', () => rej(new DOMException('a', 'AbortError')))) });
  const p = c.interpretar({ proveedor: 'groq', idVehiculo: 1, texto: 'avanza' });
  c.cancelar();
  await assert.rejects(p, (e) => e.codigo === 'CANCELADO');
});

test('sin red → SIN_CONEXION; sin token → SIN_SESION', async () => {
  const { c } = cliente(() => { throw new TypeError('Failed to fetch'); });
  await assert.rejects(c.interpretar({ proveedor: 'groq', idVehiculo: 1, texto: 'avanza' }), (e) => e.codigo === 'SIN_CONEXION');
  const sin = crearClienteIA({ token: () => null, fetchFn: () => assert.fail('no debe llamar') });
  await assert.rejects(sin.interpretar({ proveedor: 'groq', idVehiculo: 1, texto: 'avanza' }), (e) => e.codigo === 'SIN_SESION');
});

test('entrada inválida: audio y texto a la vez, o proveedor raro', async () => {
  const { c } = cliente(() => resp(200, OK));
  await assert.rejects(c.interpretar({ proveedor: 'groq', idVehiculo: 1, texto: 'a', audio }), (e) => e.codigo === 'ENTRADA_INVALIDA');
  await assert.rejects(c.interpretar({ proveedor: '../admin', idVehiculo: 1, texto: 'a' }), (e) => e.codigo === 'ENTRADA_INVALIDA');
});

test('validarForma acepta la respuesta correcta', () => { assert.equal(validarForma(OK), OK); });

test('elegirMime usa el primero soportado', () => {
  assert.equal(elegirMime((m) => m === 'audio/mp4'), 'audio/mp4');                 // Safari
  assert.equal(elegirMime((m) => m.startsWith('audio/webm')), 'audio/webm;codecs=opus'); // Chrome
  assert.equal(elegirMime(() => false), '');
});

test('disponibilidad exige HTTPS, getUserMedia y MediaRecorder', () => {
  assert.equal(disponibilidad({ isSecureContext: false, navigator: { mediaDevices: { getUserMedia() {} } }, MediaRecorder: function M() {} }).listo, false);
  assert.equal(disponibilidad({ isSecureContext: true, navigator: {}, MediaRecorder: function M() {} }).listo, false);
  assert.equal(disponibilidad({ isSecureContext: true, navigator: { mediaDevices: { getUserMedia() {} } }, MediaRecorder: function M() {} }).listo, true);
});

test('validarForma acepta intenciones conocidas y rechaza otras', () => {
  assert.equal(validarForma({ ...OK, intencion: 'CONFIRMAR' }).intencion, 'CONFIRMAR');
  assert.throws(() => validarForma({ ...OK, intencion: 'BORRAR_TODO' }), (e) => e.codigo === 'JSON_INVALIDO');
});
