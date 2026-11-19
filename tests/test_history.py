import asyncio
import json

import pytest

from config.settings import settings
from core.agent import Agent
from core.context_manager import ContextManager
from core.history import get_history, new_session_id
from core.tool_executor import ToolExecutor
from tests.test_agent import FakeClient, chunk, correr


def contexto(*pares):
    cm = ContextManager()
    cm.set_system_prompt("sistema")
    for usuario, agente in pares:
        cm.add_user_message(usuario)
        cm.add_assistant_message(agente)
    return cm.export()


def test_ids_unicos_y_ordenables():
    ids = {new_session_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(len(i.split("_")[0]) == 10 for i in ids)


def test_guardar_listar_y_cargar():
    h = get_history()
    h.save("2026-01-01_100000-aaaa", contexto(("hola, ¿cómo instalo docker?", "Así se instala...")), "llama")
    h.save("2026-01-02_100000-bbbb", contexto(("receta de pan", "Harina y agua")))
    chats = h.list_chats()
    assert [c.titulo for c in chats] == ["receta de pan", "hola, ¿cómo instalo docker?"]
    assert chats[1].mensajes == 2
    datos = json.loads(h.load("2026-01-01_100000-aaaa"))
    assert datos["messages"][0]["content"] == "hola, ¿cómo instalo docker?"


def test_no_guarda_chats_vacios(historial_temporal):
    assert get_history().save("x", ContextManager().export()) is None
    assert not historial_temporal.exists()


def test_actualizar_conserva_fecha_de_creacion():
    h = get_history()
    h.save("c1", contexto(("uno", "a")))
    creado = h.list_chats()[0].creado
    h.save("c1", contexto(("uno", "a"), ("dos", "b")))
    chat = h.list_chats()[0]
    assert chat.creado == creado and chat.mensajes == 4 and len(h.list_chats()) == 1


def test_titulo_largo_se_recorta():
    get_history().save("c1", contexto(("palabra " * 50, "ok")))
    assert len(get_history().list_chats()[0].titulo) == 60


def test_buscar_todas_las_palabras_con_fragmento():
    h = get_history()
    h.save("c1", contexto(("¿cómo configuro Docker en Windows?", "Instala Docker Desktop y activa WSL2.")))
    h.save("c2", contexto(("hablemos de Python", "Python es un lenguaje.")))
    res = h.search("docker wsl2")
    assert [(r.chat.id, r.rol) for r in res] == [("c1", "assistant")]
    assert "Docker Desktop" in res[0].fragmento
    assert h.search("") == [] and h.search("rust") == []


def test_ids_peligrosos_rechazados():
    for malo in ["../fuera", "a/b", "C:x", ".oculto", ""]:
        with pytest.raises(ValueError):
            get_history().load(malo)


def test_borrar():
    h = get_history()
    h.save("c1", contexto(("hola", "adiós")))
    assert h.delete("c1") and not h.delete("c1")
    assert h.list_chats() == []


def test_archivo_danado_se_ignora(historial_temporal):
    get_history().save("bueno", contexto(("hola", "a")))
    (historial_temporal / "roto.json").write_text("{no json", encoding="utf-8")
    assert [c.id for c in get_history().list_chats()] == ["bueno"]


def test_herramienta_buscar_historial():
    get_history().save("c1", contexto(("mi router es un TP-Link", "Anotado")))
    ex = ToolExecutor()
    res = asyncio.run(ex.execute("buscar_historial", {"consulta": "router"}, "id"))["result"]
    assert res.startswith("SÍ:") and 'el usuario dijo: "mi router es un TP-Link"' in res
    vacio = asyncio.run(ex.execute("buscar_historial", {"consulta": "nada"}, "id"))["result"]
    assert vacio.startswith("NO hay nada")


def test_buscar_historial_excluye_el_chat_en_curso():
    get_history().save("actual", contexto(("hablemos del router", "vale")))
    get_history().active_session = "actual"
    res = asyncio.run(ToolExecutor().execute("buscar_historial", {"consulta": "router"}, "id"))["result"]
    assert res.startswith("NO hay nada")


# --------------------------------------------------- integración con el agente
@pytest.fixture
def agente(no_ollama, tmp_path):
    return Agent(extensions_dir=str(tmp_path / "sin_ext"))


def test_cada_turno_se_guarda_y_clear_empieza_otro_chat(agente):
    agente.client = FakeClient([[chunk("Hola!")], [chunk("Segunda")], [chunk("Otro chat")]])
    correr(agente, "hola")
    correr(agente, "segunda pregunta")
    chats = get_history().list_chats()
    assert len(chats) == 1 and chats[0].mensajes == 4 and chats[0].id == agente.session_id

    agente.reset()
    correr(agente, "tema nuevo")
    assert len(get_history().list_chats()) == 2


def test_errores_tambien_se_guardan(agente):
    async def falla(**kw):
        raise ConnectionError("apagado")

    agente.client.chat.completions.create = falla
    correr(agente, "pregunta que falla")
    assert get_history().list_chats()[0].titulo == "pregunta que falla"


def test_reabrir_y_continuar_el_mismo_chat(agente):
    agente.client = FakeClient([[chunk("Respuesta 1")], [chunk("Respuesta 2")]])
    correr(agente, "primera")
    chat_id = agente.session_id
    agente.reset()

    agente.open_chat(chat_id)
    assert agente.session_id == chat_id
    correr(agente, "continuación")
    chats = get_history().list_chats()
    assert len(chats) == 1 and chats[0].mensajes == 4


def test_historial_desactivado(agente, monkeypatch, historial_temporal):
    monkeypatch.setattr(settings, "history_enabled", False)
    agente.client = FakeClient([[chunk("ok")]])
    correr(agente, "hola")
    assert not historial_temporal.exists()


# ------------------------------------------ contexto automático de chats anteriores
from core.history import asks_about_past, past_context  # noqa: E402


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("¿Qué te pregunté antes sobre git?", True),
        ("¿Qué me recomendaste la otra vez?", True),
        ("¿De qué hablamos ayer?", True),
        ("¿recuerdas lo que te conté del router?", True),
        ("lista los archivos antes de borrar", False),
        ("ayer instalé docker, ¿cómo lo configuro?", False),
    ],
)
def test_detecta_preguntas_sobre_chats_pasados(texto, esperado):
    assert asks_about_past(texto) is esperado


def test_past_context_por_palabras_clave_y_excluye_actual():
    h = get_history()
    h.save("viejo", contexto(("¿cómo deshago un commit en git?", "Usa git reset --soft HEAD~1")))
    h.save("otro", contexto(("receta de pan", "Harina")))
    nota = past_context("¿Qué te pregunté antes sobre git?")
    assert nota.startswith("## CONVERSACIONES ANTERIORES RELEVANTES")
    assert "git reset --soft" in nota and "pan" not in nota
    assert past_context("¿Qué te pregunté antes sobre git?", exclude="viejo") is None
    assert past_context("¿cómo instalo git?") is None  # no pregunta por el pasado


def test_past_context_sin_palabras_clave_usa_los_ultimos_chats():
    get_history().save("c1", contexto(("receta de pan", "Harina")))
    assert "receta de pan" in past_context("¿De qué hablamos ayer?")


def test_agente_inyecta_el_contexto_y_no_ofrece_herramientas(agente):
    get_history().save("viejo", contexto(("¿cómo deshago un commit en git?", "Usa git reset --soft HEAD~1")))
    agente.client = FakeClient([[chunk("Me preguntaste cómo deshacer un commit.")]])
    correr(agente, "¿Qué te pregunté antes sobre git?")
    peticion = agente.client.peticiones[0]
    assert "tools" not in peticion
    assert "git reset --soft" in peticion["messages"][0]["content"]
    # Solo para ese turno: luego el prompt vuelve a la normalidad.
    assert "CONVERSACIONES ANTERIORES" not in agente.context.system_prompt
