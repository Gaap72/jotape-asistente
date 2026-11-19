import requests
from typing import List, Optional
from typing import Any, Dict

from core.security import ensure_writable, resolve
from tools.registry import tool
from config.settings import settings


def _confirm_fetch(args: Dict[str, Any]) -> Optional[str]:
    metodo = str(args.get("method", "GET")).upper()
    if metodo in ("GET", "HEAD", "OPTIONS"):
        return None
    datos = str(args.get("data") or "")[:200]
    return f"Enviar una petición {metodo} a {args.get('url')}" + (f" con datos: {datos}" if datos else "")


def _confirm_download(args: Dict[str, Any]) -> Optional[str]:
    destino = resolve(args.get("path", ""))
    if destino.exists():
        return f"Descargar {args.get('url')} sobrescribiendo '{destino}'"
    return None


@tool(confirm=_confirm_fetch)
def fetch_url(url: str, method: str = "GET", headers: Optional[dict] = None, data: Optional[str] = None, timeout: int = 30) -> str:
    """Descarga una página o API web y devuelve el texto de la respuesta.

    Args:
        url: Dirección completa (https://...).
        method: Método HTTP: GET, POST, PUT, DELETE...
        headers: Cabeceras HTTP adicionales.
        data: Cuerpo de la petición (para POST/PUT).
        timeout: Segundos máximos de espera.
    """
    default_headers = {"User-Agent": "Mozilla/5.0 (compatible; AI Agent/1.0)"}
    if headers:
        default_headers.update(headers)

    response = requests.request(
        method=method,
        url=url,
        headers=default_headers,
        data=data,
        timeout=timeout,
    )
    response.raise_for_status()
    return response.text[:50000]


@tool
def search_web(query: str, num_results: int = 8) -> List[dict]:
    """Busca en internet y devuelve una lista de resultados {title, url, snippet}.

    Args:
        query: Texto a buscar.
        num_results: Cantidad de resultados (1-20).
    """
    try:
        from ddgs import DDGS
    except ImportError:
        return [{"error": "Falta el paquete ddgs (pip install ddgs)."}]

    num_results = max(1, min(int(num_results), 20))
    resultados: List[dict] = []
    ultimo_error = ""
    # Los motores fallan de forma intermitente: se reintenta con otro backend.
    for backend in ("auto", "yahoo", "auto"):
        try:
            resultados = DDGS().text(query, max_results=num_results, backend=backend) or []
        except Exception as exc:
            ultimo_error = str(exc)
            continue
        if resultados:
            break
    if not resultados:
        return [{"error": f"Sin resultados para '{query}'. {ultimo_error}".strip()}]
    return [
        {"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
        for r in resultados
    ]


@tool(confirm=_confirm_download)
def download_file(url: str, path: str, timeout: int = 60) -> str:
    """Descarga un archivo de internet y lo guarda en el equipo.

    Args:
        url: Dirección del archivo.
        path: Ruta local donde guardarlo.
        timeout: Segundos máximos de espera.
    """
    import os
    from pathlib import Path

    full_path = ensure_writable(path)
    full_path.parent.mkdir(parents=True, exist_ok=True)

    response = requests.get(url, stream=True, timeout=timeout)
    response.raise_for_status()

    with open(full_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)

    size = full_path.stat().st_size
    return f"Downloaded {size} bytes to {path}"