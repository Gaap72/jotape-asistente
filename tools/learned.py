"""Herramientas de lo que JotaPe ha aprendido (core/task_memory.py) y del índice de archivos (core/file_index.py)."""

import time
from typing import Any, Dict

from tools.registry import tool


@tool
def ver_lo_aprendido() -> Dict[str, Any]:
    """Muestra los atajos que JotaPe aprendió de tareas ya hechas (peticiones que repite al momento sin pensarlas) y los nombres de apps que aprendió de tus correcciones."""
    from core import task_memory

    datos = task_memory.list_learned()
    return {"total_atajos": len(datos["atajos"]),
            "atajos": [f"#{a['id']} {a['descripcion']} · {a['exitos']} bien, {a['fallos']} mal, usado {a['usos']} veces"
                       + ("" if a["activo"] else " (aún solo para la misma frase)") for a in datos["atajos"][:25]],
            "apps_aprendidas": [f"«{k}» = {v}" for k, v in datos["alias_apps"].items()],
            "como_olvidar": "olvidar_aprendido con el número del atajo, o todo=true."}


@tool
def olvidar_aprendido(id: int = 0, todo: bool = False, app: str = "") -> str:
    """Borra un atajo aprendido (por su número), el nombre aprendido de una app, o todo lo aprendido.

    Args:
        id: Número del atajo (lo da ver_lo_aprendido).
        todo: true para olvidar todos los atajos y apps aprendidas.
        app: Nombre aprendido de una app a olvidar (p. ej. 'tims').
    """
    from core import task_memory

    if not todo and not app and not int(id):
        raise ValueError("Dime qué atajo olvidar (su número), una app, o todo=true.")
    n = task_memory.forget(int(id), bool(todo), app)
    if not n:
        raise LookupError("No encontré eso entre lo aprendido. Mira la lista con ver_lo_aprendido.")
    return f"Olvidado ({n})." if not todo else f"Olvidé todo lo aprendido ({n} cosas)."


@tool(timeout=300)
def actualizar_indice() -> Dict[str, Any]:
    """Vuelve a revisar ahora tus carpetas para que el índice de archivos tenga lo último (se hace solo cada 5 minutos)."""
    from core import file_index

    datos = file_index.update()
    info = file_index.stats()
    return {**datos, "archivos_indexados": info.get("archivos", 0), "documentos": info.get("documentos", 0),
            "carpetas": info.get("carpetas", []), "hora": time.strftime("%H:%M")}
