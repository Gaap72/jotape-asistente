"""
Órdenes de voz que se resuelven sin el modelo (core/dictation.py).

Son rápidas y deterministas, y no dependen de que llama3.1 elija bien la herramienta:
- «abre Antigravity y escribe lo siguiente …» -> abre la app y empieza a dictar.
- «escribe / dicta / modo dictado …»          -> dicta en la ventana activa.
- «abre Chrome»                               -> abre la app directamente.
- «deja de escuchar»                          -> sale del modo manos libres.

Durante el dictado, todo lo que dices se escribe en la ventana activa, salvo:
- «nueva línea» / «punto y aparte»    -> salto de línea.
- «borra eso» / «borra lo último»     -> borra el último fragmento escrito.
- «fin del dictado» / «deja de escribir» / «JotaPe, termina» -> termina.
"""

import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from core import desktop
from core.voice import find_wake_word, normalize

logger = logging.getLogger(__name__)

_OPEN = r"(?:abre|abrir|abreme|ábreme|inicia|lanza|ejecuta|pon)"
_WRITE = r"(?:escribe|escribir|escribas|dicta|dictar|teclea)"  # «anota/apunta» son notas
_FILLER = r"^\s*(?:lo siguiente|esto|lo que te diga|lo que te dicte|que|:|,|\.)*\s*"

# Tras «y», Whisper a veces oye «describe» en vez de «escribe» (medido con voz sintética).
OPEN_AND_WRITE_RE = re.compile(rf"^\s*(?:por favor\s+)?{_OPEN}\s+(?:el |la |los |las )?(?P<app>.+?)(?:\s*,\s*(?:y\s+)?|\s+y\s+)(?:{_WRITE}|describe)\b(?P<resto>.*)$", re.IGNORECASE | re.DOTALL)
WINDOW_VERBS = {"cambia": "enfocar", "ve": "enfocar", "pasa": "enfocar", "enfoca": "enfocar", "muestrame": "enfocar",
                "minimiza": "minimizar", "maximiza": "maximizar", "restaura": "restaurar", "cierra": "cerrar"}
WINDOW_RE = re.compile(
    r"^\s*(?:por favor\s+)?(?P<verbo>cambia a|ve a|pasa a|enfoca|mu[eé]strame|minimiza|maximiza|restaura|cierra)\s*(?P<w>[^?!]*?)[\s.!]*$",
    re.IGNORECASE,
)
REMINDERS_LIST_RE = re.compile(r"^(?:que|cuales|mis) recordatorios(?: tengo| hay)?$|^(?:dime|lee) (?:mis|los) recordatorios$")
NOTES_OPEN_RE = re.compile(r"^(?:abre|abrir|muestrame|ensename) (?:mis|las) notas$")
NOTES_READ_RE = re.compile(r"^(?:lee|leeme|dime|repasa) (?:mis|las) (?:ultimas )?notas$|^que notas tengo$|^mis notas$")
NOTES_TO_READ: int = 5
# Tareas en segundo plano (core/jobs) y vigilancias (core/watchers).
_N = r"(?: (?:numero )?(?P<n>\d+|una|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez))?"
TASKS_RE = re.compile(r"^(?:como (?:van|va) (?:las |la |mis )?tareas?|que tareas (?:hay|tengo|estan corriendo)"
                      r"|estado de (?:las |la )?tareas?|(?:mis|las) tareas)" + _N + "$")
TASK_STOP_RE = re.compile(r"^(?:deten|detener|para|cancela|termina|mata) (?:la )?tarea" + _N + "$"
                          r"|^(?:detenla|paral[ao]|cancelal[ao]|terminal[ao]) tareas?" + _N.replace("<n>", "<n2>") + "$")
WATCHES_RE = re.compile(r"^(?:que (?:estas vigilando|vigilas|vigilancias(?: hay| tengo)?)|(?:mis|las) vigilancias)$")
WATCH_REMOVE_RE = re.compile(r"^(?:por favor )?(?:quita|borra|elimina|cancela|deten|desactiva) (?:la vigilancia" + _N +
                             r"|(?P<todas>todas) (?:las |mis )?vigilancias)$")
# Música: «pon una playlist de Milo J», «requiero que pongas música del cantante X», «ponme la canción Y».
_MUSIC_VERB = (r"(?:pon|ponme|pongas|poner|ponga|reproduce|reproduceme|reproduzcas|reproducir|toca|tocame|quiero escuchar"
               r"|quisiera escuchar|escuchar|play)")
_MUSIC_OBJECT = (r"(?P<obj>playlist|lista de reproduccion|lista|musica|canciones|cancion|rolas?|mix|album|disco|temas?|video"
                 r"|videos|exitos)")
MUSIC_RE = re.compile(
    r"\b" + _MUSIC_VERB + r"\s+(?:(?:una|un|la|el|las|los|algo de|algo|unas|unos)\s+)?" + _MUSIC_OBJECT +
    r"\b(?:\s+(?:de la|del|de|por)\b)?\s*(?P<resto>.*)$"
)
MUSIC_ARTIST_RE = re.compile(r"\b(?:quiero|quisiera) escuchar (?:a\s+)?(?P<resto>.+)$")
_MUSIC_NOT = re.compile(r"\b(?:volumen|mas (?:alta|alto|baja|bajo|fuerte)|bajale|subele|pausa|para la|detén|deten|silencio)\b")
_MUSIC_PREFIX = re.compile(r"^(?:(?:el|la|los|las)\s+)?(?:cantante|artista|grupo|banda|rapero|rapera|cantautor|dj)\s+(?:de\s+)?", re.I)
_MUSIC_TAIL = re.compile(r"\s+(?:en|por)\s+(?:youtube|el navegador|internet|spotify)\b.*$|\s+(?:por favor|porfa|jotape|jp)$", re.I)


def music_request(orden: str) -> Optional[dict]:
    """{'termino', 'playlist'} si es una petición de música; None si no («pon la música más baja» no lo es)."""
    plano = normalize(orden)
    if _MUSIC_NOT.search(plano):
        return None
    m = MUSIC_RE.search(plano)
    objeto = m.group("obj") if m else ""
    if not m:
        m = MUSIC_ARTIST_RE.search(plano)
        if not m:
            return None
    # El término con sus mayúsculas originales: se busca la misma cola de palabras en el texto original.
    resto_plano = m.group("resto").strip()
    palabras = orden.strip(" .!?¿¡").split()
    n = len(resto_plano.split())
    termino = " ".join(palabras[-n:]) if n else ""
    termino = _MUSIC_TAIL.sub("", _MUSIC_PREFIX.sub("", termino)).strip(" ,.:;«»\"'")
    if not termino or len(termino.split()) > 10:
        return None
    # Un solo video si se pide «la canción X» o «un video»; si no (playlist, música, mix, «quiero escuchar a X»), varias.
    return {"termino": termino, "playlist": objeto not in ("cancion", "video", "tema")}


COMMAND_LIKE_RE = re.compile(r"^(?:el |un )?(?:comando|git|npm|npx|node|dotnet|python|py|pip|pytest|yarn|pnpm|docker"
                             r"|winget|cargo|mvn|gradle|flutter|ping|ipconfig|dir|cd|rd|rmdir|del|mkdir|copy|move|xcopy"
                             r"|robocopy|powershell|cmd|php|composer|rojo|go|java|tasklist|taskkill|shutdown)\b")
_NUMEROS = {"una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
            "nueve": 9, "diez": 10}


def _numero(m: "re.Match[str]") -> str:
    n = m.group("n") or (m.groupdict().get("n2") or "")
    return str(_NUMEROS.get(n, n))
# Frase completa: «¿qué hora es en Japón?» no es la hora local y va al agente.
_SUFIJO = r"(?: ahora| ahorita| por favor| jotape| jp)*$"
TIME_RE = re.compile(r"^(?:oye )?(?:que hora es|que horas son|dime la hora|me dices la hora|la hora)" + _SUFIJO)
DATE_RE = re.compile(r"^(?:oye )?(?:que dia es( hoy)?|que fecha es( hoy)?|a cuantos estamos( hoy)?|dime la fecha|que dia de la semana es( hoy)?)" + _SUFIJO)
TIMER_RE = re.compile(r"\b(?:temporizador|avisame en|cuenta|alarma en|recuerdame en|cronometra)\b")
TIMER_CANCEL_RE = re.compile(r"\b(?:cancela|quita|borra|para|deten)\b.*\btemporizador")
TIMER_LIST_RE = re.compile(r"\b(?:cuanto falta|cuanto queda|que temporizadores)\b")
THIS_WINDOW = frozenset({"", "esta", "esto", "ventana", "la ventana", "esta ventana", "la ventana actual", "todo"})
OPEN_IN_RE = re.compile(
    r"^\s*(?:por favor\s+)?(?:abre|abrir|abreme|ábreme)\s+(?:la carpeta |el proyecto |la |el )?(?P<objetivo>.+?)\s+(?:en|con)\s+(?:el |la )?(?P<app>[^,.?!]+?)[\s.!]*$",
    re.IGNORECASE,
)
FOLDER_RE = re.compile(r"^(?:la |el )?(?:carpeta|directorio)\s+(?:de\s+)?(?P<carpeta>.+)$", re.IGNORECASE)
WRITE_RE = re.compile(rf"^\s*(?:por favor\s+)?(?:{_WRITE}|modo dictado|empieza a escribir|ponte a escribir)\b(?P<resto>.*)$", re.IGNORECASE | re.DOTALL)
OPEN_RE = re.compile(rf"^\s*(?:por favor\s+)?{_OPEN}\s+(?:el |la |los |las |la aplicaci[oó]n |el programa )?(?P<app>[^,.?!]+?)[\s.!]*$", re.IGNORECASE)

STOP_LISTENING = frozenset({"deja de escuchar", "para de escuchar", "desactivate", "apagate", "adios"})
END_DICTATION = frozenset({
    "fin del dictado", "fin de dictado", "termina el dictado", "terminar dictado", "deja de escribir",
    "para de escribir", "ya termine", "termina", "terminar", "listo eso es todo", "eso es todo",
})
NEW_LINE_PHRASES = ("punto y aparte", "nueva linea", "nueva línea", "salto de linea", "salto de línea")
DELETE_LAST = frozenset({"borra eso", "borra lo ultimo", "borralo", "deshaz eso", "elimina eso"})
DICTATION_IDLE_SECONDS: float = 90.0  # sin hablar este tiempo, el dictado termina solo
WINDOW_WAIT_SECONDS: float = 12.0


@dataclass
class VoiceIntent:
    kind: str  # dictate | open | open_folder | voice | window | keys | stop_listening
    app: str = ""
    text: str = ""


def _limpiar_relleno(texto: str) -> str:
    return re.sub(_FILLER, "", texto, flags=re.IGNORECASE).strip()


# «escribe un correo diciendo que…» pide REDACTAR, no dictar: eso lo hace el agente.
COMPOSE_RE = re.compile(r"\b(diciendo|sobre|acerca de|que diga|que explique|redacta|resume|resumen|traduce|en ingl[eé]s)\b", re.IGNORECASE)


VOICE_CHANGES = (
    (re.compile(r"\bhabla (mas )?(rapido|deprisa)|\bmas rapido\b|acelera"), "faster"),
    (re.compile(r"\bhabla (mas )?(despacio|lento)|\bmas (despacio|lento)\b"), "slower"),
    (re.compile(r"\bhabla normal|velocidad normal|voz normal"), "normal"),
    (re.compile(r"\bhabla mas (alto|fuerte)|sube (tu|el) volumen de (tu )?voz"), "louder"),
    (re.compile(r"\bhabla mas bajo|baja (tu|el) volumen de (tu )?voz"), "quieter"),
    (re.compile(r"\bcambia (de|tu) voz|otra voz\b"), "next_voice"),
)


def parse_intent(orden: str) -> Optional[VoiceIntent]:
    """Reconoce las órdenes de voz que no necesitan al modelo. None = se la pasa al agente."""
    plano = normalize(orden)
    if plano in STOP_LISTENING:
        return VoiceIntent("stop_listening")
    if len(plano.split()) <= 6:
        for patron, cambio in VOICE_CHANGES:
            if patron.search(plano):
                return VoiceIntent("voice", text=cambio)
    from core.agent import REMINDER_RE

    if REMINDER_RE.match(orden.strip()):
        return VoiceIntent("reminder", text=orden.strip())
    if REMINDERS_LIST_RE.search(plano):
        return VoiceIntent("reminders_list")
    # Notas antes que el dictado: «anota: …» es una nota, no escribir en la ventana.
    from core.agent import NOTE_RE

    nota = NOTE_RE.match(orden.strip())
    if nota and len(nota.group("nota").split()) >= 2:
        return VoiceIntent("note", text=nota.group("nota").strip())
    if NOTES_OPEN_RE.search(plano):
        return VoiceIntent("notes_open")
    if NOTES_READ_RE.search(plano):
        return VoiceIntent("notes_read")
    # Música antes que «abrir»: «pon una playlist de Milo J» no es abrir una app llamada así.
    musica = music_request(orden)
    if musica:
        return VoiceIntent("music", text=musica["termino"], app="playlist" if musica["playlist"] else "")
    m = OPEN_AND_WRITE_RE.match(orden)
    if m:
        if COMPOSE_RE.search(m.group("resto")):
            return None
        return VoiceIntent("dictate", app=m.group("app").strip(" ,."), text=_limpiar_relleno(m.group("resto")))
    m = WRITE_RE.match(orden)
    if m:
        if COMPOSE_RE.search(m.group("resto")):
            return None
        return VoiceIntent("dictate", text=_limpiar_relleno(m.group("resto")))
    if len(plano.split()) <= 8:
        for patron, tipo in ((TASKS_RE, "tasks"), (TASK_STOP_RE, "task_stop"), (WATCHES_RE, "watches"),
                             (WATCH_REMOVE_RE, "watch_remove")):
            if (m := patron.search(plano)):
                if "todas" in patron.groupindex and m.group("todas"):
                    return VoiceIntent(tipo, text="todas")
                return VoiceIntent(tipo, text=_numero(m) if "n" in patron.groupindex else "")
        if TIME_RE.search(plano):
            return VoiceIntent("time")
        if DATE_RE.search(plano):
            return VoiceIntent("date")
        if TIMER_CANCEL_RE.search(plano):
            return VoiceIntent("timer_cancel")
        if TIMER_LIST_RE.search(plano):
            return VoiceIntent("timer_list")
    if TIMER_RE.search(plano):
        from core.timers import parse_duration

        segundos = parse_duration(orden)
        if segundos:
            motivo = re.split(r"\b(?:para|que)\b", orden, maxsplit=1)
            return VoiceIntent("timer", text=str(segundos), app=motivo[1].strip(" .,") if len(motivo) > 1 else "")
    from core.routines import find_routine

    try:
        rutina = find_routine(orden)
    except (OSError, ValueError) as exc:  # rutinas.json mal escrito: no rompe el resto
        logger.warning("No se pudieron leer las rutinas: %s", exc)
        rutina = None
    if rutina is not None:
        return VoiceIntent("routine", app=rutina.nombre)
    # Atajos antes que ventanas: «cierra la pestaña» y «muéstrame el escritorio» son teclas.
    atajo = desktop.resolve_shortcut(orden, strict=True)
    if atajo:
        return VoiceIntent("keys", text=atajo)
    m = WINDOW_RE.match(orden)
    if m and len(m.group("w").split()) <= 4:
        accion = WINDOW_VERBS[normalize(m.group("verbo")).split()[0]]
        ventana = re.sub(r"^(la ventana( de)?|el|la)\s+", "", m.group("w").strip(" .,"), flags=re.IGNORECASE)
        if normalize(ventana) in THIS_WINDOW:
            ventana = ""
        return VoiceIntent("window", app=ventana, text=accion)
    m = OPEN_IN_RE.match(orden)
    if m:
        # «abre prpyecto IA en Antigravity»: solo si la carpeta y la app existen de verdad
        # (así «abre Chrome en otra pestaña» no se confunde).
        objetivo, app = m.group("objetivo").strip(" .,"), m.group("app").strip(" .,")
        if desktop.find_folder(objetivo) is not None and desktop.find_apps(app):
            return VoiceIntent("open_in", app=app, text=objetivo)
    m = OPEN_RE.match(orden)
    # «ejecuta git status / npm run dev / el comando …» es un comando: lo hace el agente (pide permiso).
    if m and COMMAND_LIKE_RE.match(normalize(m.group("app"))):
        return None
    # «inicia mi juego», «lanza la tienda»: arrancar un proyecto, no abrir una app (lo hace el agente, con permiso).
    if m:
        from core.projects import project_action

        if project_action(orden) is not None:
            return None
    # Solo nombres cortos: «abre la carpeta de descargas y dime…» es tarea del agente.
    if m and len(m.group("app").split()) <= 5 and " y " not in f" {m.group('app')} ":
        objetivo = m.group("app").strip()
        carpeta = FOLDER_RE.match(objetivo)
        if carpeta:
            return VoiceIntent("open_folder", app=carpeta.group("carpeta").strip())
        return VoiceIntent("open", app=objetivo)
    return None


def dictation_step(frase: str) -> tuple[str, str]:
    """
    Interpreta una frase dictada. Devuelve (acción, texto):
    ('end', '') · ('delete', '') · ('type', texto con saltos de línea ya puestos).
    """
    plano = normalize(frase)
    encontrado, resto = find_wake_word(frase)
    if encontrado:  # «JotaPe, termina»
        plano = normalize(resto)
    if plano in END_DICTATION:
        return "end", ""
    if plano in DELETE_LAST:
        return "delete", ""
    texto = frase.strip()
    for frase_salto in NEW_LINE_PHRASES:
        texto = re.sub(rf"[\s,.]*\b{frase_salto}\b[\s,.]*", "\n", texto, flags=re.IGNORECASE)
    return "type", texto


@dataclass
class Typist:
    """Lo que el dictado necesita del escritorio (se sustituye en los tests)."""
    type_text: Callable[[str], None] = desktop.type_text
    delete_chars: Callable[[int], None] = desktop.delete_chars


def run_dictation(
    voz,
    stop: threading.Event,
    texto_inicial: str = "",
    typist: Optional[Typist] = None,
    log: Callable[[str], None] = lambda s: None,
) -> int:
    """Dicta hasta oír el final. Devuelve cuántos caracteres escribió."""
    typist = typist or Typist()
    escritos: List[str] = []

    def escribir(texto: str) -> None:
        if not texto:
            return
        # Separador entre fragmentos, salvo tras salto de línea o al empezar.
        if escritos and not escritos[-1].endswith(("\n", " ")) and not texto.startswith("\n"):
            texto = " " + texto
        typist.type_text(texto)
        escritos.append(texto)
        log(f"⌨️  {texto.strip()}")

    if texto_inicial:
        accion, texto = dictation_step(texto_inicial)
        if accion == "type":
            escribir(texto)
    voz.say("Te escucho, dicta. Di fin del dictado para terminar.", interruptible=False)
    while not stop.is_set():
        frase = voz.hear(start_timeout=DICTATION_IDLE_SECONDS, stop=stop)
        if not frase:
            log("⌛ Dictado terminado por silencio.")
            break
        accion, texto = dictation_step(frase)
        if accion == "end":
            break
        if accion == "delete":
            if escritos:
                ultimo = escritos.pop()
                typist.delete_chars(len(ultimo))
                log(f"⌫ Borrado: {ultimo.strip()}")
            continue
        escribir(texto)
    total = sum(len(e) for e in escritos)
    voz.say("Listo, terminé el dictado.", interruptible=False)
    logger.info("Dictado: %d fragmentos, %d caracteres", len(escritos), total)
    return total


def tasks_and_watches(intento: VoiceIntent) -> str:
    """Respuesta hablada para «¿cómo van las tareas?», «detén la tarea 2», «¿qué vigilas?», «quita la vigilancia 1»."""
    from core import jobs, watchers

    try:
        if intento.kind == "watches":
            todas = watchers.all_watches()
            if not todas:
                return "No estoy vigilando nada."
            return " ".join(f"{v.id}: {v.descripcion()}." for v in todas[:5])
        if intento.kind == "watch_remove":
            if intento.text == "todas":
                n = len(watchers.delete_all())
                return "No había vigilancias." if not n else f"Quité {'la vigilancia' if n == 1 else f'las {n} vigilancias'}."
            if not intento.text:
                return "¿Qué número de vigilancia quito? Dime, por ejemplo: quita la vigilancia 1."
            return f"Quité la vigilancia {watchers.delete_watch(int(intento.text)).id}."
        tareas = jobs.list_jobs()
        if intento.text:
            elegida = jobs.get_job(int(intento.text))
        else:
            activas = [t for t in tareas if t.activa]
            if intento.kind == "task_stop":
                if len(activas) != 1:
                    return ("No hay tareas en curso." if not activas else
                            f"Hay {len(activas)} tareas en curso; dime cuál: " +
                            ", ".join(f"la {t.id}, {t.comando[:30]}" for t in activas) + ".")
                elegida = activas[0]
            else:
                if not tareas:
                    return "No hay tareas."
                return " ".join(f"Tarea {t.id}, {t.comando[:40]}: {t.estado()}." for t in (activas or tareas[-3:]))
        if intento.kind == "task_stop":
            return f"Tarea {elegida.id}: {jobs.stop_job(elegida.id).estado()}."
        ultima = jobs.read_output(elegida, 200).splitlines()[-1:]
        return f"Tarea {elegida.id}, {elegida.comando[:40]}: {elegida.estado()}." + (f" Última línea: {ultima[0]}" if ultima else "")
    except LookupError as exc:
        return str(exc)


def _run_routine_by_voice(nombre: str, voz, stop: threading.Event, log: Callable[[str], None]) -> None:
    from core import routines

    rutina = next((r for r in routines.load_routines() if r.nombre == nombre), None)
    if rutina is None:
        return
    valores: Dict[str, str] = {}
    for campo in rutina.placeholders():
        voz.say(rutina.pide.get(campo, f"Dime el valor de {campo}."), interruptible=False)
        valores[campo] = voz.hear(start_timeout=10.0, stop=stop)
        if not valores[campo]:
            voz.say("No te oí; cancelo la rutina.", interruptible=False)
            return
    try:
        carpeta = routines.resolve_folder(rutina)
        comandos = routines.render_commands(rutina, valores)
    except (LookupError, FileNotFoundError, ValueError) as exc:
        log(f"❌ {exc}")
        voz.say(str(exc), interruptible=False)
        return
    log(f"🧩 Rutina «{rutina.nombre}» en {carpeta}:\n" + "\n".join(f"   $ {c}" for c in comandos))
    if not voz.confirm(f"Ejecutar la rutina {rutina.nombre} en la carpeta {carpeta.name}: {len(comandos)} comandos", stop=stop):
        log("✖ Rechazado (voz)")
        return
    resultados = routines.run_routine(rutina, carpeta, comandos)
    for r in resultados:
        log(f"   {'✅' if r.codigo == 0 else '❌'} {r.comando}" + (f"\n{r.salida}" if r.codigo != 0 and r.salida else ""))
    voz.say(routines.summarize(rutina, resultados, len(comandos)), interruptible=False)


def handle_intent(
    intento: VoiceIntent,
    voz,
    stop: threading.Event,
    log: Callable[[str], None] = print,
    typist: Optional[Typist] = None,
) -> None:
    """Ejecuta una orden de voz directa ('voice', 'open', 'open_folder' o 'dictate')."""
    if intento.kind == "voice":
        from core.voice_prefs import apply_change, describe

        prefs, frase = apply_change(intento.text)
        log(f"🔊 Voz: {describe(prefs)}")
        voz.say(frase, interruptible=False)
        return
    if intento.kind in ("reminder", "reminders_list"):
        from core import reminders

        if intento.kind == "reminders_list":
            pendientes = reminders.pending()
            frase = ("No tienes recordatorios." if not pendientes else
                     " ".join(f"{r.descripcion().capitalize()}: {r.texto}." for r in pendientes[:5]))
            log(f"⏰ {frase}")
            voz.say(frase)
            return
        texto = intento.text
        analisis = reminders.parse_reminder(texto)
        if analisis is None:
            voz.say("¿Cuándo te lo recuerdo?", interruptible=False)
            respuesta = voz.hear(start_timeout=8.0, stop=stop)
            texto = f"{texto} {respuesta}"
            # La fecha se busca en el texto unido: así sus posiciones sirven para recortarla de lo que hay que recordar.
            analisis = reminders.parse_reminder(texto) if respuesta else None
        cuando, repetir = analisis if analisis else (None, "")
        que = reminders.extract_what(texto, cuando) if cuando else ""
        if cuando is None or not que:
            frase = "No entendí cuándo o qué recordarte. Dímelo así: recuérdame mañana a las 8 entregar la tarea."
        else:
            try:
                r = reminders.add_reminder(cuando.momento, que, repetir)
                frase = f"Te lo recordaré {r.descripcion()}: {r.texto}."
            except ValueError as exc:
                frase = str(exc)
        log(f"⏰ {frase}")
        voz.say(frase, interruptible=False)
        return
    if intento.kind in ("note", "notes_read", "notes_open"):
        import os

        from core import notes

        if intento.kind == "note":
            nota = notes.add_note(intento.text)
            frase = f"Anotado: {nota.texto}."
        elif intento.kind == "notes_open":
            ruta = notes.notes_path()
            if not ruta.exists():
                notes.add_note("Aquí se guardan tus notas")
            os.startfile(str(ruta))  # type: ignore[attr-defined]
            frase = "Abriendo tus notas."
        else:
            ultimas = notes.search_notes(ultimas=NOTES_TO_READ)
            frase = ("No tienes notas." if not ultimas else
                     f"Tus últimas {len(ultimas)} notas: " + ". ".join(n.texto for n in ultimas) + ".")
        log(f"🗒️  {frase}")
        voz.say(frase, interruptible=intento.kind == "notes_read")
        return
    if intento.kind in ("time", "date", "timer", "timer_cancel", "timer_list"):
        from core import timers

        if intento.kind == "time":
            frase = timers.spoken_time()
        elif intento.kind == "date":
            frase = timers.spoken_date()
        elif intento.kind == "timer":
            info = timers.start_timer(int(intento.text), intento.app)
            frase = f"Listo, temporizador de {timers.describe_duration(info.segundos)}."
        elif intento.kind == "timer_cancel":
            n = timers.cancel_timers()
            frase = "Cancelé el temporizador." if n == 1 else f"Cancelé {n} temporizadores." if n else "No hay temporizadores."
        else:
            activos = timers.list_timers()
            frase = ("No hay temporizadores." if not activos else
                     " ".join(f"Faltan {timers.describe_duration(t.restante())}" + (f" para {t.motivo}." if t.motivo else ".")
                              for t in activos))
        log(f"🕒 {frase}")
        voz.say(frase, interruptible=False)
        return
    if intento.kind in ("tasks", "task_stop", "watches", "watch_remove"):
        frase = tasks_and_watches(intento)
        log(f"⚙️ {frase}")
        voz.say(frase, interruptible=intento.kind in ("tasks", "watches"))
        return
    if intento.kind == "music":
        from tools.multimedia import reproducir_youtube

        try:
            frase = reproducir_youtube(intento.text, playlist=intento.app == "playlist")
        except Exception as exc:
            frase = f"No pude poner la música: {exc}"
        log(f"🎵 {frase}")
        voz.say(frase.split(";")[0], interruptible=False)
        return
    if intento.kind == "routine":
        _run_routine_by_voice(intento.app, voz, stop, log)
        return
    if intento.kind == "keys":
        if intento.text in desktop.RISKY_KEYS and not voz.confirm(f"Pulsar {intento.text}", stop=stop):
            log("✖ Rechazado (voz)")
            return
        desktop.press_keys(intento.text)
        log(f"⌨️  {intento.text}")
        return
    if intento.kind == "window":
        destino = intento.app or "la ventana activa"
        if intento.text == "cerrar" and not voz.confirm(f"Cerrar {destino}; si hay cambios sin guardar podrían perderse", stop=stop):
            log("✖ Rechazado (voz)")
            return
        try:
            titulo = desktop.window_action(intento.text, intento.app)
        except LookupError as exc:
            log(f"❌ {exc}")
            voz.say(str(exc), interruptible=False)
            return
        log(f"🪟 {intento.text}: {titulo}")
        return
    if intento.kind == "open_in":
        try:
            nombre, ruta = desktop.open_in_app(intento.text, intento.app)
        except LookupError as exc:
            log(f"❌ {exc}")
            voz.say(str(exc), interruptible=False)
            return
        log(f"🚀 {ruta} en {nombre}")
        voz.say(f"Abriendo {ruta.name} en {nombre}.", interruptible=False)
        return
    if intento.kind == "open_folder":
        try:
            ruta = desktop.open_folder(intento.app)
        except LookupError as exc:
            log(f"❌ {exc}")
            voz.say(str(exc), interruptible=False)
            return
        log(f"📂 Abriendo {ruta}")
        voz.say(f"Abriendo la carpeta {ruta.name}.", interruptible=False)
        return
    if intento.app:
        try:
            nombre = desktop.open_app(intento.app)
        except LookupError as exc:
            log(f"❌ {exc}")
            voz.say(str(exc), interruptible=False)
            return
        log(f"🚀 Abriendo {nombre}...")
        if intento.kind == "open":
            voz.say(f"Abriendo {nombre}.", interruptible=False)
            return
        voz.say(f"Abriendo {nombre}.", interruptible=False)
        if not desktop.wait_for_window(nombre, timeout=WINDOW_WAIT_SECONDS):
            log(f"⚠️  La ventana de {nombre} no apareció al frente; escribiré en la ventana activa.")
        time.sleep(0.8)  # el editor tarda un instante en aceptar texto tras enfocarse
    titulo = desktop.active_window_title()
    log(f"📝 Dictando en «{titulo or 'la ventana activa'}» (di «fin del dictado» para terminar)")
    run_dictation(voz, stop, intento.text, typist=typist, log=log)
