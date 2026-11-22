"""
Documentos (core/documents.py): texto de PDF y Word (.docx), y lectura rápida de archivos largos.

- extract_text: el texto de un .pdf (página a página) o .docx (párrafos y tablas); el resto se
  lee como texto. Se guarda en memoria por (ruta, fecha de modificación): la 2.ª vez es instantánea.
- excerpt: en vez de mandar al modelo 8000 caracteres (medido: 6,6 s antes de empezar a
  responder), manda el principio y, si se busca algo, solo los trozos donde aparece.
"""

import logging
import re
import threading
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DOC_SUFFIXES = (".pdf", ".docx")
MAX_DOC_BYTES: int = 50 * 1024 * 1024
MAX_PDF_PAGES: int = 300
READ_CHARS: int = 4000  # lo que se lee de golpe si no se pide otra cosa
CONTEXT_LINES: int = 3
MAX_MATCHES: int = 12

_cache: Dict[Tuple[str, float], str] = {}
_cache_lock = threading.Lock()


def _pdf(ruta: Path) -> str:
    from pypdf import PdfReader

    lector = PdfReader(str(ruta))
    if lector.is_encrypted:
        try:
            lector.decrypt("")
        except Exception:
            raise ValueError("El PDF está protegido con contraseña.")
    partes = []
    for i, pagina in enumerate(lector.pages[:MAX_PDF_PAGES], 1):
        texto = (pagina.extract_text() or "").strip()
        if texto:
            partes.append(f"--- página {i} ---\n{texto}")
    if len(lector.pages) > MAX_PDF_PAGES:
        partes.append(f"(… {len(lector.pages) - MAX_PDF_PAGES} páginas más sin leer)")
    if not partes:
        return "(El PDF no tiene texto seleccionable: parece escaneado. Se puede abrir y usar leer_pantalla.)"
    return "\n\n".join(partes)


def _docx(ruta: Path) -> str:
    try:
        import docx  # python-docx
    except ImportError:
        docx = None
    if docx is not None:
        doc = docx.Document(str(ruta))
        partes: List[str] = []
        for p in doc.paragraphs:
            texto = p.text.strip()
            if not texto:
                continue
            estilo = (p.style.name or "").lower() if p.style is not None else ""
            partes.append(f"## {texto}" if estilo.startswith(("heading", "título", "titulo")) else texto)
        for t, tabla in enumerate(doc.tables, 1):
            partes.append(f"--- tabla {t} ---")
            for fila in tabla.rows:
                partes.append(" | ".join(c.text.strip() for c in fila.cells))
        return "\n".join(partes)
    # Sin python-docx: el texto directamente del XML del documento.
    with zipfile.ZipFile(ruta) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml).strip()


def extract_text(ruta: Path) -> str:
    """Texto del archivo (PDF, Word o texto plano), con caché."""
    ruta = Path(ruta)
    info = ruta.stat()
    clave = (str(ruta), info.st_mtime)
    with _cache_lock:
        if clave in _cache:
            return _cache[clave]
    sufijo = ruta.suffix.lower()
    if sufijo in DOC_SUFFIXES and info.st_size > MAX_DOC_BYTES:
        raise ValueError(f"El documento pesa {info.st_size // 2**20} MB; el máximo es {MAX_DOC_BYTES // 2**20} MB.")
    if sufijo == ".pdf":
        texto = _pdf(ruta)
    elif sufijo == ".docx":
        texto = _docx(ruta)
    else:
        texto = ruta.read_text(encoding="utf-8", errors="replace")
    with _cache_lock:
        if len(_cache) > 64:
            _cache.clear()
        _cache[clave] = texto
    return texto


def find_sections(texto: str, buscar: str, contexto: int = CONTEXT_LINES, maximo: int = MAX_MATCHES) -> List[str]:
    """Trozos (con número de línea) donde aparece `buscar` (sin distinguir mayúsculas ni acentos)."""
    from core.voice import normalize

    lineas = texto.splitlines()
    clave = normalize(buscar)
    if not clave:
        return []
    aciertos = [i for i, l in enumerate(lineas) if clave in normalize(l)]
    trozos, hasta = [], -1
    for i in aciertos:
        if i <= hasta:
            continue
        ini, fin = max(0, i - contexto), min(len(lineas), i + contexto + 1)
        trozos.append("\n".join(f"{n + 1}: {lineas[n]}" for n in range(ini, fin)))
        hasta = fin - 1
        if len(trozos) >= maximo:
            break
    return trozos


def excerpt(texto: str, buscar: str = "", offset: int = 0, limite: Optional[int] = None,
            max_chars: int = READ_CHARS) -> Dict[str, object]:
    """Lo que se le pasa al modelo: los trozos buscados, o un tramo de líneas de como mucho `max_chars`."""
    lineas = texto.splitlines()
    total = len(lineas)
    if buscar:
        trozos = find_sections(texto, buscar)
        return {"lineas_totales": total, "buscado": buscar, "coincidencias": len(trozos),
                "trozos": trozos or [f"No aparece «{buscar}» en el archivo."]}
    seleccion = lineas[offset:offset + limite] if limite else lineas[offset:]
    salida, usados = [], 0
    for n, linea in enumerate(seleccion, offset + 1):
        fila = f"{n}: {linea}"
        if usados + len(fila) > max_chars and salida:
            break
        salida.append(fila)
        usados += len(fila) + 1
    resultado: Dict[str, object] = {"lineas_totales": total, "contenido": "\n".join(salida)}
    ultima = offset + len(salida)
    if ultima < total:
        titulos = [f"{i + 1}: {l.strip()[:80]}" for i, l in enumerate(lineas)
                   if re.match(r"^\s*(#{1,3} |--- página \d+ ---)", l)][:40]
        resultado["aviso"] = (f"Se muestran las líneas {offset + 1}-{ultima} de {total}. Para ver más usa offset={ultima}, "
                              "o 'buscar' con una palabra para ir directo a lo que interesa.")
        if titulos:
            resultado["indice"] = titulos
    return resultado
