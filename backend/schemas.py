"""Contrato de la IA y validación independiente del modelo (Pydantic estricto).

La IA solo PROPONE. Su respuesta se valida aquí, sin confiar en ella:
  1. JSON con exactamente {valido, transcripcion, codigo, duracion_ms[, motivo]} y tipos estrictos.
  2. `codigo` debe ser un NOMBRE del catálogo real de la unidad (GET /vehiculos/{id}/comandos),
     activo y autorizado para voz. Nunca se aceptan rutas, SQL, URLs ni código.
  3. `duracion_ms` dentro de 500–1000 ms (duración simulada acotada).
  4. Reglas propias sobre la transcripción: negaciones, órdenes múltiples y texto vacío se rechazan
     aunque el modelo diga que la orden es válida.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, ValidationError

DURACION_MIN_MS = 500
DURACION_MAX_MS = 1000
DURACION_DETENER_MS = 500

# Comandos del catálogo real que NO se controlan por voz (DEMO_CONTROL es un botón del control remoto).
EXCLUIDOS_VOZ = frozenset({"DEMO_CONTROL"})
NOMBRE_COMANDO = re.compile(r"^[A-Z][A-Z0-9_]{1,39}$")


class ErrorJsonIA(ValueError):
    """La respuesta del proveedor no es el JSON acordado (tipos, campos o sintaxis)."""


class PropuestaIA(BaseModel):
    """Lo que el modelo DEBE devolver. Estricto: sin conversiones de tipo ni campos extra."""

    model_config = ConfigDict(strict=True, extra="forbid")

    valido: StrictBool
    transcripcion: StrictStr = Field(max_length=400)
    codigo: StrictStr | None
    duracion_ms: StrictInt
    motivo: StrictStr | None = Field(default=None, max_length=200)


class ComandoCatalogo(BaseModel):
    nombre: str
    codigo: int
    descripcion: str | None = None


class RespuestaInterpretacion(BaseModel):
    """Respuesta de POST /voice/interpret. Es una PROPUESTA validada; no ejecuta nada."""

    valido: bool
    transcripcion: str
    codigo: str | None = Field(description="Nombre del comando del catálogo real (p. ej. AVANZAR)")
    codigo_numero: int | None = Field(description="Código numérico real del catálogo")
    duracion_ms: int | None
    motivo: str | None = None
    proveedor: str
    modelo: str
    entrada: Literal["audio", "texto"]
    latencia_ms: int
    id_solicitud: str


class Rechazo(BaseModel):
    valido: Literal[False] = False
    motivo: str


# ----------------------------------------------------------------- reglas sobre la transcripción
def normalizar(texto: str) -> str:
    """Minúsculas sin acentos y con espacios simples (para las reglas, no para mostrar)."""
    sin = unicodedata.normalize("NFD", texto.lower())
    sin = "".join(c for c in sin if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9ñ ]", " ", sin)).strip()


NEGACION = re.compile(r"\b(no|nunca|jamas|tampoco|ni)\b")

# Verbos/órdenes de acción: si aparecen dos o más, la instrucción es múltiple (se rechaza).
ACCIONES = [
    r"\bavanz\w*", r"\bcamin\w*", r"\bsigue\b",
    r"\bretroce\w*", r"\bregres\w*", r"\breversa\w*",
    r"\bgir\w*", r"\bvolte\w*", r"\bdobl\w*",
    r"\bsub\w*", r"\blevant\w*", r"\belev\w*",
    r"\bbaj(a|e|ar|en|ala|alo)\b", r"\bdesciend\w*",
    r"\bmuev\w*", r"\bmover\b", r"\bdesplaz\w*",
    r"\bdeten\w*", r"\balto\b", r"\bfren\w*", r"\bstop\b", r"\bpar(a|ar|ate)\b(?! (adelante|atras|arriba|abajo|la|el|los|las))",
    r"\benciend\w*", r"\bprend\w*", r"\bapag\w*",
    r"\btoca\b", r"\bpit\w*", r"\bsuena\b",
    r"\bacelera\w*", r"\bcambia\w*",
]
_ACCIONES = [re.compile(p) for p in ACCIONES]
CONECTORES = re.compile(r"\b(y luego|y despues|despues|luego|y tambien|ademas|mientras|al mismo tiempo|primero)\b")


def contar_acciones(texto_normal: str) -> int:
    return sum(len(p.findall(texto_normal)) for p in _ACCIONES)


def revisar_transcripcion(transcripcion: str) -> str | None:
    """Motivo de rechazo según reglas propias, o None si no hay objeción."""
    t = normalizar(transcripcion)
    if len(t) < 2:
        return "No se reconoció voz (silencio o audio incompleto)."
    if NEGACION.search(t):
        return "La instrucción contiene una negación; no se interpreta como orden."
    acciones = contar_acciones(t)
    if acciones >= 2 or (acciones >= 1 and CONECTORES.search(t)):
        return "Instrucción múltiple: di un solo movimiento a la vez."
    return None


# ----------------------------------------------------------------- validación completa
def analizar_json(crudo: str | dict) -> PropuestaIA:
    """Convierte el texto del proveedor en PropuestaIA o lanza ErrorJsonIA."""
    try:
        datos = json.loads(crudo) if isinstance(crudo, str) else crudo
    except (TypeError, ValueError) as e:
        raise ErrorJsonIA(f"El proveedor no devolvió JSON: {e}") from e
    if not isinstance(datos, dict):
        raise ErrorJsonIA("El JSON del proveedor no es un objeto.")
    try:
        return PropuestaIA.model_validate(datos)
    except ValidationError as e:
        campos = ", ".join(".".join(str(p) for p in err["loc"]) or "raíz" for err in e.errors()[:4])
        raise ErrorJsonIA(f"JSON fuera de contrato ({campos}).") from e


def catalogo_voz(catalogo: list[dict]) -> dict[str, ComandoCatalogo]:
    """Comandos del catálogo real permitidos por voz: activos, nombre válido y no excluidos."""
    permitidos: dict[str, ComandoCatalogo] = {}
    for c in catalogo:
        if not isinstance(c, dict) or c.get("activo") is False:
            continue
        nombre, codigo = c.get("nombre"), c.get("codigo")
        if not isinstance(nombre, str) or not NOMBRE_COMANDO.match(nombre) or nombre in EXCLUIDOS_VOZ:
            continue
        if not isinstance(codigo, int) or isinstance(codigo, bool) or codigo < 0:
            continue
        permitidos[nombre] = ComandoCatalogo(nombre=nombre, codigo=codigo, descripcion=c.get("descripcion"))
    return permitidos


def validar_propuesta(propuesta: PropuestaIA, permitidos: dict[str, ComandoCatalogo],
                      transcripcion_stt: str | None = None) -> dict:
    """Aplica catálogo, rango y reglas propias. Devuelve el dict base de la respuesta."""
    transcripcion = (transcripcion_stt if transcripcion_stt is not None else propuesta.transcripcion).strip()[:400]
    base = {"transcripcion": transcripcion, "codigo": None, "codigo_numero": None, "duracion_ms": None}

    def rechazo(motivo: str) -> dict:
        return {**base, "valido": False, "motivo": motivo}

    objecion = revisar_transcripcion(transcripcion)
    if objecion:
        return rechazo(objecion)
    if not propuesta.valido:
        return rechazo(propuesta.motivo or "La IA no reconoció un único movimiento autorizado.")
    codigo = (propuesta.codigo or "").strip()
    if not codigo:
        return rechazo("La IA marcó la orden como válida pero no indicó código.")
    if not NOMBRE_COMANDO.match(codigo) or codigo not in permitidos:
        return rechazo(f"Código no autorizado por el catálogo real: {codigo[:40]!r}.")
    duracion = propuesta.duracion_ms
    if codigo == "DETENER":
        duracion = DURACION_DETENER_MS
    elif not DURACION_MIN_MS <= duracion <= DURACION_MAX_MS:
        return rechazo(f"Duración fuera de rango ({duracion} ms; permitido {DURACION_MIN_MS}–{DURACION_MAX_MS}).")
    cmd = permitidos[codigo]
    return {**base, "valido": True, "codigo": cmd.nombre, "codigo_numero": cmd.codigo,
            "duracion_ms": duracion, "motivo": None}
