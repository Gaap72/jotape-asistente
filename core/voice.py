"""
Voz (core/voice.py): hablarle al agente, que responda en voz alta y activarlo diciendo su nombre.

Todo funciona en local, sin internet:
- Micrófono -> texto: faster-whisper (modelo en VOICE_STT_MODEL, por defecto models/whisper-small).
- Texto -> voz: Piper (voz en VOICE_TTS_MODEL, por defecto models/voz/es_MX-claude-high.onnx).
- Detección de habla: por energía (RMS) con calibración del ruido ambiente.
- Palabra de activación: VOICE_WAKE_WORD («JotaPe») y sus variantes (VOICE_WAKE_ALIASES).

Las librerías pesadas se cargan solo cuando se usa la voz, así el resto del agente
arranca igual de rápido y funciona aunque no estén instaladas.
"""

import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from config.settings import settings
from core.vocabulary import build_prompt, build_vocabulary, correct_words

logger = logging.getLogger(__name__)

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
SAMPLE_RATE: int = 16000  # lo que espera Whisper
BLOCK_SECONDS: float = 0.03
CALIBRATION_SECONDS: float = 0.6
MIN_THRESHOLD: float = 0.008  # RMS mínimo para considerar que alguien habla
NOISE_FACTOR: float = 3.0
SPEECH_START_BLOCKS: int = 4  # ~0,12 s seguidos por encima del umbral
PRE_ROLL_SECONDS: float = 0.3  # audio previo que se conserva para no cortar la primera sílaba
MIN_UTTERANCE_SECONDS: float = 0.35

YES_WORDS = frozenset({"si", "sí", "claro", "adelante", "hazlo", "dale", "correcto", "afirmativo", "ok", "okay", "vale"})
NO_WORDS = frozenset({"no", "cancela", "cancelar", "negativo", "alto", "detente", "nunca"})


# ------------------------------------------------------------------ texto puro
def normalize(texto: str) -> str:
    """minúsculas, sin acentos, solo letras/números separados por un espacio."""
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn"
    )
    return " ".join(re.sub(r"[^a-z0-9ñ]+", " ", sin_acentos).split())


def _wake_patterns() -> List[re.Pattern[str]]:
    alias = [settings.voice_wake_word, *settings.voice_wake_aliases]
    patrones = []
    for a in alias:
        letras = normalize(a).replace(" ", "")
        if letras:
            # «jotape» acepta «jota pe», «jotape»; «jp» acepta «j p», «jp».
            # Whisper a veces pega el «oye» al nombre («OJP», «oyejp»): se admite delante.
            # Un alias de dos letras (JP) admite «JPE»: Whisper lo escribe así a menudo (medido).
            final = "e?" if len(letras) == 2 else ""
            patrones.append(re.compile(r"\b(?:o(?:ye)?\s*)?" + r"\s*".join(map(re.escape, letras)) + final + r"\b"))
    return patrones


def find_wake_word(texto: str) -> Tuple[bool, str]:
    """
    ¿El texto contiene la palabra de activación? Devuelve (encontrada, orden_que_sigue).
    'Oye JotaPe, busca el clima' -> (True, 'busca el clima').
    """
    plano = normalize(texto)
    for patron in _wake_patterns():
        m = patron.search(plano)
        if m:
            return True, _resto_original(texto, plano[m.end():])
    return False, ""


def _resto_original(original: str, resto_normalizado: str) -> str:
    """Recupera la orden con sus acentos y signos a partir de la parte normalizada que sigue al nombre."""
    resto_normalizado = resto_normalizado.strip()
    if not resto_normalizado:
        return ""
    palabras = resto_normalizado.split()
    tokens = re.findall(r"\S+", original)
    # Busca desde el final el punto del original donde empiezan las mismas palabras.
    for i in range(len(tokens)):
        if normalize(" ".join(tokens[i:])) == resto_normalizado:
            return " ".join(tokens[i:]).lstrip(",.;:¡!¿? ").strip()
    return " ".join(palabras)


def is_yes(texto: str) -> Optional[bool]:
    """True si la respuesta hablada es afirmativa, False si es negativa, None si no está claro."""
    palabras = set(normalize(texto).split())
    si = bool(palabras & {normalize(w) for w in YES_WORDS})
    no = bool(palabras & NO_WORDS)
    if si and not no:
        return True
    if no:
        return False
    return None


STOP_SPEAKING_WORDS = frozenset({"silencio", "basta", "callate", "detente", "alto", "stop", "suficiente"})
BARGE_IN_MAX_SECONDS: float = 3.0
BARGE_IN_SILENCE_END: float = 0.4


def detect_interruption(oido: str, hablado: str) -> Optional[str]:
    """
    Mientras el asistente habla, ¿lo que se oyó es una interrupción del usuario?
    Devuelve None si no; '' si solo pidió que se calle; o la nueva orden («JotaPe, abre Word»).
    El micrófono también capta el altavoz: se ignoran las palabras que forman parte de lo
    que el propio asistente está diciendo.
    """
    hablado_n = normalize(hablado)
    encontrado, orden = find_wake_word(oido)
    if encontrado and not find_wake_word(hablado)[0]:
        return orden
    palabras_hablado = set(hablado_n.split())
    for palabra in normalize(oido).split():
        if palabra in STOP_SPEAKING_WORDS and palabra not in palabras_hablado:
            return ""
    return None


def clean_for_speech(texto: str, max_chars: Optional[int] = None) -> str:
    """Quita lo que no se debe leer en voz alta (código, enlaces, markdown) y recorta."""
    max_chars = max_chars or settings.voice_max_chars
    t = re.sub(r"```.*?```", " Te dejo el código en pantalla. ", texto, flags=re.DOTALL)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    # Primero los enlaces markdown (se lee su texto) y después las URL sueltas.
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://[^\s)]+", "el enlace que ves en pantalla", t)
    t = re.sub(r"^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+", "", t, flags=re.MULTILINE)
    t = re.sub(r"[*_~|]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > max_chars:
        corte = t.rfind(".", 0, max_chars)
        t = t[: corte + 1 if corte > max_chars // 2 else max_chars] + " El resto está en pantalla."
    return t


# ------------------------------------------------------------ detección de habla
@dataclass
class VadConfig:
    threshold: float = MIN_THRESHOLD
    silence_end: float = 0.9  # segundos de silencio que cierran la frase
    max_seconds: float = 15.0


class SpeechSegmenter:
    """
    Recibe bloques de audio y decide cuándo empieza y termina una frase.
    Separado del micrófono para poder probarlo con audio sintético.
    """

    def __init__(self, config: VadConfig) -> None:
        self.cfg = config
        self.pre_roll: List["np.ndarray"] = []
        self.audio: List["np.ndarray"] = []
        self.hablando = False
        self.bloques_voz = 0
        self.silencio = 0.0
        self.duracion = 0.0

    def feed(self, bloque: "np.ndarray") -> Optional["np.ndarray"]:
        """Devuelve la frase completa (float32, 16 kHz) cuando termina; si no, None."""
        import numpy as np

        dur = len(bloque) / SAMPLE_RATE
        rms = float(np.sqrt(np.mean(np.square(bloque)))) if len(bloque) else 0.0
        voz = rms >= self.cfg.threshold

        if not self.hablando:
            self.pre_roll.append(bloque)
            max_pre = max(1, int(PRE_ROLL_SECONDS / max(dur, 1e-6)))
            self.pre_roll = self.pre_roll[-max_pre:]
            self.bloques_voz = self.bloques_voz + 1 if voz else 0
            if self.bloques_voz >= SPEECH_START_BLOCKS:
                self.hablando = True
                self.audio = list(self.pre_roll)
                self.duracion = sum(len(b) for b in self.audio) / SAMPLE_RATE
                self.silencio = 0.0
            return None

        self.audio.append(bloque)
        self.duracion += dur
        self.silencio = 0.0 if voz else self.silencio + dur
        if self.silencio >= self.cfg.silence_end or self.duracion >= self.cfg.max_seconds:
            frase = np.concatenate(self.audio)
            self.__init__(self.cfg)  # listo para la siguiente
            if len(frase) / SAMPLE_RATE < MIN_UTTERANCE_SECONDS:
                return None
            return frase.astype(np.float32)
        return None


# ------------------------------------------------------------------ motores
# Ollama ya trae cuBLAS para CUDA 12: con eso Whisper corre en la GPU sin descargar nada más
# (medido en una RTX 4050: 0,15 s por frase frente a 2,3 s en CPU).
CUDA_DLL_DIRS = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "lib" / "ollama" / "cuda_v12",
)
_cuda_ready: Optional[bool] = None


def _prepare_cuda() -> bool:
    """Añade las DLL de CUDA al buscador de Windows. Devuelve False si no hay GPU o librerías."""
    global _cuda_ready
    if _cuda_ready is None:
        _cuda_ready = False
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                for carpeta in CUDA_DLL_DIRS:
                    if (carpeta / "cublas64_12.dll").exists():
                        os.add_dll_directory(str(carpeta))
                        os.environ["PATH"] = f"{carpeta};{os.environ.get('PATH', '')}"
                        _cuda_ready = True
                        break
        except Exception as exc:
            logger.info("Sin CUDA para Whisper: %s", exc)
    return _cuda_ready


class SpeechToText:
    def __init__(self, model_path: Optional[str] = None, quick: bool = False) -> None:
        """
        quick=True: modelo para detectar el nombre (base) con un contexto mínimo.
        Medido: base + «Vocabulario: JotaPe, JP.» acierta 14/14 frente a 11/14 de small con la
        lista larga, que distrae a Whisper; y tarda 0,7 s frente a 2,3 s en CPU.
        """
        self.model_path = model_path or (settings.voice_wake_model if quick else settings.voice_stt_model)
        self.quick = quick
        self.device = "cpu"
        self._model = None
        self._lock = threading.Lock()
        self._vocab: Optional[List[str]] = None

    def _cargar(self):
        if self._model is None:
            import numpy as np
            from faster_whisper import WhisperModel

            ruta = Path(self.model_path)
            if not ruta.is_absolute():
                ruta = PROJECT_DIR / ruta
            origen = str(ruta) if ruta.exists() else self.model_path  # o un nombre: 'small', 'base'…
            inicio = time.perf_counter()
            modelo = None
            if settings.voice_stt_device in ("auto", "cuda") and _prepare_cuda():
                try:
                    modelo = WhisperModel(origen, device="cuda", compute_type="float16")
                    # La primera transcripción compila los núcleos de CUDA (~10 s): mejor ahora.
                    modelo.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language="es", without_timestamps=True)
                    self.device = "cuda"
                except Exception as exc:
                    logger.warning("Whisper en GPU no disponible (%s); se usa la CPU.", exc)
                    modelo = None
            if modelo is None:
                modelo = WhisperModel(origen, device="cpu", compute_type="int8")
                self.device = "cpu"
            self._model = modelo
            logger.info("Whisper %s cargado en %s (%.1fs)", Path(origen).name, self.device, time.perf_counter() - inicio)
        return self._model

    def transcribe(self, audio: "np.ndarray") -> str:
        with self._lock:
            segmentos, _ = self._cargar().transcribe(
                audio,
                language="es",
                beam_size=1,
                condition_on_previous_text=False,
                without_timestamps=True,
                # Lista de vocabulario (nombre, tus palabras, carpetas, apps). Debe ser una lista:
                # una frase que acabe en el nombre hace que Whisper lo «salte» (medido: 6/7 vs 7/7).
                initial_prompt=self._prompt(),
            )
            texto = " ".join(s.text for s in segmentos).strip()
        return texto if self.quick else correct_words(texto, self._vocabulario())

    def _vocabulario(self) -> List[str]:
        if self._vocab is None:
            self._vocab = build_vocabulary()
        return self._vocab

    def _prompt(self) -> str:
        if self.quick:
            nombres = [settings.voice_wake_word, *[a for a in settings.voice_wake_aliases if " " not in a.strip()]]
            return build_prompt(nombres)
        return build_prompt(self._vocabulario())

    def refresh_vocabulary(self) -> None:
        """Vuelve a leer carpetas, apps y tus palabras (tras /vocabulario)."""
        self._vocab = None


class TextToSpeech:
    def __init__(self, model_path: Optional[str] = None) -> None:
        self._fixed_model = model_path  # si se pasa, ignora la voz elegida en data/voz.json
        self._voice = None
        self._loaded_path: Optional[str] = None
        self._stop = threading.Event()

    @property
    def model_path(self) -> str:
        from core.voice_prefs import load

        return self._fixed_model or load().model_path()

    def _cargar(self):
        # Si se cambió de voz («cambia de voz»), se recarga.
        if self._voice is None or self._loaded_path != self.model_path:
            from piper import PiperVoice

            self._loaded_path = self.model_path
            ruta = Path(self.model_path)
            if not ruta.is_absolute():
                ruta = PROJECT_DIR / ruta
            if not ruta.exists():
                raise FileNotFoundError(f"No está la voz de Piper en '{ruta}' (VOICE_TTS_MODEL).")
            self._voice = PiperVoice.load(str(ruta))
        return self._voice

    def speak(self, texto: str) -> None:
        """Habla (bloquea hasta terminar o hasta stop()). Se dice frase a frase para empezar antes."""
        import numpy as np
        import sounddevice as sd

        texto = clean_for_speech(texto)
        if not texto:
            return
        from piper import SynthesisConfig

        from core.voice_prefs import load

        voz = self._cargar()
        prefs = load()
        config = SynthesisConfig(length_scale=prefs.length_scale, volume=prefs.volumen)
        self._stop.clear()
        for trozo in voz.synthesize(texto, syn_config=config):
            if self._stop.is_set():
                break
            audio = np.clip(trozo.audio_int16_array.astype(np.float32) / 32768, -1.0, 1.0)
            sd.play(audio, voz.config.sample_rate)
            while sd.get_stream().active:
                if self._stop.wait(0.05):
                    sd.stop()
                    return
        sd.wait()

    def stop(self) -> None:
        self._stop.set()


class Microphone:
    """Lee el micrófono por bloques y entrega frases completas."""

    def __init__(self) -> None:
        self.threshold = MIN_THRESHOLD

    def calibrate(self) -> float:
        """Mide el ruido ambiente para fijar el umbral de voz."""
        import numpy as np
        import sounddevice as sd

        grabacion = sd.rec(int(CALIBRATION_SECONDS * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
        sd.wait()
        ruido = float(np.sqrt(np.mean(np.square(grabacion))))
        self.threshold = max(MIN_THRESHOLD, ruido * NOISE_FACTOR)
        logger.info("Micrófono calibrado: ruido %.4f, umbral %.4f", ruido, self.threshold)
        return self.threshold

    def listen(
        self,
        start_timeout: Optional[float] = None,
        max_seconds: float = 15.0,
        silence_end: float = 0.9,
        stop: Optional[threading.Event] = None,
    ) -> Optional["np.ndarray"]:
        """
        Espera a que alguien hable y devuelve la frase. None si pasa 'start_timeout'
        sin hablar o si se activa 'stop'.
        """
        import sounddevice as sd

        seg = SpeechSegmenter(VadConfig(self.threshold, silence_end, max_seconds))
        bloque = int(BLOCK_SECONDS * SAMPLE_RATE)
        inicio = time.monotonic()
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=bloque) as stream:
            while True:
                if stop is not None and stop.is_set():
                    return None
                datos, _ = stream.read(bloque)
                frase = seg.feed(datos[:, 0].copy())
                if frase is not None:
                    return frase
                if start_timeout is not None and not seg.hablando and time.monotonic() - inicio > start_timeout:
                    return None


# ------------------------------------------------------------- asistente de voz
class VoiceAssistant:
    """
    Junta micrófono, Whisper y Piper. La interfaz (consola o GUI) decide qué hacer
    con el texto reconocido; aquí solo se escucha, se detecta el nombre y se habla.
    """

    def __init__(self) -> None:
        self.mic = Microphone()
        self.stt = SpeechToText()
        # Dos etapas: un Whisper pequeño vigila el nombre (rápido, poca CPU mientras juegas)
        # y el grande solo transcribe la orden. Sin el modelo pequeño, el grande hace todo.
        ruta_rapido = Path(settings.voice_wake_model)
        if not ruta_rapido.is_absolute():
            ruta_rapido = PROJECT_DIR / ruta_rapido
        self.wake_stt = SpeechToText(quick=True) if ruta_rapido.exists() else self.stt
        self.tts = TextToSpeech()
        self._calibrado = False

    def prepare(self) -> None:
        """Carga modelos y calibra (la primera vez tarda unos segundos)."""
        self.stt._cargar()
        if self.wake_stt is not self.stt:
            self.wake_stt._cargar()
        if settings.voice_reply:
            self.tts._cargar()
        if not self._calibrado:
            self.mic.calibrate()
            self._calibrado = True

    def hear(self, start_timeout: Optional[float] = 8.0, stop: Optional[threading.Event] = None) -> str:
        """Escucha una frase y la devuelve como texto ('' si no se oyó nada)."""
        audio = self.mic.listen(start_timeout=start_timeout, stop=stop)
        if audio is None:
            return ""
        inicio = time.perf_counter()
        texto = self.stt.transcribe(audio)
        logger.info("VOZ (%.1fs audio, %.1fs STT): %s", len(audio) / SAMPLE_RATE, time.perf_counter() - inicio, texto)
        return texto

    def say(self, texto: str, interruptible: bool = True) -> Optional[str]:
        """
        Dice el texto. Si VOICE_BARGE_IN está activo y 'interruptible', mientras habla escucha:
        «silencio/basta» lo calla y «JotaPe, …» lo calla y devuelve esa nueva orden.
        Devuelve None si terminó de hablar; '' si lo callaron; o la nueva orden.
        """
        if not (settings.voice_reply and texto):
            return None
        interrupcion: List[str] = []
        fin = threading.Event()
        vigilante = None
        if interruptible and settings.voice_barge_in:
            vigilante = threading.Thread(target=self._vigilar, args=(texto, fin, interrupcion), daemon=True)
            vigilante.start()
        try:
            self.tts.speak(texto)
        except Exception as exc:
            logger.warning("No se pudo hablar: %s", exc)
        finally:
            fin.set()
            if vigilante is not None:
                vigilante.join(timeout=BARGE_IN_MAX_SECONDS + 5)
        return interrupcion[0] if interrupcion else None

    def _vigilar(self, hablado: str, fin: threading.Event, interrupcion: List[str]) -> None:
        """Hilo que escucha mientras se habla y para la voz si el usuario interrumpe."""
        while not fin.is_set():
            try:
                audio = self.mic.listen(max_seconds=BARGE_IN_MAX_SECONDS, silence_end=BARGE_IN_SILENCE_END, stop=fin)
            except Exception as exc:
                logger.info("Sin escucha durante la voz: %s", exc)
                return
            if audio is None:
                return
            oido = self.wake_stt.transcribe(audio)
            orden = detect_interruption(oido, hablado)
            if orden:  # nueva orden: se transcribe bien con el modelo grande
                orden = self._command_text(audio, oido) or orden
            if orden is not None:
                logger.info("Interrumpido mientras hablaba: %r", oido)
                interrupcion.append(orden)
                self.tts.stop()
                return

    def wait_for_command(
        self,
        stop: threading.Event,
        on_wake: Optional[Callable[[], None]] = None,
    ) -> Optional[str]:
        """
        Escucha hasta oír el nombre del asistente y devuelve la orden.
        «JotaPe, busca el clima» -> 'busca el clima'. Si solo se dice el nombre,
        responde «¿Sí?» y escucha la orden. None si se detuvo.
        """
        while not stop.is_set():
            audio = self.mic.listen(max_seconds=12.0, stop=stop)
            if audio is None:
                return None
            inicio = time.perf_counter()
            texto = self.wake_stt.transcribe(audio)
            encontrado, orden = find_wake_word(texto)
            logger.info("Escucha (%.2fs): %r -> activación=%s", time.perf_counter() - inicio, texto, encontrado)
            if not encontrado:
                continue
            if on_wake is not None:
                on_wake()
            if orden and len(normalize(orden)) > 2:
                return self._command_text(audio, texto) or orden
            self.say("¿Sí?", interruptible=False)
            orden = self.hear(start_timeout=6.0, stop=stop)
            if orden:
                return orden
        return None

    def _command_text(self, audio: "np.ndarray", texto_rapido: str) -> str:
        """
        Segunda etapa: la orden con el modelo grande y el vocabulario completo.
        Ese modelo a veces escribe mal o se come el nombre («Kotapé, sube…», «Sube los cambios»):
        se quitan del principio tantas palabras como ocupaba el nombre en la primera etapa.
        """
        if self.wake_stt is self.stt:
            return ""
        completo = self.stt.transcribe(audio)
        encontrado, orden = find_wake_word(completo)
        if encontrado:
            return orden
        _, orden_rapida = find_wake_word(texto_rapido)
        prefijo = len(texto_rapido.split()) - len(orden_rapida.split())
        palabras = completo.split()
        # Solo si el modelo grande dejó un trozo inicial de más; si no, el texto es ya la orden.
        if len(palabras) > len(orden_rapida.split()) and prefijo > 0:
            palabras = palabras[min(prefijo, len(palabras) - len(orden_rapida.split())):]
        # «JPE, abre…» con una palabra menos («HolaMundo»): el recorte de arriba no salta. Si la orden
        # rápida empieza por la 2.ª palabra del texto completo, la 1.ª era el nombre mal escrito.
        primera_rapida = normalize(orden_rapida).split()[:1]
        if prefijo > 0 and len(palabras) > 1 and primera_rapida and normalize(palabras[0]).split()[:1] != primera_rapida \
                and normalize(palabras[1]).split()[:1] == primera_rapida:
            palabras = palabras[1:]
        return " ".join(palabras).lstrip(",.;:¡!¿? ").strip()

    def confirm(self, accion: str, stop: Optional[threading.Event] = None) -> bool:
        """Pide permiso por voz. Solo un «sí» claro autoriza; cualquier duda cuenta como «no»."""
        self.say(f"Necesito tu permiso. {accion}. ¿Lo hago? Di sí o no.", interruptible=False)
        for _ in range(2):
            respuesta = is_yes(self.hear(start_timeout=6.0, stop=stop))
            if respuesta is not None:
                return respuesta
            self.say("No te entendí. Di sí o no.", interruptible=False)
        return False
