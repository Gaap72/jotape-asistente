"""Voz desde la consola: /voz (una frase) y /escuchar o --voz (manos libres)."""

import asyncio
import threading
from typing import Any

from cli.output import ejecutar_turno
from config.settings import settings


def crear_voz() -> Any:
    """Carga micrófono, Whisper y Piper (la primera vez tarda unos segundos)."""
    from core.voice import VoiceAssistant

    print("🎙️  Preparando la voz (cargando modelos y midiendo el ruido; guarda silencio un momento)...")
    voz = VoiceAssistant()
    voz.prepare()
    return voz


def _sesion(agente: Any, loop: asyncio.AbstractEventLoop, voz: Any):
    from core.voice_session import VoiceSession

    return VoiceSession(voz, run_agent=lambda texto: loop.run_until_complete(ejecutar_turno(agente, texto)))


def comando_voz(agente: Any, loop: asyncio.AbstractEventLoop, voz: Any) -> None:
    """Dicta una sola frase y la atiende (órdenes directas o agente); la respuesta se lee en voz alta."""
    print("🎤 Habla ahora...")
    texto = voz.hear(start_timeout=8.0)
    if not texto:
        print("🎤 No oí nada.\n")
        return
    _sesion(agente, loop, voz).handle(texto, threading.Event())


def modo_escucha(agente: Any, loop: asyncio.AbstractEventLoop, voz: Any) -> None:
    """Manos libres: espera a oír «JotaPe», ejecuta la orden y responde hablando. Ctrl+C vuelve al teclado."""
    stop = threading.Event()
    nombre = settings.voice_wake_word
    preguntar_teclado = agente.tool_executor.ask_user

    def preguntar_por_voz(herramienta: str, accion: str) -> bool:
        # Sin teclado a mano, los permisos se piden por voz (solo un «sí» claro autoriza).
        print(f"\n  ⚠️  [{herramienta}] {accion}")
        permitido = voz.confirm(accion, stop=stop)
        print(f"     {'✔ Permitido' if permitido else '✖ Rechazado'} (por voz)")
        return permitido

    agente.tool_executor.ask_user = preguntar_por_voz
    print(f"\n👂 Escuchando. Di «{nombre}» (o «JP») y tu petición: «{nombre}, ¿qué hora es?», "
          f"«{nombre}, abre Antigravity y escribe lo siguiente…». "
          f"Mientras hablo, «silencio» me calla. «{nombre}, deja de escuchar» o Ctrl+C vuelve al teclado.\n")
    voz.say(f"Te escucho. Llámame {nombre} cuando me necesites.", interruptible=False)
    try:
        _sesion(agente, loop, voz).loop(stop, on_wake=lambda: print("🔔 ¡Te escucho!"))
    except KeyboardInterrupt:
        stop.set()
        voz.tts.stop()
    finally:
        agente.tool_executor.ask_user = preguntar_teclado
    print("\n⌨️  Modo teclado.\n")
