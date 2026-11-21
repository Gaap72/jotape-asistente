import asyncio

import pytest

from core.tool_executor import ToolExecutor, coerce_arguments

ESQUEMA = {
    "properties": {
        "flag": {"type": "boolean"},
        "n": {"type": "integer"},
        "x": {"type": "number"},
        "tags": {"type": "array"},
        "h": {"type": "object"},
        "s": {"type": "string"},
    }
}


@pytest.mark.parametrize(
    "entrada, esperado",
    [
        ({"flag": "False"}, {"flag": False}),
        ({"flag": "sí"}, {"flag": True}),
        ({"flag": 1}, {"flag": True}),
        ({"n": "5"}, {"n": 5}),
        ({"n": "5.0"}, {"n": 5}),
        ({"x": "2.5"}, {"x": 2.5}),
        ({"tags": "a"}, {"tags": ["a"]}),
        ({"tags": '["a", "b"]'}, {"tags": ["a", "b"]}),
        ({"h": '{"k": 1}'}, {"h": {"k": 1}}),
        ({"s": 3}, {"s": "3"}),
        ({"s": {"a": 1}}, {"s": '{"a": 1}'}),
    ],
)
def test_coerce_convierte_al_tipo_del_esquema(entrada, esperado):
    assert coerce_arguments(entrada, ESQUEMA) == esperado


def test_coerce_descarta_none_y_desconocidos():
    assert coerce_arguments({"n": None, "inventado": 1, "s": "ok"}, ESQUEMA) == {"s": "ok"}


def test_coerce_valor_invalido_se_deja_igual():
    assert coerce_arguments({"n": "abc"}, ESQUEMA) == {"n": "abc"}


def ejecutar(ex, nombre, args):
    return asyncio.run(ex.execute(nombre, args, "id"))


def test_herramienta_inexistente():
    assert "no se encuentra registrada" in ejecutar(ToolExecutor(), "no_existe", {})["error"]


def test_list_files_con_booleano_en_texto(sandbox):
    (sandbox / "sub").mkdir()
    (sandbox / "sub" / "b.txt").write_text("x")
    (sandbox / "a.txt").write_text("x")
    res = ejecutar(ToolExecutor(), "list_files", {"path": str(sandbox), "recursive": "False"})
    assert res["result"] == {"carpeta": str(sandbox), "total_carpetas": 1, "carpetas": ["sub"], "total": 1, "archivos": ["a.txt"]}


def test_excepcion_de_la_herramienta_se_devuelve_como_error(sandbox):
    res = ejecutar(ToolExecutor(), "read_file", {"path": str(sandbox / "no_existe.txt")})
    assert res["error"].startswith("FileNotFoundError")
