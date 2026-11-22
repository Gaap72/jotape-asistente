"""
Tus proyectos (core/projects.py): qué tipo es cada uno y con qué comandos se instala,
compila, ejecuta y prueba, mirando sus archivos (package.json, .csproj, requirements.txt…).

Así «compila KomiNote» o «arranca el bot» usan el comando correcto sin adivinar. Los
comandos solo se SUGIEREN: se ejecutan con ejecutar_comando, que siempre pide permiso.
"""

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from config.settings import settings

logger = logging.getLogger(__name__)

SCAN_DEPTH: int = 3  # niveles bajo cada carpeta permitida (Programacion/Proyectos/x/…)
MAX_PROJECTS: int = 200
SKIP_DIRS = frozenset({
    "node_modules", "venv", ".venv", "env", "__pycache__", ".git", "dist", "build", "bin", "obj", ".next",
    "Library", "Temp", "Logs", "packages", "site-packages", "target", ".vs", ".idea",
})
_COMMAND_ORDER = ("instalar", "compilar", "ejecutar", "probar")


@dataclass
class Project:
    nombre: str
    ruta: str
    tipos: List[str] = field(default_factory=list)
    comandos: Dict[str, str] = field(default_factory=dict)  # instalar / compilar / ejecutar / probar
    rama: str = ""  # rama de git, si es un repositorio
    descripcion: str = ""  # primera línea útil del README

    @property
    def resumen(self) -> str:
        tipo = ", ".join(self.tipos) or "carpeta"
        return f"{self.nombre} ({tipo})" + (f" · rama {self.rama}" if self.rama else "")


# --------------------------------------------------------------------- detección
def _leer_json(ruta: Path) -> dict:
    try:
        return json.loads(ruta.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}


def _rama(carpeta: Path) -> str:
    head = carpeta / ".git" / "HEAD"
    try:
        texto = head.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return texto.rsplit("/", 1)[-1] if texto.startswith("ref:") else texto[:7]


def _descripcion(carpeta: Path) -> str:
    for nombre in ("README.md", "readme.md", "README.txt", "README"):
        ruta = carpeta / nombre
        if ruta.is_file():
            try:
                lineas = ruta.read_text(encoding="utf-8", errors="replace").splitlines()[:40]
            except OSError:
                return ""
            for linea in lineas:
                limpia = re.sub(r"[#*_`>\[\]]", "", linea).strip()
                if len(limpia) > 3 and not limpia.lower().startswith(("http", "<", "!", "|", "---")):
                    return limpia[:160]
    return ""


def _node(carpeta: Path, p: Project) -> None:
    datos = _leer_json(carpeta / "package.json")
    scripts = datos.get("scripts", {}) if isinstance(datos.get("scripts"), dict) else {}
    deps = {**(datos.get("dependencies") or {}), **(datos.get("devDependencies") or {})}
    gestor = "pnpm" if (carpeta / "pnpm-lock.yaml").exists() else "yarn" if (carpeta / "yarn.lock").exists() else "npm"
    marco = next((n for clave, n in (("next", "Next.js"), ("vite", "Vite"), ("react-scripts", "React"), ("electron", "Electron"),
                                     ("express", "Express"), ("discord.js", "discord.js")) if clave in deps), "")
    p.tipos.append(f"Node{f' · {marco}' if marco else ''}")
    correr = (lambda s: f"{gestor} run {s}") if gestor != "yarn" else (lambda s: f"yarn {s}")
    p.comandos.setdefault("instalar", f"{gestor} install")
    if "build" in scripts:
        p.comandos.setdefault("compilar", correr("build"))
    ejecutar = next((s for s in ("dev", "start", "serve") if s in scripts), None)
    if ejecutar:
        p.comandos.setdefault("ejecutar", correr(ejecutar) if ejecutar != "start" or gestor != "npm" else "npm start")
    elif datos.get("main"):
        p.comandos.setdefault("ejecutar", f"node {datos['main']}")
    if "test" in scripts and "no test specified" not in str(scripts.get("test")):
        p.comandos.setdefault("probar", correr("test") if gestor != "npm" else "npm test")


def _dotnet(carpeta: Path, p: Project, objetivo: Path) -> None:
    p.tipos.append(".NET")
    rel = objetivo.name
    p.comandos.setdefault("instalar", f'dotnet restore "{rel}"')
    p.comandos.setdefault("compilar", f'dotnet build "{rel}"')
    if objetivo.suffix == ".csproj":
        p.comandos.setdefault("ejecutar", f'dotnet run --project "{rel}"')
    # «dotnet test» solo si hay un proyecto de pruebas (xUnit, NUnit, MSTest).
    for csproj in list(carpeta.glob("*.csproj")) + list(carpeta.glob("*/*.csproj")):
        try:
            if re.search(r"Test\.Sdk|xunit|nunit|MSTest", csproj.read_text(encoding="utf-8", errors="replace"), re.I):
                p.comandos.setdefault("probar", f'dotnet test "{rel}"')
                break
        except OSError:
            continue


def _python(carpeta: Path, p: Project) -> None:
    p.tipos.append("Python")
    venv = next((v for v in ("venv", ".venv", "env") if (carpeta / v / "Scripts" / "python.exe").exists()), "")
    py = f"{venv}\\Scripts\\python.exe" if venv else "python"
    if (carpeta / "requirements.txt").exists():
        p.comandos.setdefault("instalar", f"{py} -m pip install -r requirements.txt")
    elif (carpeta / "pyproject.toml").exists():
        p.comandos.setdefault("instalar", f"{py} -m pip install -e .")
    principal = next((m for m in ("main.py", "app.py", "bot.py", "run.py", "manage.py") if (carpeta / m).exists()), "")
    if principal:
        p.comandos.setdefault("ejecutar", f"{py} {principal}" + (" runserver" if principal == "manage.py" else ""))
    if (carpeta / "tests").is_dir() or (carpeta / "pytest.ini").exists() or any(carpeta.glob("test_*.py")):
        p.comandos.setdefault("probar", f"{py} -m pytest -q")


def detect(carpeta: Path) -> Optional[Project]:
    """El proyecto que hay en `carpeta`, o None si no parece un proyecto."""
    carpeta = Path(carpeta)
    p = Project(carpeta.name, str(carpeta))
    try:
        nombres = {h.name.lower(): h for h in carpeta.iterdir()}
    except OSError:
        return None
    if "composer.json" in nombres:
        laravel = "artisan" in nombres
        p.tipos.append("PHP · Laravel" if laravel else "PHP")
        p.comandos["instalar"] = "composer install"
        if laravel:
            p.comandos["ejecutar"] = "php artisan serve"
            p.comandos["probar"] = "php artisan test"
    if "package.json" in nombres:
        _node(carpeta, p)
    soluciones = [h for n, h in nombres.items() if n.endswith(".sln")]
    proyectos_net = [h for n, h in nombres.items() if n.endswith((".csproj", ".fsproj", ".vbproj"))]
    if soluciones or proyectos_net:
        _dotnet(carpeta, p, (soluciones or proyectos_net)[0])
    if {"requirements.txt", "pyproject.toml", "setup.py", "main.py", "manage.py"} & nombres.keys() and \
            ("requirements.txt" in nombres or "pyproject.toml" in nombres or "setup.py" in nombres or any(n.endswith(".py") for n in nombres)):
        _python(carpeta, p)
    if "cargo.toml" in nombres:
        p.tipos.append("Rust")
        p.comandos.update({k: v for k, v in {"compilar": "cargo build", "ejecutar": "cargo run", "probar": "cargo test"}.items()
                           if k not in p.comandos})
    if "go.mod" in nombres:
        p.tipos.append("Go")
        p.comandos.update({k: v for k, v in {"compilar": "go build ./...", "ejecutar": "go run .", "probar": "go test ./..."}.items()
                           if k not in p.comandos})
    if "pom.xml" in nombres:
        p.tipos.append("Java · Maven")
        p.comandos.update({k: v for k, v in {"compilar": "mvn package", "probar": "mvn test"}.items() if k not in p.comandos})
    elif "build.gradle" in nombres or "build.gradle.kts" in nombres:
        p.tipos.append("Java · Gradle")
        p.comandos.update({k: v for k, v in {"compilar": "gradlew build", "probar": "gradlew test"}.items() if k not in p.comandos})
    if "default.project.json" in nombres:
        p.tipos.append("Roblox · Rojo")
        p.comandos.setdefault("ejecutar", "rojo serve")
        p.comandos.setdefault("compilar", f"rojo build -o {carpeta.name}.rbxlx")
    elif any(n.endswith((".rbxl", ".rbxlx")) for n in nombres):
        p.tipos.append("Roblox")
    if "assets" in nombres and "projectsettings" in nombres:
        p.tipos.append("Unity")
    if "index.html" in nombres and not p.tipos:
        p.tipos.append("Web estática")
        p.comandos.setdefault("ejecutar", "start index.html")
    if not p.tipos and ".git" not in nombres:
        return None
    p.rama = _rama(carpeta)
    p.descripcion = _descripcion(carpeta)
    p.comandos = {k: p.comandos[k] for k in _COMMAND_ORDER if k in p.comandos}
    return p


def list_projects(raices: Optional[List[str]] = None) -> List[Project]:
    """Proyectos dentro de las carpetas permitidas (sin entrar dentro de un proyecto ya encontrado)."""
    encontrados: List[Project] = []
    for raiz in raices or settings.allowed_dirs:
        base = Path(raiz).expanduser()
        pendientes = [(base, 0)]
        while pendientes and len(encontrados) < MAX_PROJECTS:
            carpeta, nivel = pendientes.pop(0)
            if nivel > 0:
                proyecto = detect(carpeta)
                if proyecto is not None:
                    encontrados.append(proyecto)
                    continue
            if nivel >= SCAN_DEPTH:
                continue
            try:
                hijos = sorted(h for h in carpeta.iterdir() if h.is_dir() and h.name not in SKIP_DIRS
                               and not h.name.startswith((".", "$")))
            except OSError:
                continue
            pendientes.extend((h, nivel + 1) for h in hijos)
    return encontrados


def find_project(consulta: str) -> Project:
    """Un proyecto por ruta o nombre aproximado («komi note», «prpyecto IA»)."""
    import difflib

    from core import desktop

    ruta = Path(consulta).expanduser()
    if ruta.is_dir():
        carpeta: Optional[Path] = ruta
    else:
        # Primero entre los proyectos detectados (llegan más hondo que find_folder), por nombre
        # o por «carpeta padre + nombre» («KomiNote notas»).
        q = re.sub(r"^(?:(?:el|la|los|las|mi|mis|del|de)\s+)*(?:proyecto|app|pagina|programa)?\s*(?:de\s+)?", "",
                   desktop._norm(consulta)).strip() or desktop._norm(consulta)
        mejor, puntos = None, 0.0
        for p in list_projects():
            ruta_p = Path(p.ruta)
            # También el nombre con el que se presenta en su README («JotaPe: asistente…» -> «jotape»).
            alias = p.descripcion.split(":")[0].strip() if ":" in p.descripcion[:40] else ""
            for nombre in (ruta_p.name, f"{ruta_p.parent.name} {ruta_p.name}", alias):
                if not nombre:
                    continue
                n = desktop._norm(nombre)
                valor = 1.0 if n == q else difflib.SequenceMatcher(None, q.replace(" ", ""), n.replace(" ", "")).ratio()
                # «la tienda» -> «tienda-dolores»: todas las palabras de la consulta están en el nombre.
                if valor < 0.85 and len(q) >= 4 and set(q.split()) <= set(n.split()):
                    valor = 0.86 if nombre == ruta_p.name else 0.85  # mejor en su propio nombre que en la carpeta padre
                if valor > puntos:
                    mejor, puntos = ruta_p, valor
        carpeta = mejor if puntos >= 0.8 else desktop.find_folder(consulta)
    if carpeta is None:
        raise LookupError(f"No encontré ninguna carpeta parecida a '{consulta}'.")
    proyecto = detect(carpeta)
    if proyecto is None:
        raise LookupError(f"'{carpeta}' no parece un proyecto (no tiene package.json, .csproj, requirements.txt…).")
    return proyecto


# Orden: las más concretas primero («corre las pruebas de X» es probar, no arrancar).
_ACCIONES = (
    (r"(?:corre|pasa|ejecuta|lanza) (?:las |los )?(?:pruebas|tests?) (?:de|del|a)|prueba|probar|testea", "probar"),
    (r"instala(?:le)? (?:las )?dependencias (?:de|del|a)|instala", "instalar"),
    (r"compila|compilar|construye|buildea|haz (?:el )?build( de)?", "compilar"),
    (r"arranca|arrancar|levanta|levantar|inicia|iniciar|corre|correr|ejecuta|ejecutar|lanza|abre el servidor de|pon a correr",
     "ejecutar"),
)
PROJECT_ACTION_RE = re.compile(
    r"^(?:oye[, ]+)?(?:por favor[, ]+)?(?:jotape[, ]+)?(?P<verbo>" + "|".join(p for p, _ in _ACCIONES) + r")\s+"
    r"(?:(?:el|la|los|las|mi|mis)\s+)?(?:proyecto|app|aplicacion|pagina|programa|bot)?\s*(?:de\s+(?:la\s+|el\s+)?)?"
    r"(?P<nombre>[^?¿!]+?)[\s.!?]*$",
    re.IGNORECASE,
)


def project_action(texto: str) -> Optional[Tuple["Project", str]]:
    """«Arranca la tienda de dolores» -> (proyecto, 'ejecutar'). None si no es eso o no se reconoce el proyecto.

    Solo con un proyecto reconocido con confianza y una acción que ese proyecto sabe hacer."""
    from core.voice import normalize

    plano = normalize(texto)
    if " y " in f" {plano} " or len(plano.split()) > 9:
        return None  # pide más cosas: mejor que lo resuelva el modelo
    m = PROJECT_ACTION_RE.match(plano)
    if not m:
        return None
    accion = next(a for patron, a in _ACCIONES if re.fullmatch(patron, m.group("verbo")))
    try:
        proyecto = find_project(m.group("nombre"))
    except LookupError:
        return None
    return (proyecto, accion) if accion in proyecto.comandos else None


def as_dict(p: Project) -> dict:
    return {**asdict(p), "resumen": p.resumen}
