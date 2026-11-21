"""Herramientas de notas rápidas (ver core/notes.py)."""

from typing import Any, Dict, List, Optional

from core import notes
from tools.registry import tool


def _confirm_borrar(args: Dict[str, Any]) -> Optional[str]:
    try:
        nota = next(n for n in notes.all_notes() if n.numero == int(args.get("numero")))
    except (StopIteration, TypeError, ValueError):
        return None
    return f"Borrar la nota {nota.numero}: «{nota.texto}»"


@tool
def anotar(texto: str) -> str:
    """Guarda una nota o pendiente en las notas del usuario (data/notas.md). Úsala para «anota…», «toma nota de…».

    Args:
        texto: La nota, en una frase.
    """
    nota = notes.add_note(texto)
    return f"Anotado (nota {nota.numero}): {nota.texto}"


@tool
def ver_notas(consulta: str = "", ultimas: int = 10) -> Dict[str, Any]:
    """Muestra las notas del usuario, las más recientes, o las que contienen unas palabras.

    Args:
        consulta: Palabras a buscar; vacío para ver las últimas.
        ultimas: Cuántas notas recientes mostrar como máximo.
    """
    encontradas = notes.search_notes(consulta, ultimas=int(ultimas) if ultimas else None)
    return {"total": len(encontradas), "notas": [f"{n.numero}. [{n.fecha}] {n.texto}" for n in encontradas]}


@tool(confirm=_confirm_borrar)
def borrar_nota(numero: int) -> str:
    """Borra una nota por su número (el que aparece en ver_notas).

    Args:
        numero: Número de la nota.
    """
    nota = notes.delete_note(int(numero))
    return f"Borrada la nota {nota.numero}: {nota.texto}"
