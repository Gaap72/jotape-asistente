"""
Descarga los modelos de voz que no se suben a git (~690 MB en total) a models/:

  - Whisper small (~464 MB): entiende tus órdenes.
  - Whisper base  (~142 MB): vigila la palabra de activación.
  - Voz Piper es_MX-claude-high (~63 MB): responde hablando.

    venv\\Scripts\\python descargar_modelos.py

Los que ya estén descargados se saltan.
"""

import sys
import urllib.request
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
MODELS_DIR = PROJECT_DIR / "models"
PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_MX/claude/high/"
PIPER_FILES = ("es_MX-claude-high.onnx", "es_MX-claude-high.onnx.json")
WHISPER_MODELS = ("small", "base")


def descargar_piper() -> None:
    destino = MODELS_DIR / "voz"
    destino.mkdir(parents=True, exist_ok=True)
    for nombre in PIPER_FILES:
        ruta = destino / nombre
        if ruta.exists():
            print(f"✓ {ruta.relative_to(PROJECT_DIR)} ya está")
            continue
        print(f"↓ {nombre}…")
        urllib.request.urlretrieve(PIPER_BASE + nombre, ruta)


def descargar_whisper() -> None:
    from faster_whisper import download_model

    for modelo in WHISPER_MODELS:
        destino = MODELS_DIR / f"whisper-{modelo}"
        if (destino / "model.bin").exists():
            print(f"✓ {destino.relative_to(PROJECT_DIR)} ya está")
            continue
        print(f"↓ Whisper {modelo}…")
        download_model(modelo, output_dir=str(destino))


def descargar_tiktoken() -> None:
    """Diccionario para contar tokens: se guarda en models/tiktoken para funcionar sin internet."""
    import os

    os.environ["TIKTOKEN_CACHE_DIR"] = str(MODELS_DIR / "tiktoken")
    import tiktoken

    tiktoken.get_encoding("cl100k_base")
    print("✓ models/tiktoken listo")


if __name__ == "__main__":
    try:
        descargar_piper()
        descargar_whisper()
        descargar_tiktoken()
    except Exception as exc:
        sys.exit(f"Error descargando modelos: {exc}")
    print("Listo: modelos de voz en models/.")
