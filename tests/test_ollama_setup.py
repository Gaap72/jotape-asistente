from core import ollama_setup


class Resp:
    def __init__(self, data=None):
        self._data = data or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


def test_detecta_ollama():
    assert ollama_setup.is_ollama("http://localhost:11434/v1")
    assert not ollama_setup.is_ollama("https://api.openai.com/v1")
    assert ollama_setup.native_root("http://localhost:11434/v1") == "http://localhost:11434"


def test_nombre_derivado():
    assert ollama_setup._derived_name("llama3.1", 8192) == "llama3.1-ctx8k"
    assert ollama_setup._derived_name("qwen3:4b", 16384) == "qwen3-4b-ctx16k"


def test_crea_la_variante_si_falta(monkeypatch):
    creados = []
    monkeypatch.setattr(ollama_setup.requests, "get", lambda *a, **k: Resp({"models": [{"name": "llama3.1:latest"}]}))
    monkeypatch.setattr(ollama_setup.requests, "post", lambda url, json, **k: creados.append(json) or Resp())
    assert ollama_setup.prepare_model("http://localhost:11434/v1", "llama3.1", 8192) == "llama3.1-ctx8k"
    assert creados == [{"model": "llama3.1-ctx8k", "from": "llama3.1", "parameters": {"num_ctx": 8192}, "stream": False}]


def test_reutiliza_la_variante_existente(monkeypatch):
    monkeypatch.setattr(
        ollama_setup.requests, "get",
        lambda *a, **k: Resp({"models": [{"name": "llama3.1:latest"}, {"name": "llama3.1-ctx8k:latest"}]}),
    )
    monkeypatch.setattr(ollama_setup.requests, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no debe crear")))
    assert ollama_setup.prepare_model("http://localhost:11434/v1", "llama3.1", 8192) == "llama3.1-ctx8k"


def test_si_ollama_no_responde_usa_el_original(monkeypatch):
    def caido(*a, **k):
        raise ConnectionError("apagado")

    monkeypatch.setattr(ollama_setup.requests, "get", caido)
    assert ollama_setup.prepare_model("http://localhost:11434/v1", "llama3.1", 8192) == "llama3.1"
