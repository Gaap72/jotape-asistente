# Crea (o quita) el acceso directo para que JotaPe arranque en segundo plano al iniciar sesión.
#
#   powershell -ExecutionPolicy Bypass -File instalar_inicio.ps1            # instalar
#   powershell -ExecutionPolicy Bypass -File instalar_inicio.ps1 -Quitar    # desinstalar
#
# Solo crea/borra "JotaPe.lnk" en tu carpeta de Inicio (shell:startup); no toca nada más.
param([switch]$Quitar)

$proyecto = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw  = Join-Path $proyecto "venv\Scripts\pythonw.exe"
$lanzador = Join-Path $proyecto "JotaPe.pyw"
$inicio   = [Environment]::GetFolderPath("Startup")
$acceso   = Join-Path $inicio "JotaPe.lnk"

if ($Quitar) {
    if (Test-Path $acceso) { Remove-Item $acceso; Write-Host "Quitado: JotaPe ya no arrancará al iniciar sesión." }
    else { Write-Host "No estaba instalado." }
    exit 0
}

if (-not (Test-Path $pythonw)) { Write-Error "No encuentro $pythonw (¿creaste el venv?)"; exit 1 }

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($acceso)
$lnk.TargetPath = $pythonw
$lnk.Arguments = "`"$lanzador`""
$lnk.WorkingDirectory = $proyecto
$lnk.Description = "JotaPe: asistente de voz en segundo plano"
$lnk.Save()
Write-Host "Listo: JotaPe arrancará al iniciar sesión ($acceso)."
Write-Host "Para arrancarlo ahora sin reiniciar: doble clic en JotaPe.pyw"
