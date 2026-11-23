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
import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

logger = logging.getLogger(__name__)

SHORTCUT_SUFFIXES = (".lnk", ".url", ".appref-ms")
# Accesos que no son aplicaciones que alguien quiera abrir por voz.
SKIP_WORDS = ("uninstall", "desinstalar", "readme", "léeme", "leeme", "help", "ayuda", "license", "website", "manual")
MATCH_CUTOFF: float = 0.55
OPEN_MIN_SCORE: float = 0.8  # por debajo, no se abre nada: se pregunta cuál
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

_index_cache: Tuple[float, Dict[str, Union[Path, str]]] = (0.0, {})
# La lista de apps se guarda en disco: leerla de Windows cuesta ~3 s (Get-StartApps), del archivo, milisegundos.
# Al arrancar se usa la guardada y se vuelve a leer la de Windows en segundo plano.
APPS_CACHE_FILE: Path = Path(__file__).resolve().parent.parent / "data" / "indice_apps.json"
APPS_CACHE_MAX_AGE: float = 7 * 24 * 3600
_refresco_en_curso = threading.Event()


def _save_apps(indice: Dict[str, Union[Path, str]]) -> None:
    try:
        APPS_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        datos = {"guardado": time.time(),
                 "apps": {n: (["ruta", str(v)] if isinstance(v, Path) else ["texto", v]) for n, v in indice.items()}}
        tmp = APPS_CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, APPS_CACHE_FILE)
    except OSError as exc:
        logger.debug("No se pudo guardar la lista de apps: %s", exc)


def _load_apps() -> Optional[Dict[str, Union[Path, str]]]:
    try:
        datos = json.loads(APPS_CACHE_FILE.read_text(encoding="utf-8"))
        if time.time() - float(datos.get("guardado", 0)) > APPS_CACHE_MAX_AGE:
            return None
        return {n: (Path(v) if t == "ruta" else v) for n, (t, v) in datos["apps"].items()} or None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _refresh_in_background() -> None:
    if _refresco_en_curso.is_set():
        return
    _refresco_en_curso.set()

    def trabajo() -> None:
        try:
            app_index(refresh=True)
        except Exception as exc:
            logger.debug("No se pudo releer la lista de apps: %s", exc)
        finally:
            _refresco_en_curso.clear()

    threading.Thread(target=trabajo, name="indice-apps", daemon=True).start()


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


STORE_PREFIX: str = "shell:AppsFolder\\"


def _clean_name(nombre: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[™®©]", "", nombre)).strip()


def _start_apps() -> Dict[str, str]:
    """{nombre: AppID} de TODAS las apps del menú Inicio, también las de la Microsoft Store (Teams, Outlook,
    Fotos, WhatsApp…), que no tienen acceso directo .lnk. Medido: faltaban 56 de 152, entre ellas Teams."""
    import json
    import subprocess

    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
            capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        datos = json.loads(r.stdout.decode("utf-8", errors="replace") or "[]")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.info("No se pudo leer la lista de apps del menú Inicio: %s", exc)
        return {}
    if isinstance(datos, dict):
        datos = [datos]
    return {_clean_name(a.get("Name") or ""): str(a.get("AppID") or "") for a in datos if a.get("Name") and a.get("AppID")}


def _registered_apps() -> Dict[str, str]:
    """Programas registrados en Windows (App Paths: «chrome», «excel», «code»…) aunque no estén en el menú."""
    try:
        import winreg
    except ImportError:
        return {}
    apps: Dict[str, str] = {}
    for raiz in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            clave = winreg.OpenKey(raiz, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
        except OSError:
            continue
        with clave:
            for i in range(winreg.QueryInfoKey(clave)[0]):
                try:
                    exe = winreg.EnumKey(clave, i)
                    with winreg.OpenKey(clave, exe) as sub:
                        ruta = str(winreg.QueryValue(sub, None) or "").strip('"')
                except OSError:
                    continue
                if ruta.lower().endswith(".exe") and Path(ruta).exists():
                    apps.setdefault(Path(exe).stem, ruta)
    return apps


def app_index(refresh: bool = False) -> Dict[str, Union[Path, str]]:
    """{nombre visible: acceso directo, AppID de la Store («shell:AppsFolder\\…», texto) o programa}. Se cachea unos minutos.

    Orden de preferencia: accesos del Escritorio y del menú Inicio, apps del menú Inicio sin acceso
    (Store y sistema), integradas de Windows y, por último, programas registrados (App Paths)."""
    global _index_cache
    momento, indice = _index_cache
    if indice and not refresh and time.monotonic() - momento < INDEX_TTL_SECONDS:
        return indice
    if not indice and not refresh:
        guardado = _load_apps()
        if guardado:
            _index_cache = (time.monotonic(), guardado)
            _refresh_in_background()  # por si instalaste o quitaste algo desde la última vez
            return guardado
    nuevo: Dict[str, Union[Path, str]] = {}
    for carpeta in _shortcut_dirs():
        for ruta in carpeta.rglob("*"):
            if ruta.suffix.lower() not in SHORTCUT_SUFFIXES:
                continue
            nombre = _clean_name(ruta.stem)
            if any(p in nombre.lower() for p in SKIP_WORDS):
                continue
            nuevo.setdefault(nombre, ruta)  # el primero encontrado (Escritorio) gana
    vistos = {_norm(n) for n in nuevo}
    for nombre, app_id in _start_apps().items():
        if _norm(nombre) not in vistos and not any(p in nombre.lower() for p in SKIP_WORDS):
            nuevo[nombre] = STORE_PREFIX + app_id  # texto tal cual: Path alteraría el AppID
            vistos.add(_norm(nombre))
    for nombre, comando in BUILTIN_APPS.items():
        nuevo.setdefault(nombre, Path(comando))
    # Programas registrados: solo los que no están ya con su nombre de verdad («chrome» ya es «Google Chrome»,
    # «ms-teams» ya es «Microsoft Teams»): si no, el nombre técnico ganaría al que conoce la persona.
    palabras = {p for n in vistos for p in n.split() if len(p) >= 4}
    for nombre, exe in _registered_apps().items():
        n = _norm(nombre)
        if n not in vistos and not any(p in palabras for p in n.split() if len(p) >= 4):
            nuevo.setdefault(nombre, Path(exe))
    _index_cache = (time.monotonic(), nuevo)
    _save_apps(nuevo)
    return nuevo


# Nombres con que la gente pide una app que en Windows se llama de otra forma (o en otro idioma).
APP_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "correo": ("outlook", "mail"), "email": ("outlook", "mail"), "mail": ("outlook",),
    "tienda": ("microsoft store",), "store": ("microsoft store",), "calendario": ("calendar", "outlook"),
    "reloj": ("clock", "alarmas"), "alarma": ("reloj", "clock"), "fotos": ("photos",), "camara": ("camera",),
    "recortes": ("herramienta recortes", "snipping tool"), "captura": ("herramienta recortes", "snipping tool"),
    "configuracion": ("settings", "configuracion"), "ajustes": ("settings",), "word": ("winword",),
    "navegador": ("google chrome", "microsoft edge", "firefox", "opera", "brave"), "internet": ("google chrome", "microsoft edge"),
    "teams": ("microsoft teams",), "whats": ("whatsapp",), "vscode": ("visual studio code", "code"), "vs code": ("visual studio code", "code"),
    "visual": ("visual studio code",), "musica": ("spotify", "reproductor multimedia"), "notas": ("bloc de notas", "notas rapidas"),
    "terminal": ("terminal", "windows terminal", "powershell"), "consola": ("terminal", "simbolo del sistema", "powershell"),
}


# Palabras sueltas en español -> como suelen aparecer en los nombres de las apps (para frases de varias palabras:
# «la tienda de microsoft» -> «Microsoft Store»).
WORD_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "tienda": ("store",), "correo": ("mail", "outlook"), "fotos": ("photos",), "camara": ("camera",), "reloj": ("clock",),
    "configuracion": ("settings",), "ajustes": ("settings",), "calendario": ("calendar",), "notas": ("notes", "notepad"),
    "recortes": ("snipping",), "grabadora": ("recorder",), "seguridad": ("security",), "mapas": ("maps",),
    "tiempo": ("weather",), "noticias": ("news",), "juegos": ("games",), "terminal": ("terminal",), "codigo": ("code",),
}
GENERIC_WORDS = frozenset({"windows", "microsoft"})
QUERY_STOPWORDS = frozenset({"de", "del", "la", "el", "los", "las", "mi", "app", "aplicacion", "programa", "en", "para", "a"})


def _words_score(q: str, n: str) -> float:
    """Todas las palabras de la consulta (o un sinónimo suyo) aparecen en el nombre: «tienda de microsoft» ~ «Microsoft Store»."""
    if len(q.split()) < 2:
        return 0.0  # una sola palabra ya la cubren las otras comparaciones
    nombre = n.split()
    # «windows»/«microsoft» sobran si el nombre no los lleva («configuración de windows» = «Configuración»).
    consulta = [w for w in q.split() if w not in QUERY_STOPWORDS and (w not in GENERIC_WORDS or w in nombre)]
    if not consulta or not nombre:
        return 0.0
    mejores = []
    for w in consulta:
        variantes = (w, *WORD_SYNONYMS.get(w, ()))
        mejores.append(max(difflib.SequenceMatcher(None, v, p).ratio() for v in variantes for p in nombre))
    if min(mejores) < 0.8:
        return 0.0
    return 0.9 + 0.05 * (sum(mejores) / len(mejores) - 0.8) / 0.2  # 0,90-0,95


def _score(q: str, n: str) -> float:
    if q == n:
        return 1.0
    palabras = n.split()
    if n.startswith(q) or q in palabras:
        return 0.95
    if q in n:
        return 0.9
    # Parecido con el nombre completo, sin espacios, palabra a palabra o con CUALQUIERA de sus palabras
    # («tims» ~ «Microsoft Teams»).
    return max(
        _words_score(q, n),
        difflib.SequenceMatcher(None, q, n).ratio(),
        difflib.SequenceMatcher(None, q.replace(" ", ""), n.replace(" ", "")).ratio(),
        *(difflib.SequenceMatcher(None, q, p).ratio() * (1.0 if i == 0 else 0.97) for i, p in enumerate(palabras) if len(p) >= 3),
    )


def find_apps(consulta: str, limit: int = 5, _reintento: bool = False) -> List[Tuple[str, float]]:
    """Aplicaciones que mejor coinciden con la consulta, con su puntuación (0-1).

    Prueba también sinónimos («correo» -> Outlook) y, si no hay ninguna buena, vuelve a leer la lista de
    apps una vez (por si se acaba de instalar)."""
    q = _norm(consulta)
    if not q:
        return []
    alias = {_norm(k): v for k, v in BUILTIN_ALIASES.items()}
    if q in alias:
        return [(alias[q], 1.0)]
    from core import task_memory

    aprendida = task_memory.app_alias(q)  # p. ej. «tims» -> Microsoft Teams, aprendido cuando lo corregiste
    if aprendida and aprendida in app_index():
        return [(aprendida, 1.0)]
    consultas = [q, *(_norm(s) for s in APP_SYNONYMS.get(q, ()))]
    resultados = []
    for nombre in app_index():
        n = _norm(nombre)
        if not n:
            continue
        # Un sinónimo cuenta casi como el nombre (0,97): si la app se llama igual que lo pedido, gana ella.
        puntos = max(_score(c, n) * (1.0 if i == 0 else 0.97) for i, c in enumerate(consultas))
        if puntos >= MATCH_CUTOFF:
            resultados.append((nombre, round(puntos, 3)))
    resultados.sort(key=lambda r: (-r[1], len(r[0])))
    if not _reintento and (not resultados or resultados[0][1] < 0.85) and time.monotonic() - _index_cache[0] > 20:
        app_index(refresh=True)  # quizá se acaba de instalar: se vuelve a leer la lista (una vez)
        return find_apps(consulta, limit, _reintento=True)
    return resultados[:limit]


def open_app(consulta: str) -> str:
    """Abre la aplicación que mejor coincide. Devuelve su nombre; error si no hay ninguna."""
    coincidencias = find_apps(consulta)
    if not coincidencias:
        raise LookupError(f"No encontré ninguna aplicación parecida a '{consulta}'.")
    nombre, puntos = coincidencias[0]
    if puntos < OPEN_MIN_SCORE:
        # Mejor preguntar que abrir otra cosa («la tienda de microsoft» abría Microsoft Edge).
        opciones = ", ".join(n for n, _ in coincidencias[:4])
        raise LookupError(f"No estoy seguro de qué aplicación es '{consulta}'. ¿Te refieres a alguna de estas: {opciones}? "
                          "Pregúntale al usuario cuál, sin abrir ninguna.")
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
        if not clave.lower().endswith(".lnk"):  # apps de la Store, integradas…: no tienen programa al que pasar una carpeta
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
