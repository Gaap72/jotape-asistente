"""
Punto de entrada de JotaPe (main.py): prepara el entorno y elige el modo.

    python main.py                 consola (cli/)
    python main.py --voz           consola en manos libres
    python main.py --app           app de escritorio: su propia ventana (core/app.py)
    python main.py --web           interfaz web en el navegador (web/)
    python main.py --fondo         segundo plano con icono (igual que JotaPe.pyw, con consola)
    python main.py --diagnostico   revisa que todo esté listo en este equipo
"""

import argparse
import logging
import os
import sys

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJECT_DIR)
# Las rutas relativas («la carpeta tools») se resuelven siempre desde el proyecto, igual que
# con JotaPe.pyw, lo lances desde donde lo lances.
os.chdir(PROJECT_DIR)

# Si la salida va a un archivo o a otro programa, Windows usa cp1252 y el primer emoji
# hace caer el programa: se fuerza UTF-8 (lo que no se pueda mostrar se sustituye).
for _flujo in (sys.stdout, sys.stderr):
    if _flujo is not None and hasattr(_flujo, "reconfigure"):
        try:
            _flujo.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

from config.settings import settings  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="JotaPe: asistente de IA local con voz, memoria y escritorio.")
    parser.add_argument("--voz", action="store_true",
                        help=f"Consola en manos libres: se activa diciendo «{settings.voice_wake_word}».")
    parser.add_argument("--app", action="store_true", help="App de escritorio: JotaPe en su propia ventana (sin navegador).")
    parser.add_argument("--respaldo", action="store_true", help="Hace ahora una copia de seguridad de tus datos (se hace sola a diario).")
    parser.add_argument("--restaurar", metavar="ZIP", help="Vuelve a un respaldo (antes guarda el estado actual).")
    parser.add_argument("--crear-accesos", action="store_true", help="Crea los accesos «JotaPe» en el escritorio y el menú Inicio.")
    parser.add_argument("--web", action="store_true", help="Interfaz web local en el navegador (http://127.0.0.1:8765).")
    parser.add_argument("--no-abrir", action="store_true", help="Con --web: no abrir el navegador automáticamente.")
    parser.add_argument("--fondo", action="store_true",
                        help="Segundo plano: icono junto al reloj, siempre escuchando (como JotaPe.pyw pero con consola).")
    parser.add_argument("--diagnostico", action="store_true", help="Revisa que todo esté listo en este equipo y dice cómo arreglarlo.")
    # La ventana Tkinter se retiró (la interfaz web hace lo mismo y más): --gui abre la web.
    parser.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    if args.gui:
        print("ℹ️  La ventana Tkinter se retiró: se abre la interfaz web, que hace lo mismo y más.")
        args.web = True

    from core.logging_setup import setup_logging

    ruta_log = setup_logging()
    modo = ("app" if args.app else "diagnóstico" if args.diagnostico else "segundo plano" if args.fondo else "web" if args.web
            else "consola (voz)" if args.voz else "consola")
    logging.getLogger(__name__).info("=== Inicio (%s) ===", modo)
    print(f"📝 Log: {ruta_log}")

    if args.diagnostico:
        from core.diagnostics import print_report

        sys.exit(0 if print_report() else 1)
    if args.fondo:
        from core.background import run_background

        print(f"🎧 JotaPe en segundo plano: di «{settings.voice_wake_word}» o «JP». Icono junto al reloj para pausar o salir.")
        sys.exit(run_background())
    if args.respaldo or args.restaurar:
        from core import backup

        if args.restaurar:
            if input(f"¿Volver al respaldo {args.restaurar}? Lo actual se guarda antes como respaldo. (s/n) > ").strip().lower() not in ("s", "si", "sí"):
                print("Cancelado.")
                return
            print(f"✅ Restaurados {len(backup.restore(args.restaurar))} archivos.")
        else:
            ruta = backup.make_backup()
            print(f"✅ Respaldo: {ruta}" if ruta else "No hay datos que respaldar todavía.")
        return
    if args.crear_accesos:
        from core.app import create_shortcuts

        for ruta in create_shortcuts():
            print(f"✅ Acceso creado: {ruta}")
        return
    if args.app:
        from core.app import run_app

        sys.exit(run_app())
    if args.web:
        from web.server import run_web

        run_web(open_browser=not args.no_abrir)
        return

    from cli.console import run_console

    run_console(iniciar_escuchando=args.voz)


if __name__ == "__main__":
    main()
