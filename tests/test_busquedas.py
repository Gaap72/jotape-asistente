"""Búsquedas (glob/grep): rápidas y sin entrar en dependencias, compilados ni binarios."""

from tools.filesystem import glob_files, grep_files


def _proyecto(sandbox):
    (sandbox / "src").mkdir()
    (sandbox / "src" / "app.py").write_text("print('hola Piper')\n", encoding="utf-8")
    (sandbox / "src" / "util.py").write_text("x = 1\n", encoding="utf-8")
    for basura in ("node_modules/pkg", "venv/Lib", "bin/Debug", "obj", ".git"):
        (sandbox / basura).mkdir(parents=True)
        (sandbox / basura / "copia.py").write_text("Piper\n", encoding="utf-8")
    (sandbox / "modelo.bin").write_bytes(b"Piper\0\0\0")
    return sandbox


def test_glob_no_entra_en_dependencias_ni_compilados(sandbox):
    _proyecto(sandbox)
    assert glob_files("*.py", str(sandbox))["archivos"] == ["src\\app.py", "src\\util.py"]


def test_glob_con_carpeta_en_el_patron(sandbox):
    _proyecto(sandbox)
    assert glob_files("src/*.py", str(sandbox))["total"] == 2
    assert glob_files("**/app.py", str(sandbox))["archivos"] == ["src\\app.py"]


def test_grep_salta_binarios_y_dependencias(sandbox):
    _proyecto(sandbox)
    assert grep_files("Piper", str(sandbox))["coincidencias"] == ["src\\app.py:1: print('hola Piper')"]


def test_grep_con_texto_que_no_es_regex(sandbox):
    _proyecto(sandbox)
    assert grep_files("print('hola", str(sandbox))["total"] == 1  # paréntesis sin cerrar: se busca literal
