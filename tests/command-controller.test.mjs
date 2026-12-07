import test from 'node:test';
import assert from 'node:assert/strict';
import { crearControlador, validarPropuesta, mapaCatalogo, ESTADOS, MODOS } from '../frontend/js/command-controller.js';

const CATALOGO = [
  ['AVANZAR', 1], ['RETROCEDER', 2], ['GIRAR_IZQUIERDA', 3], ['GIRAR_DERECHA', 4], ['SUBIR_BRAZO', 5], ['BAJAR_BRAZO', 6],
  ['MOVER_IZQUIERDA', 7], ['MOVER_DERECHA', 8], ['DETENER', 9], ['LUCES', 10], ['BOCINA', 11], ['VELOCIDAD', 12], ['DEMO_CONTROL', 13],
].map(([nombre, codigo]) => ({ nombre, codigo, activo: true }));
const MAPA = mapaCatalogo(CATALOGO);
const prop = (c = {}) => ({ valido: true, transcripcion: 'avanza', codigo: 'AVANZAR', codigo_numero: 1, duracion_ms: 700, proveedor: 'x', latencia_ms: 1, ...c });

function montaje({ respuesta = { ok: true, status: 200, datos: { id_evento: 'e1' }, ms: 5 }, demora = 0 } = {}) {
  let t = 0;
  const enviados = [];
  const eventos = [];
  const timers = [];
  const adaptador = {
    enviar: (o) => { enviados.push(o); return new Promise((r) => (demora ? setTimeout(() => r(respuesta), demora) : r(respuesta))); },
  };
  const temporizador = { setTimeout: (f, ms) => { timers.push({ f, ms }); return timers.length; }, clearTimeout: () => {} };
  const c = crearControlador({ adaptador, alEvento: (e) => eventos.push(e), ahora: () => t, temporizador });
  c.configurarCatalogo(CATALOGO);
  return { c, enviados, eventos, timers, avanzar: (ms) => { t += ms; }, correrTimers: () => { while (timers.length) timers.shift().f(); } };
}

// ---------------------------------------------------------------- validación (JSON sintético)
test('mapa de catálogo excluye DEMO_CONTROL e inactivos', () => {
  const m = mapaCatalogo([...CATALOGO, { nombre: 'X', codigo: 50, activo: false }]);
  assert.ok(!m.has('DEMO_CONTROL') && !m.has('X') && m.has('DETENER'));
});

test('propuesta válida', () => {
  const v = validarPropuesta(prop(), MAPA);
  assert.equal(v.ok, true);
  assert.deepEqual(v.comando, { nombre: 'AVANZAR', codigo: 1, duracion_ms: 700 });
});

for (const [nombre, cambio] of [
  ['código desconocido', { codigo: 'SUBIR_PALA' }],
  ['código excluido', { codigo: 'DEMO_CONTROL', codigo_numero: 13 }],
  ['código con ruta', { codigo: '/vehiculos/1/movimientos' }],
  ['código numérico que no coincide', { codigo_numero: 9 }],
  ['duración negativa', { duracion_ms: -100 }],
  ['duración excesiva', { duracion_ms: 5000 }],
  ['duración no entera', { duracion_ms: '700' }],
  ['valido como texto', { valido: 'true' }],
  ['valido false', { valido: false, motivo: 'ambigua' }],
  ['código null', { codigo: null }],
]) {
  test(`rechaza: ${nombre}`, () => { assert.equal(validarPropuesta(prop(cambio), MAPA).ok, false); });
}

// ---------------------------------------------------------------- estados y confirmación
test('inicia DESARMADO en modo local', () => {
  const { c } = montaje();
  assert.equal(c.estado, ESTADOS.DESARMADO);
  assert.equal(c.modo, MODOS.LOCAL);
});

test('modo local: confirmar simula y no envía', async () => {
  const { c, enviados, eventos, correrTimers } = montaje();
  const t = c.iniciarInterpretacion();
  c.recibirPropuesta(prop(), t);
  assert.equal(c.estado, ESTADOS.PROPUESTA);
  assert.equal(await c.confirmar(), true);
  assert.equal(enviados.length, 0);
  assert.ok(eventos.some((e) => e.tipo === 'accion' && e.simulado));
  correrTimers();
  assert.equal(c.estado, ESTADOS.DESARMADO);
});

test('AWS: una confirmación = una sola orden; segunda confirmación no envía', async () => {
  const { c, enviados } = montaje();
  c.habilitar();
  assert.equal(c.estado, ESTADOS.LISTO);
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  await c.confirmar();
  await c.confirmar();
  assert.deepEqual(enviados, [{ codigo: 1, duracion_ms: 700 }]);
  assert.equal(c.estado, ESTADOS.CONFIRMADO);
});

test('sin confirmación no se envía nada y la propuesta caduca', () => {
  const { c, enviados, avanzar } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  avanzar(21000);
  c.revisar();
  assert.equal(c.estado, ESTADOS.LISTO);
  assert.equal(c.propuesta, null);
  assert.equal(enviados.length, 0);
});

test('propuesta caducada no se puede confirmar', async () => {
  const { c, enviados, avanzar } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  avanzar(25000);
  assert.equal(await c.confirmar(), false);
  assert.equal(enviados.length, 0);
});

test('un movimiento activo impide confirmar otro', async () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  await c.confirmar();
  c.recibirPropuesta(prop({ codigo: 'RETROCEDER', codigo_numero: 2 }), c.iniciarInterpretacion());
  assert.equal(await c.confirmar(), false);
  assert.equal(enviados.length, 1);
});

test('propuesta tardía (ticket viejo) se ignora', () => {
  const { c } = montaje();
  const viejo = c.iniciarInterpretacion();
  c.cancelarInterpretacion();
  c.iniciarInterpretacion();
  assert.equal(c.recibirPropuesta(prop(), viejo), null);
  assert.equal(c.estado, ESTADOS.INTERPRETANDO);
});

test('propuesta inválida vuelve a reposo sin comando', () => {
  const { c, eventos, enviados } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop({ codigo: 'INVENTADO' }), c.iniciarInterpretacion());
  assert.equal(c.estado, ESTADOS.LISTO);
  assert.ok(eventos.some((e) => e.tipo === 'rechazo'));
  assert.equal(enviados.length, 0);
});

test('DETENER propuesto por voz se ejecuta sin confirmación', () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop({ codigo: 'DETENER', codigo_numero: 9, duracion_ms: 0 }), c.iniciarInterpretacion());
  assert.deepEqual(enviados, [{ codigo: 9, duracion_ms: 500 }]);
  assert.equal(c.estado, ESTADOS.LISTO);
});

test('DETENER directo sin IA: envía DETENER e ignora la respuesta tardía del movimiento', async () => {
  const { c, enviados, eventos } = montaje({ demora: 30 });
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  const pendiente = c.confirmar();
  c.detener('botón');
  await pendiente;
  await new Promise((r) => setTimeout(r, 40));
  assert.deepEqual(enviados.map((o) => o.codigo), [1, 9]);
  assert.ok(eventos.some((e) => e.tipo === 'respuesta' && e.tardia && e.comando === 'AVANZAR'));
  assert.equal(c.modo, MODOS.AWS);           // DETENER no desarma ni reanuda nada
});

test('fallo de IA (429) invalida, desarma a ERROR e intenta STOP si REST responde', () => {
  const { c, enviados } = montaje();
  c.habilitar();
  const t = c.iniciarInterpretacion();
  c.falloIA({ codigo: 'CUOTA_AGOTADA', message: 'cuota' }, t, { restAccesible: true });
  assert.equal(c.estado, ESTADOS.ERROR);
  assert.equal(c.modo, MODOS.LOCAL);
  assert.deepEqual(enviados, [{ codigo: 9, duracion_ms: 500 }]);
});

test('fallo de IA sin REST accesible no intenta STOP', () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.falloIA({ codigo: 'TIMEOUT_IA', message: 't' }, c.iniciarInterpretacion(), { restAccesible: false });
  assert.equal(c.estado, ESTADOS.ERROR);
  assert.equal(enviados.length, 0);
});

test('ERROR exige rearme manual antes de habilitar; no hay reenvío automático', () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.fallo('WSS desconectado', { restAccesible: false });
  assert.equal(c.estado, ESTADOS.ERROR);
  assert.equal(c.habilitar(), false);
  assert.equal(c.puedeGrabar(), false);
  c.rearmar();
  assert.equal(c.estado, ESTADOS.DESARMADO);
  assert.equal(c.modo, MODOS.LOCAL);
  assert.equal(enviados.length, 0);
  assert.equal(c.habilitar(), true);
});

test('fallo REST: desarma y, si la API respondió, intenta STOP', async () => {
  const { c, enviados } = montaje({ respuesta: { ok: false, status: 500, error: 'interno' } });
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  await c.confirmar();
  assert.equal(c.estado, ESTADOS.ERROR);
  assert.deepEqual(enviados.map((o) => o.codigo), [1, 9]);
});

test('fallo REST sin red: desarma sin intentar STOP', async () => {
  const { c, enviados } = montaje({ respuesta: { ok: false, status: 0, error: 'sin red' } });
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  await c.confirmar();
  assert.equal(c.estado, ESTADOS.ERROR);
  assert.equal(enviados.length, 1);
});

test('ocultar la página cancela la propuesta y desarma sin ERROR', () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.ocultar(true);
  assert.equal(c.estado, ESTADOS.DESARMADO);
  assert.equal(c.propuesta, null);
  assert.deepEqual(enviados.map((o) => o.codigo), [9]);
});

test('cambiar de modo cancela la propuesta', () => {
  const { c } = montaje();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.habilitar();
  assert.equal(c.propuesta, null);
  assert.equal(c.estado, ESTADOS.LISTO);
});

test('no se puede habilitar sin catálogo', () => {
  const { c } = montaje();
  c.configurarCatalogo([]);
  assert.equal(c.habilitar(), false);
});

// ---------------------------------------------------------------- manos libres: palabra de activación y voz
test('frase ignorada (sin «Carrito») vuelve a la propuesta sin perderla', () => {
  const { c } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.iniciarGrabacion();
  assert.equal(c.estado, ESTADOS.GRABANDO);
  c.recibirPropuesta({ ...prop({ valido: false, codigo: null, codigo_numero: null }), intencion: 'IGNORADO' }, c.iniciarInterpretacion());
  assert.equal(c.estado, ESTADOS.PROPUESTA);
  assert.equal(c.propuesta.comando.nombre, 'AVANZAR');
});

test('«Carrito, confirma» confirma la propuesta vigente: una orden', async () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.iniciarGrabacion();
  c.recibirPropuesta({ ...prop({ valido: false, codigo: null, codigo_numero: null }), intencion: 'CONFIRMAR' }, c.iniciarInterpretacion());
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(enviados, [{ codigo: 1, duracion_ms: 700 }]);
  assert.equal(c.estado, ESTADOS.CONFIRMADO);
});

test('«confirma» sin propuesta no envía nada', () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.recibirPropuesta({ ...prop({ valido: false, codigo: null }), intencion: 'CONFIRMAR' }, c.iniciarInterpretacion());
  assert.equal(enviados.length, 0);
  assert.equal(c.estado, ESTADOS.LISTO);
});

test('«Carrito, cancela» descarta la propuesta', () => {
  const { c, enviados } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.recibirPropuesta({ ...prop({ valido: false, codigo: null }), intencion: 'CANCELAR' }, c.iniciarInterpretacion());
  assert.equal(c.propuesta, null);
  assert.equal(c.estado, ESTADOS.LISTO);
  assert.equal(enviados.length, 0);
});

test('el botón Confirmar funciona aunque la escucha haya captado otra frase; esa frase se ignora', async () => {
  const { c, enviados, eventos } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.iniciarGrabacion();
  const t = c.iniciarInterpretacion();
  await c.confirmar();
  c.recibirPropuesta(prop({ codigo: 'RETROCEDER', codigo_numero: 2 }), t);
  assert.deepEqual(enviados.map((o) => o.codigo), [1]);
  assert.ok(eventos.some((e) => e.tipo === 'aviso' && /tardía/.test(e.mensaje)));
});

test('la propuesta caduca aunque se esté escuchando', () => {
  const { c, avanzar } = montaje();
  c.habilitar();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.iniciarGrabacion();
  avanzar(21000);
  c.revisar();
  c.recibirPropuesta({ ...prop({ valido: false, codigo: null }), intencion: 'IGNORADO' }, c.iniciarInterpretacion());
  assert.equal(c.propuesta, null);
  assert.equal(c.estado, ESTADOS.LISTO);
});

test('nueva instrucción reemplaza la propuesta anterior', () => {
  const { c } = montaje();
  c.recibirPropuesta(prop(), c.iniciarInterpretacion());
  c.recibirPropuesta(prop({ codigo: 'GIRAR_DERECHA', codigo_numero: 4 }), c.iniciarInterpretacion());
  assert.equal(c.propuesta.comando.nombre, 'GIRAR_DERECHA');
});
