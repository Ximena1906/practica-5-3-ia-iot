"""Validación y normalización del audio recibido (nunca se guarda en disco más de lo necesario).

- Tamaño máximo 2 MB, MIME permitido y firma real del archivo (no basta con el Content-Type).
- Se convierte en el servidor a WAV PCM 16 kHz mono con FFmpeg (incluido por imageio-ffmpeg),
  formato que aceptan Gemini y Whisper. El archivo temporal se borra siempre.
- Con el WAV se mide la duración real (máx. 8 s) y la energía: el silencio se rechaza
  SIN consultar a la IA (ahorra cuota).
"""
from __future__ import annotations

import io
import math
import os
import subprocess
import tempfile
import wave
from array import array
from dataclasses import dataclass

MAX_BYTES = 2 * 1024 * 1024
MAX_MS = 8000
TOLERANCIA_MS = 400            # MediaRecorder corta unos milisegundos después del límite
MIN_MS = 300
UMBRAL_SILENCIO_DBFS = -42.0   # la ventana de 50 ms más fuerte por debajo de esto = silencio

# MIME base permitido → extensión que se usa al pasar el archivo a FFmpeg
MIME_PERMITIDOS = {
    "audio/webm": ".webm", "video/webm": ".webm",
    "audio/ogg": ".ogg", "audio/opus": ".ogg",
    "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/aac": ".aac",
    "audio/mpeg": ".mp3", "audio/mp3": ".mp3",
    "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav",
}


class ErrorAudio(ValueError):
    def __init__(self, mensaje: str, codigo: str = "AUDIO_INVALIDO", http: int = 422):
        super().__init__(mensaje)
        self.codigo = codigo
        self.http = http


@dataclass(frozen=True)
class AudioNormalizado:
    wav: bytes
    duracion_ms: int
    nivel_dbfs: float
    mime_original: str
    bytes_original: int

    @property
    def silencio(self) -> bool:
        return self.nivel_dbfs < UMBRAL_SILENCIO_DBFS


def mime_base(content_type: str | None) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def firma_valida(datos: bytes, mime: str) -> bool:
    """Comprueba los bytes mágicos del contenedor declarado."""
    cab = datos[:16]
    if mime in ("audio/webm", "video/webm"):
        return cab.startswith(b"\x1a\x45\xdf\xa3")                     # EBML (Matroska/WebM)
    if mime in ("audio/ogg", "audio/opus"):
        return cab.startswith(b"OggS")
    if mime in ("audio/mp4", "audio/x-m4a"):
        return cab[4:8] == b"ftyp"
    if mime == "audio/aac":
        return cab[:2] in (b"\xff\xf1", b"\xff\xf9") or cab.startswith(b"ADIF")
    if mime in ("audio/mpeg", "audio/mp3"):
        return cab.startswith(b"ID3") or (len(cab) > 1 and cab[0] == 0xFF and cab[1] & 0xE0 == 0xE0)
    if mime in ("audio/wav", "audio/x-wav", "audio/wave"):
        return cab[:4] == b"RIFF" and cab[8:12] == b"WAVE"
    return False


def validar_entrada(datos: bytes, content_type: str | None, duracion_declarada_ms: int | None) -> str:
    """Validaciones previas a la conversión. Devuelve el MIME base."""
    if not datos:
        raise ErrorAudio("El audio está vacío (grabación incompleta).", "AUDIO_VACIO")
    if len(datos) > MAX_BYTES:
        raise ErrorAudio("El audio supera 2 MB.", "AUDIO_GRANDE", 413)
    mime = mime_base(content_type)
    if mime not in MIME_PERMITIDOS:
        raise ErrorAudio(f"Formato de audio no permitido: {mime or 'desconocido'}.", "MIME_NO_PERMITIDO", 415)
    if not firma_valida(datos, mime):
        raise ErrorAudio("El contenido no corresponde al formato declarado.", "MIME_NO_PERMITIDO", 415)
    if duracion_declarada_ms is not None and duracion_declarada_ms > MAX_MS + TOLERANCIA_MS:
        raise ErrorAudio("La grabación supera 8 s.", "AUDIO_LARGO", 413)
    return mime


def ruta_ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:  # pragma: no cover - depende del sistema
        raise ErrorAudio("FFmpeg no está disponible en el servidor.", "SERVIDOR_AUDIO", 500) from e


def a_wav(datos: bytes, mime: str, timeout_s: float = 10.0) -> bytes:
    """Convierte a WAV PCM s16 16 kHz mono. Usa un archivo temporal (MP4 necesita poder buscar)."""
    sufijo = MIME_PERMITIDOS[mime]
    fd, ruta = tempfile.mkstemp(prefix="voz_", suffix=sufijo)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
        cmd = [ruta_ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-i", ruta,
               "-t", f"{(MAX_MS + TOLERANCIA_MS) / 1000 + 0.5:.1f}",
               "-vn", "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", "-f", "wav", "pipe:1"]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout_s, check=False)
        except subprocess.TimeoutExpired as e:
            raise ErrorAudio("La conversión del audio tardó demasiado.", "AUDIO_INVALIDO") from e
        if r.returncode != 0 or len(r.stdout) < 44:
            raise ErrorAudio("No se pudo decodificar el audio (archivo dañado o incompleto).", "AUDIO_INVALIDO")
        return r.stdout
    finally:
        try:
            os.remove(ruta)
        except OSError:
            pass


def medir_wav(wav: bytes) -> tuple[int, float]:
    """Duración en ms y nivel RMS en dBFS de un WAV PCM 16 bits."""
    with wave.open(io.BytesIO(wav), "rb") as w:
        if w.getsampwidth() != 2:
            raise ErrorAudio("WAV inesperado tras la conversión.", "AUDIO_INVALIDO")
        n = w.getnframes()
        tasa = w.getframerate()
        canales = w.getnchannels()
        crudo = w.readframes(n)
    # FFmpeg escribe un tamaño de datos «indefinido» por la tubería; se calcula con los bytes leídos.
    muestras = array("h")
    muestras.frombytes(crudo[: len(crudo) - len(crudo) % 2])
    total = len(muestras) // max(1, canales)
    duracion_ms = int(total * 1000 / tasa) if tasa else 0
    if not muestras:
        return duracion_ms, -120.0
    # Nivel = la ventana de 50 ms más fuerte. Con escucha manos libres la grabación incluye silencio antes
    # y después de la frase; el promedio de todo el archivo la confundiría con silencio.
    ventana = max(1, int(tasa * canales * 0.05)) if tasa else len(muestras)
    rms = 0.0
    for i in range(0, len(muestras), ventana):
        trozo = muestras[i:i + ventana]
        rms = max(rms, math.sqrt(sum(m * m for m in trozo) / len(trozo)))
    dbfs = 20 * math.log10(rms / 32768) if rms > 0 else -120.0
    return duracion_ms, round(dbfs, 1)


def leer_wav_tolerante(wav: bytes) -> bytes:
    """Corrige el encabezado de un WAV enviado por tubería (tamaños 0xFFFFFFFF) para `wave`."""
    if len(wav) < 44 or wav[:4] != b"RIFF":
        return wav
    pos = 12
    while pos + 8 <= len(wav):
        cid = wav[pos:pos + 4]
        tam = int.from_bytes(wav[pos + 4:pos + 8], "little")
        if cid == b"data":
            real = len(wav) - (pos + 8)
            if tam != real:
                wav = wav[:pos + 4] + real.to_bytes(4, "little") + wav[pos + 8:]
                wav = wav[:4] + (len(wav) - 8).to_bytes(4, "little") + wav[8:]
            return wav
        pos += 8 + tam + (tam % 2)
    return wav


def normalizar_audio(datos: bytes, content_type: str | None, duracion_declarada_ms: int | None) -> AudioNormalizado:
    mime = validar_entrada(datos, content_type, duracion_declarada_ms)
    wav = leer_wav_tolerante(a_wav(datos, mime))
    duracion_ms, dbfs = medir_wav(wav)
    if duracion_ms > MAX_MS + TOLERANCIA_MS:
        raise ErrorAudio("La grabación supera 8 s.", "AUDIO_LARGO", 413)
    if duracion_ms < MIN_MS:
        raise ErrorAudio("Grabación demasiado corta (audio incompleto).", "AUDIO_CORTO")
    return AudioNormalizado(wav=wav, duracion_ms=duracion_ms, nivel_dbfs=dbfs, mime_original=mime, bytes_original=len(datos))
