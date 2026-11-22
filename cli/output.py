"""Lo que la consola muestra: turnos en streaming, permisos y el resumen de arranque."""

import json
from typing import Any, Dict

from config.settings import settings
from core.memory import get_memory

PREVIEW_CHARS: int = 220
YES = ("s", "si", "sí", "y", "yes")
NO = ("n", "no", "")


def vista_previa(datos: Dict[str, Any]) -> str:
    texto = json.dumps(datos, ensure_ascii=False, default=str)
    return texto if len(texto) <= PREVIEW_CHARS else texto[:PREVIEW_CHARS] + "... (truncado)"


def preguntar_consola(herramienta: str, accion: str) -> bool:
    """Pide permiso en la consola antes de una acción de riesgo (Enter = no)."""
    print(f"\n  ⚠️  [{herramienta}] {accion}")
    while True:
        try:
            resp = input("     ¿Permitir? (s/n) > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        if resp in YES:
            return True
        if resp in NO:
            return False


async def ejecutar_turno(agente: Any, entrada: str) -> str:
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
            print(f"\n  🔧 {evento['tool']} {json.dumps(evento['arguments'], ensure_ascii=False)}")
        elif tipo == "tool_result":
            print(f"  {'❌' if 'error' in evento['result'] else '✅'} {vista_previa(evento['result'])}")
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
        elif tipo == "retry":
            cerrar_linea()
            print(f"\n  🔁 {evento['message']}")
        elif tipo == "cancelled":
            cerrar_linea()
            print("\n⚠️  Cancelado.\n")
    return respuesta


def imprimir_estado(agente: Any) -> None:
    """Modelo, herramientas, carpetas permitidas, memoria y comandos disponibles."""
    from cli.commands import resumen_comandos

    reporte = agente.load_report
    print("\n" + "=" * 72)
    print("🤖 JOTAPE")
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
    print(f"Comandos: {resumen_comandos()} | /salir   (Ctrl+C cancela)")
    print("=" * 72 + "\n")
