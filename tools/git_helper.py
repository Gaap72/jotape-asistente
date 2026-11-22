"""
Ayudante de git (tools/git_helper.py): ver qué cambió en un proyecto y hacer el commit (y subirlo).

- ver_cambios_git: rama, archivos cambiados, resumen del diff, últimos commits y un trozo del
  diff para que el modelo PROPONGA el mensaje del commit. Solo lee.
- hacer_commit: añade los cambios, hace el commit con el mensaje y, si se pide, git push.
  SIEMPRE pide permiso mostrando el mensaje, los archivos y si se sube. Se niega si entre
  los archivos nuevos hay secretos (.env, claves…).
"""

import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.security import is_sensitive
from tools.registry import tool

DIFF_CHARS: int = 3000
GIT_TIMEOUT: int = 120


def _carpeta(proyecto: str) -> Path:
    from core import jobs, projects

    try:
        ruta = Path(projects.find_project(proyecto).ruta) if proyecto.strip() else jobs.resolve_folder("")
    except LookupError:
        ruta = jobs.resolve_folder(proyecto)
    actual = ruta
    while not (actual / ".git").exists():  # el repositorio puede ser una carpeta de más arriba
        if actual.parent == actual:
            raise LookupError(f"'{ruta}' no es un repositorio de git.")
        actual = actual.parent
    return actual


def _git(carpeta: Path, *args: str, timeout: int = GIT_TIMEOUT) -> Tuple[int, str]:
    """(código, salida). Los avisos de git (stderr, p. ej. «LF will be replaced…») solo si falla o no hay salida."""
    r = subprocess.run(["git", "-c", "core.quotepath=false", "-c", "core.safecrlf=false", *args], cwd=str(carpeta),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    salida = r.stdout.rstrip()  # rstrip: en «status --porcelain» el espacio inicial cuenta
    if r.returncode != 0 or not salida:
        avisos = "\n".join(l for l in r.stderr.splitlines() if "LF will be replaced" not in l and "CRLF" not in l).strip()
        salida = (salida + "\n" + avisos).strip("\n") if avisos else salida
    return r.returncode, salida


def _cambios(carpeta: Path) -> List[str]:
    _, salida = _git(carpeta, "status", "--porcelain")
    return [l for l in salida.splitlines() if l.strip()]


def _secretos(carpeta: Path, cambios: List[str]) -> List[str]:
    rutas = [l[3:].split(" -> ")[-1].strip('"') for l in cambios]
    return [r for r in rutas if is_sensitive(carpeta / r)]


@tool
def ver_cambios_git(proyecto: str = "") -> Dict[str, Any]:
    """Muestra qué ha cambiado en un proyecto con git: rama, archivos modificados, resumen del diff, si hay commits sin subir y los últimos commits. Úsala antes de proponer un mensaje de commit.

    Args:
        proyecto: Nombre aproximado o ruta del proyecto ('prpyecto IA'); vacío = ~/Programacion.
    """
    carpeta = _carpeta(proyecto)
    _, rama = _git(carpeta, "rev-parse", "--abbrev-ref", "HEAD")
    cambios = _cambios(carpeta)
    _, resumen = _git(carpeta, "diff", "HEAD", "--stat")
    _, log = _git(carpeta, "log", "--oneline", "-5")
    codigo, cuenta = _git(carpeta, "rev-list", "--left-right", "--count", "@{u}...HEAD")
    sin_subir = None
    if codigo == 0 and cuenta.split():
        detras, delante = (int(x) for x in cuenta.split()[:2])
        sin_subir = {"commits_sin_subir": delante, "commits_por_bajar": detras}
    _, diff = _git(carpeta, "diff", "HEAD")
    datos: Dict[str, Any] = {
        "repositorio": str(carpeta), "rama": rama, "archivos_cambiados": len(cambios), "cambios": cambios[:40],
        "resumen": resumen.splitlines()[-1] if resumen else "sin cambios en archivos ya versionados",
        "ultimos_commits": log.splitlines(), **(sin_subir or {}),
        "diff": diff[:DIFF_CHARS] + ("\n…(recortado)" if len(diff) > DIFF_CHARS else ""),
    }
    secretos = _secretos(carpeta, cambios)
    if secretos:
        datos["aviso_secretos"] = f"Hay archivos con secretos entre los cambios ({', '.join(secretos)}): no se pueden subir."
    if cambios:
        datos["siguiente_paso"] = ("Propón un mensaje de commit corto en español que resuma estos cambios y pregunta si lo "
                                   "hago con hacer_commit (y si lo subo).")
    return datos


def _confirm_commit(args: Dict[str, Any]) -> Optional[str]:
    try:
        carpeta = _carpeta(str(args.get("proyecto") or ""))
        _, rama = _git(carpeta, "rev-parse", "--abbrev-ref", "HEAD")
        cambios = _cambios(carpeta)
    except (LookupError, OSError, subprocess.SubprocessError):
        return None  # la herramienta devolverá el error sin hacer nada
    lista = ", ".join(l[3:] for l in cambios[:8]) + (f" y {len(cambios) - 8} más" if len(cambios) > 8 else "")
    subir = "Y SUBIRLO a GitHub (git push)" if args.get("subir") in (True, "true", "True", 1, "1", "sí", "si") else "sin subirlo"
    return (f"Commit en {carpeta.name} (rama {rama}) {subir}:\n    «{str(args.get('mensaje', '')).strip()}»\n"
            f"Archivos ({len(cambios)}): {lista or 'ninguno'}")


@tool(confirm=_confirm_commit, always_confirm=True, timeout=GIT_TIMEOUT + 30)
def hacer_commit(proyecto: str, mensaje: str, subir: bool = False) -> Dict[str, Any]:
    """Guarda todos los cambios de un proyecto en un commit con el mensaje dado y, si se pide, los sube a GitHub. Siempre pide permiso mostrando el mensaje y los archivos.

    Args:
        proyecto: Nombre aproximado o ruta del proyecto.
        mensaje: Mensaje del commit, corto y en español.
        subir: true para hacer también git push.
    """
    mensaje = mensaje.strip()
    if not mensaje:
        raise ValueError("Falta el mensaje del commit.")
    carpeta = _carpeta(proyecto)
    cambios = _cambios(carpeta)
    if not cambios:
        return {"ok": True, "mensaje": "No hay cambios que guardar."}
    secretos = _secretos(carpeta, cambios)
    if secretos:
        raise PermissionError(f"No hago el commit: entre los cambios hay secretos ({', '.join(secretos)}). "
                              "Añádelos al .gitignore primero.")
    pasos = []
    for args in (("add", "-A"), ("commit", "-m", mensaje)):
        codigo, salida = _git(carpeta, *args)
        pasos.append(f"git {' '.join(args[:1])}: {salida[-400:] or 'ok'}")
        if codigo != 0:
            return {"ok": False, "repositorio": str(carpeta), "pasos": pasos}
    _, commit = _git(carpeta, "log", "--oneline", "-1")
    resultado: Dict[str, Any] = {"ok": True, "repositorio": str(carpeta), "commit": commit, "pasos": pasos}
    if subir:
        codigo, salida = _git(carpeta, "push")
        resultado["subido"] = codigo == 0
        resultado["push"] = salida[-600:]
    return resultado
