"""Índice de archivos (core/file_index.py), lista de apps guardada y memoria de tareas (core/task_memory.py)."""

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from config.settings import settings
from core import desktop, file_index, task_memory
from core.agent import Agent
from core.tool_executor import ToolExecutor
from tests.test_agent import FakeStream, chunk, tool_call_chunk


# ------------------------------------------------------------------ índice
@pytest.fixture
def pc(sandbox, monkeypatch):
    """Unas carpetas de ejemplo dentro de la zona permitida, con el índice encendido."""
    monkeypatch.setattr(settings, "file_index", True)
    (sandbox / "Escuela" / "Historia").mkdir(parents=True)
    (sandbox / "Escuela" / "Historia" / "notas_historia.md").write_text(
        "# Apuntes\nLa Revolución mexicana empezó en 1910.\nFin.", encoding="utf-8")
    (sandbox / "Escuela" / "foto_grupo.png").write_bytes(b"\x89PNG\0\0datos")
    (sandbox / "proyecto" / "node_modules" / "lib").mkdir(parents=True)
    (sandbox / "proyecto" / "node_modules" / "lib" / "revolucion.js").write_text("revolucion", encoding="utf-8")
    (sandbox / "proyecto" / "main.py").write_text("def calcular_promedio(notas):\n    return 0\n", encoding="utf-8")
    (sandbox / "proyecto" / ".env").write_text("CLAVE=revolucion", encoding="utf-8")
    import docx

    doc = docx.Document()
    doc.add_paragraph("Ensayo de ética profesional")
    doc.add_paragraph("La ética en la ingeniería de software importa.")
    doc.save(str(sandbox / "Escuela" / "Ensayo_Etica.docx"))
    return sandbox


def test_indexa_nombres_y_contenido_sin_secretos_ni_dependencias(pc):
    datos = file_index.update()
    assert datos["nuevos"] == 4 and file_index.ready()  # md, png, py y docx; sin node_modules ni .env
    rutas = [r["ruta"] for r in file_index.search("revolucion")]  # sin acento también
    assert rutas == [str(pc / "Escuela" / "Historia" / "notas_historia.md")]
    assert "«" in file_index.search("revolucion")[0]["fragmento"]
    assert file_index.search("historia")[0]["en_nombre"] is True
    assert [Path(r["ruta"]).name for r in file_index.search("grupo", tipo="imagenes")] == ["foto_grupo.png"]
    assert file_index.search("grupo", tipo="documentos") == []
    assert Path(file_index.search("ética ingeniería")[0]["ruta"]).name == "Ensayo_Etica.docx"
    assert Path(file_index.search("calcular_promedio")[0]["ruta"]).name == "main.py"
    assert file_index.search("CLAVE") == []


def test_solo_relee_lo_que_cambio(pc):
    file_index.update()
    assert file_index.update()["cambiados"] == 0
    nota = pc / "Escuela" / "Historia" / "notas_historia.md"
    nota.write_text("Ahora habla de la Independencia.", encoding="utf-8")
    os.utime(nota, (time.time() + 5, time.time() + 5))
    datos = file_index.update()
    assert datos["cambiados"] == 1 and datos["nuevos"] == 0
    assert file_index.search("independencia") and not file_index.search("revolucion")
    (pc / "proyecto" / "main.py").unlink()
    assert file_index.update()["borrados"] == 1


def test_por_nombre_glob_y_carpeta(pc):
    file_index.update()
    assert file_index.find_by_name("ensayo_etica.docx")[0].name == "Ensayo_Etica.docx"
    assert file_index.find_by_name("Ensayo_Etica.pdf")[0].name == "Ensayo_Etica.docx"  # otra extensión
    assert [p.name for p in file_index.glob("*.py", pc)] == ["main.py"]
    assert file_index.search("ética", carpeta=pc / "proyecto") == []
    assert file_index.covers(pc / "Escuela") and not file_index.covers(pc / "proyecto" / "node_modules")


def test_si_cambian_las_carpetas_el_indice_no_vale(pc, monkeypatch, tmp_path):
    file_index.update()
    otra = pc.parent / "otra"
    otra.mkdir()
    monkeypatch.setattr(settings, "allowed_dirs", [str(otra)])
    assert not file_index.ready()
    file_index.update()
    assert file_index.ready() and file_index.stats()["archivos"] == 0


def test_las_herramientas_usan_el_indice(pc, monkeypatch):
    from tools import filesystem as fs

    file_index.update()
    monkeypatch.setattr(fs, "walk_files", lambda base: (_ for _ in ()).throw(AssertionError("no debe recorrer")))
    res = fs.buscar_en_mi_pc("revolución mexicana")
    assert res["total"] == 1 and "notas_historia.md" in res["resultados"][0]
    docs = fs.buscar_en_documentos("ética")
    assert docs["total"] == 1 and "Ensayo_Etica.docx" in docs["coincidencias"][0] and "2 veces" in docs["coincidencias"][0]
    assert fs.find_file("notas_historia.md").name == "notas_historia.md"
    assert fs.glob_files("*.md", str(pc))["archivos"] == [str(Path("Escuela/Historia/notas_historia.md"))]


def test_lo_que_escribe_jotape_entra_al_momento(pc):
    from tools import filesystem as fs

    file_index.update()
    fs.write_file(str(pc / "Escuela" / "tarea_nueva.txt"), "Resumen sobre fotosíntesis")
    assert file_index.search("fotosintesis")[0]["nombre"] == "tarea_nueva.txt"
    fs.move_file(str(pc / "Escuela" / "tarea_nueva.txt"), str(pc / "Escuela" / "tarea_final.txt"))
    assert [r["nombre"] for r in file_index.search("fotosintesis")] == ["tarea_final.txt"]


def test_sin_indice_buscar_en_mi_pc_avisa(sandbox, monkeypatch):
    from tools import filesystem as fs

    monkeypatch.setattr(settings, "file_index", True)
    assert "creando" in fs.buscar_en_mi_pc("algo")["aviso"]


# -------------------------------------------------------- lista de apps guardada
def test_la_lista_de_apps_se_guarda_y_se_usa_al_arrancar(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop, "_shortcut_dirs", lambda: [])
    monkeypatch.setattr(desktop, "_start_apps", lambda: {"Microsoft Teams": "MSTeams!App"})
    monkeypatch.setattr(desktop, "_registered_apps", lambda: {"blender": "C:/x/blender.exe"})
    monkeypatch.setattr(desktop, "_index_cache", (0.0, {}))
    desktop.app_index(refresh=True)
    assert desktop.APPS_CACHE_FILE.exists()

    # Al arrancar de nuevo: se lee del archivo (sin preguntar a Windows) y se relee en segundo plano.
    monkeypatch.setattr(desktop, "_index_cache", (0.0, {}))
    monkeypatch.setattr(desktop, "_start_apps", lambda: (_ for _ in ()).throw(AssertionError("lento")))
    refrescos = []
    monkeypatch.setattr(desktop, "_refresh_in_background", lambda: refrescos.append(1))
    indice = desktop.app_index()
    assert indice["Microsoft Teams"] == desktop.STORE_PREFIX + "MSTeams!App"
    assert isinstance(indice["blender"], Path) and refrescos == [1]


# ----------------------------------------------------------- memoria de tareas
@pytest.fixture
def memoria(monkeypatch):
    monkeypatch.setattr(settings, "task_memory", True)
    return task_memory


@pytest.mark.parametrize("peticion, args, plantilla", [
    ("abre teams", {"nombre": "teams"}, "abre {nombre}"),
    ("Oye JotaPe, pon algo de Milo J", {"termino_busqueda": "Milo J", "playlist": True}, "pon algo de {termino_busqueda}"),
    ("lee el readme de jotape", {"path": "C:/x/prpyecto IA/README.md"}, "lee el readme de jotape"),
    ("pon un temporizador de 5 minutos", {"minutos": 5}, "pon un temporizador de {minutos} minutos"),
])
def test_plantillas(peticion, args, plantilla):
    assert task_memory.build_template(peticion, args)[0] == plantilla


def test_plantillas_que_no_sirven():
    assert task_memory.build_template("teams", {"nombre": "teams"}) is None  # sin palabras fijas
    assert task_memory.build_template(" ".join(["palabra"] * 20), {}) is None  # demasiado larga


@pytest.mark.parametrize("peticion", ["y el de la tienda cómo se arranca", "ábrelo", "pon otra de esas",
                                      "lee ese archivo", "ahora la de Duki"])
def test_no_aprende_frases_que_dependen_de_la_conversacion(peticion):
    assert task_memory.build_template(peticion, {"x": "tienda"}) is None


def test_dónde_está_si_se_aprende():
    assert task_memory.build_template("dónde está mi ensayo", {"texto": "ensayo"})[0] == "donde esta {texto}"


def test_formas_demasiado_generales_solo_si_la_herramienta_comprueba_el_dato():
    assert task_memory.build_template("pon Duki", {"termino_busqueda": "Duki"}, "reproducir_youtube") is None
    assert task_memory.build_template("pon algo de Duki", {"termino_busqueda": "Duki"}, "reproducir_youtube")
    assert task_memory.build_template("abre teams", {"nombre": "teams"}, "abrir_aplicacion")[0] == "abre {nombre}"


def test_un_fallo_con_otro_dato_no_borra_la_forma(memoria):
    for app in ("teams", "outlook"):
        memoria.learn(f"abre {app}", "abrir_aplicacion", {"nombre": app})
    atajo, _ = memoria.match("abre xyz")
    for _ in range(3):
        memoria.report_use(atajo["id"], False)
    assert memoria.match("abre paint")[1] == {"nombre": "paint"}
    # Y una petición larga que solo empieza igual ya no encaja en el hueco.
    assert memoria.match("abre el proyecto de la tienda en visual studio") is None


def test_los_articulos_no_separan_formas(memoria):
    memoria.learn("abre la calculadora", "abrir_aplicacion", {"nombre": "Calculadora"})
    memoria.learn("abre paint", "abrir_aplicacion", {"nombre": "Paint"})
    assert [a["plantilla"] for a in memoria.list_learned()["atajos"]] == ["abre {nombre}"]
    assert memoria.match("abre el bloc de notas")[1] == {"nombre": "bloc de notas"}
    assert memoria.match("abre spotify")[1] == {"nombre": "spotify"}


def test_aprende_y_repite_con_prudencia(memoria):
    assert memoria.match("abre teams") is None
    memoria.learn("abre teams", "abrir_aplicacion", {"nombre": "teams"})
    assert memoria.match("abre teams")[1] == {"nombre": "teams"}  # la misma frase: ya
    assert memoria.match("abre outlook") is None  # otra app con esa forma: aún no (1 solo éxito)
    memoria.learn("abre outlook", "abrir_aplicacion", {"nombre": "outlook"})
    atajo, args = memoria.match("Abre Visual Studio Code.")
    assert args == {"nombre": "Visual Studio Code"} and atajo["herramienta"] == "abrir_aplicacion"
    assert memoria.match("abre teams y escribe hola") is None or memoria.match("abre teams y escribe hola")[1][
        "nombre"] != "teams"


def test_conserva_mayusculas_y_tipos(memoria):
    for termino in ("Duki", "Bad Bunny"):
        memoria.learn(f"pon algo de {termino}", "reproducir_youtube", {"termino_busqueda": termino, "playlist": True})
    assert memoria.match("pon algo de Milo J")[1] == {"termino_busqueda": "Milo J", "playlist": True}
    for m in (5, 10):
        memoria.learn(f"pon un temporizador de {m} minutos", "poner_temporizador", {"minutos": m})
    assert memoria.match("pon un temporizador de 25 minutos")[1] == {"minutos": 25}


def test_no_aprende_comandos_y_olvida_lo_que_falla(memoria):
    assert memoria.learn("corre npm install", "ejecutar_comando", {"comando": "npm install"}) is None
    atajo = memoria.learn("ver mis proyectos", "ver_proyectos", {})
    memoria.report_use(atajo["id"], False)
    assert memoria.match("ver mis proyectos") is None  # 1 bien, 1 mal: ya no se fía
    memoria.report_use(atajo["id"], False)
    assert memoria.list_learned()["atajos"] == []  # falló a menudo: se borró


def test_ver_y_olvidar(memoria):
    from tools.learned import olvidar_aprendido, ver_lo_aprendido

    a = memoria.learn("ver mis proyectos", "ver_proyectos", {})
    memoria.learn_app_alias("tims", "Microsoft Teams")
    datos = ver_lo_aprendido()
    assert datos["total_atajos"] == 1 and "«tims» = Microsoft Teams" in datos["apps_aprendidas"]
    assert olvidar_aprendido(id=a["id"]) == "Olvidado (1)."
    with pytest.raises(LookupError):
        olvidar_aprendido(id=a["id"])
    assert "1 cosas" in olvidar_aprendido(todo=True)


def test_alias_de_app_aprendido(memoria, monkeypatch):
    monkeypatch.setattr(desktop, "app_index", lambda refresh=False: {"Microsoft Teams": "x", "Steam": "y"})
    monkeypatch.setattr(desktop, "_index_cache", (time.monotonic(), {}))
    memoria.learn_app_alias("tims", "Microsoft Teams")
    assert desktop.find_apps("tims") == [("Microsoft Teams", 1.0)]


def test_apagada_no_aprende_ni_repite(monkeypatch):
    monkeypatch.setattr(settings, "task_memory", False)
    assert task_memory.learn("abre teams", "abrir_aplicacion", {"nombre": "teams"}) is None
    assert task_memory.match("abre teams") is None


# --------------------------------------------------------------- en el agente
class Cliente:
    """Llamadas sin streaming = enrutador; con streaming = modelo principal. Cuenta cuántas de cada."""

    def __init__(self, rutas=(), respuestas=()):
        self.rutas, self.respuestas = list(rutas), list(respuestas)
        self.enrutador = self.modelo = 0
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kwargs):
        if not kwargs.get("stream"):
            self.enrutador += 1
            return NS(choices=[NS(message=NS(content=json.dumps({"llamadas": self.rutas.pop(0)})))])
        self.modelo += 1
        return FakeStream(self.respuestas.pop(0))


@pytest.fixture
def agente(no_ollama, tmp_path, monkeypatch, memoria):
    monkeypatch.setattr(settings, "tool_router", True)
    return Agent(extensions_dir=str(tmp_path / "x"))


@pytest.fixture
def herramientas(monkeypatch):
    """Herramientas falsas: abrir_aplicacion abre lo que sea salvo «tims»; el resto devuelve datos."""
    lista = []

    async def falso(self, nombre, args, call_id, timeout=None):
        lista.append((nombre, args))
        if nombre == "abrir_aplicacion":
            if args.get("nombre") == "tims":
                return {"tool_call_id": call_id, "error": "No estoy seguro de qué aplicación es 'tims'. ¿Te refieres "
                                                         "a alguna de estas: Microsoft Teams, Steam?"}
            return {"tool_call_id": call_id, "result": f"Abierta '{args['nombre'].title()}'."}
        return {"tool_call_id": call_id, "result": {"ok": True, "datos": [1, 2]}}

    monkeypatch.setattr(ToolExecutor, "execute", falso)
    return lista


def correr(agente, texto):
    async def recoger():
        return [e async for e in agente.run(texto)]

    return asyncio.run(recoger())


def abrir(nombre):
    return [{"herramienta": "abrir_aplicacion", "argumentos": {"nombre": nombre}}]


def test_abrir_responde_sin_esperar_al_modelo_y_luego_sin_enrutador(agente, herramientas):
    agente.client = Cliente(rutas=[abrir("teams"), abrir("outlook")])
    eventos = correr(agente, "abre teams")
    assert eventos[-1] == {"type": "final", "message": "Abierta 'Teams'."}
    assert agente.client.modelo == 0  # el resultado ya era la respuesta
    correr(agente, "abre outlook")
    assert agente.client.enrutador == 2
    # Ya aprendió la forma «abre {nombre}» (2 veces bien): ni enrutador ni modelo.
    eventos = correr(agente, "abre spotify")
    assert agente.client.enrutador == 2 and agente.client.modelo == 0
    assert herramientas[-1] == ("abrir_aplicacion", {"nombre": "spotify"})
    assert any(e.get("aprendido") for e in eventos if e["type"] == "tool_call")
    assert eventos[-1]["message"] == "Abierta 'Spotify'."


def test_atajo_de_lectura_se_salta_el_enrutador_pero_el_modelo_contesta(agente, herramientas):
    ruta = [{"herramienta": "ver_proyectos", "argumentos": {}}]
    agente.client = Cliente(rutas=[ruta], respuestas=[[chunk("Tienes 2.")], [chunk("Siguen siendo 2.")]])
    correr(agente, "qué proyectos tengo")
    eventos = correr(agente, "qué proyectos tengo")
    assert agente.client.enrutador == 1 and agente.client.modelo == 2
    assert eventos[-1]["message"] == "Siguen siendo 2."
    assert task_memory.list_learned()["atajos"][0]["usos"] == 1


def test_si_el_atajo_falla_se_sigue_el_camino_normal(agente, herramientas):
    task_memory.learn("abre tims", "abrir_aplicacion", {"nombre": "tims"})
    agente.client = Cliente(rutas=[abrir("Microsoft Teams")])
    eventos = correr(agente, "abre tims")
    assert agente.client.enrutador == 1  # el atajo falló: se preguntó al enrutador
    assert eventos[-1]["message"] == "Abierta 'Microsoft Teams'."


def test_aprende_de_tus_correcciones_de_apps(agente, herramientas):
    agente.client = Cliente(rutas=[abrir("tims"), abrir("Microsoft Teams")],
                            respuestas=[[chunk("¿Te refieres a Microsoft Teams o Steam?")]])
    correr(agente, "abre tims")
    correr(agente, "la de microsoft teams")
    assert task_memory.app_alias("tims") == "Microsoft Teams"


def test_no_aprende_alias_si_abres_otra_cosa(agente, herramientas):
    agente.client = Cliente(rutas=[abrir("tims"), abrir("spotify")],
                            respuestas=[[chunk("¿Cuál?")]])
    correr(agente, "abre tims")
    correr(agente, "mejor abre spotify")
    assert task_memory.app_alias("tims") is None


def test_lo_que_ya_es_instantaneo_no_se_aprende(agente, herramientas):
    agente.client = Cliente(respuestas=[[chunk("Anotado.")]])
    correr(agente, "anota comprar leche y pan")
    assert task_memory.list_learned()["atajos"] == []


def test_peticion_compuesta_si_espera_al_modelo(agente, herramientas):
    agente.client = Cliente(rutas=[abrir("teams")], respuestas=[[chunk("Abrí Teams; son las 5.")]])
    eventos = correr(agente, "abre teams y dime la hora")
    assert agente.client.modelo == 1 and eventos[-1]["message"] == "Abrí Teams; son las 5."


def test_aprende_la_llamada_que_se_corrigio_sola(agente, herramientas, monkeypatch):
    async def falso(self, nombre, args, call_id, timeout=None):
        if args.get("path") == "mal.md":
            return {"tool_call_id": call_id, "error": "File not found"}
        return {"tool_call_id": call_id, "result": "contenido"}

    monkeypatch.setattr(ToolExecutor, "execute", falso)
    agente.client = Cliente(rutas=[[{"herramienta": "read_file", "argumentos": {"path": "mal.md"}}]],
                            respuestas=[[tool_call_chunk("read_file", {"path": "C:/bien/README.md"})], [chunk("Dice X.")]])
    correr(agente, "lee el readme de jotape")
    atajo, args = task_memory.match("lee el readme de jotape")
    assert args == {"path": "C:/bien/README.md"}
