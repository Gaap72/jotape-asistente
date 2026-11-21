"""Herramientas de temporizador para el agente (ver core/timers.py)."""

from typing import List

from core import timers
from tools.registry import tool


@tool
def poner_temporizador(minutos: float = 0, segundos: int = 0, motivo: str = "") -> str:
    """Pone un temporizador: al acabar suena y avisa en pantalla. Úsala para «avísame en 10 minutos».

    Args:
        minutos: Minutos del temporizador (admite decimales, p. ej. 1.5).
        segundos: Segundos adicionales.
        motivo: Para qué es, p. ej. 'sacar la pizza'.
    """
    total = int(round(float(minutos) * 60 + int(segundos)))
    info = timers.start_timer(total, motivo)
    return f"Temporizador {info.id} puesto: {timers.describe_duration(total)}" + (f" ({motivo})." if motivo else ".")


@tool
def ver_temporizadores() -> List[str]:
    """Muestra los temporizadores activos y cuánto les falta."""
    activos = timers.list_timers()
    if not activos:
        return ["No hay temporizadores activos."]
    return [f"[{t.id}] faltan {timers.describe_duration(t.restante())}" + (f" · {t.motivo}" if t.motivo else "")
            for t in activos]


@tool
def cancelar_temporizadores() -> str:
    """Cancela todos los temporizadores activos."""
    return f"Cancelados {timers.cancel_timers()} temporizadores."
