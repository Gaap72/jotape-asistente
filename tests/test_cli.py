"""Consola (cli/) y arranque (main.py)."""

import asyncio

import pytest

import main
from cli import commands
from cli.commands import COMMANDS, Session, find_command, resumen_comandos
from core.memory import get_memory


@pytest.mark.parametrize(
    "entrada, nombre, argumento",
    [("/memoria", "/memoria", ""), ("/memoria editor", "/memoria", "editor"), ("/OLVIDAR 3", "/olvidar", "3"),
     ("/historial git commit", "/historial", "git commit"), ("/clear", "/clear", "")],
)
def test_reconoce_comandos(entrada, nombre, argumento):
    cmd, arg = find_command(entrada)
    assert (cmd.nombre, arg) == (nombre, argumento)


@pytest.mark.parametrize("entrada", ["/clear todo", "/memoriaa", "hola", "/inexistente"])
def test_lo_demas_va_al_agente(entrada):
    assert find_command(entrada) is None


def test_la_ayuda_sale_de_la_tabla(capsys):
    find_command("/ayuda")[0].accion(None, "")
    ayuda = capsys.readouterr().out
    assert all(c.uso in ayuda for c in COMMANDS) and "/salir" in ayuda
    assert resumen_comandos().split(" | ") == [c.uso.split(" [")[0] if c.con_argumento else c.nombre for c in COMMANDS]


def test_comandos_de_memoria(capsys):
    get_memory().add("Usa VS Code", "preferencia")
    find_command("/memoria")[0].accion(None, "")
    assert "[1] (preferencia) Usa VS Code" in capsys.readouterr().out
    find_command("/olvidar 1")[0].accion(None, "1")
    assert "Olvidado: Usa VS Code" in capsys.readouterr().out and get_memory().all() == []
    find_command("/olvidar x")[0].accion(None, "x")
    assert "Uso: /olvidar N" in capsys.readouterr().out


def test_voz_no_disponible_no_rompe(capsys):
    def falla():
        raise RuntimeError("sin micrófono")

    sesion = Session(agente=None, loop=asyncio.new_event_loop(), _crear_voz=falla)
    assert sesion.obtener_voz() is None
    assert "La voz no está disponible: sin micrófono" in capsys.readouterr().out


def test_opciones_de_arranque():
    assert main.parse_args(["--web", "--no-abrir"]).no_abrir is True
    assert main.parse_args(["--gui"]).gui is True  # oculta, pero se acepta (abre la web)
    assert main.parse_args([]).voz is False


def test_gui_abre_la_web(monkeypatch, capsys):
    import web.server

    abierta = []
    monkeypatch.setattr(web.server, "run_web", lambda open_browser=True: abierta.append(open_browser))
    monkeypatch.setattr("core.logging_setup.setup_logging", lambda: "log")
    main.main(["--gui", "--no-abrir"])
    assert abierta == [False] and "se abre la interfaz web" in capsys.readouterr().out


def test_ya_no_existe_la_ventana_tkinter():
    assert not (commands.__file__ and __import__("pathlib").Path(main.PROJECT_DIR, "gui").exists())
