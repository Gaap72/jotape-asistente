"""
Notas rápidas (core/notes.py): «anota: estudiar árboles binarios», «toma nota de comprar leche».

Se guardan en data/notas.md (NOTES_FILE), una por línea con su fecha, en un Markdown que
puedes abrir y editar a mano. Diferencia con la memoria: la memoria guarda datos sobre ti
para personalizar las respuestas; las notas son tus apuntes y pendientes.
"""

import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from config.settings import settings

HEADER = "# Notas de JotaPe\n\n"
_LINE = re.compile(r"^- \[(?P<fecha>\d{4}-\d{2}-\d{2} \d{2}:\d{2})\] (?P<texto>.+)$")
MAX_NOTE_CHARS: int = 500
_lock = threading.Lock()


@dataclass
class Note:
    numero: int  # 1 = la más antigua
    fecha: str
    texto: str


def notes_path() -> Path:
    ruta = Path(settings.notes_file).expanduser()
    return ruta if ruta.is_absolute() else Path(__file__).resolve().parent.parent / ruta


def all_notes() -> List[Note]:
    ruta = notes_path()
    if not ruta.exists():
        return []
    notas = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        m = _LINE.match(linea.strip())
        if m:
            notas.append(Note(len(notas) + 1, m.group("fecha"), m.group("texto")))
    return notas


def add_note(texto: str) -> Note:
    texto = " ".join(str(texto).split()).strip(" .:,")[:MAX_NOTE_CHARS]
    if not texto:
        raise ValueError("La nota está vacía.")
    texto = texto[0].upper() + texto[1:]
    fecha = time.strftime("%Y-%m-%d %H:%M")
    with _lock:
        ruta = notes_path()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        nuevo = not ruta.exists()
        with open(ruta, "a", encoding="utf-8") as f:
            if nuevo:
                f.write(HEADER)
            f.write(f"- [{fecha}] {texto}\n")
    return Note(len(all_notes()), fecha, texto)


def search_notes(consulta: str = "", ultimas: Optional[int] = None) -> List[Note]:
    """Notas que contienen todas las palabras (sin distinguir acentos); vacío = todas."""
    from core.voice import normalize

    palabras = normalize(consulta).split()
    notas = [n for n in all_notes() if all(p in normalize(n.texto) for p in palabras)]
    return notas[-ultimas:] if ultimas else notas


def delete_note(numero: int) -> Note:
    """Borra la nota número N (las demás se conservan tal cual, también lo que escribiste a mano)."""
    with _lock:
        ruta = notes_path()
        lineas = ruta.read_text(encoding="utf-8").splitlines(keepends=True) if ruta.exists() else []
        contador = 0
        for i, linea in enumerate(lineas):
            m = _LINE.match(linea.strip())
            if m:
                contador += 1
                if contador == numero:
                    del lineas[i]
                    ruta.write_text("".join(lineas), encoding="utf-8")
                    return Note(numero, m.group("fecha"), m.group("texto"))
    raise LookupError(f"No existe la nota {numero}.")
