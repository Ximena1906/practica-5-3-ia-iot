"""Palabra de activación («Carrito»), confirmación por voz y DETENER inmediato (sin IA).

Se aplica a la transcripción ANTES de consultar al modelo de chat, para no gastar cuota con
conversación de fondo:
  - Sin palabra de activación → IGNORADO (salvo una orden corta de DETENER: parar nunca la exige).
  - «Carrito, confirma / sí / hazlo»  → CONFIRMAR la propuesta vigente.
  - «Carrito, cancela / no / olvídalo» → CANCELAR la propuesta vigente.
  - «Carrito, <instrucción>»          → COMANDO: la instrucción (sin la palabra) va a la IA.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from schemas import normalizar

PALABRA_VALIDA = re.compile(r"^[a-zñ]{3,20}$")
SALUDOS = {"oye", "hey", "ey", "hola", "ok", "okey", "este", "eh", "a", "ah"}

CONFIRMAR = re.compile(r"^(si |claro |ok |okey )?(si|confirma\w*|correcto|hazlo|ejecuta\w*|ok|okey|de acuerdo|dale|adelante con eso)( por favor| ya)?$")
CANCELAR = re.compile(r"^(no|cancela\w*|olvidalo|mejor no|no gracias|ignora\w*|descarta\w*)( eso| la orden| por favor)?$")
# Orden corta de parar: se acepta aun sin palabra de activación (detener solo reduce el riesgo).
DETENER_CORTO = re.compile(r"^(ya )?(detente|detenete|deten|detengase|alto|stop|frena|frenate|parate|parale|para ya|quieto|quieta)( ya| carrito| por favor)*$")


def distancia(a: str, b: str) -> int:
    """Levenshtein (palabras cortas)."""
    previa = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        actual = [i]
        for j, cb in enumerate(b, 1):
            actual.append(min(previa[j] + 1, actual[j - 1] + 1, previa[j - 1] + (ca != cb)))
        previa = actual
    return previa[-1]


def es_palabra(token: str, clave: str) -> bool:
    """Tolera errores típicos del reconocimiento: «carito», «karrito», «carritos», «garrito»."""
    if token == clave:
        return True
    return len(clave) >= 5 and len(token) >= 4 and distancia(token, clave) <= 1


@dataclass(frozen=True)
class Analisis:
    intencion: str                 # COMANDO | CONFIRMAR | CANCELAR | IGNORADO
    activacion: bool | None        # None si no se exigió palabra
    resto: str                     # texto normalizado sin la palabra de activación
    detener_directo: bool = False  # DETENER reconocido sin IA
    motivo: str | None = None


def analizar(transcripcion: str, palabra: str | None) -> Analisis:
    t = normalizar(transcripcion)
    palabra = normalizar(palabra or "")
    tokens = t.split()

    if not palabra:
        resto = t
        activacion = None
    else:
        pos = None
        for i, tok in enumerate(tokens[:4]):            # la palabra va al inicio (se toleran «oye», «este»…)
            if es_palabra(tok, palabra):
                pos = i
                break
            if tok not in SALUDOS:
                break
        if pos is None:
            if DETENER_CORTO.match(t):
                return Analisis("COMANDO", False, t, detener_directo=True)
            return Analisis("IGNORADO", False, t, motivo=f"No se dijo la palabra de activación «{palabra}».")
        resto = " ".join(tokens[pos + 1:])
        activacion = True
        if not resto:
            return Analisis("IGNORADO", True, "", motivo=f"Di la instrucción después de «{palabra}».")

    if DETENER_CORTO.match(resto):
        return Analisis("COMANDO", activacion, resto, detener_directo=True)
    if CONFIRMAR.match(resto):
        return Analisis("CONFIRMAR", activacion, resto)
    if CANCELAR.match(resto):
        return Analisis("CANCELAR", activacion, resto)
    return Analisis("COMANDO", activacion, resto)
