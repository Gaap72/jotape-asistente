import base64
import mimetypes
import os
import webbrowser
from typing import Optional
from tools.registry import tool
from config.settings import settings
from core.security import ensure_readable


def _confirm_generate(args: dict) -> Optional[str]:
    return f"Generar {args.get('n', 1)} imagen(es) con DALL-E (tiene coste en tu cuenta de OpenAI): '{args.get('prompt')}'"


def _openai_client():
    """Cliente OpenAI para multimedia; falla con un mensaje claro si no hay clave."""
    from openai import OpenAI

    if not settings.openai_api_key:
        raise RuntimeError(
            "Falta OPENAI_API_KEY en el archivo .env (necesaria para las herramientas multimedia)."
        )
    return OpenAI(api_key=settings.openai_api_key, base_url=settings.openai_base_url)


@tool
def transcribe_audio(file_path: str, language: Optional[str] = None) -> str:
    """Transcribe un archivo de audio a texto con Whisper (requiere OPENAI_API_KEY).

    Args:
        file_path: Ruta del archivo de audio (mp3, wav, m4a...).
        language: Código de idioma, por ejemplo 'es'; vacío para detectarlo.
    """
    client = _openai_client()

    with open(ensure_readable(file_path), "rb") as f:
        transcript = client.audio.transcriptions.create(
            model="whisper-1",
            file=f,
            language=language,
        )
    return transcript.text


@tool(confirm=_confirm_generate)
def generate_image(prompt: str, size: str = "1024x1024", quality: str = "standard", n: int = 1) -> list[str]:
    """Genera imágenes con DALL-E a partir de una descripción (requiere OPENAI_API_KEY; tiene coste).

    Args:
        prompt: Descripción de la imagen.
        size: Tamaño: 1024x1024, 1792x1024 o 1024x1792.
        quality: standard o hd.
        n: Cantidad de imágenes.
    """
    client = _openai_client()

    response = client.images.generate(
        model="dall-e-3",
        prompt=prompt,
        size=size,
        quality=quality,
        n=n,
    )
    return [img.url for img in response.data]


@tool
def analyze_image(file_path: str, prompt: str = "Describe this image in detail") -> str:
    """Describe o analiza una imagen local con un modelo de visión (requiere OPENAI_API_KEY).

    Args:
        file_path: Ruta de la imagen.
        prompt: Qué se quiere saber de la imagen.
    """
    client = _openai_client()

    ruta = ensure_readable(file_path)
    mime = mimetypes.guess_type(ruta.name)[0] or "image/jpeg"
    with open(ruta, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }
        ],
        max_tokens=1000,
    )
    return response.choices[0].message.content or ""


@tool
def reproducir_youtube(termino_busqueda: str) -> str:
    """Abre y reproduce en el navegador un video de YouTube que coincida con la búsqueda.

    Args:
        termino_busqueda: Canción, video o tema a buscar.
    """
    try:
        import pywhatkit
        pywhatkit.playonyt(termino_busqueda)
        return f"Playing YouTube video for: {termino_busqueda}"
    except ImportError:
        search_url = f"https://www.youtube.com/results?search_query={termino_busqueda.replace(' ', '+')}"
        webbrowser.open(search_url)
        return f"Opened YouTube search for: {termino_busqueda} (pywhatkit not installed, opened search results)"
    except Exception as e:
        search_url = f"https://www.youtube.com/results?search_query={termino_busqueda.replace(' ', '+')}"
        webbrowser.open(search_url)
        return f"Opened YouTube search for: {termino_busqueda} (error with pywhatkit: {e})"