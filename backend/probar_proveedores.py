"""Prueba cada proveedor configurado DESDE EL SERVIDOR (nunca desde GitHub Pages).

    .venv\\Scripts\\python probar_proveedores.py

Envía una frase de texto y un audio corto sintético a cada proveedor con clave en .env y muestra
el JSON validado. No imprime claves. Un 429 se informa como cuota agotada (no se activan pagos).
"""
import io
import math
import sys
import time
import wave
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

from providers import ErrorProveedor, construir_instruccion, registro  # noqa: E402
from schemas import ErrorJsonIA, analizar_json, catalogo_voz, validar_propuesta  # noqa: E402

CATALOGO = [{"nombre": n, "codigo": i, "activo": True, "descripcion": n.replace("_", " ").lower()} for i, n in enumerate(
    ["AVANZAR", "RETROCEDER", "GIRAR_IZQUIERDA", "GIRAR_DERECHA", "SUBIR_BRAZO", "BAJAR_BRAZO", "MOVER_IZQUIERDA",
     "MOVER_DERECHA", "DETENER", "LUCES", "BOCINA", "VELOCIDAD"], start=1)]


def tono(segundos=1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(int(0.2 * 32767 * math.sin(2 * math.pi * 440 * i / 16000)).to_bytes(2, "little", signed=True)
                               for i in range(int(16000 * segundos))))
    return buf.getvalue()


def main() -> int:
    permitidos = catalogo_voz(CATALOGO)
    instruccion = construir_instruccion(permitidos)
    configurados = [p for p in registro().values() if p.configurado and p.id != "simulado"]
    if not configurados:
        print("[X] Ningún proveedor configurado: escribe GEMINI_API_KEY o GROQ_API_KEY en .env")
        return 1
    ok = True
    for p in configurados:
        print(f"\n== {p.nombre} · {p.modelo}")
        casos = [("texto «gira a la derecha»", True, lambda: p.interpretar_texto("gira a la derecha", instruccion, 20)),
                 ("texto «no avances»", False, lambda: p.interpretar_texto("no avances", instruccion, 20)),
                 ("audio de 1 s con un tono, sin voz", False, lambda: p.interpretar_audio(tono(), instruccion, 20))]
        for nombre, esperado, llamada in casos:
            inicio = time.monotonic()
            try:
                crudo = llamada()
                stt = crudo.transcripcion_stt if "audio" in nombre else nombre.split("«")[1].split("»")[0] if "«" in nombre else None
                r = validar_propuesta(analizar_json(crudo.json_texto), permitidos, stt)
                ms = int((time.monotonic() - inicio) * 1000)
                marca = "OK" if r["valido"] == esperado else "REVISA"
                print(f"  [{marca}] {nombre} (esperado: {'aceptar' if esperado else 'rechazar'}): valido={r['valido']} codigo={r['codigo']} duracion={r['duracion_ms']} "
                      f"motivo={r['motivo']!r} · {ms} ms")
            except ErrorProveedor as e:
                ok = False
                print(f"  [X] {nombre}: {e.codigo} · {e.mensaje}")
            except ErrorJsonIA as e:
                ok = False
                print(f"  [X] {nombre}: JSON inválido · {e}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
