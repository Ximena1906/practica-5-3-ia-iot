"""Pruebas funcionales A–E en Chrome real (Playwright) contra el entorno de pruebas local.

Requisitos: API principal en API_URL, servicio de voz con IA_PROVEEDOR_SIMULADO=1 e IA_TIMEOUT_S=2 en
IA_URL, y el frontend servido en APP_URL con config.js apuntando a ellos. Chrome usa un micrófono
falso (tono) para la Prueba A. Un cliente WebSocket independiente (no el navegador) verifica los eventos.

    APP_URL=http://localhost:5800/ API_URL=http://localhost:8000 WS_URL=ws://localhost:8000 \
    USUARIO=... CLAVE=... python tests/funcionales/pruebas_funcionales.py

Con proveedores reales (Gemini/Groq) estas pruebas se repiten a mano con el micrófono del teléfono.
"""
import asyncio
import json
import os
import sys
import urllib.parse
import urllib.request

import websockets
from playwright.async_api import async_playwright

APP = os.environ.get("APP_URL", "http://localhost:5800/")
API = os.environ.get("API_URL", "http://localhost:8000")
WS = os.environ.get("WS_URL", "ws://localhost:8000")
USUARIO = os.environ["USUARIO"]
CLAVE = os.environ["CLAVE"]
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")

resultados = []


def registrar(nombre, ok, detalle=""):
    resultados.append((nombre, ok))
    print(f"{'APROBADO' if ok else 'FALLÓ   '} {nombre}{': ' + detalle if detalle else ''}", flush=True)


def token_api():
    datos = urllib.parse.urlencode({"username": USUARIO, "password": CLAVE}).encode()
    with urllib.request.urlopen(urllib.request.Request(f"{API}/auth/login", data=datos)) as r:
        return json.load(r)["access_token"]


class ClienteWsExterno:
    """Cliente WSS independiente del navegador (equivalente a Postman)."""

    def __init__(self):
        self.eventos = []
        self.tarea = None

    async def iniciar(self):
        url = f"{WS}/ws/vehiculos/1?token={token_api()}"
        listo = asyncio.Event()

        async def bucle():
            async with websockets.connect(url) as ws:
                listo.set()
                async for m in ws:
                    self.eventos.append(json.loads(m))
        self.tarea = asyncio.create_task(bucle())
        await asyncio.wait_for(listo.wait(), 5)

    def movimientos(self):
        return [e for e in self.eventos if e.get("tipo") == "movimiento"]


async def estado(p):
    return (await p.inner_text("#estado-control")).strip()


async def esperar_estado(p, *estados, ms=8000):
    lista = json.dumps(list(estados))
    await p.wait_for_function(f"{lista}.includes(document.getElementById('estado-control').textContent.trim())", timeout=ms)
    return await estado(p)


async def interpretar(p, frase):
    if not await p.eval_on_selector("#caja-texto", "e => e.open"):
        await p.click("#caja-texto summary")
    await p.fill("#texto-prueba", frase)
    await p.click("#btn-texto")
    await p.wait_for_function("document.getElementById('estado-control').textContent.trim() !== 'INTERPRETANDO'", timeout=8000)
    await p.wait_for_timeout(150)
    return await estado(p)


async def iniciar_sesion(p):
    await p.click("#btn-sesion")
    await p.fill("#sesion-usuario", USUARIO)
    await p.fill("#sesion-clave", CLAVE)
    await p.click("#btn-sesion-entrar")
    await p.wait_for_function("document.querySelector('#ind-wss').dataset.estado === 'ok'", timeout=8000)
    await p.wait_for_function("!document.getElementById('sw-envio').disabled", timeout=20000)


async def habilitar(p):
    if not await p.is_checked("#sw-envio"):
        await p.click("label[for=sw-envio]")
    await esperar_estado(p, "LISTO")


async def principal():
    externo = ClienteWsExterno()
    await externo.iniciar()
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(executable_path=CHROME, args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"])
        ctx = await nav.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True)
        p = await ctx.new_page()
        errores_consola = []
        p.on("console", lambda m: errores_consola.append(m.text) if m.type == "error" else None)
        envios = []
        p.on("request", lambda r: envios.append(json.loads(r.post_data or "{}")) if r.url.endswith("/movimientos") and r.method == "POST" else None)

        await p.goto(APP)
        await p.wait_for_function("document.querySelector('#ind-ia').dataset.estado === 'ok'", timeout=10000)
        registrar("[A] Inicio DESARMADO en modo local", await estado(p) == "DESARMADO" and not await p.is_checked("#sw-envio"))
        ind = {k: await p.get_attribute(f"#ind-{k}", "data-estado") for k in ("ia", "api", "rds", "wss")}
        registrar("[A] Indicadores reales IA/API/RDS/WSS", ind == {"ia": "ok", "api": "ok", "rds": "ok", "wss": "inactivo"}, str(ind))
        opciones = await p.eval_on_selector_all("#sel-proveedor option", "os => os.map(o => [o.value, o.disabled])")
        registrar("[A] Selector de proveedor: Gemini/Groq sin clave deshabilitados", ["gemini", True] in opciones and ["groq", True] in opciones and ["simulado", False] in opciones, str(opciones))
        registrar("[A] Grabar deshabilitado sin sesión", await p.is_disabled("#btn-grabar"))

        await iniciar_sesion(p)
        codigos = await p.eval_on_selector_all("#frases-cuerpo tr td:nth-child(3)", "tds => tds.map(t => t.textContent)")
        registrar("[B] Tabla de frases con códigos reales del catálogo", codigos == [str(i) for i in range(1, 13)], ",".join(codigos))

        # ---------------- Prueba A: micrófono real (falso de Chrome), grabación y propuesta en modo local
        await p.click("#btn-grabar")
        await esperar_estado(p, "GRABANDO")
        await p.wait_for_timeout(1500)
        onda = await p.evaluate("(() => { const c = document.getElementById('onda'); const d = c.getContext('2d').getImageData(0,0,c.width,c.height).data; let n=0; for (let i=3;i<d.length;i+=4) if (d[i]) n++; return n; })()")
        registrar("[A] Onda de audio dibujada mientras graba", onda > 500, f"{onda} píxeles")
        await p.click("#btn-finalizar")
        e = await esperar_estado(p, "PROPUESTA", "DESARMADO", "ERROR", ms=10000)
        transcripcion = await p.inner_text("#p-transcripcion")
        registrar("[A] Grabación → servicio IA → propuesta AVANZAR", e == "PROPUESTA" and "AVANZAR" in await p.inner_text("#p-intencion"), f"{e} {transcripcion}")
        pistas = await p.evaluate("navigator.mediaDevices ? 'ok' : 'x'")
        antes = len(envios)
        await p.click("#btn-confirmar")
        await esperar_estado(p, "CONFIRMADO")
        await p.wait_for_timeout(300)
        registrar("[A] Confirmación en modo local se SIMULA (sin HTTP)", len(envios) == antes and "SIMULADO" in await p.inner_text("#cad-http"))
        await esperar_estado(p, "DESARMADO", ms=3000)

        # Límite de 8 s: se detiene sola
        await p.click("#btn-grabar")
        await esperar_estado(p, "GRABANDO")
        await esperar_estado(p, "INTERPRETANDO", "PROPUESTA", ms=10000)
        log = await p.inner_text("#consola")
        registrar("[A] La grabación se detiene sola a los 8 s", "se detuvo sola a los 8 s" in log)
        await esperar_estado(p, "PROPUESTA", "DESARMADO", ms=8000)
        await p.click("#btn-cancelar-propuesta")

        # Cancelar grabación
        await p.click("#btn-grabar")
        await esperar_estado(p, "GRABANDO")
        await p.click("#btn-cancelar-grabacion")
        e = await esperar_estado(p, "DESARMADO")
        registrar("[A] Cancelar grabación descarta el audio", e == "DESARMADO" and not await p.is_disabled("#btn-grabar"))

        # ---------------- Prueba B: cada código del catálogo con frases equivalentes, HTTP y WSS externo
        await habilitar(p)
        frases = [("avanza", "AVANZAR"), ("echa reversa", "RETROCEDER"), ("voltea a la izquierda", "GIRAR_IZQUIERDA"),
                  ("gira a la derecha", "GIRAR_DERECHA"), ("levanta la pala", "SUBIR_BRAZO"), ("baja el brazo", "BAJAR_BRAZO"),
                  ("mueve la cabina a la izquierda", "MOVER_IZQUIERDA"), ("mueve la cabina a la derecha", "MOVER_DERECHA"),
                  ("enciende las luces", "LUCES"), ("toca la bocina", "BOCINA"), ("cambia la velocidad", "VELOCIDAD"), ("detente", "DETENER")]
        for frase, comando in frases:
            n_ext = len(externo.movimientos())
            n_http = len(envios)
            e = await interpretar(p, frase)
            if comando != "DETENER":
                ok_prop = e == "PROPUESTA" and await p.inner_text("#p-intencion") == comando
                await p.wait_for_timeout(100)
                registrar(f"[B] «{frase}» sin confirmar no envía", len(envios) == n_http)
                await p.click("#btn-confirmar")
            else:
                ok_prop = True
            await p.wait_for_function(f"document.getElementById('cad-correlacion').textContent.includes('{comando}')", timeout=6000)
            for _ in range(30):
                if len(externo.movimientos()) > n_ext:
                    break
                await asyncio.sleep(0.1)
            ev = externo.movimientos()[-1] if len(externo.movimientos()) > n_ext else {}
            correl = await p.inner_text("#cad-correlacion")
            ok = ok_prop and len(envios) == n_http + 1 and ev.get("comando") == comando and ev.get("origen") == "VOZ" and "✓ Mismo id_evento" in correl
            registrar(f"[B] «{frase}» → {comando}: propuesta, HTTP y WSS externo", ok,
                      f"código {ev.get('codigo')} · origen {ev.get('origen')} · id {str(ev.get('id_evento'))[:8]}")
            await esperar_estado(p, "LISTO", ms=3000)
        lat = [await p.inner_text(f"#lat-{k}") for k in ("ia", "http", "wss")]
        registrar("[B] Latencias IA, HTTP y HTTP→WSS visibles", all(x.endswith("ms") for x in lat), " / ".join(lat))
        registrar("[B] DETENER por voz se ejecutó sin confirmación", envios[-1].get("codigo") == 9)

        # Un movimiento activo: no se confirma otro hasta que termine
        await interpretar(p, "avanza bastante")
        await p.click("#btn-confirmar")
        await esperar_estado(p, "CONFIRMADO")
        dur = envios[-1].get("duracion_ms")
        await p.click("#btn-grabar")
        registrar("[B] Duración simulada acotada 500–1000 ms", dur == 1000, f"{dur} ms")
        await p.click("#btn-cancelar-grabacion")
        await esperar_estado(p, "LISTO", ms=3000)

        # ---------------- Prueba C: rechazos sin movimiento
        for frase in ["no avances", "avanza y gira a la derecha", "hola, ¿cómo estás?", "muévete", "teletransportate", "  ."]:
            n = len(envios)
            e = await interpretar(p, frase)
            motivo = await p.inner_text("#p-motivo")
            registrar(f"[C] Rechazo sin movimiento: «{frase.strip() or '(vacío)'}»", e == "LISTO" and len(envios) == n, motivo[:70])
        # Silencio con el micrófono: se prueba en el backend (pytest) y con el teléfono.

        # ---------------- Prueba D: fallos → desarme, STOP directo si REST responde, sin reenvío
        for frase, codigo in [("__429__", "CUOTA_AGOTADA"), ("__json__", "JSON_INVALIDO"), ("__timeout__", "TIMEOUT_IA")]:
            await habilitar(p)
            n = len(envios)
            e = await interpretar(p, frase)
            stop = len(envios) == n + 1 and envios[-1].get("codigo") == 9
            registrar(f"[D] {codigo}: ERROR, desarme y STOP directo", e == "ERROR" and not await p.is_checked("#sw-envio") and stop,
                      (await p.inner_text("#cad-propuesta"))[:60])
            registrar(f"[D] {codigo}: sin rearme no se puede habilitar ni grabar", await p.is_disabled("#sw-envio") and await p.is_disabled("#btn-grabar"))
            await p.click("#btn-rearmar")
            await esperar_estado(p, "DESARMADO")
        registrar("[D] Recuperación manual (Rearmar → DESARMADO, modo local)", await estado(p) == "DESARMADO" and not await p.is_checked("#sw-envio"))

        # Pérdida de WSS
        await habilitar(p)
        await interpretar(p, "avanza")
        await p.click("#btn-caida-wss")
        e = await esperar_estado(p, "ERROR", ms=4000)
        registrar("[D] Caída WSS: propuesta invalidada y desarme", e == "ERROR" and await p.is_disabled("#btn-confirmar"))
        await p.wait_for_function("document.querySelector('#ind-wss').dataset.estado === 'ok'", timeout=15000)
        await p.wait_for_timeout(500)
        registrar("[D] WSS reconecta pero NO rearma ni reenvía", await estado(p) == "ERROR" and not await p.is_checked("#sw-envio"))
        await p.click("#btn-rearmar")

        # Fallo REST (HTTP 500 en /movimientos)
        await habilitar(p)
        await interpretar(p, "gira a la izquierda")

        async def falla(ruta):
            await ruta.fulfill(status=500, content_type="application/json", body='{"detail":"falla simulada"}')
        await p.route("**/movimientos", falla)
        n = len(envios)
        await p.click("#btn-confirmar")
        e = await esperar_estado(p, "ERROR", ms=4000)
        await p.wait_for_timeout(300)
        registrar("[D] Fallo REST: ERROR e intento de STOP", e == "ERROR" and len(envios) == n + 2 and envios[-1].get("codigo") == 9)
        await p.unroute("**/movimientos")
        await p.click("#btn-rearmar")

        # DETENER directo (Esc) con propuesta pendiente
        await habilitar(p)
        await interpretar(p, "sube el brazo")
        n = len(envios)
        await p.keyboard.press("Escape")
        await p.wait_for_timeout(400)
        registrar("[D] Esc = DETENER directo sin IA; cancela la propuesta", len(envios) == n + 1 and envios[-1].get("codigo") == 9
                  and await estado(p) == "LISTO" and await p.inner_text("#p-intencion") == "—")

        # Página oculta
        await interpretar(p, "baja el brazo")
        await p.evaluate("Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'}); document.dispatchEvent(new Event('visibilitychange'))")
        await p.wait_for_timeout(300)
        registrar("[D] Página oculta: cancela la propuesta, desarma y envía STOP", await estado(p) == "DESARMADO" and not await p.is_checked("#sw-envio")
                  and envios[-1].get("codigo") == 9)
        await p.evaluate("delete document.visibilityState")

        # Accesibilidad: foco visible en DETENER con teclado
        await p.focus("#btn-sesion")
        for _ in range(60):                                   # se llega con Tab, como lo haría una persona
            if await p.evaluate("document.activeElement?.id") == "btn-detener":
                break
            await p.keyboard.press("Tab")
        borde = await p.eval_on_selector("#btn-detener", "e => getComputedStyle(e).outlineStyle")
        registrar("[E] DETENER accesible con teclado y foco visible", borde == "solid", borde)
        desborde = await p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        registrar("[E] Escritorio 1440×900 sin desborde", desborde == 0, f"{desborde}px")
        await p.screenshot(path="/tmp/cap53_escritorio.png", full_page=True)

        # ---------------- Prueba E: teléfono, permisos y navegador sin grabación
        movil = await nav.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, bypass_csp=True)
        pm = await movil.new_page()
        await pm.goto(APP)
        await pm.wait_for_timeout(1200)
        d = await pm.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        registrar("[E] Teléfono 390×844 sin desborde horizontal", d == 0, f"{d}px")
        await pm.screenshot(path="/tmp/cap53_movil.png", full_page=True)
        await movil.close()

        nav2 = await pw.chromium.launch(executable_path=CHROME, args=["--deny-permission-prompts"])
        ctx2 = await nav2.new_context(bypass_csp=True)
        p2 = await ctx2.new_page()
        await p2.goto(APP)
        await iniciar_sesion(p2)
        await p2.click("#btn-grabar")
        await p2.wait_for_selector("#mic-aviso:not([hidden])", timeout=6000)
        aviso = await p2.inner_text("#mic-aviso")
        registrar("[E] Permiso de micrófono denegado: aviso y entrada de texto de prueba", await p2.eval_on_selector("#caja-texto", "e => e.open")
                  and await estado(p2) == "DESARMADO", aviso[:60])
        e = await interpretar(p2, "gira a la derecha")
        registrar("[E] Entrada de texto de prueba funciona sin micrófono", e == "PROPUESTA")
        await ctx2.close()

        ctx3 = await nav2.new_context(bypass_csp=True)
        await ctx3.add_init_script("delete window.MediaRecorder")
        p3 = await ctx3.new_page()
        await p3.goto(APP)
        await p3.wait_for_timeout(800)
        registrar("[E] Navegador sin MediaRecorder: aviso y texto de prueba", not await p3.is_hidden("#mic-aviso") and await p3.eval_on_selector("#caja-texto", "e => e.open"))
        await nav2.close()

        filtrados = [m for m in errores_consola if "500" not in m and "Failed to load resource" not in m]
        registrar("[E] Consola del navegador sin errores (excepto el 500 provocado)", not filtrados, str(filtrados[:3]))
        await nav.close()

    externo.tarea.cancel()
    aprobadas = sum(1 for _, ok in resultados if ok)
    print(f"\n{aprobadas}/{len(resultados)} aprobadas")
    return aprobadas == len(resultados)


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(principal()) else 1)
