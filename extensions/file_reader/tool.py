"""
Extensión: file_reader
Proporciona lectura segura de archivos locales de texto validando extensiones
permitidas, límites de tamaño y codificación UTF-8.
"""

import os
from pathlib import Path
from typing import Any, Dict, FrozenSet, Tuple

try:  # Reglas comunes del agente (bloquea .env, claves, etc.)
    from core.security import is_sensitive
except ImportError:  # la extensión también funciona fuera del proyecto
    def is_sensitive(path: Path) -> bool:
        return path.name.lower() == ".env"

# Constantes de configuración y seguridad (sin magic strings dispersos)
TOOL_NAME: str = "file_reader"
DEFAULT_ENCODING: str = "utf-8"
DEFAULT_MAX_CHARS: int = 4000  # medido: 8000 hacía tardar ~6,6 s al modelo en empezar a responder
MAX_ALLOWED_CHARS: int = 32000
MAX_FILE_BYTES: int = 2 * 1024 * 1024  # Límite físico de 2 MB para prevenir saturación de memoria
MAX_DOC_BYTES: int = 50 * 1024 * 1024  # PDF y Word (solo se extrae su texto)

ALLOWED_EXTENSIONS: FrozenSet[str] = frozenset({
    ".txt", ".md", ".json", ".py", ".pdf", ".docx", ".csv", ".log", ".yaml", ".yml", ".toml", ".ini", ".xml",
    ".html", ".css", ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".c", ".cpp", ".h", ".php", ".lua", ".sql", ".bat", ".ps1",
})
DOC_EXTENSIONS: FrozenSet[str] = frozenset({".pdf", ".docx"})

# Esquema estándar compatible con Function Calling (OpenAI / Ollama / vLLM)
TOOL_DEFINITION: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "Lee el texto de un archivo local: texto, código, PDF o Word (.docx). Si es largo devuelve el "
            "principio y un índice; con 'buscar' devuelve solo los trozos donde aparece esa palabra."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "filepath": {
                    "type": "string",
                    "description": (
                        "Ruta del archivo (o con el nombre aproximado de su carpeta): .txt, .md, .py, .js, .cs, "
                        ".json, .pdf, .docx y otros de texto."
                    ),
                },
                "max_chars": {
                    "type": "integer",
                    "description": (
                        "Cantidad máxima de caracteres a retornar (opcional, por defecto 4000, "
                        "máximo 32000)."
                    ),
                },
                "buscar": {
                    "type": "string",
                    "description": "Palabra o frase a buscar dentro del archivo (opcional): devuelve solo esos trozos.",
                },
            },
            "required": ["filepath"],
        },
    },
}


def _validar_ruta_y_extension(filepath: str) -> Tuple[bool, str, Path]:
    """Valida que la ruta sea segura, exista, sea un archivo regular y tenga extensión permitida."""
    if not filepath or not isinstance(filepath, str) or not filepath.strip():
        return False, "El parámetro 'filepath' es obligatorio y no puede estar vacío.", Path()

    try:
        ruta_resuelta = Path(filepath.strip()).expanduser().resolve()
        if not ruta_resuelta.exists():
            try:  # nombre aproximado o ruta mal adivinada: la busca entre las carpetas del usuario
                from tools.filesystem import locate

                ruta_resuelta = Path(locate(filepath.strip()))
            except ImportError:
                pass
    except (OSError, RuntimeError, ValueError) as exc:
        return False, f"Ruta de archivo inválida: {exc}", Path()

    if is_sensitive(ruta_resuelta):
        return False, f"Lectura bloqueada: '{ruta_resuelta.name}' puede contener secretos.", ruta_resuelta

    sufijo = ruta_resuelta.suffix.lower()
    if sufijo not in ALLOWED_EXTENSIONS:
        extensiones_str = ", ".join(sorted(ALLOWED_EXTENSIONS))
        return (
            False,
            f"Extensión '{sufijo or '(sin extensión)'}' no permitida. "
            f"Extensiones autorizadas: {extensiones_str}.",
            ruta_resuelta,
        )

    if not ruta_resuelta.exists():
        return False, f"El archivo no existe: '{ruta_resuelta}'.", ruta_resuelta

    if not ruta_resuelta.is_file():
        return False, f"La ruta especificada no es un archivo regular: '{ruta_resuelta}'.", ruta_resuelta

    try:
        tamano_bytes = ruta_resuelta.stat().st_size
    except OSError as exc:
        return False, f"No fue posible inspeccionar el archivo: {exc}", ruta_resuelta

    if tamano_bytes > (MAX_DOC_BYTES if sufijo in DOC_EXTENSIONS else MAX_FILE_BYTES):
        return (
            False,
            f"El archivo excede el tamaño máximo permitido ({tamano_bytes} bytes > {MAX_FILE_BYTES} bytes).",
            ruta_resuelta,
        )

    return True, "", ruta_resuelta


def run(**kwargs: Any) -> Dict[str, Any]:
    """
    Punto de entrada dinámico de la extensión file_reader.

    Parámetros esperados en kwargs:
        filepath (str): Ruta al archivo que se desea leer.
        max_chars (int, opcional): Límite de caracteres a devolver.
    """
    filepath_raw: Any = kwargs.get("filepath", "")
    buscar: str = str(kwargs.get("buscar") or "").strip()
    max_chars_raw: Any = kwargs.get("max_chars", DEFAULT_MAX_CHARS)

    try:
        limite_chars = int(max_chars_raw) if max_chars_raw is not None else DEFAULT_MAX_CHARS
    except (TypeError, ValueError):
        limite_chars = DEFAULT_MAX_CHARS

    limite_chars = max(1, min(limite_chars, MAX_ALLOWED_CHARS))

    es_valido, mensaje_error, ruta = _validar_ruta_y_extension(str(filepath_raw))
    if not es_valido:
        return {
            "success": False,
            "tool": TOOL_NAME,
            "error": mensaje_error,
        }

    try:
        try:  # PDF, Word, caché y búsqueda compartidos con read_file (core/documents.py)
            from core import documents
        except ImportError:
            documents = None
        if documents is not None:
            texto = documents.extract_text(ruta)
            if buscar:
                trozos = documents.find_sections(texto, buscar)
                return {"success": True, "tool": TOOL_NAME, "filepath": str(ruta), "buscado": buscar,
                        "coincidencias": len(trozos), "trozos": trozos or [f"No aparece «{buscar}» en el archivo."]}
            contenido = texto[:limite_chars + 1]
        elif ruta.suffix.lower() in DOC_EXTENSIONS:
            return {"success": False, "tool": TOOL_NAME, "error": "Para PDF y Word hace falta el proyecto JotaPe."}
        else:
            with open(ruta, mode="r", encoding=DEFAULT_ENCODING, errors="replace") as archivo:
                contenido = archivo.read(limite_chars + 1)

        truncado = len(contenido) > limite_chars
        if truncado:
            contenido = contenido[:limite_chars]

        return {
            "success": True,
            "tool": TOOL_NAME,
            "filepath": str(ruta),
            "extension": ruta.suffix.lower(),
            "characters_returned": len(contenido),
            "truncated": truncado,
            "content": contenido,
            **({"aviso": "Archivo más largo: usa 'buscar' con una palabra para ir a lo que interesa, "
                         "o max_chars para leer más."} if truncado else {}),
        }
    except PermissionError:
        return {
            "success": False,
            "tool": TOOL_NAME,
            "filepath": str(ruta),
            "error": "Permiso denegado al intentar leer el archivo.",
        }
    except (OSError, ValueError) as exc:
        return {
            "success": False,
            "tool": TOOL_NAME,
            "filepath": str(ruta),
            "error": f"No se pudo leer el archivo: {exc}",
        }
