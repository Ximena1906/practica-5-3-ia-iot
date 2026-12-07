import pytest

from activacion import analizar, distancia, es_palabra


@pytest.mark.parametrize("token", ["carrito", "carito", "karrito", "carritos", "garrito"])
def test_variantes_de_la_palabra(token):
    assert es_palabra(token, "carrito")


@pytest.mark.parametrize("token", ["carro", "cariño", "perrito", "ca"])
def test_no_son_la_palabra(token):
    assert not es_palabra(token, "carrito")


def test_distancia():
    assert distancia("carrito", "carito") == 1 and distancia("abc", "abc") == 0


@pytest.mark.parametrize("frase,intencion,resto", [
    ("Carrito, avanza un poco", "COMANDO", "avanza un poco"),
    ("oye carrito gira", "COMANDO", "gira"),
    ("este... Carrito: sube el brazo", "COMANDO", "sube el brazo"),
    ("avanza", "IGNORADO", "avanza"),
    ("el carrito avanza", "IGNORADO", "el carrito avanza"),        # «el» antes: es conversación, no orden
    ("Carrito, confirma", "CONFIRMAR", "confirma"),
    ("Carrito, sí, por favor", "CONFIRMAR", "si por favor"),
    ("Carrito, cancela la orden", "CANCELAR", "cancela la orden"),
    ("Carrito, no", "CANCELAR", "no"),
    ("Carrito, no avances", "COMANDO", "no avances"),                # negación → la IA propone DETENER
])
def test_analizar(frase, intencion, resto):
    a = analizar(frase, "carrito")
    assert a.intencion == intencion and a.resto == resto


@pytest.mark.parametrize("frase", ["detente", "ya detente", "alto", "Stop", "párale", "quieto", "Carrito, frena"])
def test_detener_directo(frase):
    a = analizar(frase, "carrito")
    assert a.intencion == "COMANDO" and a.detener_directo


def test_sin_palabra_exigida():
    a = analizar("avanza", None)
    assert a.intencion == "COMANDO" and a.activacion is None and a.resto == "avanza"
