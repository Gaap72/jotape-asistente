"""Interfaz web con un modelo simulado: rutas, streaming, permisos y protecciones."""

import json
import threading

import pytest

from core.agent import Agent
from core.history import get_history
from core.memory import get_memory
from tests.test_agent import FakeClient, chunk, tool_call_chunk
from web.server import WebSession, create_app

H = {"X-JotaPe": "1"}


@pytest.fixture
def web(no_ollama, tmp_path):
    sesion = WebSession(agent_factory=lambda ask_user: Agent(extensions_dir=str(tmp_path / "x"), ask_user=ask_user))
    app = create_app(sesion)
    return app.test_client(), sesion


def eventos(resp):
    return [json.loads(l[6:]) for l in resp.get_data(as_text=True).split("\n\n") if l.startswith("data: ")]


def test_pagina_y_estado(web):
    cliente, sesion = web
    assert b"JotaPe" in cliente.get("/").data
    estado = cliente.get("/api/estado").get_json()
    assert estado["model"] == sesion.agent.model and estado["busy"] is False


def test_chat_en_streaming_y_conversacion(web):
    cliente, sesion = web
    sesion.agent.client = FakeClient([[chunk("Hola, "), chunk("soy JotaPe.")]])
    evs = eventos(cliente.post("/api/chat", json={"texto": "hola"}, headers=H))
    assert [e["type"] for e in evs] == ["delta", "delta", "final", "status"]
    assert cliente.get("/api/conversacion").get_json() == [
        {"role": "user", "content": "hola"}, {"role": "assistant", "content": "Hola, soy JotaPe."}]
    assert get_history().list_chats()[0].titulo == "hola"


def test_permiso_desde_el_navegador(web, sandbox):
    cliente, sesion = web
    archivo = sandbox / "nota.txt"
    archivo.write_text("x")
    sesion.agent.client = FakeClient([[tool_call_chunk("delete_file", {"path": str(archivo)})], [chunk("Listo")]])

    def responder_cuando_pregunte():
        for _ in range(200):
            if sesion._pending:
                cliente.post("/api/confirmar", json={"id": next(iter(sesion._pending)), "permitir": True}, headers=H)
                return
            threading.Event().wait(0.02)

    threading.Thread(target=responder_cuando_pregunte, daemon=True).start()
    evs = eventos(cliente.post("/api/chat", json={"texto": "borra la nota"}, headers=H))
    assert any(e["type"] == "confirm" and "Papelera" in e["action"] for e in evs)
    assert not archivo.exists()


def test_historial_y_memoria(web):
    cliente, sesion = web
    sesion.agent.client = FakeClient([[chunk("ok")]])
    eventos(cliente.post("/api/chat", json={"texto": "pregunta sobre docker"}, headers=H))
    chat_id = sesion.agent.session_id
    assert cliente.get("/api/historial?q=docker").get_json()[0]["id"] == chat_id

    cliente.post("/api/nuevo", headers=H)
    assert sesion.agent.session_id != chat_id
    assert cliente.post(f"/api/historial/{chat_id}/abrir", headers=H).get_json()["ok"]
    assert sesion.agent.session_id == chat_id
    assert cliente.delete(f"/api/historial/{chat_id}", headers=H).get_json()["ok"]

    get_memory().add("Usa VS Code")
    assert cliente.get("/api/memoria").get_json()[0]["texto"] == "Usa VS Code"
    assert cliente.delete("/api/memoria/1", headers=H).get_json()["ok"]
    assert get_memory().all() == []


@pytest.mark.parametrize("metodo, ruta", [("post", "/api/chat"), ("post", "/api/nuevo"), ("delete", "/api/memoria/1"),
                                          ("post", "/api/confirmar")])
def test_sin_cabecera_propia_se_rechaza(web, metodo, ruta):
    cliente, _ = web
    assert getattr(cliente, metodo)(ruta, json={"texto": "hola"}).status_code == 403


def test_host_ajeno_se_rechaza(web):
    cliente, _ = web
    assert cliente.get("/api/estado", headers={"Host": "evil.example:8765"}).status_code == 403


def test_id_de_chat_peligroso(web):
    cliente, _ = web
    assert cliente.post("/api/historial/..%5Cfuera/abrir", headers=H).status_code in (404, 400)
