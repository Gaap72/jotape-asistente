"""
Herramientas de sistema de archivos.
Lectura libre salvo secretos; escritura solo en carpetas permitidas; las acciones
que borran o sobrescriben piden confirmación (ver core/security.py).
"""

import fnmatch
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.security import ensure_readable, ensure_writable, is_sensitive, move_to_trash, resolve
from tools.registry import tool

logger = logging.getLogger(__name__)

GREP_MAX_RESULTS: int = 500
SKIP_DIRS = frozenset({".git", "node_modules", "venv", ".venv", "__pycache__"})
# Al buscar (glob/grep) tampoco se entra en carpetas de compilados y dependencias: recorrerlas
# costaba 12 s en ~/Programacion y nunca tienen lo que se busca.
SEARCH_SKIP_DIRS = SKIP_DIRS | frozenset({
    "env", "site-packages", "dist", "build", "obj", "bin", ".next", ".nuxt", ".gradle", ".idea", ".vs",
    "target", "Library", "Temp", "Logs", ".mypy_cache", ".pytest_cache", ".tox", "coverage", "packages",
})
GREP_MAX_FILE_BYTES: int = 2 * 1024 * 1024  # archivos más grandes (modelos, bases de datos) no se leen
DOCS_MAX_FILES: int = 200
DOCS_MAX_LISTED: int = 12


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
    # Último intento: el archivo por su nombre (aunque el modelo se inventara la extensión o la carpeta).
    if original.name:
        encontrado = find_file(original.name)
        if encontrado is not None:
            return str(encontrado)
    return str(ruta)


def find_file(nombre: str, max_archivos: int = 60000) -> Optional[Path]:
    """Un archivo por su nombre dentro de las carpetas permitidas: igual, o con el mismo nombre y otra extensión
    («Documentacion_UTM.md» encuentra «Documentacion_UTM.docx»). Prefiere documentos y el más reciente."""
    from core import file_index
    from core.security import allowed_dirs

    if file_index.ready():  # índice: milisegundos en vez de recorrer todas las carpetas
        candidatos_indice = file_index.find_by_name(nombre)
        if candidatos_indice:
            prioridad = {".docx": 0, ".pdf": 1, ".md": 2, ".txt": 3}
            exactos = [c for c in candidatos_indice if c.name.lower() == Path(nombre).name.lower()]
            return min(exactos or candidatos_indice, key=lambda p: prioridad.get(p.suffix.lower(), 9))
    buscado = Path(nombre)
    exacto, por_nombre = [], []
    vistos = 0
    for base in allowed_dirs():
        for ruta in walk_files(base):
            vistos += 1
            if vistos > max_archivos:
                break
            if ruta.name.lower() == buscado.name.lower():
                exacto.append(ruta)
            elif ruta.stem.lower() == buscado.stem.lower() and buscado.stem:
                por_nombre.append(ruta)
    candidatos = exacto or por_nombre
    if not candidatos:
        return None
    prioridad = {".docx": 0, ".pdf": 1, ".md": 2, ".txt": 3}
    return min(candidatos, key=lambda p: (prioridad.get(p.suffix.lower(), 9), -p.stat().st_mtime))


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
def read_file(path: str, offset: int = 0, limit: Optional[int] = None, buscar: str = "") -> str:
    """Lee un archivo de texto, PDF o Word (.docx) con números de línea. Si es largo, da el principio y un índice; con 'buscar' devuelve solo los trozos donde aparece esa palabra (más rápido).

    Args:
        path: Ruta del archivo (absoluta, relativa o con el nombre aproximado de su carpeta).
        offset: Número de líneas a saltar desde el inicio.
        limit: Máximo de líneas a devolver; vacío para lo que quepa.
        buscar: Palabra o frase a buscar dentro del archivo; vacío para leer desde el principio.
    """
    from core import documents

    full_path = ensure_readable(locate(path))
    if not full_path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    if not full_path.is_file():
        raise ValueError(f"Not a file: {path}")
    if full_path.suffix.lower() not in documents.DOC_SUFFIXES and _parece_binario(full_path):
        raise ValueError(f"'{full_path.name}' es un archivo binario, no de texto.")

    datos = documents.excerpt(documents.extract_text(full_path), buscar.strip(), max(0, int(offset)),
                              int(limit) if limit else None)
    if buscar.strip():
        return f"[{datos['coincidencias']} coincidencias de «{buscar}» en {datos['lineas_totales']} líneas]\n\n" + \
            "\n...\n".join(datos["trozos"])
    texto = str(datos["contenido"])
    if "aviso" in datos:
        texto += f"\n\n[{datos['aviso']}]"
        if datos.get("indice"):
            texto += "\n[Índice: " + " | ".join(datos["indice"]) + "]"
    return texto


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


@tool(timeout=180)
def buscar_en_documentos(texto: str, carpeta: str = "") -> Dict[str, Any]:
    """Busca una palabra o frase dentro de los PDF y Word (.docx) de una carpeta y sus subcarpetas (p. ej. tus apuntes o entregables de la escuela).

    Args:
        texto: Palabra o frase a buscar.
        carpeta: Carpeta donde buscar (ruta o nombre aproximado); vacío = en todas tus carpetas.
    """
    from core import documents, file_index

    base = resolve(locate(carpeta)) if carpeta.strip() else None
    if (base is None and file_index.ready()) or (base is not None and file_index.covers(base)):
        return _buscar_documentos_indice(texto, base)
    base = base or Path.home() / "Documents"
    resultados: List[str] = []
    revisados = 0
    for ruta in walk_files(base):
        if ruta.suffix.lower() not in documents.DOC_SUFFIXES or is_sensitive(ruta):
            continue
        revisados += 1
        if revisados > DOCS_MAX_FILES:
            break
        try:
            trozos = documents.find_sections(documents.extract_text(ruta), texto, contexto=0, maximo=20)
        except Exception as exc:  # PDF dañado o protegido: se salta
            logger.info("No se pudo leer %s: %s", ruta, exc)
            continue
        if trozos:
            # Una línea por documento (medido: con trozos largos el modelo tardaba ~45 s en contestar).
            primera = " ".join(trozos[0].split(": ", 1)[-1].split())[:160]
            veces = f"{len(trozos)}{'+' if len(trozos) == 20 else ''}"
            resultados.append(f"{ruta.relative_to(base)} ({veces} veces): «{primera}»")
    resultados.sort(key=lambda r: -int(re.search(r"\((\d+)", r).group(1)))
    datos = counted(resultados[:DOCS_MAX_LISTED], "coincidencias")
    if len(resultados) > DOCS_MAX_LISTED:
        datos["aviso_lista"] = f"Hay {len(resultados)} documentos con coincidencias; se muestran los {DOCS_MAX_LISTED} con más."
    datos["siguiente_paso"] = "Para ver qué dice uno en detalle, usa read_file con su ruta y 'buscar'."
    datos["documentos_revisados"] = min(revisados, DOCS_MAX_FILES)
    if revisados > DOCS_MAX_FILES:
        datos["aviso"] = f"Había más de {DOCS_MAX_FILES} documentos; busca en una carpeta más concreta."
    return datos


def _ruta_corta(ruta: str, base: Optional[Path]) -> str:
    """«~/Programacion/…» en vez de la ruta completa: más corta para el modelo y read_file la entiende."""
    try:
        return "~/" + Path(ruta).relative_to(Path.home()).as_posix()
    except ValueError:
        return ruta


def _buscar_documentos_indice(texto: str, base: Optional[Path]) -> Dict[str, Any]:
    """buscar_en_documentos desde el índice: sin abrir ningún PDF (el texto ya está guardado)."""
    from core import documents, file_index

    candidatos = file_index.search(texto, carpeta=base, limite=DOCS_MAX_FILES, solo_contenido=True,
                                   extensiones=documents.DOC_SUFFIXES)
    exactos: List[tuple] = []
    parecidos: List[str] = []
    for c in candidatos:
        trozos = documents.find_sections(file_index.text_of(c["ruta"]), texto, contexto=0, maximo=20)
        if trozos:
            primera = " ".join(trozos[0].split(": ", 1)[-1].split())[:160]
            veces = f"{len(trozos)}{'+' if len(trozos) == 20 else ''}"
            exactos.append((len(trozos), f"{_ruta_corta(c['ruta'], base)} ({veces} veces): «{primera}»"))
        elif c["fragmento"]:
            parecidos.append(f"{_ruta_corta(c['ruta'], base)} (tiene las palabras, no la frase junta): {c['fragmento'][:160]}")
    exactos.sort(key=lambda e: -e[0])
    lineas = [l for _, l in exactos] or parecidos
    datos = counted(lineas[:DOCS_MAX_LISTED], "coincidencias")
    if len(lineas) > DOCS_MAX_LISTED:
        datos["aviso_lista"] = f"Hay {len(lineas)} documentos con coincidencias; se muestran los {DOCS_MAX_LISTED} mejores."
    datos["donde"] = str(base) if base else "todas tus carpetas"
    datos["siguiente_paso"] = "Para ver qué dice uno en detalle, usa read_file con su ruta y 'buscar'."
    return datos


@tool
def buscar_en_mi_pc(texto: str, tipo: str = "") -> Dict[str, Any]:
    """Busca al instante en TODO lo que tienes (Programacion, Documentos, Descargas, Escritorio): archivos por su nombre o por lo que dicen dentro (documentos, PDF, Word, código, notas). Úsala para «dónde está…», «encuentra mi…», «en qué archivo puse…»; para ver lo que hay en una carpeta usa list_files.

    Args:
        texto: Palabras del nombre del archivo o de algo que diga dentro.
        tipo: Opcional: 'documentos', 'codigo', 'imagenes', 'videos', 'audio', 'presentaciones', 'hojas' o una extensión como 'pdf'.
    """
    from core import file_index

    if not file_index.ready():
        encontrado = find_file(texto.strip()) if "." in texto else None
        aviso = "El índice de tus archivos aún se está creando (la primera vez tarda 1-2 minutos)."
        if encontrado is not None:
            return {"total": 1, "resultados": [str(encontrado)], "aviso": aviso}
        return {"total": 0, "resultados": [], "aviso": aviso + " Mientras, usa glob_files o grep_files en una carpeta."}
    resultados = file_index.search(texto, tipo=tipo, limite=DOCS_MAX_LISTED)
    lineas = []
    for r in resultados:
        ruta = _ruta_corta(r["ruta"], None)
        if r["en_nombre"] and not r["fragmento"]:
            lineas.append(f"{ruta}")
        else:
            lineas.append(f"{ruta}: {r['fragmento'][:180]}" if r["fragmento"] else ruta)
    datos = counted(lineas, "resultados")
    datos["siguiente_paso"] = ("Para leer uno usa read_file con su ruta (y 'buscar' para ir al trozo); para abrirlo "
                               "en su programa, abrir_en_aplicacion.") if lineas else \
        "No hay nada con esas palabras. Prueba con otras o con parte del nombre."
    return datos


@tool
def glob_files(pattern: str, root: str = ".") -> Dict[str, Any]:
    """Busca archivos por patrón de nombre (p. ej. '*.py') dentro de una carpeta y sus subcarpetas.

    Args:
        pattern: Patrón glob, por ejemplo '*.py', 'test_*.txt' o 'src/*.cs'.
        root: Carpeta donde buscar: ruta o nombre aproximado.
    """
    from core import file_index

    full_root = resolve(locate(root))
    if file_index.covers(full_root):
        encontrados = file_index.glob(pattern, full_root)
        if encontrados:
            return counted(sorted(str(r.relative_to(full_root)) for r in encontrados), "archivos")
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
def _indexar(ruta: Path) -> None:
    """Lo que JotaPe escribe, mueve o borra se refleja en el índice al momento."""
    from core import file_index

    file_index.touch(ruta)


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
    _indexar(full_path)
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
    _indexar(full_path)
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
    _indexar(dst_path)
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
    _indexar(src_path)
    _indexar(dst_path)
    return f"Moved {src_path} to {dst_path}"
