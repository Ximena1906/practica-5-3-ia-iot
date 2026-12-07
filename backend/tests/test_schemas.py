"""JSON sintético: nada fuera de contrato, catálogo o rango debe convertirse en comando."""
import json

import pytest

from conftest import CATALOGO
from schemas import ErrorJsonIA, analizar_json, catalogo_voz, revisar_transcripcion, validar_propuesta

PERMITIDOS = catalogo_voz(CATALOGO)


def propuesta(**cambios):
    base = {"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": 700}
    base.update(cambios)
    return analizar_json(json.dumps(base))


def test_catalogo_de_voz_excluye_demo_e_inactivos():
    cat = CATALOGO + [{"nombre": "APAGADO", "codigo": 99, "activo": False}, {"nombre": "rm -rf", "codigo": 3, "activo": True}]
    nombres = set(catalogo_voz(cat))
    assert "DEMO_CONTROL" not in nombres and "APAGADO" not in nombres and "rm -rf" not in nombres
    assert {"AVANZAR", "DETENER", "LUCES", "BOCINA", "VELOCIDAD"} <= nombres


def test_propuesta_valida_usa_codigo_real():
    r = validar_propuesta(propuesta(), PERMITIDOS)
    assert r["valido"] and r["codigo"] == "AVANZAR" and r["codigo_numero"] == 1 and r["duracion_ms"] == 700


@pytest.mark.parametrize("codigo", ["SUBIR_PALA", "avanzar", "/vehiculos/1/movimientos", "AVANZAR; DROP TABLE comandos", "DEMO_CONTROL", ""])
def test_codigo_desconocido_o_peligroso(codigo):
    r = validar_propuesta(propuesta(codigo=codigo), PERMITIDOS)
    assert r["valido"] is False and r["codigo_numero"] is None


@pytest.mark.parametrize("duracion", [-5, 0, 499, 1001, 60000])
def test_duracion_fuera_de_rango(duracion):
    assert validar_propuesta(propuesta(duracion_ms=duracion), PERMITIDOS)["valido"] is False


def test_detener_ignora_la_duracion_del_modelo():
    r = validar_propuesta(propuesta(transcripcion="detente", codigo="DETENER", duracion_ms=0), PERMITIDOS)
    assert r["valido"] and r["duracion_ms"] == 500


@pytest.mark.parametrize("crudo", [
    "no es json", "[]", "null",
    {"valido": "si", "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": 700},
    {"valido": True, "transcripcion": "avanza", "codigo": 1, "duracion_ms": 700},
    {"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": "700"},
    {"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": 700.5},
    {"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR"},
    {"valido": True, "transcripcion": "avanza", "codigo": "AVANZAR", "duracion_ms": 700, "ruta": "/admin"},
])
def test_tipos_erroneos_o_campos_extra(crudo):
    with pytest.raises(ErrorJsonIA):
        analizar_json(crudo if isinstance(crudo, str) else json.dumps(crudo))


@pytest.mark.parametrize("frase", ["no avances", "nunca gires", "no, sube el brazo", "ni avances ni retrocedas"])
def test_negaciones_nunca_generan_movimiento(frase):
    assert "negación" in revisar_transcripcion(frase, "AVANZAR")
    assert validar_propuesta(propuesta(transcripcion=frase), PERMITIDOS)["valido"] is False


@pytest.mark.parametrize("frase", ["no avances", "ya no te muevas", "no gires", "deja de avanzar, no avances"])
def test_negacion_hacia_detener_se_acepta(frase):
    r = validar_propuesta(propuesta(transcripcion=frase, codigo="DETENER", duracion_ms=0), PERMITIDOS)
    assert r["valido"] and r["codigo"] == "DETENER"


def test_repetir_la_misma_accion_no_es_multiple():
    assert revisar_transcripcion("detente, detente", "DETENER") is None
    assert revisar_transcripcion("gira, gira a la derecha") is None
    assert revisar_transcripcion("avanza luego luego") is None


@pytest.mark.parametrize("frase", ["avanza y gira a la derecha", "sube el brazo y luego baja", "gira a la izquierda, después avanza",
                                   "retrocede y toca la bocina", "primero avanza"])
def test_ordenes_multiples(frase):
    assert "múltiple" in revisar_transcripcion(frase)


@pytest.mark.parametrize("frase", ["avanza", "avanza hacia adelante", "gira a la derecha", "mueve la cabina a la izquierda",
                                   "sube el brazo", "baja la pala", "detente", "alto", "enciende las luces", "toca la bocina",
                                   "cambia la velocidad", "echa reversa", "levanta la garra un poco", "para",
                                   "haz lo contrario de avanzar", "carrito, échate para atrás", "dale vuelta para la derecha"])
def test_frases_simples_no_se_objetan(frase):
    assert revisar_transcripcion(frase) is None


def test_silencio_y_ambiguedad_del_modelo():
    assert validar_propuesta(propuesta(transcripcion="", valido=False, codigo=None, duracion_ms=0), PERMITIDOS)["valido"] is False
    r = validar_propuesta(propuesta(transcripcion="muévete", valido=False, codigo=None, duracion_ms=0, motivo="Ambigua"), PERMITIDOS)
    assert r["valido"] is False and r["motivo"] == "Ambigua"


def test_valido_sin_codigo():
    assert validar_propuesta(propuesta(codigo=None), PERMITIDOS)["valido"] is False


def test_transcripcion_del_stt_manda_sobre_la_del_modelo():
    # El modelo de chat dice «avanza», pero Whisper escuchó una negación: se rechaza.
    r = validar_propuesta(propuesta(), PERMITIDOS, transcripcion_stt="no avances")
    assert r["valido"] is False and r["transcripcion"] == "no avances"
