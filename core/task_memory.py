"""
Memoria de tareas (core/task_memory.py): JotaPe se acuerda de cómo resolvió lo que ya le pediste.

Cuando una petición sale bien con UNA herramienta («abre teams» -> abrir_aplicacion(nombre="teams")), se
guarda como atajo en data/aprendido.json, con los datos variables como huecos: «abre {nombre}». La próxima
vez que pidas algo con esa forma («abre outlook»), se ejecuta directamente, sin preguntarle al enrutador ni
al modelo qué herramienta usar (lo que cuesta 2-4 s); para abrir apps, poner música o pulsar teclas ni
siquiera hace falta que el modelo redacte la respuesta.

Prudencia:
- Solo herramientas seguras (las de AUTORUN del enrutador, sin ejecutar comandos ni respaldos).
- La misma frase exacta se repite tras 1 vez bien; una forma con huecos necesita 2 éxitos.
- Si un atajo falla, cuenta en contra; si falla a menudo, se borra solo.
- También aprende correcciones: si «abre tims» no se encontró y en el siguiente mensaje abriste
  «Microsoft Teams», la próxima vez «tims» es Teams.
- Se puede ver y borrar desde el panel o pidiéndoselo («qué has aprendido», «olvida el atajo 3»).
"""

import json
import logging
import os
import re
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config.settings import settings

logger = logging.getLogger(__name__)

LEARNED_FILE: Path = Path(__file__).resolve().parent.parent / "data" / "aprendido.json"
MAX_RECORDS: int = 300
MAX_WORDS: int = 14  # peticiones más largas no son «tareas repetibles»
MAX_SLOT_WORDS: int = 4  # «visual studio code», «milo j rara vez»; más largo suele ser otra petición
# Formas con UNA sola palabra fija («abre {nombre}») solo para herramientas que comprueban el dato y fallan si no
# existe (la app, el archivo). «pon {termino}» no: «pon una alarma» acabaría buscándose en YouTube.
LOOSE_TEMPLATE_TOOLS = frozenset({"abrir_aplicacion", "read_file", "file_reader", "list_files"})
MIN_SLOT_SUCCESSES: int = 2

# Se pueden aprender (seguras y sin efectos difíciles de deshacer). ejecutar_comando no: aunque pide
# permiso, un comando no debe salir de una plantilla.
LEARNABLE_TOOLS = frozenset({
    "reproducir_youtube", "abrir_aplicacion", "abrir_en_aplicacion", "listar_aplicaciones", "listar_ventanas",
    "list_files", "read_file", "file_reader", "glob_files", "grep_files", "buscar_en_documentos", "buscar_en_mi_pc",
    "ver_proyectos", "info_proyecto", "ver_cambios_git", "ver_tareas", "ver_salida_tarea", "ver_vigilancias",
    "ver_recordatorios", "ver_temporizadores", "ver_notas", "ver_uso", "ver_respaldos", "buscar_memoria",
    "buscar_historial", "poner_temporizador", "pulsar_atajo", "ver_lo_aprendido",
})
# Su resultado ya es la respuesta («Abierta 'Microsoft Teams'.»): no hace falta que el modelo la redacte.
QUICK_REPLY_TOOLS = frozenset({"abrir_aplicacion", "abrir_en_aplicacion", "reproducir_youtube", "pulsar_atajo",
                               "poner_temporizador"})
# Lo que se dice antes de la petición y no forma parte de ella.
LEADING_RE = re.compile(r"^(?:(?:oye|hey|jotape|jota pe|jp|por favor|porfa|porfavor|ey)\s+)+")
_CONJUNCTION_RE = re.compile(r"\b(?:y|e|luego|despues|tambien|pero|ademas|mientras)\b")
# Frases que dependen de lo que se habló antes («y el de la tienda…», «ábrelo», «otra de esas»): no son atajos.
# («esta» no: sin acento es también «está», como en «dónde está…».)
CONTEXT_RE = re.compile(r"^(?:y|e|o|ahora|entonces|pues)\b|\b(?:ese|esa|eso|esos|esas|este|esto|otro|otra|otros"
                        r"|otras|mismo|misma|anterior|ahi|alli|aqui|lo|ultimo|ultima)\b"
                        r"|^\w{3,}(?:lo|la|los|las|selo|sela)\b")  # «ábrelo», «ponla», «ciérralo»
# Artículos antes del dato variable: «abre la calculadora», «abre el bloc» y «abre paint» son la misma forma.
ARTICLES = ("el", "la", "los", "las", "un", "una", "mi", "mis")

_lock = threading.Lock()
_cache: Tuple[float, Dict[str, Any]] = (-1.0, {})


# ------------------------------------------------------------------ texto
def _plain_char(c: str) -> str:
    base = unicodedata.normalize("NFD", c.lower())
    base = "".join(x for x in base if unicodedata.category(x) != "Mn") or " "
    base = base[0]
    return base if base.isalnum() else " "


def normalize_keep(texto: str) -> str:
    """Minúsculas, sin acentos ni signos, y de la MISMA longitud que el original (para recuperar «Milo J»)."""
    return "".join(_plain_char(c) for c in texto)


def _tokens(texto: str) -> List[Tuple[str, int, int]]:
    """Palabras normalizadas con su posición en el texto original, sin el «oye JotaPe» del principio."""
    norm = normalize_keep(texto)
    toks = [(m.group(), m.start(), m.end()) for m in re.finditer(r"\S+", norm)]
    inicio = LEADING_RE.match(" ".join(t for t, _, _ in toks) + " ")
    if inicio:
        quitar = len(inicio.group().split())
        toks = toks[quitar:]
    return toks


def simple_request(texto: str) -> bool:
    """¿Es una petición de una sola cosa y corta? (Para responder sin el modelo.)"""
    if "?" in texto or "¿" in texto:
        return False
    toks = _tokens(texto)
    return 0 < len(toks) <= 8 and not _CONJUNCTION_RE.search(" ".join(t for t, _, _ in toks))


def _value_words(valor: Any) -> List[str]:
    return normalize_keep(str(valor)).split()


# --------------------------------------------------------------- archivo
def _empty() -> Dict[str, Any]:
    return {"siguiente_id": 1, "atajos": [], "alias_apps": {}}


def _load() -> Dict[str, Any]:
    global _cache
    try:
        mtime = LEARNED_FILE.stat().st_mtime
    except OSError:
        return _empty()
    if _cache[0] == mtime:
        return _cache[1]
    try:
        datos = json.loads(LEARNED_FILE.read_text(encoding="utf-8"))
        datos.setdefault("atajos", [])
        datos.setdefault("alias_apps", {})
        datos.setdefault("siguiente_id", 1 + max((a["id"] for a in datos["atajos"]), default=0))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("No se pudo leer %s (%s): se empieza de cero.", LEARNED_FILE, exc)
        datos = _empty()
    _cache = (mtime, datos)
    return datos


def _save(datos: Dict[str, Any]) -> None:
    global _cache
    LEARNED_FILE.parent.mkdir(parents=True, exist_ok=True)
    if len(datos["atajos"]) > MAX_RECORDS:  # se olvidan los menos usados últimamente
        datos["atajos"].sort(key=lambda a: a.get("ultimo", ""), reverse=True)
        datos["atajos"] = datos["atajos"][:MAX_RECORDS]
    tmp = LEARNED_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, LEARNED_FILE)
    _cache = (LEARNED_FILE.stat().st_mtime, datos)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------- plantillas
def build_template(peticion: str, args: Dict[str, Any], herramienta: str = "") -> Optional[Tuple[str, Dict[str, Any]]]:
    """«Pon algo de Milo J», {termino_busqueda: "Milo J", playlist: true}
    -> («pon algo de {termino_busqueda}», {termino_busqueda: "{termino_busqueda}", playlist: true}).

    Los argumentos que aparecen tal cual en la petición se vuelven huecos; el resto queda fijo."""
    toks = _tokens(peticion)
    if not toks or len(toks) > MAX_WORDS:
        return None
    palabras = [t for t, _, _ in toks]
    if CONTEXT_RE.search(" ".join(palabras)):
        return None
    huecos: Dict[int, Tuple[int, str]] = {}  # inicio -> (fin, nombre del argumento)
    plantilla_args: Dict[str, Any] = {}
    ocupadas = set()
    # Los valores más largos primero (para que «milo j rara vez» no lo tape «milo»).
    for clave, valor in sorted(args.items(), key=lambda kv: -len(str(kv[1]))):
        plantilla_args[clave] = valor
        if isinstance(valor, bool) or not isinstance(valor, (str, int, float)):
            continue
        buscadas = _value_words(valor)
        if not buscadas or len(buscadas) > MAX_SLOT_WORDS:
            continue
        n = len(buscadas)
        for i in range(len(palabras) - n + 1):
            if palabras[i:i + n] == buscadas and not ocupadas & set(range(i, i + n)):
                huecos[i] = (i + n, clave)
                ocupadas |= set(range(i, i + n))
                plantilla_args[clave] = {"hueco": clave, "tipo": type(valor).__name__}
                break
    partes, i, anterior_hueco = [], 0, False
    while i < len(palabras):
        if i in huecos:
            if anterior_hueco:
                return None  # dos huecos seguidos: no se sabría dónde acaba uno
            fin, clave = huecos[i]
            if partes and partes[-1] in ARTICLES:
                partes.pop()  # el artículo es opcional al comparar (ver _regex)
            partes.append("{" + clave + "}")
            anterior_hueco, i = True, fin
        else:
            partes.append(palabras[i])
            anterior_hueco, i = False, i + 1
    fijas = [p for p in partes if not p.startswith("{")]
    if not fijas:
        return None  # sin ninguna palabra fija, cualquier frase encajaría
    if len(fijas) < 2 and len(fijas) < len(partes) and herramienta and herramienta not in LOOSE_TEMPLATE_TOOLS:
        return None  # demasiado general para una herramienta que acepta cualquier dato
    return " ".join(partes), plantilla_args


def _regex(plantilla: str) -> "re.Pattern[str]":
    articulo = "(?:(?:" + "|".join(ARTICLES) + ") )?"
    regex = ""
    for i, p in enumerate(plantilla.split()):
        separador = " " if i else ""
        if p.startswith("{") and p.endswith("}"):
            regex += separador + articulo + rf"(?P<{p[1:-1]}>\S+(?: \S+){{0,{MAX_SLOT_WORDS - 1}}}?)"
        else:
            regex += separador + re.escape(p)
    return re.compile(regex)


def _slots(plantilla: str) -> List[str]:
    return re.findall(r"\{(\w+)\}", plantilla)


def _active(atajo: Dict[str, Any], valores: Dict[str, str]) -> bool:
    exitos, fallos = atajo.get("exitos", 0), atajo.get("fallos", 0)
    if exitos < 1 or (fallos and exitos < 3 * fallos):
        return False
    if not _slots(atajo["plantilla"]):
        return True
    if exitos >= MIN_SLOT_SUCCESSES:
        return True
    # Con un solo éxito, solo si es literalmente lo mismo que la vez que salió bien.
    return {k: " ".join(_value_words(v)) for k, v in valores.items()} == atajo.get("valores_ejemplo", {})


def _fill(atajo: Dict[str, Any], valores: Dict[str, str]) -> Dict[str, Any]:
    args: Dict[str, Any] = {}
    for clave, valor in atajo["args"].items():
        if isinstance(valor, dict) and "hueco" in valor:
            texto = valores[valor["hueco"]]
            if valor.get("tipo") == "int":
                args[clave] = int(texto) if texto.isdigit() else texto
            elif valor.get("tipo") == "float":
                try:
                    args[clave] = float(texto.replace(",", "."))
                except ValueError:
                    args[clave] = texto
            else:
                args[clave] = texto
        else:
            args[clave] = valor
    return args


def match(peticion: str) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """El atajo aprendido que encaja con la petición y los argumentos con que llamarlo; None si ninguno."""
    if not settings.task_memory:
        return None
    toks = _tokens(peticion)
    if not toks or len(toks) > MAX_WORDS:
        return None
    unida = " ".join(t for t, _, _ in toks)
    # Posición de cada palabra en `unida`, para devolver los huecos con las mayúsculas y acentos originales.
    inicios, pos = [], 0
    for t, _, _ in toks:
        inicios.append(pos)
        pos += len(t) + 1
    candidatos = []
    for atajo in _load()["atajos"]:
        m = _regex(atajo["plantilla"]).fullmatch(unida)
        if not m:
            continue
        valores = {}
        for nombre in _slots(atajo["plantilla"]):
            a, b = m.span(nombre)
            primera = inicios.index(a)
            ultima = max(i for i, s in enumerate(inicios) if s < b)
            valores[nombre] = peticion[toks[primera][1]:toks[ultima][2]].strip(" .,;:!¡")
        if not _active(atajo, valores):
            continue
        fijas = len([p for p in atajo["plantilla"].split() if not p.startswith("{")])
        candidatos.append((fijas, atajo.get("exitos", 0), atajo, valores))
    if not candidatos:
        return None
    _, _, atajo, valores = max(candidatos, key=lambda c: (c[0], c[1]))
    return atajo, _fill(atajo, valores)


# --------------------------------------------------------------- aprender
def learn(peticion: str, herramienta: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Guarda (o refuerza) el atajo de una petición que salió bien con UNA herramienta."""
    if not settings.task_memory or herramienta not in LEARNABLE_TOOLS:
        return None
    hecha = build_template(peticion, args, herramienta)
    if hecha is None:
        return None
    plantilla, plantilla_args = hecha
    valores = {k: " ".join(_value_words(args[k])) for k in _slots(plantilla)}
    with _lock:
        datos = _load()
        atajo = next((a for a in datos["atajos"] if a["plantilla"] == plantilla), None)
        if atajo is not None and (atajo["herramienta"] != herramienta or atajo["args"].keys() != plantilla_args.keys()):
            # La misma forma de pedir ahora se resuelve de otra manera: gana lo último que salió bien.
            datos["atajos"].remove(atajo)
            atajo = None
        if atajo is None:
            atajo = {"id": datos["siguiente_id"], "plantilla": plantilla, "herramienta": herramienta,
                     "args": plantilla_args, "exitos": 0, "fallos": 0, "usos": 0, "creado": _now()}
            datos["siguiente_id"] += 1
            datos["atajos"].append(atajo)
        elif not _slots(plantilla):
            atajo["args"] = plantilla_args  # frase exacta: se queda con los argumentos de la última vez
        atajo["exitos"] = atajo.get("exitos", 0) + 1
        atajo["ejemplo"] = peticion.strip()[:200]
        atajo["valores_ejemplo"] = valores
        atajo["ultimo"] = _now()
        _save(datos)
    logger.info("Aprendido: «%s» -> %s (%d éxitos)", plantilla, herramienta, atajo["exitos"])
    return atajo


def report_use(ident: int, ok: bool) -> None:
    """Resultado de usar un atajo: refuerza o, si falla a menudo, lo borra."""
    with _lock:
        datos = _load()
        atajo = next((a for a in datos["atajos"] if a["id"] == ident), None)
        if atajo is None:
            return
        atajo["usos"] = atajo.get("usos", 0) + 1
        atajo["ultimo"] = _now()
        if ok:
            atajo["exitos"] = atajo.get("exitos", 0) + 1
        elif _slots(atajo["plantilla"]):
            # Con huecos, un fallo suele ser el dato («abre xyz» no existe), no la forma: no cuenta en contra.
            atajo["fallos_con_otro_dato"] = atajo.get("fallos_con_otro_dato", 0) + 1
        else:
            atajo["fallos"] = atajo.get("fallos", 0) + 1
            if atajo["fallos"] >= 2 and atajo["exitos"] < 3 * atajo["fallos"]:
                datos["atajos"].remove(atajo)
                logger.info("Atajo «%s» olvidado: falló %d veces.", atajo["plantilla"], atajo["fallos"])
        _save(datos)


def learn_app_alias(consulta: str, nombre: str) -> None:
    clave = " ".join(normalize_keep(consulta).split())
    if not settings.task_memory or not clave or clave == " ".join(normalize_keep(nombre).split()):
        return
    with _lock:
        datos = _load()
        datos["alias_apps"][clave] = nombre
        _save(datos)
    logger.info("Aprendido: la app «%s» es «%s».", consulta, nombre)


def app_alias(consulta: str) -> Optional[str]:
    if not settings.task_memory:
        return None
    return _load()["alias_apps"].get(" ".join(normalize_keep(consulta).split()))


# ---------------------------------------------------------- ver y olvidar
def describe(atajo: Dict[str, Any]) -> str:
    fijos = {k: v for k, v in atajo["args"].items() if not (isinstance(v, dict) and "hueco" in v)}
    extra = f" {json.dumps(fijos, ensure_ascii=False)}" if fijos else ""
    return f"«{atajo['plantilla']}» -> {atajo['herramienta']}{extra}"


def list_learned() -> Dict[str, Any]:
    datos = _load()
    atajos = sorted(datos["atajos"], key=lambda a: (-a.get("usos", 0), -a.get("exitos", 0)))
    return {
        "atajos": [{"id": a["id"], "plantilla": a["plantilla"], "herramienta": a["herramienta"],
                    "descripcion": describe(a), "ejemplo": a.get("ejemplo", ""), "exitos": a.get("exitos", 0),
                    "fallos": a.get("fallos", 0), "usos": a.get("usos", 0), "ultimo": a.get("ultimo", ""),
                    # «activo»: ya se usa para cualquier valor; si no, solo para la misma frase de ejemplo.
                    "activo": _active(a, {})}
                   for a in atajos],
        "alias_apps": dict(datos["alias_apps"]),
    }


def forget(ident: int = 0, todo: bool = False, alias: str = "") -> int:
    """Borra un atajo (por id), un alias de app o todo. Devuelve cuántas cosas se borraron."""
    with _lock:
        datos = _load()
        if todo:
            n = len(datos["atajos"]) + len(datos["alias_apps"])
            datos["atajos"], datos["alias_apps"] = [], {}
        elif alias:
            n = 1 if datos["alias_apps"].pop(" ".join(normalize_keep(alias).split()), None) else 0
        else:
            antes = len(datos["atajos"])
            datos["atajos"] = [a for a in datos["atajos"] if a["id"] != ident]
            n = antes - len(datos["atajos"])
        if n:
            _save(datos)
    return n
