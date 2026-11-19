import os
import requests
from typing import Optional, List, Dict
from tools.registry import tool
from config.settings import settings


GITHUB_API = "https://api.github.com"


def _confirm_github_api(args: dict) -> Optional[str]:
    metodo = str(args.get("method", "GET")).upper()
    if metodo == "GET":
        return None
    return f"Petición {metodo} a GitHub {args.get('endpoint')} (modifica tu cuenta/repositorios)"


def _confirm_create_pr(args: dict) -> Optional[str]:
    return (
        f"Crear un Pull Request en {args.get('owner')}/{args.get('repo')}: "
        f"'{args.get('title')}' ({args.get('head')} -> {args.get('base', 'main')})"
    )


def _github_headers() -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "AI-Agent/1.0"}
    token = settings.github_token or os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


@tool(confirm=_confirm_github_api)
def github_api(
    endpoint: str,
    method: str = "GET",
    data: Optional[dict] = None,
    params: Optional[dict] = None,
) -> dict:
    """Hace una petición a la API REST de GitHub y devuelve el JSON.

    Args:
        endpoint: Ruta de la API, por ejemplo '/repos/dueño/repo/issues'.
        method: Método HTTP: GET, POST, PATCH, DELETE.
        data: Cuerpo JSON de la petición.
        params: Parámetros de consulta (query string).
    """
    url = f"{GITHUB_API}{endpoint}"
    response = requests.request(
        method=method,
        url=url,
        headers=_github_headers(),
        json=data,
        params=params,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


@tool
def github_search(
    query: str,
    type: str = "repositories",
    sort: str = "stars",
    order: str = "desc",
    per_page: int = 10,
) -> List[dict]:
    """Busca en GitHub repositorios, código, issues o usuarios.

    Args:
        query: Texto de búsqueda (admite la sintaxis de GitHub).
        type: Qué buscar: repositories, code, issues o users.
        sort: Orden: stars, forks, updated...
        order: desc o asc.
        per_page: Cantidad de resultados (máx. 100).
    """
    result = github_api(
        "/search/repositories" if type == "repositories" else f"/search/{type}",
        params={"q": query, "sort": sort, "order": order, "per_page": per_page},
    )
    return result.get("items", [])


@tool
def github_get_file(owner: str, repo: str, path: str, ref: str = "main") -> str:
    """Obtiene el contenido de un archivo de un repositorio de GitHub.

    Args:
        owner: Usuario u organización dueña del repositorio.
        repo: Nombre del repositorio.
        path: Ruta del archivo dentro del repositorio.
        ref: Rama, etiqueta o commit.
    """
    result = github_api(f"/repos/{owner}/{repo}/contents/{path}", params={"ref": ref})
    import base64
    content = base64.b64decode(result["content"]).decode("utf-8")
    return content


@tool(confirm=_confirm_create_pr)
def github_create_pr(
    owner: str,
    repo: str,
    title: str,
    body: str,
    head: str,
    base: str = "main",
) -> dict:
    """Crea un Pull Request en GitHub.

    Args:
        owner: Usuario u organización dueña del repositorio.
        repo: Nombre del repositorio.
        title: Título del PR.
        body: Descripción del PR.
        head: Rama con los cambios.
        base: Rama destino.
    """
    return github_api(
        f"/repos/{owner}/{repo}/pulls",
        method="POST",
        data={"title": title, "body": body, "head": head, "base": base},
    )