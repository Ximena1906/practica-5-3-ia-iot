import pytest

import audio
from conftest import wav_tono


def test_webm_se_convierte_y_mide(webm_tono):
    n = audio.normalizar_audio(webm_tono, "audio/webm;codecs=opus", 1200)
    assert 1000 <= n.duracion_ms <= 1400
    assert not n.silencio and n.wav[:4] == b"RIFF"


def test_silencio_detectado(webm_silencio):
    assert audio.normalizar_audio(webm_silencio, "audio/webm", 1200).silencio


def test_wav_directo():
    n = audio.normalizar_audio(wav_tono(0.8), "audio/wav", None)
    assert 700 <= n.duracion_ms <= 900


@pytest.mark.parametrize("datos,mime,codigo", [
    (b"", "audio/webm", "AUDIO_VACIO"),
    (b"\x1a\x45\xdf\xa3" + b"0" * (2 * 1024 * 1024), "audio/webm", "AUDIO_GRANDE"),
    (b"\x1a\x45\xdf\xa3abc", "text/html", "MIME_NO_PERMITIDO"),
    (b"<html>no soy audio</html>", "audio/webm", "MIME_NO_PERMITIDO"),
    (b"MZ\x90\x00ejecutable", "audio/wav", "MIME_NO_PERMITIDO"),
])
def test_entradas_rechazadas(datos, mime, codigo):
    with pytest.raises(audio.ErrorAudio) as e:
        audio.normalizar_audio(datos, mime, 1000)
    assert e.value.codigo == codigo


def test_duracion_declarada_excesiva(webm_tono):
    with pytest.raises(audio.ErrorAudio) as e:
        audio.normalizar_audio(webm_tono, "audio/webm", 9500)
    assert e.value.codigo == "AUDIO_LARGO"


def test_duracion_real_excesiva_aunque_el_cliente_mienta():
    with pytest.raises(audio.ErrorAudio) as e:
        audio.normalizar_audio(wav_tono(10.0, amplitud=0.1), "audio/wav", 3000)
    assert e.value.codigo == "AUDIO_LARGO"


def test_audio_demasiado_corto():
    with pytest.raises(audio.ErrorAudio) as e:
        audio.normalizar_audio(wav_tono(0.1), "audio/wav", 100)
    assert e.value.codigo == "AUDIO_CORTO"


def test_archivo_danado():
    with pytest.raises(audio.ErrorAudio) as e:
        audio.normalizar_audio(b"\x1a\x45\xdf\xa3" + b"\x00" * 3000, "audio/webm", 1000)
    assert e.value.codigo == "AUDIO_INVALIDO"


def test_frase_corta_entre_silencios_no_es_silencio():
    # 3 s de silencio + 0.5 s de voz (tono) + 1 s de silencio: escucha manos libres
    from conftest import wav_tono
    import io, wave
    partes = [wav_tono(3.0, amplitud=0.0), wav_tono(0.5, amplitud=0.2), wav_tono(1.0, amplitud=0.0)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        for p in partes:
            with wave.open(io.BytesIO(p)) as r:
                w.writeframes(r.readframes(r.getnframes()))
    n = audio.normalizar_audio(buf.getvalue(), "audio/wav", 4500)
    assert not n.silencio and 4300 <= n.duracion_ms <= 4700
