"""
Herramientas de sistema de archivos.
Lectura libre salvo secretos; escritura solo en carpetas permitidas; las acciones
que borran o sobrescriben piden confirmación (ver core/security.py).
"""

import fnmatch
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.security import ensure_readable, ensure_writable, is_sensitive, move_to_trash, resolve
from tools.registry import tool

GREP_MAX_RESULTS: int = 500
SKIP_DIRS = frozenset({".git", "node_modules", "venv", ".venv", "__pycache__"})
# Al buscar (glob/grep) tampoco se entra en carpetas de compilados y dependencias: recorrerlas
# costaba 12 s en ~/Programacion y nunca tienen lo que se busca.
SEARCH_SKIP_DIRS = SKIP_DIRS | frozenset({
    "env", "site-packages", "dist", "build", "obj", "bin", ".next", ".nuxt", ".gradle", ".idea", ".vs",
    "target", "Library", "Temp", "Logs", ".mypy_cache", ".pytest_cache", ".tox", "coverage", "packages",
})
GREP_MAX_FILE_BYTES: int = 2 * 1024 * 1024  # archivos más grandes (modelos, bases de datos) no se leen


def counted(items: List[str], nombre: str) -> Dict[str, Any]:
    """Devuelve la lista con su total ya contado: los modelos pequeños cuentan mal (dijo 9 de 10)."""
    return {"total": len(items), nombre: items}


def locate(path: str) -> str:
    """Para leer: si la ruta no existe, busca sus carpetas por nombre aproximado.

    «prpyecto IA/README.md», «Programacion» o una ruta completa mal adivinada por el modelo
    («C:/Users/x/Programacion/prpyecto IA/README.md», sin la carpeta Proyectos_IA) -> la ruta real
    (core.desktop.find_folder, dentro de las carpetas permitidas).
    """
    ruta = resolve(path)
    original = Path(str(path).strip())
    if ruta.exists() or not str(path).strip() or str(path).strip() in (".", ".."):
        return str(ruta)
    from core.desktop import find_folder

    partes = original.parts
    if not original.is_absolute():
        for i in range(len(partes), 0, -1):
            base = find_folder(str(Path(*partes[:i])))
            if base is not None and (base.joinpath(*partes[i:])).exists():
                return str(base.joinpath(*partes[i:]))
    # Cada carpeta de la ruta, de la más cercana al archivo hacia atrás, como nombre aproximado.
    for j in range(len(partes) - 1, -1, -1):
        nombre = partes[j]
        if nombre == original.anchor or (j == len(partes) - 1 and Path(nombre).suffix):
            continue
        base = find_folder(nombre)
        if base is not None and (base.joinpath(*partes[j + 1:])).exists():
            return str(base.joinpath(*partes[j + 1:]))
    return str(ruta)


# ------------------------------------------------- reglas de confirmación
def _confirm_write(args: Dict[str, Any]) -> Optional[str]:
    ruta = resolve(args.get("path", ""))
    if ruta.exists():
        return f"Sobrescribir el archivo existente '{ruta}'"
    return None


def _confirm_delete(args: Dict[str, Any]) -> Optional[str]:
    ruta = resolve(args.get("path", ""))
    tipo = "la carpeta (y todo su contenido)" if ruta.is_dir() else "el archivo"
    return f"Mandar a la Papelera {tipo} '{ruta}'"


def _confirm_move(args: Dict[str, Any]) -> Optional[str]:
    origen, destino = resolve(args.get("src", "")), resolve(args.get("dst", ""))
    aviso = " (el destino ya existe y se reemplazará)" if destino.exists() else ""
    return f"Mover '{origen}' a '{destino}'{aviso}"


def _confirm_copy(args: Dict[str, Any]) -> Optional[str]:
    destino = resolve(args.get("dst", ""))
    if destino.exists():
        return f"Copiar sobre '{destino}', que ya existe y se reemplazará"
    return None


# ------------------------------------------------------------- lectura
@tool
def read_file(path: str, offset: int = 0, limit: Optional[int] = None) -> str:
    """Lee un archivo de texto y devuelve su contenido con números de línea.

    Args:
        path: Ruta del archivo (absoluta o relativa).
        offset: Número de líneas a saltar desde el inicio.
        limit: Máximo de líneas a devolver; vacío para todas.
    """
    full_path = ensure_readable(locate(path))
    if not full_path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    if not full_path.is_file():
        raise ValueError(f"Not a file: {path}")

    with open(full_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    if offset > 0:
        lines = lines[offset:]
    if limit is not None:
        lines = lines[:limit]

    return "".join(f"{i + offset + 1}: {line}" for i, line in enumerate(lines))


@tool
def list_files(path: str = ".", recursive: bool = False) -> Dict[str, Any]:
    """Lista lo que hay en una carpeta: sus subcarpetas (p. ej. los proyectos) y sus archivos.

    Args:
        path: Carpeta a listar: ruta o nombre aproximado ('Programacion', 'prpyecto IA').
        recursive: true para incluir los archivos de las subcarpetas.
    """
    full_path = resolve(locate(path))
    if not full_path.exists():
        raise FileNotFoundError(f"Directory not found: {path}")
    if not full_path.is_dir():
        raise ValueError(f"Not a directory: {path}")

    files = []
    if recursive:
        for root, dirs, filenames in os.walk(full_path):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in filenames:
                files.append(str(Path(root).relative_to(full_path) / f))
    else:
        carpetas = sorted(f.name for f in full_path.iterdir()
                          if f.is_dir() and f.name not in SKIP_DIRS and not f.name.startswith((".", "$")))
        files = [f.name for f in full_path.iterdir() if f.is_file()]
        if carpetas:
            return {"carpeta": str(full_path), "total_carpetas": len(carpetas), "carpetas": carpetas,
                    **counted(sorted(files), "archivos")}
    return counted(sorted(files), "archivos")


def walk_files(root: Path):
    """Archivos bajo `root` sin entrar en SEARCH_SKIP_DIRS ni en carpetas ocultas."""
    for carpeta, dirs, archivos in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SEARCH_SKIP_DIRS and not d.startswith(".")]
        for nombre in archivos:
            yield Path(carpeta) / nombre


def _parece_binario(ruta: Path) -> bool:
    try:
        with open(ruta, "rb") as f:
            return b"\0" in f.read(2048)
    except OSError:
        return True


@tool
def glob_files(pattern: str, root: str = ".") -> Dict[str, Any]:
    """Busca archivos por patrón de nombre (p. ej. '*.py') dentro de una carpeta y sus subcarpetas.

    Args:
        pattern: Patrón glob, por ejemplo '*.py', 'test_*.txt' o 'src/*.cs'.
        root: Carpeta donde buscar: ruta o nombre aproximado.
    """
    full_root = resolve(locate(root))
    patron = pattern.replace("\\", "/").replace("**/", "")
    con_ruta = "/" in patron
    matches = []
    for ruta in walk_files(full_root):
        rel = ruta.relative_to(full_root).as_posix()
        if fnmatch.fnmatch(rel if con_ruta else ruta.name, patron) or (con_ruta and fnmatch.fnmatch(rel, "*/" + patron)):
            matches.append(str(ruta.relative_to(full_root)))
    return counted(sorted(matches), "archivos")


@tool
def grep_files(pattern: str, path: str = ".", include: Optional[str] = None) -> Dict[str, Any]:
    """Busca un texto o expresión regular dentro de los archivos de una carpeta. Devuelve 'archivo:línea: texto'.

    Args:
        pattern: Texto o expresión regular a buscar.
        path: Carpeta donde buscar: ruta o nombre aproximado.
        include: Filtro de nombre de archivo, por ejemplo '*.py'.
    """
    full_path = resolve(locate(path))
    results: List[str] = []
    try:
        regex = re.compile(pattern)
    except re.error:
        regex = re.compile(re.escape(pattern))  # el modelo a veces manda texto con '(' o '?' sin escapar

    for file_path in walk_files(full_path):
        if include and not fnmatch.fnmatch(file_path.name, include):
            continue
        if is_sensitive(file_path):
            continue
        try:
            if file_path.stat().st_size > GREP_MAX_FILE_BYTES or _parece_binario(file_path):
                continue
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if regex.search(line):
                        rel = file_path.relative_to(full_path)
                        results.append(f"{rel}:{i}: {line.rstrip()[:300]}")
                        if len(results) >= GREP_MAX_RESULTS:
                            return {**counted(results, "coincidencias"),
                                    "aviso": f"Se alcanzó el máximo de {GREP_MAX_RESULTS}; puede haber más."}
        except OSError:
            continue
    return counted(results, "coincidencias")


# ------------------------------------------------------------ escritura
@tool(confirm=_confirm_write)
def write_file(path: str, content: str) -> str:
    """Crea o sobrescribe un archivo de texto con el contenido indicado. Crea las carpetas que falten.

    Args:
        path: Ruta del archivo a escribir.
        content: Texto completo que tendrá el archivo.
    """
    full_path = ensure_writable(path)
    full_path.parent.mkdir(parents=True, exist_ok=True)
    with open(full_path, "w", encoding="utf-8") as f:
        f.write(content)
    return f"Written {len(content)} characters to {full_path}"


@tool(confirm=_confirm_delete)
def delete_file(path: str) -> str:
    """Manda un archivo o carpeta a la Papelera de reciclaje.

    Args:
        path: Ruta del archivo o carpeta a borrar.
    """
    full_path = ensure_writable(path)
    if not full_path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    destino = move_to_trash(full_path)
    return f"Moved {full_path} to {destino}"


@tool(confirm=_confirm_copy)
def copy_file(src: str, dst: str) -> str:
    """Copia un archivo o carpeta a otra ruta.

    Args:
        src: Ruta de origen.
        dst: Ruta de destino.
    """
    src_path = ensure_readable(src)
    dst_path = ensure_writable(dst)
    if not src_path.exists():
        raise FileNotFoundError(f"Source not found: {src}")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if src_path.is_dir():
        shutil.copytree(src_path, dst_path, dirs_exist_ok=True)
    else:
        shutil.copy2(src_path, dst_path)
    return f"Copied {src_path} to {dst_path}"


@tool(confirm=_confirm_move)
def move_file(src: str, dst: str) -> str:
    """Mueve o renombra un archivo o carpeta.

    Args:
        src: Ruta actual.
        dst: Ruta nueva.
    """
    src_path = ensure_writable(src)
    dst_path = ensure_writable(dst)
    if not src_path.exists():
        raise FileNotFoundError(f"Source not found: {src}")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src_path), str(dst_path))
    return f"Moved {src_path} to {dst_path}"
