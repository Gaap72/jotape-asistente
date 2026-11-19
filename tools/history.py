"""Herramienta para consultar conversaciones anteriores (ver core/history.py)."""

from core.history import get_history
from tools.registry import tool


@tool
def buscar_historial(consulta: str) -> str:
    """Busca en las conversaciones anteriores con el usuario. Úsala cuando pregunte por algo que hablasteis antes ('¿qué me dijiste ayer sobre…?').

    Args:
        consulta: Palabras clave a buscar en los chats anteriores.
    """
    historial = get_history()
    # El chat en curso ya está en el contexto: solo interesan los anteriores.
    coincidencias = [c for c in historial.search(consulta, limit=12) if c.chat.id != historial.active_session][:8]
    if not coincidencias:
        return f"NO hay nada sobre '{consulta}' en conversaciones anteriores."
    # Redactado en frases completas: los modelos pequeños lo interpretan mejor que una lista técnica.
    lineas = [f"SÍ: el usuario y tú ya hablasteis de '{consulta}' en conversaciones anteriores:"]
    for c in coincidencias:
        quien = "el usuario dijo" if c.rol == "user" else "tú respondiste"
        lineas.append(f"- El {c.chat.actualizado}, {quien}: \"{c.fragmento}\"")
    return "\n".join(lineas)
