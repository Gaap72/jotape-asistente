import threading

import pytest

from config.settings import settings
from core import dictation
from core.dictation import Typist, VoiceIntent, dictation_step, handle_intent, parse_intent, run_dictation


@pytest.fixture(autouse=True)
def nombre(monkeypatch):
    monkeypatch.setattr(settings, "voice_wake_word", "JotaPe")
    monkeypatch.setattr(settings, "voice_wake_aliases", ["JP", "jota pe"])


@pytest.mark.parametrize(
    "orden, esperado",
    [
        ("abre Antigravity y escribe lo siguiente: hola mundo", VoiceIntent("dictate", "Antigravity", "hola mundo")),
        ("Abre antigravity y escribe lo siguiente.", VoiceIntent("dictate", "antigravity", "")),
        ("abre el bloc de notas y dicta", VoiceIntent("dictate", "bloc de notas", "")),
        ("escribe hola, ¿cómo estás?", VoiceIntent("dictate", "", "hola, ¿cómo estás?")),
        ("modo dictado", VoiceIntent("dictate", "", "")),
        ("abre Chrome", VoiceIntent("open", "Chrome", "")),
        ("Abre la calculadora.", VoiceIntent("open", "calculadora", "")),
        ("Deja de escuchar.", VoiceIntent("stop_listening")),
        # Al agente: redactar, tareas compuestas o preguntas.
        ("escribe un correo a mi jefe diciendo que llego tarde", None),
        ("abre Word y escribe una carta sobre el proyecto", None),
        ("abre la carpeta de descargas y dime qué archivos hay", None),
        ("¿cuántos archivos hay en tools?", None),
    ],
)
def test_parse_intent(orden, esperado):
    assert parse_intent(orden) == esperado


@pytest.mark.parametrize(
    "frase, esperado",
    [
        ("Hola, esto es una prueba.", ("type", "Hola, esto es una prueba.")),
        ("Primera línea, nueva línea, segunda línea.", ("type", "Primera línea\nsegunda línea.")),
        ("Punto y aparte.", ("type", "\n")),
        ("Borra eso.", ("delete", "")),
        ("Fin del dictado.", ("end", "")),
        ("JotaPe, termina.", ("end", "")),
        ("JP termina", ("end", "")),
    ],
)
def test_dictation_step(frase, esperado):
    assert dictation_step(frase) == esperado


class VozFalsa:
    def __init__(self, frases):
        self.frases = list(frases)
        self.dicho = []

    def hear(self, **kwargs):
        return self.frases.pop(0) if self.frases else ""

    def say(self, texto, interruptible=True):
        self.dicho.append(texto)


class Teclado:
    def __init__(self):
        self.pantalla = ""

    def typist(self):
        return Typist(type_text=self.escribir, delete_chars=self.borrar)

    def escribir(self, texto):
        self.pantalla += texto

    def borrar(self, n):
        self.pantalla = self.pantalla[:-n]


def test_dictado_completo():
    teclado = Teclado()
    voz = VozFalsa(["Querido diario.", "Nueva línea.", "Hoy programé mucho.", "Me equivoqué.", "Borra eso.",
                    "Fue un buen día.", "Fin del dictado."])
    total = run_dictation(voz, threading.Event(), texto_inicial="Título", typist=teclado.typist())
    assert teclado.pantalla == "Título Querido diario.\nHoy programé mucho. Fue un buen día."
    assert total == len(teclado.pantalla)
    assert voz.dicho[-1] == "Listo, terminé el dictado."


def test_dictado_termina_por_silencio():
    teclado = Teclado()
    run_dictation(VozFalsa(["hola"]), threading.Event(), typist=teclado.typist())
    assert teclado.pantalla == "hola"


def test_abrir_y_dictar(monkeypatch):
    abiertas = []
    monkeypatch.setattr(dictation.desktop, "open_app", lambda app: abiertas.append(app) or "Antigravity IDE")
    monkeypatch.setattr(dictation.desktop, "wait_for_window", lambda nombre, timeout: True)
    monkeypatch.setattr(dictation.desktop, "active_window_title", lambda: "Antigravity IDE")
    monkeypatch.setattr(dictation.time, "sleep", lambda s: None)
    teclado = Teclado()
    voz = VozFalsa(["print('hola')", "fin del dictado"])
    handle_intent(VoiceIntent("dictate", "antigraviti", ""), voz, threading.Event(), log=lambda s: None, typist=teclado.typist())
    assert abiertas == ["antigraviti"]
    assert teclado.pantalla == "print('hola')"
    assert voz.dicho[0] == "Abriendo Antigravity IDE."


def test_app_inexistente_lo_dice(monkeypatch):
    def no_existe(app):
        raise LookupError(f"No encontré ninguna aplicación parecida a '{app}'.")

    monkeypatch.setattr(dictation.desktop, "open_app", no_existe)
    voz = VozFalsa([])
    handle_intent(VoiceIntent("open", "xyzzy"), voz, threading.Event(), log=lambda s: None)
    assert "No encontré" in voz.dicho[0]


@pytest.mark.parametrize(
    "orden, esperado",
    [
        ("Abre la carpeta Proyectos IA.", VoiceIntent("open_folder", "Proyectos IA")),
        ("abre la carpeta de descargas", VoiceIntent("open_folder", "descargas")),
        ("abre Antigravity y describe lo siguiente.", VoiceIntent("dictate", "Antigravity", "")),
    ],
)
def test_carpetas_y_confusiones_de_whisper(orden, esperado):
    assert parse_intent(orden) == esperado


def test_abrir_carpeta(monkeypatch, tmp_path):
    carpeta = tmp_path / "Proyectos_IA"
    carpeta.mkdir()
    abiertas = []
    monkeypatch.setattr(dictation.desktop, "open_folder", lambda q: abiertas.append(q) or carpeta)
    voz = VozFalsa([])
    handle_intent(VoiceIntent("open_folder", "Proyectos IA"), voz, threading.Event(), log=lambda s: None)
    assert abiertas == ["Proyectos IA"] and voz.dicho == ["Abriendo la carpeta Proyectos_IA."]


def test_abrir_y_escribir_con_coma():
    # Whisper small a veces cambia la «y» por una coma.
    assert parse_intent("abre Antigravity IDE, escribe lo siguiente.") == VoiceIntent("dictate", "Antigravity IDE", "")
