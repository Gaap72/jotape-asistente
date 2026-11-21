"""
Lanzador de JotaPe en segundo plano, sin ventana de consola.

Doble clic aquí (o en el acceso directo que crea instalar_inicio.ps1) y quedará
escuchando: di «JotaPe» o «JP» y tu petición. El icono verde junto al reloj
permite pausar o salir. Se ejecuta con el Python del venv (pythonw.exe).
"""

import os
import sys

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(PROJECT_DIR)  # rutas relativas (.env, models/, data/) desde el proyecto
sys.path.insert(0, PROJECT_DIR)
# pythonw no tiene consola: sin esto, cualquier print o aviso de una librería fallaría.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from core.logging_setup import setup_logging  # noqa: E402

setup_logging()

from core.background import run_background, supervise  # noqa: E402

if "--hijo" in sys.argv:
    # El asistente de verdad. Lo lanza el vigilante de abajo.
    sys.exit(run_background())


def lanzar_hijo() -> int:
    import subprocess

    return subprocess.call([sys.executable, os.path.abspath(__file__), "--hijo"],
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# Vigilante: si el asistente se cae, lo vuelve a arrancar (ver core.background.supervise).
sys.exit(supervise(lanzar_hijo))
