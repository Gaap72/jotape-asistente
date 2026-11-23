"""
Interfaz web local de JotaPe (web/server.py): `python main.py --web` y se abre el navegador.

- Chat con la respuesta en vivo (Server-Sent Events), herramientas visibles y permisos en un diálogo.
- Historial (buscar, reabrir, borrar) y memoria (ver, olvidar) en el lateral.

Seguridad: solo escucha en 127.0.0.1; toda petición que cambia algo exige la cabecera
X-JotaPe (una web ajena abierta en el navegador no puede enviarla sin permiso CORS, que
no se da) y el Host debe ser local (evita el «DNS rebinding»).
"""

import asyncio
import json
import logging
import queue
import threading
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, Optional

from flask import Flask, Response, abort, jsonify, request, send_from_directory

from config.settings import settings
from core.history import get_history
from core.memory import get_memory

logger = logging.getLogger(__name__)

STATIC_DIR: Path = Path(__file__).resolve().parent / "static"
HOST: str = "127.0.0.1"
DEFAULT_PORT: int = 8765
CONFIRM_TIMEOUT_SECONDS: float = 180.0
ALLOWED_HOSTS = ("127.0.0.1", "localhost")
GUARD_HEADER = "X-JotaPe"
MAX_AUDIO_BYTES: int = 10 * 1024 * 1024  # ~10 min de audio comprimido


class WebSession:
    """Un agente con su propio event loop en un hilo; la web le habla desde los hilos de Flask."""

    def __init__(self, agent_factory=None) -> None:
        from core.agent import Agent

        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="jotape-web-loop").start()
        self.agent = (agent_factory or Agent)(ask_user=self._ask_user)
        self._stream: Optional["queue.Queue[Optional[Dict[str, Any]]]"] = None
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._busy = threading.Lock()
        self._stt = None  # Whisper y Piper se cargan al primer uso del micrófono / la voz
        self._tts = None
        self._voice_lock = threading.Lock()

    # ------------------------------------------------------------------ voz
    def transcribe(self, audio_bytes: bytes) -> str:
        """Audio grabado en el navegador (webm/ogg/wav) -> texto, con Whisper en este equipo."""
        from core.voice import SpeechToText

        with self._voice_lock:
            if self._stt is None:
                self._stt = SpeechToText()
        return self._stt.transcribe(decode_audio_bytes(audio_bytes))

    def speak(self, texto: str) -> None:
        """Lee la respuesta por los altavoces de este equipo (en segundo plano)."""
        from core.voice import TextToSpeech

        with self._voice_lock:
            if self._tts is None:
                self._tts = TextToSpeech()
            tts = self._tts
        tts.stop()
        threading.Thread(target=tts.speak, args=(texto,), daemon=True).start()

    def stop_speaking(self) -> None:
        if self._tts is not None:
            self._tts.stop()

    # ------------------------------------------------------------- permisos
    def _ask_user(self, herramienta: str, accion: str) -> "asyncio.Future[bool]":
        """El agente pide permiso: se manda al navegador y se espera su respuesta."""
        import concurrent.futures

        futuro: "concurrent.futures.Future[bool]" = concurrent.futures.Future()
        ident = uuid.uuid4().hex[:12]
        self._pending[ident] = {"future": futuro}
        if self._stream is not None:
            self._stream.put({"type": "confirm", "id": ident, "tool": herramienta, "action": accion})
        else:
            futuro.set_result(False)

        def caducar() -> None:
            if not futuro.done():
                futuro.set_result(False)
                self._pending.pop(ident, None)

        threading.Timer(CONFIRM_TIMEOUT_SECONDS, caducar).start()
        return asyncio.wrap_future(futuro)

    def answer(self, ident: str, ok: bool) -> bool:
        pendiente = self._pending.pop(ident, None)
        if pendiente is None or pendiente["future"].done():
            return False
        pendiente["future"].set_result(bool(ok))
        return True

    # ----------------------------------------------------------------- chat
    def chat(self, texto: str):
        """Generador de eventos SSE para un turno. Solo un turno a la vez."""
        if not self._busy.acquire(blocking=False):
            yield _sse({"type": "error", "message": "Ya estoy respondiendo otra petición."})
            return
        cola: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self._stream = cola

        async def turno() -> None:
            try:
                async for evento in self.agent.run(texto):
                    cola.put(evento)
            except Exception as exc:
                logger.exception("Error en el turno web")
                cola.put({"type": "error", "message": str(exc)})
            finally:
                cola.put(None)

        asyncio.run_coroutine_threadsafe(turno(), self.loop)
        try:
            while True:
                evento = cola.get()
                if evento is None:
                    break
                yield _sse(evento)
            yield _sse({"type": "status", **self.status()})
        finally:
            self._stream = None
            for ident in list(self._pending):  # navegador cerrado a medio permiso = «no»
                self.answer(ident, False)
            self._busy.release()

    def status(self) -> Dict[str, Any]:
        uso = self.agent.get_context().get_token_usage()
        return {
            "model": self.agent.model,
            "tokens": uso["used"],
            "max_tokens": uso["max"],
            "chat_id": self.agent.session_id,
            "busy": self._busy.locked(),
        }


def decode_audio_bytes(audio_bytes: bytes):
    """
    Audio del navegador (webm/opus, ogg, wav…) -> float32 mono a 16 kHz para Whisper.
    Se usa PyAV directamente: faster_whisper.decode_audio falla con PyAV 19
    («open() got an unexpected keyword argument 'metadata_errors'»).
    """
    import io

    import av
    import numpy as np

    from core.voice import SAMPLE_RATE

    trozos = []
    with av.open(io.BytesIO(audio_bytes)) as contenedor:
        remuestreo = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for marco in contenedor.decode(audio=0):
            for salida in remuestreo.resample(marco):
                trozos.append(salida.to_ndarray().reshape(-1))
        for salida in remuestreo.resample(None):  # lo que quede en el búfer
            trozos.append(salida.to_ndarray().reshape(-1))
    if not trozos:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(trozos).astype(np.float32) / 32768.0


def _sse(datos: Dict[str, Any]) -> str:
    return f"data: {json.dumps(datos, ensure_ascii=False, default=str)}\n\n"


def create_app(session: Optional[WebSession] = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["JSON_AS_ASCII"] = False
    web = session or WebSession()
    app.config["session"] = web

    @app.before_request
    def proteger() -> None:
        host = (request.host or "").split(":")[0]
        if host not in ALLOWED_HOSTS:
            abort(403)
        if request.method in ("POST", "DELETE", "PUT") and request.headers.get(GUARD_HEADER) != "1":
            abort(403)

    @app.after_request
    def cabeceras(resp: Response) -> Response:
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def index():
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/favicon.ico")
    def favicon():
        return send_from_directory(STATIC_DIR, "jotape.ico")

    @app.get("/static/<path:nombre>")
    def estaticos(nombre: str):
        return send_from_directory(STATIC_DIR, nombre)

    @app.get("/api/estado")
    def estado():
        return jsonify({**web.status(), "wake_word": settings.voice_wake_word})

    @app.get("/api/conversacion")
    def conversacion():
        mensajes = [
            {"role": m["role"], "content": m.get("content") or ""}
            for m in web.agent.get_context().get_history()
            if m["role"] in ("user", "assistant") and m.get("content")
        ]
        return jsonify(mensajes)

    @app.post("/api/chat")
    def chat():
        texto = str((request.get_json(silent=True) or {}).get("texto", "")).strip()
        if not texto:
            abort(400)
        return Response(web.chat(texto), mimetype="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/voz")
    def voz():
        datos = request.get_data(cache=False)
        if not datos or len(datos) > MAX_AUDIO_BYTES:
            return jsonify({"ok": False, "error": "Audio vacío o demasiado largo."}), 400
        try:
            texto = web.transcribe(datos)
        except Exception as exc:
            logger.exception("No se pudo transcribir el audio de la web")
            return jsonify({"ok": False, "error": f"No pude entender el audio: {exc}"}), 500
        return jsonify({"ok": True, "texto": texto})

    @app.post("/api/hablar")
    def hablar():
        texto = str((request.get_json(silent=True) or {}).get("texto", "")).strip()
        if texto:
            web.speak(texto)
        return jsonify({"ok": True})

    @app.post("/api/callar")
    def callar():
        web.stop_speaking()
        return jsonify({"ok": True})

    @app.post("/api/confirmar")
    def confirmar():
        datos = request.get_json(silent=True) or {}
        return jsonify({"ok": web.answer(str(datos.get("id", "")), bool(datos.get("permitir")))})

    @app.post("/api/cancelar")
    def cancelar():
        web.agent.cancel()
        return jsonify({"ok": True})

    @app.post("/api/nuevo")
    def nuevo():
        if web._busy.locked():
            return jsonify({"ok": False, "error": "Espera a que termine la respuesta."}), 409
        web.agent.reset()
        return jsonify({"ok": True, **web.status()})

    @app.get("/api/historial")
    def historial():
        consulta = request.args.get("q", "").strip()
        if consulta:
            vistos, salida = set(), []
            for c in get_history().search(consulta, limit=60):
                if c.chat.id not in vistos:
                    vistos.add(c.chat.id)
                    salida.append({"id": c.chat.id, "titulo": c.chat.titulo, "fecha": c.chat.actualizado, "fragmento": c.fragmento})
            return jsonify(salida)
        return jsonify([
            {"id": c.id, "titulo": c.titulo, "fecha": c.actualizado, "mensajes": c.mensajes}
            for c in get_history().list_chats(limit=200)
        ])

    @app.post("/api/historial/<chat_id>/abrir")
    def abrir(chat_id: str):
        if web._busy.locked():
            return jsonify({"ok": False, "error": "Espera a que termine la respuesta."}), 409
        try:
            web.agent.open_chat(chat_id)
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404
        return jsonify({"ok": True})

    @app.delete("/api/historial/<chat_id>")
    def borrar_chat(chat_id: str):
        try:
            return jsonify({"ok": get_history().delete(chat_id)})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.get("/api/memoria")
    def memoria():
        return jsonify([{"id": e.id, "texto": e.texto, "categoria": e.categoria, "fecha": e.actualizado}
                        for e in get_memory().all()])

    @app.delete("/api/memoria/<int:entrada_id>")
    def olvidar(entrada_id: int):
        return jsonify({"ok": get_memory().remove(entrada_id) is not None})

    # ---------------------------------------------------------------- panel
    @app.get("/api/panel")
    def panel():
        """Lo que JotaPe hace por su cuenta: tareas, vigilancias, recordatorios y avisos recientes."""
        from core import jobs, reminders, watchers

        desde = request.args.get("avisos_desde", type=int, default=0)
        return jsonify({
            "tareas": [{"id": t.id, "comando": t.comando, "carpeta": t.carpeta, "estado": t.estado(), "activa": t.activa,
                        "ok": t.codigo == 0} for t in reversed(jobs.list_jobs())],
            "vigilancias": [{"id": v.id, "tipo": v.tipo, "descripcion": v.descripcion(), "ultima": v.ultima}
                            for v in watchers.all_watches()],
            "recordatorios": [{"id": r.id, "cuando": r.cuando, "descripcion": r.descripcion(), "texto": r.texto,
                               "repite": bool(r.repetir)} for r in reminders.pending()],
            "avisos": [a for a in list(NOTICES) if a["id"] > desde],
        })

    @app.get("/api/tareas/<int:ident>")
    def tarea(ident: int):
        from core import jobs

        try:
            t = jobs.get_job(ident)
        except LookupError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404
        return jsonify({"ok": True, "id": t.id, "comando": t.comando, "carpeta": t.carpeta, "estado": t.estado(),
                        "activa": t.activa, "salida": jobs.read_output(t, 20000)})

    @app.post("/api/tareas/<int:ident>/detener")
    def detener(ident: int):
        from core import jobs

        try:
            return jsonify({"ok": True, "estado": jobs.stop_job(ident).estado()})
        except LookupError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.get("/api/aprendido")
    def aprendido():
        """Atajos de la memoria de tareas, apps aprendidas y estado del índice de archivos."""
        from core import file_index, task_memory

        datos = task_memory.list_learned()
        return jsonify({"atajos": datos["atajos"][:50], "alias_apps": datos["alias_apps"],
                        "memoria_activa": settings.task_memory,
                        "indice": file_index.stats() if settings.file_index else {"listo": False, "apagado": True}})

    @app.delete("/api/aprendido/<int:ident>")
    def olvidar_atajo(ident: int):
        from core import task_memory

        n = task_memory.forget(ident)
        return jsonify({"ok": bool(n)}), (200 if n else 404)

    @app.delete("/api/aprendido/app/<path:alias>")
    def olvidar_alias(alias: str):
        from core import task_memory

        n = task_memory.forget(alias=alias)
        return jsonify({"ok": bool(n)}), (200 if n else 404)

    @app.post("/api/indice/actualizar")
    def actualizar_indice():
        from core import file_index

        if not settings.file_index:
            return jsonify({"ok": False, "error": "El índice está apagado (FILE_INDEX=false)."}), 400
        threading.Thread(target=file_index.update, name="indice-manual", daemon=True).start()
        return jsonify({"ok": True})

    @app.delete("/api/vigilancias/<int:ident>")
    def quitar_vigilancia(ident: int):
        from core import watchers

        try:
            return jsonify({"ok": True, "quitada": watchers.delete_watch(ident).descripcion()})
        except LookupError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.delete("/api/recordatorios/<int:ident>")
    def borrar_recordatorio(ident: int):
        from core import reminders

        try:
            return jsonify({"ok": True, "borrado": reminders.delete_reminder(ident).texto})
        except LookupError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.get("/api/uso")
    def uso():
        from core import usage

        return jsonify(usage.summary(dias=max(1, min(request.args.get("dias", type=int, default=7), 90))))

    @app.get("/api/proyectos")
    def proyectos():
        from core import projects

        return jsonify([projects.as_dict(p) for p in projects.list_projects()])

    @app.post("/api/proyectos/abrir")
    def abrir_proyecto():
        """Abre la carpeta de un proyecto (en el Explorador o en una app). Solo proyectos detectados."""
        import os

        from core import desktop, projects

        datos = request.get_json(silent=True) or {}
        ruta = str(datos.get("ruta", ""))
        if ruta not in {p.ruta for p in projects.list_projects()}:
            return jsonify({"ok": False, "error": "Ese proyecto no está entre los detectados."}), 400
        try:
            if datos.get("app"):
                nombre, _ = desktop.open_in_app(ruta, str(datos["app"]))
                return jsonify({"ok": True, "abierto_en": nombre})
            os.startfile(ruta)  # type: ignore[attr-defined]
            return jsonify({"ok": True, "abierto_en": "Explorador"})
        except (LookupError, OSError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    return app


# Avisos recientes (tareas terminadas, vigilancias, recordatorios, temporizadores) para que la
# interfaz los muestre: además del aviso de Windows de siempre, salen dentro de la ventana.
NOTICES: "deque[Dict[str, Any]]" = deque(maxlen=50)
_notice_ids = iter(range(1, 10**9))


def install_notice_feed() -> None:
    """Hace que cada aviso de JotaPe quede también en NOTICES (una vez por proceso)."""
    from datetime import datetime

    from core import timers

    if getattr(timers._notifier, "_jotape_feed", False):
        return
    original = timers._notifier

    def avisar(titulo: str, mensaje: str) -> None:
        NOTICES.append({"id": next(_notice_ids), "titulo": titulo, "mensaje": mensaje, "hora": datetime.now().strftime("%H:%M")})
        original(titulo, mensaje)

    avisar._jotape_feed = True  # type: ignore[attr-defined]
    timers.set_notifier(avisar)


def run_web(port: int = DEFAULT_PORT, open_browser: bool = True) -> None:
    from core.reminders import start_scheduler

    app = create_app()
    install_notice_feed()
    start_scheduler()
    url = f"http://{HOST}:{port}/"
    if open_browser:
        import webbrowser

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"🌐 JotaPe en {url}  (Ctrl+C para cerrar)")
    app.run(host=HOST, port=port, threaded=True, use_reloader=False)
