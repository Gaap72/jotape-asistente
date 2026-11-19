from typing import Optional

import tools  # noqa: F401  (registra todas las herramientas)
from tools.registry import ToolRegistry, get_global_registry, parse_docstring


def test_parse_docstring_separa_descripcion_y_parametros():
    doc = """Lee un archivo.

    Args:
        path: Ruta del archivo.
        limit: Máximo de líneas;
            puede seguir en otra línea.
    """
    descripcion, params = parse_docstring(doc)
    assert descripcion == "Lee un archivo."
    assert params == {"path": "Ruta del archivo.", "limit": "Máximo de líneas; puede seguir en otra línea."}


def test_parse_docstring_sin_args():
    assert parse_docstring("Solo descripción.") == ("Solo descripción.", {})


def test_todas_las_herramientas_estan_documentadas():
    assert get_global_registry().validate_schemas() == []


def test_esquema_tipos_y_valores_por_defecto():
    reg = ToolRegistry()

    def ejemplo(a: str, b: bool = False, c: Optional[dict] = None, d: list[str] = None) -> str:
        """Ejemplo.

        Args:
            a: Texto.
            b: Bandera.
            c: Diccionario.
            d: Lista.
        """
        return a

    reg.register(ejemplo)
    params = reg.get_tool("ejemplo")["parameters"]
    props = params["properties"]
    assert params["required"] == ["a"]
    assert props["b"] == {"type": "boolean", "description": "Bandera. (por defecto: false)"}
    assert props["c"]["type"] == "object"
    assert props["d"]["type"] == "array"


def test_confirm_no_se_expone_al_modelo():
    reg = ToolRegistry()

    def peligrosa(x: str) -> str:
        """Hace algo.

        Args:
            x: Algo.
        """
        return x

    reg.register(peligrosa, confirm=lambda args: "seguro?")
    assert reg.get_tool("peligrosa")["confirm"]({}) == "seguro?"
    assert "confirm" not in reg.to_openai_format()[0]["function"]
    assert "confirm" not in reg.get_all_tools()[0]
