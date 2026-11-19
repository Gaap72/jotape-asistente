import asyncio
import textwrap

from core.tool_executor import ToolExecutor
from extension_loader import ExtensionLoader

TOOL_OK = '''
TOOL_DEFINITION = {
    "name": "saludar",
    "description": "Saluda.",
    "parameters": {"type": "object", "properties": {"nombre": {"type": "string"}, "veces": {"type": "integer"}}},
}

def needs_confirmation(args):
    return "Saludar a " + args["nombre"] if args.get("nombre") == "jefe" else None

def run(nombre, veces=1):
    return {"success": True, "texto": ("hola " + nombre + " ") * veces}
'''


def crear(tmp_path, carpeta, codigo, docs=None):
    d = tmp_path / carpeta
    d.mkdir()
    (d / "tool.py").write_text(textwrap.dedent(codigo), encoding="utf-8")
    if docs:
        (d / "docs.md").write_text(docs, encoding="utf-8")


def test_carga_valida_con_docs_y_confirmacion(tmp_path):
    crear(tmp_path, "saludo", TOOL_OK, docs="# Saludo\nÚsala para saludar.")
    reporte = ExtensionLoader(str(tmp_path)).load_all()
    assert [e.tool_name for e in reporte.loaded_extensions] == ["saludar"]
    assert reporte.tools_definitions[0]["type"] == "function"
    assert "Úsala para saludar" in reporte.consolidated_docs
    assert "saludar" in reporte.tool_confirms


def test_errores_por_carpeta_no_detienen_la_carga(tmp_path):
    crear(tmp_path, "a_buena", TOOL_OK)
    crear(tmp_path, "rota", "esto no es python(")
    crear(tmp_path, "sin_run", 'TOOL_DEFINITION = {"name": "x"}')
    crear(tmp_path, "z_duplicada", TOOL_OK)
    (tmp_path / "vacia").mkdir()
    (tmp_path / "_privada").mkdir()

    reporte = ExtensionLoader(str(tmp_path)).load_all()
    assert [e.folder_name for e in reporte.loaded_extensions] == ["a_buena"]
    assert set(reporte.failed_extensions) == {"rota", "sin_run", "z_duplicada", "vacia"}


def test_ejecucion_con_coercion_y_confirmacion(tmp_path):
    crear(tmp_path, "saludo", TOOL_OK)
    loader = ExtensionLoader(str(tmp_path))
    loader.load_all()
    ex = ToolExecutor(extension_loader=loader)
    preguntas = []
    ex.ask_user = lambda tool, accion: preguntas.append(accion) or False

    res = asyncio.run(ex.execute("saludar", {"nombre": "Ana", "veces": "2"}, "id"))
    assert res["result"]["texto"] == "hola Ana hola Ana "
    assert preguntas == []

    res = asyncio.run(ex.execute("saludar", {"nombre": "jefe"}, "id"))
    assert "rechazó" in res["error"] and preguntas == ["Saludar a jefe"]
