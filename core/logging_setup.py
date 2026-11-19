"""
Configuración de logs (core/logging_setup.py).

- Consola: solo avisos y errores (no ensucia la conversación).
- Archivo logs/agente.log: todo desde INFO (mensajes, herramientas usadas, tiempos,
  errores con traceback). Rota a 1 MB y guarda 3 copias.
"""

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
LOG_DIR: Path = PROJECT_DIR / "logs"
LOG_FILE: Path = LOG_DIR / "agente.log"
LOG_MAX_BYTES: int = 1_000_000
LOG_BACKUPS: int = 3
LOG_FORMAT: str = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

# Librerías muy habladoras que no aportan al log del agente.
NOISY_LOGGERS = ("httpx", "httpcore", "openai", "urllib3", "primp", "ddgs", "faster_whisper", "PIL")


def setup_logging() -> Path:
    """Configura consola + archivo. Devuelve la ruta del log. LOG_LEVEL=DEBUG en .env para más detalle."""
    nivel_archivo = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
    raiz = logging.getLogger()
    raiz.setLevel(min(nivel_archivo, logging.WARNING))
    for handler in list(raiz.handlers):
        raiz.removeHandler(handler)

    consola = logging.StreamHandler()
    consola.setLevel(logging.WARNING)
    consola.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    raiz.addHandler(consola)

    try:
        LOG_DIR.mkdir(exist_ok=True)
        archivo = RotatingFileHandler(LOG_FILE, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
        archivo.setLevel(nivel_archivo)
        archivo.setFormatter(logging.Formatter(LOG_FORMAT))
        raiz.addHandler(archivo)
    except OSError as exc:
        raiz.warning("No se pudo crear el log en archivo (%s): %s", LOG_FILE, exc)

    for nombre in NOISY_LOGGERS:
        logging.getLogger(nombre).setLevel(logging.WARNING)
    return LOG_FILE
