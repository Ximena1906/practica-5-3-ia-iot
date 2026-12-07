# Práctica 5.3 · IA para IoT — Control por voz del Carrito IoT

Aplicación web **independiente** que escucha **manos libres** instrucciones habladas en español que empiezan con
la palabra de activación **«Carrito»**, las interpreta con IA (**Google Gemini** o **Groq**) y, después de una
**confirmación explícita** (botón o «Carrito, confirma»), envía el comando real a la API del Carrito IoT en AWS.
El resultado se verifica por **REST** y por un **WebSocket (WSS)** independiente.

**Cómo se usa:** pulsa *Activar escucha* una vez y habla. Cada frase se detecta sola al dejar de hablar
(no hay botón de finalizar):

| Dices | Resultado |
|---|---|
| «Carrito, gira a la derecha» | propuesta GIRAR_DERECHA (espera confirmación) |
| «Carrito, confirma» / «Carrito, sí» | se envía la propuesta (una orden) |
| «Carrito, cancela» / «Carrito, no» | se descarta la propuesta |
| «¡Detente!», «¡Alto!», «Carrito, ya no te muevas» | DETENER inmediato (parar no exige «Carrito») |
| «Carrito, haz lo contrario de avanzar» | propuesta RETROCEDER (la IA entiende frases indirectas) |
| conversación sin «Carrito» | se ignora (y no se consulta al modelo de chat) |

- **Aplicación (GitHub Pages):** https://ximena1906.github.io/practica-5-3-ia-iot/
- **API existente (21 APIs, sin cambios):** https://carrito-ximena.duckdns.org/docs
- **Servicio auxiliar de voz (nuevo):** https://carrito-ximena.duckdns.org/ia/docs
- **Vehículo físico:** desconectado. La validación termina en el evento WSS.

Desarrollado por **Ximena Nava Escamilla** · Implementación de soluciones IoT · TecNM Campus Pachuca · Grupo A.

---

## 1. Arquitectura

```
Usuario ─► micrófono ─► GitHub Pages (frontend/)
                          │  HTTPS, FormData (audio ≤ 2 MB y ≤ 8 s) + Bearer
                          ▼
             Caddy en EC2 (Server2) ── /ia/* ─► servicio auxiliar FastAPI 127.0.0.1:8001 ◄─► Gemini o Groq
                          │                       (valida audio, catálogo y JSON; NO ejecuta)
                          │ resto ─► API principal 127.0.0.1:8000 (21 APIs) ◄─► MySQL en Amazon RDS
                          ▼
  propuesta JSON ─► confirmación ─► POST /vehiculos/1/movimientos ─► evento WSS ─► app + Postman
```

| Capa | Archivo | Responsabilidad (una sola) |
|---|---|---|
| Captura | `frontend/js/audio-manager.js` | escucha manos libres: getUserMedia + MediaRecorder + detección de voz (VAD) con umbral adaptativo al ruido, ciclos ≤ 8 s / 2 MB, libera pistas |
| Interpretación | `frontend/js/ai-client.js` | FormData a `/ia/voice/interpret`, timeout, errores tipificados |
| Validación y arbitraje | `frontend/js/command-controller.js` | catálogo real, rango, confirmación, estados, STOP, desarme |
| REST | `frontend/js/api-client.js` | contratos de la API existente (reutilizado de 5.1/5.2) |
| WSS | `frontend/js/ws-client.js` | sesión WSS real, reconexión limitada, filtro por vehículo |
| Configuración | `frontend/js/config.js` | URL, límites, proveedores, frases (sin secretos) |
| Interfaz | `frontend/js/ui.js` · `app.js` | DOM con `textContent` · orquestación |
| Servicio auxiliar | `backend/main.py` | endpoint, autenticación, límite por usuario, CORS |
| Proveedores | `backend/providers.py` | adaptadores Gemini / Groq intercambiables (y simulado solo para pruebas) |
| Contrato IA | `backend/schemas.py` | Pydantic estricto y reglas propias (negación, múltiple, rango, catálogo) |
| Audio | `backend/audio.py` | MIME + firma real, FFmpeg → WAV 16 kHz, duración real, silencio (ventana de 50 ms más fuerte) |
| Activación | `backend/activacion.py` | palabra «Carrito» (tolera «carito», «karrito»…), CONFIRMAR/CANCELAR por voz, DETENER sin IA |

**SOLID:** cada módulo tiene una responsabilidad (SRP). Para agregar un proveedor se crea otra clase
`Proveedor` y se registra, sin modificar el endpoint (OCP). El endpoint depende de la interfaz `Proveedor` y
el controlador depende de un adaptador `enviar()`, no de `fetch` (DIP).

```
practica-5-3-ia-iot/
├── index.html                  redirige a frontend/ (GitHub Pages desde main / root)
├── _config.yml                 Pages publica solo el frontend (excluye backend/, tests/, docs/)
├── frontend/
│   ├── index.html · css/styles.css · assets/favicon.svg
│   └── js/ app.js · audio-manager.js · ai-client.js · command-controller.js · api-client.js · ws-client.js · config.js · ui.js
├── backend/
│   ├── main.py · providers.py · schemas.py · audio.py · probar_proveedores.py
│   ├── requirements.txt · .env.example
│   ├── deploy/ instalar_servicio_voz.ps1 · funciones_voz.ps1
│   └── tests/ (pytest)
├── tests/ (node --test y pruebas funcionales con Playwright)
└── docs/INTEGRACION_CONTROL.md
```

## 2. Contratos reales usados (sin cambios en las 21 APIs)

| Método y ruta | Autenticación | Uso | Respuestas |
|---|---|---|---|
| `POST /auth/login` (form) | — | sesión de cuenta | 200 `{access_token, rol, expira_en_segundos}` · 401 |
| `POST /invitados/sesiones` `{id_vehiculo}` | — | prueba de 3 min | 201 · 409 unidad ocupada |
| `GET /auth/yo` | Bearer | el servicio de voz valida el token | 200 · 401 |
| `GET /vehiculos/{id}/comandos` | Bearer | catálogo real | 200 `[{nombre, codigo, activo}]` · 403 |
| `POST /vehiculos/{id}/movimientos` `{codigo, duracion_ms, origen:"VOZ"}` | Bearer | enviar UNA orden | 200 `{id_evento, comando, codigo, timestamp, clientes_notificados}` · 401/403/409/422 |
| `GET /health` · `GET /health/db` | — | indicadores API y RDS | 200 · 503 |
| `WSS /ws/vehiculos/{id}?token=` | token | eventos | `estado_inicial`, `movimiento` (mismo `id_evento`), `acceso_revocado`… |

**Servicio auxiliar nuevo** (ruta propuesta, no forma parte de las 21 APIs):

| Método y ruta | Entrada | Salida |
|---|---|---|
| `GET /ia/voice/health` | — | proveedores configurados (sin claves), límites |
| `POST /ia/voice/interpret` | Bearer + multipart: `proveedor`, `id_vehiculo`, `audio` (o `texto` de prueba), `duracion_ms`, `palabra_clave` | `{valido, transcripcion, codigo, codigo_numero, duracion_ms, motivo, intencion, activacion, proveedor, modelo, entrada, latencia_ms, id_solicitud}` · `intencion`: COMANDO, CONFIRMAR, CANCELAR o IGNORADO |

Errores: `401 SIN_SESION/SESION_INVALIDA` · `413 AUDIO_GRANDE/AUDIO_LARGO` · `415 MIME_NO_PERMITIDO` ·
`422 ENTRADA_INVALIDA/AUDIO_*` · `429 CUOTA_AGOTADA` (proveedor) o `LIMITE_LOCAL` (20/min y 600/día por usuario) ·
`502 JSON_INVALIDO/ERROR_IA` · `503 PROVEEDOR_NO_CONFIGURADO` · `504 TIMEOUT_IA`.

## 3. Frases y códigos reales del catálogo

Siempre «Carrito, …» al inicio (excepto para detener).

| Di, por ejemplo… | Comando | Código |
|---|---|---|
| «avanza», «sigue derecho», «lo contrario de retroceder» | `AVANZAR` | 1 |
| «retrocede», «échate para atrás», «haz lo contrario de avanzar» | `RETROCEDER` | 2 |
| «gira a la izquierda», «da vuelta a la izquierda» | `GIRAR_IZQUIERDA` | 3 |
| «gira a la derecha», «dale vuelta para la derecha» | `GIRAR_DERECHA` | 4 |
| «sube el brazo», «alza la garra», «lo contrario de bajar el brazo» | `SUBIR_BRAZO` | 5 |
| «baja el brazo», «lo opuesto a subir el brazo» | `BAJAR_BRAZO` | 6 |
| «mueve la cabina a la izquierda» | `MOVER_IZQUIERDA` | 7 |
| «mueve la cabina a la derecha» | `MOVER_DERECHA` | 8 |
| «detente», «alto», «párale», «quieto», «ya no te muevas», «no avances» | `DETENER` | 9 |
| «enciende las luces», «pon las luces» | `LUCES` | 10 |
| «toca la bocina», «pítale», «suena el claxon» | `BOCINA` | 11 |
| «cambia la velocidad», «más rápido» | `VELOCIDAD` | 12 |

`DEMO_CONTROL` (13) no se controla por voz. Duración simulada: 700 ms (500 con «un poco», 1000 con «más»
«bastante» o «mucho»), siempre dentro de **500–1000 ms**. Una **negación nunca genera movimiento**: se
convierte en DETENER («ya no avances») o se rechaza. Se **rechazan** órdenes múltiples («avanza y luego gira»,
«sube y baja el brazo»), frases ambiguas («muévete»), conversación, silencio y códigos inventados.

## 4. Seguridad y estados

Estados: **DESARMADO** (inicial, modo local) → **LISTO** (envío a AWS habilitado) → **GRABANDO** →
**INTERPRETANDO** → **PROPUESTA** → **CONFIRMADO**; ante fallo, **ERROR**.

- La IA **solo propone**. El servidor y el navegador validan por separado: JSON estricto, catálogo real,
  código numérico coincidente y rango de duración. Nunca se aceptan rutas, SQL ni código generados por IA.
- Cada propuesta vigente requiere confirmación explícita (**Confirmar** o «Carrito, confirma») y caduca a los
  20 s. Una confirmación = una orden. Las frases sin «Carrito» se ignoran y no cambian la propuesta.
  Solo hay un movimiento activo a la vez.
- **DETENER** (botón, tecla Esc o botón flotante en el teléfono) no pasa por la IA: se envía directo, cancela
  propuestas e ignora respuestas tardías. Si la IA propone DETENER, se ejecuta sin confirmación.
- Error de IA, 429, timeout, JSON inválido, caída de WSS o fallo REST → se invalida la propuesta, se desarma
  (ERROR) y se intenta DETENER **solo si REST sigue accesible**. No hay reenvíos ni rearme automático:
  hay que pulsar **Rearmar** y volver a habilitar el envío.
- Ocultar la página o cambiar de modo o de proveedor cancela la grabación y las propuestas.
- El silencio se detecta en el servidor (ventana de 50 ms más fuerte < −42 dBFS) **sin consultar a la IA**.
  Con Groq, Whisper transcribe primero y la palabra de activación, «confirma», «cancela» y DETENER se
  resuelven **sin llamar al modelo de chat** (ahorra cuota).

**Lista de verificación**

- [x] Claves de Gemini/Groq solo en `backend/.env` en EC2 (`.gitignore`); `.env.example` sin valores.
- [x] `.env` en el servidor legible solo por Administradores y SYSTEM.
- [x] HTTPS/WSS en todo; CSP en la página; sin contenido mixto.
- [x] El servicio escucha en 127.0.0.1:8001; solo Caddy lo publica bajo `/ia` (no se abre ningún puerto).
- [x] Autenticación con el mismo JWT de la API (validado con `GET /auth/yo`); el catálogo se lee con ese token.
- [x] CORS solo para `https://ximena1906.github.io` (y localhost en desarrollo); CORS no se usa como autenticación.
- [x] Límite de 20 interpretaciones por minuto y 600 por día por usuario; 4 simultáneas en total.
- [x] Audio: ≤ 2 MB (también en Caddy: cuerpo ≤ 3 MB), ≤ 8 s medidos en el servidor, MIME y firma reales.
- [x] El audio y la transcripción no se guardan; el registro solo tiene actor, proveedor, código y latencia.
- [x] Todo texto remoto se muestra con `textContent`.
- [x] Aviso visible: la voz se envía al proveedor externo; no grabar a terceros.

## 5. Tutorial: las dos APIs de IA gratuitas

Ambos proveedores tienen **cuotas gratuitas limitadas**, sin uso ilimitado ni garantía de permanencia.
**No actives facturación ni planes de pago.** AWS puede generar costos aparte. Con un 429, la aplicación
informa «cuota agotada», se desarma y no reintenta: espera o cambia de proveedor.

### Google Gemini (audio directo al modelo)

1. Entra a https://aistudio.google.com/apikey con tu cuenta de Google.
2. **Create API key** → elige o crea un proyecto **sin facturación**. Copia la clave.
3. En AI Studio elige un modelo con **entrada de audio**, **salida JSON** y **nivel gratuito** en tu cuenta
   (por ejemplo, la familia *Flash-Lite* o *Flash*; revisa https://ai.google.dev/gemini-api/docs/pricing).
4. En el `.env` del servidor: `GEMINI_API_KEY=<tu clave>` y `GEMINI_MODEL=<id del modelo>`.

El adaptador llama a `client.models.generate_content(model, contents=[instrucción, Part.from_bytes(wav, "audio/wav")],
config=GenerateContentConfig(response_mime_type="application/json"))`.

### Groq (Whisper + modelo de chat)

1. Entra a https://console.groq.com/keys, crea una cuenta en **Free Plan** (no contrates Developer).
2. **Create API Key** y cópiala.
3. Verifica en https://console.groq.com/docs/models un modelo de chat gratuito que admita JSON y los límites en
   https://console.groq.com/docs/rate-limits.
4. En el `.env`: `GROQ_API_KEY=<tu clave>`, `GROQ_STT_MODEL=whisper-large-v3-turbo` y `GROQ_CHAT_MODEL=<modelo>`.

El adaptador transcribe con `client.audio.transcriptions.create(file=("voz.wav", wav), model, language="es")` y
luego interpreta con `client.chat.completions.create(..., response_format={"type": "json_object"})`.

> El navegador graba en webm/opus (Chrome, Android), mp4/aac (Safari, iOS) u ogg (Firefox). El servidor
> convierte siempre a **WAV 16 kHz mono** con FFmpeg (`imageio-ffmpeg`), formato que aceptan ambos proveedores.

## 6. Despliegue

### Servicio auxiliar en EC2 (Server2, Windows)

Por RDP, en PowerShell **como Administrador**:

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/Ximena1906/practica-5-3-ia-iot/main/backend/deploy/instalar_servicio_voz.ps1 -OutFile C:\instalar_servicio_voz.ps1
Set-ExecutionPolicy -Scope Process Bypass -Force
C:\instalar_servicio_voz.ps1 -Dominio carrito-ximena.duckdns.org
```

El script crea `C:\carrito_voz_ia` con su propio `.venv`, abre `.env` en el Bloc de notas para pegar la clave,
prueba el proveedor desde el servidor, registra el servicio **CarritoVozIA** (127.0.0.1:8001) y agrega a
`C:\caddy\Caddyfile` (con respaldo y validación) la ruta `/ia/*`. Verifica después
https://carrito-ximena.duckdns.org/ia/voice/health y https://carrito-ximena.duckdns.org/ia/docs.

> Si en el futuro se vuelve a ejecutar el instalador de la API principal, reescribe el Caddyfile: vuelve a
> ejecutar este script para restaurar la ruta `/ia`.

Instalación manual equivalente:

```powershell
cd C:\carrito_voz_ia
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
copy .env.example .env      # y escribe tu clave
python probar_proveedores.py
uvicorn main:app --host 127.0.0.1 --port 8001
```

```caddyfile
carrito-ximena.duckdns.org {
	handle_path /ia/* {
		request_body {
			max_size 3MB
		}
		reverse_proxy 127.0.0.1:8001
	}
	handle {
		reverse_proxy 127.0.0.1:8000
	}
}
```

### Frontend en GitHub Pages

Settings → Pages → *Deploy from a branch* → `main` / `/ (root)` → Save. `_config.yml` excluye `backend/`,
`tests/` y `docs/`, así que **solo se publica el frontend**; la raíz redirige a `frontend/`.
El origen `https://ximena1906.github.io` ya está autorizado en el CORS de la API y del servicio de voz.

### Desarrollo local

- Frontend: Live Server de VS Code en `frontend/` (localhost es contexto seguro para el micrófono).
- Backend: `cd backend`, entorno virtual propio, `uvicorn main:app --host 127.0.0.1 --port 8001`, Swagger en `/docs`.
- En el teléfono se necesita **HTTPS**: usa la URL de GitHub Pages.

## 7. Pruebas

| Conjunto | Comando | Resultado |
|---|---|---|
| Backend: JSON sintético, audio, palabra de activación, frases complejas, endpoint, adaptadores Gemini/Groq con un servidor falso | `cd backend && python -m pytest tests` | 167 aprobadas |
| Frontend: validación, estados, confirmación (botón y voz), frases ignoradas, STOP, cliente IA, MIME | `node --test tests/*.test.mjs` | 53 aprobadas |
| Escucha manos libres en Chrome (micrófono falso con frases, detección automática, «Carrito, confirma») | `python tests/funcionales/prueba_escucha_simulada.py` | aprobada |
| Funcionales A–E en Chrome (API local, cliente WSS externo) | `python tests/funcionales/pruebas_funcionales.py` | 61 aprobadas en la versión con botón Grabar; el guion ya está adaptado a la escucha manos libres |

Las pruebas funcionales automáticas usan un **proveedor simulado** (`IA_PROVEEDOR_SIMULADO=1`, solo en local) y
una copia local de la API y la base de datos. La prueba con **micrófono real y proveedor gratuito real**
(Gemini o Groq), y la comprobación en Postman, se hacen a mano desde el teléfono con la URL publicada.

Casos cubiertos: cada código del catálogo con frases equivalentes (propuesta → HTTP 200 → evento WSS externo con
el mismo `id_evento` y `origen: VOZ`); rechazo de negación, orden múltiple, ambigüedad, conversación, silencio y
código inventado; 429, timeout, JSON inválido, caída WSS y fallo REST con desarme, STOP y rearme manual;
DETENER con Esc; página oculta; permiso de micrófono denegado y navegador sin MediaRecorder (entrada de texto de
prueba); teléfono 390 px y escritorio sin desborde; foco visible con teclado.

## 8. Compatibilidad

| Plataforma | Grabación | Notas |
|---|---|---|
| Android · Chrome | `audio/webm;codecs=opus` | recomendado; mantén la pantalla encendida (al ocultar la página se cierra el micrófono) |
| iOS · Safari (14.3+) | `audio/mp4` (AAC) | acepta el permiso de micrófono al pulsar Grabar |
| Firefox | `audio/ogg;codecs=opus` | — |
| Escritorio | webm u ogg | sin micrófono: entrada de texto de prueba |

Requiere HTTPS (o localhost). Si se niega el permiso, se reactiva desde el candado de la barra de direcciones.

## 9. Integración futura

Ver [`docs/INTEGRACION_CONTROL.md`](docs/INTEGRACION_CONTROL.md): reutilización de módulos, adaptador de comandos
con el cliente REST de CONTROL, selección exclusiva de fuente (joystick, visión, sensores o voz) con STOP al
cambiar, y los requisitos antes de conectar el vehículo (watchdog en firmware y parada física independiente).
