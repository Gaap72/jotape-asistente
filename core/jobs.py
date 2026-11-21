"""
Comandos y tareas en segundo plano (core/jobs.py).

Cualquier comando (git, dotnet, npm, python…) se lanza como proceso aparte y su salida va a
data/tareas/<n>.log. run_command espera hasta `espera` segundos:
  - si termina, devuelve el resultado;
  - si no, sigue en segundo plano (no bloquea a JotaPe) y avisa al terminar.
Se puede preguntar cómo va (output) o detenerlo (stop, con sus procesos hijos).
Los permisos los pide la herramienta (tools/commands.py): SIEMPRE, mostrando el comando exacto.
"""

import logging
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
JOBS_DIR: Path = PROJECT_DIR / "data" / "tareas"
DEFAULT_WAIT: int = 60
MAX_WAIT: int = 300
OUTPUT_TAIL_CHARS: int = 4000
UTF8_PREFIX: str = "chcp 65001>nul & "  # la consola de Windows en UTF-8: acentos bien en la salida


def _oem_codepage() -> str:
    try:
        import ctypes

        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return "cp850"


_OEM: str = _oem_codepage()


@dataclass
class Job:
    id: int
    comando: str
    carpeta: str
    inicio: float
    log: Path
    proceso: subprocess.Popen = field(repr=False)
    codigo: Optional[int] = None
    fin: Optional[float] = None
    avisar: bool = False  # True cuando pasó a segundo plano: se avisa al terminar
    detenida: bool = False

    @property
    def activa(self) -> bool:
        return self.codigo is None

    def duracion(self) -> float:
        return (self.fin or time.monotonic()) - self.inicio

    def estado(self) -> str:
        if self.activa:
            return f"en curso ({_tiempo(self.duracion())})"
        if self.detenida:
            return "detenida"
        return f"terminó {'bien' if self.codigo == 0 else f'con error (código {self.codigo})'} en {_tiempo(self.duracion())}"


_jobs: Dict[int, Job] = {}
_next_id = 1
_lock = threading.Lock()


def _tiempo(segundos: float) -> str:
    segundos = int(segundos)
    if segundos < 60:
        return f"{segundos} s"
    minutos, s = divmod(segundos, 60)
    return f"{minutos} min {s} s" if minutos < 60 else f"{minutos // 60} h {minutos % 60} min"


def resolve_folder(carpeta: str) -> Path:
    """Carpeta donde ejecutar: una ruta, un nombre aproximado («prpyecto IA») o, vacío, ~/Programacion."""
    from core import desktop

    if carpeta:
        ruta = Path(carpeta).expanduser()
        if ruta.is_dir():
            return ruta.resolve()
        encontrada = desktop.find_folder(carpeta)
        if encontrada is None:
            raise LookupError(f"No encontré la carpeta '{carpeta}'.")
        return encontrada
    for base in settings.allowed_dirs:
        if Path(base).expanduser().is_dir():
            return Path(base).expanduser().resolve()
    return Path.home()


def read_output(job: Job, max_chars: int = OUTPUT_TAIL_CHARS) -> str:
    try:
        datos = job.log.read_bytes()
    except OSError:
        return ""
    # Línea a línea: los programas escriben en UTF-8 (chcp 65001), pero lo que cmd ya había leído
    # antes del chcp (p. ej. el texto de un «echo») sale en la página de códigos de la consola.
    lineas = []
    for linea in datos.splitlines(keepends=True):
        try:
            lineas.append(linea.decode("utf-8"))
        except UnicodeDecodeError:
            lineas.append(linea.decode(_OEM, errors="replace"))
    texto = "".join(lineas).replace("\r\n", "\n").strip()
    return texto if len(texto) <= max_chars else "…" + texto[-max_chars:]


def _notify(job: Job) -> None:
    from core import timers

    resumen = read_output(job, 300).splitlines()[-1:] if job.codigo else []
    detalle = f" Última línea: {resumen[0]}" if resumen else ""
    timers._notifier("⚙️ JotaPe", f"La tarea {job.id} «{job.comando[:60]}» {job.estado()}.{detalle}")


def start_job(comando: str, carpeta: Path) -> Job:
    global _next_id
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        ident = _next_id
        _next_id += 1
    log = JOBS_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}-{ident}.log"
    salida = open(log, "wb")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proceso = subprocess.Popen(UTF8_PREFIX + comando, shell=True, cwd=str(carpeta), stdout=salida,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
    job = Job(ident, comando, str(carpeta), time.monotonic(), log, proceso)
    with _lock:
        _jobs[ident] = job
    logger.info("Tarea %d en %s: %s", ident, carpeta, comando)

    def esperar() -> None:
        codigo = proceso.wait()
        salida.close()
        job.fin, job.codigo = time.monotonic(), codigo
        logger.info("Tarea %d %s", ident, job.estado())
        if job.avisar and not job.detenida:
            _notify(job)

    threading.Thread(target=esperar, daemon=True, name=f"jotape-tarea-{ident}").start()
    return job


def run_command(comando: str, carpeta: str = "", espera: int = DEFAULT_WAIT) -> dict:
    """Ejecuta y espera hasta `espera` s; si tarda más, queda en segundo plano y avisará al terminar."""
    comando = comando.strip()
    if not comando:
        raise ValueError("El comando está vacío.")
    espera = max(1, min(int(espera), MAX_WAIT))
    job = start_job(comando, resolve_folder(carpeta))
    try:
        job.proceso.wait(timeout=espera)
    except subprocess.TimeoutExpired:
        job.avisar = True
        return {"terminado": False, "tarea": job.id, "carpeta": job.carpeta,
                "mensaje": f"AÚN NO TERMINA: sigue en segundo plano como tarea {job.id}; avisaré al terminar. "
                           f"Se consulta con ver_salida_tarea(id={job.id}) o se detiene con detener_tarea(id={job.id}).",
                "salida_parcial": read_output(job, 1500)}
    while job.codigo is None:  # el hilo que espera aún no anotó el final
        time.sleep(0.02)
    return {"terminado": True, "tarea": job.id, "codigo": job.codigo, "ok": job.codigo == 0,
            "carpeta": job.carpeta, "duracion": _tiempo(job.duracion()), "salida": read_output(job)}


def list_jobs() -> List[Job]:
    with _lock:
        return sorted(_jobs.values(), key=lambda j: j.id)


def get_job(ident: int = 0) -> Job:
    """La tarea `ident`; con 0, la última en curso (o la última lanzada)."""
    with _lock:
        todas = sorted(_jobs.values(), key=lambda j: j.id)
        job = _jobs.get(int(ident)) if ident else next(
            (j for j in reversed(todas) if j.activa), todas[-1] if todas else None)
    if job is None:
        if not todas:
            raise LookupError("No hay tareas." if not ident else f"No existe la tarea {ident}; no hay tareas.")
        lista = ", ".join(f"[{j.id}] {j.comando[:40]} ({j.estado()})" for j in todas[-5:])
        raise LookupError(f"No existe la tarea {ident}. Las que hay: {lista}.")
    return job


def stop_job(ident: int = 0) -> Job:
    """Detiene la tarea y todos sus procesos hijos (p. ej. el servidor que lanzó un npm run dev)."""
    job = get_job(ident)
    if job.activa:
        job.detenida = True
        subprocess.run(["taskkill", "/PID", str(job.proceso.pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            job.proceso.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        # El hilo que espera puede tardar en anotar el final: se anota ya, para que quien
        # pregunte justo después vea «detenida» y no «en curso».
        if job.codigo is None and job.proceso.returncode is not None:
            job.fin, job.codigo = time.monotonic(), job.proceso.returncode
    return job
