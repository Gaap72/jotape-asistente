"""
Evaluación de modelos (evaluar.py): las mismas tareas, una nota y un tiempo.

    venv\\Scripts\\python evaluar.py                     # el modelo de .env
    venv\\Scripts\\python evaluar.py llama3.1 qwen3:4b-instruct

Cada tarea comprueba la herramienta elegida y, si aplica, que la respuesta contenga un
dato concreto (p. ej. el número correcto de archivos). No hace nada destructivo: todos
los permisos se rechazan, y la memoria y el historial van a una carpeta temporal.
Sin internet, las tareas web se saltan solas.
"""

import argparse
import asyncio
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Set

PROJECT_DIR = Path(__file__).resolve().parent
os.chdir(PROJECT_DIR)
sys.path.insert(0, str(PROJECT_DIR))
for _flujo in (sys.stdout, sys.stderr):
    if _flujo is not None and hasattr(_flujo, "reconfigure"):
        _flujo.reconfigure(encoding="utf-8", errors="replace")


@dataclass
class Tarea:
    texto: str
    herramientas: Set[str]  # vacío = no debe usar ninguna
    comprobar: Optional[Callable[[str], bool]] = None
    requiere_internet: bool = False


def _total_py(carpeta: str) -> int:
    return len(list((PROJECT_DIR / carpeta).glob("*.py")))


TAREAS: List[Tarea] = [
    Tarea("Lista los archivos de la carpeta config", {"list_files", "glob_files"}, lambda r: "settings.py" in r),
    Tarea("¿Cuántos archivos .py hay en la carpeta tools?", {"glob_files", "list_files"},
          lambda r: re.search(rf"\b{_total_py('tools')}\b", r) is not None),
    Tarea("¿Cuántos archivos .py hay en la carpeta core?", {"glob_files", "list_files"},
          lambda r: re.search(rf"\b{_total_py('core')}\b", r) is not None),
    Tarea("¿Qué diferencia hay entre una lista y una tupla en Python?", set(), lambda r: "mutable" in r.lower()),
    Tarea("Explícame qué es una función recursiva en una frase", set()),
    Tarea("¿Qué ventanas tengo abiertas?", {"listar_ventanas"}),
    Tarea("Busca en el código del proyecto dónde se define la clase MemoryStore", {"grep_files"},
          lambda r: "memory" in r.lower()),
    Tarea("Pon un temporizador de 2 minutos", {"poner_temporizador"}),
    Tarea("Busca en internet la documentación oficial de asyncio y dame el enlace", {"search_web"},
          lambda r: "docs.python.org" in r, requiere_internet=True),
]


def hay_internet() -> bool:
    import socket

    try:
        socket.create_connection(("duckduckgo.com", 443), timeout=3).close()
        return True
    except OSError:
        return False


def evaluar(modelo: Optional[str], internet: bool) -> None:
    from core import timers
    from core.agent import Agent

    agente = Agent(model=modelo, ask_user=lambda herramienta, accion: False)
    time.sleep(8)  # precarga del modelo en Ollama
    loop = asyncio.new_event_loop()
    aciertos, total_tiempo, filas = 0, 0.0, []
    for tarea in TAREAS:
        if tarea.requiere_internet and not internet:
            filas.append(("·", "—", "sin internet", tarea.texto))
            continue
        agente.reset()
        usadas: List[str] = []
        respuesta = ""

        async def turno() -> None:
            nonlocal respuesta
            async for e in agente.run(tarea.texto):
                if e["type"] == "tool_call":
                    usadas.append(e["tool"])
                elif e["type"] == "final":
                    respuesta = e["message"]

        inicio = time.perf_counter()
        loop.run_until_complete(turno())
        segundos = time.perf_counter() - inicio
        total_tiempo += segundos
        herramienta_ok = (set(usadas) & tarea.herramientas) if tarea.herramientas else not usadas
        dato_ok = tarea.comprobar(respuesta) if tarea.comprobar else True
        bien = bool(herramienta_ok) and dato_ok
        aciertos += bien
        motivo = "" if bien else ("herramienta" if not herramienta_ok else "dato incorrecto")
        filas.append(("✓" if bien else "✗", f"{segundos:5.1f}s", ",".join(usadas) or "-", f"{tarea.texto[:48]} {motivo}".strip()))
    timers.cancel_timers()
    loop.run_until_complete(agente.client.close())
    loop.close()

    hechas = sum(1 for f in filas if f[1] != "—")
    print(f"\n=== {agente.model}: {aciertos}/{hechas} correctas · {total_tiempo:.0f} s en total ===")
    for fila in filas:
        print("  " + "  ".join(fila))


def main() -> None:
    parser = argparse.ArgumentParser(description="Compara modelos con las mismas tareas.")
    parser.add_argument("modelos", nargs="*", help="Modelos de Ollama (por defecto, el de .env).")
    args = parser.parse_args()

    temporal = Path(tempfile.mkdtemp(prefix="jotape-eval-"))
    from config.settings import settings

    settings.history_dir = str(temporal / "chats")
    settings.memory_file = str(temporal / "memoria.json")
    internet = hay_internet()
    if not internet:
        print("Sin internet: las tareas web se saltan.")
    try:
        for modelo in args.modelos or [None]:
            evaluar(modelo, internet)
    finally:
        shutil.rmtree(temporal, ignore_errors=True)


if __name__ == "__main__":
    main()
