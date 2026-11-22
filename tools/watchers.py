"""Herramientas de vigilancias (ver core/watchers.py): JotaPe pendiente de carpetas y comandos."""

from typing import Any, Dict, Optional

from core import jobs, watchers
from tools.registry import tool


@tool
def vigilar_carpeta(carpeta: str, patron: str = "*") -> str:
    """Vigila una carpeta y avisa cada vez que aparece un archivo nuevo (sigue tras reiniciar).

    Args:
        carpeta: Carpeta a vigilar: nombre aproximado ('Descargas', 'prpyecto IA') o ruta.
        patron: Qué archivos interesan, p. ej. '*.pdf' o 'factura*'; '*' = todos.
    """
    v = watchers.add_folder_watch(carpeta, patron)
    return f"Vigilancia {v.id}: te aviso de {v.descripcion()}."


def _confirm_repetir(args: Dict[str, Any]) -> Optional[str]:
    try:
        carpeta = jobs.resolve_folder(str(args.get("carpeta") or ""))
    except LookupError:
        return None
    comando = str(args.get("comando", "")).strip()
    texto = (f"Ejecutar cada {args.get('cada_minutos')} min en {carpeta} (hasta que quites la vigilancia):\n"
             f"    {comando}")
    motivo = jobs.danger_reason(comando)
    return f"{jobs.DANGER_MARK}: {motivo}, y se repetirá solo.\n{texto}" if motivo else texto


@tool(confirm=_confirm_repetir, always_confirm=True)
def repetir_comando(comando: str, cada_minutos: int, carpeta: str = "", avisar: str = "siempre") -> str:
    """Ejecuta un comando de Windows cada cierto tiempo y avisa del resultado (p. ej. 'git fetch' cada 30 min). Pide permiso una vez, al crearla.

    Args:
        comando: Comando exacto a repetir.
        cada_minutos: Minutos entre ejecuciones.
        carpeta: Carpeta donde ejecutarlo (nombre aproximado o ruta); vacío = ~/Programacion.
        avisar: 'siempre', 'si falla' o 'si cambia' (solo cuando el resultado es distinto al anterior).
    """
    v = watchers.add_command_watch(comando, cada_minutos, carpeta, avisar)
    return f"Vigilancia {v.id}: {v.descripcion()}. La primera vez será dentro de {v.cada} min."


@tool
def ver_vigilancias() -> Dict[str, Any]:
    """Lista las vigilancias activas (carpetas y comandos repetidos) con su último resultado."""
    todas = watchers.all_watches()
    return {"total": len(todas),
            "vigilancias": [f"[{v.id}] {v.descripcion()}" + (f" — último: {v.ultima}" if v.ultima else "")
                            for v in todas]}


@tool
def quitar_vigilancia(id: int) -> str:
    """Quita una vigilancia por su número (el de ver_vigilancias), o todas con id 0; si su comando está corriendo, lo detiene.

    Args:
        id: Número de la vigilancia; 0 = quitar todas.
    """
    if int(id) == 0:
        quitadas = watchers.delete_all()
        if not quitadas:
            return "No había vigilancias."
        return f"Quitadas {len(quitadas)} vigilancias: " + "; ".join(v.descripcion() for v in quitadas) + "."
    v = watchers.delete_watch(int(id))
    return f"Quitada la vigilancia {v.id}: {v.descripcion()}."
