"""
Comandos con barra de la consola (/memoria, /historial…).

Una sola tabla (COMMANDS) define cada comando, su ayuda y su función: la ayuda de /ayuda
y la lista del arranque salen de aquí, así no pueden desincronizarse.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional

from config.settings import settings
from core.history import get_history
from core.memory import get_memory

logger = logging.getLogger(__name__)

EXIT_WORDS = frozenset({"/salir", "/exit", "salir", "exit", "quit"})
OPEN_PREVIEW_MESSAGES: int = 6


@dataclass
class Session:
    """Lo que comparten los comandos durante una sesión de consola."""

    agente: Any
    loop: asyncio.AbstractEventLoop
    voz: Optional[Any] = None
    _crear_voz: Callable[[], Any] = field(default=None, repr=False)  # type: ignore[assignment]

    def obtener_voz(self) -> Optional[Any]:
        """Carga la voz la primera vez que se usa; None si no está disponible."""
        if self.voz is None:
            from cli.voice import crear_voz

            try:
                self.voz = (self._crear_voz or crear_voz)()
            except Exception as exc:  # micrófono ausente, modelos sin descargar...
                print(f"❌ La voz no está disponible: {exc}\n")
                logger.warning("Voz no disponible", exc_info=True)
        return self.voz


@dataclass(frozen=True)
class Command:
    nombre: str
    uso: str  # cómo se escribe, para la ayuda
    ayuda: str
    accion: Callable[[Session, str], None]
    con_argumento: bool = False  # acepta texto después del nombre («/memoria editor»)


# ------------------------------------------------------------------------ comandos
def _tools(s: Session, _: str) -> None:
    for t in s.agente.get_tools():
        print(f"  • {t['function']['name']}: {t['function']['description']}")
    print()


def _docs(s: Session, _: str) -> None:
    print("\n" + "-" * 60 + "\n" + s.agente.get_system_prompt() + "\n" + "-" * 60 + "\n")


def _reload(s: Session, _: str) -> None:
    from cli.output import imprimir_estado

    s.agente.reload_extensions()
    print("\n🔄 Extensiones recargadas.")
    imprimir_estado(s.agente)


def _clear(s: Session, _: str) -> None:
    s.agente.reset()
    print("🧹 Conversación nueva (la anterior quedó en /historial).\n")


def _memoria(_: Session, consulta: str) -> None:
    entradas = get_memory().search(consulta)
    if not entradas:
        print("🧠 No hay recuerdos" + (f" que coincidan con '{consulta}'." if consulta else " todavía.") + "\n")
        return
    print()
    for e in entradas:
        print(f"  [{e.id}] ({e.categoria}) {e.texto}   · {e.actualizado}")
    print()


def _olvidar(_: Session, argumento: str) -> None:
    try:
        eliminado = get_memory().remove(int(argumento))
    except ValueError:
        print("Uso: /olvidar N  (N es el número que muestra /memoria)\n")
        return
    print(f"🗑️  Olvidado: {eliminado.texto}\n" if eliminado else f"No existe el recuerdo [{argumento}].\n")


def _historial(_: Session, consulta: str) -> None:
    historial = get_history()
    if consulta:
        coincidencias = historial.search(consulta, limit=15)
        if not coincidencias:
            print(f"📚 No se encontró '{consulta}' en el historial.\n")
            return
        print()
        for c in coincidencias:
            print(f"  {c.chat.id}  {c.chat.titulo}\n      {c.rol}: {c.fragmento}")
        print("\n  Usa /abrir <id> para continuar uno.\n")
        return
    chats = historial.list_chats(limit=15)
    if not chats:
        print("📚 El historial está vacío.\n")
        return
    print()
    for c in chats:
        print(f"  {c.id}  {c.actualizado}  ({c.mensajes} msj)  {c.titulo}")
    print("\n  /abrir <id> para continuar uno · /historial <texto> para buscar\n")


def _abrir(s: Session, chat_id: str) -> None:
    if not chat_id:
        print("Uso: /abrir <id>  (los ids salen en /historial)\n")
        return
    try:
        s.agente.open_chat(chat_id)
    except (FileNotFoundError, ValueError) as exc:
        print(f"❌ {exc}\n")
        return
    visibles = [m for m in s.agente.context.get_history() if m["role"] in ("user", "assistant") and m.get("content")]
    print(f"\n📂 Chat {chat_id} abierto ({len(visibles)} mensajes). Últimos:")
    for m in visibles[-OPEN_PREVIEW_MESSAGES:]:
        texto = " ".join(m["content"].split())
        print(f"  {'👤' if m['role'] == 'user' else '🤖'} {texto[:200]}{'…' if len(texto) > 200 else ''}")
    print()


def _vocabulario(s: Session, palabra: str) -> None:
    from core.vocabulary import add_user_word, user_words

    if not palabra:
        print("📖 Tus palabras: " + (", ".join(user_words()) or "(ninguna; añade con /vocabulario palabra)") + "\n")
        return
    print(f"📖 {'Añadida' if add_user_word(palabra) else 'Ya estaba'}: {palabra}\n")
    if s.voz is not None:
        s.voz.stt.refresh_vocabulary()


def _voz(s: Session, _: str) -> None:
    from cli.voice import comando_voz

    if s.obtener_voz():
        try:
            comando_voz(s.agente, s.loop, s.voz)
        except KeyboardInterrupt:
            s.voz.tts.stop()
            print("\n⚠️  Cancelado.\n")


def _escuchar(s: Session, _: str) -> None:
    from cli.voice import modo_escucha

    if s.obtener_voz():
        modo_escucha(s.agente, s.loop, s.voz)


def _ayuda(_: Session, __: str) -> None:
    ancho = max(len(c.uso) for c in COMMANDS)
    print("\n" + "\n".join(f"  {c.uso:<{ancho}}  {c.ayuda}" for c in COMMANDS)
          + f"\n  {'/salir':<{ancho}}  Termina la ejecución.\n")


COMMANDS: List[Command] = [
    Command("/voz", "/voz", "Dicta una frase por el micrófono; la respuesta se lee en voz alta.", _voz),
    Command("/escuchar", "/escuchar", f"Manos libres: se activa al decir «{settings.voice_wake_word}» (Ctrl+C para salir).", _escuchar),
    Command("/historial", "/historial [texto]", "Lista los chats anteriores (o busca en ellos).", _historial, True),
    Command("/abrir", "/abrir <id>", "Reabre un chat anterior para continuarlo.", _abrir, True),
    Command("/memoria", "/memoria [texto]", "Lista los recuerdos (o busca entre ellos).", _memoria, True),
    Command("/olvidar", "/olvidar N", "Borra el recuerdo número N.", _olvidar, True),
    Command("/vocabulario", "/vocabulario [palabra]", "Enseña a la voz una palabra (nombres, proyectos, términos).", _vocabulario, True),
    Command("/clear", "/clear", "Empieza una conversación nueva.", _clear),
    Command("/tools", "/tools", "Lista las herramientas activas.", _tools),
    Command("/docs", "/docs", "Muestra las instrucciones del modelo (System Prompt).", _docs),
    Command("/reload", "/reload", "Vuelve a cargar extensions/ sin reiniciar.", _reload),
    Command("/ayuda", "/ayuda", "Muestra esta ayuda.", _ayuda),
]


def resumen_comandos() -> str:
    return " | ".join(c.uso.split(" [")[0] if c.con_argumento else c.nombre for c in COMMANDS)


def find_command(entrada: str) -> Optional[tuple]:
    """('/memoria editor') -> (Command, 'editor'); None si no es un comando."""
    palabra, _, resto = entrada.strip().partition(" ")
    for c in COMMANDS:
        if palabra.lower() == c.nombre and (c.con_argumento or not resto.strip()):
            return c, resto.strip()
    return None
