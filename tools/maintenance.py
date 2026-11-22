"""Herramientas de mantenimiento: respaldo de tus datos (core/backup.py) y uso de JotaPe (core/usage.py)."""

from typing import Any, Dict

from core import backup
from tools.registry import tool


@tool
def hacer_respaldo() -> Dict[str, Any]:
    """Hace ahora una copia de seguridad de tus datos de JotaPe (memoria, notas, recordatorios, vigilancias, rutinas, chats) en Documentos\\JotaPe-respaldos. Se hace sola una vez al día."""
    ruta = backup.make_backup()
    if ruta is None:
        return {"ok": False, "mensaje": "Todavía no hay datos que respaldar."}
    return {"ok": True, "respaldo": str(ruta), "respaldos_guardados": len(backup.list_backups()),
            "se_guardan_como_mucho": backup.KEEP}


@tool
def ver_respaldos() -> Dict[str, Any]:
    """Lista las copias de seguridad de tus datos (la más reciente primero)."""
    lista = backup.list_backups()
    return {"carpeta": str(backup.backup_dir()), "total": len(lista),
            "respaldos": [f"{p.name} ({p.stat().st_size // 1024} KB)" for p in lista]}


@tool
def ver_uso(dias: int = 7) -> Dict[str, Any]:
    """Resume cómo se ha usado JotaPe: peticiones, tiempo de respuesta, herramientas más usadas y errores recientes.

    Args:
        dias: Cuántos días hacia atrás mirar.
    """
    from core import usage

    datos = usage.summary(dias=int(dias))
    return {k: v for k, v in datos.items() if k not in ("por_dia",)}
