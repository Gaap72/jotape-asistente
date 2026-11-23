"""Fixtures comunes. Ningún test necesita Ollama ni internet."""

import shutil
import sys
import uuid
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from config.settings import settings  # noqa: E402
import core.security as security  # noqa: E402


@pytest.fixture
def sandbox(monkeypatch):
    """
    Carpeta temporal DENTRO del proyecto como única carpeta permitida.
    (El tmp_path de pytest está en AppData, que la seguridad bloquea siempre.)
    La papelera se redirige a una carpeta local para no llenar la Papelera real.
    """
    base = PROJECT_DIR / "tests" / "_tmp" / uuid.uuid4().hex[:8]
    zona = base / "zona"
    zona.mkdir(parents=True)
    monkeypatch.setattr(settings, "allowed_dirs", [str(zona)])
    monkeypatch.setattr(settings, "confirm_actions", True)
    monkeypatch.setattr(security, "FALLBACK_TRASH_DIR", base / "papelera")
    monkeypatch.setitem(sys.modules, "send2trash", None)  # fuerza la papelera local
    yield zona
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture(autouse=True)
def memoria_temporal(monkeypatch, tmp_path):
    """Cada test usa su propio archivo de memoria (nunca data/memoria.json real)."""
    ruta = tmp_path / "memoria.json"
    monkeypatch.setattr(settings, "memory_file", str(ruta))
    return ruta


@pytest.fixture(autouse=True)
def historial_temporal(monkeypatch, tmp_path):
    """Cada test usa su propia carpeta de historial (nunca data/chats real)."""
    carpeta = tmp_path / "chats"
    monkeypatch.setattr(settings, "history_dir", str(carpeta))
    monkeypatch.setattr(settings, "history_enabled", True)
    return carpeta


@pytest.fixture(autouse=True)
def datos_temporales(monkeypatch, tmp_path):
    """Preferencias de voz y rutinas en archivos temporales (nunca los de data/)."""
    import core.routines as routines
    import core.voice_prefs as voice_prefs

    monkeypatch.setattr(voice_prefs, "PREFS_FILE", tmp_path / "voz.json")
    monkeypatch.setattr(routines, "ROUTINES_FILE", tmp_path / "rutinas.json")
    monkeypatch.setattr(settings, "notes_file", str(tmp_path / "notas.md"))
    monkeypatch.setattr(settings, "reminders_file", str(tmp_path / "recordatorios.json"))
    import core.backup as backup
    import core.jobs as jobs

    # Tareas: registro propio de cada test (nunca data/tareas real) y respaldos en tmp.
    monkeypatch.setattr(jobs, "JOBS_DIR", tmp_path / "tareas")
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_loaded", False)
    monkeypatch.setattr(jobs, "_next_id", 1)
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "respaldos"))
    # Índice de archivos, lista de apps guardada y memoria de tareas: en tmp y apagados salvo en sus tests.
    import core.desktop as desktop
    import core.file_index as file_index
    import core.task_memory as task_memory

    monkeypatch.setattr(file_index, "DB_FILE", tmp_path / "indice.db")
    monkeypatch.setattr(desktop, "APPS_CACHE_FILE", tmp_path / "indice_apps.json")
    monkeypatch.setattr(task_memory, "LEARNED_FILE", tmp_path / "aprendido.json")
    monkeypatch.setattr(task_memory, "_cache", (-1.0, {}))
    monkeypatch.setattr(settings, "file_index", False)
    monkeypatch.setattr(settings, "task_memory", False)
    import core.agent as agent_mod

    monkeypatch.setattr(agent_mod, "_pc_line_cache", [0.0, ""])
    monkeypatch.setattr(agent_mod, "pc_line", lambda: "")


@pytest.fixture
def no_ollama(monkeypatch):
    """Evita que el agente contacte con Ollama al crearse."""
    monkeypatch.setattr(settings, "base_url", "http://modelo-falso.invalid/v1")
    monkeypatch.setattr(settings, "ollama_auto_ctx", False)
    # El enrutador hace una llamada extra al modelo: los tests con modelo simulado no la esperan
    # (test_enrutador.py lo prueba aparte).
    monkeypatch.setattr(settings, "tool_router", False)
