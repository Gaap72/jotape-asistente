"""Fase 3: recordatorios, notas, abrir proyecto en una app, arrancar Ollama, vigilante y micrófono web."""

import asyncio
import io
import json
import threading
import wave
from datetime import datetime, timedelta

import numpy as np
import pytest

from config.settings import settings
from core import desktop, notes, ollama_setup, reminders, timers
from core.background import EXIT_ALREADY_RUNNING, MAX_RESTARTS, supervise
from core.dictation import VoiceIntent, handle_intent, parse_intent
from core.tool_executor import ToolExecutor

AHORA = datetime(2026, 11, 21, 16, 0)  # sábado 21 de noviembre, 16:00


# ------------------------------------------------------------------ recordatorios
@pytest.mark.parametrize(
    "texto, momento, que",
    [
        ("recuérdame mañana a las 8 entregar la tarea", "2026-11-22 08:00", "entregar la tarea"),
        ("recuérdame el viernes a las 3 la junta con el equipo", "2026-11-27 15:00", "junta con el equipo"),
        ("recuérdame hoy a las 5 y media de la tarde llamar a mamá", "2026-11-21 17:30", "llamar a mamá"),
        ("recuérdame en 2 horas sacar la ropa", "2026-11-21 18:00", "sacar la ropa"),
        ("recuérdame el 25 de diciembre comprar regalos", "2026-12-25 09:00", "comprar regalos"),
        ("recuérdame a las 8 tomar la pastilla", "2026-11-21 20:00", "tomar la pastilla"),
        ("recuérdame a las 10 de la mañana ir al banco", "2026-11-22 10:00", "ir al banco"),
        ("recuérdame pasado mañana pagar la luz", "2026-11-23 09:00", "pagar la luz"),
        ("recuérdame mañana en la mañana estudiar", "2026-11-22 09:00", "estudiar"),
        ("recuérdame el 5 de enero renovar la licencia", "2027-01-05 09:00", "renovar la licencia"),
        ("recuérdame el sábado a las 2 ir al cine", "2026-11-28 14:00", "ir al cine"),
        ("recuérdame mañana a la una comer con Ana", "2026-11-22 13:00", "comer con Ana"),
        ("recuérdame el 3/12 a las 7:45 de la mañana examen", "2026-12-03 07:45", "examen"),
        ("recuérdame a las nueve y cuarto de la noche ver la serie", "2026-11-21 21:15", "ver la serie"),
    ],
)
def test_entiende_fechas_y_horas(texto, momento, que):
    cuando = reminders.parse_when(texto, AHORA)
    assert cuando.momento == datetime.strptime(momento, "%Y-%m-%d %H:%M")
    assert reminders.extract_what(texto, cuando) == que


def test_sin_fecha_no_inventa():
    assert reminders.parse_when("recuérdame que tengo que estudiar", AHORA) is None


def test_como_lo_dice():
    assert reminders.speak_when(datetime(2026, 11, 22, 8, 0), AHORA) == "mañana a las 8 de la mañana"
    assert reminders.speak_when(datetime(2026, 11, 27, 15, 30), AHORA) == "el viernes 27 de noviembre a las 3 y media de la tarde"


def test_guardar_avisar_y_atrasados():
    futuro = datetime.now() + timedelta(hours=1)
    r = reminders.add_reminder(futuro, "probar")
    assert reminders.pending()[0].id == r.id
    with pytest.raises(ValueError, match="ya pasó"):
        reminders.add_reminder(datetime.now() - timedelta(minutes=1), "tarde")
    assert reminders.due(datetime.now()) == []
    avisos = reminders.due(futuro + timedelta(minutes=30))
    assert [(a.texto, atrasado) for a, atrasado in avisos] == [("Probar", True)]
    assert reminders.pending() == []
    assert reminders.due(futuro + timedelta(hours=2)) == []  # no se repite


def test_avisa_por_el_notificador(monkeypatch):
    mensajes = []
    monkeypatch.setattr(timers, "_notifier", lambda t, m: mensajes.append(m))
    r = reminders.add_reminder(datetime.now() + timedelta(minutes=5), "entregar la tarea")
    assert reminders.fire_due(r.momento + timedelta(seconds=10)) == 1
    assert mensajes == ["Recordatorio: Entregar la tarea"]


def test_herramientas_y_voz_de_recordatorios():
    ex = ToolExecutor()
    res = asyncio.run(ex.execute("crear_recordatorio", {"cuando": "en 3 horas", "texto": "sacar la ropa"}, "id"))
    assert res["result"].startswith("Recordatorio 1 creado para")
    assert asyncio.run(ex.execute("ver_recordatorios", {}, "id"))["result"]["total"] == 1
    assert "No entendí la fecha" in asyncio.run(ex.execute("crear_recordatorio", {"cuando": "algún día", "texto": "x"}, "id"))["error"]

    class Voz:
        def __init__(self, oye=""):
            self.oye, self.dicho = oye, []

        def say(self, t, interruptible=True):
            self.dicho.append(t)

        def hear(self, **kw):
            return self.oye

    voz = Voz(oye="mañana a las 7")
    handle_intent(VoiceIntent("reminder", text="recuérdame comprar leche"), voz, threading.Event(), log=lambda s: None)
    assert voz.dicho[0] == "¿Cuándo te lo recuerdo?" and voz.dicho[1].startswith("Te lo recordaré mañana a las 7")
    assert reminders.pending()[-1].texto == "Comprar leche"


def test_solo_un_programador(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "_scheduler_thread", None)
    from core.background import SingleInstance

    ocupado = SingleInstance(reminders._ruta().with_suffix(".lock"))
    assert ocupado.acquire()
    try:
        assert reminders.start_scheduler() is False  # otro JotaPe ya avisa
    finally:
        ocupado.release()


# ------------------------------------------------------------------------- notas
def test_notas_guardar_buscar_y_borrar():
    notes.add_note("estudiar árboles binarios")
    notes.add_note("comprar leche")
    assert [n.texto for n in notes.all_notes()] == ["Estudiar árboles binarios", "Comprar leche"]
    assert [n.numero for n in notes.search_notes("arboles")] == [1]
    assert notes.delete_note(1).texto == "Estudiar árboles binarios"
    assert [n.texto for n in notes.all_notes()] == ["Comprar leche"]
    assert notes.notes_path().read_text(encoding="utf-8").startswith("# Notas de JotaPe")


@pytest.mark.parametrize("orden, esperado", [
    ("anota: estudiar árboles binarios", VoiceIntent("note", text="estudiar árboles binarios")),
    ("Toma nota de que mañana hay junta", VoiceIntent("note", text="mañana hay junta")),
    ("lee mis notas", VoiceIntent("notes_read")), ("abre mis notas", VoiceIntent("notes_open")),
    ("Recuérdame mañana a las 8 entregar la tarea", VoiceIntent("reminder", text="Recuérdame mañana a las 8 entregar la tarea")),
    ("¿Qué recordatorios tengo?", VoiceIntent("reminders_list")),
    ("Recuerda que mi editor es VS Code", None),  # memoria, la maneja el agente
])
def test_ordenes_de_notas_y_recordatorios(orden, esperado):
    assert parse_intent(orden) == esperado


def test_agente_anota_y_recuerda_sin_depender_del_modelo(no_ollama, tmp_path):
    from core.agent import Agent
    from tests.test_agent import FakeClient, chunk, correr

    agente = Agent(extensions_dir=str(tmp_path / "x"))
    agente.client = FakeClient([[chunk("Hecho")], [chunk("Hecho")]])
    eventos = correr(agente, "Anota: revisar el proyecto")
    assert eventos[0]["tool"] == "anotar" and notes.all_notes()[0].texto == "Revisar el proyecto"
    eventos = correr(agente, "Recuérdame mañana a las 8 entregar la tarea")
    assert eventos[0]["tool"] == "crear_recordatorio" and reminders.pending()[0].texto == "Entregar la tarea"


# ----------------------------------------------------------- abrir proyecto en una app
@pytest.fixture
def apps(monkeypatch, tmp_path):
    proyecto = tmp_path / "prpyecto IA"
    proyecto.mkdir()
    monkeypatch.setattr(settings, "allowed_dirs", [str(tmp_path)])
    indice = {"Antigravity": tmp_path / "Antigravity.lnk", "Antigravity IDE": tmp_path / "Antigravity IDE.lnk",
              "Bloc de notas": desktop.Path("notepad.exe")}
    monkeypatch.setattr(desktop, "app_index", lambda refresh=False: indice)
    objetivos = {"Antigravity.lnk": ("C:/x/Antigravity.exe", "")}
    monkeypatch.setattr(desktop, "shortcut_target", lambda ruta: objetivos.get(desktop.Path(ruta).name))
    lanzados = []
    monkeypatch.setattr("subprocess.Popen", lambda comando, **kw: lanzados.append(comando))
    return proyecto, lanzados


def test_abrir_proyecto_en_editor(apps):
    proyecto, lanzados = apps
    assert parse_intent("abre prpyecto IA en Antigravity") == VoiceIntent("open_in", app="Antigravity", text="prpyecto IA")
    nombre, ruta = desktop.open_in_app("prpyecto ia", "antigravity ide")  # el acceso sin programa se salta
    assert nombre == "Antigravity" and ruta == proyecto
    assert lanzados == [["C:/x/Antigravity.exe", str(proyecto)]]
    with pytest.raises(LookupError, match="carpeta"):
        desktop.open_in_app("no existe", "antigravity")


def test_abre_chrome_en_otra_pestana_no_es_abrir_carpeta(apps):
    assert parse_intent("abre Chrome en otra pestaña").kind == "open"


# ------------------------------------------------------------------ arrancar Ollama
def test_arranca_ollama_si_esta_cerrado(monkeypatch):
    estados = iter([False, False, True])
    lanzados = []
    monkeypatch.setattr(ollama_setup, "is_running", lambda url: next(estados))
    monkeypatch.setattr(ollama_setup, "_ollama_commands", lambda: [["ollama app.exe"]])
    monkeypatch.setattr("subprocess.Popen", lambda comando, **kw: lanzados.append(comando))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert ollama_setup.ensure_running("http://localhost:11434/v1", timeout=5) is True
    assert lanzados == [["ollama app.exe"]]


def test_no_arranca_ollama_remoto(monkeypatch):
    monkeypatch.setattr(ollama_setup, "is_running", lambda url: False)
    assert ollama_setup.ensure_running("http://ollama.miservidor.com:11434/v1") is False


# ------------------------------------------------------------------------ vigilante
def test_vigilante_reinicia_y_respeta_el_cierre():
    codigos = iter([2, -1, 0])
    esperas = []
    assert supervise(lambda: next(codigos), sleep=esperas.append, clock=lambda: 0) == 0
    assert esperas == [5.0, 10.0]  # cada caída espera un poco más


def test_vigilante_no_duplica_ni_entra_en_bucle():
    assert supervise(lambda: EXIT_ALREADY_RUNNING, sleep=lambda s: None) == EXIT_ALREADY_RUNNING
    llamadas = []
    supervise(lambda: llamadas.append(1) or 2, sleep=lambda s: None, clock=lambda: 0)
    assert len(llamadas) == MAX_RESTARTS + 1


# ------------------------------------------------------------------ micrófono web
def _wav(segundos=0.5) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.sin(np.arange(int(16000 * segundos)) / 10) * 3000).astype(np.int16).tobytes())
    return buf.getvalue()


def test_micro_web_decodifica_y_transcribe(no_ollama, tmp_path):
    from core.agent import Agent
    from web.server import WebSession, create_app

    sesion = WebSession(agent_factory=lambda ask_user: Agent(extensions_dir=str(tmp_path / "x"), ask_user=ask_user))
    recibido = {}

    class STT:
        def transcribe(self, audio):
            recibido["muestras"] = len(audio)
            return "hola JotaPe"

    sesion._stt = STT()
    cliente = create_app(sesion).test_client()
    r = cliente.post("/api/voz", data=_wav(), headers={"X-JotaPe": "1", "Content-Type": "application/octet-stream"})
    assert r.get_json() == {"ok": True, "texto": "hola JotaPe"} and recibido["muestras"] == 8000
    assert cliente.post("/api/voz", data=b"", headers={"X-JotaPe": "1"}).status_code == 400
    assert cliente.post("/api/voz", data=_wav()).status_code == 403  # sin la cabecera propia
