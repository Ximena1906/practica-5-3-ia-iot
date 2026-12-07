/**
 * Sesión WebSocket (WSS) real del navegador (reutilizada de las prácticas 5.1 y 5.2) con la API: /ws/vehiculos/{id}?token=<JWT>.
 * - Maneja open/message/error/close con reconexión de espera creciente y LÍMITE de intentos.
 * - Filtra por vehículo; nunca reproduce comandos al reconectar (solo escucha eventos).
 * - Cierres 4401/4403/4404 (sesión o permiso) no se reintentan.
 * Estados: inactivo | conectando | en_linea | reconectando | desconectado | rechazado.
 * Un evento «movimiento» confirma que la API publicó la orden, NO que el vehículo se movió.
 */
import { CONFIG } from './config.js';

const SIN_REINTENTO = new Set([4401, 4403, 4404]);

export function crearClienteWs({ alEvento = () => {}, alEstado = () => {} } = {}) {
  let ws = null;
  let destino = null;                // { id, token }
  let intentos = 0;
  let estado = 'inactivo';
  let reloj = null;
  let latido = null;

  const poner = (nuevo, detalle = '') => { estado = nuevo; alEstado(nuevo, detalle); };
  const limpiar = () => { clearTimeout(reloj); clearInterval(latido); };

  function abrir() {
    limpiar();
    if (!destino) { poner('inactivo'); return; }
    if (!navigator.onLine) { poner('desconectado', 'sin red'); return; }
    poner(intentos ? 'reconectando' : 'conectando');
    const url = `${CONFIG.WS_BASE_URL}/ws/vehiculos/${destino.id}?token=${encodeURIComponent(destino.token)}`;
    let socket;
    try { socket = new WebSocket(url); } catch { programar(); return; }
    ws = socket;
    socket.addEventListener('open', () => {
      if (socket !== ws) return;
      intentos = 0;
      poner('en_linea');
      latido = setInterval(() => { if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ tipo: 'ping' })); }, CONFIG.WS_PING_MS);
    });
    socket.addEventListener('message', (e) => {
      if (socket !== ws) return;
      let datos;
      try { datos = JSON.parse(e.data); } catch { return; }
      if (!datos || typeof datos.tipo !== 'string' || datos.tipo === 'pong') return;
      if (Number(datos.id_vehiculo) !== destino?.id) return;      // solo eventos de este vehículo
      alEvento(datos);
    });
    socket.addEventListener('error', () => { /* close decide la reconexión */ });
    socket.addEventListener('close', (e) => {
      if (socket !== ws) return;
      clearInterval(latido);
      ws = null;
      if (SIN_REINTENTO.has(e.code)) { poner('rechazado', e.reason || `código ${e.code}`); return; }
      poner('desconectado', e.reason || `código ${e.code}`);
      programar();
    });
  }

  function programar() {
    if (!destino) return;
    intentos += 1;
    if (intentos > CONFIG.WS_REINTENTOS_MAX) { poner('desconectado', 'se agotaron los reintentos'); return; }
    const base = Math.min(CONFIG.WS_ESPERA_MAX_MS, CONFIG.WS_ESPERA_MIN_MS * 2 ** (intentos - 1));
    reloj = setTimeout(abrir, base / 2 + Math.random() * (base / 2));
  }

  return {
    get estado() { return estado; },
    conectar(id, token) {
      if (!Number.isInteger(id) || typeof token !== 'string') throw new Error('Destino WSS inválido');
      cerrarSocket();
      destino = { id, token };
      intentos = 0;
      abrir();
    },
    /** Reintenta ahora (p. ej. al volver la red). No rearma el envío. */
    reintentar() { if (destino && (!ws || ws.readyState > WebSocket.OPEN)) { intentos = 0; abrir(); } },
    cerrar() { destino = null; cerrarSocket(); poner('inactivo'); },
    /** Solo para pruebas de desconexión: cierra el socket como si se cayera la red. */
    simularCaida() { try { ws?.close(4000, 'caída simulada'); } catch { /* ya cerrado */ } },
  };

  function cerrarSocket() {
    limpiar();
    const anterior = ws;
    ws = null;
    try { anterior?.close(1000, 'cierre normal'); } catch { /* ya cerrado */ }
  }
}
