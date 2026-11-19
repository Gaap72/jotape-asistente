"""Herramientas de escritorio: abrir aplicaciones y escribir en la ventana activa (ver core/desktop.py)."""

from typing import Any, Dict, List, Optional

from core import desktop
from tools.registry import tool


def _confirm_escribir(args: Dict[str, Any]) -> Optional[str]:
    """Escribir en una terminal, o pulsar Enter, puede ejecutar comandos: se pide permiso."""
    titulo = desktop.active_window_title()
    texto = str(args.get("texto", ""))
    resumen = texto if len(texto) <= 120 else texto[:120] + "…"
    if desktop.is_terminal(titulo):
        return f"Escribir en la terminal '{titulo}': «{resumen}»" + (" y pulsar Enter" if args.get("enter") else "")
    if args.get("enter"):
        return f"Escribir en '{titulo or 'la ventana activa'}' «{resumen}» y pulsar Enter"
    return None


@tool
def abrir_aplicacion(nombre: str) -> str:
    """Abre una aplicación del equipo (accesos del Escritorio y del menú Inicio) por su nombre aproximado.

    Args:
        nombre: Nombre de la aplicación, p. ej. 'Antigravity', 'Chrome', 'Bloc de notas', 'Calculadora'.
    """
    abierta = desktop.open_app(nombre)
    listo = desktop.wait_for_window(abierta, timeout=10.0)
    return f"Abierta '{abierta}'." + ("" if listo else " (Su ventana aún no está al frente; puede tardar en cargar.)")


@tool
def listar_aplicaciones(filtro: str = "") -> List[str]:
    """Lista las aplicaciones que se pueden abrir, o las que se parecen al filtro.

    Args:
        filtro: Parte del nombre a buscar; vacío para ver todas.
    """
    if filtro:
        return [f"{nombre} (coincidencia {puntos:.0%})" for nombre, puntos in desktop.find_apps(filtro, limit=10)]
    return sorted(desktop.app_index())


@tool(confirm=_confirm_escribir)
def escribir_texto(texto: str, enter: bool = False) -> str:
    """Escribe texto en la ventana que está activa (editor, navegador, chat...), como si se tecleara.

    Args:
        texto: Texto exacto a escribir.
        enter: true para pulsar Enter al final (en terminales ejecuta lo escrito; pide permiso).
    """
    titulo = desktop.active_window_title()
    desktop.type_text(texto)
    if enter:
        desktop.press_enter()
    return f"Escrito {len(texto)} caracteres en '{titulo or 'la ventana activa'}'" + (" y pulsado Enter." if enter else ".")
