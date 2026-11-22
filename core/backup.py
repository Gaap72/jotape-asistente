"""
Respaldo automático (core/backup.py): una copia al día de tus datos de JotaPe.

Guarda en Documentos\\JotaPe-respaldos\\jotape-AAAAMMDD-HHMM.zip (BACKUP_DIR en .env para
cambiarlo) la memoria, las notas, los recordatorios, las vigilancias, las rutinas, tus
preferencias de voz y vocabulario, y el historial de chats. Conserva los 14 más recientes.

NO incluye el .env (puede tener tokens) ni los modelos: si Documentos se sincroniza con la
nube, ahí no viaja nada secreto.

    python main.py --respaldo                 hace uno ahora
    python main.py --restaurar <archivo.zip>  vuelve a ese respaldo (antes guarda el estado actual)
"""

import logging
import os
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)

KEEP: int = 14
EVERY_SECONDS: float = 24 * 3600
CHECK_EVERY_SECONDS: float = 3600  # el programador lo mira una vez por hora
PREFIX: str = "jotape-"

_ultima_revision: float = 0.0


def backup_dir() -> Path:
    return Path(os.getenv("BACKUP_DIR") or (Path.home() / "Documents" / "JotaPe-respaldos")).expanduser()


def _sources() -> Dict[str, Path]:
    """Nombre dentro del zip -> archivo o carpeta de datos actual."""
    from core import routines, vocabulary, voice_prefs

    recordatorios = Path(settings.reminders_file).expanduser()
    return {
        "memoria.json": Path(settings.memory_file).expanduser(),
        "notas.md": Path(settings.notes_file).expanduser(),
        "recordatorios.json": recordatorios,
        "vigilancias.json": recordatorios.with_name("vigilancias.json"),
        "rutinas.json": Path(routines.ROUTINES_FILE),
        "voz.json": Path(voice_prefs.PREFS_FILE),
        "vocabulario.txt": Path(vocabulary.USER_VOCABULARY_FILE),
        "chats": Path(settings.history_dir).expanduser(),
    }


def list_backups() -> List[Path]:
    carpeta = backup_dir()
    if not carpeta.is_dir():
        return []
    return sorted(carpeta.glob(f"{PREFIX}*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)


def make_backup(etiqueta: str = "") -> Optional[Path]:
    """Hace un respaldo ahora. Devuelve la ruta del zip, o None si no hay nada que guardar."""
    fuentes = {n: r for n, r in _sources().items() if r.exists()}
    if not fuentes:
        return None
    carpeta = backup_dir()
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = f"{PREFIX}{datetime.now():%Y%m%d-%H%M%S}{'-' + etiqueta if etiqueta else ''}.zip"
    destino = carpeta / nombre
    temporal = destino.with_suffix(".tmp")
    with zipfile.ZipFile(temporal, "w", zipfile.ZIP_DEFLATED) as z:
        for arcname, ruta in fuentes.items():
            if ruta.is_dir():
                for archivo in sorted(ruta.rglob("*")):
                    if archivo.is_file():
                        z.write(archivo, f"{arcname}/{archivo.relative_to(ruta).as_posix()}")
            else:
                z.write(ruta, arcname)
    temporal.replace(destino)
    _prune()
    logger.info("Respaldo hecho: %s (%d KB)", destino, destino.stat().st_size // 1024)
    return destino


def _prune() -> None:
    for viejo in list_backups()[KEEP:]:
        try:
            viejo.unlink()
        except OSError as exc:
            logger.warning("No se pudo borrar el respaldo viejo %s: %s", viejo, exc)


def maybe_backup(ahora: Optional[float] = None) -> Optional[Path]:
    """Lo llama el programador: hace el respaldo del día si toca (como mucho una revisión por hora)."""
    global _ultima_revision
    ahora = ahora or time.time()
    if ahora - _ultima_revision < CHECK_EVERY_SECONDS:
        return None
    _ultima_revision = ahora
    respaldos = list_backups()
    if respaldos and ahora - respaldos[0].stat().st_mtime < EVERY_SECONDS:
        return None
    try:
        return make_backup()
    except OSError as exc:
        logger.warning("No se pudo hacer el respaldo diario: %s", exc)
        return None


def restore(zip_path: str) -> List[str]:
    """Vuelve al estado de un respaldo. Antes guarda el estado actual («antes-de-restaurar»)."""
    origen = Path(zip_path).expanduser()
    if not origen.is_file():
        raise FileNotFoundError(f"No existe el respaldo '{origen}'.")
    make_backup("antes-de-restaurar")
    fuentes = _sources()
    restaurados: List[str] = []
    with zipfile.ZipFile(origen) as z:
        for info in z.infolist():
            raiz, _, resto = info.filename.partition("/")
            if raiz not in fuentes or ".." in Path(info.filename).parts or info.is_dir():
                continue  # solo nombres conocidos, nunca rutas fuera de los datos
            destino = fuentes[raiz] / resto if resto else fuentes[raiz]
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(z.read(info))
            restaurados.append(info.filename)
    logger.info("Restaurado %s (%d archivos)", origen, len(restaurados))
    return restaurados
