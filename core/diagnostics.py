"""
Diagnóstico (core/diagnostics.py): `python main.py --diagnostico`.

Revisa todo lo que JotaPe necesita en este equipo y dice cómo arreglar lo que falte.
Pensado para el primer arranque en una computadora nueva (ver instalar.ps1).
"""

import importlib
import os
import platform
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from config.settings import settings

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
REQUIRED_MODULES = ("openai", "tiktoken", "requests", "dotenv", "send2trash", "ddgs")
OPTIONAL_MODULES = {
    "faster_whisper": "voz (entender)", "piper": "voz (hablar)", "sounddevice": "micrófono y altavoces",
    "keyboard": "atajos y escribir", "pyperclip": "portapapeles", "pystray": "icono en la bandeja",
    "pygetwindow": "ventanas", "flask": "interfaz web", "PIL": "capturas de pantalla",
    "webview": "app de escritorio",
}


@dataclass
class Check:
    nombre: str
    ok: bool
    detalle: str
    arreglo: str = ""
    obligatorio: bool = True


def _check(nombre: str, fn: Callable[[], Check]) -> Check:
    try:
        return fn()
    except Exception as exc:  # un fallo de la comprobación nunca debe tumbar el diagnóstico
        return Check(nombre, False, f"{type(exc).__name__}: {exc}")


def _ruta(relativa: str) -> Path:
    ruta = Path(relativa).expanduser()
    return ruta if ruta.is_absolute() else PROJECT_DIR / ruta


def check_python() -> Check:
    v = sys.version_info
    ok = v >= (3, 11)
    en_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    return Check("Python", ok, f"{platform.python_version()} ({'venv' if en_venv else 'SIN venv'})",
                 "Instala Python 3.11 o más nuevo (probado con 3.14) y ejecuta instalar.ps1")


def check_modules() -> List[Check]:
    faltan = []
    for m in REQUIRED_MODULES:
        try:
            importlib.import_module(m)
        except ImportError:
            faltan.append(m)
    checks = [Check("Paquetes básicos", not faltan, "todos instalados" if not faltan else "faltan: " + ", ".join(faltan),
                    "venv\\Scripts\\python -m pip install -r requirements.txt")]
    opcionales = []
    for m, uso in OPTIONAL_MODULES.items():
        try:
            importlib.import_module(m)
        except Exception:
            opcionales.append(f"{m} ({uso})")
    checks.append(Check("Paquetes opcionales", not opcionales, "todos instalados" if not opcionales else "faltan: " + ", ".join(opcionales),
                        "venv\\Scripts\\python -m pip install -r requirements.txt", obligatorio=False))
    return checks


def check_env() -> Check:
    existe = (PROJECT_DIR / ".env").exists()
    return Check("Configuración (.env)", existe, "presente" if existe else "no existe (se usan valores por defecto)",
                 "copy .env.example .env", obligatorio=False)


def check_ollama() -> List[Check]:
    import requests

    from core import ollama_setup

    raiz = ollama_setup.native_root(settings.base_url)
    try:
        modelos = {m["name"] for m in requests.get(f"{raiz}/api/tags", timeout=5).json().get("models", [])}
    except Exception as exc:
        return [Check("Ollama", False, f"no responde en {raiz} ({type(exc).__name__})",
                      "Instala Ollama (ollama.com/download) y ábrelo; luego ejecuta instalar.ps1")]
    nombres = modelos | {m.removesuffix(":latest") for m in modelos}
    tiene = settings.model in nombres
    return [
        Check("Ollama", True, f"funcionando en {raiz}"),
        Check(f"Modelo {settings.model}", tiene, "instalado" if tiene else "no está instalado",
              f"ollama pull {settings.model}  (o copia la carpeta ollama-modelos de tu respaldo)"),
    ]


def check_gpu() -> Check:
    from core.voice import CUDA_DLL_DIRS

    try:
        import ctranslate2

        gpus = ctranslate2.get_cuda_device_count()
    except Exception:
        gpus = 0
    cublas = any((d / "cublas64_12.dll").exists() for d in CUDA_DLL_DIRS)
    if gpus and cublas:
        return Check("GPU para la voz", True, f"{gpus} GPU NVIDIA + cuBLAS de Ollama", obligatorio=False)
    motivo = "sin GPU NVIDIA" if not gpus else "falta el cuBLAS que trae Ollama"
    return Check("GPU para la voz", False, f"{motivo}: la voz irá en CPU (~2 s por frase)", "Opcional: GPU NVIDIA + Ollama instalado",
                 obligatorio=False)


def check_models() -> List[Check]:
    piper_ok = _ruta(settings.voice_tts_model).exists()
    stt_ok = (_ruta(settings.voice_stt_model) / "model.bin").exists()
    wake_ok = (_ruta(settings.voice_wake_model) / "model.bin").exists()
    tok_ok = any(Path(os.environ.get("TIKTOKEN_CACHE_DIR", "")).glob("*"))
    faltan = [n for n, ok in (("Whisper small", stt_ok), ("Whisper base", wake_ok), ("voz Piper", piper_ok), ("tiktoken", tok_ok)) if not ok]
    return [Check("Modelos locales", not faltan, "todos descargados" if not faltan else "faltan: " + ", ".join(faltan),
                  "venv\\Scripts\\python descargar_modelos.py  (o copia la carpeta models de tu respaldo)", obligatorio=False)]


def check_audio() -> Check:
    import sounddevice as sd

    entrada = sd.query_devices(kind="input")["name"]
    salida = sd.query_devices(kind="output")["name"]
    return Check("Micrófono y altavoces", True, f"micro: {entrada} · salida: {salida}", obligatorio=False)


def check_ocr() -> Check:
    salida = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null; "
         "[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | % { $_.LanguageTag }"],
        capture_output=True, text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    idiomas = salida.stdout.split()
    espanol = any(i.startswith("es") for i in idiomas)
    return Check("Leer la pantalla (OCR)", espanol, ", ".join(idiomas) or "sin idiomas",
                 "Configuración de Windows > Idioma: añade Español con «Reconocimiento óptico de caracteres»", obligatorio=False)


def check_folders() -> Check:
    existen = [d for d in settings.allowed_dirs if Path(d).expanduser().is_dir()]
    faltan = [d for d in settings.allowed_dirs if d not in existen]
    return Check("Carpetas permitidas", bool(existen), "; ".join(existen) + (f" (no existen: {'; '.join(faltan)})" if faltan else ""),
                 "Ajusta ALLOWED_DIRS en .env a carpetas de este equipo")


def check_data() -> Check:
    datos = PROJECT_DIR / "data"
    datos.mkdir(exist_ok=True)
    prueba = datos / ".prueba_escritura"
    prueba.write_text("ok")
    prueba.unlink()
    recuerdos = 0
    try:
        from core.memory import get_memory

        recuerdos = len(get_memory().all())
    except Exception:
        pass
    chats = len(list(Path(settings.history_dir).glob("*.json"))) if Path(settings.history_dir).is_dir() else 0
    return Check("Tus datos", True, f"{recuerdos} recuerdos, {chats} chats", obligatorio=False)


def check_autostart() -> Check:
    inicio = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "JotaPe.lnk"
    return Check("Arranque con Windows", inicio.exists(), "instalado" if inicio.exists() else "no instalado",
                 "powershell -ExecutionPolicy Bypass -File instalar_inicio.ps1", obligatorio=False)


def run_checks() -> List[Check]:
    resultados: List[Check] = [_check("Python", check_python)]
    resultados += check_modules()
    resultados.append(_check("Configuración (.env)", check_env))
    resultados += check_ollama()
    for nombre, fn in (("GPU para la voz", check_gpu), ("Micrófono y altavoces", check_audio),
                       ("Leer la pantalla (OCR)", check_ocr), ("Carpetas permitidas", check_folders),
                       ("Tus datos", check_data), ("Arranque con Windows", check_autostart)):
        resultados.append(_check(nombre, fn))
    resultados += check_models()
    return resultados


def print_report(resultados: Optional[List[Check]] = None) -> bool:
    """Imprime la tabla. Devuelve True si todo lo obligatorio está bien."""
    resultados = resultados if resultados is not None else run_checks()
    print("\n🩺 Diagnóstico de JotaPe\n")
    for c in resultados:
        icono = "✅" if c.ok else ("❌" if c.obligatorio else "⚠️ ")
        print(f"  {icono} {c.nombre:24} {c.detalle}")
        if not c.ok and c.arreglo:
            print(f"     → {c.arreglo}")
    graves = [c for c in resultados if not c.ok and c.obligatorio]
    print("\n" + ("Todo lo necesario está listo." if not graves else f"Hay {len(graves)} problema(s) que impiden usarlo.") + "\n")
    return not graves
