"""
App de escritorio (core/app.py): JotaPe en su propia ventana, sin navegador.

    python main.py --app            (o el acceso «JotaPe» del escritorio / menú Inicio)

Es la misma interfaz que la web (web/static/index.html) dentro de una ventana nativa de
Windows (pywebview + WebView2, el motor de Edge que ya trae Windows 11), con su icono en la
barra de tareas. Todo sigue siendo local: el servidor escucha solo en 127.0.0.1.

- Una sola ventana: si ya está abierta, la trae al frente.
- Si ya hay un JotaPe web corriendo (main.py --web), la ventana se conecta a él.
- El micrófono de la ventana se permite solo para la propia página de JotaPe.
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
ICON_FILE: Path = PROJECT_DIR / "web" / "static" / "jotape.ico"
APP_LOCK: Path = PROJECT_DIR / "data" / "app.lock"
WEBVIEW_DATA: Path = PROJECT_DIR / "data" / "app-webview"  # preferencias de la ventana (p. ej. «leer en voz alta»)
APP_TITLE: str = "JotaPe"
APP_ID: str = "JotaPe.Asistente"  # para que Windows la agrupe con su propio icono en la barra de tareas
SHORTCUT_NAME: str = "JotaPe.lnk"
LOADING_HTML: str = (
    "<html><body style='margin:0;height:100vh;display:grid;place-items:center;background:#f6f7f9;"
    "font:16px Segoe UI,sans-serif;color:#667080'><div style='text-align:center'>"
    "<div style='width:56px;height:56px;border-radius:50%;background:#22a05a;color:#fff;display:grid;"
    "place-items:center;font-weight:700;margin:0 auto 14px'>JP</div>Iniciando JotaPe…</div></body></html>"
)


# ------------------------------------------------------------------ servidor
def jotape_running(url: str, timeout: float = 1.0) -> bool:
    """¿Hay un JotaPe web respondiendo en `url`?"""
    try:
        with urllib.request.urlopen(url + "api/estado", timeout=timeout) as r:
            return "model" in json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return False


def start_server(port: int) -> Tuple[object, str]:
    """Arranca el servidor web en un hilo. Si el puerto está ocupado por otra cosa, usa uno libre."""
    from werkzeug.serving import make_server

    from core.reminders import start_scheduler
    from web.server import HOST, create_app, install_notice_feed

    app = create_app()
    install_notice_feed()
    start_scheduler()
    try:
        servidor = make_server(HOST, port, app, threaded=True)
    except OSError:
        servidor = make_server(HOST, 0, app, threaded=True)
    threading.Thread(target=servidor.serve_forever, daemon=True, name="jotape-app-web").start()
    url = f"http://{HOST}:{servidor.server_port}/"
    logger.info("App: servidor en %s", url)
    return servidor, url


# ------------------------------------------------------------------- ventana
def window_geometry(webview_mod=None, preferido: Tuple[int, int] = (1280, 820)) -> Tuple[int, int, Optional[int], Optional[int]]:
    """Tamaño y posición que caben en la pantalla (dejando sitio a la barra de tareas), centrada."""
    ancho, alto = preferido
    try:
        pantalla = (webview_mod.screens if webview_mod is not None else [])[0]
        sw, sh = int(pantalla.width), int(pantalla.height)
    except (IndexError, AttributeError, TypeError, ValueError):
        return ancho, alto, None, None
    ancho, alto = min(ancho, int(sw * 0.92)), min(alto, int(sh * 0.86))  # ~10 % para la barra de tareas
    return ancho, alto, max(0, (sw - ancho) // 2), max(0, int((sh * 0.94 - alto) / 2))


def _focus_existing() -> bool:
    try:
        import pygetwindow

        for ventana in pygetwindow.getWindowsWithTitle(APP_TITLE):
            if ventana.title == APP_TITLE:
                if ventana.isMinimized:
                    ventana.restore()
                ventana.activate()
                return True
    except Exception as exc:  # pygetwindow falla a veces al activar; no es grave
        logger.info("No se pudo traer la ventana al frente: %s", exc)
    return False


def _prepare_native(window, origen: str) -> None:
    """Icono de la ventana y permiso de micrófono SOLO para la página de JotaPe (en el hilo de la ventana)."""
    from System import Action  # pythonnet, lo trae pywebview en Windows

    def preparar() -> None:
        try:
            from System.Drawing import Icon

            window.native.Icon = Icon(str(ICON_FILE))
        except Exception as exc:
            logger.info("Sin icono de ventana: %s", exc)
        try:
            from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState

            def permiso(sender, e) -> None:
                propio = str(e.Uri).startswith(origen)
                if e.PermissionKind == CoreWebView2PermissionKind.Microphone and propio:
                    e.State = CoreWebView2PermissionState.Allow
                elif not propio:
                    e.State = CoreWebView2PermissionState.Deny
                logger.info("App: permiso %s para %s -> %s", e.PermissionKind, e.Uri, e.State)

            window.native.browser.webview.CoreWebView2.PermissionRequested += permiso
        except Exception as exc:
            logger.warning("No se pudo preparar el permiso del micrófono: %s", exc)

    # BeginInvoke (no Invoke): con Invoke la ventana se bloquea esperando a este hilo.
    window.native.BeginInvoke(Action(preparar))


def run_app(port: Optional[int] = None) -> int:
    """Abre la ventana de JotaPe. Devuelve el código de salida."""
    from core.background import SingleInstance
    from web.server import DEFAULT_PORT, HOST

    try:
        import webview
    except ImportError:
        print("Falta pywebview: instala las dependencias (pip install -r requirements.txt) o usa main.py --web.")
        return 1

    bloqueo = SingleInstance(APP_LOCK)
    if not bloqueo.acquire():
        print("JotaPe ya está abierto: lo traigo al frente.")
        _focus_existing()
        return 0

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)  # type: ignore[attr-defined]
        except Exception:
            pass

    port = port or DEFAULT_PORT
    estado: dict = {"servidor": None}

    # La ventana sale al momento con «Iniciando JotaPe…»; el servidor (y Ollama, que al volver de la
    # suspensión puede tardar un par de minutos) arranca mientras tanto.
    ancho, alto, x, y = window_geometry(webview)
    ventana = webview.create_window(APP_TITLE, html=LOADING_HTML, width=ancho, height=alto, x=x, y=y,
                                    min_size=(760, 520), background_color="#f6f7f9", text_select=True)

    def al_abrir(window) -> None:
        url = f"http://{HOST}:{port}/"
        try:
            if jotape_running(url):
                logger.info("App: se usa el JotaPe web que ya corre en %s", url)
            else:
                estado["servidor"], url = start_server(port)
        except Exception as exc:
            logger.exception("App: no se pudo arrancar el servidor")
            window.load_html(LOADING_HTML.replace("Iniciando JotaPe…", f"No se pudo iniciar JotaPe: {exc}"))
            return
        if sys.platform == "win32":
            for _ in range(50):  # la ventana nativa puede tardar un poco en existir
                if window.native is not None:
                    break
                time.sleep(0.1)
            try:
                _prepare_native(window, url)
            except Exception as exc:
                logger.warning("App: preparación nativa fallida: %s", exc)
        for _ in range(100):
            if jotape_running(url, timeout=0.5):
                break
            time.sleep(0.2)
        logger.info("App: cargando %s", url)
        window.load_url(url)

    WEBVIEW_DATA.mkdir(parents=True, exist_ok=True)
    logger.info("App: abriendo ventana")
    webview.start(al_abrir, ventana, private_mode=False, storage_path=str(WEBVIEW_DATA))
    if estado["servidor"] is not None:
        estado["servidor"].shutdown()
    bloqueo.release()
    logger.info("App: ventana cerrada")
    return 0


# ---------------------------------------------------------------- accesos
def _pythonw() -> str:
    exe = Path(sys.executable)
    candidato = exe.with_name("pythonw.exe")
    return str(candidato if candidato.exists() else exe)


def shortcut_folders() -> list:
    escritorio = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    inicio = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return [d for d in (escritorio, inicio) if d.is_dir()]


def create_shortcuts() -> list:
    """Accesos «JotaPe» en el escritorio y en el menú Inicio que abren la app (con su icono)."""
    creados = []
    for carpeta in shortcut_folders():
        destino = carpeta / SHORTCUT_NAME
        script = (
            "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
            "$s.TargetPath = '{exe}'; $s.Arguments = '\"{main}\" --app'; $s.WorkingDirectory = '{dir}';"
            "$s.IconLocation = '{ico},0'; $s.Description = 'JotaPe: asistente de IA local'; $s.Save()"
        ).format(lnk=str(destino).replace("'", "''"), exe=_pythonw().replace("'", "''"),
                 main=str(PROJECT_DIR / "main.py").replace("'", "''"), dir=str(PROJECT_DIR).replace("'", "''"),
                 ico=str(ICON_FILE).replace("'", "''"))
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                           capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode == 0 and destino.exists():
            creados.append(destino)
        else:
            logger.warning("No se pudo crear %s: %s", destino, r.stderr.strip())
    return creados


def launch_detached() -> None:
    """Abre la app como proceso aparte (desde el icono del segundo plano)."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([_pythonw(), str(PROJECT_DIR / "main.py"), "--app"], cwd=str(PROJECT_DIR), creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
