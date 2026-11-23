"""
Enrutador de herramientas (core/tool_router.py): qué herramientas necesita una petición, aunque sea vaga.

Antes, las herramientas opcionales solo se ofrecían al modelo si el mensaje tenía ciertas palabras
(«música», «canción»…). «Ponme algo de Milo J» o «guárdame una copia» no las tenían: el modelo no
veía la herramienta y contestaba «no puedo». Medido con evaluar_vagas.py: 19/35 frases vagas bien.

Ahora, antes de responder, el propio modelo mira un CATÁLOGO corto de todas las herramientas
(nombre, parámetros y una línea) y propone las llamadas que hacen falta, con sus datos. Es una
llamada pequeña (~0,4 s, sin herramientas) que entiende el sentido, las faltas de ortografía y el
contexto reciente. Las herramientas SEGURAS (ver, leer, abrir, poner música…) propuestas con sus
datos se ejecutan ya; las demás solo se ofrecen al modelo. Si el enrutador falla, se usa una
búsqueda por palabras parecidas (sin modelo).
"""

import difflib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

MAX_TOOLS: int = 3
ROUTER_TIMEOUT: float = 20.0
ROUTER_MAX_TOKENS: int = 120

# Se pueden ejecutar directamente si el enrutador las propone con sus datos: solo consultan, abren algo
# o ya piden permiso por su cuenta (ejecutar_comando pide SIEMPRE permiso mostrando el comando).
AUTORUN_TOOLS = frozenset({
    "reproducir_youtube", "abrir_aplicacion", "abrir_en_aplicacion", "leer_pantalla", "listar_aplicaciones",
    "listar_ventanas", "list_files", "read_file", "file_reader", "glob_files", "grep_files", "buscar_en_documentos",
    "ver_proyectos", "info_proyecto", "ver_cambios_git", "ver_tareas", "ver_salida_tarea", "ver_vigilancias",
    "ver_recordatorios", "ver_temporizadores", "ver_notas", "ver_uso", "ver_respaldos", "hacer_respaldo",
    "buscar_memoria", "buscar_historial", "ejecutar_comando", "poner_temporizador", "pulsar_atajo", "buscar_en_mi_pc",
    "ver_lo_aprendido",
})

ROUTER_PROMPT: str = (
    "Eres el enrutador de JotaPe, un asistente en una PC con Windows. Recibes la petición del usuario (y lo último "
    "que se habló) y decides qué herramientas del CATÁLOGO hay que usar y con qué argumentos. Las peticiones "
    "pueden ser vagas, coloquiales o con faltas: interpreta la intención más probable. Usa los nombres de "
    "parámetros del catálogo. Si es charla o una pregunta de conocimiento general o de programación que no "
    "necesita datos de esta PC ni de internet, devuelve una lista vacía.\n"
    'Responde SOLO con JSON: {"llamadas": [{"herramienta": "nombre", "argumentos": {...}}]} (como mucho 3, la '
    "más importante primero).\n"
    "Ejemplos:\n"
    # Ejemplos a propósito DISTINTOS de las frases de evaluar_vagas.py (si no, la medición saldría inflada).
    '- «pon algo de Duki» -> {"llamadas": [{"herramienta": "reproducir_youtube", "argumentos": {"termino_busqueda": "Duki", "playlist": true}}]}\n'
    '- «ocupo el bloc de notas» -> {"llamadas": [{"herramienta": "abrir_aplicacion", "argumentos": {"nombre": "Bloc de notas"}}]}\n'
    '- «qué cambié en el proyecto de la escuela» -> {"llamadas": [{"herramienta": "ver_cambios_git", "argumentos": {"proyecto": "escuela"}}]}\n'
    '- «levanta el proyecto de la página» -> {"llamadas": [{"herramienta": "info_proyecto", "argumentos": {"proyecto": "página"}}]}\n'
    '- «ya mandé los cambios a github?» -> {"llamadas": [{"herramienta": "ver_cambios_git", "argumentos": {}}]}\n'
    '- «bájale tantito al volumen» -> {"llamadas": [{"herramienta": "pulsar_atajo", "argumentos": {"atajo": "volume down"}}]}\n'
    '- «dónde dejé el ensayo de ética» -> {"llamadas": [{"herramienta": "buscar_en_mi_pc", "argumentos": {"texto": "ensayo ética"}}]}\n'
    '- «qué es una API» -> {"llamadas": []}\n'
    "Pautas: arrancar, compilar, probar o instalar un proyecto = info_proyecto (da el comando); abrir_en_aplicacion "
    "es solo para abrir una carpeta en un editor. «Subir» o «mandar» cambios = git, no respaldos. Volumen, pausa o "
    "siguiente canción = pulsar_atajo, nunca ejecutar_comando. Leer un archivo concreto (un README, un .py) = "
    "read_file; buscar_en_documentos es solo para buscar una palabra dentro de PDF y Word. buscar_en_mi_pc es SOLO para encontrar un archivo sin saber dónde está («dónde está mi…», «en qué archivo puse…»); ver o enseñar lo que hay en una carpeta («mis descargas», «la carpeta de X») = list_files.«Pendientes», «qué "
    "tengo para…» = ver_recordatorios. «Qué cambié/moví/modifiqué en <proyecto>» = ver_cambios_git. Pedir ideas, "
    "consejos o explicaciones = lista vacía.\n\n"
    "CATÁLOGO:\n"
)


@dataclass
class RoutedCall:
    nombre: str
    argumentos: Dict[str, Any] = field(default_factory=dict)
    completa: bool = False  # trae todos los argumentos obligatorios

    @property
    def autorun(self) -> bool:
        return self.completa and self.nombre in AUTORUN_TOOLS


def _plano(texto: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9ñ ]+", " ", t)


def short_description(descripcion: str, maximo: int = 110) -> str:
    primera = re.split(r"(?<=[.!?])\s", descripcion.strip(), maxsplit=1)[0]
    return primera if len(primera) <= maximo else primera[: maximo - 1] + "…"


def _firma(f: Dict[str, Any]) -> str:
    params = f.get("parameters", {}) or {}
    requeridos = set(params.get("required", []))
    partes = [p if p in requeridos else f"{p}?" for p in (params.get("properties") or {})]
    return f"{f['name']}({', '.join(partes)})"


def build_catalog(tools: Iterable[Dict[str, Any]]) -> str:
    """Una línea por herramienta: «nombre(param, opcional?): descripción corta»."""
    return "\n".join(f"- {_firma(t.get('function', t))}: {short_description(t.get('function', t).get('description', ''))}"
                     for t in tools)


def parse_answer(texto: str, tools: Iterable[Dict[str, Any]]) -> List[RoutedCall]:
    """Llamadas válidas de la respuesta del enrutador (tolera JSON roto, nombres sueltos o argumentos de más)."""
    esquemas = {t.get("function", t)["name"]: t.get("function", t).get("parameters", {}) or {} for t in tools}
    crudas: List[Any] = []
    m = re.search(r"\{.*\}", texto, re.DOTALL)
    if m:
        try:
            datos = json.loads(m.group(0))
            if isinstance(datos, dict):
                crudas = datos.get("llamadas") or datos.get("herramientas") or []
        except ValueError:
            crudas = []
    if not crudas:  # sin JSON válido: los nombres del catálogo que aparezcan en el texto
        crudas = [n for n in esquemas if re.search(rf"\b{re.escape(n)}\b", texto)]
    llamadas: List[RoutedCall] = []
    for c in crudas:
        nombre = c.get("herramienta") if isinstance(c, dict) else c
        if not isinstance(nombre, str) or nombre not in esquemas or any(l.nombre == nombre for l in llamadas):
            continue
        props = esquemas[nombre].get("properties") or {}
        args = c.get("argumentos") if isinstance(c, dict) and isinstance(c.get("argumentos"), dict) else {}
        args = {k: v for k, v in args.items() if k in props and v not in (None, "")}
        completa = all(r in args for r in esquemas[nombre].get("required", []))
        llamadas.append(RoutedCall(nombre, args, completa))
    return llamadas[:MAX_TOOLS]


async def route(client: Any, model: str, tools: List[Dict[str, Any]], peticion: str, contexto: str = "",
                keep_alive: Optional[str] = None, conocimiento: str = "") -> Optional[List[RoutedCall]]:
    """Llamadas que propone el modelo para la petición. None si el enrutador falló (se usa el plan B).

    `conocimiento`: lo que hay en la PC (nombres de proyectos…), para entender «el de la tienda»."""
    import asyncio

    usuario = (f"Lo último que se habló:\n{contexto}\n\n" if contexto else "") + f"Petición: {peticion}"
    # Va en el system, después del catálogo: junto a la petición distraía de «lo último que se habló» («ciérralo»).
    sistema = ROUTER_PROMPT + build_catalog(tools) + (f"\n\nEn esta PC: {conocimiento}" if conocimiento else "")
    extra: Dict[str, Any] = {"keep_alive": keep_alive} if keep_alive else {}
    try:
        respuesta = await asyncio.wait_for(client.chat.completions.create(
            model=model, temperature=0, max_tokens=ROUTER_MAX_TOKENS, stream=False,
            messages=[{"role": "system", "content": sistema},
                      {"role": "user", "content": usuario}],
            **({"extra_body": extra} if extra else {}),
        ), timeout=ROUTER_TIMEOUT)
        texto = respuesta.choices[0].message.content or ""
    except Exception as exc:  # sin modelo, tiempo agotado…: plan B por palabras
        logger.info("Enrutador no disponible (%s); se usan las palabras parecidas.", exc)
        return None
    llamadas = parse_answer(texto, tools)
    logger.info("Enrutador: %r -> %s", peticion[:80], [(l.nombre, l.argumentos) for l in llamadas])
    return llamadas


# ------------------------------------------------- plan B: palabras parecidas
def lexical_route(peticion: str, tools: Iterable[Dict[str, Any]], minimo: float = 0.86) -> List[RoutedCall]:
    """Sin modelo: herramientas cuyas palabras (nombre y descripción) se parecen a las de la petición.

    Tolera faltas («playlis» ~ «playlist») comparando palabras de 5+ letras."""
    palabras = [p for p in _plano(peticion).split() if len(p) >= 5]
    puntos: Dict[str, float] = {}
    for t in tools:
        f = t.get("function", t)
        vocab = set(w for w in _plano(f["name"].replace("_", " ") + " " + f.get("description", "")).split() if len(w) >= 5)
        total = 0.0
        for p in palabras:
            mejor = max((difflib.SequenceMatcher(None, p, w).ratio() for w in vocab), default=0.0)
            if mejor >= minimo:
                total += mejor
        if total:
            puntos[f["name"]] = total
    return [RoutedCall(n) for n, _ in sorted(puntos.items(), key=lambda x: -x[1])][:MAX_TOOLS]
