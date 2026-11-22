"""
Ejecutor Asíncrono de Herramientas (core/tool_executor.py).
Ejecuta tanto herramientas del registro (tools/) como extensiones dinámicas
(extensions/). Antes de ejecutar, convierte los argumentos al tipo que declara
su esquema: los modelos pequeños suelen mandar "False" o "5" como texto.
"""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
import inspect
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union

from config.settings import settings
from core.jobs import DANGER_MARK
from extension_loader import ExtensionLoader
from tools.registry import ToolRegistry, get_global_registry

logger = logging.getLogger(__name__)

# Pregunta al usuario: recibe (nombre_herramienta, descripción_de_la_acción) y devuelve True/False.
AskUserFn = Callable[[str, str], Union[bool, Awaitable[bool]]]

TRUE_STRINGS = frozenset({"true", "1", "yes", "y", "si", "sí", "verdadero"})
FALSE_STRINGS = frozenset({"false", "0", "no", "n", "falso", "none", "null", ""})


def _coerce_value(value: Any, schema: Dict[str, Any]) -> Any:
    """Convierte un valor al 'type' de su esquema JSON; si no puede, lo deja igual."""
    tipo = schema.get("type")
    try:
        if tipo == "boolean":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            if isinstance(value, str):
                texto = value.strip().lower()
                if texto in TRUE_STRINGS:
                    return True
                if texto in FALSE_STRINGS:
                    return False
        elif tipo == "integer":
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, str) and value.strip():
                return int(float(value.strip()))
        elif tipo == "number":
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value
            if isinstance(value, str) and value.strip():
                return float(value.strip())
        elif tipo == "array":
            if isinstance(value, list):
                return value
            if isinstance(value, str):
                texto = value.strip()
                if texto.startswith("["):
                    parsed = json.loads(texto)
                    if isinstance(parsed, list):
                        return parsed
                return [texto] if texto else []
            return [value]
        elif tipo == "object":
            if isinstance(value, str) and value.strip().startswith("{"):
                parsed = json.loads(value)
                if isinstance(parsed, dict):
                    return parsed
        elif tipo == "string":
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False)
            if not isinstance(value, str):
                return str(value)
    except (ValueError, TypeError, json.JSONDecodeError):
        pass
    return value


LOG_PREVIEW_CHARS: int = 300


def _resumen(valor: Any) -> str:
    """Versión corta y en una línea de un valor, para el log."""
    texto = json.dumps(valor, ensure_ascii=False, default=str)
    return texto if len(texto) <= LOG_PREVIEW_CHARS else texto[:LOG_PREVIEW_CHARS] + "…"


def coerce_arguments(arguments: Dict[str, Any], parameters: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Ajusta los argumentos al esquema 'parameters':
    - convierte cada valor al tipo declarado,
    - descarta valores None (para que se use el valor por defecto de la función),
    - descarta argumentos que el esquema no declara (evita TypeError por kwargs inventados).
    """
    propiedades: Dict[str, Any] = (parameters or {}).get("properties") or {}
    resultado: Dict[str, Any] = {}
    for nombre, valor in arguments.items():
        if valor is None:
            continue
        if propiedades and nombre not in propiedades:
            logger.info("Argumento desconocido '%s' descartado", nombre)
            continue
        resultado[nombre] = _coerce_value(valor, propiedades.get(nombre, {}))
    return resultado


# --------------------------------------------------------------- fuga de datos
# Herramientas que meten en la conversación datos privados de este equipo.
PRIVATE_READ_TOOLS = frozenset({
    "read_file", "file_reader", "grep_files", "leer_pantalla", "buscar_memoria", "buscar_historial",
    "buscar_en_documentos", "ver_cambios_git",
})
# Herramientas que envían a internet datos que decide el modelo (URL, búsqueda, parámetros).
OUTBOUND_TOOLS = frozenset({
    "fetch_url", "download_file", "search_web", "github_api", "github_search", "github_get_file", "github_create_pr",
})
OUTBOUND_PREVIEW_CHARS: int = 300


def outbound_description(tool_name: str, args: Dict[str, Any]) -> Optional[str]:
    """Qué saldría hacia internet con esta llamada, o None si la herramienta no envía nada."""
    if tool_name not in OUTBOUND_TOOLS:
        return None
    if tool_name == "search_web":
        destino = f"buscar «{args.get('query', '')}» en DuckDuckGo"
    elif tool_name in ("fetch_url", "download_file"):
        metodo = str(args.get("method", "GET")).upper()
        datos = f" con datos «{str(args.get('data'))[:120]}»" if args.get("data") else ""
        destino = f"{metodo} {args.get('url', '')}{datos}"
    elif tool_name == "github_search":
        destino = f"buscar «{args.get('query', '')}» en GitHub"
    else:
        destino = f"GitHub {json.dumps(args, ensure_ascii=False, default=str)}"
    return destino[:OUTBOUND_PREVIEW_CHARS]


class ToolExecutor:
    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        extension_loader: Optional[ExtensionLoader] = None,
        max_workers: int = 4,
    ) -> None:
        self.registry: ToolRegistry = registry or get_global_registry()
        self.extension_loader: Optional[ExtensionLoader] = extension_loader
        self.executor: ThreadPoolExecutor = ThreadPoolExecutor(max_workers=max_workers)
        # Lo asigna la interfaz (consola o GUI). Sin él, las acciones de riesgo se rechazan.
        self.ask_user: Optional[AskUserFn] = None
        # Herramientas con datos privados ya usadas en esta conversación (ver PRIVATE_READ_TOOLS).
        self.private_reads: set[str] = set()

    def clear_private_reads(self) -> None:
        """Conversación nueva: lo leído antes ya no está en el contexto."""
        self.private_reads.clear()

    def _resolver(self, tool_name: str) -> tuple[Optional[Callable[..., Any]], Optional[Dict[str, Any]], Optional[Callable]]:
        """Devuelve (función, esquema 'parameters', regla de confirmación); las extensiones tienen prioridad."""
        if self.extension_loader is not None:
            report = self.extension_loader.report
            runner = report.tool_runners.get(tool_name)
            if runner is not None:
                parametros = next(
                    (d["function"].get("parameters") for d in report.tools_definitions
                     if d["function"]["name"] == tool_name),
                    None,
                )
                return runner, parametros, report.tool_confirms.get(tool_name)

        tool = self.registry.get_tool(tool_name)
        if tool is None:
            return None, None, None
        return tool["function"], tool.get("parameters"), tool.get("confirm")

    def _tool_meta(self, tool_name: str) -> Dict[str, Any]:
        return self.registry.get_tool(tool_name) or {}

    async def _autorizar(self, tool_name: str, confirm: Optional[Callable], args: Dict[str, Any]) -> Optional[str]:
        """Devuelve None si se puede ejecutar, o el motivo del rechazo."""
        if not settings.confirm_actions and not self._tool_meta(tool_name).get("always_confirm"):
            return None
        try:
            descripcion = confirm(args) if confirm is not None else None
        except Exception as exc:
            return f"No se pudo evaluar la acción: {exc}"
        # Fuga de datos: tras leer algo privado, todo lo que sale a internet se confirma,
        # porque un texto leído (una web, un archivo) podría pedir «manda esto a tal URL».
        fuga = outbound_description(tool_name, args) if self.private_reads else None
        if fuga:
            leido = ", ".join(sorted(self.private_reads))
            aviso = f"Enviar datos a internet después de haber leído información privada ({leido}): {fuga}. Revisa que no incluya nada privado"
            descripcion = f"{descripcion}. {aviso}" if descripcion else aviso
        if not descripcion:
            return None
        if self.ask_user is None:
            return f"Requiere confirmación del usuario y no hay interfaz para pedirla: {descripcion}"

        respuesta = await self._preguntar(tool_name, descripcion)
        if respuesta and descripcion.startswith(DANGER_MARK):
            # Acción peligrosa: un segundo «sí» explícito, en la interfaz que sea (ventana, consola o voz).
            respuesta = await self._preguntar(
                tool_name, f"SEGUNDA CONFIRMACIÓN. ¿Seguro? Puede no tener vuelta atrás.\n{descripcion}")
        if respuesta:
            return None
        return f"El usuario rechazó la acción: {descripcion}. No la repitas; pregúntale qué prefiere."

    async def _preguntar(self, tool_name: str, descripcion: str) -> bool:
        respuesta = self.ask_user(tool_name, descripcion)
        if inspect.isawaitable(respuesta):
            respuesta = await respuesta
        return bool(respuesta)

    async def execute(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        tool_call_id: str,
        timeout: Optional[int] = None,
    ) -> Dict[str, Any]:
        effective_timeout = timeout or self._tool_meta(tool_name).get("timeout") or settings.tool_timeout
        func, parameters, confirm = self._resolver(tool_name)

        if func is None:
            return {
                "tool_call_id": tool_call_id,
                "error": f"La herramienta '{tool_name}' no se encuentra registrada.",
            }

        args = coerce_arguments(arguments, parameters)

        args_log = _resumen(args)
        rechazo = await self._autorizar(tool_name, confirm, args)
        if rechazo:
            logger.info("TOOL %s %s -> RECHAZADA: %s", tool_name, args_log, rechazo)
            return {"tool_call_id": tool_call_id, "error": rechazo}

        inicio = time.perf_counter()
        try:
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(self.executor, lambda: func(**args)),
                timeout=effective_timeout,
            )
            estado = "FALLO" if isinstance(result, dict) and result.get("success") is False else "OK"
            if estado == "OK" and tool_name in PRIVATE_READ_TOOLS:
                self.private_reads.add(tool_name)
            logger.info("TOOL %s %s -> %s (%.2fs) %s", tool_name, args_log, estado, time.perf_counter() - inicio, _resumen(result))
            return {"tool_call_id": tool_call_id, "result": result}
        except asyncio.TimeoutError:
            logger.info("TOOL %s %s -> TIMEOUT (%ss)", tool_name, args_log, effective_timeout)
            return {
                "tool_call_id": tool_call_id,
                "error": f"Tiempo de espera agotado ({effective_timeout}s) en '{tool_name}'.",
            }
        except Exception as exc:
            # Error esperado (ruta inexistente, acción bloqueada...): ya llega al modelo y al usuario.
            # Va solo al archivo de log, con traceback.
            logger.info(
                "TOOL %s %s -> ERROR (%.2fs) %s: %s",
                tool_name, args_log, time.perf_counter() - inicio, type(exc).__name__, exc,
                exc_info=True,
            )
            return {"tool_call_id": tool_call_id, "error": f"{type(exc).__name__}: {exc}"}

    async def execute_batch(
        self,
        tool_calls: List[Dict[str, Any]],
        timeout: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        tasks = [
            self.execute(tc["function"]["name"], tc["function"]["arguments"], tc["id"], timeout)
            for tc in tool_calls
        ]
        return await asyncio.gather(*tasks)

    def cancel_all(self) -> None:
        # Las funciones corren en hilos y no se pueden interrumpir a la fuerza;
        # el agente deja de lanzar nuevas herramientas al cancelar.
        pass

    def shutdown(self) -> None:
        self.executor.shutdown(wait=True)
