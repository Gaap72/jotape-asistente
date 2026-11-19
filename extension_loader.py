"""
Cargador Dinámico de Extensiones (extension_loader.py).
Escanea el directorio 'extensions/' en tiempo de ejecución utilizando 'os' e 'importlib.util',
registra automáticamente cada herramienta (TOOL_DEFINITION + función run) y consolida la
documentación operativa (docs.md) para inyectarla en el prompt del sistema del agente.
"""

import importlib.util
import logging
import os
import sys
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Constantes de nombres de archivos y claves del contrato de extensión
DEFAULT_EXTENSIONS_DIR: str = "extensions"
TOOL_SCRIPT_FILENAME: str = "tool.py"
DOCS_FILENAME: str = "docs.md"
ATTR_TOOL_DEFINITION: str = "TOOL_DEFINITION"
ATTR_RUN_FUNCTION: str = "run"
# Opcional: needs_confirmation(args: dict) -> str | None  (descripción si hay que pedir permiso)
ATTR_CONFIRM_FUNCTION: str = "needs_confirmation"
ENCODING_UTF8: str = "utf-8"


@dataclass(frozen=True)
class ExtensionMetadata:
    """Metadatos de una extensión cargada exitosamente."""

    folder_name: str
    tool_name: str
    description: str
    tool_definition: Dict[str, Any]
    runner: Callable[..., Any]
    documentation: str
    module_path: str
    confirm: Optional[Callable[[Dict[str, Any]], Optional[str]]] = None


@dataclass
class ExtensionLoadReport:
    """Resultado consolidado del proceso de descubrimiento y carga de extensiones."""

    tools_definitions: List[Dict[str, Any]] = field(default_factory=list)
    tool_runners: Dict[str, Callable[..., Any]] = field(default_factory=dict)
    tool_confirms: Dict[str, Callable[[Dict[str, Any]], Optional[str]]] = field(default_factory=dict)
    consolidated_docs: str = ""
    loaded_extensions: List[ExtensionMetadata] = field(default_factory=list)
    failed_extensions: Dict[str, str] = field(default_factory=dict)


class ExtensionLoader:
    """
    Motor de descubrimiento y registro dinámico de herramientas desde 'extensions/'.
    Aísla fallos de importación o validación por carpeta para no interrumpir la aplicación.
    """

    def __init__(self, extensions_dir: Optional[str] = None) -> None:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.extensions_dir: str = (
            os.path.abspath(extensions_dir)
            if extensions_dir
            else os.path.join(base_dir, DEFAULT_EXTENSIONS_DIR)
        )
        self._report: ExtensionLoadReport = ExtensionLoadReport()

    @property
    def report(self) -> ExtensionLoadReport:
        """Devuelve el último reporte de carga generado."""
        return self._report

    def load_all(self) -> ExtensionLoadReport:
        """
        Escanea el directorio de extensiones, importa cada 'tool.py' válido,
        extrae 'TOOL_DEFINITION' y 'run', y consolida todos los archivos 'docs.md'.
        """
        report = ExtensionLoadReport()
        bloques_docs: List[str] = []

        if not os.path.exists(self.extensions_dir):
            logger.warning(
                "El directorio de extensiones '%s' no existe; se inicializará vacío.",
                self.extensions_dir,
            )
            try:
                os.makedirs(self.extensions_dir, exist_ok=True)
            except OSError as exc:
                logger.error("No se pudo crear el directorio de extensiones: %s", exc)
            self._report = report
            return report

        try:
            entradas = sorted(os.scandir(self.extensions_dir), key=lambda e: e.name.lower())
        except OSError as exc:
            logger.error("Error al escanear el directorio '%s': %s", self.extensions_dir, exc)
            self._report = report
            return report

        for entrada in entradas:
            if not entrada.is_dir() or entrada.name.startswith((".", "_")):
                continue

            nombre_carpeta = entrada.name
            ruta_carpeta = entrada.path
            ruta_tool = os.path.join(ruta_carpeta, TOOL_SCRIPT_FILENAME)
            ruta_docs = os.path.join(ruta_carpeta, DOCS_FILENAME)

            if not os.path.isfile(ruta_tool):
                mensaje = f"No se encontró '{TOOL_SCRIPT_FILENAME}' en '{nombre_carpeta}'."
                logger.warning(mensaje)
                report.failed_extensions[nombre_carpeta] = mensaje
                continue

            exito, metadata_o_error = self._cargar_extension_individual(
                nombre_carpeta=nombre_carpeta,
                ruta_tool=ruta_tool,
                ruta_docs=ruta_docs,
            )

            if not exito or not isinstance(metadata_o_error, ExtensionMetadata):
                motivo = str(metadata_o_error)
                logger.warning(
                    "Extensión '%s' omitida por error de carga: %s",
                    nombre_carpeta,
                    motivo,
                )
                report.failed_extensions[nombre_carpeta] = motivo
                continue

            if metadata_o_error.tool_name in report.tool_runners:
                motivo_duplicado = (
                    f"Nombre de herramienta duplicado '{metadata_o_error.tool_name}' "
                    f"en la carpeta '{nombre_carpeta}'."
                )
                logger.warning(motivo_duplicado)
                report.failed_extensions[nombre_carpeta] = motivo_duplicado
                continue

            report.loaded_extensions.append(metadata_o_error)
            report.tools_definitions.append(metadata_o_error.tool_definition)
            report.tool_runners[metadata_o_error.tool_name] = metadata_o_error.runner
            if metadata_o_error.confirm is not None:
                report.tool_confirms[metadata_o_error.tool_name] = metadata_o_error.confirm

            if metadata_o_error.documentation:
                bloques_docs.append(
                    f"<!-- Extensión: {metadata_o_error.tool_name} ({nombre_carpeta}) -->\n"
                    f"{metadata_o_error.documentation}"
                )

        if bloques_docs:
            encabezado = (
                "## MANUAL OPERATIVO DE EXTENSIONES DINÁMICAS DISPONIBLES\n\n"
                "A continuación se detallan las instrucciones, reglas y restricciones de cada "
                "herramienta cargada dinámicamente desde `extensions/`:\n\n"
            )
            report.consolidated_docs = encabezado + "\n\n---\n\n".join(bloques_docs)

        self._report = report
        return report

    def _cargar_extension_individual(
        self,
        nombre_carpeta: str,
        ruta_tool: str,
        ruta_docs: str,
    ) -> Tuple[bool, Any]:
        """Importa de forma aislada un módulo tool.py y valida su contrato."""
        nombre_modulo = f"extensions_dynamic_{nombre_carpeta}_tool"

        try:
            spec = importlib.util.spec_from_file_location(nombre_modulo, ruta_tool)
            if spec is None or spec.loader is None:
                return False, f"No se pudo construir ModuleSpec para '{ruta_tool}'."

            modulo: ModuleType = importlib.util.module_from_spec(spec)
            sys.modules[nombre_modulo] = modulo
            spec.loader.exec_module(modulo)
        except Exception as exc:
            sys.modules.pop(nombre_modulo, None)
            return False, f"Excepción al importar '{TOOL_SCRIPT_FILENAME}': {type(exc).__name__}: {exc}"

        raw_definition = getattr(modulo, ATTR_TOOL_DEFINITION, None)
        if not isinstance(raw_definition, dict):
            return False, f"El archivo '{TOOL_SCRIPT_FILENAME}' no define un diccionario '{ATTR_TOOL_DEFINITION}'."

        es_esquema_valido, def_normalizada, nombre_herramienta, descripcion = (
            self._normalizar_tool_definition(raw_definition)
        )
        if not es_esquema_valido:
            return False, def_normalizada  # Contiene el mensaje de error de validación

        runner = getattr(modulo, ATTR_RUN_FUNCTION, None)
        if runner is None or not callable(runner):
            return False, f"El archivo '{TOOL_SCRIPT_FILENAME}' no expone una función invocable '{ATTR_RUN_FUNCTION}(**kwargs)'."

        documentacion = self._leer_docs_markdown(ruta_docs, nombre_carpeta)
        confirm = getattr(modulo, ATTR_CONFIRM_FUNCTION, None)

        metadata = ExtensionMetadata(
            folder_name=nombre_carpeta,
            tool_name=nombre_herramienta,
            description=descripcion,
            tool_definition=def_normalizada,
            runner=runner,
            documentation=documentacion,
            module_path=ruta_tool,
            confirm=confirm if callable(confirm) else None,
        )
        return True, metadata

    @staticmethod
    def _normalizar_tool_definition(
        raw_def: Dict[str, Any],
    ) -> Tuple[bool, Any, str, str]:
        """
        Valida y normaliza TOOL_DEFINITION al estándar de Function Calling:
        {
            "type": "function",
            "function": {
                "name": "...",
                "description": "...",
                "parameters": {"type": "object", "properties": {...}, "required": [...]}
            }
        }
        """
        if "function" in raw_def and isinstance(raw_def["function"], dict):
            bloque_fn = raw_def["function"]
        else:
            bloque_fn = raw_def

        nombre = bloque_fn.get("name")
        if not isinstance(nombre, str) or not nombre.strip():
            return False, "TOOL_DEFINITION carece de un campo 'name' válido.", "", ""

        descripcion = str(bloque_fn.get("description", "")).strip()
        parametros = bloque_fn.get("parameters", {"type": "object", "properties": {}, "required": []})
        if not isinstance(parametros, dict):
            return False, f"TOOL_DEFINITION de '{nombre}' tiene un bloque 'parameters' inválido.", "", ""

        definicion_normalizada: Dict[str, Any] = {
            "type": "function",
            "function": {
                "name": nombre.strip(),
                "description": descripcion,
                "parameters": parametros,
            },
        }
        return True, definicion_normalizada, nombre.strip(), descripcion

    @staticmethod
    def _leer_docs_markdown(ruta_docs: str, nombre_carpeta: str) -> str:
        """Lee de manera segura el archivo docs.md si está presente."""
        if not os.path.isfile(ruta_docs):
            logger.info(
                "La extensión '%s' no incluye archivo '%s'; se cargará sin documentación adicional.",
                nombre_carpeta,
                DOCS_FILENAME,
            )
            return ""

        try:
            with open(ruta_docs, mode="r", encoding=ENCODING_UTF8, errors="replace") as archivo_md:
                return archivo_md.read().strip()
        except OSError as exc:
            logger.warning(
                "No fue posible leer '%s' en la extensión '%s': %s",
                DOCS_FILENAME,
                nombre_carpeta,
                exc,
            )
            return ""
