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
