"""Prueba en Chrome de la escucha manos libres, sin servidores: micrófono falso con dos «frases» y red simulada.

    cd frontend && (copia con config.js apuntando a https://mock.local) && python -m http.server 5900
    python tests/funcionales/prueba_escucha_simulada.py

Comprueba: sin botón Finalizar, detección automática de cada frase, envío de palabra_clave y audio,
propuesta → «Carrito, confirma» (confirmación por voz) → movimiento simulado en modo local.
"""
import asyncio, json, re
from playwright.async_api import async_playwright

CATALOGO = [{"id_comando": i, "nombre": n, "codigo": i, "activo": True, "descripcion": n} for i, n in enumerate(
    ["AVANZAR", "RETROCEDER", "GIRAR_IZQUIERDA", "GIRAR_DERECHA", "SUBIR_BRAZO", "BAJAR_BRAZO", "MOVER_IZQUIERDA",
     "MOVER_DERECHA", "DETENER", "LUCES", "BOCINA", "VELOCIDAD"], start=1)]
llamadas = []
REALES = []
import os
REAL = os.getenv("SERVICIO_REAL") == "1"
RESPUESTAS = [
    {"valido": True, "transcripcion": "Carrito, avanza", "codigo": "AVANZAR", "codigo_numero": 1, "duracion_ms": 700, "intencion": "COMANDO", "activacion": True},
    {"valido": False, "transcripcion": "Carrito, confirma", "codigo": None, "codigo_numero": None, "duracion_ms": None, "intencion": "CONFIRMAR", "activacion": True},
]
IGN = {"valido": False, "transcripcion": "", "codigo": None, "codigo_numero": None, "duracion_ms": None, "intencion": "IGNORADO", "activacion": False, "motivo": "sin palabra"}

async def red(route):
    url = route.request.url
    j = lambda d, st=200: route.fulfill(status=st, content_type="application/json", body=json.dumps(d), headers={"Access-Control-Allow-Origin": "*"})
    if url.endswith("/ia/voice/health"):
        prov = {"id": "simulado", "nombre": "Simulado", "configurado": True, "modelo": "reglas"} if REAL else {"id": "groq", "nombre": "Groq", "configurado": True, "modelo": "whisper"}
        return await j({"estado": "disponible", "proveedores": [prov]})
    if url.endswith("/ia/voice/interpret") and REAL:
        # Reenvía al servicio de voz real (proveedor simulado) para comprobar que decodifica el audio del navegador
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:8001/voice/interpret", data=route.request.post_data_buffer,
                                     headers={"Content-Type": route.request.headers["content-type"], "Authorization": "Bearer t"})
        with urllib.request.urlopen(req) as r:
            datos = json.load(r)
        llamadas.append(route.request.post_data_buffer)
        REALES.append(datos)
        return await j(datos)
    if url.endswith("/ia/voice/interpret"):
        cuerpo = route.request.post_data_buffer or b""
        llamadas.append(cuerpo)
        r = RESPUESTAS[len(llamadas) - 1] if len(llamadas) <= len(RESPUESTAS) else IGN
        return await j({**r, "proveedor": "groq", "modelo": "m", "entrada": "audio", "latencia_ms": 50, "id_solicitud": "x", "motivo": r.get("motivo")})
    if url.endswith("/health"): return await j({"estado": "disponible"})
    if url.endswith("/health/db"): return await j({"estado": "disponible", "latencia_ms": 3})
    if url.endswith("/auth/login"): return await j({"access_token": "t", "rol": "admin", "usuario": "prueba", "expira_en_segundos": 3600})
    if url.endswith("/comandos"): return await j(CATALOGO)
    return await route.fulfill(status=404, body="")

def crear_audio(ruta="/tmp/vad/frases.wav"):
    import math, os, wave
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tasa = 48000
    with wave.open(ruta, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(tasa)
        for seg, amp in [(1.5, 0), (1.2, 0.35), (2.5, 0), (1.0, 0.35), (4.0, 0)]:
            w.writeframes(b"".join(int(amp * 32767 * math.sin(2 * math.pi * 220 * i / tasa) * (0.6 + 0.4 * math.sin(2 * math.pi * 4 * i / tasa)))
                                   .to_bytes(2, "little", signed=True) for i in range(int(seg * tasa))))


async def main():
    crear_audio()
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--use-file-for-fake-audio-capture=/tmp/vad/frases.wav"])
        ctx = await nav.new_context(bypass_csp=True, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        await ctx.route("https://mock.local/**", red)
        await ctx.route("https://cdn.jsdelivr.net/**", lambda r: r.abort())
        p = await ctx.new_page()
        errores = []
        p.on("pageerror", lambda e: errores.append(str(e)))
        await p.goto("http://localhost:5900/")
        await p.click("#btn-sesion"); await p.fill("#sesion-usuario", "prueba"); await p.fill("#sesion-clave", "x"); await p.click("#btn-sesion-entrar")
        await p.wait_for_function("!document.getElementById('btn-escucha').disabled", timeout=10000)
        print("sin botón Finalizar:", await p.query_selector("#btn-finalizar") is None)
        await p.click("#btn-escucha")
        estados = []
        for _ in range(110):
            e = (await p.inner_text("#estado-control")).strip()
            if not estados or estados[-1] != e: estados.append(e)
            await p.wait_for_timeout(100)
        log = await p.inner_text("#consola")
        print("estados:", " → ".join(estados))
        print("llamadas a la IA:", len(llamadas), "| palabra_clave enviada:", all(b'name="palabra_clave"' in c and b"carrito" in c for c in llamadas),
              "| audio enviado:", all(b'name="audio"' in c for c in llamadas))
        print("frases detectadas:", log.count("Frase detectada"), "| confirmación por voz:", "Confirmación por voz" in log, "| LOCAL AVANZAR:", "LOCAL AVANZAR" in log)
        for l in [x for x in log.splitlines() if "Frase detectada" in x][:3]: print("  ", l)
        await p.click("#btn-escucha")
        if REAL: print("respuestas del servicio real:", [(d["intencion"], d["valido"], d["codigo"], d["transcripcion"]) for d in REALES])
        print("escucha pausada:", (await p.inner_text("#btn-escucha")).strip(), "| errores JS:", errores)
        await p.screenshot(path="/tmp/vad/movil.png", full_page=False)
        await nav.close()
asyncio.run(main())
