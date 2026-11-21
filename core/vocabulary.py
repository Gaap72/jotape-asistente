"""
Vocabulario de voz (core/vocabulary.py).

Whisper entiende mejor las palabras que se le «anuncian» en el contexto inicial
(initial_prompt), y lo que aun así oiga mal se corrige contra esta misma lista.
Fuentes, por orden de prioridad:
  1. El nombre del asistente.
  2. Tus palabras: VOICE_VOCABULARY en .env y data/vocabulario.txt (/vocabulario).
  3. Nombres de tus carpetas (primer nivel de ALLOWED_DIRS) y de tus aplicaciones.
  4. Términos técnicos habituales (tools, config, GitHub, commit…).
"""

import difflib
import logging
import re
import threading
from pathlib import Path
from typing import Iterable, List

from config.settings import settings

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
USER_VOCABULARY_FILE: Path = PROJECT_DIR / "data" / "vocabulario.txt"

# Palabras de las órdenes directas que Whisper confundía (medido con voz sintética: «que dijilas»
# por «qué vigilas», «que lora es» por «qué hora es»).
COMMAND_WORDS = ("qué hora es", "vigilas", "vigilancias", "tareas", "temporizador", "recordatorios", "detén")
TECH_TERMS = (
    "Python", "GitHub", "Git", "commit", "push", "pull", "branch", "tools", "config", "core", "tests",
    "pytest", "README", "JSON", "Markdown", "Visual Studio Code", "VS Code", "Antigravity", "Next.js",
    "Supabase", "Node", "npm", "C#", ".NET", "JavaScript", "TypeScript", "HTML", "CSS", "Docker",
    "Ollama", "Whisper", "YouTube", "Roblox", "PowerShell", "Windows", "API", "backend", "frontend",
)
# Palabras corrientes en español que nunca se «corrigen» aunque se parezcan a un término.
SPANISH_GUARD = frozenset({
    "todos", "todas", "toda", "todo", "tolos", "cosas", "corre", "correr", "puso", "pues", "pull",
    "carpeta", "archivo", "archivos", "comer", "commit", "tesis", "testo", "texto", "notas", "nota",
    "core", "coro", "cola", "push", "puse", "pase", "base", "casa", "cosa",
})
PROMPT_MAX_CHARS: int = 700  # Whisper admite ~224 tokens de contexto inicial
MAX_FOLDERS: int = 40
CORRECTION_MIN_LEN: int = 4
CORRECTION_CUTOFF: float = 0.84

_lock = threading.Lock()


def _limpiar(nombre: str) -> str:
    """'Proyectos_IA' -> 'Proyectos IA'; quita extensiones y marcas como ™ o ®."""
    nombre = re.sub(r"\.(lnk|url|exe|appref-ms)$", "", nombre, flags=re.IGNORECASE)
    nombre = re.sub(r"[™®©]", "", nombre)
    return " ".join(re.sub(r"[_\-]+", " ", nombre).split())


def user_words() -> List[str]:
    palabras = list(settings.voice_vocabulary)
    try:
        if USER_VOCABULARY_FILE.exists():
            palabras += [l.strip() for l in USER_VOCABULARY_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    except OSError as exc:
        logger.warning("No se pudo leer %s: %s", USER_VOCABULARY_FILE, exc)
    return palabras


def add_user_word(palabra: str) -> bool:
    """Añade una palabra a data/vocabulario.txt. Devuelve False si ya estaba."""
    palabra = " ".join(palabra.split())
    if not palabra:
        raise ValueError("La palabra está vacía.")
    with _lock:
        actuales = {p.lower() for p in user_words()}
        if palabra.lower() in actuales:
            return False
        USER_VOCABULARY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(USER_VOCABULARY_FILE, "a", encoding="utf-8") as f:
            f.write(palabra + "\n")
    return True


JUNK_FOLDERS = re.compile(r"^(my |custom office|windowspowershell|nvidia|desktop\.ini)", re.IGNORECASE)


def folder_names() -> List[str]:
    nombres: List[str] = []
    for base in settings.allowed_dirs:
        try:
            for entrada in sorted(Path(base).expanduser().iterdir()):
                if entrada.is_dir() and not entrada.name.startswith((".", "$")) and not JUNK_FOLDERS.match(entrada.name):
                    nombres.append(_limpiar(entrada.name))
        except OSError:
            continue
    return nombres[:MAX_FOLDERS]


def app_names() -> List[str]:
    try:
        from core.desktop import app_index

        return [_limpiar(n) for n in app_index()]
    except Exception as exc:  # el índice de aplicaciones es opcional
        logger.debug("Sin nombres de aplicaciones para el vocabulario: %s", exc)
        return []


def _unicos(grupos: Iterable[Iterable[str]]) -> List[str]:
    vistos, salida = set(), []
    for grupo in grupos:
        for palabra in grupo:
            clave = palabra.lower()
            if palabra and clave not in vistos:
                vistos.add(clave)
                salida.append(palabra)
    return salida


def build_vocabulary() -> List[str]:
    """Lista completa (sin límite) para la corrección de palabras."""
    # Variantes escritas «de una pieza» (JP); las de varias palabras (jota pe) no aportan al contexto.
    nombre = [settings.voice_wake_word, *[a for a in settings.voice_wake_aliases if " " not in a.strip()]]
    # Orden = prioridad en el contexto de Whisper (lo último puede quedar fuera por longitud).
    return _unicos([nombre, user_words(), COMMAND_WORDS, TECH_TERMS, folder_names(), app_names()])


def build_prompt(vocabulario: List[str]) -> str:
    """Contexto inicial para Whisper: 'Vocabulario: JotaPe, …' hasta PROMPT_MAX_CHARS."""
    partes: List[str] = []
    largo = len("Vocabulario: ")
    for palabra in vocabulario:
        if largo + len(palabra) + 2 > PROMPT_MAX_CHARS:
            break
        partes.append(palabra)
        largo += len(palabra) + 2
    # Debe ser una lista y no una frase que acabe en el nombre: si no, Whisper se «come» el nombre.
    return "Vocabulario: " + ", ".join(partes) + "."


def correct_words(texto: str, vocabulario: List[str]) -> str:
    """
    Sustituye palabras sueltas mal oídas por la del vocabulario más parecida
    ('TOLS' -> 'tools'), sin tocar palabras corrientes del español.
    """
    candidatos = {}
    for termino in vocabulario:
        if " " not in termino and len(termino) >= CORRECTION_MIN_LEN:
            candidatos[termino.lower()] = termino
    if not candidatos:
        return texto

    def reemplazar(m: "re.Match[str]") -> str:
        palabra = m.group(0)
        bajo = palabra.lower()
        if len(bajo) < CORRECTION_MIN_LEN or bajo in candidatos or bajo in SPANISH_GUARD:
            return palabra
        parecido = difflib.get_close_matches(bajo, list(candidatos), n=1, cutoff=CORRECTION_CUTOFF)
        if not parecido:
            return palabra
        logger.info("Vocabulario: '%s' -> '%s'", palabra, candidatos[parecido[0]])
        return candidatos[parecido[0]]

    return re.sub(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ#.]+(?<!\.)", reemplazar, texto)
