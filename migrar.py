"""
Llevar JotaPe a otra computadora (migrar.py).

    venv\\Scripts\\python migrar.py E:\\respaldo              # código + configuración + tus datos (ligero)
    venv\\Scripts\\python migrar.py E:\\respaldo --completo   # + modelos, paquetes y modelo de Ollama: instala SIN internet

Crea la carpeta E:\\respaldo\\JotaPe lista para copiar. En la computadora nueva:
  1. Instala Python 3.11+ (probado con 3.14) y Ollama (guarda sus instaladores junto al respaldo).
  2. Copia la carpeta JotaPe donde quieras y, dentro, ejecuta:
       powershell -ExecutionPolicy Bypass -File instalar.ps1
  instalar.ps1 usa lo que encuentre en la carpeta (paquetes, modelos, modelo de Ollama) y solo
  descarga lo que falte.

Ojo: data/ y .env contienen tu memoria, tu historial y tu configuración: guarda el respaldo
en un lugar privado.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Tuple

PROJECT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_DIR))
for _flujo in (sys.stdout, sys.stderr):
    if _flujo is not None and hasattr(_flujo, "reconfigure"):
        _flujo.reconfigure(encoding="utf-8", errors="replace")

# Lo que nunca se copia: se regenera en el equipo nuevo o no es parte del asistente.
ALWAYS_SKIP = {"venv", ".venv", "__pycache__", ".pytest_cache", "logs", "trabajador-definitivo", "wheelhouse",
               "ollama-modelos"}
SKIP_UNLESS_FULL = {"models"}
SKIP_FILES = {"jotape.lock", "app.lock", "recordatorios.lock",
              # El índice de archivos y la lista de apps son de ESTA PC: en la nueva se rehacen solos.
              "indice.db", "indice.db-wal", "indice.db-shm", "indice_apps.json", "indice_apps.tmp"}
# Caché del navegador de la app (se rehace sola; además, con la app abierta está en uso y no se puede copiar).
ALWAYS_SKIP |= {"app-webview"}
OLLAMA_REGISTRY = ("registry.ollama.ai", "library")


def _ignorar(completo: bool):
    saltar = ALWAYS_SKIP | (set() if completo else SKIP_UNLESS_FULL)

    def ignorar(_carpeta: str, nombres: List[str]) -> List[str]:
        return [n for n in nombres if n in saltar or n in SKIP_FILES or n.endswith(".pyc")]

    return ignorar


def _tamano(ruta: Path) -> int:
    return sum(f.stat().st_size for f in ruta.rglob("*") if f.is_file())


def _mb(n: int) -> str:
    return f"{n / 1e6:,.0f} MB" if n < 1e9 else f"{n / 1e9:,.1f} GB"


def ollama_model_files(modelo: str, raiz: Path) -> Tuple[Path, List[Path]]:
    """Manifiesto y blobs de un modelo de Ollama (p. ej. 'llama3.1' -> library/llama3.1/latest)."""
    nombre, _, etiqueta = modelo.partition(":")
    manifiesto = raiz / "manifests" / OLLAMA_REGISTRY[0] / OLLAMA_REGISTRY[1] / nombre / (etiqueta or "latest")
    if not manifiesto.exists():
        raise FileNotFoundError(f"No encuentro el modelo de Ollama '{modelo}' en {raiz}")
    datos = json.loads(manifiesto.read_text(encoding="utf-8"))
    digests = [datos["config"]["digest"], *[capa["digest"] for capa in datos.get("layers", [])]]
    blobs = [raiz / "blobs" / d.replace(":", "-") for d in digests]
    faltan = [b for b in blobs if not b.exists()]
    if faltan:
        raise FileNotFoundError(f"Faltan archivos del modelo '{modelo}': {', '.join(b.name for b in faltan)}")
    return manifiesto, blobs


def copiar_modelo_ollama(modelo: str, origen: Path, destino: Path) -> int:
    manifiesto, blobs = ollama_model_files(modelo, origen)
    archivos: Iterable[Path] = [manifiesto, *blobs]
    total = 0
    for archivo in archivos:
        objetivo = destino / archivo.relative_to(origen)
        objetivo.parent.mkdir(parents=True, exist_ok=True)
        if not objetivo.exists() or objetivo.stat().st_size != archivo.stat().st_size:
            shutil.copy2(archivo, objetivo)
        total += archivo.stat().st_size
    return total


def descargar_paquetes(destino: Path) -> None:
    """
    Paquetes de Python (wheels) para instalar sin internet. Usa la caché de pip si puede.
    `pip wheel` y no `pip download --only-binary`: algunos (PyGetWindow, pyperclip…) solo se
    publican como código fuente; así se construyen aquí y en el equipo nuevo no hace falta compilar.
    """
    # --no-cache-dir: en este equipo Windows llegó a negar el acceso a un archivo de la caché de pip.
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "-q", "--no-cache-dir", "-r", str(PROJECT_DIR / "requirements.txt"),
         "pip", "-w", str(destino)],
        check=True,
    )


def exportar(destino_base: Path, completo: bool) -> Path:
    destino = destino_base / "JotaPe"
    if destino.exists():
        raise FileExistsError(f"{destino} ya existe: elige otra carpeta o bórrala antes.")
    print(f"📦 Copiando el proyecto a {destino}…")
    shutil.copytree(PROJECT_DIR, destino, ignore=_ignorar(completo))

    if completo:
        print("📦 Descargando paquetes de Python para instalar sin internet (usa la caché si puede)…")
        descargar_paquetes(destino / "wheelhouse")
        from config.settings import settings

        origen_ollama = Path(os.environ.get("OLLAMA_MODELS", Path.home() / ".ollama" / "models"))
        print(f"📦 Copiando el modelo de Ollama '{settings.model}'…")
        copiado = copiar_modelo_ollama(settings.model, origen_ollama, destino / "ollama-modelos")
        print(f"   {_mb(copiado)}")
        (destino / "ollama-modelos" / "MODELO.txt").write_text(settings.model, encoding="utf-8")

    print(f"\n✅ Respaldo listo: {destino} ({_mb(_tamano(destino))})")
    print("   Contiene tu memoria, tu historial y tu .env: guárdalo en un lugar privado.")
    print("   En la computadora nueva: copia la carpeta JotaPe y ejecuta dentro")
    print("   powershell -ExecutionPolicy Bypass -File instalar.ps1")
    return destino


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepara JotaPe para llevarlo a otra computadora.")
    parser.add_argument("destino", help="Carpeta donde crear el respaldo (p. ej. una USB: E:\\)")
    parser.add_argument("--completo", action="store_true",
                        help="Incluye modelos de voz, paquetes de Python y el modelo de Ollama (instalación sin internet).")
    args = parser.parse_args()
    try:
        exportar(Path(args.destino).expanduser().resolve(), args.completo)
    except (FileExistsError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        sys.exit(f"❌ {exc}")


if __name__ == "__main__":
    main()
