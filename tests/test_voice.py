"""Voz sin micrófono ni modelos: lógica pura, audio sintético y motores simulados."""

import threading

import numpy as np
import pytest

from config.settings import settings
from core import voice
from core.voice import (
    SAMPLE_RATE,
    SpeechSegmenter,
    VadConfig,
    VoiceAssistant,
    clean_for_speech,
    find_wake_word,
    is_yes,
    normalize,
)


@pytest.fixture(autouse=True)
def nombre_por_defecto(monkeypatch):
    monkeypatch.setattr(settings, "voice_wake_word", "JotaPe")
    monkeypatch.setattr(settings, "voice_wake_aliases", ["jota pe", "j p", "yota pe"])
    monkeypatch.setattr(settings, "voice_reply", True)


def test_normalize():
    assert normalize("¡Oye, JotaPé! ¿Qué tal?") == "oye jotape que tal"


@pytest.mark.parametrize(
    "texto, orden",
    [
        # Transcripciones reales de Whisper small con la voz de Piper.
        ("Oye JotaPe. Lista los archivos de la carpeta config.", "Lista los archivos de la carpeta config."),
        ("JotaPe.", ""),
        ("J.P. que el hora es", "que el hora es"),
        ("JotaPe busca en internet el clima.", "busca en internet el clima."),
        ("Jota Pe, ¿qué hora es?", "qué hora es?"),
        ("yota pe abre YouTube", "abre YouTube"),
    ],
)
def test_detecta_el_nombre_y_separa_la_orden(texto, orden):
    assert find_wake_word(texto) == (True, orden)


@pytest.mark.parametrize(
    "texto",
    ["Hola, ¿cómo estás?", "Ayer fui al parque Compete.", "abre el archivo foto.jpg", "la jota es una letra", ""],
)
def test_no_hay_falsos_positivos(texto):
    assert find_wake_word(texto) == (False, "")


def test_nombre_configurable(monkeypatch):
    monkeypatch.setattr(settings, "voice_wake_word", "Computadora")
    monkeypatch.setattr(settings, "voice_wake_aliases", [])
    assert find_wake_word("Computadora, apaga la luz") == (True, "apaga la luz")
    assert find_wake_word("JotaPe, hola")[0] is False


@pytest.mark.parametrize(
    "texto, esperado",
    [("Sí.", True), ("sí, hazlo", True), ("Claro que sí", True), ("No.", False), ("no, cancela", False),
     ("sí... bueno, no", False), ("mmm", None), ("", None), ("sí, para eso", True)],
)
def test_si_o_no(texto, esperado):
    assert is_yes(texto) is esperado


def test_limpieza_para_leer_en_voz_alta():
    texto = "## Título\n**Hola**, mira `git status`:\n```bash\nls -la\n```\nMás en https://ejemplo.com y [docs](https://x.y)."
    limpio = clean_for_speech(texto)
    assert limpio == "Título Hola, mira git status: Te dejo el código en pantalla. Más en el enlace que ves en pantalla y docs."


def test_respuestas_largas_se_recortan_en_una_frase():
    texto = "Primera frase completa. " * 100
    limpio = clean_for_speech(texto, max_chars=200)
    assert limpio.endswith("Primera frase completa. El resto está en pantalla.")
    assert len(limpio) < 260


# --------------------------------------------------------- detección de habla
BLOQUE = int(0.03 * SAMPLE_RATE)


def bloques(segundos: float, amplitud: float):
    t = np.arange(int(segundos * SAMPLE_RATE)) / SAMPLE_RATE
    audio = (amplitud * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    return [audio[i:i + BLOQUE] for i in range(0, len(audio) - BLOQUE + 1, BLOQUE)]


def alimentar(seg, lista):
    salidas = [seg.feed(b) for b in lista]
    return [s for s in salidas if s is not None]


def test_detecta_una_frase_entre_silencios():
    seg = SpeechSegmenter(VadConfig(threshold=0.02, silence_end=0.5))
    frases = alimentar(seg, bloques(1.0, 0.001) + bloques(1.5, 0.3) + bloques(1.0, 0.001))
    assert len(frases) == 1
    duracion = len(frases[0]) / SAMPLE_RATE
    assert 1.5 <= duracion <= 2.5  # la frase + preámbulo + silencio final


def test_ruidos_cortos_se_ignoran():
    seg = SpeechSegmenter(VadConfig(threshold=0.02, silence_end=0.5))
    assert alimentar(seg, bloques(1.0, 0.001) + bloques(0.06, 0.3) + bloques(1.0, 0.001)) == []


def test_frase_larga_se_corta_en_el_maximo():
    seg = SpeechSegmenter(VadConfig(threshold=0.02, silence_end=0.5, max_seconds=2.0))
    frases = alimentar(seg, bloques(5.0, 0.3))
    assert len(frases) == 2 and all(len(f) / SAMPLE_RATE <= 2.4 for f in frases)


# ------------------------------------------------ asistente con motores simulados
class FakeMic:
    def __init__(self, n):
        self.n = n

    def listen(self, **kwargs):
        if self.n == 0:
            return None
        self.n -= 1
        return np.zeros(SAMPLE_RATE, dtype=np.float32)


class FakeSTT:
    def __init__(self, textos):
        self.textos = list(textos)

    def transcribe(self, audio):
        return self.textos.pop(0)


class FakeTTS:
    def __init__(self):
        self.dicho = []

    def speak(self, texto):
        self.dicho.append(texto)

    def stop(self):
        pass


def asistente(textos):
    va = VoiceAssistant.__new__(VoiceAssistant)
    va.mic, va.stt, va.tts = FakeMic(len(textos)), FakeSTT(textos), FakeTTS()
    va.wake_stt = va.stt  # una sola etapa en los tests de flujo
    va._calibrado = True
    return va


def test_espera_el_nombre_y_devuelve_la_orden():
    va = asistente(["música de fondo", "hola qué tal", "JotaPe, ¿qué hora es?"])
    despertado = []
    assert va.wait_for_command(threading.Event(), on_wake=lambda: despertado.append(1)) == "qué hora es?"
    assert despertado == [1]


def test_solo_el_nombre_pregunta_y_escucha_la_orden():
    va = asistente(["JotaPe.", "lista los archivos"])
    assert va.wait_for_command(threading.Event()) == "lista los archivos"
    assert va.tts.dicho == ["¿Sí?"]


def test_detener_la_escucha():
    va = asistente([])
    assert va.wait_for_command(threading.Event()) is None


def test_confirmacion_por_voz():
    assert asistente(["Sí, hazlo"]).confirm("Borrar notas.txt") is True
    assert asistente(["No"]).confirm("Borrar notas.txt") is False
    dudoso = asistente(["eh", "mmm"])
    assert dudoso.confirm("Borrar notas.txt") is False  # sin un «sí» claro, no
    assert dudoso.tts.dicho[-1] == "No te entendí. Di sí o no."


def test_sin_respuesta_hablada(monkeypatch):
    monkeypatch.setattr(settings, "voice_reply", False)
    va = asistente([])
    va.say("hola")
    assert va.tts.dicho == []


def test_modelo_de_voz_inexistente(monkeypatch):
    tts = voice.TextToSpeech(model_path="models/no_existe.onnx")
    with pytest.raises(FileNotFoundError):
        tts._cargar()


# ------------------------------------------------------- interrupción mientras habla
from core.voice import detect_interruption  # noqa: E402
from core.voice_session import VoiceSession  # noqa: E402


@pytest.mark.parametrize(
    "oido, hablado, esperado",
    [
        ("Silencio.", "La carpeta tiene tres archivos.", ""),
        ("Basta, basta.", "Te explico cómo funciona git.", ""),
        ("JotaPe, abre Chrome.", "La carpeta tiene tres archivos.", "abre Chrome."),
        ("JotaPe.", "La carpeta tiene tres archivos.", ""),
        # Eco del altavoz: lo que el micrófono oye de su propia respuesta no lo interrumpe.
        ("la carpeta tiene tres archivos", "La carpeta tiene tres archivos.", None),
        ("Hola, soy JotaPe", "Hola, soy JotaPe, tu asistente.", None),
        ("el alto de la caja", "Mide el alto de la caja.", None),
    ],
)
def test_detecta_interrupciones(oido, hablado, esperado):
    assert detect_interruption(oido, hablado) == esperado


class SesionFalsa:
    """Voz que devuelve interrupciones programadas al hablar."""

    def __init__(self, ordenes, interrupciones):
        self.ordenes = list(ordenes)
        self.interrupciones = list(interrupciones)
        self.dicho = []

    def wait_for_command(self, stop, on_wake=None):
        if not self.ordenes:
            stop.set()
            return None
        if on_wake:
            on_wake()
        return self.ordenes.pop(0)

    def say(self, texto, interruptible=True):
        self.dicho.append(texto)
        return self.interrupciones.pop(0) if interruptible and self.interrupciones else None


def test_sesion_pasa_al_agente_y_encadena_interrupciones():
    voz = SesionFalsa(["¿cuál es la capital de Francia?"], ["abre chrome y escribe hola", None])
    preguntas = []
    abiertos = []
    import core.voice_session as vs

    vs.handle_intent, original = (lambda intento, voz, stop, log: abiertos.append(intento)), vs.handle_intent
    try:
        sesion = VoiceSession(voz, run_agent=lambda t: preguntas.append(t) or "Son las 3.", log=lambda s: None)
        sesion.loop(threading.Event())
    finally:
        vs.handle_intent = original
    assert preguntas == ["¿cuál es la capital de Francia?"]
    assert abiertos[0].kind == "dictate" and abiertos[0].app == "chrome"


def test_sesion_deja_de_escuchar():
    voz = SesionFalsa(["deja de escuchar", "esto ya no se atiende"], [])
    sesion = VoiceSession(voz, run_agent=lambda t: pytest.fail("no debe llegar al agente"), log=lambda s: None)
    stop = threading.Event()
    sesion.loop(stop)
    assert voz.dicho == ["De acuerdo, dejo de escuchar."] and voz.ordenes == ["esto ya no se atiende"]


def test_sesion_sobrevive_a_un_error():
    voz = SesionFalsa(["falla", "funciona"], [])
    respuestas = iter([RuntimeError("boom"), "ok"])

    def agente(texto):
        r = next(respuestas)
        if isinstance(r, Exception):
            raise r
        return r

    VoiceSession(voz, run_agent=agente, log=lambda s: None).loop(threading.Event())
    assert voz.dicho == ["Hubo un error con esa orden.", "ok"]


@pytest.mark.parametrize("texto, orden", [("OJP busca el clima.", "busca el clima."), ("oyejp abre chrome", "abre chrome"),
                                          ("JP, ¿qué hora es?", "qué hora es?")])
def test_variantes_con_oye_pegado(monkeypatch, texto, orden):
    monkeypatch.setattr(settings, "voice_wake_aliases", ["JP", "jota pe"])
    assert find_wake_word(texto) == (True, orden)


@pytest.mark.parametrize("texto", ["Ojo con eso", "Opel es una marca", "el archivo foto.jpg"])
def test_sin_falsos_positivos_con_oye(monkeypatch, texto):
    monkeypatch.setattr(settings, "voice_wake_aliases", ["JP", "jota pe"])
    assert find_wake_word(texto)[0] is False



class STTFijo:
    def __init__(self, texto):
        self.texto = texto

    def transcribe(self, audio):
        return self.texto


@pytest.mark.parametrize(
    "rapido, completo, orden",
    [
        # Etapa 2 con el nombre bien escrito: se usa su orden (mejor vocabulario).
        ("JP, sube los cambios.", "JotaPe, sube los cambios.", "sube los cambios."),
        # El modelo grande escribió mal el nombre: se quita la palabra que ocupaba.
        ("JP, cambia a Chrome.", "Kotapé, cambia a Chrome.", "cambia a Chrome."),
        # El modelo grande se comió el nombre: el texto ya es la orden.
        ("JotaPe, lee la pantalla.", "Lee la pantalla.", "Lee la pantalla."),
        ("Oye JP, abre el bloc de notas", "Ollap abre el Bloc de notas.", "abre el Bloc de notas."),
    ],
)
def test_dos_etapas_extrae_la_orden(rapido, completo, orden):
    va = VoiceAssistant.__new__(VoiceAssistant)
    va.wake_stt, va.stt = STTFijo(rapido), STTFijo(completo)
    assert va._command_text(np.zeros(10, dtype=np.float32), rapido) == orden
