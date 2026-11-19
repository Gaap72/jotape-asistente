"""
Leer la pantalla (core/screen.py): captura la ventana activa (o toda la pantalla)
y extrae su texto con el OCR de Windows, en local. Así el agente puede «ver» un
error, un formulario o un documento y explicarlo.
"""

import ctypes
import logging
import os
import subprocess
import tempfile
from ctypes import wintypes
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

OCR_SCRIPT: Path = Path(__file__).resolve().parent / "ocr.ps1"
OCR_LANG: str = "es-MX"
OCR_TIMEOUT: int = 60
OCR_MAX_SIDE: int = 2600  # límite del OCR de Windows (OcrEngine.MaxImageDimension)
OCR_MIN_HEIGHT: int = 900  # las capturas pequeñas se amplían: el OCR acierta más con letra grande
MAX_TEXT_CHARS: int = 6000

_dpi_aware = False


def _hacer_dpi_aware() -> None:
    """Sin esto, con el escalado de Windows (125 %, 150 %) las coordenadas no cuadran con la captura."""
    global _dpi_aware
    if not _dpi_aware:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
            except Exception:
                pass
        _dpi_aware = True


def active_window_rect() -> Optional[Tuple[int, int, int, int]]:
    _hacer_dpi_aware()
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        rect = wintypes.RECT()
        if not user32.GetWindowRect(user32.GetForegroundWindow(), ctypes.byref(rect)):
            return None
        if rect.right - rect.left < 50 or rect.bottom - rect.top < 50:
            return None
        return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        return None


def capture(whole_screen: bool = False):
    """Imagen PIL de la ventana activa (o de todas las pantallas)."""
    from PIL import ImageGrab

    _hacer_dpi_aware()
    bbox = None if whole_screen else active_window_rect()
    return ImageGrab.grab(bbox=bbox, all_screens=bbox is None)


def _ajustar_tamano(img):
    ancho, alto = img.size
    escala = 1.0
    if alto < OCR_MIN_HEIGHT:
        escala = OCR_MIN_HEIGHT / alto
    if max(ancho, alto) * escala > OCR_MAX_SIDE:
        escala = OCR_MAX_SIDE / max(ancho, alto)
    if abs(escala - 1.0) > 0.01:
        img = img.resize((int(ancho * escala), int(alto * escala)))
    return img


def ocr_image(img, lang: str = OCR_LANG) -> str:
    """Texto de una imagen PIL usando el OCR de Windows (vía PowerShell)."""
    img = _ajustar_tamano(img.convert("RGB"))
    fd, ruta = tempfile.mkstemp(suffix=".png", prefix="jotape-ocr-")
    os.close(fd)
    try:
        img.save(ruta)
        resultado = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(OCR_SCRIPT), "-Path", ruta, "-Lang", lang],
            capture_output=True, timeout=OCR_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if resultado.returncode != 0:
            error = resultado.stderr.decode("utf-8", errors="replace").strip().splitlines()
            raise RuntimeError("El OCR de Windows falló: " + (error[-1] if error else f"código {resultado.returncode}"))
        return resultado.stdout.decode("utf-8", errors="replace").strip()
    finally:
        try:
            os.remove(ruta)  # la captura puede tener datos privados: no se guarda
        except OSError:
            pass


def read_screen(whole_screen: bool = False) -> str:
    texto = ocr_image(capture(whole_screen))
    if len(texto) > MAX_TEXT_CHARS:
        texto = texto[:MAX_TEXT_CHARS] + f"\n… [recortado: {len(texto) - MAX_TEXT_CHARS} caracteres más]"
    return texto
