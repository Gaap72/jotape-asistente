"""
Temporizadores y respuestas de hora/fecha (core/timers.py). Todo local, sin modelo.

«pon un temporizador de 10 minutos», «avísame en media hora», «cancela el temporizador».
Al acabar: pitido + aviso. El aviso por defecto es una ventanita de Windows; el modo
segundo plano lo cambia por su notificación y lo dice en voz alta (set_notifier).
"""

import ctypes
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_SECONDS: int = 24 * 3600
NUMBER_WORDS: Dict[str, float] = {
    "un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "veinte": 20,
    "veinticinco": 25, "treinta": 30, "cuarenta": 40, "cuarenta y cinco": 45, "cincuenta": 50, "sesenta": 60,
    "noventa": 90,
}
UNIT_SECONDS = {"segundo": 1, "minuto": 60, "hora": 3600}
_DURATION = re.compile(
    r"(?P<n>\d+(?:[.,]\d+)?|" + "|".join(sorted(map(re.escape, NUMBER_WORDS), key=len, reverse=True)) + r")\s+"
    r"(?P<u>segundos?|minutos?|horas?)(?:\s+y\s+media)?",
)
_HALF_HOUR = re.compile(r"\bmedia hora\b")


def parse_duration(texto: str) -> Optional[int]:
    """«10 minutos» -> 600; «media hora» -> 1800; «una hora y media» -> 5400; «2 minutos y 30 segundos» -> 150."""
    import unicodedata

    # Limpieza propia: normalize() quitaría la coma decimal de «1,5 horas».
    plano = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")
    plano = " ".join(re.sub(r"[^a-z0-9.,]+", " ", plano).split()).replace(" y medio", " y media")
    total = 0.0
    encontrado = False
    if _HALF_HOUR.search(plano) and not re.search(r"\bhoras?\s+y\s+media\b", plano):
        total += 1800
        encontrado = True
    for m in _DURATION.finditer(plano):
        n_txt = m.group("n").replace(",", ".")
        n = float(n_txt) if n_txt[0].isdigit() else NUMBER_WORDS[n_txt]
        unidad = UNIT_SECONDS[m.group("u").rstrip("s")]
        total += n * unidad + (unidad / 2 if m.group(0).endswith("y media") else 0)
        encontrado = True
    if not encontrado or total <= 0:
        return None
    return int(min(total, MAX_SECONDS))


def describe_duration(segundos: int) -> str:
    horas, resto = divmod(segundos, 3600)
    minutos, segs = divmod(resto, 60)
    partes = []
    if horas:
        partes.append(f"{horas} hora{'s' if horas != 1 else ''}")
    if minutos:
        partes.append(f"{minutos} minuto{'s' if minutos != 1 else ''}")
    if segs:
        partes.append(f"{segs} segundo{'s' if segs != 1 else ''}")
    return " y ".join(partes) or "0 segundos"


# --------------------------------------------------------------- hora y fecha
def spoken_time(ahora: Optional[datetime] = None) -> str:
    """«Son las 3 y 25 de la tarde.» · «Es la una en punto de la madrugada.»"""
    ahora = ahora or datetime.now()
    h, m = ahora.hour, ahora.minute
    parte = "de la madrugada" if h < 6 else "de la mañana" if h < 12 else "de la tarde" if h < 20 else "de la noche"
    h12 = h % 12 or 12
    minutos = "en punto" if m == 0 else "y cuarto" if m == 15 else "y media" if m == 30 else f"y {m}"
    if h == 12 and m == 0:
        return "Son las 12 del mediodía."
    return f"{'Es la una' if h12 == 1 else f'Son las {h12}'} {minutos} {parte}."


def spoken_date(hoy: Optional[datetime] = None) -> str:
    from core.agent import MONTHS, WEEKDAYS

    hoy = hoy or datetime.now()
    return f"Hoy es {WEEKDAYS[hoy.weekday()]} {hoy.day} de {MONTHS[hoy.month - 1]} de {hoy.year}."


# ---------------------------------------------------------------- temporizadores
def _default_notifier(titulo: str, mensaje: str) -> None:
    """Pitido + ventanita de Windows por encima de todo (sin bloquear)."""
    def mostrar() -> None:
        try:
            import winsound

            for _ in range(3):
                winsound.Beep(880, 250)
                time.sleep(0.1)
        except Exception:
            pass
        try:
            MB_TOPMOST, MB_ICONINFORMATION = 0x40000, 0x40
            ctypes.windll.user32.MessageBoxW(0, mensaje, titulo, MB_TOPMOST | MB_ICONINFORMATION)  # type: ignore[attr-defined]
        except Exception:
            logger.info("%s: %s", titulo, mensaje)

    threading.Thread(target=mostrar, daemon=True).start()


_notifier: Callable[[str, str], None] = _default_notifier


def set_notifier(fn: Callable[[str, str], None]) -> None:
    """El modo segundo plano lo cambia por su notificación + voz."""
    global _notifier
    _notifier = fn


@dataclass
class TimerInfo:
    id: int
    segundos: int
    motivo: str
    termina: float  # time.monotonic()
    _timer: threading.Timer = field(repr=False, default=None)  # type: ignore[assignment]

    def restante(self) -> int:
        return max(0, int(round(self.termina - time.monotonic())))


_timers: Dict[int, TimerInfo] = {}
_next_id = 1
_lock = threading.Lock()


def start_timer(segundos: int, motivo: str = "") -> TimerInfo:
    global _next_id
    if not 0 < segundos <= MAX_SECONDS:
        raise ValueError("La duración debe estar entre 1 segundo y 24 horas.")
    with _lock:
        ident = _next_id
        _next_id += 1

        def sonar() -> None:
            with _lock:
                _timers.pop(ident, None)
            texto = f"Terminó el temporizador de {describe_duration(segundos)}" + (f": {motivo}" if motivo else "") + "."
            logger.info("⏰ %s", texto)
            _notifier("⏰ JotaPe", texto)

        info = TimerInfo(ident, segundos, motivo, time.monotonic() + segundos)
        info._timer = threading.Timer(segundos, sonar)
        info._timer.daemon = True
        _timers[ident] = info
    info._timer.start()
    logger.info("Temporizador %d: %s %s", ident, describe_duration(segundos), motivo)
    return info


def list_timers() -> List[TimerInfo]:
    with _lock:
        return sorted(_timers.values(), key=lambda t: t.termina)


def cancel_timers() -> int:
    with _lock:
        cancelados = list(_timers.values())
        _timers.clear()
    for t in cancelados:
        t._timer.cancel()
    return len(cancelados)
