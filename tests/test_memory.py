import asyncio
import json
import threading

from core.memory import PROMPT_MAX_CHARS, MemoryStore, get_memory
from core.tool_executor import ToolExecutor


def test_guardar_y_persistir(memoria_temporal):
    entrada, nueva = get_memory().add("Usa Windows 11", "dato")
    assert nueva and entrada.id == 1
    datos = json.loads(memoria_temporal.read_text(encoding="utf-8"))
    assert datos["entradas"][0]["texto"] == "Usa Windows 11"
    # Otra instancia (otra sesión) lee lo mismo.
    assert [e.texto for e in MemoryStore(memoria_temporal).all()] == ["Usa Windows 11"]


def test_duplicados_se_actualizan():
    mem = get_memory()
    mem.add("Le gusta Python")
    entrada, nueva = mem.add("le gusta python.", "preferencia")
    assert not nueva and entrada.categoria == "preferencia"
    entrada, nueva = mem.add("Le gusta Python y C#")
    assert not nueva and entrada.texto == "Le gusta Python y C#"
    assert len(mem.all()) == 1


def test_categoria_desconocida_y_texto_largo():
    entrada, _ = get_memory().add("x" * 1000, "inventada")
    assert entrada.categoria == "otro" and len(entrada.texto) == 300


def test_buscar_y_olvidar():
    mem = get_memory()
    mem.add("Proyecto calificaciones en Next.js", "proyecto")
    mem.add("Sus proyectos están en Programacion", "ruta")
    assert [e.id for e in mem.search("proyectos programacion")] == [2]
    assert len(mem.search("")) == 2
    assert mem.remove(1).texto.startswith("Proyecto calificaciones")
    assert mem.remove(99) is None
    assert [e.id for e in mem.all()] == [2]


def test_ids_no_se_reutilizan_tras_borrar():
    mem = get_memory()
    mem.add("uno")
    mem.add("dos")
    mem.remove(2)
    assert mem.add("tres")[0].id == 2  # siguiente al máximo existente
    mem.remove(1)
    assert mem.add("cuatro")[0].id == 3


def test_archivo_danado_se_aparta(memoria_temporal):
    memoria_temporal.write_text("{no es json", encoding="utf-8")
    assert get_memory().all() == []
    assert list(memoria_temporal.parent.glob("memoria.danado-*.json"))


def test_bloque_del_prompt_limitado():
    mem = get_memory()
    assert mem.prompt_block() == ""
    for i in range(40):
        mem.add(f"recuerdo número {i} " + "relleno " * 10)
    bloque = mem.prompt_block()
    assert bloque.startswith("## LO QUE RECUERDAS DEL USUARIO")
    entradas = [l for l in bloque.splitlines() if l.startswith("- [")]
    assert sum(len(l) for l in entradas) <= PROMPT_MAX_CHARS
    assert "usa buscar_memoria" in bloque


def test_escrituras_concurrentes():
    mem = get_memory()
    hilos = [threading.Thread(target=mem.add, args=(f"dato distinto {i:02d}",)) for i in range(20)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert len(mem.all()) == 20


def test_herramientas_y_confirmacion_de_olvidar():
    ex = ToolExecutor()
    preguntas = []
    ex.ask_user = lambda tool, accion: preguntas.append(accion) or False
    run = lambda nombre, args: asyncio.run(ex.execute(nombre, args, "id"))

    assert "Guardado el recuerdo [1]" in run("recordar", {"texto": "Se llama Juan", "categoria": "dato"})["result"]
    assert "Ya lo sabías" in run("recordar", {"texto": "se llama juan", "categoria": "dato"})["result"]
    assert run("buscar_memoria", {"consulta": "juan"})["result"] == ["[1] (dato) Se llama Juan"]
    assert "rechazó" in run("olvidar", {"id": "1"})["error"]
    assert preguntas == ["Olvidar el recuerdo [1]: 'Se llama Juan'"]
    assert len(get_memory().all()) == 1
    assert "No existe" in run("olvidar", {"id": 7})["error"]
