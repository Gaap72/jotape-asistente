"""Bucle de la consola: lee lo que escribes, ejecuta comandos o se lo pasa al agente."""

import asyncio

from cli.commands import EXIT_WORDS, Session, find_command
from cli.output import ejecutar_turno, imprimir_estado, preguntar_consola


def run_console(iniciar_escuchando: bool = False) -> None:
    from core.agent import Agent
    from core.reminders import start_scheduler

    agente = Agent(ask_user=preguntar_consola)
    start_scheduler()  # recordatorios: avisa aunque estés en la consola
    imprimir_estado(agente)
    # Un único event loop para toda la sesión (el cliente async queda ligado a él).
    sesion = Session(agente=agente, loop=asyncio.new_event_loop())

    try:
        if iniciar_escuchando and sesion.obtener_voz():
            from cli.voice import modo_escucha

            modo_escucha(agente, sesion.loop, sesion.voz)
        while True:
            try:
                entrada = input("👤 Usuario > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n👋 Cerrando sesión del agente.")
                break
            if not entrada:
                continue
            if entrada.lower() in EXIT_WORDS:
                print("👋 ¡Hasta luego!")
                break
            comando = find_command(entrada)
            if comando is not None:
                cmd, argumento = comando
                cmd.accion(sesion, argumento)
                continue
            try:
                sesion.loop.run_until_complete(ejecutar_turno(agente, entrada))
            except KeyboardInterrupt:
                agente.cancel()
                print("\n⚠️  Turno cancelado.\n")
    finally:
        sesion.loop.run_until_complete(agente.client.close())
        sesion.loop.run_until_complete(sesion.loop.shutdown_asyncgens())
        sesion.loop.close()
