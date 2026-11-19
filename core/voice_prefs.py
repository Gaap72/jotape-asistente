"""
Preferencias de la voz que se cambian hablando y se recuerdan (core/voice_prefs.py).

data/voz.json guarda la velocidad, el volumen y la voz elegida. Se cambian con
«habla más rápido / más despacio / normal», «habla más alto / más bajo» y
«cambia de voz» (rota entre las voces .onnx que haya en models/voz/).
"""

import json
import logging
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
PREFS_FILE: Path = PROJECT_DIR / "data" / "voz.json"
VOICES_DIR: Path = PROJECT_DIR / "models" / "voz"
SPEED_MIN, SPEED_MAX, SPEED_STEP = 0.6, 1.8, 0.15
VOLUME_MIN, VOLUME_MAX, VOLUME_STEP = 0.3, 1.5, 0.2

_lock = threading.Lock()


@dataclass
class VoicePrefs:
    velocidad: float = 1.0  # 1 = normal; 1.3 = 30 % más rápido
    volumen: float = 1.0
    voz: str = ""  # ruta relativa al proyecto; vacío = VOICE_TTS_MODEL

    @property
    def length_scale(self) -> float:
        """Piper mide la duración, no la velocidad: más rápido = escala menor."""
        return round(1.0 / self.velocidad, 3)

    def model_path(self) -> str:
        return self.voz or settings.voice_tts_model


def load() -> VoicePrefs:
    try:
        if PREFS_FILE.exists():
            datos = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
            return VoicePrefs(**{k: v for k, v in datos.items() if k in VoicePrefs.__dataclass_fields__})
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("Preferencias de voz ilegibles (%s); se usan las de serie.", exc)
    return VoicePrefs()


def save(prefs: VoicePrefs) -> None:
    with _lock:
        PREFS_FILE.parent.mkdir(parents=True, exist_ok=True)
        PREFS_FILE.write_text(json.dumps(asdict(prefs), ensure_ascii=False, indent=2), encoding="utf-8")


def _limitar(valor: float, minimo: float, maximo: float) -> float:
    return round(min(maximo, max(minimo, valor)), 2)


def available_voices() -> List[str]:
    """Voces Piper descargadas (rutas relativas al proyecto)."""
    if not VOICES_DIR.is_dir():
        return []
    return sorted(str(p.relative_to(PROJECT_DIR)).replace("\\", "/") for p in VOICES_DIR.glob("*.onnx"))


def apply_change(cambio: str) -> tuple[VoicePrefs, str]:
    """
    Aplica un cambio ('faster', 'slower', 'normal', 'louder', 'quieter', 'next_voice')
    y devuelve (preferencias nuevas, frase para confirmarlo en voz alta).
    """
    prefs = load()
    if cambio == "faster":
        prefs.velocidad = _limitar(prefs.velocidad + SPEED_STEP, SPEED_MIN, SPEED_MAX)
        frase = "Hablo más rápido." if prefs.velocidad < SPEED_MAX else "Esta es mi velocidad máxima."
    elif cambio == "slower":
        prefs.velocidad = _limitar(prefs.velocidad - SPEED_STEP, SPEED_MIN, SPEED_MAX)
        frase = "Hablo más despacio." if prefs.velocidad > SPEED_MIN else "Esta es mi velocidad mínima."
    elif cambio == "normal":
        prefs.velocidad, prefs.volumen = 1.0, 1.0
        frase = "Vuelvo a mi velocidad y volumen normales."
    elif cambio == "louder":
        prefs.volumen = _limitar(prefs.volumen + VOLUME_STEP, VOLUME_MIN, VOLUME_MAX)
        frase = "Hablo más alto."
    elif cambio == "quieter":
        prefs.volumen = _limitar(prefs.volumen - VOLUME_STEP, VOLUME_MIN, VOLUME_MAX)
        frase = "Hablo más bajo."
    elif cambio == "next_voice":
        voces = available_voices()
        if len(voces) < 2:
            return prefs, "Solo tengo una voz instalada. Puedes descargar otra voz de Piper en la carpeta models/voz."
        actual = prefs.model_path().replace("\\", "/")
        siguiente = voces[(voces.index(actual) + 1) % len(voces)] if actual in voces else voces[0]
        prefs.voz = siguiente
        frase = "Así suena mi nueva voz."
    else:
        raise ValueError(f"Cambio de voz desconocido: {cambio}")
    save(prefs)
    logger.info("Preferencias de voz: %s", prefs)
    return prefs, frase


def describe(prefs: Optional[VoicePrefs] = None) -> str:
    prefs = prefs or load()
    return f"velocidad {prefs.velocidad:.2f}×, volumen {prefs.volumen:.0%}, voz {Path(prefs.model_path()).stem}"
