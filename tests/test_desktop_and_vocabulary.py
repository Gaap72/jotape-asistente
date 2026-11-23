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


# ------------------------------------------- apps de la Store y nombres parecidos
@pytest.fixture
def indice_real(monkeypatch, tmp_path):
    """El índice de verdad, con un menú Inicio falso: accesos .lnk, apps de la Store y programas registrados."""
    menu = tmp_path / "menu"
    menu.mkdir()
    for n in ("Google Chrome", "Antigravity", "Steam"):
        (menu / f"{n}.lnk").write_text("x")
    monkeypatch.setattr(desktop, "_shortcut_dirs", lambda: [menu])
    monkeypatch.setattr(desktop, "_start_apps", lambda: {
        "Microsoft Teams": "MSTeams_8wekyb3d8bbwe!MSTeams", "Outlook": "Microsoft.OutlookForWindows_8wekyb3d8bbwe!App",
        "Microsoft Store": "Microsoft.WindowsStore_8wekyb3d8bbwe!App", "Google Chrome": "Chrome", "Uninstall Node.js": "x"})
    monkeypatch.setattr(desktop, "_registered_apps", lambda: {"chrome": "C:/x/chrome.exe", "ms-teams": "C:/x/ms-teams.exe",
                                                                "blender": "C:/x/blender.exe"})
    monkeypatch.setattr(desktop, "_index_cache", (0.0, {}))
    return desktop.app_index(refresh=True)


def test_incluye_apps_de_la_store_sin_acceso_directo(indice_real):
    assert indice_real["Microsoft Teams"] == r"shell:AppsFolder\MSTeams_8wekyb3d8bbwe!MSTeams"
    assert isinstance(indice_real["Google Chrome"], Path)  # el acceso .lnk gana a la entrada del menú
    assert "Uninstall Node.js" not in indice_real
    # Programas registrados solo si no están ya con su nombre de verdad.
    assert "chrome" not in indice_real and "ms-teams" not in indice_real and "blender" in indice_real


@pytest.mark.parametrize("consulta, primera", [
    ("Teams", "Microsoft Teams"), ("teams", "Microsoft Teams"), ("correo", "Outlook"), ("tienda", "Microsoft Store"),
    ("chrome", "Google Chrome"), ("navegador", "Google Chrome"), ("blender", "blender"),
])
def test_nombres_y_sinonimos(indice_real, consulta, primera):
    assert desktop.find_apps(consulta)[0][0] == primera


def test_abre_apps_de_la_store_por_su_appid(indice_real, monkeypatch):
    lanzados = []
    monkeypatch.setattr(desktop.os, "startfile", lambda destino: lanzados.append(destino), raising=False)
    assert desktop.open_app("teams") == "Microsoft Teams"
    assert lanzados == [r"shell:AppsFolder\MSTeams_8wekyb3d8bbwe!MSTeams"]
    assert desktop.shortcut_target(indice_real["Microsoft Teams"]) is None  # no se le puede pasar una carpeta


def test_si_no_la_encuentra_vuelve_a_leer_la_lista(monkeypatch):
    lecturas = []

    def indice(refresh=False):  # como el de verdad: tras releer, la lista nueva queda guardada
        lecturas.append(refresh)
        return {"Nueva App": Path("C:/x/Nueva App.lnk")} if True in lecturas else {"Vieja": Path("C:/x/Vieja.lnk")}

    monkeypatch.setattr(desktop, "app_index", indice)
    monkeypatch.setattr(desktop, "_index_cache", (0.0, {}))
    assert desktop.find_apps("nueva app")[0][0] == "Nueva App" and True in lecturas


def test_lee_la_lista_del_menu_inicio_de_windows():
    import sys as _sys

    if _sys.platform != "win32":
        pytest.skip("solo Windows")
    apps = desktop._start_apps()
    assert len(apps) > 10 and all(isinstance(v, str) and v for v in apps.values())


@pytest.mark.parametrize("consulta, primera", [
    ("tienda de microsoft", "Microsoft Store"), ("la tienda de microsoft", "Microsoft Store"),
    ("el correo de outlook", "Outlook"), ("microsoft teams", "Microsoft Teams"),
])
def test_frases_de_varias_palabras(indice_real, consulta, primera):
    assert desktop.find_apps(consulta)[0][0] == primera


def test_no_abre_nada_si_no_esta_seguro(indice_real, monkeypatch):
    lanzados = []
    monkeypatch.setattr(desktop.os, "startfile", lambda destino: lanzados.append(destino), raising=False)
    with pytest.raises(LookupError, match="¿Te refieres a alguna de estas"):
        desktop.open_app("stim")  # se parece a «Steam», pero poco: mejor preguntar
    assert lanzados == []
