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
    intencion: Literal["COMANDO", "CONFIRMAR", "CANCELAR", "IGNORADO"] = Field(
        default="COMANDO", description="IGNORADO = no se dijo la palabra de activación; CONFIRMAR/CANCELAR = respuesta a una propuesta")
    activacion: bool | None = Field(default=None, description="Si se exigió palabra de activación: ¿se detectó?")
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

# Acciones agrupadas por familia. Dos familias DISTINTAS en una frase = instrucción múltiple (se rechaza).
# Repetir la misma («detente, detente», «gira, gira a la derecha») no cuenta como múltiple.
FAMILIAS = {
    "avanzar": r"\b(avanz\w*|camin\w*|sigue)\b",
    "retroceder": r"\b(retroce\w*|regres\w*|reversa\w*)\b",
    "girar": r"\b(gir\w*|volte\w*|dobl\w*)\b",
    "subir": r"\b(sub\w*|levant\w*|elev\w*|alz\w*)\b",
    "bajar": r"\b(baj(a|e|ar|en|ala|alo|ale)|desciend\w*)\b",
    "mover": r"\b(muev\w*|mover|desplaz\w*)\b",
    "detener": r"\b(deten\w*|alto|fren\w*|stop|quiet\w*|par(a|ar|ate|ale)\b(?! (adelante|atras|arriba|abajo|la|el|los|las|alla|aca)))",
    "luces": r"\b(enciend\w*|prend\w*|apag\w*)\b",
    "bocina": r"\b(toca|pit\w*|suena)\b",
    "velocidad": r"\b(acelera\w*|cambia\w*)\b",
}
_FAMILIAS = {k: re.compile(v) for k, v in FAMILIAS.items()}
# «luego luego» (de inmediato, en México) no es secuencia; «y luego» / «después» sí.
CONECTORES = re.compile(r"\b(y luego|y despues|despues de|y tambien|ademas|mientras|al mismo tiempo|primero)\b")


def familias(texto_normal: str) -> set[str]:
    return {k for k, p in _FAMILIAS.items() if p.search(texto_normal)}


def contar_acciones(texto_normal: str) -> int:
    return len(familias(texto_normal))


def revisar_transcripcion(transcripcion: str, codigo: str | None = None) -> str | None:
    """Motivo de rechazo según reglas propias, o None si no hay objeción.

    Una negación nunca produce MOVIMIENTO: solo se acepta si la propuesta es DETENER
    («no te muevas», «ya no avances»), que únicamente reduce el riesgo.
    """
    t = normalizar(transcripcion)
    if len(t) < 2:
        return "No se reconoció voz (silencio o audio incompleto)."
    fams = familias(t)
    if len(fams) >= 2 and not (codigo == "DETENER" and fams <= {"detener", "avanzar", "retroceder", "girar", "mover", "subir", "bajar"} and NEGACION.search(t)):
        return "Instrucción múltiple: di un solo movimiento a la vez."
    if fams and CONECTORES.search(t):
        return "Instrucción múltiple: di un solo movimiento a la vez."
    if NEGACION.search(t) and codigo != "DETENER":
        return "La instrucción contiene una negación; una negación nunca genera movimiento."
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

    objecion = revisar_transcripcion(transcripcion, (propuesta.codigo or "").strip() if propuesta.valido else None)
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
