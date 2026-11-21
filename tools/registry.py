import inspect
import re
from typing import Any, Callable, Dict, List, Optional, Tuple, Union, get_type_hints, get_origin, get_args

ConfirmFn = Callable[[Dict[str, Any]], Optional[str]]

_ARGS_HEADERS = ("args:", "arguments:", "parámetros:", "parametros:")
_PARAM_LINE = re.compile(r"^\s*(\w+)\s*(?:\([^)]*\))?\s*:\s*(.*)$")


def parse_docstring(doc: str) -> Tuple[str, Dict[str, str]]:
    """
    Separa un docstring estilo Google en (descripción, {parámetro: descripción}).

        Lee un archivo.

        Args:
            path: Ruta del archivo.
            limit: Máximo de líneas;
                puede continuar en la línea siguiente.
    """
    descripcion: List[str] = []
    params: Dict[str, str] = {}
    actual: Optional[str] = None
    params_indent = 0
    en_args = False

    for linea in doc.splitlines():
        limpia = linea.strip()
        if limpia.lower() in _ARGS_HEADERS:
            en_args = True
            continue
        if not en_args:
            descripcion.append(limpia)
            continue
        if not limpia:
            actual = None
            continue
        match = _PARAM_LINE.match(linea)
        sangria = len(linea) - len(linea.lstrip())
        if match and (actual is None or sangria <= params_indent):
            actual = match.group(1)
            params[actual] = match.group(2).strip()
            params_indent = sangria
        elif actual is not None:
            params[actual] = f"{params[actual]} {limpia}".strip()

    return " ".join(p for p in descripcion if p).strip(), params


class ToolRegistry:
    def __init__(self):
        self._tools: Dict[str, Dict[str, Any]] = {}

    def register(self, func: Callable, confirm: Optional[ConfirmFn] = None, timeout: Optional[int] = None,
                 always_confirm: bool = False) -> Callable:
        """
        Registra una función como herramienta. 'confirm' recibe los argumentos y
        devuelve una descripción de la acción si hay que pedir permiso al usuario,
        o None si puede ejecutarse directamente.
        """
        name = func.__name__
        sig = inspect.signature(func)
        hints = get_type_hints(func)
        description, param_docs = parse_docstring(inspect.getdoc(func) or "")

        params = {}
        required = []
        for param_name, param in sig.parameters.items():
            if param_name == "self":
                continue
            param_type = hints.get(param_name, Any)
            param_schema = self._type_to_json_schema(param_type)
            param_desc = param_docs.get(param_name, "")
            if param.default is not inspect.Parameter.empty and param.default is not None:
                defecto = str(param.default).lower() if isinstance(param.default, bool) else param.default
                param_desc = f"{param_desc} (por defecto: {defecto})".strip()
            params[param_name] = {
                **param_schema,
                "description": param_desc,
            }
            if param.default == inspect.Parameter.empty:
                required.append(param_name)

        self._tools[name] = {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": params,
                "required": required,
            },
            "function": func,
            "confirm": confirm,
            # Segundos máximos de ejecución (None = TOOL_TIMEOUT) y si pide permiso aunque
            # CONFIRM_ACTIONS=false (p. ej. ejecutar comandos: así lo decidió el usuario).
            "timeout": timeout,
            "always_confirm": always_confirm,
        }
        return func

    def _type_to_json_schema(self, typ: Any) -> Dict[str, Any]:
        origin = get_origin(typ)
        args = get_args(typ)

        if typ is str:
            return {"type": "string"}
        elif typ is int:
            return {"type": "integer"}
        elif typ is float:
            return {"type": "number"}
        elif typ is bool:
            return {"type": "boolean"}
        elif typ is list or origin is list or origin is List:
            return {"type": "array", "items": {"type": "string"}}
        elif typ is dict or origin is dict or origin is Dict:
            return {"type": "object"}
        elif origin is Union:
            non_none_args = [arg for arg in args if arg is not type(None)]
            if non_none_args:
                return self._type_to_json_schema(non_none_args[0])
            return {"type": "string"}
        elif origin is Optional:
            if args:
                return self._type_to_json_schema(args[0])
            return {"type": "string"}
        elif typ is type(None):
            return {"type": "string"}
        else:
            return {"type": "string"}

    def get_tool(self, name: str) -> Optional[Dict[str, Any]]:
        return self._tools.get(name)

    def get_all_tools(self) -> List[Dict[str, Any]]:
        return [
            {k: v for k, v in tool.items() if k not in ("function", "confirm", "timeout", "always_confirm")}
            for tool in self._tools.values()
        ]

    def validate_schemas(self) -> List[str]:
        """Comprueba compatibilidad con Ollama y que todo esté documentado."""
        errors = []
        for tool in self._tools.values():
            if not tool.get("description"):
                errors.append(f"Tool '{tool['name']}': sin descripción (docstring)")
            params = tool.get("parameters", {})
            props = params.get("properties", {})
            for prop_name, prop_schema in props.items():
                if prop_schema.get("description", "").startswith("(por defecto") or not prop_schema.get("description"):
                    errors.append(f"Tool '{tool['name']}': parámetro '{prop_name}' sin descripción en 'Args:'")
                prop_type = prop_schema.get("type")
                if isinstance(prop_type, list):
                    errors.append(f"Tool '{tool['name']}': property '{prop_name}' has array type {prop_type}")
                elif prop_type == "null":
                    errors.append(f"Tool '{tool['name']}': property '{prop_name}' has null type")
                if prop_type == "array":
                    items = prop_schema.get("items", {})
                    if not items or items.get("type") != "string":
                        errors.append(f"Tool '{tool['name']}': array property '{prop_name}' must have items.type='string'")
        return errors

    def get_functions(self) -> Dict[str, Callable]:
        return {name: tool["function"] for name, tool in self._tools.items()}

    def call(self, name: str, **kwargs) -> Any:
        tool = self._tools.get(name)
        if not tool:
            raise ValueError(f"Tool '{name}' not found")
        return tool["function"](**kwargs)

    def to_openai_format(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["parameters"],
                },
            }
            for tool in self._tools.values()
        ]


def tool(func: Optional[Callable] = None, *, confirm: Optional[ConfirmFn] = None, timeout: Optional[int] = None,
         always_confirm: bool = False) -> Callable:
    """Decorador: '@tool' o '@tool(confirm=funcion, timeout=segundos, always_confirm=True)'."""

    def decorar(f: Callable) -> Callable:
        return get_global_registry().register(f, confirm=confirm, timeout=timeout, always_confirm=always_confirm)

    return decorar(func) if func is not None else decorar


ToolRegistry._global_registry: Optional[ToolRegistry] = None


def get_global_registry() -> ToolRegistry:
    if ToolRegistry._global_registry is None:
        ToolRegistry._global_registry = ToolRegistry()
    return ToolRegistry._global_registry