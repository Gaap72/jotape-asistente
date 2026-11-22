"""
Ajustes automáticos para Ollama (core/ollama_setup.py).

El endpoint compatible con OpenAI de Ollama ignora 'num_ctx' y usa 4096 tokens,
que apenas alcanzan para el prompt y las herramientas. Por eso, al arrancar, se
crea (una sola vez) una variante local del modelo con el contexto fijado, p. ej.
'llama3.1-ctx8k'. Reutiliza los mismos pesos: no descarga ni duplica nada.
También precarga el modelo en segundo plano para no esperar en la primera pregunta.
"""

import logging
import threading
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

OLLAMA_DEFAULT_PORT: int = 11434
HTTP_TIMEOUT: int = 10
CREATE_TIMEOUT: int = 120
WARMUP_TIMEOUT: int = 300


def is_ollama(base_url: str) -> bool:
    parsed = urlparse(base_url)
    return parsed.port == OLLAMA_DEFAULT_PORT or "ollama" in (parsed.hostname or "")


def native_root(base_url: str) -> str:
    """'http://localhost:11434/v1' -> 'http://localhost:11434'."""
    parsed = urlparse(base_url)
    return f"{parsed.scheme}://{parsed.netloc}"


LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
START_TIMEOUT: float = 45.0


def is_running(base_url: str) -> bool:
    # «localhost» en Windows prueba antes IPv6 y, si nadie escucha, tarda ~2 s por intento
    # rechazado (medido: 5,8 s solo para saber que estaba cerrado). 127.0.0.1 responde al instante.
    raiz = native_root(base_url).replace("://localhost", "://127.0.0.1")
    try:
        return requests.get(f"{raiz}/api/tags", timeout=2).ok
    except Exception:
        return False


def _ollama_commands() -> list:
    """Cómo arrancar Ollama: su app de bandeja (arranca el servidor) o `ollama serve`."""
    import os
    import shutil
    from pathlib import Path

    comandos = []
    app = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
    if app.exists():
        comandos.append([str(app)])
    ejecutable = shutil.which("ollama")
    if ejecutable:
        comandos.append([ejecutable, "serve"])
    return comandos


SLOW_START_TIMEOUT: float = 150.0


def _port_open(base_url: str) -> bool:
    import socket

    url = urlparse(base_url)
    try:
        with socket.create_connection((url.hostname or "127.0.0.1", url.port or 11434), timeout=1):
            return True
    except OSError:
        return False


def ensure_running(base_url: str, timeout: float = START_TIMEOUT) -> bool:
    """
    Si Ollama (local) no responde, lo abre en segundo plano y espera a que esté listo.
    Así JotaPe funciona aunque hayas cerrado Ollama o aún no haya arrancado con Windows.
    """
    import subprocess
    import time

    if not is_ollama(base_url) or is_running(base_url):
        return True
    if (urlparse(base_url).hostname or "") not in LOCAL_HOSTS:
        return False
    for comando in _ollama_commands():
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0) \
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(comando, creationflags=flags, close_fds=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        except OSError as exc:
            logger.warning("No se pudo arrancar Ollama con %s: %s", comando, exc)
            continue
        logger.info("Ollama estaba cerrado: arrancándolo (%s)…", comando[0])
        limite = time.monotonic() + timeout
        lento = False
        while time.monotonic() < limite:
            if is_running(base_url):
                logger.info("Ollama listo.")
                return True
            # Su puerto ya escucha pero aún no contesta (p. ej. buscando la GPU al volver de la
            # suspensión, medido: ~2 min): se le da más tiempo en vez de lanzar otro Ollama.
            if not lento and time.monotonic() > limite - 1 and _port_open(base_url):
                lento = True
                limite = time.monotonic() + SLOW_START_TIMEOUT
                logger.info("Ollama arranca despacio: espero hasta %.0f s más.", SLOW_START_TIMEOUT)
            time.sleep(0.5)
        if lento:
            break
    logger.warning("Ollama no responde y no se pudo arrancar.")
    return False


def _derived_name(model: str, num_ctx: int) -> str:
    base = model.removesuffix(":latest").replace(":", "-")
    return f"{base}-ctx{num_ctx // 1024}k"


def _installed_models(root: str) -> set[str]:
    data = requests.get(f"{root}/api/tags", timeout=HTTP_TIMEOUT).json()
    nombres: set[str] = set()
    for m in data.get("models", []):
        nombre = m.get("name", "")
        nombres.add(nombre)
        nombres.add(nombre.removesuffix(":latest"))
    return nombres


def prepare_model(base_url: str, model: str, num_ctx: int) -> str:
    """Devuelve el modelo a usar: la variante con num_ctx fijado, o el original si algo falla."""
    root = native_root(base_url)
    derivado = _derived_name(model, num_ctx)
    try:
        instalados = _installed_models(root)
        if derivado in instalados:
            return derivado
        if model not in instalados:
            logger.warning("El modelo '%s' no está instalado en Ollama (ollama pull %s).", model, model)
            return model
        resp = requests.post(
            f"{root}/api/create",
            json={"model": derivado, "from": model, "parameters": {"num_ctx": num_ctx}, "stream": False},
            timeout=CREATE_TIMEOUT,
        )
        resp.raise_for_status()
        logger.info("Creado '%s' (contexto %d) a partir de '%s'.", derivado, num_ctx, model)
        return derivado
    except Exception as exc:
        logger.warning("No se pudo preparar '%s' en Ollama (%s); se usa '%s'.", derivado, exc, model)
        return model


def warm_up(base_url: str, model: str, keep_alive: str) -> None:
    """Carga el modelo en memoria en segundo plano (petición vacía a /api/generate)."""

    def cargar() -> None:
        try:
            requests.post(
                f"{native_root(base_url)}/api/generate",
                json={"model": model, "keep_alive": keep_alive},
                timeout=WARMUP_TIMEOUT,
            )
        except Exception as exc:
            logger.info("Precarga del modelo omitida: %s", exc)

    threading.Thread(target=cargar, daemon=True, name="ollama-warmup").start()
