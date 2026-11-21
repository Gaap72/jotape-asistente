"""
Control del escritorio de Windows (core/desktop.py).

- Índice de aplicaciones: accesos directos del menú Inicio y del Escritorio.
- Abrir una aplicación por su nombre aproximado («antigraviti» -> Antigravity IDE).
- Ventana activa y espera a que aparezca la recién abierta.
- Escribir texto en la ventana activa pegándolo desde el portapapeles: es instantáneo,
  respeta acentos y no dispara el autocompletado de los editores (comillas o
  paréntesis duplicados). El portapapeles del usuario se restaura después.
"""

import ctypes
import difflib
import logging
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SHORTCUT_SUFFIXES = (".lnk", ".url", ".appref-ms")
# Accesos que no son aplicaciones que alguien quiera abrir por voz.
SKIP_WORDS = ("uninstall", "desinstalar", "readme", "léeme", "leeme", "help", "ayuda", "license", "website", "manual")
MATCH_CUTOFF: float = 0.55
INDEX_TTL_SECONDS: float = 300.0
PASTE_RESTORE_DELAY: float = 0.4
TERMINAL_HINTS = ("powershell", "símbolo del sistema", "simbolo del sistema", "command prompt", "cmd.exe",
                  "windows terminal", "terminal", "warp", "bash", "git bash", "wsl", "ubuntu")

# Aplicaciones de Windows sin acceso directo en el menú Inicio (se abren por comando).
BUILTIN_APPS: Dict[str, str] = {
    "Bloc de notas": "notepad.exe",
    "Calculadora": "calc.exe",
    "Explorador de archivos": "explorer.exe",
    "Paint": "mspaint.exe",
    "Configuración": "ms-settings:",
    "Administrador de tareas": "taskmgr.exe",
    "Símbolo del sistema": "cmd.exe",
    "Terminal": "wt.exe",
}
BUILTIN_ALIASES: Dict[str, str] = {"notepad": "Bloc de notas", "notas": "Bloc de notas", "explorador": "Explorador de archivos",
                                   "archivos": "Explorador de archivos", "ajustes": "Configuración", "cmd": "Símbolo del sistema"}

_index_cache: Tuple[float, Dict[str, Path]] = (0.0, {})


def _norm(texto: str) -> str:
    sin_acentos = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sin_acentos).split())


def _shortcut_dirs() -> List[Path]:
    """El Escritorio primero: son las aplicaciones que el usuario eligió tener a mano."""
    env = os.environ
    candidatos = [
        Path.home() / "Desktop",
        Path.home() / "OneDrive" / "Desktop",
        Path(env.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
        Path(env.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path(env.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
    ]
    return [d for d in candidatos if d.is_dir()]


def app_index(refresh: bool = False) -> Dict[str, Path]:
    """{nombre visible: ruta del acceso directo}. Se cachea unos minutos."""
    global _index_cache
    momento, indice = _index_cache
    if indice and not refresh and time.monotonic() - momento < INDEX_TTL_SECONDS:
        return indice
    nuevo: Dict[str, Path] = {}
    for carpeta in _shortcut_dirs():
        for ruta in carpeta.rglob("*"):
            if ruta.suffix.lower() not in SHORTCUT_SUFFIXES:
                continue
            nombre = re.sub(r"[™®©]", "", ruta.stem).strip()
            if any(p in nombre.lower() for p in SKIP_WORDS):
                continue
            nuevo.setdefault(nombre, ruta)  # el primero encontrado (Escritorio) gana
    for nombre, comando in BUILTIN_APPS.items():
        nuevo.setdefault(nombre, Path(comando))
    _index_cache = (time.monotonic(), nuevo)
    return nuevo


def find_apps(consulta: str, limit: int = 5) -> List[Tuple[str, float]]:
    """Aplicaciones que mejor coinciden con la consulta, con su puntuación (0-1)."""
    q = _norm(consulta)
    if not q:
        return []
    alias = {_norm(k): v for k, v in BUILTIN_ALIASES.items()}
    if q in alias:
        return [(alias[q], 1.0)]
    resultados = []
    for nombre in app_index():
        n = _norm(nombre)
        if not n:
            continue
        if q == n:
            puntos = 1.0
        elif n.startswith(q) or q in n.split():
            puntos = 0.95
        elif q in n:
            puntos = 0.9
        else:
            # Parecido de la consulta con el nombre completo o con su primera palabra («antigraviti»).
            puntos = max(
                difflib.SequenceMatcher(None, q, n).ratio(),
                difflib.SequenceMatcher(None, q, n.split()[0]).ratio(),
                difflib.SequenceMatcher(None, q.replace(" ", ""), n.replace(" ", "")).ratio(),
            )
        if puntos >= MATCH_CUTOFF:
            resultados.append((nombre, round(puntos, 3)))
    resultados.sort(key=lambda r: (-r[1], len(r[0])))
    return resultados[:limit]


def open_app(consulta: str) -> str:
    """Abre la aplicación que mejor coincide. Devuelve su nombre; error si no hay ninguna."""
    coincidencias = find_apps(consulta)
    if not coincidencias:
        raise LookupError(f"No encontré ninguna aplicación parecida a '{consulta}'.")
    nombre, puntos = coincidencias[0]
    ruta = app_index()[nombre]
    logger.info("Abriendo '%s' (%s, coincidencia %.2f) para '%s'", nombre, ruta, puntos, consulta)
    # Las integradas son comandos ('calc.exe', 'ms-settings:'), no rutas: se pasan tal cual.
    destino = BUILTIN_APPS.get(nombre, str(ruta))
    os.startfile(destino)  # type: ignore[attr-defined]  (solo Windows)
    return nombre


FOLDER_SEARCH_DEPTH: int = 2
KNOWN_FOLDERS: Dict[str, str] = {"descargas": "Downloads", "documentos": "Documents", "escritorio": "Desktop",
                                 "imagenes": "Pictures", "musica": "Music", "videos": "Videos",
                                 "programacion": "Programacion", "downloads": "Downloads", "documents": "Documents",
                                 "desktop": "Desktop"}


def find_folder(consulta: str) -> Optional[Path]:
    """Carpeta (hasta 2 niveles dentro de las carpetas permitidas) cuyo nombre más se parece."""
    from config.settings import settings

    q = _norm(consulta)
    if not q:
        return None
    if q in KNOWN_FOLDERS:
        ruta = Path.home() / KNOWN_FOLDERS[q]
        return ruta if ruta.is_dir() else None
    mejor: Tuple[float, Optional[Path]] = (0.0, None)
    pendientes = [(Path(b).expanduser(), 0) for b in settings.allowed_dirs]
    while pendientes:
        base, nivel = pendientes.pop(0)
        try:
            hijos = [h for h in base.iterdir() if h.is_dir() and not h.name.startswith((".", "$"))]
        except OSError:
            continue
        for hijo in hijos:
            n = _norm(hijo.name)
            puntos = 1.0 if n == q else max(
                difflib.SequenceMatcher(None, q, n).ratio(),
                difflib.SequenceMatcher(None, q.replace(" ", ""), n.replace(" ", "")).ratio(),
            )
            if puntos > mejor[0]:
                mejor = (puntos, hijo)
            if nivel + 1 < FOLDER_SEARCH_DEPTH and hijo.name not in ("node_modules", "venv", ".git"):
                pendientes.append((hijo, nivel + 1))
    return mejor[1] if mejor[0] >= 0.75 else None


def open_folder(consulta: str) -> Path:
    ruta = find_folder(consulta)
    if ruta is None:
        raise LookupError(f"No encontré ninguna carpeta parecida a '{consulta}'.")
    logger.info("Abriendo carpeta %s para '%s'", ruta, consulta)
    os.startfile(str(ruta))  # type: ignore[attr-defined]
    return ruta


# ------------------------------------------------------- abrir carpeta en una app
_targets: Dict[str, Tuple[str, str]] = {}
# Editores que instalan un comando propio (útil si su acceso directo no tiene programa).
EDITOR_COMMANDS: Dict[str, str] = {"visual studio code": "code", "vs code": "code", "cursor": "cursor",
                                   "windsurf": "windsurf", "antigravity": "antigravity"}


def shortcut_target(ruta: Path) -> Optional[Tuple[str, str]]:
    """(programa, argumentos) de un acceso directo .lnk; None si no tiene (accesos «anunciados» de Windows)."""
    import subprocess

    clave = str(ruta)
    if clave not in _targets:
        if ruta.suffix.lower() != ".lnk":
            return None
        # Con -Command, PowerShell no pasa argumentos extra a $args: la ruta va dentro, con '' escapadas.
        literal = clave.replace("'", "''")
        comando = (f"$l=(New-Object -ComObject WScript.Shell).CreateShortcut('{literal}'); "
                   "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $l.TargetPath; $l.Arguments")
        salida = subprocess.run(["powershell", "-NoProfile", "-Command", comando], capture_output=True,
                                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lineas = salida.stdout.decode("utf-8", errors="replace").splitlines() + ["", ""]
        _targets[clave] = (lineas[0].strip(), lineas[1].strip())
    programa, argumentos = _targets[clave]
    return (programa, argumentos) if programa.lower().endswith(".exe") else None


def open_in_app(objetivo: str, aplicacion: str) -> Tuple[str, Path]:
    """
    Abre una carpeta (o archivo) con una aplicación concreta: «abre prpyecto IA en Antigravity».
    Devuelve (nombre de la app, ruta abierta).
    """
    import subprocess

    ruta = Path(objetivo).expanduser()
    if not ruta.exists():
        ruta = find_folder(objetivo)
    if ruta is None:
        raise LookupError(f"No encontré ninguna carpeta parecida a '{objetivo}'.")
    coincidencias = find_apps(aplicacion)
    if not coincidencias:
        raise LookupError(f"No encontré ninguna aplicación parecida a '{aplicacion}'.")
    for nombre, _ in coincidencias:
        if nombre in BUILTIN_APPS and BUILTIN_APPS[nombre].endswith(".exe"):
            programa, argumentos = BUILTIN_APPS[nombre], ""
        else:
            destino = shortcut_target(app_index()[nombre])
            cli = shutil.which(EDITOR_COMMANDS.get(_norm(nombre), ""))
            if destino is None and cli:
                destino = (cli, "")  # editores con comando propio: «code» para VS Code
            if destino is None:
                continue  # acceso sin programa (p. ej. «Antigravity IDE»): se prueba la siguiente coincidencia
            programa, argumentos = destino
        comando = [programa, *argumentos.split(), str(ruta)] if argumentos else [programa, str(ruta)]
        subprocess.Popen(comando, close_fds=True)
        logger.info("Abriendo %s con %s (%s)", ruta, nombre, programa)
        return nombre, ruta
    raise LookupError(f"'{coincidencias[0][0]}' no permite abrir una carpeta directamente.")


# ------------------------------------------------------------------- ventanas
SYSTEM_WINDOWS = ("program manager", "windows input experience", "nvidia geforce overlay", "status",
                  "configuración", "microsoft text input application")
WINDOW_ACTIONS = ("enfocar", "minimizar", "maximizar", "restaurar", "cerrar")


def list_windows() -> List[str]:
    """Títulos de las ventanas abiertas que una persona reconocería."""
    import pygetwindow as gw

    titulos = []
    for w in gw.getAllWindows():
        t = (w.title or "").strip()
        if t and w.visible and _norm(t) not in {_norm(s) for s in SYSTEM_WINDOWS} and t not in titulos:
            titulos.append(t)
    return titulos


def find_window(consulta: str):
    """La ventana cuyo título mejor coincide («chrome», «antigravity», «teams»). None si ninguna."""
    import pygetwindow as gw

    q = _norm(consulta)
    mejor, puntos_mejor = None, 0.0
    for w in gw.getAllWindows():
        t = (w.title or "").strip()
        if not t or not w.visible or _norm(t) in {_norm(s) for s in SYSTEM_WINDOWS}:
            continue
        n = _norm(t)
        if q in n.split() or n.startswith(q):
            puntos = 1.0
        elif q in n:
            puntos = 0.9
        else:
            # El nombre de la app suele ir al final del título: «main.py - Antigravity».
            # Se parte el título ORIGINAL (al normalizar desaparecen los guiones) y se comparan
            # también sus palabras sueltas («antigraviti» ~ «antigravity»).
            partes = [_norm(p) for p in re.split(r"[-|—–:]", t) if _norm(p)]
            puntos = max(difflib.SequenceMatcher(None, q, parte).ratio() for parte in partes + n.split())
        if puntos > puntos_mejor:
            mejor, puntos_mejor = w, puntos
    return mejor if puntos_mejor >= 0.7 else None


def window_action(accion: str, consulta: str = "") -> str:
    """Enfoca, minimiza, maximiza, restaura o cierra una ventana (sin nombre = la activa)."""
    import pygetwindow as gw

    if accion not in WINDOW_ACTIONS:
        raise ValueError(f"Acción de ventana desconocida '{accion}'. Válidas: {', '.join(WINDOW_ACTIONS)}.")
    ventana = find_window(consulta) if consulta else gw.getActiveWindow()
    if ventana is None:
        raise LookupError(f"No encontré ninguna ventana abierta parecida a '{consulta}'.")
    titulo = ventana.title
    if accion == "enfocar":
        if ventana.isMinimized:
            ventana.restore()
        try:
            ventana.activate()
        except Exception:
            # Windows a veces niega el foco a otro proceso: minimizar y restaurar lo trae al frente.
            ventana.minimize()
            ventana.restore()
    elif accion == "minimizar":
        ventana.minimize()
    elif accion == "maximizar":
        ventana.maximize()
    elif accion == "restaurar":
        ventana.restore()
    else:
        ventana.close()
    logger.info("Ventana %s: %s", accion, titulo)
    return titulo


# --------------------------------------------------------------------- atajos
SHORTCUTS: Dict[str, str] = {
    "guarda": "ctrl+s", "guardar": "ctrl+s", "copia": "ctrl+c", "copiar": "ctrl+c", "pega": "ctrl+v", "pegar": "ctrl+v",
    "corta": "ctrl+x", "deshaz": "ctrl+z", "deshacer": "ctrl+z", "rehaz": "ctrl+y", "selecciona todo": "ctrl+a",
    "busca en la pagina": "ctrl+f", "nueva pestana": "ctrl+t", "cierra la pestana": "ctrl+w", "siguiente pestana": "ctrl+tab",
    "pestana anterior": "ctrl+shift+tab", "recarga": "f5", "actualiza": "f5", "pantalla completa": "f11",
    "muestra el escritorio": "windows+d", "muestrame el escritorio": "windows+d", "ve al escritorio": "windows+d",
    "cambia de ventana": "alt+tab", "captura de pantalla": "windows+shift+s",
    "sube el volumen": "volume up", "baja el volumen": "volume down", "silencia": "volume mute", "quita el silencio": "volume mute",
    "pausa": "play/pause media", "reproduce": "play/pause media", "siguiente cancion": "next track",
    "cancion anterior": "previous track", "acerca": "ctrl+plus", "aleja": "ctrl+minus",
}
VOLUME_REPEAT = 5  # cada «sube el volumen» = 5 pasos (10 %)
RISKY_KEYS = ("alt+f4", "ctrl+w", "ctrl+q", "ctrl+shift+w", "shift+delete", "delete", "ctrl+shift+delete", "windows+l")


SHORTCUT_EXTRA_WORDS = 2  # «guarda el archivo» = «guarda» + 2 palabras de relleno


def resolve_shortcut(texto: str, strict: bool = False) -> Optional[str]:
    """
    «guarda el archivo» -> 'ctrl+s'. None si no es un atajo conocido.
    strict: la frase debe ser casi solo el atajo; así «reproduce música en YouTube»
    no se confunde con la tecla de reproducir.
    """
    plano = _norm(texto)
    palabras = len(plano.split())
    for frase in sorted(SHORTCUTS, key=len, reverse=True):  # las frases largas primero («cierra la pestaña»)
        if re.search(rf"\b{re.escape(frase)}\b", plano):
            if strict and palabras > len(frase.split()) + SHORTCUT_EXTRA_WORDS:
                return None
            return SHORTCUTS[frase]
    return None


def press_keys(atajo: str) -> str:
    import keyboard

    atajo = atajo.strip().lower()
    repeticiones = VOLUME_REPEAT if atajo in ("volume up", "volume down") else 1
    for _ in range(repeticiones):
        keyboard.send(atajo)
    logger.info("Teclas: %s ×%d", atajo, repeticiones)
    return atajo


def active_window_title() -> str:
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetForegroundWindow()
        largo = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(largo + 1)
        user32.GetWindowTextW(hwnd, buffer, largo + 1)
        return buffer.value
    except Exception:
        return ""


def is_terminal(titulo: str) -> bool:
    bajo = titulo.lower()
    return any(h in bajo for h in TERMINAL_HINTS)


def wait_for_window(nombre_app: str, timeout: float = 10.0) -> bool:
    """Espera a que la ventana activa sea la de la aplicación (alguna palabra de su nombre en el título)."""
    palabras = [p for p in _norm(nombre_app).split() if len(p) >= 3] or [_norm(nombre_app)]
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        titulo = _norm(active_window_title())
        if any(p in titulo for p in palabras):
            return True
        time.sleep(0.25)
    return False


def type_text(texto: str) -> None:
    """Escribe en la ventana activa (pegando) y restaura el portapapeles."""
    import keyboard
    import pyperclip

    if not texto:
        return
    anterior: Optional[str]
    try:
        anterior = pyperclip.paste()
    except Exception:
        anterior = None
    pyperclip.copy(texto)
    keyboard.send("ctrl+v")
    time.sleep(PASTE_RESTORE_DELAY)  # da tiempo a la aplicación a leer el portapapeles
    if anterior is not None:
        try:
            pyperclip.copy(anterior)
        except Exception:
            pass


def press_enter() -> None:
    import keyboard

    keyboard.send("enter")


def delete_chars(n: int) -> None:
    import keyboard

    for _ in range(max(0, n)):
        keyboard.send("backspace")
