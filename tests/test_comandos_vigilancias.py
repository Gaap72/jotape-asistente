"""Comandos con permiso, tareas en segundo plano, recordatorios que se repiten y vigilancias."""

import asyncio
import sys
import time
from datetime import datetime, timedelta

import pytest

from config.settings import settings
from core import jobs, reminders, timers, watchers
from core.dictation import VoiceIntent, parse_intent, tasks_and_watches
from core.tool_executor import ToolExecutor
from tools.registry import get_global_registry

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="los comandos usan cmd.exe")

AHORA = datetime(2026, 11, 21, 16, 0)  # sábado 21 de noviembre, 16:00


@pytest.fixture(autouse=True)
def tareas_temporales(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "JOBS_DIR", tmp_path / "tareas")
    monkeypatch.setattr(jobs, "_jobs", {})
    yield
    for t in list(jobs._jobs.values()):
        if t.activa:
            jobs.stop_job(t.id)


@pytest.fixture
def sandbox(sandbox):
    """La del conftest, pero deteniendo antes las tareas: si no, su carpeta queda en uso y no se borra."""
    yield sandbox
    for t in list(jobs._jobs.values()):
        if t.activa:
            jobs.stop_job(t.id)


@pytest.fixture
def avisos(monkeypatch):
    lista = []
    monkeypatch.setattr(timers, "_notifier", lambda titulo, mensaje: lista.append(mensaje))
    return lista


def esperar(condicion, segundos=10.0):
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.05)
    return False


# ----------------------------------------------------------------------- tareas
def test_comando_rapido_devuelve_la_salida(sandbox):
    res = jobs.run_command("echo canción con acentos", str(sandbox), espera=20)
    assert res["terminado"] and res["ok"] and "canción con acentos" in res["salida"]


def test_codigo_de_error(sandbox):
    res = jobs.run_command("exit /b 3", str(sandbox), espera=20)
    assert res["terminado"] and res["codigo"] == 3 and not res["ok"]


def test_comando_largo_pasa_a_segundo_plano_y_avisa(sandbox, avisos):
    res = jobs.run_command("ping -n 3 127.0.0.1 >nul & echo listo", str(sandbox), espera=1)
    assert not res["terminado"] and "segundo plano" in res["mensaje"]
    tarea = jobs.get_job(res["tarea"])
    assert esperar(lambda: not tarea.activa) and esperar(lambda: avisos)
    assert f"La tarea {tarea.id}" in avisos[0] and "terminó bien" in avisos[0]
    assert "listo" in jobs.read_output(tarea)


def test_detener_tarea(sandbox, avisos):
    res = jobs.run_command("ping -n 60 127.0.0.1", str(sandbox), espera=1)
    tarea = jobs.stop_job(res["tarea"])
    assert not tarea.activa and tarea.estado() == "detenida"
    time.sleep(0.3)
    assert avisos == []  # detenida a propósito: no se avisa


def test_carpeta_inexistente_y_comando_vacio(sandbox):
    with pytest.raises(LookupError):
        jobs.run_command("dir", "carpeta-que-no-existe-xyz")
    with pytest.raises(ValueError):
        jobs.run_command("   ", str(sandbox))


def test_tarea_inexistente():
    with pytest.raises(LookupError):
        jobs.get_job(999)


# -------------------------------------------------------------------- permisos
def ejecutar(ex, nombre, args):
    return asyncio.run(ex.execute(nombre, args, "id"))


def test_ejecutar_comando_siempre_pide_permiso(sandbox, monkeypatch):
    monkeypatch.setattr(settings, "confirm_actions", False)  # aunque estén desactivadas las confirmaciones
    preguntas = []
    ex = ToolExecutor()
    ex.ask_user = lambda h, accion: preguntas.append(accion) or False
    res = ejecutar(ex, "ejecutar_comando", {"comando": "echo hola", "carpeta": str(sandbox)})
    assert "rechazó" in res["error"]
    assert preguntas == [f"Ejecutar en {sandbox}:\n    echo hola"]  # muestra el comando exacto
    assert jobs.list_jobs() == []  # no se ejecutó nada


def test_ejecutar_comando_con_permiso(sandbox):
    ex = ToolExecutor()
    ex.ask_user = lambda h, accion: True
    res = ejecutar(ex, "ejecutar_comando", {"comando": "echo hola", "carpeta": str(sandbox), "espera": "20"})
    assert res["result"]["ok"] and "hola" in res["result"]["salida"]


def test_sin_interfaz_no_se_ejecuta(sandbox):
    res = ejecutar(ToolExecutor(), "ejecutar_comando", {"comando": "echo hola", "carpeta": str(sandbox)})
    assert "no hay interfaz" in res["error"] and jobs.list_jobs() == []


def test_timeout_propio_de_la_herramienta():
    meta = get_global_registry().get_tool("ejecutar_comando")
    assert meta["always_confirm"] and meta["timeout"] > jobs.MAX_WAIT
    assert all("always_confirm" not in t and "timeout" not in t for t in get_global_registry().get_all_tools())


def test_repetir_comando_pide_permiso_al_crearlo(sandbox, monkeypatch):
    monkeypatch.setattr(settings, "confirm_actions", False)
    preguntas = []
    ex = ToolExecutor()
    ex.ask_user = lambda h, accion: preguntas.append(accion) or False
    res = ejecutar(ex, "repetir_comando", {"comando": "git fetch", "cada_minutos": 30, "carpeta": str(sandbox)})
    assert "rechazó" in res["error"] and "cada 30 min" in preguntas[0] and "git fetch" in preguntas[0]
    assert watchers.all_watches() == []


# --------------------------------------------------------- recordatorios repetidos
@pytest.mark.parametrize(
    "texto, momento, repetir, que",
    [
        ("recuérdame cada día a las 8 tomar la pastilla", "2026-11-22 08:00", "diario", "tomar la pastilla"),
        ("recuérdame todos los días a las 10 de la noche apagar la compu", "2026-11-21 22:00", "diario", "apagar la compu"),
        ("recuérdame todos los días hacer ejercicio", "2026-11-22 09:00", "diario", "hacer ejercicio"),
        ("recuérdame cada lunes a las 9 la junta", "2026-11-23 09:00", "semanal", "junta"),
        ("recuérdame cada sábado a las 11 regar", "2026-11-28 11:00", "semanal", "regar"),
        ("recuérdame de lunes a viernes a las 7 revisar el correo", "2026-11-23 07:00", "laborables", "revisar el correo"),
        ("recuérdame cada 2 horas tomar agua", "2026-11-21 18:00", "cada:120", "tomar agua"),
        ("recuérdame cada media hora estirarme", "2026-11-21 16:30", "cada:30", "estirarme"),
        ("recuérdame cada hora mirar el horno", "2026-11-21 17:00", "cada:60", "mirar el horno"),
        ("recuérdame mañana a las 8 entregar la tarea", "2026-11-22 08:00", "", "entregar la tarea"),
    ],
)
def test_entiende_repeticiones(texto, momento, repetir, que):
    cuando, rep = reminders.parse_reminder(texto, AHORA)
    assert (f"{cuando.momento:%Y-%m-%d %H:%M}", rep) == (momento, repetir)
    assert reminders.extract_what(texto, cuando) == que


def test_sin_fecha_ni_repeticion():
    assert reminders.parse_reminder("recuérdame que tengo que estudiar", AHORA) is None


@pytest.mark.parametrize(
    "repetir, anterior, ahora, siguiente",
    [
        ("diario", "2026-11-21 08:00", "2026-11-21 08:00", "2026-11-22 08:00"),
        ("diario", "2026-11-18 08:00", "2026-11-21 10:00", "2026-11-22 08:00"),  # equipo apagado: no repite los perdidos
        ("laborables", "2026-11-20 07:00", "2026-11-20 07:01", "2026-11-23 07:00"),  # viernes -> lunes
        ("semanal", "2026-11-23 09:00", "2026-11-23 09:00", "2026-11-30 09:00"),
        ("cada:120", "2026-11-21 08:00", "2026-11-21 15:00", "2026-11-21 16:00"),
    ],
)
def test_siguiente_vez(repetir, anterior, ahora, siguiente):
    f = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M")  # noqa: E731
    assert reminders.next_occurrence(repetir, f(anterior), f(ahora)) == f(siguiente)


@pytest.mark.parametrize(
    "repetir, texto",
    [("diario", "todos los días a las 8 de la mañana"), ("laborables", "de lunes a viernes a las 8 de la mañana"),
     ("semanal", "cada domingo a las 8 de la mañana"), ("cada:30", "cada media hora"), ("cada:60", "cada hora"),
     ("cada:180", "cada 3 horas"), ("cada:45", "cada 45 minutos")],
)
def test_describe_repeticion(repetir, texto):
    assert reminders.describe_repeat(repetir, datetime(2026, 11, 22, 8, 0)) == texto


def test_el_repetido_se_reprograma_al_avisar(avisos):
    pasado = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
    reminders._guardar([reminders.Reminder(1, pasado, "Tomar la pastilla", pasado, repetir="diario"),
                        reminders.Reminder(2, pasado, "Una vez", pasado)])
    assert reminders.fire_due() == 2
    assert any("Tomar la pastilla (todos los días" in a for a in avisos)
    pendientes = reminders.pending()
    assert [r.id for r in pendientes] == [1] and pendientes[0].momento > datetime.now()
    assert reminders.fire_due() == 0  # no se repite hasta mañana


def test_herramienta_crea_repetido():
    from tools.reminders import crear_recordatorio, ver_recordatorios

    texto = crear_recordatorio("cada lunes a las 9", "revisar pendientes")
    assert "cada lunes a las 9 de la mañana (próximo:" in texto
    assert reminders.pending()[0].repetir == "semanal"
    assert "cada lunes" in ver_recordatorios()["recordatorios"][0]


def test_formato_antiguo_sin_repetir_se_sigue_leyendo():
    import json

    ruta = reminders._ruta()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps({"recordatorios": [
        {"id": 1, "cuando": "2099-01-01T08:00", "texto": "Viejo", "creado": "2026-01-01T08:00", "avisado": False}]}),
        encoding="utf-8")
    assert reminders.pending()[0].repetir == ""


# ------------------------------------------------------------------- vigilancias
def test_vigilar_carpeta_avisa_de_archivos_nuevos(sandbox, avisos):
    (sandbox / "viejo.pdf").write_text("x")
    v = watchers.add_folder_watch(str(sandbox), "*.pdf")
    assert v.conocidos == ["viejo.pdf"]
    assert watchers.add_folder_watch(str(sandbox), "*.pdf").id == v.id  # no se duplica
    (sandbox / "nuevo.pdf").write_text("y")
    (sandbox / "nota.txt").write_text("z")  # no encaja con el patrón
    watchers.tick()
    watchers.tick()
    assert avisos == [f"Archivo nuevo en {sandbox.name}: nuevo.pdf"]
    assert "nuevo.pdf" in watchers.all_watches()[0].ultima


def test_solo_carpetas_permitidas(sandbox):
    with pytest.raises(PermissionError):
        watchers.add_folder_watch("C:/Windows")


def test_comando_repetido_avisa_segun_la_regla(sandbox, avisos):
    v = watchers.add_command_watch("echo igual & exit /b 1", 5, str(sandbox), "si cambia")
    assert "cada 5 min" in v.descripcion()
    t0 = datetime.now() + timedelta(minutes=6)
    watchers.tick(t0)  # lanza
    assert esperar(lambda: not jobs.list_jobs()[-1].activa)
    watchers.tick(t0)  # avisa del resultado
    assert avisos == ["«echo igual & exit /b 1» terminó error 1: igual"]
    t1 = t0 + timedelta(minutes=6)
    watchers.tick(t1)
    assert esperar(lambda: not jobs.list_jobs()[-1].activa)
    watchers.tick(t1)
    assert len(avisos) == 1  # mismo resultado: «si cambia» no repite el aviso
    assert len(jobs.list_jobs()) == 2


def test_no_se_lanza_antes_de_tiempo_ni_encima(sandbox):
    watchers.add_command_watch("ping -n 30 127.0.0.1", 1, str(sandbox))
    watchers.tick()  # aún no toca
    assert jobs.list_jobs() == []
    despues = datetime.now() + timedelta(minutes=2)
    watchers.tick(despues)
    watchers.tick(despues + timedelta(minutes=2))  # la anterior sigue en curso: no lanza otra
    assert len(jobs.list_jobs()) == 1


def test_quitar_vigilancia_detiene_su_comando(sandbox):
    v = watchers.add_command_watch("ping -n 30 127.0.0.1", 1, str(sandbox))
    watchers.tick(datetime.now() + timedelta(minutes=2))
    tarea = jobs.list_jobs()[0]
    watchers.delete_watch(v.id)
    assert watchers.all_watches() == [] and not tarea.activa
    with pytest.raises(LookupError):
        watchers.delete_watch(v.id)


def test_aviso_invalido(sandbox):
    with pytest.raises(ValueError):
        watchers.add_command_watch("dir", 5, str(sandbox), "a veces")


# ----------------------------------------------------------------------- voz
@pytest.mark.parametrize(
    "frase, tipo, texto",
    [("¿Cómo van las tareas?", "tasks", ""), ("como va la tarea 3", "tasks", "3"), ("detén la tarea dos", "task_stop", "2"),
     ("para la tarea", "task_stop", ""), ("¿Qué vigilas?", "watches", ""), ("quita la vigilancia uno", "watch_remove", "1")],
)
def test_ordenes_de_voz(frase, tipo, texto):
    intento = parse_intent(frase)
    assert (intento.kind, intento.text) == (tipo, texto)


@pytest.mark.parametrize("frase", ["ejecuta git status en prpyecto IA", "ejecuta el comando npm install", "ejecuta python main.py"])
def test_comandos_por_voz_van_al_agente(frase):
    assert parse_intent(frase) is None  # el agente lo hace pidiendo permiso


def test_respuestas_habladas(sandbox):
    assert tasks_and_watches(VoiceIntent("tasks")) == "No hay tareas."
    assert tasks_and_watches(VoiceIntent("task_stop")) == "No hay tareas en curso."
    assert tasks_and_watches(VoiceIntent("watches")) == "No estoy vigilando nada."
    jobs.run_command("ping -n 30 127.0.0.1", str(sandbox), espera=1)
    assert "en curso" in tasks_and_watches(VoiceIntent("tasks"))
    assert tasks_and_watches(VoiceIntent("task_stop")) == f"Tarea {jobs.list_jobs()[-1].id}: detenida."
    assert tasks_and_watches(VoiceIntent("tasks", text="7")).startswith("No existe la tarea 7. Las que hay: [")
    watchers.add_folder_watch(str(sandbox))
    assert "archivos nuevos en" in tasks_and_watches(VoiceIntent("watches"))
    assert tasks_and_watches(VoiceIntent("watch_remove", text="1")) == "Quité la vigilancia 1."


# ------------------------------------------------- lo que salió en la prueba real
def test_tarea_por_defecto_es_la_ultima_en_curso(sandbox):
    with pytest.raises(LookupError, match="No hay tareas"):
        jobs.get_job()
    jobs.run_command("echo uno", str(sandbox), espera=20)
    larga = jobs.run_command("ping -n 30 127.0.0.1", str(sandbox), espera=1)["tarea"]
    jobs.run_command("echo tres", str(sandbox), espera=20)
    assert jobs.get_job().id == larga  # la que sigue en curso, aunque haya otras más nuevas
    assert jobs.stop_job().id == larga
    assert jobs.get_job().comando == "echo tres"  # sin ninguna en curso: la última
    with pytest.raises(LookupError, match=r"Las que hay: \[\d+\] echo uno"):
        jobs.get_job(99)


def test_en_segundo_plano_dice_que_no_ha_terminado(sandbox):
    res = jobs.run_command("ping -n 30 127.0.0.1", str(sandbox), espera=1)
    assert res["mensaje"].startswith("AÚN NO TERMINA") and f"id={res['tarea']}" in res["mensaje"]


def test_list_files_muestra_las_carpetas_y_entiende_nombres(sandbox, monkeypatch):
    from core import desktop
    from tools.filesystem import list_files, locate, read_file

    proyecto = sandbox / "Mi Proyecto"
    (proyecto / "src").mkdir(parents=True)
    (proyecto / "README.md").write_text("Hola desde el proyecto", encoding="utf-8")
    (sandbox / "node_modules").mkdir()
    assert list_files(str(sandbox))["carpetas"] == ["Mi Proyecto"]
    monkeypatch.setattr(desktop, "find_folder", lambda q: proyecto if q.lower() == "mi proyecto" else None)
    assert locate("mi proyecto/README.md") == str(proyecto / "README.md")
    assert "Hola desde el proyecto" in read_file("mi proyecto/README.md")
    assert list_files("mi proyecto")["carpetas"] == ["src"]
    assert locate("no existe/x.txt").endswith("x.txt")  # sin coincidencia: la ruta tal cual


def test_el_prompt_dice_donde_estan_las_carpetas(sandbox):
    from core.agent import folders_line

    linea = folders_line()
    assert f"zona = {sandbox}" in linea and "ejecutar_comando" in linea


def test_quitar_todas_las_vigilancias(sandbox):
    from tools.watchers import quitar_vigilancia

    assert quitar_vigilancia(0) == "No había vigilancias."
    watchers.add_folder_watch(str(sandbox))
    watchers.add_command_watch("ping -n 30 127.0.0.1", 1, str(sandbox))
    watchers.tick(datetime.now() + timedelta(minutes=2))
    tarea = jobs.list_jobs()[0]
    assert quitar_vigilancia(0).startswith("Quitadas 2 vigilancias")
    assert watchers.all_watches() == [] and not tarea.activa


@pytest.mark.parametrize("frase", ["Quita todas las vigilancias.", "borra todas mis vigilancias", "por favor elimina todas las vigilancias"])
def test_quitar_todas_no_depende_del_modelo(frase):
    from core.agent import WATCHES_CLEAR_RE

    assert WATCHES_CLEAR_RE.match(frase)
    intento = parse_intent(frase)
    assert (intento.kind, intento.text) == ("watch_remove", "todas")


def test_quitar_todas_por_voz(sandbox):
    watchers.add_folder_watch(str(sandbox))
    assert tasks_and_watches(VoiceIntent("watch_remove", text="todas")) == "Quité la vigilancia."
    assert tasks_and_watches(VoiceIntent("watch_remove", text="todas")) == "No había vigilancias."


# ------------------------------------------------- lo que salió en las pruebas de rendimiento
@pytest.mark.parametrize("frase, tipo, texto", [("Detenla tareas 2.", "task_stop", "2"), ("que vigilancias", "watches", "")])
def test_variantes_que_oye_whisper(frase, tipo, texto):
    intento = parse_intent(frase)
    assert (intento.kind, intento.text) == (tipo, texto)


def test_jpe_cuenta_como_el_nombre():
    from core.voice import find_wake_word

    assert find_wake_word("JPE, abre Chrome") == (True, "abre Chrome")
    assert find_wake_word("la imagen jpeg") == (False, "")


def test_orden_sin_el_nombre_mal_escrito():
    from core.voice import VoiceAssistant

    class STT:
        def __init__(self, texto):
            self.texto = texto

        def transcribe(self, audio):
            return self.texto

    # La etapa grande escribe «Jotap,» (no se reconoce) y junta «HolaMundo»: una palabra menos.
    stub = type("S", (), {"wake_stt": STT(""), "stt": STT("Jotap, abre Visual Studio Code y escribe HolaMundo.")})()
    orden = VoiceAssistant._command_text(stub, None, "JotaPe, abre Visual Studio Code y escribe hola mundo")
    assert orden == "abre Visual Studio Code y escribe HolaMundo."


def test_file_reader_corrige_rutas_mal_adivinadas(sandbox, monkeypatch):
    from core import desktop
    from tools.filesystem import locate

    proyecto = sandbox / "Proyectos_IA" / "mi app"
    proyecto.mkdir(parents=True)
    (proyecto / "README.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(desktop, "find_folder", lambda q: proyecto if q == "mi app" else None)
    adivinada = str(sandbox / "mi app" / "README.md")  # el modelo se saltó Proyectos_IA
    assert locate(adivinada) == str(proyecto / "README.md")
