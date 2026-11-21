"""
Punto de Entrada Principal (main.py).
Consola interactiva (CLI) para conversar con el agente, inspeccionar herramientas,
recargar extensiones en caliente y probar su ejecución. Con '--gui' abre la ventana.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from typing import Any, Dict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Las rutas relativas («la carpeta tools») se resuelven siempre desde el proyecto, igual que
# con JotaPe.pyw, lo lances desde donde lo lances.
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# Si la salida va a un archivo o a otro programa, Windows usa cp1252 y el primer emoji
# hace caer el programa: se fuerza UTF-8 (lo que no se pueda mostrar se sustituye).
for _flujo in (sys.stdout, sys.stderr):
    if _flujo is not None and hasattr(_flujo, "reconfigure"):
        try:
            _flujo.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

from config.settings import settings
from core.history import get_history
from core.memory import get_memory

# Comandos interactivos de consola
CMD_EXIT_SET = frozenset({"/salir", "/exit", "salir", "exit", "quit"})
CMD_TOOLS: str = "/tools"
CMD_DOCS: str = "/docs"
CMD_RELOAD: str = "/reload"
CMD_CLEAR: str = "/clear"
CMD_HELP: str = "/ayuda"
CMD_MEMORY: str = "/memoria"
CMD_FORGET: str = "/olvidar"
CMD_HISTORY: str = "/historial"
CMD_OPEN: str = "/abrir"
CMD_VOICE: str = "/voz"
CMD_LISTEN: str = "/escuchar"
CMD_VOCAB: str = "/vocabulario"
OPEN_PREVIEW_MESSAGES: int = 6
PREVIEW_CHARS: int = 220


def _comando_memoria(consulta: str) -> None:
    entradas = get_memory().search(consulta)
    if not entradas:
        print("🧠 No hay recuerdos" + (f" que coincidan con '{consulta}'." if consulta else " todavía.") + "\n")
        return
    print()
    for e in entradas:
        print(f"  [{e.id}] ({e.categoria}) {e.texto}   · {e.actualizado}")
    print()


def _comando_olvidar(argumento: str) -> None:
    try:
        eliminado = get_memory().remove(int(argumento))
    except ValueError:
        print("Uso: /olvidar N  (N es el número que muestra /memoria)\n")
        return
    print(f"🗑️  Olvidado: {eliminado.texto}\n" if eliminado else f"No existe el recuerdo [{argumento}].\n")


def _comando_historial(consulta: str) -> None:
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


def _comando_abrir(agente: Any, chat_id: str) -> None:
    if not chat_id:
        print("Uso: /abrir <id>  (los ids salen en /historial)\n")
        return
    try:
        agente.open_chat(chat_id)
    except (FileNotFoundError, ValueError) as exc:
        print(f"❌ {exc}\n")
        return
    visibles = [m for m in agente.context.get_history() if m["role"] in ("user", "assistant") and m.get("content")]
    print(f"\n📂 Chat {chat_id} abierto ({len(visibles)} mensajes). Últimos:")
    for m in visibles[-OPEN_PREVIEW_MESSAGES:]:
        quien = "👤" if m["role"] == "user" else "🤖"
        texto = " ".join(m["content"].split())
        print(f"  {quien} {texto[:200]}{'…' if len(texto) > 200 else ''}")
    print()


def _imprimir_estado(agente: Any) -> None:
    """Muestra modelo, herramientas cargadas y advertencias."""
    reporte = agente.load_report
    print("\n" + "=" * 72)
    print("🤖 AGENTE DE IA")
    print("=" * 72)
    print(f"🧠 Modelo       : {agente.model} ({agente.base_url})")
    print(f"🛠️  Herramientas : {len(agente.get_tools())} "
          f"({len(reporte.loaded_extensions)} extensiones de {agente.extension_loader.extensions_dir})")
    for ext in reporte.loaded_extensions:
        print(f"   • {ext.tool_name} [{ext.folder_name}] -> {ext.description}")
    for carpeta, motivo in reporte.failed_extensions.items():
        print(f"   ⚠️  {carpeta}: {motivo}")
    print(f"🔒 Escritura solo en : {'; '.join(settings.allowed_dirs)}")
    print(f"   Confirmar acciones: {'sí' if settings.confirm_actions else 'NO (CONFIRM_ACTIONS=false)'}")
    for error in settings.validate():
        print(f"⚠️  Configuración: {error}")
    print("-" * 72)
    print(f"🧠 Memoria      : {len(get_memory().all())} recuerdos ({get_memory().path})")
    print("Comandos: /voz | /escuchar | /historial | /abrir id | /memoria | /olvidar N | /tools | /docs | /reload | /clear | /ayuda | /salir   (Ctrl+C cancela)")
    print("=" * 72 + "\n")


def _vista_previa(datos: Dict[str, Any]) -> str:
    texto = json.dumps(datos, ensure_ascii=False, default=str)
    return texto if len(texto) <= PREVIEW_CHARS else texto[:PREVIEW_CHARS] + "... (truncado)"


def _preguntar_consola(herramienta: str, accion: str) -> bool:
    """Pide permiso en la consola antes de una acción de riesgo."""
    print(f"\n  ⚠️  [{herramienta}] {accion}")
    while True:
        try:
            resp = input("     ¿Permitir? (s/n) > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        if resp in ("s", "si", "sí", "y", "yes"):
            return True
        if resp in ("n", "no", ""):
            return False


async def _ejecutar_turno(agente: Any, entrada: str) -> str:
    """Muestra el turno en consola y devuelve la respuesta final (para poder leerla en voz alta)."""
    escribiendo = False  # True mientras se imprime una respuesta en streaming
    respuesta = ""

    def cerrar_linea() -> None:
        nonlocal escribiendo
        if escribiendo:
            print("\n")
            escribiendo = False

    async for evento in agente.run(entrada):
        tipo = evento["type"]
        if tipo == "delta":
            if not escribiendo:
                print("\n🤖 Agente > ", end="", flush=True)
                escribiendo = True
            print(evento["text"], end="", flush=True)
        elif tipo == "tool_call":
            cerrar_linea()
            args = json.dumps(evento["arguments"], ensure_ascii=False)
            print(f"\n  🔧 {evento['tool']} {args}")
        elif tipo == "tool_result":
            icono = "❌" if "error" in evento["result"] else "✅"
            print(f"  {icono} {_vista_previa(evento['result'])}")
        elif tipo == "final":
            respuesta = evento["message"]
            if escribiendo:
                cerrar_linea()
            elif evento["message"]:
                print(f"\n🤖 Agente > {evento['message']}\n")
        elif tipo == "error":
            cerrar_linea()
            print(f"\n❌ {evento['message']}\n")
            respuesta = "Hubo un error: " + evento["message"]
        elif tipo == "cancelled":
            cerrar_linea()
            print("\n⚠️  Cancelado.\n")
    return respuesta


# ------------------------------------------------------------------------ voz
def _crear_voz() -> Any:
    """Carga micrófono, Whisper y Piper (la primera vez tarda unos segundos)."""
    from core.voice import VoiceAssistant

    print("🎙️  Preparando la voz (cargando modelos y midiendo el ruido; guarda silencio un momento)...")
    voz = VoiceAssistant()
    voz.prepare()
    return voz


def _comando_voz(agente: Any, loop: asyncio.AbstractEventLoop, voz: Any) -> None:
    """Dicta una sola frase y la envía; la respuesta se lee en voz alta."""
    print("🎤 Habla ahora...")
    texto = voz.hear(start_timeout=8.0)
    if not texto:
        print("🎤 No oí nada.\n")
        return
    import threading

    from core.voice_session import VoiceSession

    sesion = VoiceSession(voz, run_agent=lambda t: loop.run_until_complete(_ejecutar_turno(agente, t)))
    sesion.handle(texto, threading.Event())


def _modo_escucha(agente: Any, loop: asyncio.AbstractEventLoop, voz: Any) -> None:
    """Manos libres: espera a oír «JotaPe», ejecuta la orden y responde hablando. Ctrl+C vuelve al teclado."""
    import threading

    from core.voice_session import VoiceSession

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
    sesion = VoiceSession(voz, run_agent=lambda t: loop.run_until_complete(_ejecutar_turno(agente, t)))
    try:
        sesion.loop(stop, on_wake=lambda: print("🔔 ¡Te escucho!"))
    except KeyboardInterrupt:
        stop.set()
        voz.tts.stop()
    finally:
        agente.tool_executor.ask_user = preguntar_teclado
    print("\n⌨️  Modo teclado.\n")


def ejecutar_consola_interactiva(iniciar_escuchando: bool = False) -> None:
    from core.agent import Agent

    agente = Agent(ask_user=_preguntar_consola)
    from core.reminders import start_scheduler

    start_scheduler()  # recordatorios: avisa aunque estés en la consola
    _imprimir_estado(agente)
    # Un único event loop para toda la sesión (el cliente async queda ligado a él).
    loop = asyncio.new_event_loop()
    voz = None

    def obtener_voz() -> Any:
        nonlocal voz
        if voz is None:
            try:
                voz = _crear_voz()
            except Exception as exc:  # micrófono ausente, modelos sin descargar...
                print(f"❌ La voz no está disponible: {exc}\n")
                logging.getLogger(__name__).warning("Voz no disponible", exc_info=True)
                return None
        return voz

    try:
        if iniciar_escuchando and obtener_voz():
            _modo_escucha(agente, loop, voz)
        while True:
            try:
                entrada = input("👤 Usuario > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n👋 Cerrando sesión del agente.")
                break

            if not entrada:
                continue

            comando = entrada.lower()
            if comando in CMD_EXIT_SET:
                print("👋 ¡Hasta luego!")
                break
            if comando == CMD_HELP:
                print(
                    "\n  /tools  - Lista las herramientas activas.\n"
                    "  /docs   - Muestra el System Prompt con los docs.md.\n"
                    "  /reload - Re-escanea extensions/ en caliente.\n"
                    "  /clear  - Empieza una conversación nueva.\n"
                    "  /memoria [texto] - Lista los recuerdos (o busca entre ellos).\n"
                    "  /olvidar N       - Borra el recuerdo número N.\n"
                    "  /historial [texto] - Lista los chats anteriores (o busca en ellos).\n"
                    "  /abrir <id>        - Reabre un chat anterior para continuarlo.\n"
                    "  /voz      - Dicta una frase por el micrófono; la respuesta se lee en voz alta.\n"
                    f"  /escuchar - Manos libres: se activa al decir «{settings.voice_wake_word}» (Ctrl+C para salir).\n"
                    "  /vocabulario [palabra] - Enseña a la voz una palabra (nombres, proyectos, términos).\n"
                    "  /salir  - Termina la ejecución.\n"
                )
                continue
            if comando == CMD_TOOLS:
                for t in agente.get_tools():
                    fn = t["function"]
                    print(f"  • {fn['name']}: {fn['description']}")
                print()
                continue
            if comando == CMD_DOCS:
                print("\n" + "-" * 60 + "\n" + agente.get_system_prompt() + "\n" + "-" * 60 + "\n")
                continue
            if comando == CMD_RELOAD:
                agente.reload_extensions()
                print("\n🔄 Extensiones recargadas.")
                _imprimir_estado(agente)
                continue
            if comando == CMD_CLEAR:
                agente.reset()
                print("🧹 Conversación nueva (la anterior quedó en /historial).\n")
                continue
            if comando == CMD_MEMORY or comando.startswith(CMD_MEMORY + " "):
                _comando_memoria(entrada[len(CMD_MEMORY):].strip())
                continue
            if comando == CMD_HISTORY or comando.startswith(CMD_HISTORY + " "):
                _comando_historial(entrada[len(CMD_HISTORY):].strip())
                continue
            if comando.startswith(CMD_OPEN):
                _comando_abrir(agente, entrada[len(CMD_OPEN):].strip())
                continue
            if comando.startswith(CMD_FORGET):
                _comando_olvidar(entrada[len(CMD_FORGET):].strip())
                continue
            if comando == CMD_VOCAB or comando.startswith(CMD_VOCAB + " "):
                from core.vocabulary import add_user_word, user_words

                palabra = entrada[len(CMD_VOCAB):].strip()
                if palabra:
                    nueva = add_user_word(palabra)
                    print(f"📖 {'Añadida' if nueva else 'Ya estaba'}: {palabra}\n")
                    if voz is not None:
                        voz.stt.refresh_vocabulary()
                else:
                    print("📖 Tus palabras: " + (", ".join(user_words()) or "(ninguna; añade con /vocabulario palabra)") + "\n")
                continue
            if comando == CMD_VOICE:
                if obtener_voz():
                    try:
                        _comando_voz(agente, loop, voz)
                    except KeyboardInterrupt:
                        voz.tts.stop()
                        print("\n⚠️  Cancelado.\n")
                continue
            if comando == CMD_LISTEN:
                if obtener_voz():
                    _modo_escucha(agente, loop, voz)
                continue

            try:
                loop.run_until_complete(_ejecutar_turno(agente, entrada))
            except KeyboardInterrupt:
                agente.cancel()
                print("\n⚠️  Turno cancelado.\n")
    finally:
        loop.run_until_complete(agente.client.close())
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Agente de IA local con herramientas y extensiones.")
    parser.add_argument("--gui", action="store_true", help="Inicia la interfaz gráfica Tkinter.")
    parser.add_argument(
        "--voz", action="store_true",
        help=f"Arranca en modo manos libres: se activa diciendo «{settings.voice_wake_word}».",
    )
    parser.add_argument(
        "--fondo", action="store_true",
        help="Segundo plano: icono junto al reloj, siempre escuchando (como JotaPe.pyw pero con consola).",
    )
    parser.add_argument("--web", action="store_true", help="Abre la interfaz web local en el navegador (http://127.0.0.1:8765).")
    parser.add_argument("--diagnostico", action="store_true", help="Revisa que todo esté listo en este equipo y dice cómo arreglarlo.")
    parser.add_argument("--no-abrir", action="store_true", help="Con --web: no abrir el navegador automáticamente.")
    args = parser.parse_args()

    from core.logging_setup import setup_logging

    ruta_log = setup_logging()
    modo = "segundo plano" if args.fondo else "web" if args.web else "GUI" if args.gui else "consola"
    logging.getLogger(__name__).info("=== Inicio (%s) ===", modo)
    print(f"📝 Log: {ruta_log}")

    if args.diagnostico:
        from core.diagnostics import print_report

        sys.exit(0 if print_report() else 1)
    if args.fondo:
        from core.background import run_background

        print(f"🎧 JotaPe en segundo plano: di «{settings.voice_wake_word}» o «JP». Icono junto al reloj para pausar o salir.")
        sys.exit(run_background())
    if args.web:
        from web.server import run_web

        run_web(open_browser=not args.no_abrir)
        return
    if args.gui:
        from gui.app import main as gui_main

        gui_main()
    else:
        ejecutar_consola_interactiva(iniciar_escuchando=args.voz)


if __name__ == "__main__":
    main()
