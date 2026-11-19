"""
Rutinas (core/routines.py): frases que lanzan una lista de comandos tuyos.

Se definen en data/rutinas.json (copia rutinas.example.json para empezar):

  {"rutinas": [
    {"nombre": "subir cambios",
     "frases": ["sube los cambios", "haz push"],
     "carpeta": "",                       # vacío = la carpeta del proyecto abierto en la ventana activa
     "comandos": ["git add -A", "git commit -m \"{mensaje}\"", "git push"],
     "pide": {"mensaje": "¿Qué mensaje pongo en el commit?"}}
  ]}

Seguridad: solo se ejecutan rutinas escritas por ti (el modelo no puede inventar
comandos), siempre se pide permiso mostrando los comandos, y los valores dictados
({mensaje}) se limpian de caracteres especiales de la consola.
"""

import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
ROUTINES_FILE: Path = PROJECT_DIR / "data" / "rutinas.json"
EXAMPLE_FILE: Path = PROJECT_DIR / "rutinas.example.json"
COMMAND_TIMEOUT: int = 180
OUTPUT_TAIL_CHARS: int = 600
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_UNSAFE_CHARS = re.compile(r"[\"`$&|<>^%;\r\n]")


@dataclass
class Routine:
    nombre: str
    comandos: List[str]
    frases: List[str] = field(default_factory=list)
    carpeta: str = ""
    pide: Dict[str, str] = field(default_factory=dict)

    def placeholders(self) -> List[str]:
        vistos: List[str] = []
        for comando in self.comandos:
            for nombre in _PLACEHOLDER.findall(comando):
                if nombre not in vistos:
                    vistos.append(nombre)
        return vistos


@dataclass
class StepResult:
    comando: str
    codigo: int
    salida: str


def _norm(texto: str) -> str:
    from core.voice import normalize

    return normalize(texto)


def load_routines(path: Optional[Path] = None) -> List[Routine]:
    ruta = path or ROUTINES_FILE
    if not ruta.exists():
        return []
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    rutinas = []
    for r in datos.get("rutinas", []):
        if not r.get("nombre") or not r.get("comandos"):
            logger.warning("Rutina ignorada (sin nombre o sin comandos): %s", r)
            continue
        rutinas.append(Routine(
            nombre=r["nombre"], comandos=list(r["comandos"]), frases=list(r.get("frases", [])),
            carpeta=r.get("carpeta", ""), pide=dict(r.get("pide", {})),
        ))
    return rutinas


def find_routine(texto: str, rutinas: Optional[List[Routine]] = None) -> Optional[Routine]:
    """La rutina cuyo nombre o frase coincide con lo dicho («sube los cambios»)."""
    plano = _norm(texto)
    plano = re.sub(r"^(ejecuta|lanza|corre|haz) (la rutina )?", "", plano)
    for rutina in rutinas if rutinas is not None else load_routines():
        for frase in [rutina.nombre, *rutina.frases]:
            f = _norm(frase)
            if f and (plano == f or plano.startswith(f + " ")):
                return rutina
    return None


def sanitize_value(valor: str) -> str:
    """Un valor dictado no puede romper el comando: sin comillas, tuberías ni redirecciones."""
    return " ".join(_UNSAFE_CHARS.sub("", valor).split())


def render_commands(rutina: Routine, valores: Dict[str, str]) -> List[str]:
    faltan = [p for p in rutina.placeholders() if not valores.get(p)]
    if faltan:
        raise ValueError(f"Faltan valores para la rutina '{rutina.nombre}': {', '.join(faltan)}.")
    limpios = {k: sanitize_value(v) for k, v in valores.items()}
    return [_PLACEHOLDER.sub(lambda m: limpios[m.group(1)], c) for c in rutina.comandos]


def resolve_folder(rutina: Routine) -> Path:
    """Carpeta de la rutina; si está vacía, la del proyecto que se ve en la ventana activa."""
    from core import desktop

    if rutina.carpeta:
        ruta = Path(rutina.carpeta).expanduser()
        if not ruta.is_dir():
            raise FileNotFoundError(f"La carpeta de la rutina no existe: {ruta}")
        return ruta
    titulo = desktop.active_window_title()
    # Los editores ponen el proyecto en el título: «main.py - prpyecto IA - Antigravity».
    for parte in re.split(r"\s[-—–|]\s", titulo):
        carpeta = desktop.find_folder(parte.strip())
        if carpeta is not None:
            return carpeta
    raise LookupError(
        f"No sé en qué carpeta ejecutar '{rutina.nombre}': abre el proyecto en tu editor o pon \"carpeta\" en la rutina."
    )


def run_routine(rutina: Routine, carpeta: Path, comandos: List[str]) -> List[StepResult]:
    """Ejecuta los comandos en orden y se detiene en el primero que falle."""
    resultados: List[StepResult] = []
    for comando in comandos:
        logger.info("Rutina '%s' en %s: %s", rutina.nombre, carpeta, comando)
        try:
            proceso = subprocess.run(
                comando, shell=True, cwd=str(carpeta), capture_output=True, timeout=COMMAND_TIMEOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            salida = (proceso.stdout + proceso.stderr).decode("utf-8", errors="replace").strip()
            codigo = proceso.returncode
        except subprocess.TimeoutExpired:
            salida, codigo = f"Tiempo agotado ({COMMAND_TIMEOUT}s).", -1
        resultados.append(StepResult(comando, codigo, salida[-OUTPUT_TAIL_CHARS:]))
        if codigo != 0:
            break
    return resultados


def summarize(rutina: Routine, resultados: List[StepResult], total: int) -> str:
    """Resumen corto para decirlo en voz alta."""
    fallo = next((r for r in resultados if r.codigo != 0), None)
    if fallo is None:
        return f"Rutina {rutina.nombre} terminada: {total} comandos sin errores."
    ultima = fallo.salida.strip().splitlines()[-1] if fallo.salida.strip() else f"código {fallo.codigo}"
    return f"La rutina {rutina.nombre} falló en «{fallo.comando}»: {ultima}"
