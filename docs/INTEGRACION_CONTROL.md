# Guía de integración futura con CONTROL

En esta práctica **no se modifica CONTROL (4.1)**. Este documento describe cómo incorporar después el control
por voz junto al joystick (4.1), la visión por computadora (5.1) y los sensores (5.2), sin duplicar lógica
ni contratos. La lógica que se integraría ya está probada en `tests/command-controller.test.mjs`.

## 1. Qué se reutiliza tal cual

| Módulo | Responsabilidad | Se copia a CONTROL como |
|---|---|---|
| `audio-manager.js` | micrófono, MediaRecorder, límite 8 s / 2 MB, onda | `assets/js/voz/audio-manager.js` |
| `ai-client.js` | POST `/ia/voice/interpret`, errores tipificados | `assets/js/voz/ai-client.js` |
| `command-controller.js` | validación contra catálogo, confirmación, estados, STOP | `assets/js/voz/command-controller.js` |
| `AUDIO`, `CONTROL`, `PROVEEDORES`, `FRASES` (de `config.js`) | parámetros sin URLs de la API | `assets/js/voz/voz-config.js` |

**No se copian** `api-client.js` ni `ws-client.js`: CONTROL ya tiene su cliente REST, su sesión y su WSS.
Ningún módulo de voz toca el DOM salvo `ui.js`, que CONTROL reemplazaría por su propio panel.

El servicio auxiliar (`backend/`) **no cambia**: CONTROL lo llama con el mismo token que ya usa para las 21 APIs.

## 2. El adaptador: único punto de unión

El controlador de voz solo necesita `{ enviar({ codigo, duracion_ms }) → { ok, status, datos, error } }`:

```js
// CONTROL (futuro): reutiliza su cliente REST; el origen distingue la fuente en MONITOREO e historial.
const adaptadorVoz = {
  async enviar({ codigo, duracion_ms }) {
    try {
      const datos = await api.ejecutarMovimiento(codigo, duracion_ms, undefined, 'VOZ');
      return { ok: true, status: 200, datos };
    } catch (e) {
      return { ok: false, status: e.status ?? 0, error: e.message };
    }
  },
};
const voz = crearControlador({ adaptador: adaptadorVoz, alEvento: mostrarEnPanelVoz });
voz.configurarCatalogo(await api.comandos());          // el mismo catálogo que ya carga CONTROL
const ia = crearClienteIA({ base: `${API_BASE}/ia`, token: () => sesion.token });
```

## 3. Selección exclusiva de la fuente de control

Solo **una** fuente mueve el vehículo: `JOYSTICK`, `VISION`, `SENSORES` o `VOZ`.

```js
async function cambiarFuente(nueva) {
  if (nueva === fuente) return;
  if (fuente === 'VOZ') { audio.cancelar(); ia.cancelar(); voz.deshabilitar('cambio de fuente'); }
  if (fuente === 'SENSORES') sensores.detener('cambio de fuente', { enviar: false });
  if (fuente === 'VISION') vision.desarmar('cambio de fuente');
  await rest.enviar({ codigo: CODIGO_DETENER, duracion_ms: 500 });   // STOP al cambiar, siempre
  fuente = nueva;                                                     // la nueva fuente arranca DESARMADA
}
```

Reglas:

- Al cambiar de fuente se envía **DETENER** y la fuente nueva inicia desarmada; nada se reanuda solo.
- El botón **DETENER** de CONTROL detiene cualquier fuente y no pasa por la IA.
- Las propuestas de voz pendientes se descartan al cambiar de fuente, de modo o de pestaña.
- Voz y joystick no se combinan: mientras la fuente es `VOZ`, el joystick queda bloqueado (y al revés).

## 4. Antes de conectar el vehículo físico

Esta práctica valida la cadena **hasta el evento WSS**: un evento confirma que la API registró y publicó la
orden, no que el vehículo se movió. Para la integración física se necesita además:

1. **Watchdog en el firmware (ESP8266/ESP32):** si no llega un comando o latido en un tiempo corto,
   apaga todas las salidas, aunque la red o la API fallen.
2. **Parada física independiente:** interruptor o botón que corte la alimentación de los motores sin
   depender de la red, del navegador ni de la IA.
3. **Duraciones acotadas en el firmware** (además de las 500–1000 ms del navegador y del servidor).
4. Pruebas con el vehículo **elevado** (ruedas sin tocar el piso) antes de usarlo en el suelo.
