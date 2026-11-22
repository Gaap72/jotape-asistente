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
import time
from pathlib import Path
from typing import Optional

from config.settings import settings

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
LOCK_FILE: Path = PROJECT_DIR / "data" / "jotape.lock"
# Códigos de salida que entiende el vigilante (supervise): con estos NO se reinicia.
EXIT_USER_QUIT: int = 0
EXIT_ALREADY_RUNNING: int = 3
NO_RESTART_CODES = (EXIT_USER_QUIT, EXIT_ALREADY_RUNNING)
MAX_RESTARTS: int = 5
RESTART_WINDOW_SECONDS: float = 600.0
RESTART_BASE_DELAY: float = 5.0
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


# Color y texto del icono según lo que esté haciendo (lo ves de reojo junto al reloj).
STATE_LOOK = {
    "esperando": ((34, 160, 90), "escuchando, di «JotaPe»"),
    "activado": ((37, 99, 235), "te escucho"),
    "pensando": ((234, 140, 20), "pensando"),
    "abriendo": ((234, 140, 20), "abriendo"),
    "dictando": ((37, 99, 235), "dictando (di «fin del dictado»)"),
    "hablando": ((130, 70, 200), "hablando (di «silencio»)"),
    "pausa": ((120, 120, 120), "en pausa"),
    "cargando": ((120, 120, 120), "cargando…"),
}
LONG_TASK_SECONDS: float = 15.0  # tareas más largas avisan con una notificación al acabar


def _icon_image(estado: str = "esperando"):
    """Círculo con «JP» del color del estado."""
    from PIL import Image, ImageDraw

    color = STATE_LOOK.get(estado, STATE_LOOK["esperando"])[0]
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=color)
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
        self.atajo = None  # acciones rápidas con Ctrl+Shift+Espacio
        self._inicio_tarea: Optional[float] = None  # para avisar al acabar tareas largas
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
    def _set_icon(self, estado: Optional[str] = None) -> None:
        if self.icon is None:
            return
        estado = "pausa" if self.pausa.is_set() else (estado or "esperando")
        try:
            self.icon.icon = _icon_image(estado)
            self.icon.title = f"JotaPe: {STATE_LOOK.get(estado, STATE_LOOK['esperando'])[1]}"
        except Exception as exc:  # el icono es un extra: nunca debe parar la escucha
            logger.debug("No se pudo actualizar el icono: %s", exc)

    def _on_state(self, estado: str) -> None:
        self._set_icon(estado)
        if estado == "pensando":
            self._inicio_tarea = time.monotonic()
        elif estado == "hablando" and self._inicio_tarea is not None:
            if time.monotonic() - self._inicio_tarea > LONG_TASK_SECONDS:
                self.notify("Tarea terminada", "JotaPe ya tiene tu respuesta.")
            self._inicio_tarea = None

    def notify(self, titulo: str, mensaje: str) -> None:
        """Notificación de Windows desde el icono de la bandeja (VOICE_NOTIFY=false la apaga)."""
        if self.icon is None or not settings.voice_notify:
            return
        try:
            self.icon.notify(mensaje, titulo)
        except Exception as exc:
            logger.debug("Sin notificación: %s", exc)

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

    def _open_app(self, icon=None, item=None) -> None:
        """La app de escritorio (core/app.py), como proceso aparte: si ya está abierta, se trae al frente."""
        from core.app import launch_detached

        try:
            launch_detached()
        except OSError as exc:
            logger.warning("No se pudo abrir la app: %s", exc)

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
            pystray.MenuItem("Abrir JotaPe (ventana)", self._open_app),
            pystray.MenuItem(lambda item: "Reanudar escucha" if self.pausa.is_set() else "Pausar escucha", self._toggle_pause, default=True),
            pystray.MenuItem("Abrir registro", self._open_log),
            pystray.MenuItem("Salir", self._quit),
        )
        self.icon = pystray.Icon("JotaPe", _icon_image("cargando"), "JotaPe: cargando…", menu)
        self.icon.run_detached()

    # ------------------------------------------------------------------ bucle
    def run(self) -> int:
        from core.agent import Agent
        from core.voice import VoiceAssistant
        from core.voice_session import VoiceSession

        instancia = SingleInstance()
        if not instancia.acquire():
            logger.warning("JotaPe ya está funcionando en segundo plano.")
            return EXIT_ALREADY_RUNNING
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

            if settings.quick_actions:
                from core.quick_actions import HOTKEY, QuickActions

                self.atajo = QuickActions(self.voz, self.agente.model, notify=self.notify)
                try:
                    self.atajo.start()
                except Exception as exc:  # sin permiso para el teclado global: sigue sin atajo
                    logger.warning("Atajo %s no disponible: %s", HOTKEY, exc)
                    self.atajo = None
            from core import timers

            def avisar_temporizador(titulo: str, mensaje: str) -> None:
                self.notify(titulo, mensaje)
                _beep(WAKE_BEEP)
                self.voz.say(mensaje, interruptible=False)

            timers.set_notifier(avisar_temporizador)
            from core.reminders import start_scheduler

            start_scheduler()
            self.notify(f"{nombre} listo", f"Di «{nombre}» o «JP». Ctrl+Shift+Espacio sobre un texto seleccionado.")
            sesion = VoiceSession(
                self.voz,
                run_agent=self._run_agent,
                log=lambda texto: logger.info("%s", texto),
                on_state=self._on_state,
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
        except Exception as exc:
            logger.exception("El modo segundo plano se detuvo por un error.")
            self.notify("JotaPe se detuvo", f"Error: {exc}. Mira el registro desde el icono.")
            return 2
        finally:
            if self.atajo is not None:
                self.atajo.stop()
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


def supervise(run_child, sleep=time.sleep, clock=time.monotonic) -> int:
    """
    Vigilante: ejecuta el asistente (run_child() -> código de salida) y lo reinicia si se cae.
    No reinicia si el usuario lo cerró (0) o ya había otro funcionando (3). Si se cae más de
    MAX_RESTARTS veces en RESTART_WINDOW_SECONDS, se rinde para no quedarse en bucle.
    """
    caidas: list = []
    while True:
        codigo = run_child()
        if codigo in NO_RESTART_CODES:
            return codigo
        ahora = clock()
        caidas = [t for t in caidas if ahora - t < RESTART_WINDOW_SECONDS] + [ahora]
        if len(caidas) > MAX_RESTARTS:
            logger.error("JotaPe se cayó %d veces en %.0f min: no se reinicia más. Mira el registro.",
                         len(caidas), RESTART_WINDOW_SECONDS / 60)
            return codigo
        espera = RESTART_BASE_DELAY * len(caidas)
        logger.warning("JotaPe se detuvo (código %s); reinicio %d en %.0f s.", codigo, len(caidas), espera)
        sleep(espera)
