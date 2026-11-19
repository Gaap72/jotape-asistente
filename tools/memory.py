"""Herramientas de memoria persistente (ver core/memory.py)."""

from typing import Any, Dict, List, Optional

from core.memory import get_memory
from tools.registry import tool


def _confirm_olvidar(args: Dict[str, Any]) -> Optional[str]:
    try:
        entrada_id = int(args.get("id"))
    except (TypeError, ValueError):
        return None  # la herramienta devolverá el error
    for e in get_memory().all():
        if e.id == entrada_id:
            return f"Olvidar el recuerdo [{e.id}]: '{e.texto}'"
    return None


@tool
def recordar(texto: str, categoria: str = "otro") -> str:
    """Guarda un dato para recordarlo en futuras conversaciones. Úsala cuando el usuario pida recordar algo o comparta una preferencia o dato duradero (nombre, rutas, proyectos, gustos).

    Args:
        texto: El dato en una frase corta y autosuficiente, p. ej. 'Sus proyectos están en C:\\Users\\juany\\Programacion'.
        categoria: preferencia, dato, proyecto, ruta u otro.
    """
    memoria = get_memory()
    antes = {e.id: (e.texto, e.categoria) for e in memoria.all()}
    entrada, es_nueva = memoria.add(texto, categoria)
    if es_nueva:
        return f"Guardado el recuerdo [{entrada.id}] ({entrada.categoria}): {entrada.texto}"
    if antes.get(entrada.id) == (entrada.texto, entrada.categoria):
        # Ayuda a que el modelo aprenda a no repetir: el dato ya estaba en su prompt.
        return f"Ya lo sabías: el recuerdo [{entrada.id}] ya estaba guardado. No hace falta volver a guardarlo."
    return f"Actualizado el recuerdo [{entrada.id}] ({entrada.categoria}): {entrada.texto}"


@tool(confirm=_confirm_olvidar)
def olvidar(id: int) -> str:
    """Borra un recuerdo guardado. Úsala solo si el usuario pide olvidar algo o el dato ya no es correcto.

    Args:
        id: Número del recuerdo (aparece entre corchetes, p. ej. [3]).
    """
    eliminado = get_memory().remove(int(id))
    if eliminado is None:
        raise ValueError(f"No existe el recuerdo [{id}].")
    return f"Olvidado el recuerdo [{eliminado.id}]: {eliminado.texto}"


@tool
def buscar_memoria(consulta: str = "") -> List[str]:
    """Busca entre los recuerdos guardados del usuario.

    Args:
        consulta: Palabras a buscar; vacío para ver todos.
    """
    resultados = get_memory().search(consulta)
    if not resultados:
        return [f"No hay recuerdos que coincidan con '{consulta}'."]
    return [f"[{e.id}] ({e.categoria}) {e.texto}" for e in resultados]
