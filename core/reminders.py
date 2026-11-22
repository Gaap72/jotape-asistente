"""
Recordatorios con fecha y hora (core/reminders.py). Todo local.

  «recuérdame mañana a las 8 entregar la tarea»
  «recuérdame el viernes a las 3 la junta con el equipo»
  «recuérdame hoy a las 5 y media de la tarde llamar a mamá»
  «recuérdame en 2 horas sacar la ropa» · «el 25 de diciembre comprar regalos»

Se guardan en data/recordatorios.json, así sobreviven a reinicios. Un programador revisa
cada pocos segundos y avisa (pitido + aviso + voz en segundo plano). Si el equipo estaba
apagado a esa hora, avisa al encender como «atrasado». Aunque haya varios JotaPe abiertos
(segundo plano y web), solo uno avisa: el que tiene el bloqueo de data/recordatorios.lock.
"""

import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

from config.settings import settings

logger = logging.getLogger(__name__)

CHECK_SECONDS: float = 15.0
LATE_AFTER: timedelta = timedelta(minutes=10)
DEFAULT_HOUR: int = 9  # «recuérdame mañana X» sin hora -> a las 9
WEEKDAYS = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
          "octubre", "noviembre", "diciembre")
_WORD_NUMBERS = {"una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
                 "nueve": 9, "diez": 10, "once": 11, "doce": 12}

_lock = threading.Lock()


def _plano(texto: str) -> str:
    """minúsculas, sin acentos; conserva números, ':' y '/' (para 8:30 y 25/12)."""
    t = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9:/ ]+", " ", t)
    for palabra, n in _WORD_NUMBERS.items():
        t = re.sub(rf"\b(a las?|las) {palabra}\b", rf"\1 {n}", t)
    return " ".join(t.split())


# --------------------------------------------------------------------- análisis
_RELATIVE = re.compile(r"\ben (?P<n>\d+|un|una|media) (?P<u>minutos?|horas?|dias?|semanas?)( y media)?\b")
_PASADO = re.compile(r"\bpasado manana\b")
_DAY_WORD = re.compile(r"\b(?P<d>hoy|manana)\b(?! (?:temprano)\b)")
_PART_OF_DAY_MORNING = re.compile(r"\b(?:de|en|por) la manana\b")
_WEEKDAY = re.compile(r"\b(?:el |este |el proximo |el siguiente )?(?P<w>" + "|".join(WEEKDAYS) + r")(?: que viene)?\b")
_DATE_NAMED = re.compile(r"\b(?:el )?(?P<d>\d{1,2}) de (?P<m>" + "|".join(MONTHS) + r")(?: de (?P<y>\d{4}))?\b")
_DATE_NUM = re.compile(r"\b(?:el )?(?P<d>\d{1,2})/(?P<m>\d{1,2})(?:/(?P<y>\d{2,4}))?\b")
_TIME = re.compile(
    r"\b(?:a las?|para las?|sobre las?)\s+(?P<h>\d{1,2})(?::(?P<m>\d{2}))?"
    r"(?P<frac> y media| y cuarto| menos cuarto| y (?P<min>\d{1,2})(?: minutos)?)?"
    r"(?P<parte> de la manana| de la tarde| de la noche| de la madrugada| del mediodia| am| pm| en punto)?\b"
)
_NOON = re.compile(r"\b(?:al |a )?mediodia\b")
_MIDNIGHT = re.compile(r"\b(?:a )?medianoche\b")


@dataclass
class When:
    momento: datetime
    spans: List[Tuple[int, int]]  # trozos del texto plano usados para la fecha/hora


def parse_when(texto: str, ahora: Optional[datetime] = None) -> Optional[When]:
    """Fecha y hora futuras a partir de español natural. None si no hay ninguna."""
    ahora = (ahora or datetime.now()).replace(second=0, microsecond=0)
    t = _plano(texto)
    spans: List[Tuple[int, int]] = []

    m = _RELATIVE.search(t)
    if m:
        n = {"un": 1, "una": 1, "media": 0.5}.get(m.group("n")) or float(m.group("n"))
        unidad = m.group("u").rstrip("s")
        n += 0.5 if m.group(3) else 0
        delta = {"minuto": timedelta(minutes=n), "hora": timedelta(hours=n), "dia": timedelta(days=n),
                 "semana": timedelta(weeks=n)}[unidad]
        return When(ahora + delta, [m.span()])

    dia: Optional[datetime] = None
    m = _PASADO.search(t)
    if m:
        dia, _ = ahora + timedelta(days=2), spans.append(m.span())
    for patron in (_DATE_NAMED, _DATE_NUM):
        if dia is None and (m := patron.search(t)):
            mes = MONTHS.index(m.group("m")) + 1 if patron is _DATE_NAMED else int(m.group("m"))
            anio = int(m.group("y")) if m.group("y") else ahora.year
            anio += 2000 if anio < 100 else 0
            try:
                dia = ahora.replace(year=anio, month=mes, day=int(m.group("d")))
            except ValueError:
                return None
            if not m.group("y") and dia.date() < ahora.date():
                dia = dia.replace(year=anio + 1)  # «el 5 de enero» dicho en noviembre = el próximo año
            spans.append(m.span())
    if dia is None and (m := _WEEKDAY.search(t)):
        objetivo = WEEKDAYS.index(m.group("w"))
        dias = (objetivo - ahora.weekday()) % 7
        dia = ahora + timedelta(days=dias)
        spans.append(m.span())
        semana_que_viene = dias == 0  # «el jueves» dicho un jueves: hoy si aún da tiempo, si no la semana próxima
    else:
        semana_que_viene = False
    if dia is None:
        for m in _DAY_WORD.finditer(t):
            # «mañana» = el día siguiente, salvo «de/en/por la mañana» (la parte del día).
            if m.group("d") == "manana" and _PART_OF_DAY_MORNING.search(t[max(0, m.start() - 7):m.end()]):
                continue
            dia = ahora if m.group("d") == "hoy" else ahora + timedelta(days=1)
            spans.append(m.span())
            break

    hora: Optional[Tuple[int, int]] = None
    parte = ""
    if (m := _TIME.search(t)):
        h, mi = int(m.group("h")), int(m.group("m") or 0)
        frac = (m.group("frac") or "").strip()
        if frac == "y media":
            mi = 30
        elif frac == "y cuarto":
            mi = 15
        elif frac == "menos cuarto":
            h, mi = h - 1, 45
        elif m.group("min"):
            mi = int(m.group("min"))
        parte = (m.group("parte") or "").strip()
        if not (0 <= h <= 23 and 0 <= mi <= 59):
            return None
        hora = (h, mi)
        spans.append(m.span())
    elif (m := _NOON.search(t)):
        hora, parte = (12, 0), "mediodia"
        spans.append(m.span())
    elif (m := _MIDNIGHT.search(t)):
        hora, parte = (0, 0), "medianoche"
        spans.append(m.span())
    if (m := _PART_OF_DAY_MORNING.search(t)):
        parte = parte or "de la manana"
        spans.append(m.span())

    if dia is None and hora is None:
        return None

    def ajustar(h: int) -> int:
        if parte in ("de la tarde", "de la noche", "pm") and h < 12:
            return h + 12
        if parte in ("de la manana", "de la madrugada", "am") and h == 12:
            return 0
        return h

    if hora is None:
        momento = dia.replace(hour=DEFAULT_HOUR, minute=0)
        if momento <= ahora:
            momento = ahora + timedelta(minutes=1) if dia.date() == ahora.date() else momento
        return When(momento, spans)

    h, mi = hora
    if dia is not None:
        # Día dicho y hora sin «de la tarde»: de 1 a 6 se entiende por la tarde («mañana a las 3»).
        if not parte and 1 <= h <= 6:
            h += 12
        momento = dia.replace(hour=ajustar(h), minute=mi)
        if momento <= ahora and semana_que_viene:
            momento += timedelta(days=7)
        return When(momento, spans)  # si ya pasó («hoy a las 9» por la tarde), add_reminder lo dice

    # Solo hora: la próxima vez que llegue, probando también +12 h si no se dijo la parte del día.
    candidatos = [ajustar(h)] if parte or h >= 12 else [h, h + 12]
    opciones = []
    for hh in candidatos:
        m0 = ahora.replace(hour=hh % 24, minute=mi)
        opciones.append(m0 if m0 > ahora else m0 + timedelta(days=1))
    return When(min(opciones), spans)


def extract_what(texto: str, when: When) -> str:
    """Lo que hay que recordar: el texto sin la orden ni la fecha/hora."""
    t = _plano(texto)
    # Los trozos pueden solaparse («a las 10 de la mañana» = hora + parte del día): se unen antes de quitarlos.
    unidos: List[List[int]] = []
    for a, b in sorted(when.spans):
        if unidos and a <= unidos[-1][1]:
            unidos[-1][1] = max(unidos[-1][1], b)
        else:
            unidos.append([a, b])
    for a, b in reversed(unidos):
        t = t[:a] + " " + t[b:]
    t = re.sub(r"^\s*(?:oye\s+)?(?:jotape\s+|jp\s+)?(?:por favor\s+)?"
               r"(?:recuerdame|pon(?:me)? un recordatorio|crea un recordatorio|recordatorio)\s*(?:de\s+|que\s+|para\s+)?", "", t)
    t = re.sub(r"^(?:que|de|para|el|la)\s+", "", " ".join(t.split()))
    t = re.sub(r"\s+(?:que|de|para)$", "", t).strip()
    return _original_words(texto, t) or t


def _original_words(original: str, plano: str) -> str:
    """Recupera las palabras con sus mayúsculas y acentos («llamar a mamá», «comer con Ana»)."""
    buscadas = plano.split()
    if not buscadas:
        return ""
    tokens = re.findall(r"\S+", original)
    normalizados = [_plano(tok) for tok in tokens]
    for i in range(len(tokens) - len(buscadas) + 1):
        if [n for n in normalizados[i:i + len(buscadas)]] == buscadas:
            return " ".join(tokens[i:i + len(buscadas)]).strip(" .,;:¡!¿?")
    return ""


def _hora_hablada(m: datetime) -> str:
    from core.timers import spoken_time

    return spoken_time(m).removeprefix("Son ").removeprefix("Es ").rstrip(".").replace(" en punto", "")


def speak_when(momento: datetime, ahora: Optional[datetime] = None) -> str:
    """«hoy a las 5 y media de la tarde», «mañana a la una…», «el viernes 21 de noviembre a las…»."""
    from core.agent import MONTHS as MESES, WEEKDAYS as DIAS

    ahora = ahora or datetime.now()
    dias = (momento.date() - ahora.date()).days
    hora = "a " + _hora_hablada(momento)
    if dias == 0:
        return f"hoy {hora}"
    if dias == 1:
        return f"mañana {hora}"
    return f"el {DIAS[momento.weekday()]} {momento.day} de {MESES[momento.month - 1]} {hora}"


# ----------------------------------------------------------------------- repeticiones
_REPEAT_DAILY = re.compile(r"\b(?:cada dia|todos los dias|diariamente|a diario)\b")
_REPEAT_WEEKDAYS = re.compile(r"\b(?:entre semana|de lunes a viernes|los dias laborables|cada dia laborable)\b")
_REPEAT_WEEKLY = re.compile(r"\b(?:cada|todos los) (?P<w>" + "|".join(WEEKDAYS) + r")s?\b")
_REPEAT_INTERVAL = re.compile(r"\bcada (?:(?P<n>\d+) (?P<u>minutos?|horas?)|(?P<una>media hora|hora))\b")


def parse_repeat(texto: str) -> Tuple[str, List[Tuple[int, int]]]:
    """'cada lunes a las 9 …' -> ('semanal', [trozo]); ('', []) si no se repite.

    Valores: 'diario', 'laborables', 'semanal' o 'cada:<minutos>'.
    """
    t = _plano(texto)
    if (m := _REPEAT_INTERVAL.search(t)):
        if m.group("una"):
            minutos = 30 if m.group("una") == "media hora" else 60
        else:
            minutos = int(m.group("n")) * (60 if m.group("u").startswith("hora") else 1)
        return f"cada:{max(1, minutos)}", [m.span()]
    if (m := _REPEAT_WEEKDAYS.search(t)):
        return "laborables", [m.span()]
    if (m := _REPEAT_WEEKLY.search(t)):
        return "semanal", [m.span()]
    if (m := _REPEAT_DAILY.search(t)):
        return "diario", [m.span()]
    return "", []


def _paso(repetir: str) -> timedelta:
    if repetir.startswith("cada:"):
        return timedelta(minutes=int(repetir.split(":")[1]))
    return timedelta(weeks=1) if repetir == "semanal" else timedelta(days=1)


def next_occurrence(repetir: str, anterior: datetime, ahora: datetime) -> datetime:
    """La siguiente vez después de `ahora` (una sola, aunque se hayan perdido varias con el equipo apagado)."""
    paso = _paso(repetir)
    siguiente = anterior + paso
    if siguiente <= ahora:
        siguiente += paso * (int((ahora - siguiente) / paso) + 1)
    while repetir == "laborables" and siguiente.weekday() >= 5:
        siguiente += timedelta(days=1)
    return siguiente


def describe_repeat(repetir: str, momento: datetime) -> str:
    """'diario' -> «todos los días a las 8 de la mañana»; 'cada:120' -> «cada 2 horas»."""
    from core.agent import WEEKDAYS as DIAS

    hora = "a " + _hora_hablada(momento)
    if repetir == "diario":
        return f"todos los días {hora}"
    if repetir == "laborables":
        return f"de lunes a viernes {hora}"
    if repetir == "semanal":
        return f"cada {DIAS[momento.weekday()]} {hora}"
    if repetir.startswith("cada:"):
        minutos = int(repetir.split(":")[1])
        if minutos == 30:
            return "cada media hora"
        if minutos % 60 == 0:
            return "cada hora" if minutos == 60 else f"cada {minutos // 60} horas"
        return f"cada {minutos} minutos"
    return ""


def parse_reminder(texto: str, ahora: Optional[datetime] = None) -> Optional[Tuple[When, str]]:
    """(cuándo es la primera vez, repetición). None si no se entiende cuándo."""
    ahora = (ahora or datetime.now()).replace(second=0, microsecond=0)
    repetir, trozos = parse_repeat(texto)
    if repetir.startswith("cada:"):
        return When(ahora + _paso(repetir), trozos), repetir
    # Se tapa la repetición antes de buscar la fecha («cada lunes» no es «el lunes» suelto), con
    # letras que _plano conserva para que las posiciones sigan valiendo para extract_what.
    t = _plano(texto)
    for ini, fin in trozos:
        t = t[:ini] + "q" * (fin - ini) + t[fin:]
    # Si se repite, la hora se entiende desde el inicio del día: «cada día a las 8» = 8 de la mañana.
    cuando = parse_when(t, ahora.replace(hour=0, minute=0) if repetir else ahora)
    if cuando is None and not repetir:
        return None
    if cuando is None:
        cuando = When(ahora.replace(hour=DEFAULT_HOUR, minute=0), [])  # «cada día» sin hora: a las 9
    momento = cuando.momento
    if repetir:
        if repetir == "semanal":
            objetivo = WEEKDAYS.index(_REPEAT_WEEKLY.search(_plano(texto)).group("w"))
            momento = momento.replace(year=ahora.year, month=ahora.month, day=ahora.day)
            momento += timedelta(days=(objetivo - momento.weekday()) % 7)
            if momento <= ahora:
                momento += timedelta(weeks=1)
        while momento <= ahora or (repetir == "laborables" and momento.weekday() >= 5):
            momento += timedelta(days=1)
    return When(momento, cuando.spans + trozos), repetir


# -------------------------------------------------------------------- almacenamiento
@dataclass
class Reminder:
    id: int
    cuando: str  # ISO 'YYYY-MM-DDTHH:MM' (la próxima vez, si se repite)
    texto: str
    creado: str
    avisado: bool = False
    repetir: str = ""  # '' una vez · 'diario' · 'laborables' · 'semanal' · 'cada:<minutos>'

    @property
    def momento(self) -> datetime:
        return datetime.fromisoformat(self.cuando)

    def descripcion(self, ahora: Optional[datetime] = None) -> str:
        """«mañana a las 8…» o «todos los días a las 8… (próximo: mañana a las 8…)»."""
        proximo = speak_when(self.momento, ahora)
        return f"{describe_repeat(self.repetir, self.momento)} (próximo: {proximo})" if self.repetir else proximo


def _ruta() -> Path:
    return Path(settings.reminders_file).expanduser()


def _cargar() -> List[Reminder]:
    ruta = _ruta()
    if not ruta.exists():
        return []
    try:
        return [Reminder(**r) for r in json.loads(ruta.read_text(encoding="utf-8")).get("recordatorios", [])]
    except (ValueError, TypeError) as exc:
        copia = ruta.with_suffix(f".danado-{int(time.time())}.json")
        logger.error("Recordatorios ilegibles (%s); copia en %s", exc, copia)
        ruta.replace(copia)
        return []


def _guardar(recordatorios: List[Reminder]) -> None:
    ruta = _ruta()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps({"recordatorios": [asdict(r) for r in recordatorios]}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    temporal.replace(ruta)


def add_reminder(momento: datetime, texto: str, repetir: str = "") -> Reminder:
    texto = " ".join(texto.split()).strip(" .,")
    if not texto:
        raise ValueError("¿Qué quieres que te recuerde?")
    if momento <= datetime.now():
        raise ValueError("Esa hora ya pasó.")
    with _lock:
        todos = _cargar()
        r = Reminder(max((x.id for x in todos), default=0) + 1, momento.strftime("%Y-%m-%dT%H:%M"),
                     texto[0].upper() + texto[1:], datetime.now().strftime("%Y-%m-%dT%H:%M"), repetir=repetir)
        todos.append(r)
        _guardar(todos)
    logger.info("Recordatorio %d para %s%s: %s", r.id, r.cuando, f" ({repetir})" if repetir else "", r.texto)
    return r


def pending() -> List[Reminder]:
    with _lock:
        return sorted((r for r in _cargar() if not r.avisado), key=lambda r: r.cuando)


def delete_reminder(ident: int) -> Reminder:
    with _lock:
        todos = _cargar()
        for i, r in enumerate(todos):
            if r.id == ident:
                del todos[i]
                _guardar(todos)
                return r
    raise LookupError(f"No existe el recordatorio {ident}.")


def due(ahora: Optional[datetime] = None) -> List[Tuple[Reminder, bool]]:
    """Devuelve los que tocan con «atrasado» (True si pasó hace rato).

    Los de una vez quedan avisados; los que se repiten se reprograman para la próxima vez.
    """
    ahora = ahora or datetime.now()
    with _lock:
        todos = _cargar()
        tocan = [r for r in todos if not r.avisado and r.momento <= ahora]
        avisos = [(Reminder(**asdict(r)), ahora - r.momento > LATE_AFTER) for r in tocan]
        for r in tocan:
            if r.repetir:
                r.cuando = next_occurrence(r.repetir, r.momento, ahora).strftime("%Y-%m-%dT%H:%M")
            else:
                r.avisado = True
        if tocan:
            # Se guardan solo los últimos avisados para no crecer sin fin.
            avisados = [r for r in todos if r.avisado][-50:]
            _guardar([r for r in todos if not r.avisado] + avisados)
    return avisos


# ---------------------------------------------------------------------- programador
_scheduler_lock = None
_scheduler_thread: Optional[threading.Thread] = None


def fire_due(ahora: Optional[datetime] = None) -> int:
    from core import timers

    avisos = due(ahora)
    for r, atrasado in avisos:
        mensaje = (f"Recordatorio atrasado (era para {r.momento:%d/%m %H:%M}): {r.texto}" if atrasado
                   else f"Recordatorio: {r.texto}")
        if r.repetir:
            mensaje += f" ({describe_repeat(r.repetir, r.momento)})"
        timers._notifier("⏰ JotaPe", mensaje)
    return len(avisos)


def start_scheduler() -> bool:
    """Arranca el programador si nadie más lo tiene (bloqueo de archivo). Devuelve True si lo arrancó."""
    global _scheduler_lock, _scheduler_thread
    if _scheduler_thread is not None:
        return True
    from core.background import SingleInstance

    bloqueo = SingleInstance(_ruta().with_suffix(".lock"))
    if not bloqueo.acquire():
        logger.info("Otro JotaPe ya vigila los recordatorios.")
        return False
    _scheduler_lock = bloqueo

    def bucle() -> None:
        try:
            from core import jobs

            jobs.startup_report()  # tareas que quedaron a medias o siguen corriendo de la sesión anterior
        except Exception:
            logger.exception("Error revisando las tareas de la sesión anterior")
        while True:
            try:
                fire_due()
            except Exception:
                logger.exception("Error revisando recordatorios")
            try:
                from core import watchers

                watchers.tick()  # vigilancias de carpetas y comandos repetidos
            except Exception:
                logger.exception("Error revisando vigilancias")
            try:
                from core import backup

                backup.maybe_backup()  # respaldo diario de tus datos (como mucho una revisión por hora)
            except Exception:
                logger.exception("Error en el respaldo diario")
            time.sleep(CHECK_SECONDS)

    _scheduler_thread = threading.Thread(target=bucle, daemon=True, name="jotape-recordatorios")
    _scheduler_thread.start()
    logger.info("Programador de recordatorios activo (%d pendientes).", len(pending()))
    return True
