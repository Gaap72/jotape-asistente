"""
Bucle de manos libres compartido por la consola, la ventana y el modo segundo plano
(core/voice_session.py):

  espera «JotaPe» -> orden directa (abrir app, dictar) o agente -> responde hablando
  -> si lo interrumpes con «JotaPe, otra cosa», atiende eso enseguida.
"""

import logging
import threading
from typing import Callable, Optional

from core.dictation import handle_intent, parse_intent

logger = logging.getLogger(__name__)

MAX_CHAINED_INTERRUPTIONS: int = 5


class VoiceSession:
    def __init__(
        self,
        voz,
        run_agent: Callable[[str], str],
        log: Callable[[str], None] = print,
        on_state: Callable[[str], None] = lambda estado: None,
    ) -> None:
        """
        run_agent: ejecuta un turno del agente con ese texto y devuelve la respuesta final
                   (lo mostrará la interfaz que lo implemente).
        on_state:  avisa del estado ('esperando', 'activado', 'pensando', 'hablando', 'dictando').
        """
        self.voz = voz
        self.run_agent = run_agent
        self.log = log
        self.on_state = on_state

    def handle(self, orden: str, stop: threading.Event) -> bool:
        """Atiende una orden. Devuelve False si el usuario pidió dejar de escuchar."""
        for _ in range(MAX_CHAINED_INTERRUPTIONS):
            self.log(f"👤 (voz) {orden}")
            intento = parse_intent(orden)
            if intento is not None and intento.kind == "stop_listening":
                self.voz.say("De acuerdo, dejo de escuchar.", interruptible=False)
                return False
            if intento is not None:
                self.on_state("dictando" if intento.kind == "dictate" else "abriendo")
                handle_intent(intento, self.voz, stop, log=self.log)
                return True

            self.on_state("pensando")
            respuesta = self.run_agent(orden)
            self.on_state("hablando")
            siguiente = self.voz.say(respuesta)
            if not siguiente:  # None = terminó de hablar; '' = lo callaron sin pedir otra cosa
                if siguiente == "":
                    self.log("🤫 (interrumpido)")
                return True
            self.log("🤫 (interrumpido con una nueva orden)")
            orden = siguiente
        return True

    def loop(self, stop: threading.Event, on_wake: Optional[Callable[[], None]] = None) -> None:
        """Escucha hasta que 'stop' se active o el usuario diga «deja de escuchar»."""
        while not stop.is_set():
            self.on_state("esperando")

            def despertado() -> None:
                self.on_state("activado")
                if on_wake is not None:
                    on_wake()

            orden = self.voz.wait_for_command(stop, on_wake=despertado)
            if not orden:
                continue
            try:
                if not self.handle(orden, stop):
                    return
            except Exception as exc:  # una orden fallida no debe apagar la escucha
                logger.exception("Error atendiendo la orden de voz %r", orden)
                self.log(f"❌ {exc}")
                self.voz.say("Hubo un error con esa orden.", interruptible=False)
