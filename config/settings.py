"""
Configuración central. Se lee de variables de entorno y del archivo .env
de la raíz del proyecto (ver .env.example).

- API_KEY / MODEL / BASE_URL       -> modelo principal del agente (por defecto Ollama local).
- OPENAI_API_KEY / OPENAI_BASE_URL -> solo herramientas multimedia (Whisper, DALL-E, visión).
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

_PROJECT_DIR = Path(__file__).resolve().parent.parent

# Sin internet: el diccionario de tokens (tiktoken) vive en el proyecto, no en la carpeta
# temporal de Windows (que se limpia), y las librerías de modelos no buscan actualizaciones.
os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(_PROJECT_DIR / "models" / "tiktoken"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv es opcional
    pass

DEFAULT_MODEL: str = "qwen3:4b-instruct"  # medido con evaluar.py: 8/9 frente a 6/9 de llama3.1
DEFAULT_BASE_URL: str = "http://localhost:11434/v1"
DEFAULT_OPENAI_BASE_URL: str = "https://api.openai.com/v1"
DEFAULT_MEMORY_FILE: str = str(Path(__file__).resolve().parent.parent / "data" / "memoria.json")
DEFAULT_NOTES_FILE: str = str(Path(__file__).resolve().parent.parent / "data" / "notas.md")
DEFAULT_REMINDERS_FILE: str = str(Path(__file__).resolve().parent.parent / "data" / "recordatorios.json")
DEFAULT_HISTORY_DIR: str = str(Path(__file__).resolve().parent.parent / "data" / "chats")


def _parse_bool(valor: str) -> bool:
    return valor.strip().lower() not in ("0", "false", "no", "off")


def _parse_dirs(valor: str) -> list[str]:
    """ALLOWED_DIRS admite varias carpetas separadas por ';'."""
    return [os.path.expanduser(d.strip()) for d in valor.split(";") if d.strip()]


@dataclass
class Settings:
    api_key: str = ""
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    max_tokens: int = 1500
    temperature: float = 0.7
    tool_timeout: int = 30
    max_tool_retries: int = 2
    context_window_size: int = 8192
    auto_summarize_threshold: float = 0.85
    openai_api_key: str = ""
    openai_base_url: str = DEFAULT_OPENAI_BASE_URL
    github_token: Optional[str] = None
    default_workspace: str = os.path.expanduser("~")
    allowed_dirs: list[str] = field(default_factory=lambda: [os.path.expanduser("~")])
    confirm_actions: bool = True
    keep_alive: str = "30m"
    ollama_auto_ctx: bool = True
    ollama_autostart: bool = True
    memory_file: str = DEFAULT_MEMORY_FILE
    history_dir: str = DEFAULT_HISTORY_DIR
    notes_file: str = DEFAULT_NOTES_FILE
    reminders_file: str = DEFAULT_REMINDERS_FILE
    history_enabled: bool = True
    voice_wake_word: str = "JotaPe"
    voice_wake_aliases: list[str] = field(default_factory=lambda: ["JP", "jota pe", "yota pe"])
    voice_vocabulary: list[str] = field(default_factory=list)
    voice_barge_in: bool = True
    voice_notify: bool = True
    quick_actions: bool = True
    tool_router: bool = True  # el modelo elige qué herramientas hacen falta (frases vagas)
    file_index: bool = True  # índice de tus archivos en data/indice.db (búsquedas instantáneas)
    task_memory: bool = True  # recuerda cómo resolvió peticiones ya hechas y las repite sin pensar
    voice_reply: bool = True
    voice_stt_model: str = "models/whisper-small"
    voice_wake_model: str = "models/whisper-base"
    voice_stt_device: str = "auto"
    voice_tts_model: str = "models/voz/es_MX-claude-high.onnx"
    voice_max_chars: int = 800

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            api_key=os.getenv("API_KEY", ""),
            model=os.getenv("MODEL", DEFAULT_MODEL),
            base_url=os.getenv("BASE_URL", DEFAULT_BASE_URL),
            max_tokens=int(os.getenv("MAX_TOKENS", "1500")),
            temperature=float(os.getenv("TEMPERATURE", "0.7")),
            tool_timeout=int(os.getenv("TOOL_TIMEOUT", "30")),
            max_tool_retries=int(os.getenv("MAX_TOOL_RETRIES", "2")),
            context_window_size=int(os.getenv("CONTEXT_WINDOW_SIZE", "8192")),
            auto_summarize_threshold=float(os.getenv("AUTO_SUMMARIZE_THRESHOLD", "0.85")),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_base_url=os.getenv("OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL),
            github_token=os.getenv("GITHUB_TOKEN") or None,
            default_workspace=os.getenv("DEFAULT_WORKSPACE", os.path.expanduser("~")),
            allowed_dirs=_parse_dirs(os.getenv("ALLOWED_DIRS", "")) or [os.path.expanduser("~")],
            confirm_actions=_parse_bool(os.getenv("CONFIRM_ACTIONS", "true")),
            keep_alive=os.getenv("KEEP_ALIVE", "30m"),
            ollama_auto_ctx=_parse_bool(os.getenv("OLLAMA_AUTO_CTX", "true")),
            ollama_autostart=_parse_bool(os.getenv("OLLAMA_AUTOSTART", "true")),
            memory_file=os.getenv("MEMORY_FILE", DEFAULT_MEMORY_FILE),
            history_dir=os.getenv("HISTORY_DIR", DEFAULT_HISTORY_DIR),
            notes_file=os.getenv("NOTES_FILE", DEFAULT_NOTES_FILE),
            reminders_file=os.getenv("REMINDERS_FILE", DEFAULT_REMINDERS_FILE),
            history_enabled=_parse_bool(os.getenv("HISTORY_ENABLED", "true")),
            voice_wake_word=os.getenv("VOICE_WAKE_WORD", "JotaPe"),
            voice_wake_aliases=[a.strip() for a in os.getenv("VOICE_WAKE_ALIASES", "JP;jota pe;yota pe").split(";") if a.strip()],
            voice_reply=_parse_bool(os.getenv("VOICE_REPLY", "true")),
            voice_vocabulary=[a.strip() for a in os.getenv("VOICE_VOCABULARY", "").split(";") if a.strip()],
            voice_barge_in=_parse_bool(os.getenv("VOICE_BARGE_IN", "true")),
            voice_notify=_parse_bool(os.getenv("VOICE_NOTIFY", "true")),
            quick_actions=_parse_bool(os.getenv("QUICK_ACTIONS", "true")),
            tool_router=_parse_bool(os.getenv("TOOL_ROUTER", "true")),
            file_index=_parse_bool(os.getenv("FILE_INDEX", "true")),
            task_memory=_parse_bool(os.getenv("TASK_MEMORY", "true")),
            voice_stt_model=os.getenv("VOICE_STT_MODEL", "models/whisper-small"),
            voice_wake_model=os.getenv("VOICE_WAKE_MODEL", "models/whisper-base"),
            voice_stt_device=os.getenv("VOICE_STT_DEVICE", "auto").strip().lower(),
            voice_tts_model=os.getenv("VOICE_TTS_MODEL", "models/voz/es_MX-claude-high.onnx"),
            voice_max_chars=int(os.getenv("VOICE_MAX_CHARS", "800")),
        )

    def validate(self) -> list[str]:
        errors = []
        if self.max_tokens <= 0:
            errors.append("MAX_TOKENS debe ser positivo")
        if not 0 <= self.temperature <= 2:
            errors.append("TEMPERATURE debe estar entre 0 y 2")
        if self.tool_timeout <= 0:
            errors.append("TOOL_TIMEOUT debe ser positivo")
        if self.context_window_size <= 1000:
            errors.append("CONTEXT_WINDOW_SIZE demasiado pequeño")
        if self.max_tokens >= self.context_window_size // 2:
            errors.append("MAX_TOKENS ocupa más de la mitad de CONTEXT_WINDOW_SIZE; quedará poco sitio para el historial")
        return errors


settings = Settings.from_env()
