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

from core.background import run_background  # noqa: E402

sys.exit(run_background())
