"""Proyectos (tipo y comandos), panel de la web y app de escritorio."""

import json
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from config.settings import settings
from core import jobs, projects, reminders, timers, watchers
from core.agent import Agent
from web.server import NOTICES, WebSession, create_app, install_notice_feed

H = {"X-JotaPe": "1"}


# ------------------------------------------------------------------ proyectos
def _crear(carpeta, archivos):
    carpeta.mkdir(parents=True, exist_ok=True)
    for nombre, contenido in archivos.items():
        ruta = carpeta / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(contenido, encoding="utf-8")
    return carpeta


def test_node_con_scripts_y_gestor(tmp_path):
    p = projects.detect(_crear(tmp_path / "web", {
        "package.json": json.dumps({"scripts": {"dev": "next dev", "build": "next build", "test": "jest"},
                                    "dependencies": {"next": "15"}}),
        "pnpm-lock.yaml": ""}))
    assert p.tipos == ["Node · Next.js"]
    assert p.comandos == {"instalar": "pnpm install", "compilar": "pnpm run build", "ejecutar": "pnpm run dev",
                          "probar": "pnpm run test"}


def test_npm_test_por_defecto_no_cuenta(tmp_path):
    p = projects.detect(_crear(tmp_path / "x", {"package.json": json.dumps(
        {"main": "index.js", "scripts": {"test": "echo \"Error: no test specified\" && exit 1"}})}))
    assert p.comandos == {"instalar": "npm install", "ejecutar": "node index.js"}


def test_dotnet_solo_sugiere_test_si_hay_pruebas(tmp_path):
    sin = projects.detect(_crear(tmp_path / "a", {"App.csproj": "<Project Sdk='Microsoft.NET.Sdk'/>"}))
    assert sin.tipos == [".NET"] and "probar" not in sin.comandos
    assert sin.comandos["ejecutar"] == 'dotnet run --project "App.csproj"'
    con = projects.detect(_crear(tmp_path / "b", {"B.csproj": "<PackageReference Include='xunit'/>"}))
    assert con.comandos["probar"] == 'dotnet test "B.csproj"'


def test_python_usa_su_venv(tmp_path):
    p = projects.detect(_crear(tmp_path / "py", {"requirements.txt": "", "main.py": "", "tests/test_x.py": "",
                                                  "venv/Scripts/python.exe": ""}))
    assert p.tipos == ["Python"]
    assert p.comandos["ejecutar"] == "venv\\Scripts\\python.exe main.py"
    assert p.comandos["probar"] == "venv\\Scripts\\python.exe -m pytest -q"


@pytest.mark.parametrize("archivos, tipo, comando", [
    ({"composer.json": "{}", "artisan": ""}, "PHP · Laravel", ("ejecutar", "php artisan serve")),
    ({"default.project.json": "{}"}, "Roblox · Rojo", ("ejecutar", "rojo serve")),
    ({"Cargo.toml": ""}, "Rust", ("compilar", "cargo build")),
    ({"index.html": ""}, "Web estática", ("ejecutar", "start index.html")),
])
def test_otros_tipos(tmp_path, archivos, tipo, comando):
    p = projects.detect(_crear(tmp_path / "p", archivos))
    assert tipo in p.tipos and p.comandos[comando[0]] == comando[1]


def test_rama_y_descripcion(tmp_path):
    p = projects.detect(_crear(tmp_path / "r", {".git/HEAD": "ref: refs/heads/main\n",
                                                 "README.md": "# Mi app\n\n![logo](x.png)\nGestor de tareas para la escuela"}))
    assert p.rama == "main" and p.descripcion == "Mi app" and p.tipos == []


def test_una_carpeta_cualquiera_no_es_proyecto(tmp_path):
    assert projects.detect(_crear(tmp_path / "fotos", {"a.jpg": ""})) is None


def test_lista_sin_entrar_en_proyectos_ni_dependencias(tmp_path):
    raiz = tmp_path / "Programacion"
    _crear(raiz / "Escuela" / "miriam" / "Listas", {"Listas.csproj": ""})
    _crear(raiz / "web", {"package.json": "{}", "sub/package.json": "{}"})  # sub no cuenta: está dentro de web
    _crear(raiz / "node_modules" / "lib", {"package.json": "{}"})
    nombres = sorted(p.nombre for p in projects.list_projects([str(raiz)]))
    assert nombres == ["Listas", "web"]


def test_busca_por_nombre_aproximado(tmp_path, monkeypatch):
    raiz = tmp_path / "Programacion"
    _crear(raiz / "KomiNote" / "notas", {"package.json": "{}"})
    _crear(raiz / "Escuela" / "miriam" / "Practica1_Listas", {"P.csproj": ""})
    monkeypatch.setattr(settings, "allowed_dirs", [str(raiz)])
    assert projects.find_project("practica 1 listas").nombre == "Practica1_Listas"
    assert projects.find_project("KomiNote notas").ruta.endswith("notas")
    with pytest.raises(LookupError):
        projects.find_project("algo que no existe xyz")


def test_herramienta_avisa_si_no_sabe_los_comandos(tmp_path, monkeypatch):
    from tools.projects import info_proyecto

    carpeta = _crear(tmp_path / "repo", {".git/HEAD": "ref: refs/heads/dev"})
    datos = info_proyecto(str(carpeta))
    assert datos["rama"] == "dev" and "aviso" in datos


# ---------------------------------------------------------------------- panel
@pytest.fixture
def web(no_ollama, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "JOBS_DIR", tmp_path / "tareas")
    sesion = WebSession(agent_factory=lambda ask_user: Agent(extensions_dir=str(tmp_path / "x"), ask_user=ask_user))
    return create_app(sesion).test_client()


def test_panel_vacio(web):
    d = web.get("/api/panel").get_json()
    assert d == {"tareas": [], "vigilancias": [], "recordatorios": [], "avisos": d["avisos"]}


@pytest.mark.skipif(sys.platform != "win32", reason="los comandos usan cmd.exe")
def test_panel_tareas_salida_y_detener(web, sandbox):
    res = jobs.run_command("ping -n 30 127.0.0.1", str(sandbox), espera=1)
    tarea = web.get("/api/panel").get_json()["tareas"][0]
    assert tarea["id"] == res["tarea"] and tarea["activa"] is True
    assert web.get(f"/api/tareas/{tarea['id']}").get_json()["activa"] is True
    assert web.post(f"/api/tareas/{tarea['id']}/detener").status_code == 403  # sin cabecera: bloqueado
    assert web.post(f"/api/tareas/{tarea['id']}/detener", headers=H).get_json()["estado"] == "detenida"
    assert web.get("/api/tareas/999").status_code == 404


def test_panel_vigilancias_y_recordatorios(web, sandbox):
    v = watchers.add_folder_watch(str(sandbox), "*.pdf")
    r = reminders.add_reminder(datetime.now() + timedelta(days=1), "junta", "semanal")
    d = web.get("/api/panel").get_json()
    assert d["vigilancias"][0]["descripcion"].startswith("archivos nuevos «*.pdf»")
    assert d["recordatorios"][0]["repite"] is True and d["recordatorios"][0]["texto"] == "Junta"
    assert web.delete(f"/api/vigilancias/{v.id}").status_code == 403
    assert web.delete(f"/api/vigilancias/{v.id}", headers=H).get_json()["ok"]
    assert web.delete(f"/api/recordatorios/{r.id}", headers=H).get_json()["ok"]
    assert web.delete(f"/api/recordatorios/{r.id}", headers=H).status_code == 404
    assert web.get("/api/panel").get_json()["vigilancias"] == []


def test_avisos_en_la_ventana(web, monkeypatch):
    llegados = []
    monkeypatch.setattr(timers, "_notifier", lambda t, m: llegados.append(m))
    install_notice_feed()
    install_notice_feed()  # dos veces no duplica
    timers._notifier("⏰ JotaPe", "Terminó el temporizador")
    assert llegados == ["Terminó el temporizador"]
    ultimo = NOTICES[-1]
    assert ultimo["mensaje"] == "Terminó el temporizador"
    avisos = web.get(f"/api/panel?avisos_desde={ultimo['id'] - 1}").get_json()["avisos"]
    assert [a["mensaje"] for a in avisos] == ["Terminó el temporizador"]
    assert web.get(f"/api/panel?avisos_desde={ultimo['id']}").get_json()["avisos"] == []


def test_proyectos_en_la_web(web, tmp_path, monkeypatch):
    raiz = tmp_path / "Programacion"
    _crear(raiz / "app", {"package.json": json.dumps({"scripts": {"dev": "vite"}})})
    monkeypatch.setattr(settings, "allowed_dirs", [str(raiz)])
    lista = web.get("/api/proyectos").get_json()
    assert lista[0]["nombre"] == "app" and lista[0]["comandos"]["ejecutar"] == "npm run dev"
    # Solo se abren proyectos detectados (no cualquier ruta que mande la página).
    malo = web.post("/api/proyectos/abrir", json={"ruta": "C:\\Windows"}, headers=H)
    assert malo.status_code == 400


def test_favicon(web):
    assert web.get("/favicon.ico").status_code == 200


# ------------------------------------------------------------------------ app
def test_ventana_cabe_en_la_pantalla():
    from core.app import window_geometry

    pequena = SimpleNamespace(screens=[SimpleNamespace(width=1536, height=864)])
    ancho, alto, x, y = window_geometry(pequena)
    assert (ancho, alto) == (1280, 743) and x == 128 and y + alto < 864 - 40  # por encima de la barra de tareas
    grande = SimpleNamespace(screens=[SimpleNamespace(width=2560, height=1440)])
    assert window_geometry(grande)[:2] == (1280, 820)
    assert window_geometry(SimpleNamespace(screens=[]))[2:] == (None, None)


def test_detecta_si_hay_un_jotape_corriendo():
    from core.app import jotape_running

    assert jotape_running("http://127.0.0.1:9/", timeout=0.2) is False


def test_accesos_con_ruta_y_icono(tmp_path, monkeypatch):
    from core import app

    llamadas = []

    def falso(cmd, **kw):
        llamadas.append(cmd[-1])
        (tmp_path / app.SHORTCUT_NAME).write_text("lnk")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(app, "shortcut_folders", lambda: [tmp_path])
    monkeypatch.setattr(app.subprocess, "run", falso)
    assert app.create_shortcuts() == [tmp_path / app.SHORTCUT_NAME]
    script = llamadas[0]
    assert "--app" in script and "jotape.ico" in script and "pythonw.exe" in script.lower()


def test_main_acepta_app():
    import main

    assert main.parse_args(["--app"]).app is True and main.parse_args(["--crear-accesos"]).crear_accesos is True


def test_puerto_cerrado():
    from core.ollama_setup import _port_open

    assert _port_open("http://127.0.0.1:9/v1") is False
