"""Ciclo completo del agente con un modelo simulado (sin Ollama)."""

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from core.agent import Agent


def chunk(content=None, tool_calls=None):
    return NS(choices=[NS(delta=NS(content=content, tool_calls=tool_calls))])


def tool_call_chunk(nombre, args, idx=0, id_="call_1"):
    return chunk(tool_calls=[NS(index=idx, id=id_, function=NS(name=nombre, arguments=json.dumps(args)))])


class FakeStream:
    def __init__(self, chunks):
        self.chunks = chunks

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for c in self.chunks:
            yield c

    async def close(self):
        pass


class FakeClient:
    """Devuelve, en orden, una lista de chunks por cada llamada al modelo y guarda las peticiones."""

    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.peticiones = []
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kwargs):
        self.peticiones.append(kwargs)
        return FakeStream(self.respuestas.pop(0))


def correr(agente, texto):
    async def recoger():
        return [e async for e in agente.run(texto)]

    return asyncio.run(recoger())


@pytest.fixture
def agente(no_ollama, tmp_path):
    return Agent(extensions_dir=str(tmp_path))  # sin extensiones


def test_respuesta_directa_en_streaming(agente):
    agente.client = FakeClient([[chunk("Hola"), chunk(", ¿qué tal?")]])
    eventos = correr(agente, "hola")
    assert [e["text"] for e in eventos if e["type"] == "delta"] == ["Hola", ", ¿qué tal?"]
    assert eventos[-1] == {"type": "final", "message": "Hola, ¿qué tal?"}
    assert agente.context.get_history()[-1] == {"role": "assistant", "content": "Hola, ¿qué tal?"}


def test_ciclo_con_herramienta(agente, sandbox):
    (sandbox / "a.txt").write_text("x")
    agente.client = FakeClient([
        [tool_call_chunk("list_files", {"path": str(sandbox), "recursive": "false"})],
        [chunk("Hay 1 archivo: a.txt")],
    ])
    eventos = correr(agente, "lista la carpeta")
    tipos = [e["type"] for e in eventos]
    assert tipos == ["tool_call", "tool_result", "delta", "final"]
    assert eventos[1]["result"]["result"] == {"total": 1, "archivos": ["a.txt"]}

    # La segunda petición lleva la llamada y su resultado emparejados por id.
    mensajes = agente.client.peticiones[1]["messages"]
    assert mensajes[-2]["tool_calls"][0]["id"] == "call_1"
    assert mensajes[-1]["role"] == "tool" and mensajes[-1]["tool_call_id"] == "call_1"


def test_argumentos_en_trozos_se_unen(agente, sandbox):
    (sandbox / "a.txt").write_text("x")
    trozo1 = chunk(tool_calls=[NS(index=0, id="c9", function=NS(name="list_files", arguments='{"path": '))])
    trozo2 = chunk(tool_calls=[NS(index=0, id=None, function=NS(name=None, arguments=json.dumps(str(sandbox)) + "}"))])
    agente.client = FakeClient([[trozo1, trozo2], [chunk("ok")]])
    eventos = correr(agente, "lista")
    assert eventos[0] == {"type": "tool_call", "tool": "list_files", "arguments": {"path": str(sandbox)}}


def test_json_invalido_no_rompe_el_ciclo(agente):
    malo = chunk(tool_calls=[NS(index=0, id="c1", function=NS(name="list_files", arguments="{roto"))])
    agente.client = FakeClient([[malo], [chunk("perdón")]])
    eventos = correr(agente, "x")
    assert "JSON inválido" in eventos[1]["result"]["error"]
    assert eventos[-1]["type"] == "final"


def test_error_del_modelo(agente):
    class Roto:
        chat = NS(completions=NS(create=None))

        @staticmethod
        async def _create(**kw):
            raise ConnectionError("servidor apagado")

    agente.client = Roto()
    agente.client.chat.completions.create = Roto._create
    eventos = correr(agente, "x")
    assert eventos == [{"type": "error", "message": eventos[0]["message"]}]
    assert "servidor apagado" in eventos[0]["message"]


def test_limite_de_iteraciones(agente, sandbox):
    agente.max_iterations = 2
    llamada = [tool_call_chunk("list_files", {"path": str(sandbox)})]
    agente.client = FakeClient([llamada, llamada])
    eventos = correr(agente, "x")
    assert eventos[-1]["message"] == "Se alcanzó el límite máximo de iteraciones."


def test_cancelar_deja_resultados_para_cada_llamada(agente, sandbox):
    dos_llamadas = [
        tool_call_chunk("list_files", {"path": str(sandbox)}, idx=0, id_="c1"),
        tool_call_chunk("list_files", {"path": str(sandbox)}, idx=1, id_="c2"),
    ]
    agente.client = FakeClient([dos_llamadas])

    async def recoger():
        eventos = []
        async for e in agente.run("x"):
            eventos.append(e)
            if e["type"] == "tool_result":
                agente.cancel()
        return eventos

    eventos = asyncio.run(recoger())
    assert eventos[-1]["type"] == "cancelled"
    historial = agente.context.get_history()
    assert [m["tool_call_id"] for m in historial if m["role"] == "tool"] == ["c1", "c2"]
    assert "cancelada" in historial[-1]["content"]


@pytest.mark.parametrize(
    "texto, incluye_github, incluye_multimedia",
    [
        ("lista los archivos de config", False, False),
        ("crea un PR en mi repo de GitHub", True, False),
        ("pon música en youtube", False, True),
    ],
)
def test_grupos_opcionales_de_herramientas(agente, texto, incluye_github, incluye_multimedia):
    nombres = {t["function"]["name"] for t in agente.get_tools(texto)}
    assert "read_file" in nombres and "search_web" in nombres
    assert ("github_create_pr" in nombres) == incluye_github
    assert ("reproducir_youtube" in nombres) == incluye_multimedia
    assert {"recordar", "olvidar", "buscar_memoria"} <= nombres  # la memoria va siempre
    assert "buscar_historial" not in nombres  # solo si se mencionan chats anteriores
    assert "abrir_aplicacion" not in nombres or "abre" in texto.lower()  # escritorio solo si se pide
    assert len(agente.get_tools()) == 35


def test_la_memoria_entra_en_el_prompt_al_momento(agente):
    agente.client = FakeClient([
        [tool_call_chunk("recordar", {"texto": "Prefiere respuestas en tablas", "categoria": "preferencia"})],
        [chunk("Anotado")],
    ])
    correr(agente, "recuerda que prefiero tablas")
    # La segunda petición del mismo turno ya lleva el recuerdo en el prompt de sistema.
    prompt = agente.client.peticiones[1]["messages"][0]["content"]
    assert "LO QUE RECUERDAS DEL USUARIO" in prompt and "Prefiere respuestas en tablas" in prompt


def test_load_context_mantiene_prompt_actual(agente):
    agente.client = FakeClient([[chunk("hola")]])
    correr(agente, "hola")
    exportado = agente.context.export().replace(agente.get_system_prompt()[:20], "PROMPT VIEJO")
    agente.reset()
    agente.load_context(exportado)
    assert agente.context.system_prompt == agente.get_system_prompt()
    assert agente.context.get_history()[0]["content"] == "hola"


def test_recuerda_que_guarda_siempre_aunque_el_modelo_no_lo_haga(agente):
    from core.memory import get_memory

    agente.client = FakeClient([[chunk("¡Anotado!")]])  # el modelo NO llama a recordar
    eventos = correr(agente, "Recuerda que mi materia favorita es Estructura de Datos")
    assert eventos[0] == {"type": "tool_call", "tool": "recordar", "arguments": {"texto": "mi materia favorita es Estructura de Datos"}}
    assert [e.texto for e in get_memory().all()] == ["mi materia favorita es Estructura de Datos"]
    # El modelo ve la llamada y su resultado antes de contestar.
    mensajes = agente.client.peticiones[0]["messages"]
    assert mensajes[-1]["role"] == "tool" and "Guardado" in mensajes[-1]["content"]


def test_recuerda_sin_que_no_fuerza_nada(agente):
    agente.client = FakeClient([[chunk("Claro")]])
    eventos = correr(agente, "¿Recuerdas cuál es mi editor?")
    assert all(e["type"] != "tool_call" for e in eventos)
