"""
Órdenes de voz que se resuelven sin el modelo (core/dictation.py).

Son rápidas y deterministas, y no dependen de que llama3.1 elija bien la herramienta:
- «abre Antigravity y escribe lo siguiente …» -> abre la app y empieza a dictar.
- «escribe / dicta / modo dictado …»          -> dicta en la ventana activa.
- «abre Chrome»                               -> abre la app directamente.
- «deja de escuchar»                          -> sale del modo manos libres.

Durante el dictado, todo lo que dices se escribe en la ventana activa, salvo:
- «nueva línea» / «punto y aparte»    -> salto de línea.
- «borra eso» / «borra lo último»     -> borra el último fragmento escrito.
- «fin del dictado» / «deja de escribir» / «JotaPe, termina» -> termina.
"""

import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from core import desktop
from core.voice import find_wake_word, normalize

logger = logging.getLogger(__name__)

_OPEN = r"(?:abre|abrir|abreme|ábreme|inicia|lanza|ejecuta|pon)"
_WRITE = r"(?:escribe|escribir|escribas|dicta|dictar|teclea|anota|apunta)"
_FILLER = r"^\s*(?:lo siguiente|esto|lo que te diga|lo que te dicte|que|:|,|\.)*\s*"

# Tras «y», Whisper a veces oye «describe» en vez de «escribe» (medido con voz sintética).
OPEN_AND_WRITE_RE = re.compile(rf"^\s*(?:por favor\s+)?{_OPEN}\s+(?:el |la |los |las )?(?P<app>.+?)\s*,?\s+y\s+(?:{_WRITE}|describe)\b(?P<resto>.*)$", re.IGNORECASE | re.DOTALL)
FOLDER_RE = re.compile(r"^(?:la |el )?(?:carpeta|directorio)\s+(?:de\s+)?(?P<carpeta>.+)$", re.IGNORECASE)
WRITE_RE = re.compile(rf"^\s*(?:por favor\s+)?(?:{_WRITE}|modo dictado|empieza a escribir|ponte a escribir)\b(?P<resto>.*)$", re.IGNORECASE | re.DOTALL)
OPEN_RE = re.compile(rf"^\s*(?:por favor\s+)?{_OPEN}\s+(?:el |la |los |las |la aplicaci[oó]n |el programa )?(?P<app>[^,.?!]+?)[\s.!]*$", re.IGNORECASE)

STOP_LISTENING = frozenset({"deja de escuchar", "para de escuchar", "desactivate", "apagate", "adios"})
END_DICTATION = frozenset({
    "fin del dictado", "fin de dictado", "termina el dictado", "terminar dictado", "deja de escribir",
    "para de escribir", "ya termine", "termina", "terminar", "listo eso es todo", "eso es todo",
})
NEW_LINE_PHRASES = ("punto y aparte", "nueva linea", "nueva línea", "salto de linea", "salto de línea")
DELETE_LAST = frozenset({"borra eso", "borra lo ultimo", "borralo", "deshaz eso", "elimina eso"})
DICTATION_IDLE_SECONDS: float = 90.0  # sin hablar este tiempo, el dictado termina solo
WINDOW_WAIT_SECONDS: float = 12.0


@dataclass
class VoiceIntent:
    kind: str  # "dictate" | "open" | "open_folder" | "stop_listening"
    app: str = ""
    text: str = ""


def _limpiar_relleno(texto: str) -> str:
    return re.sub(_FILLER, "", texto, flags=re.IGNORECASE).strip()


# «escribe un correo diciendo que…» pide REDACTAR, no dictar: eso lo hace el agente.
COMPOSE_RE = re.compile(r"\b(diciendo|sobre|acerca de|que diga|que explique|redacta|resume|resumen|traduce|en ingl[eé]s)\b", re.IGNORECASE)


def parse_intent(orden: str) -> Optional[VoiceIntent]:
    """Reconoce las órdenes de voz que no necesitan al modelo. None = se la pasa al agente."""
    plano = normalize(orden)
    if plano in STOP_LISTENING:
        return VoiceIntent("stop_listening")
    m = OPEN_AND_WRITE_RE.match(orden)
    if m:
        if COMPOSE_RE.search(m.group("resto")):
            return None
        return VoiceIntent("dictate", app=m.group("app").strip(" ,."), text=_limpiar_relleno(m.group("resto")))
    m = WRITE_RE.match(orden)
    if m:
        if COMPOSE_RE.search(m.group("resto")):
            return None
        return VoiceIntent("dictate", text=_limpiar_relleno(m.group("resto")))
    m = OPEN_RE.match(orden)
    # Solo nombres cortos: «abre la carpeta de descargas y dime…» es tarea del agente.
    if m and len(m.group("app").split()) <= 5 and " y " not in f" {m.group('app')} ":
        objetivo = m.group("app").strip()
        carpeta = FOLDER_RE.match(objetivo)
        if carpeta:
            return VoiceIntent("open_folder", app=carpeta.group("carpeta").strip())
        return VoiceIntent("open", app=objetivo)
    return None


def dictation_step(frase: str) -> tuple[str, str]:
    """
    Interpreta una frase dictada. Devuelve (acción, texto):
    ('end', '') · ('delete', '') · ('type', texto con saltos de línea ya puestos).
    """
    plano = normalize(frase)
    encontrado, resto = find_wake_word(frase)
    if encontrado:  # «JotaPe, termina»
        plano = normalize(resto)
    if plano in END_DICTATION:
        return "end", ""
    if plano in DELETE_LAST:
        return "delete", ""
    texto = frase.strip()
    for frase_salto in NEW_LINE_PHRASES:
        texto = re.sub(rf"[\s,.]*\b{frase_salto}\b[\s,.]*", "\n", texto, flags=re.IGNORECASE)
    return "type", texto


@dataclass
class Typist:
    """Lo que el dictado necesita del escritorio (se sustituye en los tests)."""
    type_text: Callable[[str], None] = desktop.type_text
    delete_chars: Callable[[int], None] = desktop.delete_chars


def run_dictation(
    voz,
    stop: threading.Event,
    texto_inicial: str = "",
    typist: Optional[Typist] = None,
    log: Callable[[str], None] = lambda s: None,
) -> int:
    """Dicta hasta oír el final. Devuelve cuántos caracteres escribió."""
    typist = typist or Typist()
    escritos: List[str] = []

    def escribir(texto: str) -> None:
        if not texto:
            return
        # Separador entre fragmentos, salvo tras salto de línea o al empezar.
        if escritos and not escritos[-1].endswith(("\n", " ")) and not texto.startswith("\n"):
            texto = " " + texto
        typist.type_text(texto)
        escritos.append(texto)
        log(f"⌨️  {texto.strip()}")

    if texto_inicial:
        accion, texto = dictation_step(texto_inicial)
        if accion == "type":
            escribir(texto)
    voz.say("Te escucho, dicta. Di fin del dictado para terminar.", interruptible=False)
    while not stop.is_set():
        frase = voz.hear(start_timeout=DICTATION_IDLE_SECONDS, stop=stop)
        if not frase:
            log("⌛ Dictado terminado por silencio.")
            break
        accion, texto = dictation_step(frase)
        if accion == "end":
            break
        if accion == "delete":
            if escritos:
                ultimo = escritos.pop()
                typist.delete_chars(len(ultimo))
                log(f"⌫ Borrado: {ultimo.strip()}")
            continue
        escribir(texto)
    total = sum(len(e) for e in escritos)
    voz.say("Listo, terminé el dictado.", interruptible=False)
    logger.info("Dictado: %d fragmentos, %d caracteres", len(escritos), total)
    return total


def handle_intent(
    intento: VoiceIntent,
    voz,
    stop: threading.Event,
    log: Callable[[str], None] = print,
    typist: Optional[Typist] = None,
) -> None:
    """Ejecuta una orden de voz directa ('open', 'open_folder' o 'dictate')."""
    if intento.kind == "open_folder":
        try:
            ruta = desktop.open_folder(intento.app)
        except LookupError as exc:
            log(f"❌ {exc}")
            voz.say(str(exc), interruptible=False)
            return
        log(f"📂 Abriendo {ruta}")
        voz.say(f"Abriendo la carpeta {ruta.name}.", interruptible=False)
        return
    if intento.app:
        try:
            nombre = desktop.open_app(intento.app)
        except LookupError as exc:
            log(f"❌ {exc}")
            voz.say(str(exc), interruptible=False)
            return
        log(f"🚀 Abriendo {nombre}...")
        if intento.kind == "open":
            voz.say(f"Abriendo {nombre}.", interruptible=False)
            return
        voz.say(f"Abriendo {nombre}.", interruptible=False)
        if not desktop.wait_for_window(nombre, timeout=WINDOW_WAIT_SECONDS):
            log(f"⚠️  La ventana de {nombre} no apareció al frente; escribiré en la ventana activa.")
        time.sleep(0.8)  # el editor tarda un instante en aceptar texto tras enfocarse
    titulo = desktop.active_window_title()
    log(f"📝 Dictando en «{titulo or 'la ventana activa'}» (di «fin del dictado» para terminar)")
    run_dictation(voz, stop, intento.text, typist=typist, log=log)
