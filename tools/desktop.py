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
def abrir_en_aplicacion(carpeta: str, aplicacion: str) -> str:
    """Abre una carpeta o proyecto con una aplicación concreta, p. ej. el proyecto 'prpyecto IA' en 'Antigravity'.

    Args:
        carpeta: Nombre aproximado de la carpeta (o una ruta).
        aplicacion: Aplicación con la que abrirla, p. ej. 'Antigravity', 'Visual Studio Code', 'Qoder'.
    """
    nombre, ruta = desktop.open_in_app(carpeta, aplicacion)
    return f"Abierto {ruta} en {nombre}."


@tool
def listar_aplicaciones(filtro: str = "") -> List[str]:
    """Lista los programas instalados que se pueden abrir (úsala para «¿qué programas tengo?»), o los que se parecen al filtro.

    Args:
        filtro: Parte del nombre del programa ('code', 'visual', 'python'); vacío para ver todos.
    """
    if filtro:
        return [f"{nombre} (coincidencia {puntos:.0%})" for nombre, puntos in desktop.find_apps(filtro, limit=10)]
    return sorted(desktop.app_index())


def _confirm_ventana(args: Dict[str, Any]) -> Optional[str]:
    if str(args.get("accion", "")).lower() == "cerrar":
        nombre = args.get("nombre") or desktop.active_window_title() or "la ventana activa"
        return f"Cerrar la ventana '{nombre}' (si hay cambios sin guardar, podrían perderse)"
    return None


def _confirm_atajo(args: Dict[str, Any]) -> Optional[str]:
    atajo = str(args.get("atajo", "")).strip().lower()
    if atajo in desktop.RISKY_KEYS:
        return f"Pulsar {atajo} en '{desktop.active_window_title() or 'la ventana activa'}' (puede cerrar o borrar algo)"
    return None


@tool
def leer_pantalla(toda: bool = False) -> str:
    """Lee el texto que se ve en la ventana activa (o en toda la pantalla) con el OCR de Windows. Úsala para ver un error, un mensaje o un documento abierto.

    Args:
        toda: true para leer todas las pantallas en vez de solo la ventana activa.
    """
    from core.screen import read_screen

    texto = read_screen(whole_screen=toda)
    return texto or "No se encontró texto legible en la pantalla."


@tool
def listar_ventanas() -> Dict[str, Any]:
    """Lista las ventanas abiertas (sus títulos)."""
    ventanas = desktop.list_windows()
    return {"total": len(ventanas), "ventanas": ventanas}


@tool(confirm=_confirm_ventana)
def ventana(accion: str, nombre: str = "") -> str:
    """Controla una ventana abierta: la trae al frente, la minimiza, maximiza, restaura o cierra.

    Args:
        accion: enfocar, minimizar, maximizar, restaurar o cerrar.
        nombre: Parte del título de la ventana ('Chrome', 'Teams'); vacío = la ventana activa.
    """
    titulo = desktop.window_action(accion.strip().lower(), nombre)
    return f"Ventana '{titulo}': {accion} hecho."


@tool(confirm=_confirm_atajo)
def pulsar_atajo(atajo: str) -> str:
    """Pulsa un atajo de teclado en la ventana activa, p. ej. 'ctrl+s' (guardar), 'ctrl+z' (deshacer), 'alt+tab', 'volume up', 'play/pause media'.

    Args:
        atajo: Teclas unidas con '+', o una tecla multimedia (volume up, volume down, volume mute, next track).
    """
    return f"Pulsado {desktop.press_keys(atajo)}."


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
