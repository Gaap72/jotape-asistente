"""
Índice de tus archivos (core/file_index.py): JotaPe sabe qué tienes sin recorrer las carpetas cada vez.

- Guarda en data/indice.db (SQLite, solo en esta PC) el nombre, carpeta, tamaño y fecha de cada archivo
  de las carpetas permitidas (sin node_modules, venv, compilados ni carpetas ocultas), y el TEXTO de los
  documentos (PDF, Word) y archivos de texto/código, con búsqueda de texto completo (FTS5).
- Se actualiza en segundo plano cada pocos minutos y solo relee lo que cambió (por fecha de modificación).
- Buscar por nombre o por contenido tarda milisegundos (antes: recorrer ~3400 archivos en cada búsqueda y
  solo dentro de una carpeta).
- Los archivos con secretos (.env, claves…) nunca entran (core.security.is_sensitive).
"""

import fnmatch
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)

DB_FILE: Path = Path(__file__).resolve().parent.parent / "data" / "indice.db"
UPDATE_SECONDS: float = 300.0  # cada cuánto se revisa si cambió algo (en segundo plano)
MAX_TEXT_BYTES: int = 2 * 1024 * 1024  # archivos de texto más grandes no se leen (registros, volcados…)
MAX_TEXT_CHARS: int = 200_000  # lo que se guarda de cada archivo para buscar dentro
DOC_SUFFIXES = frozenset({".pdf", ".docx"})
TEXT_SUFFIXES = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".csv", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".html",
    ".htm", ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".py", ".pyw", ".cs",
    ".java", ".kt", ".php", ".sql", ".dart", ".lua", ".luau", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".rb",
    ".ps1", ".bat", ".cmd", ".sh", ".gd", ".swift", ".tex",
})
KINDS: Dict[str, frozenset] = {
    "documentos": frozenset({".pdf", ".docx", ".doc", ".odt", ".rtf", ".pptx", ".xlsx", ".txt", ".md"}),
    "codigo": frozenset(TEXT_SUFFIXES - {".txt", ".md", ".markdown", ".rst", ".csv"}),
    "imagenes": frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".heic"}),
    "videos": frozenset({".mp4", ".mkv", ".avi", ".mov", ".webm"}),
    "audio": frozenset({".mp3", ".wav", ".ogg", ".flac", ".m4a"}),
    "presentaciones": frozenset({".pptx", ".ppt", ".odp"}),
    "hojas": frozenset({".xlsx", ".xls", ".csv", ".ods"}),
    "comprimidos": frozenset({".zip", ".rar", ".7z", ".tar", ".gz"}),
}
KIND_ALIASES = {"documento": "documentos", "docs": "documentos", "código": "codigo", "code": "codigo",
                "imagen": "imagenes", "imágenes": "imagenes", "fotos": "imagenes", "foto": "imagenes",
                "video": "videos", "vídeos": "videos", "musica": "audio", "música": "audio",
                "excel": "hojas", "powerpoint": "presentaciones", "zip": "comprimidos"}
STOPWORDS = frozenset(
    "de del la las el los lo un una unos unas y o en mi mis tu tus su sus que con por para al a se es esta este "
    "donde dónde esta está archivo archivos documento documentos carpeta busca buscar encuentra encuentrame "
    "encuéntrame hay tengo".split())

_write_lock = threading.Lock()
_thread: Optional[threading.Thread] = None
_stop = threading.Event()
_wake = threading.Event()


def _plano(texto: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")
    return t


def _connect() -> sqlite3.Connection:
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_FILE), timeout=15)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=15000")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS archivos(
            ruta TEXT PRIMARY KEY, nombre TEXT, nombre_n TEXT, ext TEXT, carpeta TEXT,
            tam INTEGER, mtime REAL, con_texto INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS ix_archivos_nombre ON archivos(nombre_n);
        CREATE VIRTUAL TABLE IF NOT EXISTS textos USING fts5(
            nombre, carpeta, texto, tokenize='unicode61 remove_diacritics 2');
        CREATE TABLE IF NOT EXISTS meta(clave TEXT PRIMARY KEY, valor TEXT);
    """)
    return con


def _roots() -> List[Path]:
    from core.security import allowed_dirs

    return [r for r in allowed_dirs() if r.exists()]


def _roots_key() -> str:
    return ";".join(sorted(str(r).lower() for r in _roots()))


def _meta(con: sqlite3.Connection, clave: str) -> Optional[str]:
    fila = con.execute("SELECT valor FROM meta WHERE clave=?", (clave,)).fetchone()
    return fila[0] if fila else None


def _read_text(ruta: Path, ext: str, tam: int) -> str:
    """Texto para buscar dentro; vacío si no se puede o no merece la pena."""
    try:
        if ext in DOC_SUFFIXES:
            from core import documents

            return documents.extract_text(ruta)[:MAX_TEXT_CHARS]
        if ext in TEXT_SUFFIXES and tam <= MAX_TEXT_BYTES:
            with open(ruta, "rb") as f:
                datos = f.read(MAX_TEXT_CHARS * 2)
            if b"\0" in datos[:4096]:
                return ""
            return datos.decode("utf-8", errors="replace")[:MAX_TEXT_CHARS]
    except Exception as exc:  # PDF dañado o protegido, archivo bloqueado…: queda solo su nombre
        logger.debug("Sin texto para %s: %s", ruta, exc)
    return ""


def _relative_folder(ruta: Path, raices: List[Path]) -> str:
    for r in raices:
        try:
            return str(ruta.parent.relative_to(r.parent))
        except ValueError:
            continue
    return str(ruta.parent)


def _upsert(con: sqlite3.Connection, ruta: Path, st: os.stat_result, raices: List[Path], con_texto: bool) -> None:
    ext = ruta.suffix.lower()
    carpeta = _relative_folder(ruta, raices)
    con.execute(
        "INSERT INTO archivos(ruta, nombre, nombre_n, ext, carpeta, tam, mtime, con_texto) VALUES(?,?,?,?,?,?,?,0) "
        "ON CONFLICT(ruta) DO UPDATE SET nombre=excluded.nombre, nombre_n=excluded.nombre_n, ext=excluded.ext, "
        "carpeta=excluded.carpeta, tam=excluded.tam, mtime=excluded.mtime, con_texto=0",
        (str(ruta), ruta.name, _plano(ruta.name), ext, carpeta, st.st_size, st.st_mtime))
    rowid = con.execute("SELECT rowid FROM archivos WHERE ruta=?", (str(ruta),)).fetchone()[0]
    texto = _read_text(ruta, ext, st.st_size) if con_texto else ""
    con.execute("DELETE FROM textos WHERE rowid=?", (rowid,))
    # El nombre se parte en palabras («Documentacion_UTM.docx» -> «Documentacion UTM docx») para encontrarlo.
    nombre_palabras = re.sub(r"([a-z])([A-Z])", r"\1 \2", ruta.stem).replace("_", " ").replace("-", " ")
    con.execute("INSERT INTO textos(rowid, nombre, carpeta, texto) VALUES(?,?,?,?)",
                (rowid, f"{nombre_palabras} {ext.lstrip('.')}", carpeta.replace("\\", " ").replace("_", " "), texto))
    if texto:
        con.execute("UPDATE archivos SET con_texto=1 WHERE rowid=?", (rowid,))


def _delete(con: sqlite3.Connection, rutas: Iterable[str]) -> int:
    n = 0
    for ruta in rutas:
        fila = con.execute("SELECT rowid FROM archivos WHERE ruta=?", (ruta,)).fetchone()
        if fila:
            con.execute("DELETE FROM textos WHERE rowid=?", (fila[0],))
            con.execute("DELETE FROM archivos WHERE rowid=?", (fila[0],))
            n += 1
    return n


# Carpetas de JotaPe que no se indexan: tus chats, la memoria, este mismo índice, los modelos y los registros.
_PROJECT_DIR = Path(__file__).resolve().parent.parent
PRIVATE_SKIP = frozenset(str(_PROJECT_DIR / d).lower() for d in ("data", "models", "logs", "venv"))
# Y sus tests: están llenos de frases de ejemplo («ética», «Milo J», «árboles») que ensuciaban tus búsquedas.
OWN_SKIP = PRIVATE_SKIP | {str(_PROJECT_DIR / "tests").lower()}


def scan(raiz: Path):
    """(ruta, os.stat_result) de cada archivo bajo `raiz`, con las mismas carpetas saltadas que walk_files.

    Usa os.scandir: en Windows la fecha y el tamaño vienen con el listado de la carpeta (medido: stat() por
    archivo costaba 2,5 s de 5,9 en ~3400 archivos)."""
    from tools.filesystem import SEARCH_SKIP_DIRS

    pendientes = [str(raiz)]
    while pendientes:
        carpeta = pendientes.pop()
        try:
            with os.scandir(carpeta) as it:
                entradas = list(it)
        except OSError:
            continue
        for e in entradas:
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name not in SEARCH_SKIP_DIRS and not e.name.startswith(".") and e.path.lower() not in OWN_SKIP:
                        pendientes.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    yield Path(e.path), e.stat(follow_symlinks=False)
            except OSError:
                continue


def _wants_text(ruta: Path) -> bool:
    ext = ruta.suffix.lower()
    return ext in DOC_SUFFIXES or ext in TEXT_SUFFIXES


def update() -> Dict[str, Any]:
    """Revisa las carpetas y actualiza lo que cambió. Devuelve cuántos archivos nuevos, cambiados y borrados."""
    from core.security import is_sensitive

    inicio = time.perf_counter()
    raices = _roots()
    with _write_lock:
        con = _connect()
        try:
            if _meta(con, "carpetas") not in (None, _roots_key()):  # cambiaron las carpetas permitidas
                con.execute("DELETE FROM archivos")
                con.execute("DELETE FROM textos")
            conocidos = dict(con.execute("SELECT ruta, mtime FROM archivos"))
            vistos = set()
            cambiados: List[tuple] = []
            for raiz in raices:
                for ruta, st in scan(raiz):
                    if is_sensitive(ruta):
                        continue
                    clave = str(ruta)
                    vistos.add(clave)
                    if conocidos.get(clave) != st.st_mtime:
                        cambiados.append((ruta, st))
            nuevos = sum(1 for r, _ in cambiados if str(r) not in conocidos)
            borrados = _delete(con, set(conocidos) - vistos)
            # Primero los nombres de todo (rápido) y después el texto de lo que lo tiene (PDF: más lento).
            for ruta, st in cambiados:
                _upsert(con, ruta, st, raices, con_texto=False)
            con.commit()
            for i, (ruta, st) in enumerate((c for c in cambiados if _wants_text(c[0])), 1):
                if _stop.is_set():
                    break
                _upsert(con, ruta, st, raices, con_texto=True)
                if i % 50 == 0:
                    con.commit()
            con.execute("INSERT OR REPLACE INTO meta VALUES('carpetas', ?)", (_roots_key(),))
            con.execute("INSERT OR REPLACE INTO meta VALUES('actualizado', ?)", (str(time.time()),))
            con.commit()
        finally:
            con.close()
    datos = {"nuevos": nuevos, "cambiados": len(cambiados) - nuevos, "borrados": borrados, "total": len(vistos),
             "segundos": round(time.perf_counter() - inicio, 2)}
    if cambiados or borrados:
        logger.info("Índice de archivos actualizado: %s", datos)
    return datos


def touch(ruta: Any) -> None:
    """Tras escribir, mover o borrar un archivo: se refleja en el índice al momento (sin esperar a la revisión)."""
    if not settings.file_index or not DB_FILE.exists():
        return
    from core.security import is_sensitive

    try:
        ruta = Path(ruta)
        raices = _roots()
        if not any(ruta == r or r in ruta.parents for r in raices):
            return
        if any(str(ruta).lower().startswith(o) for o in PRIVATE_SKIP):
            return
        if ruta.is_dir():  # una carpeta copiada: que la revise el hilo de fondo ya
            _wake.set()
            return
        with _write_lock:
            con = _connect()
            try:
                if ruta.is_file() and not is_sensitive(ruta):
                    _upsert(con, ruta, ruta.stat(), raices, con_texto=_wants_text(ruta))
                else:  # borrado o movido (o una carpeta: todo lo de dentro)
                    prefijo = str(ruta) + os.sep
                    filas = [f[0] for f in con.execute("SELECT ruta FROM archivos WHERE ruta=? OR substr(ruta, 1, ?)=?",
                                                       (str(ruta), len(prefijo), prefijo))]
                    _delete(con, filas)
                con.commit()
            finally:
                con.close()
    except Exception as exc:  # el índice nunca debe romper una herramienta
        logger.debug("No se pudo actualizar el índice para %s: %s", ruta, exc)


def ready() -> bool:
    """¿Hay un índice completo de las carpetas actuales?"""
    if not settings.file_index or not DB_FILE.exists():
        return False
    try:
        con = _connect()
        try:
            return _meta(con, "actualizado") is not None and _meta(con, "carpetas") == _roots_key()
        finally:
            con.close()
    except sqlite3.Error:
        return False


def updated_at() -> Optional[float]:
    if not DB_FILE.exists():
        return None
    con = _connect()
    try:
        valor = _meta(con, "actualizado")
        return float(valor) if valor else None
    finally:
        con.close()


# --------------------------------------------------------------------- consultas
def _fts_query(texto: str, cualquiera: bool = False) -> str:
    palabras = [p for p in re.findall(r"[\w]+", _plano(texto)) if p not in STOPWORDS and len(p) > 1]
    if not palabras:
        palabras = [p for p in re.findall(r"[\w]+", _plano(texto)) if len(p) > 1]
    return (" OR " if cualquiera else " ").join(f'"{p}"*' for p in palabras[:8])


def _kind_suffixes(tipo: str) -> Optional[frozenset]:
    t = _plano(tipo.strip().lower()).lstrip(".")
    if not t:
        return None
    t = KIND_ALIASES.get(t, t)
    if t in KINDS:
        return KINDS[t]
    return frozenset({"." + t})


def search(texto: str, carpeta: Optional[Path] = None, tipo: str = "", limite: int = 20,
           solo_contenido: bool = False, extensiones: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """Archivos cuyo nombre, carpeta o contenido tiene esas palabras, los mejores primero.

    Cada resultado: {ruta, nombre, en_nombre (bool), fragmento (texto alrededor, si es por contenido)}."""
    consulta = _fts_query(texto)
    if not consulta:
        return []
    sufijos = frozenset(extensiones) if extensiones else _kind_suffixes(tipo)
    con = _connect()
    try:
        resultados: List[Dict[str, Any]] = []
        for cualquiera in (False, True):
            q = _fts_query(texto, cualquiera)
            if solo_contenido:
                q = f"texto : ({q})"
            sql = ("SELECT a.ruta, a.nombre, a.ext, snippet(textos, 2, '«', '»', '…', 14), "
                   "highlight(textos, 0, '[', ']'), bm25(textos, 12.0, 3.0, 1.0) AS r "
                   "FROM textos JOIN archivos a ON a.rowid = textos.rowid WHERE textos MATCH ?")
            params: List[Any] = [q]
            if carpeta is not None:
                prefijo = str(carpeta).rstrip("\\/").lower() + os.sep
                sql += " AND substr(lower(a.ruta), 1, ?) = ?"
                params += [len(prefijo), prefijo]
            if sufijos is not None:
                sql += f" AND a.ext IN ({','.join('?' * len(sufijos))})"
                params += sorted(sufijos)
            sql += " ORDER BY r LIMIT ?"
            params.append(max(limite * 4, 40))
            try:
                filas = con.execute(sql, params).fetchall()
            except sqlite3.OperationalError as exc:
                logger.info("Búsqueda no válida %r: %s", q, exc)
                filas = []
            for ruta, nombre, ext, fragmento, nombre_marcado, _ in filas:
                if not os.path.exists(ruta):  # se borró desde la última revisión
                    continue
                en_nombre = "[" in (nombre_marcado or "")
                resultados.append({"ruta": ruta, "nombre": nombre, "en_nombre": en_nombre,
                                   "fragmento": "" if en_nombre and "«" not in fragmento else " ".join(fragmento.split())})
                if len(resultados) >= limite:
                    break
            if resultados or len(consulta.split()) < 2:
                break
        return resultados
    finally:
        con.close()


def text_of(ruta: str) -> str:
    """El texto guardado de un archivo (sin volver a abrir el PDF)."""
    con = _connect()
    try:
        fila = con.execute("SELECT t.texto FROM textos t JOIN archivos a ON a.rowid = t.rowid WHERE a.ruta=?",
                           (ruta,)).fetchone()
        return fila[0] if fila else ""
    finally:
        con.close()


def find_by_name(nombre: str) -> List[Path]:
    """Archivos con ese nombre exacto, o el mismo nombre con otra extensión. Los más recientes primero."""
    buscado = Path(nombre)
    n, stem = _plano(buscado.name), _plano(buscado.stem)
    con = _connect()
    try:
        filas = con.execute("SELECT ruta FROM archivos WHERE nombre_n=? ORDER BY mtime DESC", (n,)).fetchall()
        if not filas and stem:
            filas = con.execute("SELECT ruta FROM archivos WHERE nombre_n=? OR nombre_n LIKE ? ESCAPE '\\' "
                                "ORDER BY mtime DESC", (stem, stem.replace("_", "\\_").replace("%", "\\%") + ".%")).fetchall()
    finally:
        con.close()
    return [Path(f[0]) for f in filas if os.path.exists(f[0])]


def glob(patron: str, raiz: Path) -> List[Path]:
    """Como glob_files, pero desde el índice."""
    patron = patron.replace("\\", "/").replace("**/", "")
    con_ruta = "/" in patron
    prefijo = str(raiz).rstrip("\\/") + os.sep
    con = _connect()
    try:
        filas = con.execute("SELECT ruta FROM archivos WHERE substr(lower(ruta), 1, ?) = ?",
                            (len(prefijo), prefijo.lower())).fetchall()
    finally:
        con.close()
    salida = []
    for (ruta,) in filas:
        rel = Path(ruta).relative_to(raiz).as_posix() if ruta.lower().startswith(prefijo.lower()) else ruta
        nombre = rel.rsplit("/", 1)[-1]
        if fnmatch.fnmatch(rel if con_ruta else nombre, patron) or (con_ruta and fnmatch.fnmatch(rel, "*/" + patron)):
            salida.append(Path(ruta))
    return salida


def covers(carpeta: Path) -> bool:
    """¿Esa carpeta está dentro de lo indexado (y el índice está listo)?"""
    if not ready():
        return False
    try:
        carpeta = Path(carpeta).resolve()
    except OSError:
        return False
    from tools.filesystem import SEARCH_SKIP_DIRS

    if any(p in SEARCH_SKIP_DIRS or p.startswith(".") for p in carpeta.parts[1:]):
        return False  # dentro de node_modules, venv… (no se indexa): hay que recorrerla
    return any(carpeta == r or r in carpeta.parents for r in _roots())


def stats() -> Dict[str, Any]:
    if not DB_FILE.exists():
        return {"listo": False, "archivos": 0}
    con = _connect()
    try:
        total = con.execute("SELECT count(*) FROM archivos").fetchone()[0]
        con_texto = con.execute("SELECT count(*) FROM archivos WHERE con_texto=1").fetchone()[0]
        documentos = con.execute("SELECT count(*) FROM archivos WHERE ext IN ('.pdf', '.docx')").fetchone()[0]
        por_ext = con.execute("SELECT ext, count(*) c FROM archivos GROUP BY ext ORDER BY c DESC LIMIT 8").fetchall()
        actualizado = _meta(con, "actualizado")
    finally:
        con.close()
    return {"listo": ready(), "archivos": total, "con_texto": con_texto, "documentos": documentos,
            "por_tipo": {(e or "(sin extensión)"): c for e, c in por_ext},
            "actualizado": float(actualizado) if actualizado else None,
            "carpetas": [str(r) for r in _roots()]}


# ------------------------------------------------------------- segundo plano
def _loop() -> None:
    while not _stop.is_set():
        try:
            update()
        except Exception as exc:
            logger.warning("No se pudo actualizar el índice de archivos: %s", exc)
        _wake.wait(UPDATE_SECONDS)
        _wake.clear()


def ensure_started() -> None:
    """Arranca (una vez por proceso) la revisión periódica en segundo plano."""
    global _thread
    if not settings.file_index or (_thread is not None and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="indice-archivos", daemon=True)
    _thread.start()


def refresh_now() -> None:
    """Pide una revisión ya (si el hilo está en marcha); si no, la hace aquí."""
    if _thread is not None and _thread.is_alive():
        _wake.set()
    else:
        update()


def stop() -> None:
    _stop.set()
    _wake.set()
