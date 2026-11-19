"""
Reglas de seguridad para las herramientas (core/security.py).

- Escritura (crear, sobrescribir, mover, borrar, descargar): solo dentro de las
  carpetas permitidas (ALLOWED_DIRS en .env) y nunca en carpetas del sistema.
- Lectura: libre, salvo archivos con secretos (.env, claves SSH, credenciales).
- Borrar: se manda a la Papelera de reciclaje, no se elimina para siempre.
"""

import logging
import os
import shutil
import time
from pathlib import Path
from typing import List

from config.settings import settings

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
FALLBACK_TRASH_DIR: Path = PROJECT_DIR / ".papelera"

# Carpetas donde nunca se escribe aunque estén dentro de una carpeta permitida.
_HOME = Path.home()
BLOCKED_WRITE_DIRS: List[Path] = [
    _HOME / "AppData",
    _HOME / ".ssh",
    _HOME / ".gnupg",
    _HOME / ".ollama",
    Path(os.environ.get("SystemRoot", r"C:\Windows")),
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    Path(os.environ.get("ProgramData", r"C:\ProgramData")),
]

# Archivos/carpetas con secretos que el agente no debe leer ni buscar.
SENSITIVE_NAMES = frozenset({
    ".env", ".netrc", ".pgpass", ".git-credentials", ".npmrc", ".pypirc",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "credentials", "credentials.json",
})
SENSITIVE_DIRS = frozenset({".ssh", ".gnupg", ".aws", ".azure", ".kube"})
SENSITIVE_SUFFIXES = (".pem", ".key", ".pfx", ".p12", ".kdbx")


class SecurityError(PermissionError):
    """Acción bloqueada por las reglas de seguridad."""


def resolve(path: str) -> Path:
    return Path(str(path).strip()).expanduser().resolve()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def allowed_dirs() -> List[Path]:
    return [Path(d).expanduser().resolve() for d in settings.allowed_dirs]


def is_sensitive(path: Path) -> bool:
    nombre = path.name.lower()
    if nombre in SENSITIVE_NAMES or (nombre.startswith(".env.") and nombre != ".env.example"):
        return True
    if nombre.endswith(SENSITIVE_SUFFIXES):
        return True
    return any(parte.lower() in SENSITIVE_DIRS for parte in path.parts)


def ensure_readable(path: str) -> Path:
    """Resuelve la ruta y bloquea archivos con secretos."""
    ruta = resolve(path)
    if is_sensitive(ruta):
        raise SecurityError(f"Lectura bloqueada: '{ruta.name}' puede contener secretos.")
    return ruta


def ensure_writable(path: str) -> Path:
    """Resuelve la ruta y exige que esté dentro de una carpeta permitida y no del sistema."""
    ruta = resolve(path)
    for bloqueada in BLOCKED_WRITE_DIRS:
        if _is_within(ruta, bloqueada):
            raise SecurityError(f"Escritura bloqueada: '{ruta}' está en una carpeta del sistema.")
    if is_sensitive(ruta):
        raise SecurityError(f"Escritura bloqueada: '{ruta.name}' es un archivo de secretos.")
    permitidas = allowed_dirs()
    if not any(_is_within(ruta, d) for d in permitidas):
        lista = "; ".join(str(d) for d in permitidas)
        raise SecurityError(
            f"Escritura bloqueada: '{ruta}' está fuera de las carpetas permitidas ({lista}). "
            "Se pueden añadir en ALLOWED_DIRS del archivo .env."
        )
    if any(ruta == d for d in permitidas):
        raise SecurityError(f"Escritura bloqueada: no se puede modificar la carpeta raíz permitida '{ruta}'.")
    return ruta


def move_to_trash(ruta: Path) -> str:
    """Manda un archivo o carpeta a la Papelera; si no se puede, a .papelera/ del proyecto."""
    try:
        from send2trash import send2trash

        send2trash(str(ruta))
        return "Papelera de reciclaje"
    except Exception as exc:  # paquete ausente o papelera no disponible
        logger.warning("No se pudo usar la Papelera (%s); se usa .papelera/", exc)
        FALLBACK_TRASH_DIR.mkdir(exist_ok=True)
        destino = FALLBACK_TRASH_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}_{ruta.name}"
        shutil.move(str(ruta), str(destino))
        return str(destino)
