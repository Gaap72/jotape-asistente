import asyncio
import os
from pathlib import Path

import pytest

from config.settings import settings
from core.security import SecurityError, ensure_readable, ensure_writable, is_sensitive
from core.tool_executor import ToolExecutor


class Usuario:
    """Simula al usuario que responde a las confirmaciones."""

    def __init__(self, respuesta: bool) -> None:
        self.respuesta = respuesta
        self.preguntas: list[str] = []

    def __call__(self, herramienta: str, accion: str) -> bool:
        self.preguntas.append(accion)
        return self.respuesta


def ejecutor(usuario=None) -> ToolExecutor:
    ex = ToolExecutor()
    ex.ask_user = usuario
    return ex


def ejecutar(ex, nombre, args):
    return asyncio.run(ex.execute(nombre, args, "id"))


# ----------------------------------------------------------- reglas puras
@pytest.mark.parametrize("nombre", [".env", ".env.local", "id_rsa", "id_ed25519", "clave.pem", "x.key", "credentials.json"])
def test_archivos_sensibles(nombre):
    assert is_sensitive(Path("C:/algo") / nombre)


@pytest.mark.parametrize("nombre", [".env.example", "notas.txt", "main.py", "keys.md"])
def test_archivos_normales(nombre):
    assert not is_sensitive(Path("C:/algo") / nombre)


def test_carpeta_ssh_es_sensible():
    assert is_sensitive(Path.home() / ".ssh" / "config")


def test_lectura_de_secretos_bloqueada():
    with pytest.raises(SecurityError):
        ensure_readable(str(Path.home() / ".env"))


def test_escritura_solo_en_carpetas_permitidas(sandbox):
    assert ensure_writable(str(sandbox / "a" / "b.txt")) == (sandbox / "a" / "b.txt").resolve()
    with pytest.raises(SecurityError, match="fuera de las carpetas"):
        ensure_writable(str(sandbox.parent / "fuera.txt"))
    with pytest.raises(SecurityError, match="raíz"):
        ensure_writable(str(sandbox))


def test_carpetas_del_sistema_siempre_bloqueadas(sandbox, monkeypatch):
    monkeypatch.setattr(settings, "allowed_dirs", [str(Path.home()), "C:/"])
    for ruta in [Path.home() / "AppData" / "x.txt", Path(os.environ.get("SystemRoot", "C:/Windows")) / "x.txt"]:
        with pytest.raises(SecurityError, match="sistema"):
            ensure_writable(str(ruta))


# ------------------------------------------------------- herramientas reales
def test_crear_archivo_nuevo_no_pregunta(sandbox):
    usuario = Usuario(True)
    res = ejecutar(ejecutor(usuario), "write_file", {"path": str(sandbox / "n.txt"), "content": "hola"})
    assert "result" in res and usuario.preguntas == []
    assert (sandbox / "n.txt").read_text() == "hola"


def test_sobrescribir_rechazado_no_cambia_nada(sandbox):
    archivo = sandbox / "n.txt"
    archivo.write_text("original")
    usuario = Usuario(False)
    res = ejecutar(ejecutor(usuario), "write_file", {"path": str(archivo), "content": "nuevo"})
    assert "rechazó" in res["error"]
    assert "Sobrescribir" in usuario.preguntas[0]
    assert archivo.read_text() == "original"


def test_sobrescribir_aceptado(sandbox):
    archivo = sandbox / "n.txt"
    archivo.write_text("original")
    ejecutar(ejecutor(Usuario(True)), "write_file", {"path": str(archivo), "content": "nuevo"})
    assert archivo.read_text() == "nuevo"


def test_borrar_va_a_la_papelera(sandbox):
    archivo = sandbox / "borrar.txt"
    archivo.write_text("x")
    usuario = Usuario(True)
    res = ejecutar(ejecutor(usuario), "delete_file", {"path": str(archivo)})
    assert not archivo.exists()
    assert "Papelera" in usuario.preguntas[0]
    papelera = Path(res["result"].split(" to ")[1])
    assert papelera.exists() and papelera.read_text() == "x"


def test_sin_interfaz_las_acciones_de_riesgo_se_rechazan(sandbox):
    archivo = sandbox / "a.txt"
    archivo.write_text("x")
    res = ejecutar(ejecutor(None), "delete_file", {"path": str(archivo)})
    assert "no hay interfaz" in res["error"] and archivo.exists()


def test_confirm_actions_false_no_pregunta(sandbox, monkeypatch):
    monkeypatch.setattr(settings, "confirm_actions", False)
    archivo = sandbox / "a.txt"
    archivo.write_text("x")
    ejecutar(ejecutor(None), "write_file", {"path": str(archivo), "content": "y"})
    assert archivo.read_text() == "y"


def test_grep_ignora_secretos(sandbox):
    (sandbox / ".env").write_text("SECRETO=1")
    (sandbox / "nota.txt").write_text("SECRETO en texto normal")
    res = ejecutar(ejecutor(), "grep_files", {"pattern": "SECRETO", "path": str(sandbox)})
    assert res["result"] == {"total": 1, "coincidencias": ["nota.txt:1: SECRETO en texto normal"]}


def test_post_pide_permiso_y_get_no(monkeypatch):
    import tools.web as web

    monkeypatch.setattr(web.requests, "request", lambda **kw: type("R", (), {"text": "ok", "raise_for_status": lambda s: None})())
    usuario = Usuario(False)
    ex = ejecutor(usuario)
    assert ejecutar(ex, "fetch_url", {"url": "https://ejemplo.invalid"})["result"] == "ok"
    assert usuario.preguntas == []
    assert "rechazó" in ejecutar(ex, "fetch_url", {"url": "https://ejemplo.invalid", "method": "post"})["error"]
    assert "POST" in usuario.preguntas[0]
