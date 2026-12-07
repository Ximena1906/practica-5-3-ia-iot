"""Utilidades de prueba: audio sintético, API principal simulada y servidor falso de Gemini/Groq."""
import io
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.environ.setdefault("IA_PROVEEDOR_SIMULADO", "1")
os.environ.setdefault("ROOT_PATH", "")

CATALOGO = [
    {"id_comando": i, "id_vehiculo": 1, "nombre": n, "codigo": i, "descripcion": d, "activo": True}
    for i, (n, d) in enumerate([
        ("AVANZAR", "Desplazamiento hacia adelante (W)"), ("RETROCEDER", "Desplazamiento hacia atras (S)"),
        ("GIRAR_IZQUIERDA", "Giro sobre su eje a la izquierda"), ("GIRAR_DERECHA", "Giro sobre su eje a la derecha"),
        ("SUBIR_BRAZO", "Garra arriba"), ("BAJAR_BRAZO", "Garra abajo"),
        ("MOVER_IZQUIERDA", "Desplazamiento lateral a la izquierda sin girar"),
        ("MOVER_DERECHA", "Desplazamiento lateral a la derecha sin girar"), ("DETENER", "Detener todo"),
        ("LUCES", "Conmutar luces, pulso"), ("BOCINA", "Sonar bocina, pulso"), ("VELOCIDAD", "Cambiar velocidad, pulso"),
        ("DEMO_CONTROL", "Boton Demo del control remoto"),
    ], start=1)
]
TOKEN = "token-valido"


def wav_tono(segundos=1.0, amplitud=0.3, frecuencia=440, tasa=16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(tasa)
        n = int(segundos * tasa)
        w.writeframes(b"".join(int(amplitud * 32767 * math.sin(2 * math.pi * frecuencia * i / tasa)).to_bytes(2, "little", signed=True) for i in range(n)))
    return buf.getvalue()


def a_formato(wav: bytes, extension: str, codec_args: list[str]) -> bytes:
    ffmpeg = shutil.which("ffmpeg") or __import__("imageio_ffmpeg").get_ffmpeg_exe()
    r = subprocess.run([ffmpeg, "-loglevel", "error", "-f", "wav", "-i", "pipe:0", *codec_args, "-f", extension, "pipe:1"],
                       input=wav, capture_output=True, check=True)
    return r.stdout


@pytest.fixture(scope="session")
def webm_tono():
    return a_formato(wav_tono(1.2), "webm", ["-c:a", "libopus"])


@pytest.fixture(scope="session")
def webm_silencio():
    return a_formato(wav_tono(1.2, amplitud=0.0), "webm", ["-c:a", "libopus"])


def api_principal(peticion: httpx.Request) -> httpx.Response:
    """Imita /auth/yo y /vehiculos/{id}/comandos de la API real."""
    auth = peticion.headers.get("authorization", "")
    if auth != f"Bearer {TOKEN}":
        return httpx.Response(401, json={"detail": "Token inválido"})
    if peticion.url.path == "/auth/yo":
        return httpx.Response(200, json={"tipo": "admin", "id": 1, "nombre": "Admin", "usuario": "administrador", "id_vehiculo_invitado": None})
    if peticion.url.path == "/vehiculos/1/comandos":
        return httpx.Response(200, json=CATALOGO)
    if peticion.url.path.startswith("/vehiculos/"):
        return httpx.Response(403, json={"detail": "Sin acceso"})
    return httpx.Response(404)


@pytest.fixture()
def cliente(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    main.limitador = main.Limitador(1000, 10000)
    main.cache_actores = main.CacheTTL(60)
    main.cache_catalogos = main.CacheTTL(120)
    with TestClient(main.app) as c:
        main.app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(api_principal), base_url="http://api")
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        yield c


# ----------------------------------------------------------------- servidor falso de proveedores
class ServidorFalso:
    """Responde como Gemini (generateContent) y Groq (transcriptions / chat) y guarda las peticiones."""

    def __init__(self):
        self.peticiones = []
        self.respuesta_modelo = json.dumps({"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": 700, "motivo": None})
        self.transcripcion = "avanza un poco"
        self.status = 200
        padre = self

        class Manejador(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                largo = int(self.headers.get("Content-Length", 0))
                cuerpo = self.rfile.read(largo)
                padre.peticiones.append({"ruta": self.path, "cabeceras": dict(self.headers), "cuerpo": cuerpo})
                if padre.status != 200:
                    self._json(padre.status, {"error": {"code": padre.status, "message": "limite", "status": "RESOURCE_EXHAUSTED"}})
                    return
                if ":generateContent" in self.path:
                    self._json(200, {"candidates": [{"content": {"role": "model", "parts": [{"text": padre.respuesta_modelo}]}, "finishReason": "STOP"}]})
                elif self.path.endswith("/audio/transcriptions"):
                    self._json(200, {"text": padre.transcripcion})
                elif self.path.endswith("/chat/completions"):
                    self._json(200, {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                                     "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": padre.respuesta_modelo}}]})
                else:
                    self._json(404, {"error": "ruta"})

            def _json(self, status, datos):
                b = json.dumps(datos).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self.servidor.server_port}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def cerrar(self):
        self.servidor.shutdown()


@pytest.fixture()
def falso():
    s = ServidorFalso()
    yield s
    s.cerrar()
