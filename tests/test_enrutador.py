"""Enrutador de herramientas: peticiones vagas, reintentos, acciones de proyecto y continuaciones."""

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from config.settings import settings
from core import tool_router
from core.agent import Agent, should_retry
from core.tool_executor import ToolExecutor
from tests.test_agent import FakeStream, chunk, tool_call_chunk


class RouterClient:
    """Modelo simulado: las llamadas sin streaming son el enrutador; las demás, el modelo principal."""

    def __init__(self, rutas, respuestas):
        self.rutas, self.respuestas = list(rutas), list(respuestas)
        self.peticiones = []
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kwargs):
        self.peticiones.append(kwargs)
        if not kwargs.get("stream"):
            ruta = self.rutas.pop(0)
            if isinstance(ruta, Exception):
                raise ruta
            return NS(choices=[NS(message=NS(content=json.dumps({"llamadas": ruta})))])
        return FakeStream(self.respuestas.pop(0))


@pytest.fixture
def agente(no_ollama, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "tool_router", True)
    return Agent(extensions_dir=str(tmp_path / "x"))


@pytest.fixture
def ejecutadas(monkeypatch):
    """Las herramientas no hacen nada de verdad: se anotan."""
    lista = []

    async def falso(self, tool_name, arguments, tool_call_id, timeout=None):
        lista.append((tool_name, arguments))
        return {"tool_call_id": tool_call_id, "result": {"ok": True}}

    monkeypatch.setattr(ToolExecutor, "execute", falso)
    return lista


def correr(agente, texto):
    async def recoger():
        return [e async for e in agente.run(texto)]

    return asyncio.run(recoger())


def herramientas_ofrecidas(peticion):
    return {t["function"]["name"] for t in peticion.get("tools", [])}


# ------------------------------------------------------------- piezas sueltas
def test_catalogo_con_parametros(agente):
    catalogo = tool_router.build_catalog(agente.get_tools())
    assert "- reproducir_youtube(termino_busqueda, playlist?): Pone música" in catalogo
    assert catalogo.count("\n") + 1 == len(agente.get_tools())


def test_lee_la_respuesta_del_enrutador(agente):
    tools = agente.get_tools()
    texto = 'Claro: {"llamadas": [{"herramienta": "reproducir_youtube", "argumentos": {"termino_busqueda": "Milo J", ' \
            '"inventado": 1}}, {"herramienta": "no_existe"}, {"herramienta": "crear_recordatorio", "argumentos": {}}, ' \
            '{"herramienta": "reproducir_youtube"}]}'
    llamadas = tool_router.parse_answer(texto, tools)
    assert [(l.nombre, l.argumentos, l.completa, l.autorun) for l in llamadas] == [
        ("reproducir_youtube", {"termino_busqueda": "Milo J"}, True, True),
        ("crear_recordatorio", {}, False, False),  # faltan datos obligatorios: solo se ofrece
    ]
    assert [l.nombre for l in tool_router.parse_answer("usaría ver_uso y leer_pantalla", tools)] == ["leer_pantalla", "ver_uso"]
    assert tool_router.parse_answer("{roto", tools) == []


def test_plan_b_por_palabras_tolera_faltas(agente):
    nombres = [l.nombre for l in tool_router.lexical_route("pon la playlis de bad bunny", agente.get_tools())]
    assert "reproducir_youtube" in nombres


@pytest.mark.parametrize("respuesta, reintentar", [
    ("No puedo crear listas de reproducción.", True), ("Lo siento, no tengo acceso a eso.", True),
    ("Te recomiendo estas canciones: …", True), ("¿Qué proyecto quieres compilar?", False),
    ("No puedo hacerlo, ¿quieres que lo intente de otra forma?", True),
])
def test_cuando_reintentar(respuesta, reintentar):
    assert should_retry(respuesta) is reintentar


# ------------------------------------------------------------ en el agente
def test_peticion_vaga_se_ejecuta_sola(agente, ejecutadas):
    agente.client = RouterClient(
        [[{"herramienta": "reproducir_youtube", "argumentos": {"termino_busqueda": "Milo J", "playlist": True}}]],
        [[chunk("Listo, suena Milo J.")]])
    eventos = correr(agente, "ponme algo de Milo J")
    assert ejecutadas == [("reproducir_youtube", {"termino_busqueda": "Milo J", "playlist": True})]
    assert eventos[-1] == {"type": "final", "message": "Listo, suena Milo J."}


def test_herramienta_no_segura_solo_se_ofrece(agente, ejecutadas):
    agente.client = RouterClient([[{"herramienta": "delete_file", "argumentos": {"path": "x.txt"}}]], [[chunk("¿Seguro?")]])
    correr(agente, "quita ese archivo")
    principal = agente.client.peticiones[1]
    assert "delete_file" in herramientas_ofrecidas(principal) and ejecutadas == []


def test_si_no_usa_la_herramienta_se_reintenta(agente, ejecutadas):
    agente.client = RouterClient(
        [[{"herramienta": "crear_recordatorio"}]],  # sin datos: solo se ofrece
        [[chunk("No puedo hacer recordatorios.")],
         [tool_call_chunk("crear_recordatorio", {"cuando": "martes a las 5", "texto": "dentista"})],
         [chunk("Hecho.")]])
    eventos = correr(agente, "no me dejes olvidar lo del dentista el martes a las 5")
    tipos = [e["type"] for e in eventos]
    assert "retry" in tipos and ejecutadas[0][0] == "crear_recordatorio"
    assert not any(e["type"] == "delta" and "No puedo" in e["text"] for e in eventos)  # el «no puedo» no se muestra
    assert eventos[-1]["message"] == "Hecho."


def test_pregunta_para_aclarar_no_se_reintenta(agente, ejecutadas):
    agente.client = RouterClient([[{"herramienta": "crear_recordatorio"}]], [[chunk("¿A qué hora el martes?")]])
    eventos = correr(agente, "recuérdame lo del dentista")
    assert "retry" not in [e["type"] for e in eventos] and eventos[-1]["message"] == "¿A qué hora el martes?"


def test_segunda_oportunidad_tras_no_puedo(agente, ejecutadas):
    agente.client = RouterClient(
        [[], [{"herramienta": "ver_recordatorios", "argumentos": {}}]],
        [[chunk("No puedo ver eso.")], [chunk("Mañana tienes el dentista.")]])
    eventos = correr(agente, "tengo algo pendiente para mañana?")
    assert [e for e in eventos if e["type"] == "retry"][0]["descartar"] is True
    assert ejecutadas == [("ver_recordatorios", {})] and eventos[-1]["message"] == "Mañana tienes el dentista."


def test_si_el_enrutador_falla_se_usan_las_palabras(agente, ejecutadas):
    agente.client = RouterClient([RuntimeError("sin modelo")], [[chunk("Aquí tienes.")]])
    correr(agente, "pon la playlis de bad bunny")
    assert "reproducir_youtube" in herramientas_ofrecidas(agente.client.peticiones[1])


def test_charla_no_lleva_herramientas_extra(agente, ejecutadas):
    agente.client = RouterClient([[]], [[chunk("Una API es…")]])
    correr(agente, "qué es una API")
    assert ejecutadas == [] and "reproducir_youtube" not in herramientas_ofrecidas(agente.client.peticiones[1])


def test_continuacion_mantiene_la_herramienta(agente, ejecutadas, monkeypatch):
    monkeypatch.setattr(settings, "tool_router", False)  # sin enrutador: lo que cuenta es lo usado antes
    agente.client = RouterClient([], [
        [tool_call_chunk("reproducir_youtube", {"termino_busqueda": "Duki"})], [chunk("Suena Duki.")],
        [chunk("Va.")]])
    correr(agente, "pon música de Duki")
    correr(agente, "ahora otra de Milo J")
    assert "reproducir_youtube" in herramientas_ofrecidas(agente.client.peticiones[-1])


def test_el_enrutador_ve_lo_ultimo_que_se_hablo(agente, ejecutadas):
    agente.client = RouterClient([[], []], [[chunk("Abierto.")], [chunk("Cerrado.")]])
    correr(agente, "abre chrome")
    correr(agente, "ciérralo")
    assert "abre chrome" in agente.client.peticiones[-2]["messages"][1]["content"]


# --------------------------------------------------------- acciones de proyecto
@pytest.fixture
def proyectos(tmp_path, monkeypatch):
    raiz = tmp_path / "Programacion"
    for nombre, archivos in {"tienda-dolores": {"composer.json": "{}", "artisan": ""},
                             "Practica1_Listas": {"Practica1_Listas.csproj": ""}}.items():
        (raiz / nombre).mkdir(parents=True)
        for a, c in archivos.items():
            (raiz / nombre / a).write_text(c)
    monkeypatch.setattr(settings, "allowed_dirs", [str(raiz)])
    return raiz


@pytest.mark.parametrize("texto, esperado", [
    ("arranca la tienda de dolores", ("tienda-dolores", "ejecutar")),
    ("levanta el proyecto de la tienda", ("tienda-dolores", "ejecutar")),
    ("compila la práctica de listas", ("Practica1_Listas", "compilar")),
    ("corre las pruebas de la tienda", ("tienda-dolores", "probar")),
    ("instala las dependencias de la tienda", ("tienda-dolores", "instalar")),
    ("corre a la tienda por pan", None), ("arranca la tienda y dime el puerto", None), ("prueba el micrófono", None),
])
def test_acciones_de_proyecto(proyectos, texto, esperado):
    from core.projects import project_action

    r = project_action(texto)
    assert ((r[0].nombre, r[1]) if r else None) == esperado


def test_arrancar_un_proyecto_va_directo_al_comando(agente, ejecutadas, proyectos):
    agente.client = RouterClient([], [[chunk("Pedí permiso para arrancarla.")]])
    correr(agente, "arranca la tienda de dolores")
    assert ejecutadas[0] == ("ejecutar_comando", {"comando": "php artisan serve", "carpeta": str(proyectos / "tienda-dolores")})


def test_por_voz_arrancar_no_abre_una_app(proyectos):
    from core.dictation import parse_intent

    assert parse_intent("inicia la tienda de dolores") is None  # al agente (comando con permiso)
