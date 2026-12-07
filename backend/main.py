"""Servicio auxiliar de IA para voz (práctica 5.3). NO forma parte de las 21 APIs.

Rutas (detrás de Caddy en https://<dominio>/ia/...):
  GET  /voice/health      → estado y proveedores configurados (sin claves).
  POST /voice/interpret   → multipart: proveedor, id_vehiculo, audio (≤2 MB, ≤8 s) o texto de prueba.
                            Devuelve una PROPUESTA validada. Nunca ejecuta movimientos.

Autenticación: el mismo JWT de la API principal (Authorization: Bearer). Se valida llamando a
GET /auth/yo de la API en 127.0.0.1:8000, y el catálogo permitido se lee de
GET /vehiculos/{id}/comandos con ese mismo token (la API decide si el actor puede usar la unidad).

Ejecutar (desarrollo):  uvicorn main:app --host 127.0.0.1 --port 8001
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

load_dotenv(Path(__file__).with_name(".env"))

import audio as audio_mod  # noqa: E402  (después de cargar .env)
from providers import ErrorProveedor, RespuestaInvalida, TiempoAgotado, construir_instruccion, registro  # noqa: E402
from schemas import (DURACION_DETENER_MS, DURACION_MAX_MS, DURACION_MIN_MS, ErrorJsonIA, PropuestaIA,  # noqa: E402
                     RespuestaInterpretacion, analizar_json, catalogo_voz, normalizar, validar_propuesta)
from activacion import PALABRA_VALIDA, Analisis, analizar  # noqa: E402

log = logging.getLogger("voz_ia")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def entero_env(nombre: str, defecto: int) -> int:
    try:
        return int(os.getenv(nombre, str(defecto)))
    except ValueError:
        return defecto


API_INTERNA = os.getenv("API_INTERNA_URL", "http://127.0.0.1:8000").rstrip("/")
CORS = [o.strip() for o in os.getenv("CORS_ORIGENES", "https://ximena1906.github.io,http://localhost:5500,http://127.0.0.1:5500").split(",") if o.strip()]
IA_TIMEOUT_S = float(os.getenv("IA_TIMEOUT_S", "15"))
LIMITE_MINUTO = entero_env("LIMITE_POR_MINUTO", 20)
LIMITE_DIA = entero_env("LIMITE_POR_DIA", 600)
MAX_TEXTO = 200
ROOT_PATH = os.getenv("ROOT_PATH", "")

PROVEEDORES = registro()


# ----------------------------------------------------------------- utilidades de estado en memoria
class CacheTTL:
    def __init__(self, ttl_s: float, maximo: int = 500):
        self.ttl, self.maximo, self._d = ttl_s, maximo, {}

    def obtener(self, clave):
        v = self._d.get(clave)
        if v and v[0] > time.monotonic():
            return v[1]
        self._d.pop(clave, None)
        return None

    def poner(self, clave, valor):
        if len(self._d) >= self.maximo:
            self._d.clear()
        self._d[clave] = (time.monotonic() + self.ttl, valor)


class Limitador:
    """Ventanas deslizantes por actor: N por minuto y M por día (protege la cuota gratuita)."""

    def __init__(self, por_minuto: int, por_dia: int):
        self.pm, self.pd, self._m, self._d = por_minuto, por_dia, {}, {}

    def permitir(self, clave: str) -> tuple[bool, int]:
        ahora = time.monotonic()
        m = self._m.setdefault(clave, deque())
        d = self._d.setdefault(clave, deque())
        while m and ahora - m[0] > 60:
            m.popleft()
        while d and ahora - d[0] > 86400:
            d.popleft()
        if len(m) >= self.pm:
            return False, int(60 - (ahora - m[0])) + 1
        if len(d) >= self.pd:
            return False, int(86400 - (ahora - d[0])) + 1
        m.append(ahora)
        d.append(ahora)
        return True, 0


cache_actores = CacheTTL(60)
cache_catalogos = CacheTTL(120)
limitador = Limitador(LIMITE_MINUTO, LIMITE_DIA)
concurrencia = asyncio.Semaphore(4)


class ErrorServicio(Exception):
    def __init__(self, http: int, codigo: str, mensaje: str, reintentar_s: int | None = None):
        super().__init__(mensaje)
        self.http, self.codigo, self.mensaje, self.reintentar_s = http, codigo, mensaje, reintentar_s


@asynccontextmanager
async def ciclo(app: FastAPI):
    app.state.http = httpx.AsyncClient(base_url=API_INTERNA, timeout=6.0)
    activos = [f"{p.id}={'sí' if p.configurado else 'no'}" for p in PROVEEDORES.values()]
    log.info("Servicio de voz listo · API interna %s · proveedores %s", API_INTERNA, ", ".join(activos))
    yield
    await app.state.http.aclose()


app = FastAPI(
    title="Carrito IoT · Servicio auxiliar de voz con IA",
    version="1.0.0",
    description="Interpreta instrucciones de voz en español y devuelve una **propuesta** validada contra el "
                "catálogo real. No ejecuta movimientos ni modifica las 21 APIs. Autorízate con el token de la API "
                "principal (botón *Authorize* → `Bearer <token>`).",
    root_path=ROOT_PATH,
    lifespan=ciclo,
)
app.add_middleware(CORSMiddleware, allow_origins=CORS, allow_methods=["GET", "POST"],
                   allow_headers=["Authorization", "Content-Type"], max_age=600)


@app.middleware("http")
async def cabeceras_seguras(request: Request, call_next):
    respuesta = await call_next(request)
    respuesta.headers.setdefault("X-Content-Type-Options", "nosniff")
    respuesta.headers.setdefault("Referrer-Policy", "no-referrer")
    respuesta.headers.setdefault("Cache-Control", "no-store")
    return respuesta


@app.exception_handler(ErrorServicio)
async def manejar_error_servicio(_: Request, e: ErrorServicio):
    cab = {"Retry-After": str(e.reintentar_s)} if e.reintentar_s else None
    return JSONResponse(status_code=e.http, content={"detail": e.mensaje, "codigo": e.codigo}, headers=cab)


# ----------------------------------------------------------------- autenticación y catálogo
def huella(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


portador = HTTPBearer(auto_error=False, description="Token JWT de la API principal (POST /auth/login o /invitados/sesiones)")


async def actor_actual(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(portador)) -> dict:
    if cred is None or cred.scheme.lower() != "bearer":
        raise ErrorServicio(401, "SIN_SESION", "Inicia sesión en la API principal y envía el token Bearer.")
    token = cred.credentials.strip()
    if not token or len(token) > 4096:
        raise ErrorServicio(401, "SIN_SESION", "Token inválido.")
    clave = huella(token)
    actor = cache_actores.obtener(clave)
    if actor is None:
        try:
            r = await request.app.state.http.get("/auth/yo", headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as e:
            raise ErrorServicio(503, "API_NO_DISPONIBLE", "No se pudo validar la sesión con la API principal.") from e
        if r.status_code in (401, 403):
            raise ErrorServicio(401, "SESION_INVALIDA", "Sesión vencida o inválida. Vuelve a iniciar sesión.")
        if r.status_code != 200:
            raise ErrorServicio(503, "API_NO_DISPONIBLE", f"La API principal respondió {r.status_code} al validar la sesión.")
        actor = r.json()
        if not isinstance(actor, dict) or "tipo" not in actor or "id" not in actor:
            raise ErrorServicio(503, "API_NO_DISPONIBLE", "Respuesta de identidad inesperada.")
        cache_actores.poner(clave, actor)
    return {**actor, "_token": token, "_clave": f"{actor['tipo']}:{actor['id']}"}


async def catalogo_permitido(request: Request, actor: dict, id_vehiculo: int):
    clave = (huella(actor["_token"]), id_vehiculo)
    permitidos = cache_catalogos.obtener(clave)
    if permitidos is not None:
        return permitidos
    try:
        r = await request.app.state.http.get(f"/vehiculos/{id_vehiculo}/comandos",
                                             headers={"Authorization": f"Bearer {actor['_token']}"})
    except httpx.HTTPError as e:
        raise ErrorServicio(503, "API_NO_DISPONIBLE", "No se pudo leer el catálogo real.") from e
    if r.status_code in (403, 404):
        raise ErrorServicio(r.status_code, "SIN_PERMISO", "No tienes acceso a esa unidad.")
    if r.status_code == 401:
        raise ErrorServicio(401, "SESION_INVALIDA", "Sesión vencida o inválida.")
    if r.status_code != 200 or not isinstance(r.json(), list):
        raise ErrorServicio(503, "API_NO_DISPONIBLE", "Catálogo no disponible.")
    permitidos = catalogo_voz(r.json())
    if not permitidos:
        raise ErrorServicio(503, "CATALOGO_VACIO", "La unidad no tiene comandos activos.")
    cache_catalogos.poner(clave, permitidos)
    return permitidos


# ----------------------------------------------------------------- rutas
@app.get("/voice/health", tags=["Salud"], summary="Estado del servicio de voz y proveedores configurados")
async def salud():
    return {
        "estado": "disponible",
        "servicio": "voz-ia",
        "proveedores": [{"id": p.id, "nombre": p.nombre, "configurado": p.configurado,
                         "modelo": p.modelo if p.configurado else None} for p in PROVEEDORES.values()],
        "limites": {"audio_max_bytes": audio_mod.MAX_BYTES, "audio_max_ms": audio_mod.MAX_MS,
                    "duracion_min_ms": DURACION_MIN_MS, "duracion_max_ms": DURACION_MAX_MS,
                    "solicitudes_por_minuto": LIMITE_MINUTO, "solicitudes_por_dia": LIMITE_DIA},
        "almacena_audio": False,
    }


@app.post("/voice/interpret", response_model=RespuestaInterpretacion, tags=["Voz"],
          summary="Interpretar una instrucción de voz (propuesta, no ejecuta)",
          responses={401: {"description": "Sin sesión"}, 413: {"description": "Audio > 2 MB u 8 s"},
                     415: {"description": "Formato no permitido"}, 422: {"description": "Entrada inválida"},
                     429: {"description": "Límite local o cuota del proveedor"}, 502: {"description": "Error o JSON inválido de la IA"},
                     503: {"description": "Proveedor no configurado o API no disponible"}, 504: {"description": "Tiempo agotado"}})
async def interpretar(
    request: Request,
    proveedor: str = Form(..., description="gemini o groq"),
    id_vehiculo: int = Form(..., ge=1, le=1_000_000),
    audio: UploadFile | None = File(default=None, description="Grabación (webm/ogg/mp4/mp3/wav), máx. 2 MB y 8 s"),
    duracion_ms: int | None = Form(default=None, ge=0, le=60_000, description="Duración medida por el navegador"),
    texto: str | None = Form(default=None, max_length=MAX_TEXTO, description="Entrada de texto de PRUEBA (sin micrófono)"),
    palabra_clave: str | None = Form(default=None, max_length=20, description="Palabra de activación exigida (p. ej. carrito)"),
    actor: dict = Depends(actor_actual),
):
    inicio = time.monotonic()
    id_solicitud = uuid.uuid4().hex[:12]
    prov = PROVEEDORES.get(proveedor)
    if prov is None:
        raise ErrorServicio(422, "PROVEEDOR_DESCONOCIDO", "Proveedor no válido.")
    if not prov.configurado:
        raise ErrorServicio(503, "PROVEEDOR_NO_CONFIGURADO", f"{prov.nombre} no está configurado en el servidor.")
    texto = (texto or "").strip()
    palabra = normalizar(palabra_clave or "")
    if palabra and not PALABRA_VALIDA.match(palabra):
        raise ErrorServicio(422, "ENTRADA_INVALIDA", "Palabra de activación no válida (3–20 letras).")
    if (audio is None) == (not texto):
        raise ErrorServicio(422, "ENTRADA_INVALIDA", "Envía audio o texto de prueba (uno de los dos).")

    # Lectura acotada del archivo (no se acepta más de 2 MB aunque el cliente mienta)
    datos = b""
    if audio is not None:
        datos = await audio.read(audio_mod.MAX_BYTES + 1)
        await audio.close()

    ok, espera = limitador.permitir(actor["_clave"])
    if not ok:
        raise ErrorServicio(429, "LIMITE_LOCAL", f"Demasiadas solicitudes. Intenta en {espera} s.", espera)
    permitidos = await catalogo_permitido(request, actor, id_vehiculo)

    base = {"proveedor": prov.id, "modelo": prov.modelo, "entrada": "audio" if audio is not None else "texto",
            "id_solicitud": id_solicitud}

    def responder(resultado: dict, intencion: str = "COMANDO", activacion: bool | None = None) -> RespuestaInterpretacion:
        lat = int((time.monotonic() - inicio) * 1000)
        log.info("solicitud=%s actor=%s proveedor=%s entrada=%s intencion=%s valido=%s codigo=%s %d ms", id_solicitud,
                 actor["_clave"], prov.id, base["entrada"], intencion, resultado["valido"], resultado.get("codigo"), lat)
        return RespuestaInterpretacion(**resultado, **base, intencion=intencion, activacion=activacion, latencia_ms=lat)

    def sin_comando(transcripcion: str, motivo: str | None, intencion: str, activacion: bool | None):
        return responder({"valido": False, "transcripcion": transcripcion[:400], "codigo": None, "codigo_numero": None,
                          "duracion_ms": None, "motivo": motivo}, intencion, activacion)

    def detener_directo(transcripcion: str, activacion: bool | None):
        cmd = permitidos.get("DETENER")
        if cmd is None:
            return sin_comando(transcripcion, "DETENER no está en el catálogo.", "COMANDO", activacion)
        return responder({"valido": True, "transcripcion": transcripcion[:400], "codigo": cmd.nombre, "codigo_numero": cmd.codigo,
                          "duracion_ms": DURACION_DETENER_MS, "motivo": "DETENER reconocido sin consultar a la IA."}, "COMANDO", activacion)

    def resolver_sin_ia(transcripcion: str, a: Analisis):
        """Palabra de activación, confirmar/cancelar y DETENER se resuelven sin gastar cuota."""
        if a.intencion == "IGNORADO":
            return sin_comando(transcripcion, a.motivo, "IGNORADO", a.activacion)
        if a.intencion in ("CONFIRMAR", "CANCELAR"):
            return sin_comando(transcripcion, None, a.intencion, a.activacion)
        if a.detener_directo:
            return detener_directo(transcripcion, a.activacion)
        return None

    async def llamar(funcion, *args):
        async with concurrencia:
            try:
                return await asyncio.wait_for(asyncio.to_thread(funcion, *args), timeout=IA_TIMEOUT_S + 3)
            except asyncio.TimeoutError as e:
                raise ErrorServicio(TiempoAgotado.http, TiempoAgotado.codigo, f"{prov.nombre} no respondió en {IA_TIMEOUT_S:.0f} s.") from e
            except ErrorProveedor as e:
                log.warning("solicitud=%s proveedor=%s error=%s", id_solicitud, prov.id, e.codigo)
                raise ErrorServicio(e.http, e.codigo, e.mensaje, 30 if e.http == 429 else None) from e

    def validar_json(crudo) -> PropuestaIA:
        try:
            return analizar_json(crudo.json_texto)
        except ErrorJsonIA as e:
            log.warning("solicitud=%s proveedor=%s JSON inválido", id_solicitud, prov.id)
            raise ErrorServicio(RespuestaInvalida.http, RespuestaInvalida.codigo, f"La IA devolvió un JSON inválido: {e}") from e

    wav = None
    if audio is not None:
        try:
            norm = await asyncio.to_thread(audio_mod.normalizar_audio, datos, audio.content_type, duracion_ms)
        except audio_mod.ErrorAudio as e:
            raise ErrorServicio(e.http, e.codigo, str(e)) from e
        finally:
            datos = b""                                    # no se conserva el audio original
        if norm.silencio:
            return sin_comando("", f"Silencio o voz muy baja ({norm.nivel_dbfs} dBFS); no se consultó a la IA.",
                               "IGNORADO" if palabra else "COMANDO", False if palabra else None)
        wav = norm.wav

    instruccion = construir_instruccion(permitidos)
    try:
        # 1) Texto: de la entrada de prueba o de la transcripción (Whisper) cuando el proveedor la separa.
        transcripcion = texto
        if wav is not None:
            stt = await llamar(prov.transcribir, wav, IA_TIMEOUT_S)
            if stt is not None:
                transcripcion = stt
                if not stt:
                    return sin_comando("", "No se reconoció voz.", "IGNORADO" if palabra else "COMANDO", False if palabra else None)
        if transcripcion:
            a = analizar(transcripcion, palabra)
            atajo = resolver_sin_ia(transcripcion, a)
            if atajo is not None:
                return atajo
            crudo = await llamar(prov.interpretar_texto, transcripcion, instruccion, IA_TIMEOUT_S)
            return responder(validar_propuesta(validar_json(crudo), permitidos, transcripcion), "COMANDO", a.activacion)
        # 2) Audio directo al modelo multimodal (Gemini): la transcripción viene en su JSON.
        crudo = await llamar(prov.interpretar_audio, wav, instruccion, IA_TIMEOUT_S)
        propuesta = validar_json(crudo)
        a = analizar(propuesta.transcripcion, palabra)
        atajo = resolver_sin_ia(propuesta.transcripcion, a)
        if atajo is not None:
            return atajo
        return responder(validar_propuesta(propuesta, permitidos), "COMANDO", a.activacion)
    finally:
        wav = None


@app.exception_handler(HTTPException)
async def manejar_http(_: Request, e: HTTPException):
    return JSONResponse(status_code=e.status_code, content={"detail": e.detail, "codigo": "HTTP"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=os.getenv("HOST", "127.0.0.1"), port=entero_env("PORT", 8001), proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")
