"""Endpoint /voice/interpret con el proveedor simulado y la API principal simulada."""
import pytest

import main
from conftest import TOKEN

FRASES = {
    "avanza": "AVANZAR", "ve hacia atrás": "RETROCEDER", "echa reversa": "RETROCEDER",
    "gira a la izquierda": "GIRAR_IZQUIERDA", "voltea a la derecha": "GIRAR_DERECHA",
    "sube el brazo": "SUBIR_BRAZO", "baja la pala": "BAJAR_BRAZO",
    "mueve la cabina a la izquierda": "MOVER_IZQUIERDA", "mueve la cabina a la derecha": "MOVER_DERECHA",
    "detente": "DETENER", "enciende las luces": "LUCES", "toca la bocina": "BOCINA", "cambia la velocidad": "VELOCIDAD",
}


def pedir(c, **form):
    datos = {"proveedor": "simulado", "id_vehiculo": "1", **{k: v for k, v in form.items() if k != "files"}}
    return c.post("/voice/interpret", data=datos, files=form.get("files"))


def test_salud_sin_claves(cliente):
    r = cliente.get("/voice/health").json()
    assert r["estado"] == "disponible" and r["almacena_audio"] is False
    ids = {p["id"]: p for p in r["proveedores"]}
    assert {"gemini", "groq"} <= set(ids)
    assert "GEMINI_API_KEY" not in str(r)


@pytest.mark.parametrize("frase,codigo", FRASES.items())
def test_cada_codigo_del_catalogo(cliente, frase, codigo):
    r = pedir(cliente, texto=frase)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["valido"] and j["codigo"] == codigo and j["entrada"] == "texto"
    assert isinstance(j["codigo_numero"], int) and 500 <= j["duracion_ms"] <= 1000


@pytest.mark.parametrize("frase", ["avanza y gira a la derecha", "hola, ¿cómo estás?", "teletransportate", "muévete", "sube y baja el brazo"])
def test_rechazos_sin_comando(cliente, frase):
    j = pedir(cliente, texto=frase).json()
    assert j["valido"] is False and j["codigo"] is None and j["codigo_numero"] is None and j["motivo"]


def test_sin_token(cliente):
    del cliente.headers["Authorization"]
    r = pedir(cliente, texto="avanza")
    assert r.status_code == 401 and r.json()["codigo"] == "SIN_SESION"


def test_token_invalido(cliente):
    cliente.headers["Authorization"] = "Bearer otro"
    assert pedir(cliente, texto="avanza").json()["codigo"] == "SESION_INVALIDA"


def test_unidad_ajena(cliente):
    r = cliente.post("/voice/interpret", data={"proveedor": "simulado", "id_vehiculo": "7", "texto": "avanza"})
    assert r.status_code == 403


@pytest.mark.parametrize("frase,status,codigo", [
    ("__429__", 429, "CUOTA_AGOTADA"), ("__json__", 502, "JSON_INVALIDO"), ("__tipos__", 502, "JSON_INVALIDO"),
])
def test_fallos_del_proveedor(cliente, frase, status, codigo):
    r = pedir(cliente, texto=frase)
    assert r.status_code == status and r.json()["codigo"] == codigo


def test_duracion_excesiva_del_modelo(cliente):
    assert pedir(cliente, texto="__duracion__").json()["valido"] is False


def test_timeout(cliente, monkeypatch):
    monkeypatch.setattr(main, "IA_TIMEOUT_S", 0.2)
    r = pedir(cliente, texto="__timeout__")
    assert r.status_code == 504 and r.json()["codigo"] == "TIMEOUT_IA"


def test_proveedor_no_configurado(cliente, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    r = cliente.post("/voice/interpret", data={"proveedor": "gemini", "id_vehiculo": "1", "texto": "avanza"})
    assert r.status_code == 503 and r.json()["codigo"] == "PROVEEDOR_NO_CONFIGURADO"


def test_proveedor_desconocido(cliente):
    r = cliente.post("/voice/interpret", data={"proveedor": "openai", "id_vehiculo": "1", "texto": "avanza"})
    assert r.status_code == 422


def test_audio_y_texto_a_la_vez_o_ninguno(cliente, webm_tono):
    assert pedir(cliente).status_code == 422
    r = pedir(cliente, texto="avanza", files={"audio": ("voz.webm", webm_tono, "audio/webm")})
    assert r.status_code == 422


def test_audio_real_pasa_por_la_ia(cliente, webm_tono):
    r = pedir(cliente, duracion_ms="1200", files={"audio": ("voz.webm", webm_tono, "audio/webm;codecs=opus")})
    j = r.json()
    assert r.status_code == 200 and j["valido"] and j["codigo"] == "AVANZAR" and j["entrada"] == "audio"


def test_silencio_no_consulta_a_la_ia(cliente, webm_silencio, monkeypatch):
    llamadas = []
    prov = main.PROVEEDORES["simulado"]
    monkeypatch.setattr(prov, "interpretar_audio", lambda *a: llamadas.append(a))
    j = pedir(cliente, duracion_ms="1200", files={"audio": ("voz.webm", webm_silencio, "audio/webm")}).json()
    assert j["valido"] is False and "Silencio" in j["motivo"] and not llamadas


def test_audio_con_mime_falso(cliente):
    r = pedir(cliente, files={"audio": ("x.webm", b"<script>alert(1)</script>", "audio/webm")})
    assert r.status_code == 415


def test_limite_por_usuario(cliente):
    main.limitador = main.Limitador(2, 100)
    assert pedir(cliente, texto="avanza").status_code == 200
    assert pedir(cliente, texto="avanza").status_code == 200
    r = pedir(cliente, texto="avanza")
    assert r.status_code == 429 and r.json()["codigo"] == "LIMITE_LOCAL" and int(r.headers["Retry-After"]) > 0


def test_cors_solo_origen_autorizado(cliente):
    ok = cliente.options("/voice/interpret", headers={"Origin": "https://ximena1906.github.io", "Access-Control-Request-Method": "POST",
                                                      "Access-Control-Request-Headers": "authorization"})
    assert ok.headers.get("access-control-allow-origin") == "https://ximena1906.github.io"
    malo = cliente.options("/voice/interpret", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in malo.headers


def test_token_no_se_refleja(cliente):
    assert TOKEN not in pedir(cliente, texto="avanza").text


# ---------------------------------------------------------------- frases complejas y negaciones
@pytest.mark.parametrize("frase,codigo", [("no avances", "DETENER"), ("ya no te muevas", "DETENER"), ("párale", "DETENER"),
                                          ("haz lo contrario de avanzar", "RETROCEDER"), ("lo contrario de subir el brazo", "BAJAR_BRAZO")])
def test_frases_complejas(cliente, frase, codigo):
    j = pedir(cliente, texto=frase).json()
    assert j["valido"] and j["codigo"] == codigo, j


# ---------------------------------------------------------------- palabra de activación
def test_sin_palabra_se_ignora_sin_consultar_ia(cliente, monkeypatch):
    llamadas = []
    prov = main.PROVEEDORES["simulado"]
    monkeypatch.setattr(prov, "interpretar_texto", lambda *a: llamadas.append(a))
    j = pedir(cliente, texto="avanza", palabra_clave="carrito").json()
    assert j["intencion"] == "IGNORADO" and j["activacion"] is False and not j["valido"] and not llamadas


@pytest.mark.parametrize("frase", ["Carrito, gira a la derecha", "carito gira a la derecha", "Oye carrito, gira a la derecha", "Karrito gira a la derecha"])
def test_con_palabra(cliente, frase):
    j = pedir(cliente, texto=frase, palabra_clave="carrito").json()
    assert j["valido"] and j["codigo"] == "GIRAR_DERECHA" and j["activacion"] is True and j["intencion"] == "COMANDO"


@pytest.mark.parametrize("frase,intencion", [("Carrito, confirma", "CONFIRMAR"), ("carrito sí", "CONFIRMAR"), ("Carrito, hazlo", "CONFIRMAR"),
                                             ("Carrito, cancela", "CANCELAR"), ("carrito no", "CANCELAR"), ("Carrito, olvídalo", "CANCELAR")])
def test_confirmar_y_cancelar_por_voz(cliente, frase, intencion, monkeypatch):
    monkeypatch.setattr(main.PROVEEDORES["simulado"], "interpretar_texto", lambda *a: pytest.fail("no debe llamar a la IA"))
    j = pedir(cliente, texto=frase, palabra_clave="carrito").json()
    assert j["intencion"] == intencion and not j["valido"] and j["codigo"] is None


@pytest.mark.parametrize("frase", ["detente", "¡Alto!", "frena", "párate ya", "Carrito, detente"])
def test_detener_sin_palabra_y_sin_ia(cliente, frase, monkeypatch):
    monkeypatch.setattr(main.PROVEEDORES["simulado"], "interpretar_texto", lambda *a: pytest.fail("no debe llamar a la IA"))
    j = pedir(cliente, texto=frase, palabra_clave="carrito").json()
    assert j["valido"] and j["codigo"] == "DETENER" and j["codigo_numero"] == 9


def test_solo_la_palabra(cliente):
    j = pedir(cliente, texto="Carrito", palabra_clave="carrito").json()
    assert j["intencion"] == "IGNORADO" and j["activacion"] is True


def test_palabra_invalida(cliente):
    assert pedir(cliente, texto="Carrito avanza", palabra_clave="car rito; drop").status_code == 422


def test_audio_con_palabra(cliente, webm_tono, monkeypatch):
    monkeypatch.setenv("IA_SIMULADO_AUDIO", "Carrito, sube el brazo")
    j = pedir(cliente, palabra_clave="carrito", duracion_ms="1200", files={"audio": ("voz.webm", webm_tono, "audio/webm")}).json()
    assert j["valido"] and j["codigo"] == "SUBIR_BRAZO" and j["activacion"] is True


def test_audio_conversacion_de_fondo_ignorada(cliente, webm_tono, monkeypatch):
    monkeypatch.setenv("IA_SIMULADO_AUDIO", "y entonces le dije que avanzara")
    j = pedir(cliente, palabra_clave="carrito", duracion_ms="1200", files={"audio": ("voz.webm", webm_tono, "audio/webm")}).json()
    assert j["intencion"] == "IGNORADO" and not j["valido"]
