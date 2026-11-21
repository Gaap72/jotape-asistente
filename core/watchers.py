"""
Vigilancias (core/watchers.py): cosas que JotaPe revisa solo, siempre pendiente.

  - carpeta: avisa cuando aparece un archivo nuevo (opcionalmente solo los que encajan con
    un patrón, p. ej. '*.pdf').
  - comando: ejecuta un comando cada N minutos (p. ej. 'git fetch' o un script) y avisa del
    resultado: siempre, solo si falla o solo si cambia la salida.

Se guardan en data/vigilancias.json (junto a los recordatorios) y siguen tras reiniciar.
Las revisa el mismo hilo que los recordatorios (core/reminders.start_scheduler), cada 15 s.
El permiso de un comando repetido se pide UNA vez, al crearlo (tools/watchers.py); después
corre solo hasta que se quite la vigilancia.
"""

import fnmatch
import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)

MIN_MINUTES: int = 1
MAX_KNOWN: int = 5000  # nombres recordados por carpeta (para no crecer sin fin)
NOTIFY_MAX_FILES: int = 5
AVISOS = ("siempre", "si falla", "si cambia")

_lock = threading.Lock()


@dataclass
class Watch:
    id: int
    tipo: str  # 'carpeta' | 'comando'
    objetivo: str  # ruta de la carpeta o comando
    creado: str
    patron: str = "*"  # carpeta: qué archivos interesan
    carpeta: str = ""  # comando: dónde se ejecuta
    cada: int = 0  # comando: minutos entre ejecuciones
    avisar: str = "siempre"  # comando: 'siempre' | 'si falla' | 'si cambia'
    proximo: str = ""  # comando: ISO de la próxima ejecución
    conocidos: List[str] = field(default_factory=list)  # carpeta: archivos ya vistos
    ultima: str = ""  # resumen del último resultado
    tarea: int = 0  # comando: tarea en curso (core/jobs), 0 si ninguna

    def descripcion(self) -> str:
        if self.tipo == "carpeta":
            que = "archivos nuevos" if self.patron in ("", "*") else f"archivos nuevos «{self.patron}»"
            return f"{que} en {self.objetivo}"
        cada = "cada minuto" if self.cada == 1 else (
            f"cada {self.cada // 60} h" if self.cada % 60 == 0 else f"cada {self.cada} min")
        return f"«{self.objetivo}» {cada} en {self.carpeta} (avisa {self.avisar})"


def _ruta() -> Path:
    return Path(settings.reminders_file).expanduser().with_name("vigilancias.json")


def _cargar() -> List[Watch]:
    ruta = _ruta()
    if not ruta.exists():
        return []
    try:
        return [Watch(**v) for v in json.loads(ruta.read_text(encoding="utf-8")).get("vigilancias", [])]
    except (ValueError, TypeError) as exc:
        copia = ruta.with_suffix(f".danado-{int(time.time())}.json")
        logger.error("Vigilancias ilegibles (%s); copia en %s", exc, copia)
        ruta.replace(copia)
        return []


def _guardar(vigilancias: List[Watch]) -> None:
    ruta = _ruta()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps({"vigilancias": [asdict(v) for v in vigilancias]}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    temporal.replace(ruta)


def _listar(carpeta: Path, patron: str) -> List[str]:
    try:
        return sorted(p.name for p in carpeta.iterdir()
                      if p.is_file() and fnmatch.fnmatch(p.name.lower(), (patron or "*").lower()))
    except OSError:
        return []


def _nuevo_id(todas: List[Watch]) -> int:
    return max((v.id for v in todas), default=0) + 1


def add_folder_watch(carpeta: str, patron: str = "*") -> Watch:
    """Vigila una carpeta permitida (ALLOWED_DIRS) y avisa de cada archivo nuevo."""
    from core import desktop, security

    ruta = Path(carpeta).expanduser()
    if not ruta.is_dir():
        encontrada = desktop.find_folder(carpeta)
        if encontrada is None:
            raise LookupError(f"No encontré la carpeta '{carpeta}'.")
        ruta = encontrada
    ruta = security.ensure_readable(str(ruta))
    # Corre sola sin preguntar: solo dentro de las carpetas permitidas.
    if not any(security._is_within(ruta, d) for d in security.allowed_dirs()):
        raise security.SecurityError(f"Solo se vigilan carpetas permitidas (ALLOWED_DIRS en .env); '{ruta}' no lo es.")
    patron = (patron or "*").strip()
    with _lock:
        todas = _cargar()
        for v in todas:
            if v.tipo == "carpeta" and Path(v.objetivo) == ruta and v.patron == patron:
                return v  # ya se vigila
        v = Watch(_nuevo_id(todas), "carpeta", str(ruta), datetime.now().strftime("%Y-%m-%dT%H:%M"),
                  patron=patron, conocidos=_listar(ruta, patron)[-MAX_KNOWN:])
        todas.append(v)
        _guardar(todas)
    logger.info("Vigilancia %d: %s", v.id, v.descripcion())
    return v


def add_command_watch(comando: str, cada: int, carpeta: str = "", avisar: str = "siempre") -> Watch:
    """Ejecuta `comando` cada `cada` minutos (la primera vez, al cumplirse el primer intervalo)."""
    from core import jobs

    comando = comando.strip()
    if not comando:
        raise ValueError("El comando está vacío.")
    avisar = avisar.strip().lower().replace("_", " ") or "siempre"
    if avisar not in AVISOS:
        raise ValueError(f"'avisar' debe ser uno de: {', '.join(AVISOS)}.")
    cada = max(MIN_MINUTES, int(cada))
    ruta = jobs.resolve_folder(carpeta)
    with _lock:
        todas = _cargar()
        v = Watch(_nuevo_id(todas), "comando", comando, datetime.now().strftime("%Y-%m-%dT%H:%M"),
                  carpeta=str(ruta), cada=cada, avisar=avisar,
                  proximo=(datetime.now() + timedelta(minutes=cada)).strftime("%Y-%m-%dT%H:%M:%S"))
        todas.append(v)
        _guardar(todas)
    logger.info("Vigilancia %d: %s", v.id, v.descripcion())
    return v


def all_watches() -> List[Watch]:
    with _lock:
        return _cargar()


def delete_watch(ident: int) -> Watch:
    with _lock:
        todas = _cargar()
        for i, v in enumerate(todas):
            if v.id == int(ident):
                del todas[i]
                _guardar(todas)
                break
        else:
            raise LookupError(f"No existe la vigilancia {ident}.")
    if v.tipo == "comando" and v.tarea:
        _stop_task(v.tarea)
    logger.info("Vigilancia %d quitada: %s", v.id, v.descripcion())
    return v


def delete_all() -> List[Watch]:
    """Quita todas las vigilancias (y detiene sus comandos en curso)."""
    with _lock:
        todas = _cargar()
        _guardar([])
    for v in todas:
        if v.tipo == "comando" and v.tarea:
            _stop_task(v.tarea)
    logger.info("Quitadas todas las vigilancias (%d).", len(todas))
    return todas


def _stop_task(ident: int) -> None:
    from core import jobs

    try:
        jobs.stop_job(ident)
    except LookupError:
        pass


# ----------------------------------------------------------------------- revisión
def _notify(titulo: str, mensaje: str) -> None:
    from core import timers

    timers._notifier(titulo, mensaje)


def _check_folder(v: Watch) -> bool:
    """Avisa de los archivos nuevos. Devuelve True si cambió lo guardado."""
    actuales = _listar(Path(v.objetivo), v.patron)
    conocidos = set(v.conocidos)
    nuevos = [n for n in actuales if n not in conocidos]
    if nuevos:
        lista = ", ".join(nuevos[:NOTIFY_MAX_FILES]) + (f" y {len(nuevos) - NOTIFY_MAX_FILES} más"
                                                         if len(nuevos) > NOTIFY_MAX_FILES else "")
        _notify("📁 JotaPe", f"{'Archivo nuevo' if len(nuevos) == 1 else f'{len(nuevos)} archivos nuevos'} "
                            f"en {Path(v.objetivo).name}: {lista}")
        v.ultima = f"{datetime.now():%d/%m %H:%M}: {lista}"
    if nuevos or len(actuales) != len(conocidos):
        # Se recuerda lo que hay ahora (los borrados se olvidan: si vuelven, se avisa otra vez).
        v.conocidos = actuales[-MAX_KNOWN:]
        return True
    return False


def _check_command(v: Watch, ahora: datetime) -> bool:
    """Lanza el comando si toca y avisa cuando termina. Devuelve True si cambió lo guardado."""
    from core import jobs

    cambio = False
    if v.tarea:
        try:
            job = jobs.get_job(v.tarea)
        except LookupError:  # JotaPe se reinició con la tarea a medias
            job = None
        if job is not None and job.activa:
            return False  # sigue en curso: no se lanza otra encima
        if job is not None and not job.detenida:
            salida = jobs.read_output(job, 300)
            ultima_linea = salida.splitlines()[-1] if salida else "(sin salida)"
            resumen = f"{'bien' if job.codigo == 0 else f'error {job.codigo}'}: {ultima_linea}"
            avisar = (v.avisar == "siempre" or (v.avisar == "si falla" and job.codigo != 0)
                      or (v.avisar == "si cambia" and resumen != v.ultima))
            if avisar:
                _notify("🔁 JotaPe", f"«{v.objetivo[:50]}» terminó {resumen}")
            v.ultima = resumen
        v.tarea = 0
        cambio = True
    if v.proximo and datetime.fromisoformat(v.proximo) <= ahora:
        try:
            v.tarea = jobs.start_job(v.objetivo, Path(v.carpeta)).id
        except OSError as exc:
            v.ultima = f"no se pudo lanzar: {exc}"
            logger.warning("Vigilancia %d: %s", v.id, v.ultima)
        # La siguiente, contando desde ahora (si el equipo estuvo apagado no se recuperan las perdidas).
        v.proximo = (ahora + timedelta(minutes=v.cada)).strftime("%Y-%m-%dT%H:%M:%S")
        cambio = True
    return cambio


def tick(ahora: Optional[datetime] = None) -> None:
    """Una pasada por todas las vigilancias (la llama el programador cada 15 s)."""
    ahora = ahora or datetime.now()
    with _lock:
        todas = _cargar()
        cambio = False
        for v in todas:
            try:
                cambio |= _check_folder(v) if v.tipo == "carpeta" else _check_command(v, ahora)
            except Exception:
                logger.exception("Error revisando la vigilancia %d", v.id)
        if cambio:
            _guardar(todas)


def summary() -> Dict[str, int]:
    todas = all_watches()
    return {"carpetas": sum(v.tipo == "carpeta" for v in todas), "comandos": sum(v.tipo == "comando" for v in todas)}
