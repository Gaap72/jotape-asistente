import asyncio
from pathlib import Path

import pytest

from config.settings import settings
from core import desktop, vocabulary
from core.background import SingleInstance
from core.tool_executor import ToolExecutor
from core.vocabulary import add_user_word, build_prompt, correct_words, user_words


# ----------------------------------------------------------------- escritorio
@pytest.fixture
def indice(monkeypatch):
    apps = {n: Path(f"C:/falso/{n}.lnk") for n in
            ["Antigravity", "Antigravity IDE", "Qoder", "Google Chrome", "Roblox Studio", "Word", "Warp", "Blender 5.2"]}
    apps.update({n: Path(c) for n, c in desktop.BUILTIN_APPS.items()})
    monkeypatch.setattr(desktop, "app_index", lambda refresh=False: apps)
    return apps


@pytest.mark.parametrize(
    "consulta, primera",
    [("antigravity", "Antigravity"), ("antigraviti", "Antigravity"), ("anti gravity", "Antigravity"),
     ("coder", "Qoder"), ("chrome", "Google Chrome"), ("blender", "Blender 5.2"), ("bloc de notas", "Bloc de notas"),
     ("notepad", "Bloc de notas"), ("calculadora", "Calculadora"), ("explorador", "Explorador de archivos")],
)
def test_encuentra_apps_por_nombre_aproximado(indice, consulta, primera):
    assert desktop.find_apps(consulta)[0][0] == primera


def test_app_inexistente(indice):
    assert desktop.find_apps("xyzzy") == []
    with pytest.raises(LookupError):
        desktop.open_app("xyzzy")


def test_abrir_usa_el_comando_de_las_integradas(indice, monkeypatch):
    lanzados = []
    monkeypatch.setattr(desktop.os, "startfile", lambda destino: lanzados.append(destino), raising=False)
    assert desktop.open_app("calculadora") == "Calculadora"
    assert desktop.open_app("antigraviti") == "Antigravity"
    assert lanzados == ["calc.exe", str(Path("C:/falso/Antigravity.lnk"))]


@pytest.mark.parametrize("titulo, es", [("Windows PowerShell", True), ("Warp", True), ("Símbolo del sistema", True),
                                        ("main.py - Antigravity", False), ("Sin título: Bloc de notas", False)])
def test_detecta_terminales(titulo, es):
    assert desktop.is_terminal(titulo) is es


def test_escribir_pide_permiso_en_terminal_o_con_enter(monkeypatch):
    import tools.desktop as td

    escrito = []
    monkeypatch.setattr(td.desktop, "type_text", lambda t: escrito.append(t))
    monkeypatch.setattr(td.desktop, "press_enter", lambda: escrito.append("<ENTER>"))
    preguntas = []
    ex = ToolExecutor()
    ex.ask_user = lambda h, a: preguntas.append(a) or False
    run = lambda args: asyncio.run(ex.execute("escribir_texto", args, "id"))

    monkeypatch.setattr(td.desktop, "active_window_title", lambda: "notas.txt - Bloc de notas")
    assert "result" in run({"texto": "hola"}) and escrito == ["hola"] and preguntas == []

    assert "rechazó" in run({"texto": "hola", "enter": True})["error"]
    monkeypatch.setattr(td.desktop, "active_window_title", lambda: "Windows PowerShell")
    assert "rechazó" in run({"texto": "rm -rf *"})["error"]
    assert escrito == ["hola"] and len(preguntas) == 2 and "terminal" in preguntas[1]


# ----------------------------------------------------------------- vocabulario
VOCAB = ["JotaPe", "JP", "Python", "GitHub", "commit", "tools", "config", "KomiNote", "Proyectos IA", "Antigravity"]


@pytest.mark.parametrize(
    "oido, corregido",
    [
        ("¿Cuántos archivos hay en la carpeta TOLS?", "¿Cuántos archivos hay en la carpeta tools?"),
        ("haz un comit", "haz un commit"),
        ("abre kominot", "abre KomiNote"),
        ("todos los días como pan", "todos los días como pan"),
        ("lista la carpeta config", "lista la carpeta config"),
        ("Pyton es genial", "Python es genial"),
    ],
)
def test_corrige_palabras_mal_oidas(oido, corregido):
    assert correct_words(oido, VOCAB) == corregido


def test_prompt_es_lista_y_tiene_limite():
    largo = [f"palabra{i}" for i in range(500)]
    prompt = build_prompt(["JotaPe"] + largo)
    assert prompt.startswith("Vocabulario: JotaPe, ") and prompt.endswith(".")
    assert len(prompt) <= vocabulary.PROMPT_MAX_CHARS + 2


def test_palabras_del_usuario(monkeypatch, tmp_path):
    monkeypatch.setattr(vocabulary, "USER_VOCABULARY_FILE", tmp_path / "vocabulario.txt")
    monkeypatch.setattr(settings, "voice_vocabulary", ["Ecclesia"])
    assert add_user_word("Helldivers") is True
    assert add_user_word("helldivers") is False
    assert user_words() == ["Ecclesia", "Helldivers"]
    with pytest.raises(ValueError):
        add_user_word("   ")


def test_vocabulario_pone_nombre_y_tus_palabras_primero(monkeypatch, tmp_path):
    monkeypatch.setattr(vocabulary, "USER_VOCABULARY_FILE", tmp_path / "v.txt")
    monkeypatch.setattr(settings, "voice_vocabulary", ["Ecclesia"])
    monkeypatch.setattr(settings, "voice_wake_aliases", ["JP", "jota pe"])
    monkeypatch.setattr(vocabulary, "folder_names", lambda: ["Escuela", "Proyectos IA"])
    monkeypatch.setattr(vocabulary, "app_names", lambda: ["Antigravity", "Python"])
    v = vocabulary.build_vocabulary()
    assert v[:3] == ["JotaPe", "JP", "Ecclesia"]  # «jota pe» (con espacio) no entra; sin duplicados
    assert v[3:3 + len(vocabulary.COMMAND_WORDS)] == list(vocabulary.COMMAND_WORDS)  # luego, las de las órdenes
    assert "Escuela" in v and v.count("Python") == 1


# ------------------------------------------------------------ una sola copia
def test_solo_una_copia_en_segundo_plano(tmp_path):
    a, b = SingleInstance(tmp_path / "x.lock"), SingleInstance(tmp_path / "x.lock")
    assert a.acquire() is True
    assert b.acquire() is False
    a.release()
    assert b.acquire() is True
    b.release()


def test_buscar_carpetas(monkeypatch, tmp_path):
    for ruta in ["Programacion/Proyectos_IA/prpyecto IA", "Programacion/Escuela", "Programacion/KomiNote"]:
        (tmp_path / ruta).mkdir(parents=True)
    monkeypatch.setattr(settings, "allowed_dirs", [str(tmp_path / "Programacion")])
    assert desktop.find_folder("proyectos ia").name == "Proyectos_IA"
    assert desktop.find_folder("komi note").name == "KomiNote"
    assert desktop.find_folder("prpyecto IA").name == "prpyecto IA"  # segundo nivel
    assert desktop.find_folder("xyzzy") is None
