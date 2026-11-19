"""
Modo segundo plano (core/background.py): JotaPe siempre listo, sin ventana.

- Escucha continuamente; al oír «JotaPe» o «JP» suena un pitido y atiende la orden.
- Icono en la bandeja (junto al reloj): Pausar/Reanudar, Abrir registro, Salir.
- Solo una copia a la vez (dos copias se pelearían por el micrófono).
- Los permisos de acciones de riesgo se piden por voz.

Se lanza con JotaPe.pyw (sin consola) o con `python main.py --fondo`.
"""

import asyncio
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Optional

from config.settings import settings

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
LOCK_FILE: Path = PROJECT_DIR / "data" / "jotape.lock"
WAKE_BEEP = (880, 120)  # Hz, ms
PAUSE_BEEP = (440, 150)


def _beep(tono) -> None:
    try:
        import winsound

        winsound.Beep(*tono)
    except Exception:
        pass


class SingleInstance:
    """Bloqueo de archivo: si ya hay un JotaPe en segundo plano, el segundo no arranca."""

    def __init__(self, path: Path = LOCK_FILE) -> None:
        self.path = path
        self._f = None

    def acquire(self) -> bool:
        import msvcrt

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "a+")
        try:
            msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            self._f.close()
            self._f = None
            return False

    def release(self) -> None:
        if self._f is not None:
            import msvcrt

            try:
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self._f.close()
            self._f = None


def _icon_image(activo: bool):
    """Círculo con «JP»: verde escuchando, gris en pausa."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(34, 160, 90) if activo else (120, 120, 120))
    d.text((17, 22), "JP", fill="white")
    return img


class BackgroundAssistant:
    def __init__(self) -> None:
        self.pausa = threading.Event()  # activo = en pausa
        self.salir = threading.Event()
        self.stop_escucha = threading.Event()
        self.icon = None
        self.voz = None
        self.agente = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    # ------------------------------------------------------------------ agente
    def _run_agent(self, texto: str) -> str:
        async def turno() -> str:
            respuesta = ""
            async for evento in self.agente.run(texto):
                if evento["type"] == "final":
                    respuesta = evento["message"]
                elif evento["type"] == "error":
                    respuesta = "Hubo un error: " + evento["message"]
                elif evento["type"] == "tool_call":
                    logger.info("Herramienta: %s %s", evento["tool"], evento["arguments"])
            return respuesta

        return self.loop.run_until_complete(turno())

    def _preguntar_por_voz(self, herramienta: str, accion: str) -> bool:
        _beep(WAKE_BEEP)
        return self.voz.confirm(accion, stop=self.stop_escucha)

    # ------------------------------------------------------------------ bandeja
    def _set_icon(self) -> None:
        if self.icon is not None:
            activo = not self.pausa.is_set()
            self.icon.icon = _icon_image(activo)
            self.icon.title = f"JotaPe: {'escuchando' if activo else 'en pausa'}"

    def _toggle_pause(self, icon=None, item=None) -> None:
        if self.pausa.is_set():
            self.pausa.clear()
            self.stop_escucha = threading.Event()
        else:
            self.pausa.set()
            self.stop_escucha.set()
            if self.voz is not None:
                self.voz.tts.stop()
        _beep(PAUSE_BEEP)
        self._set_icon()

    def _open_log(self, icon=None, item=None) -> None:
        from core.logging_setup import LOG_FILE

        os.startfile(str(LOG_FILE))  # type: ignore[attr-defined]

    def _quit(self, icon=None, item=None) -> None:
        self.salir.set()
        self.stop_escucha.set()
        if self.voz is not None:
            self.voz.tts.stop()
        if self.icon is not None:
            self.icon.stop()

    def _start_tray(self) -> None:
        try:
            import pystray
        except ImportError:
            logger.warning("pystray no está instalado: sin icono en la bandeja.")
            return
        menu = pystray.Menu(
            pystray.MenuItem(lambda item: "Reanudar escucha" if self.pausa.is_set() else "Pausar escucha", self._toggle_pause, default=True),
            pystray.MenuItem("Abrir registro", self._open_log),
            pystray.MenuItem("Salir", self._quit),
        )
        self.icon = pystray.Icon("JotaPe", _icon_image(True), "JotaPe: cargando…", menu)
        self.icon.run_detached()

    # ------------------------------------------------------------------ bucle
    def run(self) -> int:
        from core.agent import Agent
        from core.voice import VoiceAssistant
        from core.voice_session import VoiceSession

        instancia = SingleInstance()
        if not instancia.acquire():
            logger.warning("JotaPe ya está funcionando en segundo plano.")
            return 1
        try:
            self._start_tray()
            self.loop = asyncio.new_event_loop()
            self.agente = Agent(ask_user=self._preguntar_por_voz)
            self.voz = VoiceAssistant()
            self.voz.prepare()
            self._set_icon()
            nombre = settings.voice_wake_word
            logger.info("JotaPe en segundo plano: listo (modelo %s).", self.agente.model)
            self.voz.say(f"{nombre} listo. Llámame cuando me necesites.", interruptible=False)

            sesion = VoiceSession(
                self.voz,
                run_agent=self._run_agent,
                log=lambda texto: logger.info("%s", texto),
            )
            while not self.salir.is_set():
                if self.pausa.is_set():
                    self.salir.wait(0.5)
                    continue
                sesion.loop(self.stop_escucha, on_wake=lambda: _beep(WAKE_BEEP))
                if not self.stop_escucha.is_set() and not self.salir.is_set():
                    # «deja de escuchar» en segundo plano = pausa (se reanuda desde el icono o reiniciando).
                    self._toggle_pause()
            return 0
        except Exception:
            logger.exception("El modo segundo plano se detuvo por un error.")
            return 2
        finally:
            if self.icon is not None:
                self.icon.stop()
            if self.loop is not None and self.agente is not None:
                self.loop.run_until_complete(self.agente.client.close())
                self.loop.close()
            instancia.release()


def run_background() -> int:
    # Sin consola (pythonw), stdout/stderr no existen: algunas librerías escriben en ellos.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    return BackgroundAssistant().run()
