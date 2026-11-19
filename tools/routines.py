"""Herramientas de rutinas: el agente solo puede lanzar rutinas que tú definiste (ver core/routines.py)."""

from pathlib import Path
from typing import Any, Dict, List, Optional

from core import routines
from tools.registry import tool


def _preparar(args: Dict[str, Any]):
    rutina = routines.find_routine(str(args.get("nombre", "")))
    if rutina is None:
        raise LookupError(f"No hay ninguna rutina llamada '{args.get('nombre')}'. Usa listar_rutinas.")
    carpeta = Path(args["carpeta"]).expanduser() if args.get("carpeta") else routines.resolve_folder(rutina)
    comandos = routines.render_commands(rutina, dict(args.get("valores") or {}))
    return rutina, carpeta, comandos


def _confirm_rutina(args: Dict[str, Any]) -> Optional[str]:
    try:
        rutina, carpeta, comandos = _preparar(args)
    except Exception:
        return None  # la herramienta devolverá el error sin ejecutar nada
    return f"Ejecutar la rutina '{rutina.nombre}' en {carpeta}: " + " ; ".join(comandos)


@tool
def listar_rutinas() -> List[str]:
    """Lista las rutinas definidas por el usuario (nombre, frases que las activan y valores que piden)."""
    salida = []
    for r in routines.load_routines():
        pide = f" · pide: {', '.join(r.placeholders())}" if r.placeholders() else ""
        salida.append(f"{r.nombre} (frases: {', '.join(r.frases) or '-'}){pide}")
    return salida or ["No hay rutinas. Se definen en data/rutinas.json (ver rutinas.example.json)."]


@tool(confirm=_confirm_rutina)
def ejecutar_rutina(nombre: str, valores: Optional[dict] = None, carpeta: str = "") -> str:
    """Ejecuta una rutina definida por el usuario (lista de comandos). Si la rutina pide valores (p. ej. el mensaje de un commit), pregúntaselos antes.

    Args:
        nombre: Nombre o frase de la rutina, p. ej. 'subir cambios'.
        valores: Valores que pide la rutina, p. ej. {"mensaje": "Arregla el login"}.
        carpeta: Carpeta donde ejecutarla; vacío = la de la rutina o la del proyecto abierto.
    """
    rutina, ruta, comandos = _preparar({"nombre": nombre, "valores": valores, "carpeta": carpeta})
    resultados = routines.run_routine(rutina, ruta, comandos)
    detalle = "\n".join(f"{'OK' if r.codigo == 0 else 'ERROR'} $ {r.comando}\n{r.salida}" for r in resultados)
    return routines.summarize(rutina, resultados, len(comandos)) + "\n\n" + detalle
