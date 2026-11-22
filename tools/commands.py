"""Herramientas para usar los programas del equipo con comandos (ver core/jobs.py).

Cualquier comando, pero SIEMPRE con permiso mostrando el comando exacto (always_confirm:
pregunta aunque CONFIRM_ACTIONS=false). Así lo decidió el usuario.
"""

from typing import Any, Dict, Optional

from core import jobs
from tools.registry import tool


def _confirm_comando(args: Dict[str, Any]) -> Optional[str]:
    try:
        carpeta = jobs.resolve_folder(str(args.get("carpeta") or ""))
    except LookupError:
        return None  # la herramienta devolverá el error sin ejecutar nada
    comando = str(args.get("comando", "")).strip()
    texto = f"Ejecutar en {carpeta}:\n    {comando}"
    motivo = jobs.danger_reason(comando)
    # Con la marca, el ejecutor pide una SEGUNDA confirmación (core/tool_executor.py).
    return f"{jobs.DANGER_MARK}: {motivo}.\n{texto}" if motivo else texto


@tool(confirm=_confirm_comando, always_confirm=True, timeout=jobs.MAX_WAIT + 30)
def ejecutar_comando(comando: str, carpeta: str = "", espera: int = jobs.DEFAULT_WAIT) -> Dict[str, Any]:
    """Ejecuta un comando de Windows (git, dotnet, npm, node, python, pip, code…) en una carpeta y devuelve su salida. Si tarda más que 'espera', sigue en segundo plano y avisa al terminar. Siempre pide permiso mostrando el comando.

    Args:
        comando: Comando exacto, p. ej. 'git status' o 'dotnet build'.
        carpeta: Carpeta donde ejecutarlo: nombre aproximado ('prpyecto IA') o ruta; vacío = ~/Programacion.
        espera: Segundos a esperar el resultado antes de dejarlo en segundo plano (máx. 300).
    """
    return jobs.run_command(comando, carpeta, espera)


@tool
def ver_tareas() -> Dict[str, Any]:
    """Lista los comandos lanzados en esta sesión y su estado (en curso, terminado, detenido)."""
    tareas = jobs.list_jobs()
    return {"total": len(tareas), "en_curso": sum(t.activa for t in tareas),
            "tareas": [f"[{t.id}] {t.comando} — {t.estado()} ({t.carpeta})" for t in tareas]}


@tool
def ver_salida_tarea(id: int = 0, caracteres: int = 2000) -> Dict[str, Any]:
    """Muestra el estado y la salida más reciente de una tarea (para saber cómo va).

    Args:
        id: Número de la tarea; 0 = la última en curso.
        caracteres: Cuántos caracteres finales de la salida mostrar.
    """
    t = jobs.get_job(int(id))
    return {"tarea": t.id, "comando": t.comando, "estado": t.estado(), "salida": jobs.read_output(t, int(caracteres))}


@tool
def detener_tarea(id: int = 0) -> str:
    """Detiene una tarea en curso y los procesos que haya abierto (p. ej. un servidor).

    Args:
        id: Número de la tarea; 0 = la última en curso.
    """
    t = jobs.stop_job(int(id))
    return f"Tarea {t.id} «{t.comando}»: {t.estado()}."


def _confirm_relanzar(args: Dict[str, Any]) -> Optional[str]:
    try:
        t = jobs.get_job(int(args.get("id") or 0))
    except (LookupError, ValueError):
        return None
    return _confirm_comando({"comando": t.comando, "carpeta": t.carpeta})


@tool(confirm=_confirm_relanzar, always_confirm=True, timeout=jobs.MAX_WAIT + 30)
def relanzar_tarea(id: int, espera: int = jobs.DEFAULT_WAIT) -> Dict[str, Any]:
    """Vuelve a lanzar el comando de una tarea anterior (p. ej. una que quedó a medias al cerrar JotaPe). Pide permiso mostrando el comando.

    Args:
        id: Número de la tarea a relanzar.
        espera: Segundos a esperar el resultado antes de dejarlo en segundo plano (máx. 300).
    """
    return jobs.relaunch_job(int(id), int(espera))
