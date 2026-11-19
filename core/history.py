"""
Historial automático de chats (core/history.py).

Cada conversación se guarda sola en HISTORY_DIR (por defecto data/chats/) como
un JSON por sesión, actualizado tras cada turno. Se puede listar, buscar por
texto, reabrir para continuarla y borrar.
"""

import json
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)

TITLE_MAX_CHARS: int = 60
SNIPPET_RADIUS: int = 80
SEARCHABLE_ROLES = ("user", "assistant")


@dataclass
class ChatInfo:
    id: str
    titulo: str
    creado: str
    actualizado: str
    mensajes: int
    path: Path


@dataclass
class ChatMatch:
    chat: ChatInfo
    rol: str
    fragmento: str


def new_session_id() -> str:
    """Id legible y ordenable por fecha, único aunque se creen dos en el mismo segundo: 2026-11-19_013055-a1b2c3."""
    return f"{time.strftime('%Y-%m-%d_%H%M%S')}-{secrets.token_hex(3)}"


def _titulo(mensajes: List[Dict[str, Any]]) -> str:
    for m in mensajes:
        if m.get("role") == "user" and m.get("content"):
            texto = " ".join(str(m["content"]).split())
            return texto if len(texto) <= TITLE_MAX_CHARS else texto[: TITLE_MAX_CHARS - 1] + "…"
    return "(sin mensajes)"


def _fragmento(texto: str, inicio: int, largo: int) -> str:
    a = max(0, inicio - SNIPPET_RADIUS)
    b = min(len(texto), inicio + largo + SNIPPET_RADIUS)
    frag = " ".join(texto[a:b].split())
    return ("…" if a > 0 else "") + frag + ("…" if b < len(texto) else "")


class ChatHistory:
    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)
        self._lock = threading.Lock()
        # Chat que se está usando ahora (lo fija el agente); buscar_historial lo excluye.
        self.active_session: Optional[str] = None

    def _path(self, chat_id: str) -> Path:
        # El id viene de la interfaz o del modelo: solo se admite un nombre simple.
        if not chat_id or any(c in chat_id for c in "/\\:") or chat_id.startswith("."):
            raise ValueError(f"Id de chat inválido: '{chat_id}'")
        return self.dir / f"{chat_id}.json"

    def save(self, chat_id: str, exported_context: str, model: str = "") -> Optional[Path]:
        """Guarda la exportación del ContextManager. No guarda chats sin mensajes del usuario."""
        datos = json.loads(exported_context)
        mensajes = datos.get("messages", [])
        if not any(m.get("role") == "user" for m in mensajes):
            return None
        ruta = self._path(chat_id)
        with self._lock:
            creado = time.strftime("%Y-%m-%d %H:%M")
            if ruta.exists():
                try:
                    creado = json.loads(ruta.read_text(encoding="utf-8")).get("creado", creado)
                except (OSError, ValueError):
                    pass
            registro = {
                "id": chat_id,
                "titulo": _titulo(mensajes),
                "creado": creado,
                "actualizado": time.strftime("%Y-%m-%d %H:%M"),
                "modelo": model,
                "contexto": datos,
            }
            self.dir.mkdir(parents=True, exist_ok=True)
            temporal = ruta.with_suffix(".tmp")
            temporal.write_text(json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8")
            temporal.replace(ruta)
        return ruta

    def _leer(self, ruta: Path) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Chat ilegible %s: %s", ruta.name, exc)
            return None

    @staticmethod
    def _info(ruta: Path, datos: Dict[str, Any]) -> ChatInfo:
        mensajes = datos.get("contexto", {}).get("messages", [])
        return ChatInfo(
            id=datos.get("id", ruta.stem),
            titulo=datos.get("titulo", ruta.stem),
            creado=datos.get("creado", ""),
            actualizado=datos.get("actualizado", ""),
            mensajes=sum(1 for m in mensajes if m.get("role") in SEARCHABLE_ROLES and m.get("content")),
            path=ruta,
        )

    def _archivos(self) -> List[Path]:
        if not self.dir.exists():
            return []
        return sorted(self.dir.glob("*.json"), reverse=True)  # el id empieza por la fecha

    def list_chats(self, limit: int = 20) -> List[ChatInfo]:
        chats = []
        for ruta in self._archivos():
            datos = self._leer(ruta)
            if datos is not None:
                chats.append(self._info(ruta, datos))
        chats.sort(key=lambda c: c.actualizado, reverse=True)
        return chats[:limit]

    def load(self, chat_id: str) -> str:
        """Devuelve la exportación del contexto, lista para Agent.load_context()."""
        ruta = self._path(chat_id)
        if not ruta.exists():
            raise FileNotFoundError(f"No existe el chat '{chat_id}'.")
        datos = self._leer(ruta)
        if datos is None:
            raise ValueError(f"El chat '{chat_id}' está dañado.")
        return json.dumps(datos.get("contexto", {}), ensure_ascii=False)

    def delete(self, chat_id: str) -> bool:
        ruta = self._path(chat_id)
        if ruta.exists():
            ruta.unlink()
            return True
        return False

    def search(self, query: str, limit: int = 10) -> List[ChatMatch]:
        """Busca el texto (todas las palabras, sin distinguir mayúsculas) en mensajes del usuario y del agente."""
        palabras = query.lower().split()
        if not palabras:
            return []
        resultados: List[ChatMatch] = []
        for ruta in self._archivos():
            datos = self._leer(ruta)
            if datos is None:
                continue
            info = self._info(ruta, datos)
            for m in datos.get("contexto", {}).get("messages", []):
                texto = str(m.get("content") or "")
                bajo = texto.lower()
                if m.get("role") not in SEARCHABLE_ROLES or not all(p in bajo for p in palabras):
                    continue
                pos = bajo.find(palabras[0])
                resultados.append(ChatMatch(info, m["role"], _fragmento(texto, pos, len(palabras[0]))))
                if len(resultados) >= limit:
                    return resultados
        return resultados


# --------------------------------------------- recuperación automática de contexto
# Preguntas sobre conversaciones pasadas («¿qué te pregunté ayer…?», «la otra vez me dijiste…»).
# Solo frases que inequívocamente hablan de chats pasados: «antes» o «ayer» sueltos
# aparecen en peticiones normales («lista los archivos antes de borrar»).
PAST_CONVERSATION_PATTERN = re.compile(
    r"\bhablamos\b|habl[aá]bamos|hemos hablado|conversaci[oó]n anterior|otra conversaci|"
    r"chat anterior|otro chat|historial|la otra vez|el otro d[ií]a|me dijiste|te dije|"
    r"te pregunt[eé]|me recomendaste|me explicaste|me ayudaste|te cont[eé]|te acuerdas|"
    r"recuerdas (lo|que|qu[eé]|cu[aá]ndo|c[oó]mo|el|la)\b",
    re.IGNORECASE,
)
_STOPWORDS = frozenset("""
que qué te me le lo la el los las un una unos unas de del al en sobre acerca antes ayer hoy
hablamos hablábamos hablabamos hablado dijiste dije pregunté pregunte preguntaste preguntamos
recomendaste explicaste ayudaste conté conte contaste otra otro vez día dia cuando cuándo como cómo
para por con sin mis tus sus esto eso esta este aquello hicimos dijimos conversación conversacion
conversaciones chat chats historial recuerdas acuerdas recuerdo fue era cuál cual cuales hay algo
nada qué tema temas mucho poco todo toda muy más mas también tambien pero porque usted
""".split())
MAX_CONTEXT_SNIPPETS: int = 6
RECENT_CHATS_FALLBACK: int = 3


def asks_about_past(texto: str) -> bool:
    return bool(PAST_CONVERSATION_PATTERN.search(texto))


def _palabras_clave(texto: str) -> List[str]:
    palabras = re.findall(r"[\wáéíóúñü#+.-]+", texto.lower())
    return [p.strip(".-") for p in palabras if len(p.strip(".-")) >= 3 and p not in _STOPWORDS]


def past_context(texto: str, exclude: Optional[str] = None) -> Optional[str]:
    """
    Si el mensaje pregunta por conversaciones anteriores, devuelve un bloque con
    los fragmentos relevantes para el System Prompt (o None si no hay nada).
    Los modelos pequeños se fían más de esto que del resultado de una herramienta.
    """
    if not asks_about_past(texto):
        return None
    historial = get_history()
    lineas: List[str] = []
    claves = _palabras_clave(texto)

    if claves:
        puntuacion: Dict[tuple, int] = {}
        orden: Dict[tuple, ChatMatch] = {}
        for clave in claves:
            for m in historial.search(clave, limit=30):
                if m.chat.id == exclude:
                    continue
                k = (m.chat.id, m.rol, m.fragmento)
                puntuacion[k] = puntuacion.get(k, 0) + 1
                orden.setdefault(k, m)
        # Más palabras clave coincidentes primero; a igualdad, lo más reciente.
        mejores = sorted(orden, key=lambda k: (puntuacion[k], orden[k].chat.actualizado), reverse=True)
        for k in mejores[:MAX_CONTEXT_SNIPPETS]:
            m = orden[k]
            quien = "el usuario te dijo/preguntó" if m.rol == "user" else "tú respondiste"
            lineas.append(f"- {m.chat.actualizado} · {quien}: {m.fragmento}")
    else:
        # «¿De qué hablamos ayer?»: sin palabras clave, se resumen los últimos chats.
        for chat in [c for c in historial.list_chats(limit=RECENT_CHATS_FALLBACK + 1) if c.id != exclude][:RECENT_CHATS_FALLBACK]:
            lineas.append(f"- {chat.actualizado} · el usuario empezó un chat con: {chat.titulo}")

    if not lineas:
        return None
    return (
        "## CONVERSACIONES ANTERIORES RELEVANTES\n"
        "Fragmentos de chats anteriores con este mismo usuario (ocurrieron de verdad). "
        "Úsalos para responder a su pregunta sobre lo que hablasteis:\n" + "\n".join(lineas)
    )


_stores: Dict[str, ChatHistory] = {}


def get_history() -> ChatHistory:
    ruta = str(Path(settings.history_dir).expanduser().resolve())
    if ruta not in _stores:
        _stores[ruta] = ChatHistory(Path(ruta))
    return _stores[ruta]
