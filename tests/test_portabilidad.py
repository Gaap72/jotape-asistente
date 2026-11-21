"""Sin internet y en otra computadora: ajustes locales, respaldo (migrar.py) y diagnóstico."""

import json
import os
from pathlib import Path

import pytest

import migrar
from core import diagnostics
from core.diagnostics import Check, print_report

PROJECT_DIR = Path(__file__).resolve().parent.parent


def test_todo_local_sin_internet():
    assert Path(os.environ["TIKTOKEN_CACHE_DIR"]) == PROJECT_DIR / "models" / "tiktoken"
    assert os.environ["HF_HUB_OFFLINE"] == "1"


def _ollama_falso(raiz: Path, modelo="llama3.1", etiqueta="latest", faltar=False):
    manifiesto = raiz / "manifests" / "registry.ollama.ai" / "library" / modelo / etiqueta
    manifiesto.parent.mkdir(parents=True)
    manifiesto.write_text(json.dumps({"config": {"digest": "sha256:aaa"},
                                      "layers": [{"digest": "sha256:bbb"}, {"digest": "sha256:ccc"}]}))
    (raiz / "blobs").mkdir()
    for d in ("aaa", "bbb") + (() if faltar else ("ccc",)):
        (raiz / "blobs" / f"sha256-{d}").write_bytes(b"x" * 10)
    return manifiesto


def test_copiar_modelo_de_ollama(tmp_path):
    origen, destino = tmp_path / "origen", tmp_path / "destino"
    _ollama_falso(origen)
    assert migrar.copiar_modelo_ollama("llama3.1", origen, destino) == 30 + len(
        (origen / "manifests/registry.ollama.ai/library/llama3.1/latest").read_bytes())
    assert sorted(p.name for p in (destino / "blobs").iterdir()) == ["sha256-aaa", "sha256-bbb", "sha256-ccc"]
    assert (destino / "manifests/registry.ollama.ai/library/llama3.1/latest").exists()


def test_modelo_con_etiqueta_y_errores(tmp_path):
    _ollama_falso(tmp_path / "a", modelo="qwen3", etiqueta="4b-instruct")
    manifiesto, blobs = migrar.ollama_model_files("qwen3:4b-instruct", tmp_path / "a")
    assert manifiesto.name == "4b-instruct" and len(blobs) == 3
    with pytest.raises(FileNotFoundError, match="No encuentro"):
        migrar.ollama_model_files("otro", tmp_path / "a")
    _ollama_falso(tmp_path / "b", faltar=True)
    with pytest.raises(FileNotFoundError, match="Faltan archivos"):
        migrar.ollama_model_files("llama3.1", tmp_path / "b")


def test_que_se_copia_en_el_respaldo():
    ligero, completo = migrar._ignorar(False), migrar._ignorar(True)
    nombres = ["venv", "models", "data", "core", "logs", "__pycache__", "x.pyc", "jotape.lock", ".env", ".git"]
    assert set(ligero(".", nombres)) == {"venv", "models", "logs", "__pycache__", "x.pyc", "jotape.lock"}
    assert set(completo(".", nombres)) == {"venv", "logs", "__pycache__", "x.pyc", "jotape.lock"}


def test_exportar_ligero(tmp_path):
    destino = migrar.exportar(tmp_path, completo=False)
    for necesario in ("main.py", "instalar.ps1", "requirements.txt", ".git", "core", "LICENSE"):
        assert (destino / necesario).exists(), necesario
    for nunca in ("venv", "models", "logs"):
        assert not (destino / nunca).exists(), nunca
    with pytest.raises(FileExistsError):
        migrar.exportar(tmp_path, completo=False)


def test_diagnostico_informa_y_falla_solo_por_lo_obligatorio(capsys):
    ok = print_report([Check("Ollama", True, "bien"), Check("GPU", False, "sin GPU", "opcional", obligatorio=False)])
    assert ok is True
    assert not print_report([Check("Ollama", False, "no responde", "instala Ollama")])
    salida = capsys.readouterr().out
    assert "→ instala Ollama" in salida and "Hay 1 problema" in salida


def test_diagnostico_completo_no_revienta():
    resultados = diagnostics.run_checks()
    nombres = {c.nombre for c in resultados}
    assert {"Python", "Paquetes básicos", "Ollama", "Modelos locales", "Carpetas permitidas"} <= nombres
    assert next(c for c in resultados if c.nombre == "Python").ok
