"""
Memoria persistente (core/memory.py).

Guarda en un JSON (MEMORY_FILE, por defecto data/memoria.json) los datos que el
usuario quiere que el agente recuerde entre sesiones: preferencias, rutas,
proyectos, datos personales que él mismo comparte... Las entradas se inyectan en
el System Prompt de cada petición, así el agente las conoce sin buscarlas.
"""

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)

CATEGORIES = ("preferencia", "dato", "proyecto", "ruta", "otro")
DEFAULT_CATEGORY: str = "otro"
MAX_ENTRY_CHARS: int = 300
# Lo que cabe en el prompt; el resto sigue disponible con buscar_memoria.
PROMPT_MAX_CHARS: int = 2000


@dataclass
class MemoryEntry:
    id: int
    texto: str
    categoria: str
    creado: str
    actualizado: str


def _ahora() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def _normalizar(texto: str) -> str:
    return " ".join(texto.lower().split()).rstrip(".")


class MemoryStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()  # las herramientas corren en hilos

    # -------------------------------------------------------------- disco
    def _cargar(self) -> List[MemoryEntry]:
        if not self.path.exists():
            return []
        try:
            datos = json.loads(self.path.read_text(encoding="utf-8"))
            return [MemoryEntry(**e) for e in datos.get("entradas", [])]
        except (OSError, ValueError, TypeError) as exc:
            # No se pisa un archivo dañado: se guarda una copia y se empieza de cero.
            copia = self.path.with_suffix(f".danado-{int(time.time())}.json")
            logger.error("Memoria ilegible (%s); copia en %s", exc, copia)
            try:
                self.path.replace(copia)
            except OSError:
                pass
            return []

    def _guardar(self, entradas: List[MemoryEntry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporal = self.path.with_suffix(".tmp")
        temporal.write_text(
            json.dumps({"entradas": [asdict(e) for e in entradas]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporal.replace(self.path)  # escritura atómica

    # ---------------------------------------------------------- operaciones
    def all(self) -> List[MemoryEntry]:
        with self._lock:
            return self._cargar()

    def add(self, texto: str, categoria: str = DEFAULT_CATEGORY) -> tuple[MemoryEntry, bool]:
        """
        Añade un recuerdo. Si ya hay uno igual o que lo contiene, lo actualiza.
        Devuelve (entrada, es_nueva); si no era nueva y nada cambió, 'actualizado' queda igual.
        """
        texto = " ".join(str(texto).split())[:MAX_ENTRY_CHARS]
        if not texto:
            raise ValueError("El texto a recordar está vacío.")
        categoria = categoria if categoria in CATEGORIES else DEFAULT_CATEGORY

        with self._lock:
            entradas = self._cargar()
            clave = _normalizar(texto)
            for e in entradas:
                existente = _normalizar(e.texto)
                if clave == existente or clave in existente or existente in clave:
                    nuevo_texto = texto if len(texto) > len(e.texto) else e.texto
                    if nuevo_texto != e.texto or categoria != e.categoria:
                        e.texto, e.categoria, e.actualizado = nuevo_texto, categoria, _ahora()
                        self._guardar(entradas)
                    return e, False

            nueva = MemoryEntry(
                id=max((e.id for e in entradas), default=0) + 1,
                texto=texto,
                categoria=categoria,
                creado=_ahora(),
                actualizado=_ahora(),
            )
            entradas.append(nueva)
            self._guardar(entradas)
            return nueva, True

    def remove(self, entry_id: int) -> Optional[MemoryEntry]:
        with self._lock:
            entradas = self._cargar()
            for i, e in enumerate(entradas):
                if e.id == entry_id:
                    del entradas[i]
                    self._guardar(entradas)
                    return e
        return None

    def search(self, consulta: str = "") -> List[MemoryEntry]:
        """Coincidencia por palabras (todas deben aparecer); vacío = todo."""
        palabras = _normalizar(consulta).split()
        return [
            e for e in self.all()
            if all(p in _normalizar(f"{e.texto} {e.categoria}") for p in palabras)
        ]

    def prompt_block(self) -> str:
        """Bloque para el System Prompt, con los recuerdos más recientes primero."""
        entradas = sorted(self.all(), key=lambda e: e.actualizado, reverse=True)
        if not entradas:
            return ""
        lineas: List[str] = []
        usados = 0
        for e in entradas:
            linea = f"- [{e.id}] ({e.categoria}) {e.texto}"
            if usados + len(linea) > PROMPT_MAX_CHARS:
                lineas.append(f"- ... y {len(entradas) - len(lineas)} recuerdos más (usa buscar_memoria).")
                break
            lineas.append(linea)
            usados += len(linea)
        return (
            "## LO QUE RECUERDAS DEL USUARIO\n"
            "Datos sobre la persona con la que hablas (no sobre ti). Ya están guardados: "
            "úsalos para responder y personalizar, sin volver a llamar a 'recordar' por ellos. "
            "Al mencionarlos, háblale de tú (p. ej. 'tu editor es...').\n"
            + "\n".join(lineas)
        )


_stores: Dict[str, MemoryStore] = {}


def get_memory() -> MemoryStore:
    """Almacén de la ruta configurada (settings.memory_file)."""
    ruta = str(Path(settings.memory_file).expanduser().resolve())
    if ruta not in _stores:
        _stores[ruta] = MemoryStore(Path(ruta))
    return _stores[ruta]
