"""Herramientas de recordatorios (ver core/reminders.py)."""

from typing import Any, Dict

from core import reminders
from tools.registry import tool


@tool
def crear_recordatorio(cuando: str, texto: str) -> str:
    """Crea un recordatorio (una vez o que se repite); avisa aunque se reinicie el equipo. Úsala para «recuérdame…».

    Args:
        cuando: Cuándo, en español natural: 'mañana a las 8', 'el viernes a las 3 de la tarde', 'en 2 horas', 'el 25 de diciembre'; o que se repite: 'cada día a las 8', 'cada lunes a las 9', 'de lunes a viernes a las 7', 'cada 2 horas'.
        texto: Qué hay que recordar, p. ej. 'entregar la tarea'.
    """
    analisis = reminders.parse_reminder(cuando)
    if analisis is None:
        raise ValueError(f"No entendí la fecha «{cuando}». Pide al usuario el día y la hora.")
    momento, repetir = analisis
    r = reminders.add_reminder(momento.momento, texto, repetir)
    return f"Recordatorio {r.id} creado para {r.descripcion()}: {r.texto}"


@tool
def ver_recordatorios() -> Dict[str, Any]:
    """Lista los recordatorios pendientes con su fecha."""
    pendientes = reminders.pending()
    return {"total": len(pendientes),
            "recordatorios": [f"[{r.id}] {r.descripcion()}: {r.texto}" for r in pendientes]}


@tool
def borrar_recordatorio(id: int) -> str:
    """Borra un recordatorio por su número (el que aparece entre corchetes en ver_recordatorios).

    Args:
        id: Número del recordatorio.
    """
    r = reminders.delete_reminder(int(id))
    return f"Borrado el recordatorio {r.id}: {r.texto}"
