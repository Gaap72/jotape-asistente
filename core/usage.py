"""
Uso de JotaPe (core/usage.py): estadísticas sacadas de logs/agente.log (y sus copias rotadas).

Peticiones por día, tiempo de respuesta, herramientas más usadas (con fallos y tiempo medio),
activaciones por voz y errores recientes. Sirve para la «fase 0»: decidir mejoras con datos.
Todo se calcula en este equipo; el registro no sale de aquí.
"""

import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ (\w+)\s+([\w.]+): (.*)$")
_TOOL = re.compile(r"^TOOL (\w+) .*-> (OK|FALLO|ERROR|TIMEOUT|RECHAZADA)(?: \((\d+(?:\.\d+)?)s\))?")
_WAKE = re.compile(r"^Escucha \([\d.]+s\): .* -> activación=True")
_START = re.compile(r"^=== Inicio \((.+)\) ===")
MAX_ERRORS: int = 15


def log_files() -> List[Path]:
    from core.logging_setup import LOG_FILE

    base = Path(LOG_FILE)
    rotados = sorted(base.parent.glob(base.name + ".*"), key=lambda p: p.stat().st_mtime)
    return [*rotados, base] if base.exists() else rotados


def _lines(desde: datetime, archivos: Optional[List[Path]] = None) -> Iterator[Tuple[datetime, str, str, str]]:
    for archivo in archivos if archivos is not None else log_files():
        try:
            with open(archivo, encoding="utf-8", errors="replace") as f:
                for linea in f:
                    m = _LINE.match(linea.rstrip("\n"))
                    if not m:
                        continue
                    momento = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                    if momento >= desde:
                        yield momento, m.group(2), m.group(3), m.group(4)
        except OSError:
            continue


def summary(dias: int = 7, ahora: Optional[datetime] = None, archivos: Optional[List[Path]] = None) -> Dict[str, Any]:
    ahora = ahora or datetime.now()
    desde = (ahora - timedelta(days=max(1, dias) - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    por_dia: Counter = Counter()
    tiempos: List[float] = []
    pendiente: Optional[datetime] = None
    herramientas: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"usos": 0, "fallos": 0, "rechazadas": 0, "segundos": []})
    errores: List[Dict[str, str]] = []
    activaciones = 0
    modos: Counter = Counter()

    for momento, nivel, origen, mensaje in _lines(desde, archivos):
        if origen == "core.agent" and mensaje.startswith("USUARIO:"):
            por_dia[momento.strftime("%Y-%m-%d")] += 1
            pendiente = momento
        elif origen == "core.agent" and mensaje.startswith("AGENTE:") and pendiente is not None:
            tiempos.append((momento - pendiente).total_seconds())
            pendiente = None
        elif origen == "core.tool_executor" and (t := _TOOL.match(mensaje)):
            h = herramientas[t.group(1)]
            h["usos"] += 1
            if t.group(2) in ("FALLO", "ERROR", "TIMEOUT"):
                h["fallos"] += 1
                errores.append({"hora": momento.strftime("%d/%m %H:%M"), "texto": f"{t.group(1)}: {mensaje.split('-> ', 1)[-1][:160]}"})
            elif t.group(2) == "RECHAZADA":
                h["rechazadas"] += 1
            if t.group(3):
                h["segundos"].append(float(t.group(3)))
        elif _WAKE.match(mensaje):
            activaciones += 1
        elif (s := _START.match(mensaje)):
            modos[s.group(1)] += 1
        if nivel in ("ERROR", "CRITICAL"):
            errores.append({"hora": momento.strftime("%d/%m %H:%M"), "texto": f"{origen}: {mensaje[:160]}"})

    dias_lista = [(desde + timedelta(days=i)).strftime("%Y-%m-%d") for i in range((ahora.date() - desde.date()).days + 1)]
    tabla = sorted(
        ({"nombre": n, "usos": h["usos"], "fallos": h["fallos"], "rechazadas": h["rechazadas"],
          "segundos_medio": round(statistics.mean(h["segundos"]), 2) if h["segundos"] else None}
         for n, h in herramientas.items()),
        key=lambda x: -x["usos"])
    return {
        "dias": dias,
        "peticiones": sum(por_dia.values()),
        "respuesta_mediana_s": round(statistics.median(tiempos), 1) if tiempos else None,
        "respuesta_lenta_s": round(sorted(tiempos)[int(len(tiempos) * 0.9)], 1) if len(tiempos) >= 5 else None,
        "herramientas_usadas": sum(h["usos"] for h in tabla),
        "fallos_de_herramientas": sum(h["fallos"] for h in tabla),
        "activaciones_por_voz": activaciones,
        "arranques": dict(modos),
        "herramientas": tabla[:15],
        "por_dia": [{"dia": d, "peticiones": por_dia.get(d, 0)} for d in dias_lista],
        "errores_recientes": errores[-MAX_ERRORS:][::-1],
    }
