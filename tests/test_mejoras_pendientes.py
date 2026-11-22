"""PDF y Word, lectura rápida, comandos peligrosos, respaldo, tareas entre sesiones, uso y ayudante de git."""

import asyncio
import json
import os
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from config.settings import settings
from core import backup, documents, jobs, timers, usage
from core.tool_executor import ToolExecutor

WIN = pytest.mark.skipif(sys.platform != "win32", reason="usa cmd.exe")


def ejecutar(ex, nombre, args):
    return asyncio.run(ex.execute(nombre, args, "id"))


# ---------------------------------------------------------------- PDF y Word
def _pdf(ruta: Path, texto: str) -> Path:
    """PDF mínimo con una línea de texto (pypdf reconstruye la tabla xref)."""
    contenido = f"BT /F1 12 Tf 72 720 Td ({texto}) Tj ET".encode("latin-1")
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(contenido)).encode() + b" >>\nstream\n" + contenido + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    salida, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objetos, 1):
        offsets.append(len(salida))
        salida += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(salida)
    salida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
    salida += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    salida += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    ruta.write_bytes(salida)
    return ruta


def _docx(ruta: Path) -> Path:
    import docx

    d = docx.Document()
    d.add_heading("Arboles binarios", level=1)
    d.add_paragraph("El recorrido inorden visita izquierda, raiz y derecha.")
    tabla = d.add_table(rows=1, cols=2)
    tabla.rows[0].cells[0].text, tabla.rows[0].cells[1].text = "Nodo", "Valor"
    d.save(str(ruta))
    return ruta


def test_pdf_y_word(sandbox):
    from tools.filesystem import read_file

    pdf = _pdf(sandbox / "guia.pdf", "Hola desde el PDF de la escuela")
    assert "--- página 1 ---" in read_file(str(pdf)) and "Hola desde el PDF" in read_file(str(pdf))
    word = _docx(sandbox / "tarea.docx")
    texto = read_file(str(word))
    assert "## Arboles binarios" in texto and "inorden" in texto and "Nodo | Valor" in texto


def test_buscar_dentro_y_en_carpeta(sandbox):
    from tools.filesystem import buscar_en_documentos, read_file

    _docx(sandbox / "tarea.docx")
    _pdf(sandbox / "sub_guia.pdf", "Entrega el viernes")
    assert read_file(str(sandbox / "tarea.docx"), buscar="INORDEN").startswith("[1 coincidencias de «INORDEN»")
    r = buscar_en_documentos("viernes", str(sandbox))
    assert r["total"] == 1 and r["documentos_revisados"] == 2 and "sub_guia.pdf" in r["coincidencias"][0]


def test_archivo_largo_da_principio_indice_y_aviso(sandbox):
    from tools.filesystem import read_file

    lineas = [f"## Sección {i}" if i % 50 == 0 else f"línea {i} " + "x" * 60 for i in range(400)]
    (sandbox / "largo.md").write_text("\n".join(lineas), encoding="utf-8")
    texto = read_file(str(sandbox / "largo.md"))
    assert len(texto) < documents.READ_CHARS + 1500 and "de 400. Para ver más usa offset=" in texto
    assert "[Índice: 1: ## Sección 0 | 51: ## Sección 50" in texto
    assert read_file(str(sandbox / "largo.md"), offset=390).startswith("391: línea 390")


def test_binario_no_se_lee(sandbox):
    from tools.filesystem import read_file

    (sandbox / "foto.png").write_bytes(b"\x89PNG\0\0\0basura")
    with pytest.raises(ValueError, match="binario"):
        read_file(str(sandbox / "foto.png"))


def test_cache_de_documentos(sandbox):
    word = _docx(sandbox / "t.docx")
    documents.extract_text(word)
    t = time.perf_counter()
    documents.extract_text(word)
    assert time.perf_counter() - t < 0.01


def test_extension_file_reader_lee_pdf_y_busca(sandbox):
    import importlib.util

    spec = importlib.util.spec_from_file_location("fr", Path(__file__).parent.parent / "extensions" / "file_reader" / "tool.py")
    fr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fr)
    pdf = _pdf(sandbox / "g.pdf", "Contrato de prueba")
    assert "Contrato de prueba" in fr.run(filepath=str(pdf))["content"]
    assert fr.run(filepath=str(pdf), buscar="contrato")["coincidencias"] == 1
    assert fr.DEFAULT_MAX_CHARS == 4000


# ------------------------------------------------------ comandos peligrosos
@pytest.mark.parametrize("comando, peligroso", [
    ("git push --force origin main", True), ("git reset --hard HEAD~1", True), ("del /s /q build", True),
    ("rd /s /q node_modules", True), ("format D:", True), ("git clean -fd", True), ("git branch -D vieja", True),
    ("git status", False), ("git push", False), ("npm install", False), ("git branch -d vieja", False),
    ("python model.py --format json", False), ("echo delete", False),
])
def test_detecta_comandos_peligrosos(comando, peligroso):
    assert (jobs.danger_reason(comando) is not None) == peligroso


@WIN
def test_peligroso_pide_dos_veces(sandbox):
    (sandbox / "borrar.txt").write_text("x")
    preguntas = []
    respuestas = iter([True, False])  # sí a la primera, no a la segunda
    ex = ToolExecutor()
    ex.ask_user = lambda h, a: preguntas.append(a) or next(respuestas)
    res = ejecutar(ex, "ejecutar_comando", {"comando": "del /q borrar.txt", "carpeta": str(sandbox)})
    assert "rechazó" in res["error"] and (sandbox / "borrar.txt").exists()
    assert preguntas[0].startswith(jobs.DANGER_MARK) and preguntas[1].startswith("SEGUNDA CONFIRMACIÓN")


@WIN
def test_normal_pide_una_vez(sandbox):
    preguntas = []
    ex = ToolExecutor()
    ex.ask_user = lambda h, a: preguntas.append(a) or True
    assert ejecutar(ex, "ejecutar_comando", {"comando": "echo hola", "carpeta": str(sandbox), "espera": 20})["result"]["ok"]
    assert len(preguntas) == 1


# ------------------------------------------------------------------- respaldo
def _datos():
    Path(settings.memory_file).write_text('{"recuerdos": []}', encoding="utf-8")
    Path(settings.notes_file).write_text("- nota", encoding="utf-8")
    chats = Path(settings.history_dir)
    chats.mkdir(parents=True, exist_ok=True)
    (chats / "c1.json").write_text("{}", encoding="utf-8")


def test_respaldo_incluye_tus_datos_y_no_el_env():
    _datos()
    ruta = backup.make_backup()
    nombres = zipfile.ZipFile(ruta).namelist()
    assert {"memoria.json", "notas.md", "chats/c1.json"} <= set(nombres)
    assert not any(".env" in n for n in nombres)
    assert ruta.parent == backup.backup_dir()


def test_respaldo_diario_y_se_guardan_14(monkeypatch):
    _datos()
    monkeypatch.setattr(backup, "_ultima_revision", 0.0)
    assert backup.maybe_backup() is not None
    monkeypatch.setattr(backup, "_ultima_revision", 0.0)
    assert backup.maybe_backup() is None  # ya hay uno de hoy
    for i in range(20):
        backup.make_backup(f"x{i}")
    assert len(backup.list_backups()) == backup.KEEP


def test_restaurar_guarda_antes_y_no_sale_de_tus_datos(tmp_path):
    _datos()
    zip_bueno = backup.make_backup()
    Path(settings.notes_file).write_text("cambiado", encoding="utf-8")
    malo = tmp_path / "malo.zip"
    with zipfile.ZipFile(malo, "w") as z:
        z.writestr("notas.md", "- nota restaurada")
        z.writestr("../../fuera.txt", "no")
        z.writestr("otra_cosa.txt", "no")
    assert backup.restore(str(malo)) == ["notas.md"]
    assert Path(settings.notes_file).read_text(encoding="utf-8") == "- nota restaurada"
    assert any("antes-de-restaurar" in p.name for p in backup.list_backups())
    assert not (tmp_path.parent / "fuera.txt").exists() and zip_bueno.exists()


# -------------------------------------------------------- tareas entre sesiones
def _registrar(registros):
    jobs.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    (jobs.JOBS_DIR / "registro.json").write_text(json.dumps({"tareas": registros}), encoding="utf-8")


def test_tarea_que_no_sigue_viva_queda_sin_resultado_y_se_avisa_una_vez(monkeypatch):
    avisos = []
    monkeypatch.setattr(timers, "_notifier", lambda t, m: avisos.append(m))
    _registrar([{"id": 7, "comando": "npm run build", "carpeta": ".", "inicio": time.time() - 60, "log": "x.log",
                 "pid": 999999, "codigo": None}])
    assert jobs.startup_report() == 1
    t = jobs.get_job(7)
    assert t.interrumpida and not t.activa and "sin resultado" in t.estado()
    assert "[7] npm run build" in avisos[0]
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_loaded", False)
    assert jobs.startup_report() == 0  # no se repite en el siguiente arranque


@WIN
def test_tarea_viva_de_la_sesion_anterior_se_adopta_y_se_detiene(sandbox):
    proceso = subprocess.Popen("ping -n 30 127.0.0.1", shell=True, stdout=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        _registrar([{"id": 3, "comando": "ping -n 30 127.0.0.1", "carpeta": str(sandbox), "inicio": time.time(),
                     "log": str(sandbox / "x.log"), "pid": proceso.pid, "codigo": None}])
        t = jobs.get_job()
        assert t.id == 3 and t.activa and "desde la sesión anterior" in t.estado()
        assert jobs.stop_job(3).estado() == "detenida"
        proceso.wait(timeout=10)
        nueva = jobs.run_command("echo hola", str(sandbox), espera=20)
        assert nueva["tarea"] == 4  # la numeración sigue
    finally:
        if proceso.poll() is None:
            proceso.kill()


def test_pid_reutilizado_no_cuenta():
    assert jobs._pid_alive(os.getpid(), time.time() - 3600) is False  # vivo, pero no es el mismo proceso
    assert jobs._pid_alive(0, time.time()) is False


@WIN
def test_relanzar(sandbox):
    jobs.run_command("echo uno", str(sandbox), espera=20)
    r = jobs.relaunch_job(jobs.list_jobs()[-1].id, 20)
    assert r["ok"] and "uno" in r["salida"]


# ------------------------------------------------------------------------ uso
def test_resumen_de_uso(tmp_path):
    log = tmp_path / "agente.log"
    log.write_text("\n".join([
        "2026-11-20 10:00:00,000 INFO    __main__: === Inicio (app) ===",
        "2026-11-20 10:00:01,000 INFO    core.agent: USUARIO: hola",
        "2026-11-20 10:00:03,000 INFO    core.agent: AGENTE: hola",
        "2026-11-21 09:00:00,000 INFO    core.agent: USUARIO: compila",
        '2026-11-21 09:00:01,000 INFO    core.tool_executor: TOOL ejecutar_comando {"comando": "x"} -> OK (1.50s) {}',
        '2026-11-21 09:00:02,000 INFO    core.tool_executor: TOOL read_file {"path": "y"} -> ERROR (0.00s) FileNotFoundError: y',
        '2026-11-21 09:00:02,500 INFO    core.tool_executor: TOOL ejecutar_comando {"comando": "z"} -> RECHAZADA: no',
        "2026-11-21 09:00:09,000 INFO    core.agent: AGENTE: listo",
        "2026-11-21 09:01:00,000 INFO    core.voice: Escucha (0.10s): 'JotaPe abre' -> activación=True",
        "2026-11-21 09:02:00,000 ERROR   core.web: algo falló",
        "basura sin formato",
    ]), encoding="utf-8")
    d = usage.summary(dias=7, ahora=datetime(2026, 11, 21, 12, 0), archivos=[log])
    assert d["peticiones"] == 2 and d["respuesta_mediana_s"] == 5.5  # 2 s y 9 s
    assert d["herramientas"][0] == {"nombre": "ejecutar_comando", "usos": 2, "fallos": 0, "rechazadas": 1, "segundos_medio": 1.5}
    assert d["fallos_de_herramientas"] == 1 and d["activaciones_por_voz"] == 1 and d["arranques"] == {"app": 1}
    assert [e["texto"][:12] for e in d["errores_recientes"]] == ["core.web: al", "read_file: E"]
    assert d["por_dia"][-2:] == [{"dia": "2026-11-20", "peticiones": 1}, {"dia": "2026-11-21", "peticiones": 1}]


def test_uso_en_la_web(no_ollama, tmp_path):
    from core.agent import Agent
    from web.server import WebSession, create_app

    cliente = create_app(WebSession(agent_factory=lambda ask_user: Agent(extensions_dir=str(tmp_path / "x"),
                                                                         ask_user=ask_user))).test_client()
    d = cliente.get("/api/uso?dias=30").get_json()
    assert d["dias"] == 30 and len(d["por_dia"]) == 30


# --------------------------------------------------------------------- git
@pytest.fixture
def repo(sandbox, monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "Prueba", "GIT_AUTHOR_EMAIL": "prueba@example.invalid",
                 "GIT_COMMITTER_NAME": "Prueba", "GIT_COMMITTER_EMAIL": "prueba@example.invalid"}.items():
        monkeypatch.setenv(k, v)
    carpeta = sandbox / "miapp"
    carpeta.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=carpeta, check=True)
    (carpeta / "app.py").write_text("print(1)\n")
    subprocess.run(["git", "add", "-A"], cwd=carpeta, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "inicio"], cwd=carpeta, check=True)
    return carpeta


def test_ver_cambios_y_commit(repo):
    from tools.git_helper import _confirm_commit, hacer_commit, ver_cambios_git

    (repo / "app.py").write_text("print(2)\n")
    (repo / "nuevo.py").write_text("x = 1\n")
    d = ver_cambios_git(str(repo))
    assert d["rama"] == "main" and d["archivos_cambiados"] == 2 and " M app.py" in d["cambios"]
    assert "print(2)" in d["diff"] and d["ultimos_commits"][0].endswith("inicio")
    texto = _confirm_commit({"proyecto": str(repo), "mensaje": "Cambia el número", "subir": False})
    assert "«Cambia el número»" in texto and "sin subirlo" in texto and "app.py" in texto
    r = hacer_commit(str(repo), "Cambia el número")
    assert r["ok"] and r["commit"].endswith("Cambia el número") and "subido" not in r
    assert ver_cambios_git(str(repo))["archivos_cambiados"] == 0


def test_commit_se_niega_con_secretos(repo):
    from tools.git_helper import hacer_commit, ver_cambios_git

    (repo / ".env").write_text("TOKEN=secreto\n")
    assert "aviso_secretos" in ver_cambios_git(str(repo))
    with pytest.raises(PermissionError, match=".env"):
        hacer_commit(str(repo), "con secretos")


def test_commit_siempre_pide_permiso(repo, monkeypatch):
    monkeypatch.setattr(settings, "confirm_actions", False)
    (repo / "app.py").write_text("print(3)\n")
    preguntas = []
    ex = ToolExecutor()
    ex.ask_user = lambda h, a: preguntas.append(a) or False
    res = ejecutar(ex, "hacer_commit", {"proyecto": str(repo), "mensaje": "x", "subir": True})
    assert "rechazó" in res["error"] and "Y SUBIRLO" in preguntas[0]


# ----------------------------------------------- lo que salió en la prueba real
@pytest.mark.parametrize("texto, esperado", [
    ("Ejecuta rd /s /q build en la carpeta C:/x/prueba", {"comando": "rd /s /q build", "carpeta": "C:/x/prueba"}),
    ("ejecuta `npm run build` en tienda-dolores", {"comando": "npm run build", "carpeta": "tienda-dolores"}),
    ('Ejecuta en la carpeta "C:/x/y z" el comando: npm run dev', {"comando": "npm run dev", "carpeta": "C:/x/y z"}),
    ("Ejecuta git status en la carpeta prpyecto IA y dime en qué rama está", None),  # pide más cosas: va al modelo
    ("corre los tests en el proyecto", None),
    ("lanza chrome en la pantalla 2", None),
])
def test_orden_de_comando_clara_va_siempre_a_la_herramienta(texto, esperado):
    from core.agent import forced_command

    assert forced_command(texto) == esperado


def test_archivo_por_nombre_aunque_se_invente_la_extension(sandbox):
    from tools.filesystem import locate

    destino = sandbox / "Escuela" / "UTM" / "Documentacion_Arboles.docx"
    destino.parent.mkdir(parents=True)
    _docx(destino)
    assert locate(str(sandbox / "Documents" / "Documentacion_Arboles.md")) == str(destino)
    assert locate("Documentacion_Arboles.docx") == str(destino)


def test_busqueda_en_documentos_es_compacta(sandbox):
    from tools.filesystem import buscar_en_documentos

    for i in range(3):
        _pdf(sandbox / f"guia{i}.pdf", "OAuth " * 5)
    r = buscar_en_documentos("oauth", str(sandbox))
    assert r["total"] == 3 and all("(1 veces)" in c and "«OAuth" in c for c in r["coincidencias"])
    assert sum(len(c) for c in r["coincidencias"]) < 600


# ------------------------------------------------------------------- música
@pytest.mark.parametrize("texto, esperado", [
    ("requiero que pongas una playlist del cantante de milo J", {"termino": "milo J", "playlist": True}),
    ("pon una playlist de Milo J", {"termino": "Milo J", "playlist": True}),
    ("pon música de Bad Bunny", {"termino": "Bad Bunny", "playlist": True}),
    ("ponme la canción Rara Vez de Milo J", {"termino": "Rara Vez de Milo J", "playlist": False}),
    ("reproduce un video de gatos en youtube", {"termino": "gatos", "playlist": False}),
    ("quiero escuchar a Peso Pluma", {"termino": "Peso Pluma", "playlist": True}),
    ("toca canciones de Duki", {"termino": "Duki", "playlist": True}),
    ("pon la música más baja", None), ("pon el volumen al 50", None), ("pon un temporizador de 5 minutos", None),
    ("abre Chrome", None),
])
def test_reconoce_peticiones_de_musica(texto, esperado):
    from core.dictation import music_request

    assert music_request(texto) == esperado


def test_por_voz_pone_musica_y_no_abre_una_app():
    from core.dictation import parse_intent

    intento = parse_intent("pon una playlist de Milo J")
    assert (intento.kind, intento.text, intento.app) == ("music", "Milo J", "playlist")


def test_playlist_abre_la_lista_y_si_no_hay_la_busqueda(monkeypatch):
    import webbrowser

    import tools.multimedia as mm

    abiertas = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: abiertas.append(url))
    monkeypatch.setattr(mm, "find_youtube_playlist", lambda t: "https://www.youtube.com/watch?v=abcdefghijk&list=PLx")
    assert "playlist" in mm.reproducir_youtube("Milo J", playlist=True)
    monkeypatch.setattr(mm, "find_youtube_playlist", lambda t: None)
    assert "elijas" in mm.reproducir_youtube("Milo J", playlist=True)
    assert abiertas[0].endswith("list=PLx") and "search_query=Milo+J&sp=" in abiertas[1]


def test_extrae_la_playlist_de_la_pagina(monkeypatch):
    import requests

    import tools.multimedia as mm

    html = 'x "watchEndpoint":{"videoId":"9GCyD6HexgM","playlistId":"PLQrCjqpo8BVQ2Rw"} y'
    monkeypatch.setattr(requests, "get", lambda *a, **k: type("R", (), {"text": html, "raise_for_status": lambda s: None})())
    assert mm.find_youtube_playlist("Milo J") == "https://www.youtube.com/watch?v=9GCyD6HexgM&list=PLQrCjqpo8BVQ2Rw"
