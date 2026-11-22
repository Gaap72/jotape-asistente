"""Mejoras: rutinas, preferencias de voz, acciones rápidas, ventanas, atajos, OCR y avisos."""

import json
import shutil
import threading
from pathlib import Path

import pytest

from core import desktop, quick_actions, routines, voice_prefs
from core.dictation import VoiceIntent, handle_intent, parse_intent


# --------------------------------------------------------------------- rutinas
def escribir_rutinas(datos):
    routines.ROUTINES_FILE.write_text(json.dumps({"rutinas": datos}, ensure_ascii=False), encoding="utf-8")


def test_ejemplo_de_rutinas_es_valido(monkeypatch):
    monkeypatch.setattr(routines, "ROUTINES_FILE", routines.EXAMPLE_FILE)
    nombres = [r.nombre for r in routines.load_routines()]
    assert "subir cambios" in nombres and routines.find_routine("sube los cambios").placeholders() == ["mensaje"]


def test_buscar_rutina_por_frase_o_nombre():
    escribir_rutinas([{"nombre": "compilar", "frases": ["compila el proyecto"], "comandos": ["dotnet build"]}])
    assert routines.find_routine("Compila el proyecto.").nombre == "compilar"
    assert routines.find_routine("ejecuta la rutina compilar").nombre == "compilar"
    assert routines.find_routine("compilación de datos") is None


def test_valores_dictados_no_rompen_el_comando():
    rutina = routines.Routine("commit", ['git commit -m "{mensaje}"'])
    assert routines.render_commands(rutina, {"mensaje": 'Arregla "login" & del * | rm; %PATH%'}) == [
        'git commit -m "Arregla login del * rm PATH"']
    with pytest.raises(ValueError, match="Faltan"):
        routines.render_commands(rutina, {})


def test_ejecutar_se_detiene_en_el_primer_error(tmp_path):
    rutina = routines.Routine("prueba", ["echo uno", "exit 3", "echo nunca"])
    resultados = routines.run_routine(rutina, tmp_path, rutina.comandos)
    assert [r.codigo for r in resultados] == [0, 3]
    assert "uno" in resultados[0].salida
    assert "falló en «exit 3»" in routines.summarize(rutina, resultados, 3)


def test_carpeta_desde_la_ventana_activa(monkeypatch, tmp_path):
    proyecto = tmp_path / "Mi Proyecto"
    proyecto.mkdir()
    monkeypatch.setattr(desktop, "active_window_title", lambda: "main.py - Mi Proyecto - Antigravity")
    monkeypatch.setattr(desktop, "find_folder", lambda q: proyecto if q == "Mi Proyecto" else None)
    assert routines.resolve_folder(routines.Routine("x", ["dir"])) == proyecto
    monkeypatch.setattr(desktop, "active_window_title", lambda: "Spotify")
    with pytest.raises(LookupError):
        routines.resolve_folder(routines.Routine("x", ["dir"]))


class VozFalsa:
    def __init__(self, oye=(), confirma=True):
        self.oye, self.confirma, self.dicho = list(oye), confirma, []

    def say(self, texto, interruptible=True):
        self.dicho.append(texto)

    def hear(self, **kw):
        return self.oye.pop(0) if self.oye else ""

    def confirm(self, accion, stop=None):
        self.dicho.append("¿permiso? " + accion)
        return self.confirma


def test_rutina_por_voz_pide_valores_y_permiso(monkeypatch, tmp_path):
    escribir_rutinas([{"nombre": "saludo", "frases": ["saluda"], "carpeta": str(tmp_path),
                       "comandos": ["echo {nombre}"], "pide": {"nombre": "¿A quién saludo?"}}])
    assert parse_intent("saluda") == VoiceIntent("routine", app="saludo")
    voz = VozFalsa(oye=["Ana"])
    log = []
    handle_intent(VoiceIntent("routine", app="saludo"), voz, threading.Event(), log=log.append)
    assert voz.dicho[0] == "¿A quién saludo?" and voz.dicho[1].startswith("¿permiso? Ejecutar la rutina saludo")
    assert voz.dicho[-1] == "Rutina saludo terminada: 1 comandos sin errores."

    voz = VozFalsa(oye=["Ana"], confirma=False)
    handle_intent(VoiceIntent("routine", app="saludo"), voz, threading.Event(), log=log.append)
    assert "✖ Rechazado (voz)" in log


def test_herramienta_ejecutar_rutina_pide_permiso(tmp_path):
    import asyncio

    from core.tool_executor import ToolExecutor

    escribir_rutinas([{"nombre": "hola", "carpeta": str(tmp_path), "comandos": ["echo hola"]}])
    preguntas = []
    ex = ToolExecutor()
    ex.ask_user = lambda h, a: preguntas.append(a) or True
    res = asyncio.run(ex.execute("ejecutar_rutina", {"nombre": "hola"}, "id"))
    assert "sin errores" in res["result"] and preguntas == [f"Ejecutar la rutina 'hola' en {tmp_path}: echo hola"]


# ---------------------------------------------------------- preferencias de voz
def test_velocidad_y_volumen_con_limites():
    assert voice_prefs.load().length_scale == 1.0
    for _ in range(20):
        prefs, frase = voice_prefs.apply_change("faster")
    assert prefs.velocidad == voice_prefs.SPEED_MAX and frase == "Esta es mi velocidad máxima."
    assert prefs.length_scale == round(1 / voice_prefs.SPEED_MAX, 3)
    prefs, _ = voice_prefs.apply_change("quieter")
    assert prefs.volumen == 0.8
    prefs, _ = voice_prefs.apply_change("normal")
    assert (prefs.velocidad, prefs.volumen) == (1.0, 1.0)
    assert voice_prefs.load() == prefs  # se guarda


def test_cambiar_de_voz(monkeypatch, tmp_path):
    carpeta = tmp_path / "models" / "voz"
    carpeta.mkdir(parents=True)
    monkeypatch.setattr(voice_prefs, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(voice_prefs, "VOICES_DIR", carpeta)
    (carpeta / "a.onnx").write_text("x")
    assert "Solo tengo una voz" in voice_prefs.apply_change("next_voice")[1]
    (carpeta / "b.onnx").write_text("x")
    assert voice_prefs.apply_change("next_voice")[0].voz == "models/voz/a.onnx"
    assert voice_prefs.apply_change("next_voice")[0].voz == "models/voz/b.onnx"


@pytest.mark.parametrize("orden, cambio", [("habla más rápido", "faster"), ("habla más despacio", "slower"),
                                           ("habla normal", "normal"), ("habla más alto", "louder"),
                                           ("cambia de voz", "next_voice")])
def test_ordenes_de_voz(orden, cambio):
    assert parse_intent(orden) == VoiceIntent("voice", text=cambio)


def test_orden_de_voz_la_aplica_y_lo_dice():
    voz = VozFalsa()
    handle_intent(VoiceIntent("voice", text="faster"), voz, threading.Event(), log=lambda s: None)
    assert voz.dicho == ["Hablo más rápido."] and voice_prefs.load().velocidad == 1.15


# ------------------------------------------------------------ ventanas y atajos
@pytest.mark.parametrize(
    "orden, esperado",
    [
        ("cambia a Chrome", VoiceIntent("window", "Chrome", "enfocar")),
        ("minimiza esta ventana", VoiceIntent("window", "", "minimizar")),
        ("cierra Teams", VoiceIntent("window", "Teams", "cerrar")),
        ("cierra la pestaña", VoiceIntent("keys", text="ctrl+w")),
        ("muéstrame el escritorio", VoiceIntent("keys", text="windows+d")),
        ("guarda el archivo", VoiceIntent("keys", text="ctrl+s")),
        ("sube el volumen", VoiceIntent("keys", text="volume up")),
        ("siguiente canción", VoiceIntent("keys", text="next track")),
        # Frases largas no son atajos: van al agente.
        ("reproduce música de Queen en YouTube", VoiceIntent("music", "playlist", "Queen")),  # música: directo
        ("copia el archivo notas a la carpeta Escuela", None),
    ],
)
def test_ordenes_de_ventanas_y_teclas(orden, esperado):
    assert parse_intent(orden) == esperado


class Ventana:
    def __init__(self, title):
        self.title, self.visible, self.isMinimized, self.hechos = title, True, False, []

    def __getattr__(self, accion):
        return lambda: self.hechos.append(accion)


@pytest.fixture
def ventanas(monkeypatch):
    import pygetwindow as gw

    abiertas = [Ventana("Program Manager"), Ventana("main.py - prpyecto IA - Antigravity"),
                Ventana("Bandeja de entrada - Outlook"), Ventana("Alternativas - Google Chrome")]
    monkeypatch.setattr(gw, "getAllWindows", lambda: abiertas)
    monkeypatch.setattr(gw, "getActiveWindow", lambda: abiertas[1])
    return abiertas


def test_buscar_y_controlar_ventanas(ventanas):
    assert desktop.list_windows() == [v.title for v in ventanas[1:]]
    assert desktop.find_window("chrome") is ventanas[3]
    assert desktop.find_window("antigraviti") is ventanas[1]
    assert desktop.find_window("spotify") is None
    assert desktop.window_action("minimizar", "outlook") == "Bandeja de entrada - Outlook"
    assert ventanas[2].hechos == ["minimize"]
    desktop.window_action("maximizar")  # sin nombre = la activa
    assert ventanas[1].hechos == ["maximize"]
    with pytest.raises(LookupError):
        desktop.window_action("enfocar", "spotify")


def test_cerrar_ventana_por_voz_pide_permiso(ventanas):
    voz = VozFalsa(confirma=False)
    handle_intent(VoiceIntent("window", "Outlook", "cerrar"), voz, threading.Event(), log=lambda s: None)
    assert ventanas[2].hechos == [] and voz.dicho[0].startswith("¿permiso? Cerrar Outlook")


def test_atajos_peligrosos_piden_permiso(monkeypatch):
    import asyncio

    from core.tool_executor import ToolExecutor

    pulsadas = []
    monkeypatch.setattr(desktop, "press_keys", lambda a: pulsadas.append(a) or a)
    monkeypatch.setattr(desktop, "active_window_title", lambda: "Documento - Word")
    ex = ToolExecutor()
    ex.ask_user = lambda h, a: False
    assert "result" in asyncio.run(ex.execute("pulsar_atajo", {"atajo": "ctrl+s"}, "id"))
    assert "rechazó" in asyncio.run(ex.execute("pulsar_atajo", {"atajo": "alt+f4"}, "id"))["error"]
    assert pulsadas == ["ctrl+s"]


# ------------------------------------------------------------- acciones rápidas
@pytest.mark.parametrize("dicho, accion", [("corrígelo", "corregir"), ("Tradúcelo al inglés", "traducir"),
                                           ("mejóralo", "mejorar"), ("resúmelo", "resumir"), ("¿qué significa?", "explicar"),
                                           ("", "explicar"), ("mmm", "explicar")])
def test_acciones_rapidas_entienden_la_orden(dicho, accion):
    assert quick_actions.parse_action(dicho) == accion


@pytest.mark.parametrize("salida, limpio", [('"Hola mundo"', "Hola mundo"), ("```\ncódigo\n```", "código"),
                                            ("Texto corregido: Hola.", "Hola.")])
def test_limpiar_salida_del_modelo(salida, limpio):
    assert quick_actions.clean_output(salida) == limpio


def test_accion_que_reemplaza_la_seleccion(monkeypatch):
    import pyperclip

    portapapeles = {"v": "lo que tenías copiado"}
    monkeypatch.setattr(pyperclip, "paste", lambda: portapapeles["v"])
    monkeypatch.setattr(pyperclip, "copy", lambda t: portapapeles.__setitem__("v", t))
    escrito = []
    monkeypatch.setattr(desktop, "type_text", escrito.append)
    monkeypatch.setattr(quick_actions, "run_model", lambda accion, texto, model: f"[{accion}] Hola, ¿qué tal?")
    voz = VozFalsa(oye=["corrígelo"])
    qa = quick_actions.QuickActions(voz, model="m")
    assert qa.handle("hola ke tal") == "[corregir] Hola, ¿qué tal?"
    assert escrito == ["[corregir] Hola, ¿qué tal?"] and portapapeles["v"] == "lo que tenías copiado"

    avisos = []
    qa = quick_actions.QuickActions(VozFalsa(oye=["explícalo"]), model="m", notify=lambda t, x: avisos.append(t))
    qa.handle("def f(): pass")
    assert portapapeles["v"] == "[explicar] Hola, ¿qué tal?" and avisos == ["JotaPe: explicar"]


def test_sin_seleccion_lo_avisa(monkeypatch):
    voz = VozFalsa()
    assert quick_actions.QuickActions(voz, model="m").handle("   ") is None
    assert "Selecciona primero" in voz.dicho[0]


# ----------------------------------------------------------------- pantalla (OCR)
def _ocr_en_espanol() -> bool:
    if shutil.which("powershell") is None:
        return False
    from core.diagnostics import check_ocr

    try:
        return check_ocr().ok
    except Exception:
        return False


# En GitHub Actions el Windows puede no traer el OCR en español: entonces se salta.
@pytest.mark.skipif(not _ocr_en_espanol(), reason="Este Windows no tiene el OCR en español")
def test_ocr_de_windows_lee_texto_con_acentos():
    from PIL import Image, ImageDraw, ImageFont

    from core.screen import ocr_image

    img = Image.new("RGB", (900, 160), "white")
    d = ImageDraw.Draw(img)
    fuente = ImageFont.truetype("arial.ttf", 32)
    d.text((20, 20), "ModuleNotFoundError: No module named 'numpy'", fill="black", font=fuente)
    d.text((20, 90), "Configuración guardada en el año 2026", fill="black", font=fuente)
    texto = ocr_image(img)
    assert "ModuleNotFoundError" in texto and "Configuración" in texto and "año 2026" in texto


def test_capturas_pequenas_se_amplian():
    from PIL import Image

    from core.screen import OCR_MAX_SIDE, OCR_MIN_HEIGHT, _ajustar_tamano

    assert _ajustar_tamano(Image.new("RGB", (400, 300))).size[1] == OCR_MIN_HEIGHT
    assert max(_ajustar_tamano(Image.new("RGB", (5000, 1200))).size) == OCR_MAX_SIDE


# ------------------------------------------------------------- icono y avisos
def test_estados_del_icono_y_aviso_de_tareas_largas(monkeypatch):
    from core import background

    asistente = background.BackgroundAssistant()
    iconos, avisos = [], []

    class Icono:
        def __setattr__(self, k, v):
            iconos.append((k, v if k == "title" else "img"))

        def notify(self, mensaje, titulo):
            avisos.append(titulo)

    asistente.icon = Icono()
    reloj = iter([100.0, 130.0, 200.0, 201.0])
    monkeypatch.setattr(background.time, "monotonic", lambda: next(reloj))
    asistente._on_state("pensando")
    asistente._on_state("hablando")   # 30 s después: tarea larga -> aviso
    asistente._on_state("pensando")
    asistente._on_state("hablando")   # 1 s: sin aviso
    assert avisos == ["Tarea terminada"]
    assert ("title", "JotaPe: pensando") in iconos and ("title", "JotaPe: hablando (di «silencio»)") in iconos
    asistente.pausa.set()
    asistente._set_icon("hablando")
    assert iconos[-1] == ("title", "JotaPe: en pausa")


# ------------------------------------------------- hora, fecha y temporizadores
from datetime import datetime as _dt  # noqa: E402

from core import timers  # noqa: E402


@pytest.mark.parametrize(
    "texto, segundos",
    [("pon un temporizador de 10 minutos", 600), ("avísame en media hora", 1800), ("una hora y media", 5400),
     ("avísame en 1,5 horas", 5400), ("2 minutos y 30 segundos", 150), ("temporizador de cinco minutos", 300),
     ("pon un temporizador", None)],
)
def test_duraciones(texto, segundos):
    assert timers.parse_duration(texto) == segundos


@pytest.mark.parametrize("h, m, frase", [(15, 25, "Son las 3 y 25 de la tarde."), (1, 0, "Es la una en punto de la madrugada."),
                                         (12, 0, "Son las 12 del mediodía."), (9, 15, "Son las 9 y cuarto de la mañana.")])
def test_hora_hablada(h, m, frase):
    assert timers.spoken_time(_dt(2026, 11, 19, h, m)) == frase


@pytest.mark.parametrize(
    "orden, esperado",
    [("¿Qué hora es?", VoiceIntent("time")), ("¿Qué día es hoy?", VoiceIntent("date")),
     ("Pon un temporizador de 10 minutos para sacar la pizza", VoiceIntent("timer", "sacar la pizza", "600")),
     ("cancela el temporizador", VoiceIntent("timer_cancel")), ("¿Cuánto falta?", VoiceIntent("timer_list")),
     ("¿Qué hora es en Japón?", None), ("La hora de la cena es a las 8", None)],
)
def test_ordenes_de_hora_y_temporizador(orden, esperado):
    assert parse_intent(orden) == esperado


def test_temporizador_suena_y_se_cancela(monkeypatch):
    avisos = []
    monkeypatch.setattr(timers, "_notifier", lambda titulo, mensaje: avisos.append(mensaje))
    hecho = threading.Event()
    timers.set_notifier(lambda t, m: (avisos.append(m), hecho.set()))
    timers.start_timer(1, "probar")
    assert hecho.wait(3) and avisos == ["Terminó el temporizador de 1 segundo: probar."]
    timers.start_timer(60)
    assert len(timers.list_timers()) == 1 and timers.cancel_timers() == 1 and timers.list_timers() == []
    with pytest.raises(ValueError):
        timers.start_timer(0)


def test_temporizador_por_voz():
    voz = VozFalsa()
    handle_intent(VoiceIntent("timer", "", "90"), voz, threading.Event(), log=lambda s: None)
    assert voz.dicho == ["Listo, temporizador de 1 minuto y 30 segundos."]
    handle_intent(VoiceIntent("timer_cancel"), voz, threading.Event(), log=lambda s: None)
    assert voz.dicho[-1] == "Cancelé el temporizador."


def test_que_dice_la_pantalla_siempre_lee_la_pantalla(no_ollama, tmp_path, monkeypatch):
    import core.screen as screen
    from core.agent import Agent
    from tests.test_agent import FakeClient, chunk, correr

    monkeypatch.setattr(screen, "read_screen", lambda whole_screen=False: "Error: falta numpy")
    agente = Agent(extensions_dir=str(tmp_path / "x"))
    agente.client = FakeClient([[chunk("Te falta instalar numpy.")]])
    eventos = correr(agente, "¿Qué error me sale?")
    assert eventos[0] == {"type": "tool_call", "tool": "leer_pantalla", "arguments": {}}
    assert "falta numpy" in agente.client.peticiones[0]["messages"][-1]["content"]
    assert agente.tool_executor.private_reads == {"leer_pantalla"}  # la pantalla cuenta como dato privado
