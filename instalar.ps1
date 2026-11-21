# Instala JotaPe en esta computadora (nueva o la misma tras formatear).
#
#   powershell -ExecutionPolicy Bypass -File instalar.ps1            # instalar
#   powershell -ExecutionPolicy Bypass -File instalar.ps1 -Inicio    # y que arranque al iniciar sesión
#
# Usa lo que encuentre junto a este archivo (lo deja migrar.py --completo) y solo descarga lo que falte:
#   wheelhouse\       paquetes de Python  -> instala sin internet
#   models\           Whisper, voz Piper y tiktoken
#   ollama-modelos\   el modelo de Ollama -> se copia a la carpeta de modelos de Ollama
# Requisitos previos: Python 3.11+ (probado con 3.14) y Ollama instalados.
param([switch]$Inicio)

$ErrorActionPreference = "Stop"
$proyecto = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $proyecto
function Paso($texto) { Write-Host "`n▶ $texto" -ForegroundColor Cyan }
function Aviso($texto) { Write-Host "  ⚠ $texto" -ForegroundColor Yellow }

# 1. Python ------------------------------------------------------------------
Paso "Python"
$python = $null
foreach ($candidato in @(@("py", "-3.14"), @("py", "-3.13"), @("py", "-3.12"), @("py", "-3.11"), @("python"))) {
    try {
        $version = & $candidato[0] $candidato[1..9] -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and [version]$version -ge [version]"3.11") { $python = $candidato; break }
    } catch { }
}
if (-not $python) {
    Write-Error "No encuentro Python 3.11 o más nuevo. Instálalo (python.org) marcando 'Add to PATH' y vuelve a ejecutar."
}
Write-Host "  Python $version"

# 2. Entorno virtual y paquetes ------------------------------------------------
Paso "Entorno virtual y paquetes"
if (-not (Test-Path "venv\Scripts\python.exe")) { & $python[0] $python[1..9] -m venv venv }
$venv = Join-Path $proyecto "venv\Scripts\python.exe"
if (Test-Path "wheelhouse") {
    Write-Host "  Instalando desde wheelhouse\ (sin internet)"
    & $venv -m pip install -q --no-index --find-links wheelhouse --upgrade pip
    & $venv -m pip install -q --no-index --find-links wheelhouse -r requirements.txt
} else {
    & $venv -m pip install -q --upgrade pip
    & $venv -m pip install -q -r requirements.txt
}
if ($LASTEXITCODE -ne 0) { Write-Error "Falló la instalación de paquetes." }

# 3. Configuración -------------------------------------------------------------
Paso "Configuración"
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "  Creado .env desde .env.example" }
else { Write-Host "  .env ya existe (se conserva)" }
New-Item -ItemType Directory -Force "data" | Out-Null
if (-not (Test-Path "data\rutinas.json")) { Copy-Item "rutinas.example.json" "data\rutinas.json" }

# 4. Modelos de voz --------------------------------------------------------------
Paso "Modelos de voz"
if ((Test-Path "models\whisper-small\model.bin") -and (Test-Path "models\whisper-base\model.bin") -and (Test-Path "models\voz\*.onnx")) {
    Write-Host "  Ya están en models\"
} else {
    try { & $venv descargar_modelos.py } catch { Aviso "No se pudieron descargar (¿sin internet?). Copia la carpeta models de tu respaldo." }
}

# 5. Ollama y su modelo ------------------------------------------------------------
Paso "Ollama"
$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollama) {
    Aviso "Ollama no está instalado: descárgalo de https://ollama.com/download (o usa el instalador de tu respaldo) y vuelve a ejecutar."
} else {
    $modelo = (Get-Content ".env" | Where-Object { $_ -match '^\s*MODEL\s*=' } | Select-Object -First 1) -replace '^\s*MODEL\s*=\s*', ''
    if (-not $modelo) { $modelo = "qwen3:4b-instruct" }
    if (Test-Path "ollama-modelos\manifests") {
        $destinoModelos = if ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { Join-Path $env:USERPROFILE ".ollama\models" }
        Write-Host "  Copiando el modelo del respaldo a $destinoModelos"
        New-Item -ItemType Directory -Force $destinoModelos | Out-Null
        Copy-Item "ollama-modelos\manifests", "ollama-modelos\blobs" $destinoModelos -Recurse -Force
    }
    $lista = (& ollama list) -join "`n"
    if ($lista -match [regex]::Escape($modelo)) { Write-Host "  Modelo $modelo listo" }
    else {
        Write-Host "  Descargando $modelo (necesita internet)…"
        & ollama pull $modelo
        if ($LASTEXITCODE -ne 0) { Aviso "No se pudo descargar $modelo. Sin internet, usa un respaldo hecho con migrar.py --completo." }
    }
}

# 6. Arranque con Windows (opcional) -------------------------------------------------
if ($Inicio) { Paso "Arranque con Windows"; & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $proyecto "instalar_inicio.ps1") }

# 7. Diagnóstico ------------------------------------------------------------------
Paso "Diagnóstico"
& $venv main.py --diagnostico
Write-Host "Ajusta ALLOWED_DIRS en .env si las carpetas de este equipo son otras." -ForegroundColor Gray
