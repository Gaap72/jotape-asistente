import base64
import mimetypes
import os
import re
import webbrowser
from typing import Optional
from urllib.parse import quote_plus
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


YOUTUBE_PLAYLIST_FILTER: str = "EgIQAw=="  # filtro «Listas de reproducción» de la búsqueda de YouTube
_WATCH_IN_LIST = re.compile(r'"watchEndpoint":\{"videoId":"([\w-]{11})","playlistId":"((?:PL|OL|RD)[\w-]+)"')
_PLAYLIST_ID = re.compile(r'"playlistId":"((?:PL|OL)[\w-]+)"')


def find_youtube_playlist(termino: str) -> Optional[str]:
    """URL que reproduce la primera playlist de YouTube para `termino` (None si no hay o no hay internet)."""
    import requests

    try:
        r = requests.get("https://www.youtube.com/results", params={"search_query": termino, "sp": YOUTUBE_PLAYLIST_FILTER},
                         headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "es-MX,es;q=0.9"}, timeout=12)
        r.raise_for_status()
    except requests.RequestException:
        return None
    m = _WATCH_IN_LIST.search(r.text)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}&list={m.group(2)}"
    m = _PLAYLIST_ID.search(r.text)
    return f"https://www.youtube.com/playlist?list={m.group(1)}" if m else None


@tool
def reproducir_youtube(termino_busqueda: str, playlist: bool = False) -> str:
    """Pone música o videos de YouTube en el navegador: una canción, un video o una playlist (lista de reproducción) de un artista. Úsala para «pon…», «reproduce…», «quiero escuchar…».

    Args:
        termino_busqueda: Artista, canción, álbum o tema a buscar, p. ej. 'Milo J' o 'Milo J Rara Vez'.
        playlist: true para poner una playlist del artista o tema (varias canciones seguidas) en vez de un solo video.
    """
    termino = termino_busqueda.strip()
    if not termino:
        raise ValueError("¿Qué quieres escuchar?")
    busqueda = f"https://www.youtube.com/results?search_query={quote_plus(termino)}"
    if playlist:
        url = find_youtube_playlist(termino)
        if url:
            webbrowser.open(url)
            return f"Reproduciendo una playlist de YouTube de «{termino}»."
        webbrowser.open(busqueda + f"&sp={quote_plus(YOUTUBE_PLAYLIST_FILTER)}")
        return f"No pude abrir una playlist directamente; abrí las playlists de «{termino}» en YouTube para que elijas."
    try:
        import pywhatkit

        pywhatkit.playonyt(termino)
        return f"Reproduciendo en YouTube: «{termino}»."
    except ImportError:
        webbrowser.open(busqueda)
        return f"Abrí la búsqueda de «{termino}» en YouTube."
    except Exception as e:
        webbrowser.open(busqueda)
        return f"Abrí la búsqueda de «{termino}» en YouTube (no pude reproducir directamente: {e})."