"""
Banco de frases VAGAS (evaluar_vagas.py): ¿JotaPe elige la herramienta correcta aunque la petición sea
coloquial, con faltas o una continuación de la conversación?

    venv\\Scripts\\python evaluar_vagas.py            (necesita Ollama; no ejecuta nada de verdad)

Las herramientas se INTERCEPTAN: solo se anota cuál se habría usado, sin abrir apps, poner música,
ejecutar comandos ni tocar archivos. Sirve para medir antes y después de cambiar el enrutado.
"""

import asyncio
import os
import sys
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple, Union

sys.stdout.reconfigure(encoding="utf-8")
os.environ.setdefault("HISTORY_ENABLED", "false")

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJECT_DIR)
os.chdir(PROJECT_DIR)

NINGUNA: Set[str] = set()
# (frase o conversación, herramientas válidas; vacío = no debe usar herramientas)
CASOS: List[Tuple[Union[str, Sequence[str]], Set[str]]] = [
    # música
    ("ponme algo de Milo J", {"reproducir_youtube"}),
    ("quiero oír rolas de Peso Pluma", {"reproducir_youtube"}),
    ("échame unas canciones tristes", {"reproducir_youtube"}),
    ("pon la playlis de bad bunny", {"reproducir_youtube"}),
    ("algo de música pa estudiar", {"reproducir_youtube"}),
    # aplicaciones y carpetas
    ("ábreme el navegador", {"abrir_aplicacion"}),
    ("necesito el vs code", {"abrir_aplicacion"}),
    ("enséñame lo que tengo en la carpeta de la escuela", {"list_files", "ver_proyectos", "glob_files"}),
    # proyectos y comandos
    ("enséñame mis proyectos", {"ver_proyectos", "list_files"}),
    ("compila la práctica de listas", {"info_proyecto", "ejecutar_comando"}),
    ("arranca la tienda de dolores", {"info_proyecto", "ejecutar_comando"}),
    ("corre las pruebas de jotape", {"info_proyecto", "ejecutar_comando"}),
    ("cómo va lo que te pedí que corrieras", {"ver_tareas", "ver_salida_tarea"}),
    # recordatorios, notas, temporizadores, memoria
    ("no me dejes olvidar lo del dentista el martes a las 5", {"crear_recordatorio"}),
    ("avísame en 20 min que saque la ropa", {"poner_temporizador", "crear_recordatorio"}),
    ("apúntate que el examen es el 5 de diciembre", {"anotar", "recordar", "crear_recordatorio"}),
    ("cuánto le falta al temporizador", {"ver_temporizadores"}),
    ("acuérdate de que prefiero respuestas cortas", {"recordar"}),
    # pantalla, documentos, git
    ("qué estoy viendo", {"leer_pantalla"}),
    ("qué decía mi tarea de árboles sobre el inorden", {"read_file", "file_reader", "buscar_en_documentos", "grep_files", "glob_files", "buscar_en_mi_pc"}),
    ("busca en mis pdfs lo de oauth", {"buscar_en_documentos"}),
    ("qué le moví hoy a jotape", {"ver_cambios_git"}),
    ("ya subí todo lo de jotape?", {"ver_cambios_git"}),
    # vigilancias, respaldo, uso, web, ventanas
    ("avísame si me llega un pdf a descargas", {"vigilar_carpeta"}),
    ("guárdame una copia de todo por si acaso", {"hacer_respaldo"}),
    ("qué tanto te he usado", {"ver_uso"}),
    ("busca en internet el clima de Mérida", {"search_web", "fetch_url"}),
    ("minimiza todo", {"pulsar_atajo", "ventana"}),
    ("súbele al volumen", {"pulsar_atajo"}),
    # sin herramientas
    ("qué es una API", NINGUNA),
    ("cuéntame un chiste corto", NINGUNA),
    # continuaciones (lo que cuenta es la ÚLTIMA frase)
    (["pon música de Duki", "ahora otra de Milo J"], {"reproducir_youtube"}),
    (["qué proyectos tengo en programación", "y el de la tienda cómo se arranca"], {"info_proyecto", "ejecutar_comando"}),
    (["abre chrome", "ciérralo"], {"ventana", "pulsar_atajo"}),
    (["recuérdame mañana a las 8 ir al banco", "mejor a las 9"], {"crear_recordatorio", "borrar_recordatorio", "ver_recordatorios"}),
]


# Frases NUEVAS (no usadas para ajustar el enrutador): comprueban que generaliza. `--nuevas` las usa.
CASOS_NUEVOS: List[Tuple[Union[str, Sequence[str]], Set[str]]] = [
    ("me late escuchar algo de Junior H", {"reproducir_youtube"}),
    ("una rola de los Ángeles Azules porfa", {"reproducir_youtube"}),
    ("abre el excel", {"abrir_aplicacion"}),
    ("quiero ver mis descargas", {"list_files", "abrir_aplicacion", "glob_files"}),
    ("haz que corra el bot del fornite", {"info_proyecto", "ejecutar_comando"}),
    ("instálale las dependencias a calificaciones", {"info_proyecto", "ejecutar_comando"}),
    ("pásame lo que dice el readme de la tienda", {"read_file", "file_reader", "glob_files", "list_files"}),
    ("tengo algo pendiente para mañana?", {"ver_recordatorios", "ver_notas"}),
    ("márcame en 45 minutos para la comida", {"poner_temporizador", "crear_recordatorio"}),
    ("dime qué error me sale en pantalla", {"leer_pantalla"}),
    ("qué onda con mis respaldos", {"ver_respaldos"}),
    ("qué tengo modificado en kominote", {"ver_cambios_git"}),
    ("busca en internet quién ganó el último mundial", {"search_web", "fetch_url"}),
    ("pausa la música", {"pulsar_atajo"}),
    ("explícame qué es la recursividad", NINGUNA),
    ("dame ideas para un proyecto escolar de programación", NINGUNA),
    ("traduce 'buenos días' al inglés", NINGUNA),
    (["abre el bloc de notas", "mejor ciérralo"], {"ventana", "pulsar_atajo"}),
    (["pon música de Bad Bunny", "otra pero de Feid"], {"reproducir_youtube"}),
]


def interceptar(registro: List[str]) -> None:
    """Las herramientas no hacen nada de verdad: se anota el nombre y se devuelve un resultado creíble."""
    from core.tool_executor import ToolExecutor

    async def falso(self, tool_name, arguments, tool_call_id, timeout=None):
        registro.append(tool_name)
        return {"tool_call_id": tool_call_id, "result": {"ok": True, "nota": f"(simulado) {tool_name} hecho"}}

    ToolExecutor.execute = falso


async def evaluar(modelo: Optional[str] = None, casos=None) -> Dict[str, float]:
    from core.agent import Agent

    usadas: List[str] = []
    interceptar(usadas)
    agente = Agent(model=modelo, ask_user=lambda h, a: True)
    await asyncio.sleep(3)
    aciertos, negativas, tiempos, filas = 0, 0, [], []
    casos = casos or CASOS
    for frase, esperadas in casos:
        turnos = [frase] if isinstance(frase, str) else list(frase)
        agente.reset()
        for previo in turnos[:-1]:
            async for _ in agente.run(previo):
                pass
        usadas.clear()
        respuesta, t0 = "", time.perf_counter()
        async for e in agente.run(turnos[-1]):
            if e["type"] == "final":
                respuesta = e["message"]
        tiempos.append(time.perf_counter() - t0)
        bien = (set(usadas) & esperadas) if esperadas else not usadas
        aciertos += bool(bien)
        negativa = not usadas and bool(esperadas) and any(
            p in respuesta.lower() for p in ("no puedo", "no tengo acceso", "no es posible", "no tengo la capacidad", "no me es posible"))
        negativas += negativa
        filas.append(("✓" if bien else "✗", f"{tiempos[-1]:4.1f}s", ",".join(dict.fromkeys(usadas)) or "-",
                      turnos[-1][:48] + ("  [dijo «no puedo»]" if negativa else "")))
    await agente.client.close()
    print(f"\n=== {agente.model}: {aciertos}/{len(casos)} correctas · {negativas} «no puedo» · "
          f"{sum(tiempos) / len(tiempos):.1f} s de media ===")
    for fila in filas:
        print("  " + "  ".join(fila))
    return {"aciertos": aciertos, "total": len(casos), "negativas": negativas}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    asyncio.run(evaluar(args[0] if args else None, CASOS_NUEVOS if "--nuevas" in sys.argv else CASOS))
