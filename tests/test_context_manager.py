from core.context_manager import ContextManager


def llenar(cm, turnos):
    for i in range(turnos):
        cm.add_user_message(f"pregunta {i} " + "x " * 40)
        cm.add_assistant_message("", [{"id": f"c{i}", "type": "function", "function": {"name": "f", "arguments": "{}"}}])
        cm.add_tool_result(f"c{i}", "resultado " * 30)
        cm.add_assistant_message(f"respuesta {i}")


def test_truncado_por_turnos_completos():
    cm = ContextManager(max_tokens=1200, auto_summarize_threshold=0.85)
    llenar(cm, 30)
    historial = cm.get_history()

    assert historial[0]["role"] == "user"
    ids = {tc["id"] for m in historial if m.get("tool_calls") for tc in m["tool_calls"]}
    assert all(m["tool_call_id"] in ids for m in historial if m["role"] == "tool")
    assert cm.get_token_usage()["used"] <= 1200
    # Sin prompt de sistema, el resumen es el primer mensaje.
    assert cm.get_messages()[0]["content"].startswith("Resumen de la conversación anterior")


def test_nunca_resume_el_turno_en_curso():
    cm = ContextManager(max_tokens=1100)
    cm.add_user_message("único turno " + "palabra " * 2000)
    assert len(cm.get_history()) == 1


def test_tokens_extra_cuentan_y_provocan_resumen():
    cm = ContextManager(max_tokens=2000)
    llenar(cm, 5)
    antes = len(cm.get_history())
    cm.set_extra_tokens(1500)
    assert len(cm.get_history()) < antes
    assert cm.get_token_usage()["used"] <= 2000


def test_resultados_largos_se_recortan():
    cm = ContextManager()
    cm.add_tool_result("c1", "a" * 5000)
    assert "[truncado 3000 caracteres]" in cm.get_history()[0]["content"]


def test_exportar_e_importar():
    cm = ContextManager(max_tokens=1200)
    cm.set_system_prompt("sistema")
    llenar(cm, 30)
    copia = ContextManager.import_from(cm.export(), max_tokens=1200)
    assert copia.get_messages() == cm.get_messages()


def test_clear_borra_historial_y_resumen():
    cm = ContextManager(max_tokens=1200)
    cm.set_system_prompt("sistema")
    llenar(cm, 30)
    cm.clear()
    assert cm.get_messages() == [{"role": "system", "content": "sistema"}]
