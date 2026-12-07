"""Adaptadores de proveedores de IA (intercambiables: principio abierto/cerrado e inversión de dependencias).

Cada proveedor recibe audio WAV o texto de prueba y devuelve el TEXTO JSON del modelo y, si
aplica, la transcripción del reconocimiento de voz. No valida: eso lo hace schemas.py.

- Gemini (google-genai): audio directo al modelo multimodal con response_mime_type application/json.
- Groq (groq): Whisper transcribe y un modelo de chat interpreta con response_format json_object.
- Simulado: SOLO para pruebas automáticas (IA_PROVEEDOR_SIMULADO=1). Nunca activarlo en EC2.

Las claves se leen de variables de entorno del servidor; jamás llegan al navegador.
"""
from __future__ import annotations

import json
import os
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

from schemas import DURACION_MAX_MS, DURACION_MIN_MS, ComandoCatalogo, normalizar


# ----------------------------------------------------------------- errores tipificados
class ErrorProveedor(Exception):
    codigo = "ERROR_IA"
    http = 502

    def __init__(self, mensaje: str):
        super().__init__(mensaje)
        self.mensaje = mensaje


class CuotaAgotada(ErrorProveedor):
    codigo, http = "CUOTA_AGOTADA", 429


class TiempoAgotado(ErrorProveedor):
    codigo, http = "TIMEOUT_IA", 504


class ProveedorNoConfigurado(ErrorProveedor):
    codigo, http = "PROVEEDOR_NO_CONFIGURADO", 503


class RespuestaInvalida(ErrorProveedor):
    codigo, http = "JSON_INVALIDO", 502


@dataclass
class ResultadoCrudo:
    json_texto: str
    transcripcion_stt: str | None = None     # transcripción independiente (Whisper), si existe


# ----------------------------------------------------------------- instrucción común
FRASES_EJEMPLO = {
    "AVANZAR": "avanza, ve hacia adelante, camina, sigue derecho, échale para adelante, lo contrario de retroceder",
    "RETROCEDER": "retrocede, regresa, echa reversa, ve hacia atrás, échate para atrás, lo contrario de avanzar",
    "GIRAR_IZQUIERDA": "gira a la izquierda, voltea a la izquierda, da vuelta a la izquierda, lo contrario de girar a la derecha",
    "GIRAR_DERECHA": "gira a la derecha, voltea a la derecha, da vuelta a la derecha, lo contrario de girar a la izquierda",
    "SUBIR_BRAZO": "sube el brazo, levanta la pala, alza la garra, lo contrario de bajar el brazo",
    "BAJAR_BRAZO": "baja el brazo, baja la pala, desciende la garra, lo contrario de subir el brazo",
    "MOVER_IZQUIERDA": "mueve la cabina a la izquierda, desplázate a la izquierda sin girar",
    "MOVER_DERECHA": "mueve la cabina a la derecha, desplázate a la derecha sin girar",
    "DETENER": "detente, alto, frena, párale, quieto, ya estuvo, no te muevas, ya no avances, deja de moverte",
    "LUCES": "enciende las luces, prende las luces, apaga las luces, pon las luces",
    "BOCINA": "toca la bocina, pita, suena el claxon, pítale",
    "VELOCIDAD": "cambia la velocidad, acelera, más rápido",
}


def construir_instruccion(permitidos: dict[str, ComandoCatalogo]) -> str:
    lineas = []
    for nombre, cmd in permitidos.items():
        ejemplos = FRASES_EJEMPLO.get(nombre)
        desc = (cmd.descripcion or "").split("(")[0].strip()
        lineas.append(f'- "{nombre}": {desc}' + (f" Ejemplos: {ejemplos}." if ejemplos else ""))
    catalogo = "\n".join(lineas)
    return f"""Eres el intérprete de voz de una excavadora IoT de juguete llamada «Carrito». Recibes UNA instrucción
hablada en español de México (a veces informal) y respondes SOLO con un objeto JSON, sin texto adicional.
La palabra «Carrito» al inicio es solo la palabra de activación: ignórala al interpretar.

Catálogo autorizado (usa exactamente uno de estos nombres en "codigo"):
{catalogo}

Formato JSON obligatorio (exactamente estas claves):
{{"valido": true|false, "transcripcion": "<lo que dijo la persona>", "codigo": "<NOMBRE>"|null, "duracion_ms": <entero>, "motivo": "<razón breve si valido es false>"|null}}

Cómo interpretar:
1. Entiende la INTENCIÓN aunque la frase sea indirecta, coloquial o compleja: sinónimos, modismos y
   opuestos («haz lo contrario de avanzar» = RETROCEDER, «lo opuesto a subir el brazo» = BAJAR_BRAZO,
   «échate pa'trás» = RETROCEDER, «dale vuelta para la derecha» = GIRAR_DERECHA).
2. Si la persona pide dejar de moverse o niega un movimiento («no te muevas», «ya no avances»,
   «deja de girar», «párale», «ya estuvo»), responde DETENER. Una negación NUNCA produce otro movimiento.
3. valido=false y codigo=null para: órdenes múltiples («avanza y luego gira», «sube y baja el brazo»),
   frases ambiguas sin dirección clara («muévete», «ve para allá»), conversación, preguntas, ruido,
   silencio, audio incompleto o cualquier cosa fuera del catálogo.
4. Girar = rotar sobre su eje (GIRAR_*). Mover/desplazar la cabina o de lado sin girar = MOVER_*.
5. "duracion_ms": {DURACION_MIN_MS} si dice "un poco" o "poquito", {DURACION_MAX_MS} si dice "más", "bastante" o "mucho",
   700 en cualquier otro caso. Nunca fuera de {DURACION_MIN_MS}–{DURACION_MAX_MS}.
6. Nunca generes rutas, URLs, SQL, código ni comandos que no estén en el catálogo.
7. "transcripcion" es el texto literal reconocido, en español."""


# ----------------------------------------------------------------- interfaz
class Proveedor(ABC):
    id: str = ""
    nombre: str = ""

    @property
    @abstractmethod
    def modelo(self) -> str: ...

    @property
    @abstractmethod
    def configurado(self) -> bool: ...

    @abstractmethod
    def interpretar_audio(self, wav: bytes, instruccion: str, timeout_s: float) -> ResultadoCrudo: ...

    @abstractmethod
    def interpretar_texto(self, texto: str, instruccion: str, timeout_s: float) -> ResultadoCrudo: ...

    def transcribir(self, wav: bytes, timeout_s: float) -> str | None:
        """Solo voz → texto. None = el proveedor interpreta el audio directamente (Gemini)."""
        return None

    def exigir_configuracion(self) -> None:
        if not self.configurado:
            raise ProveedorNoConfigurado(f"{self.nombre} no está configurado en el servidor (.env).")


# ----------------------------------------------------------------- Gemini
class ProveedorGemini(Proveedor):
    id, nombre = "gemini", "Google Gemini"

    def __init__(self) -> None:
        self._cliente = None

    @property
    def modelo(self) -> str:
        return os.getenv("GEMINI_MODEL", "").strip()

    @property
    def configurado(self) -> bool:
        return bool(os.getenv("GEMINI_API_KEY", "").strip() and self.modelo)

    def _cliente_genai(self, timeout_s: float):
        from google import genai
        from google.genai import types
        if self._cliente is None:
            opciones = {"timeout": int(timeout_s * 1000)}
            if os.getenv("GEMINI_BASE_URL"):                       # solo pruebas con servidor simulado
                opciones["base_url"] = os.environ["GEMINI_BASE_URL"]
            self._cliente = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(**opciones))
        return self._cliente

    def _generar(self, contenidos, timeout_s: float) -> ResultadoCrudo:
        self.exigir_configuracion()
        from google.genai import errors, types
        cliente = self._cliente_genai(timeout_s)
        try:
            r = cliente.models.generate_content(
                model=self.modelo, contents=contenidos,
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
        except errors.APIError as e:
            if getattr(e, "code", None) == 429:
                raise CuotaAgotada("Gemini: cuota gratuita agotada (429). Espera o usa otro proveedor.") from e
            if getattr(e, "code", None) in (408, 504):
                raise TiempoAgotado("Gemini no respondió a tiempo.") from e
            raise ErrorProveedor(f"Gemini respondió con error {getattr(e, 'code', '?')}.") from e
        except Exception as e:  # httpx: tiempo de espera o red
            if "timeout" in type(e).__name__.lower() or "timed out" in str(e).lower():
                raise TiempoAgotado("Gemini no respondió a tiempo.") from e
            raise ErrorProveedor("No se pudo contactar a Gemini.") from e
        texto = getattr(r, "text", None)
        if not texto:
            raise RespuestaInvalida("Gemini devolvió una respuesta vacía.")
        return ResultadoCrudo(json_texto=texto)

    def interpretar_audio(self, wav: bytes, instruccion: str, timeout_s: float) -> ResultadoCrudo:
        from google.genai import types
        return self._generar([instruccion, types.Part.from_bytes(data=wav, mime_type="audio/wav")], timeout_s)

    def interpretar_texto(self, texto: str, instruccion: str, timeout_s: float) -> ResultadoCrudo:
        return self._generar([instruccion, f"Instrucción escrita (modo de prueba sin micrófono): {texto}"], timeout_s)


# ----------------------------------------------------------------- Groq
class ProveedorGroq(Proveedor):
    id, nombre = "groq", "Groq (Whisper + chat)"

    def __init__(self) -> None:
        self._cliente = None

    @property
    def modelo(self) -> str:
        return f"{self.modelo_stt} + {self.modelo_chat}"

    @property
    def modelo_stt(self) -> str:
        return os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo").strip()

    @property
    def modelo_chat(self) -> str:
        return os.getenv("GROQ_CHAT_MODEL", "").strip()

    @property
    def configurado(self) -> bool:
        return bool(os.getenv("GROQ_API_KEY", "").strip() and self.modelo_stt and self.modelo_chat)

    def _cliente_groq(self, timeout_s: float):
        from groq import Groq
        if self._cliente is None:
            extra = {"base_url": os.environ["GROQ_BASE_URL"]} if os.getenv("GROQ_BASE_URL") else {}   # solo pruebas
            self._cliente = Groq(api_key=os.environ["GROQ_API_KEY"], timeout=timeout_s, max_retries=0, **extra)
        return self._cliente

    @staticmethod
    def _traducir(e: Exception, etapa: str) -> ErrorProveedor:
        import groq
        if isinstance(e, groq.RateLimitError):
            return CuotaAgotada(f"Groq ({etapa}): límite del plan gratuito alcanzado (429). Espera y vuelve a intentar.")
        if isinstance(e, groq.APITimeoutError):
            return TiempoAgotado(f"Groq ({etapa}) no respondió a tiempo.")
        if isinstance(e, groq.APIStatusError):
            return ErrorProveedor(f"Groq ({etapa}) respondió con error {e.status_code}.")
        return ErrorProveedor(f"No se pudo contactar a Groq ({etapa}).")

    def _chat(self, texto: str, instruccion: str, timeout_s: float) -> str:
        cliente = self._cliente_groq(timeout_s)
        try:
            r = cliente.chat.completions.create(
                model=self.modelo_chat, temperature=0, max_tokens=1024,   # holgura para modelos con razonamiento
                messages=[{"role": "system", "content": instruccion + "\nResponde en JSON."},
                          {"role": "user", "content": texto}],
                response_format={"type": "json_object"})
        except Exception as e:
            raise self._traducir(e, "chat") from e
        contenido = r.choices[0].message.content if r.choices else None
        if not contenido:
            raise RespuestaInvalida("Groq devolvió una respuesta vacía.")
        return contenido

    PISTA_STT = "Carrito, avanza. Carrito, retrocede. Carrito, gira a la derecha. Carrito, sube el brazo. Carrito, detente. Carrito, confirma."

    def transcribir(self, wav: bytes, timeout_s: float) -> str:
        self.exigir_configuracion()
        cliente = self._cliente_groq(timeout_s)
        try:
            t = cliente.audio.transcriptions.create(file=("voz.wav", wav), model=self.modelo_stt, language="es",
                                                    response_format="json", temperature=0, prompt=self.PISTA_STT)
        except Exception as e:
            raise self._traducir(e, "transcripción") from e
        return (getattr(t, "text", "") or "").strip()

    def interpretar_audio(self, wav: bytes, instruccion: str, timeout_s: float) -> ResultadoCrudo:
        inicio = time.monotonic()
        texto = self.transcribir(wav, timeout_s)
        if not texto:
            # Sin voz: no se gasta una llamada al chat.
            return ResultadoCrudo(json.dumps({"valido": False, "transcripcion": "", "codigo": None,
                                              "duracion_ms": 0, "motivo": "No se reconoció voz."}), "")
        restante = max(2.0, timeout_s - (time.monotonic() - inicio))
        return ResultadoCrudo(self._chat(texto, instruccion, restante), texto)

    def interpretar_texto(self, texto: str, instruccion: str, timeout_s: float) -> ResultadoCrudo:
        self.exigir_configuracion()
        return ResultadoCrudo(self._chat(texto, instruccion, timeout_s), texto)


# ----------------------------------------------------------------- simulado (pruebas)
class ProveedorSimulado(Proveedor):
    """Imita a un proveedor real con reglas de palabras clave. Solo con IA_PROVEEDOR_SIMULADO=1.

    Frases especiales para probar fallos: «__429__», «__timeout__», «__json__», «__tipos__».
    Para audio devuelve la transcripción de IA_SIMULADO_AUDIO (por defecto «avanza»).
    """
    id, nombre = "simulado", "Simulado (solo pruebas)"
    REGLAS = [
        ("GIRAR_IZQUIERDA", ("gira a la izquierda", "voltea a la izquierda", "dobla a la izquierda")),
        ("GIRAR_DERECHA", ("gira a la derecha", "voltea a la derecha", "dobla a la derecha")),
        ("MOVER_IZQUIERDA", ("cabina a la izquierda", "desplazate a la izquierda", "mueve a la izquierda")),
        ("MOVER_DERECHA", ("cabina a la derecha", "desplazate a la derecha", "mueve a la derecha")),
        ("SUBIR_BRAZO", ("sube", "levanta", "eleva")),
        ("BAJAR_BRAZO", ("baja", "desciende")),
        ("AVANZAR", ("avanza", "adelante", "camina")),
        ("RETROCEDER", ("retrocede", "reversa", "atras", "regresa")),
        ("DETENER", ("detente", "alto", "frena", "stop")),
        ("LUCES", ("luces", "luz")),
        ("BOCINA", ("bocina", "pita")),
        ("VELOCIDAD", ("velocidad", "acelera")),
        ("INVENTADO_X", ("teletransportate",)),
    ]

    @property
    def modelo(self) -> str:
        return "reglas-locales"

    @property
    def configurado(self) -> bool:
        return os.getenv("IA_PROVEEDOR_SIMULADO", "0") == "1"

    def _responder(self, texto: str, timeout_s: float) -> str:
        t = normalizar(texto)
        if "__429__" in texto:
            raise CuotaAgotada("Simulado: cuota agotada (429).")
        if "__timeout__" in texto:
            time.sleep(timeout_s + 1)
            raise TiempoAgotado("Simulado: sin respuesta.")
        if "__json__" in texto:
            return "esto no es JSON {"
        if "__tipos__" in texto:
            return json.dumps({"valido": "si", "transcripcion": texto, "codigo": 1, "duracion_ms": "700"})
        if "__duracion__" in texto:
            return json.dumps({"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": 9000})
        if "__negativa__" in texto:
            return json.dumps({"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": -5})
        if re.search(r"\b(no|ya no|deja de)\b", f" {t} ") or "quieto" in t or "parale" in t:
            return json.dumps({"valido": True, "transcripcion": texto, "codigo": "DETENER", "duracion_ms": 500, "motivo": None})
        if "contrario de avanzar" in t or "opuesto a avanzar" in t:
            return json.dumps({"valido": True, "transcripcion": texto, "codigo": "RETROCEDER", "duracion_ms": 700, "motivo": None})
        if "contrario de subir" in t:
            return json.dumps({"valido": True, "transcripcion": texto, "codigo": "BAJAR_BRAZO", "duracion_ms": 700, "motivo": None})
        for codigo, claves in self.REGLAS:
            if any(normalizar(c) in t for c in claves):
                dur = 500 if "poco" in t else 1000 if (" mas" in f" {t}" or "bastante" in t) else 700
                return json.dumps({"valido": True, "transcripcion": texto, "codigo": codigo, "duracion_ms": dur, "motivo": None})
        return json.dumps({"valido": False, "transcripcion": texto, "codigo": None, "duracion_ms": 0,
                           "motivo": "No es un movimiento del catálogo."})

    def transcribir(self, wav: bytes, timeout_s: float) -> str:
        self.exigir_configuracion()
        return os.getenv("IA_SIMULADO_AUDIO", "Carrito, avanza")

    def interpretar_audio(self, wav: bytes, instruccion: str, timeout_s: float) -> ResultadoCrudo:
        self.exigir_configuracion()
        texto = os.getenv("IA_SIMULADO_AUDIO", "Carrito, avanza")
        return ResultadoCrudo(self._responder(texto, timeout_s), texto)

    def interpretar_texto(self, texto: str, instruccion: str, timeout_s: float) -> ResultadoCrudo:
        self.exigir_configuracion()
        return ResultadoCrudo(self._responder(texto, timeout_s))


def registro() -> dict[str, Proveedor]:
    """Proveedores disponibles. Agregar otro = otra clase Proveedor + una línea aquí."""
    proveedores: dict[str, Proveedor] = {p.id: p for p in (ProveedorGemini(), ProveedorGroq())}
    simulado = ProveedorSimulado()
    if simulado.configurado:
        proveedores[simulado.id] = simulado
    return proveedores
