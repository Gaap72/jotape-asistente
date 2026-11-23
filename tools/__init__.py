from .registry import ToolRegistry, tool
from .filesystem import (
    read_file,
    write_file,
    list_files,
    glob_files,
    grep_files,
    delete_file,
    copy_file,
    move_file,
)
from .web import (
    fetch_url,
    search_web,
    download_file,
)
from .github import (
    github_api,
    github_search,
    github_get_file,
    github_create_pr,
)
from .commands import detener_tarea, ejecutar_comando, relanzar_tarea, ver_salida_tarea, ver_tareas
from .desktop import (
    abrir_aplicacion,
    abrir_en_aplicacion,
    escribir_texto,
    leer_pantalla,
    listar_aplicaciones,
    listar_ventanas,
    pulsar_atajo,
    ventana,
)
from .notes import anotar, borrar_nota, ver_notas
from .reminders import borrar_recordatorio, crear_recordatorio, ver_recordatorios
from .routines import ejecutar_rutina, listar_rutinas
from .timers import cancelar_temporizadores, poner_temporizador, ver_temporizadores
from .watchers import quitar_vigilancia, repetir_comando, ver_vigilancias, vigilar_carpeta
from .projects import info_proyecto, ver_proyectos
from .maintenance import hacer_respaldo, ver_respaldos, ver_uso
from .learned import actualizar_indice, olvidar_aprendido, ver_lo_aprendido
from .git_helper import hacer_commit, ver_cambios_git
from .history import buscar_historial
from .memory import (
    recordar,
    olvidar,
    buscar_memoria,
)
from .multimedia import (
    transcribe_audio,
    generate_image,
    analyze_image,
    reproducir_youtube,
)

__all__ = [
    "ToolRegistry",
    "tool",
    "read_file",
    "write_file",
    "list_files",
    "glob_files",
    "grep_files",
    "delete_file",
    "copy_file",
    "move_file",
    "fetch_url",
    "search_web",
    "download_file",
    "github_api",
    "github_search",
    "github_get_file",
    "github_create_pr",
    "transcribe_audio",
    "generate_image",
    "analyze_image",
    "reproducir_youtube",
]