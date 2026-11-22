"""Herramientas de proyectos (ver core/projects.py): saber qué es cada proyecto y cómo se usa."""

from typing import Any, Dict

from core import projects
from tools.registry import tool


@tool
def ver_proyectos() -> Dict[str, Any]:
    """Lista los proyectos de programación del usuario (en Programacion, Documentos, Escritorio…) con su tipo (Node, .NET, Python, Roblox…)."""
    lista = projects.list_projects()
    return {"total": len(lista), "proyectos": [f"{p.resumen}: {p.ruta}" for p in lista]}


@tool
def info_proyecto(proyecto: str) -> Dict[str, Any]:
    """Dice qué tipo de proyecto es y los comandos exactos para instalar, compilar, ejecutar y probar. Úsala ANTES de compilar, arrancar o probar un proyecto; luego ejecuta el comando con ejecutar_comando en su carpeta.

    Args:
        proyecto: Nombre aproximado ('KomiNote notas', 'prpyecto IA') o ruta del proyecto.
    """
    p = projects.find_project(proyecto)
    datos = projects.as_dict(p)
    if not p.comandos:
        datos["aviso"] = "No reconocí cómo se compila o ejecuta; pregunta al usuario qué comando usar."
    return datos
