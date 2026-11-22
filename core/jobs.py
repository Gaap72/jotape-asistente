"""
Comandos y tareas en segundo plano (core/jobs.py).

Cualquier comando (git, dotnet, npm, python…) se lanza como proceso aparte y su salida va a
data/tareas/<n>.log. run_command espera hasta `espera` segundos:
  - si termina, devuelve el resultado;
  - si no, sigue en segundo plano (no bloquea a JotaPe) y avisa al terminar.
Se puede preguntar cómo va (output) o detenerlo (stop, con sus procesos hijos).
Los permisos los pide la herramienta (tools/commands.py): SIEMPRE, mostrando el comando exacto.
"""

import json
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


# Comandos que pueden destruir algo sin vuelta atrás: piden permiso DOS veces (ver danger_reason).
DANGER_MARK: str = "⚠️ PELIGROSO"
_DANGER_RULES = [
    (r"\b(?:rd|rmdir)\b.*\s/s\b|\bremove-item\b.*-recurse|\brm\s+-[a-z]*(?:rf|fr)", "borra carpetas enteras sin pasar por la Papelera"),
    (r"\b(?:del|erase)\b|\bremove-item\b|\brm\s", "borra archivos sin pasar por la Papelera"),
    (r"\bformat\s+[a-z]:|\bdiskpart\b|\bbcdedit\b|\bcipher\s+/w", "toca discos o el arranque de Windows"),
    (r"\bgit\s+push\b.*(?:--force|\s-f\b|\+)", "sobrescribe la historia de GitHub (push --force)"),
    (r"\bgit\s+reset\b.*--hard", "descarta cambios sin guardar (git reset --hard)"),
    (r"\bgit\s+clean\b.*-[a-z]*f", "borra los archivos que git no controla (git clean)"),
    (r"\bgit\s+(?:checkout|restore)\s+(?:--\s+)?\.(?:\s|$)", "descarta todos los cambios sin guardar"),
    (r"\bgit\s+branch\s+(?-i:-D)\b", "borra una rama aunque no esté unida"),  # -d (seguro) no cuenta
    (r"\breg(?:\.exe)?\s+(?:delete|add|import)\b|\bset-itemproperty\b.*hk(?:lm|cu)", "modifica el registro de Windows"),
    (r"\b(?:shutdown|restart-computer|stop-computer)\b", "apaga o reinicia el equipo"),
    (r"\btaskkill\b|\bstop-process\b", "cierra programas a la fuerza"),
    (r"\b(?:npm|pnpm|yarn)\s+publish\b|\bnuget\s+push\b|\btwine\s+upload\b", "publica un paquete en internet"),
    (r"\bdrop\s+(?:table|database|schema)\b|\btruncate\s+table\b", "borra datos de una base de datos"),
    (r"\b(?:icacls|takeown|attrib)\b", "cambia permisos o atributos de archivos"),
]


def danger_reason(comando: str) -> Optional[str]:
    """Por qué un comando es peligroso, o None si no lo parece."""
    import re

    texto = " " + comando.strip() + " "
    for patron, motivo in _DANGER_RULES:
        if re.search(patron, texto, re.IGNORECASE):
            return motivo
    return None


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
    inicio: float  # time.time(): sirve también entre sesiones
    log: Path
    proceso: Optional[subprocess.Popen] = field(default=None, repr=False)  # None = de una sesión anterior
    pid: int = 0
    codigo: Optional[int] = None
    fin: Optional[float] = None
    avisar: bool = False  # True cuando pasó a segundo plano: se avisa al terminar
    detenida: bool = False
    interrumpida: bool = False  # acabó (o se cortó) con JotaPe cerrado: no se sabe su resultado
    previa: bool = False  # lanzada en una sesión anterior de JotaPe
    avisada: bool = False  # ya se avisó de que quedó a medias

    @property
    def activa(self) -> bool:
        if self.codigo is not None or self.detenida or self.interrumpida:
            return False
        if self.proceso is not None:
            return True
        if _pid_alive(self.pid, self.inicio):
            return True
        # Adoptada de la sesión anterior y ya no corre: no hay forma de saber cómo acabó.
        self.interrumpida, self.fin = True, time.time()
        _save_record(self)
        return False

    def duracion(self) -> float:
        return (self.fin or time.time()) - self.inicio

    def estado(self) -> str:
        if self.activa:
            return f"en curso ({_tiempo(self.duracion())}{', desde la sesión anterior' if self.previa else ''})"
        if self.detenida:
            return "detenida"
        if self.interrumpida:
            return "sin resultado: terminó o se cortó con JotaPe cerrado (mira su salida o relánzala)"
        return f"terminó {'bien' if self.codigo == 0 else f'con error (código {self.codigo})'} en {_tiempo(self.duracion())}"


_jobs: Dict[int, Job] = {}
_next_id = 1
_lock = threading.Lock()
_loaded = False
HISTORY_KEEP: int = 30  # tareas que se recuerdan entre sesiones


# ------------------------------------------------- registro (sobrevive al cierre)
def _registry() -> Path:
    return JOBS_DIR / "registro.json"


def _record(job: Job) -> dict:
    return {"id": job.id, "comando": job.comando, "carpeta": job.carpeta, "inicio": job.inicio, "log": str(job.log),
            "pid": job.pid, "codigo": job.codigo, "fin": job.fin, "detenida": job.detenida,
            "interrumpida": job.interrumpida, "avisada": job.avisada}


def _read_registry() -> List[dict]:
    try:
        return json.loads(_registry().read_text(encoding="utf-8")).get("tareas", [])
    except (OSError, ValueError):
        return []


_registry_lock = threading.Lock()


def _save_record(job: Job) -> None:
    with _registry_lock:
        registros = [r for r in _read_registry() if r.get("id") != job.id] + [_record(job)]
        registros = sorted(registros, key=lambda r: r.get("id", 0))[-HISTORY_KEEP:]
        try:
            JOBS_DIR.mkdir(parents=True, exist_ok=True)
            temporal = _registry().with_suffix(".tmp")
            temporal.write_text(json.dumps({"tareas": registros}, ensure_ascii=False, indent=1), encoding="utf-8")
            temporal.replace(_registry())
        except OSError as exc:
            logger.warning("No se pudo guardar el registro de tareas: %s", exc)


def _pid_alive(pid: int, inicio: float) -> bool:
    """¿Sigue vivo ese proceso Y es el mismo (creado cuando empezó la tarea)? Windows reutiliza los PID."""
    if not pid:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            codigo = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(codigo)) or codigo.value != 259:  # STILL_ACTIVE
                return False
            tiempos = [wintypes.FILETIME() for _ in range(4)]
            if not k32.GetProcessTimes(h, *(ctypes.byref(t) for t in tiempos)):
                return True
            ticks = (tiempos[0].dwHighDateTime << 32) | tiempos[0].dwLowDateTime
            return abs(ticks / 10_000_000 - 11644473600 - inicio) < 30
        finally:
            k32.CloseHandle(h)
    except (AttributeError, OSError):
        return False


def _load_previous() -> None:
    """La primera vez: recupera las tareas de sesiones anteriores (las que siguen corriendo se «adoptan»)."""
    global _loaded, _next_id
    with _lock:
        if _loaded:
            return
        _loaded = True
        for r in _read_registry():
            try:
                job = Job(int(r["id"]), r["comando"], r["carpeta"], float(r["inicio"]), Path(r["log"]), None,
                          int(r.get("pid") or 0), r.get("codigo"), r.get("fin"), detenida=bool(r.get("detenida")),
                          interrumpida=bool(r.get("interrumpida")), previa=True, avisada=bool(r.get("avisada")))
            except (KeyError, TypeError, ValueError):
                continue
            _jobs.setdefault(job.id, job)
            _next_id = max(_next_id, job.id + 1)
    for job in list(_jobs.values()):
        if job.previa:
            _ = job.activa  # si ya no corre, queda marcada como «a medias»


def startup_report() -> int:
    """Al arrancar: avisa (una vez) de las tareas que quedaron a medias y de las que siguen corriendo solas."""
    from core import timers

    _load_previous()
    with _lock:
        previas = [j for j in _jobs.values() if j.previa]
    medias = [j for j in previas if j.interrumpida and not j.avisada and time.time() - (j.fin or j.inicio) < 2 * 86400]
    vivas = [j for j in previas if j.activa]
    partes = []
    if medias:
        partes.append("estas tareas terminaron o se cortaron sin que pudiera ver el resultado: "
                      + "; ".join(f"[{j.id}] {j.comando[:40]}" for j in medias[:4])
                      + " (pregúntame por su salida o di «relanza la tarea N»)")
    if vivas:
        partes.append("siguen corriendo solas: " + "; ".join(f"[{j.id}] {j.comando[:40]}" for j in vivas[:4]))
    if partes:
        timers._notifier("⚙️ JotaPe", "Mientras JotaPe estaba cerrado, " + ". Y ".join(partes) + ".")
        for j in medias:
            j.avisada = True
            _save_record(j)
    return len(medias) + len(vivas)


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
    _load_previous()
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        ident = _next_id
        _next_id += 1
    log = JOBS_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}-{ident}.log"
    salida = open(log, "wb")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proceso = subprocess.Popen(UTF8_PREFIX + comando, shell=True, cwd=str(carpeta), stdout=salida,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
    job = Job(ident, comando, str(carpeta), time.time(), log, proceso, proceso.pid)
    with _lock:
        _jobs[ident] = job
    _save_record(job)
    logger.info("Tarea %d en %s: %s", ident, carpeta, comando)

    def esperar() -> None:
        codigo = proceso.wait()
        salida.close()
        if job.codigo is None:
            job.fin, job.codigo = time.time(), codigo
        _save_record(job)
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
    _load_previous()
    with _lock:
        return sorted(_jobs.values(), key=lambda j: j.id)


def get_job(ident: int = 0) -> Job:
    """La tarea `ident`; con 0, la última en curso (o la última lanzada)."""
    _load_previous()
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
        subprocess.run(["taskkill", "/PID", str(job.pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if job.proceso is not None:
            try:
                job.proceso.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            # El hilo que espera puede tardar en anotar el final: se anota ya, para que quien
            # pregunte justo después vea «detenida» y no «en curso».
            if job.codigo is None and job.proceso.returncode is not None:
                job.fin, job.codigo = time.time(), job.proceso.returncode
        else:
            job.fin = time.time()
        _save_record(job)
    return job


def relaunch_job(ident: int, espera: int = DEFAULT_WAIT) -> dict:
    """Vuelve a lanzar el comando de una tarea (p. ej. una que quedó a medias al cerrar JotaPe)."""
    job = get_job(ident)
    if job.activa:
        raise ValueError(f"La tarea {job.id} sigue en curso; no hace falta relanzarla.")
    return run_command(job.comando, job.carpeta, espera)
