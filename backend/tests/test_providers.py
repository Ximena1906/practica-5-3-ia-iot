"""Los adaptadores usan los SDK reales (google-genai y groq) contra un servidor HTTP falso local."""
import json

import pytest

import providers
from conftest import CATALOGO, wav_tono
from schemas import analizar_json, catalogo_voz

INSTRUCCION = providers.construir_instruccion(catalogo_voz(CATALOGO))


def test_instruccion_contiene_solo_el_catalogo_autorizado():
    assert '"AVANZAR"' in INSTRUCCION and '"DETENER"' in INSTRUCCION
    assert "DEMO_CONTROL" not in INSTRUCCION
    assert "JSON" in INSTRUCCION  # Groq json_object exige la palabra JSON


@pytest.fixture()
def gemini(falso, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "clave-de-prueba")
    monkeypatch.setenv("GEMINI_MODEL", "modelo-prueba")
    monkeypatch.setenv("GEMINI_BASE_URL", falso.url)
    return providers.ProveedorGemini()


@pytest.fixture()
def groq_p(falso, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "clave-de-prueba")
    monkeypatch.setenv("GROQ_CHAT_MODEL", "chat-prueba")
    monkeypatch.setenv("GROQ_BASE_URL", falso.url)
    return providers.ProveedorGroq()


def test_gemini_audio_directo_con_json(gemini, falso):
    r = gemini.interpretar_audio(wav_tono(0.5), INSTRUCCION, 5)
    assert analizar_json(r.json_texto).codigo == "AVANZAR"
    pet = falso.peticiones[-1]
    assert "models/modelo-prueba:generateContent" in pet["ruta"]
    cuerpo = json.loads(pet["cuerpo"])
    partes = [p for c in cuerpo["contents"] for p in c["parts"]]
    datos = [p["inlineData"] for p in partes if "inlineData" in p]
    assert datos and (datos[0].get("mimeType") or datos[0].get("mime_type")) == "audio/wav"
    assert cuerpo["generationConfig"]["responseMimeType"] == "application/json"
    assert pet["cabeceras"].get("x-goog-api-key") == "clave-de-prueba"


def test_gemini_429(gemini, falso):
    falso.status = 429
    with pytest.raises(providers.CuotaAgotada):
        gemini.interpretar_texto("avanza", INSTRUCCION, 5)


def test_gemini_sin_configurar(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(providers.ProveedorNoConfigurado):
        providers.ProveedorGemini().interpretar_texto("avanza", INSTRUCCION, 5)


def test_groq_whisper_y_chat_json(groq_p, falso):
    r = groq_p.interpretar_audio(wav_tono(0.5), INSTRUCCION, 5)
    assert r.transcripcion_stt == "avanza un poco"
    rutas = [p["ruta"] for p in falso.peticiones]
    assert rutas[0].endswith("/audio/transcriptions") and rutas[1].endswith("/chat/completions")
    multipart = falso.peticiones[0]["cuerpo"]
    assert b"whisper-large-v3-turbo" in multipart and b'name="language"' in multipart and b"\r\nes\r\n" in multipart
    assert b'name="prompt"' in multipart and b"Carrito" in multipart          # pista para reconocer la palabra
    chat = json.loads(falso.peticiones[1]["cuerpo"])
    assert chat["response_format"] == {"type": "json_object"} and chat["model"] == "chat-prueba"
    assert chat["messages"][1]["content"] == "avanza un poco"


def test_groq_sin_voz_no_llama_al_chat(groq_p, falso):
    falso.transcripcion = "  "
    r = groq_p.interpretar_audio(wav_tono(0.5), INSTRUCCION, 5)
    assert json.loads(r.json_texto)["valido"] is False
    assert len(falso.peticiones) == 1


def test_groq_429(groq_p, falso):
    falso.status = 429
    with pytest.raises(providers.CuotaAgotada):
        groq_p.interpretar_texto("avanza", INSTRUCCION, 5)


def test_groq_timeout(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setenv("GROQ_CHAT_MODEL", "m")
    monkeypatch.setenv("GROQ_BASE_URL", "http://10.255.255.1:9")   # no enruta: agota el tiempo
    with pytest.raises((providers.TiempoAgotado, providers.ErrorProveedor)):
        providers.ProveedorGroq().interpretar_texto("avanza", INSTRUCCION, 0.5)
