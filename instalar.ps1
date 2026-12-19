<#
  Instala la skill "sicop-cotizaciones" para Claude en esta computadora (Windows).

  Uso (PowerShell, dentro de la carpeta del repo):
      powershell -ExecutionPolicy Bypass -File .\instalar.ps1

  Que hace:
    1. Verifica Python 3.10+ e instala reportlab (PDFs).
    2. Copia la skill a %USERPROFILE%\.claude\skills\sicop-cotizaciones (reemplaza solo el codigo).
    3. Crea la carpeta de datos %USERPROFILE%\SICOP (configuracion, base de datos, PDFs, informes, respaldos)
       con los atajos sicop.cmd y "Abrir panel SICOP.cmd". Nunca borra datos existentes.
    4. Pide usuario y contrasena del panel (se guarda solo un hash). Omitir con -SinPassword.

  Los Programados (tareas automaticas) se crean desde Claude: escriba en Claude "Configura los Programados de SICOP".
  Archivo solo ASCII a proposito: Windows PowerShell 5.1 lee los .ps1 sin BOM como ANSI.
#>
param(
    [switch]$SinPassword
)
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$Origen = Join-Path $Repo 'skills\sicop-cotizaciones'
$Destino = Join-Path $env:USERPROFILE '.claude\skills\sicop-cotizaciones'

function Write-Paso($texto) { Write-Host ""; Write-Host "== $texto" -ForegroundColor Cyan }

if (-not (Test-Path (Join-Path $Origen 'SKILL.md'))) {
    Write-Host "No se encuentra $Origen. Ejecute este script desde la carpeta del repo." -ForegroundColor Red
    exit 1
}

# 1. Python ---------------------------------------------------------------
Write-Paso "1/4 Python"
$py = $null
# PATH first; then the usual install folders (a Python installed a moment ago is not on this window's PATH yet).
$candidatos = @('python', 'py')
$candidatos += @(Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | ForEach-Object { $_.FullName })
foreach ($candidato in $candidatos) {
    try {
        $version = & $candidato --version 2>&1
        if ($LASTEXITCODE -eq 0 -and "$version" -match 'Python 3\.(\d+)') {
            if ([int]$Matches[1] -ge 10) { $py = $candidato; break }
        }
    } catch { }
}
if (-not $py) {
    Write-Host 'Falta Python 3.10 o superior. Instalelo (winget install -e --id Python.Python.3.12, o desde python.org marcando "Add python.exe to PATH") y vuelva a ejecutar este script.' -ForegroundColor Red
    exit 1
}
Write-Host "Usando: $(& $py --version 2>&1)"
& $py -m pip install --user --quiet --upgrade reportlab
if ($LASTEXITCODE -ne 0) { Write-Host "No se pudo instalar reportlab." -ForegroundColor Red; exit 1 }

# 2. Skill ------------------------------------------------------------------
Write-Paso "2/4 Skill sicop-cotizaciones"
if (Test-Path $Destino) {
    if (Test-Path (Join-Path $Destino 'config\config.json')) {
        Write-Host "La carpeta $Destino tiene datos propios (config). No se reemplaza; mueva esos datos a $env:USERPROFILE\SICOP primero." -ForegroundColor Red
        exit 1
    }
    Remove-Item -Recurse -Force $Destino
}
New-Item -ItemType Directory -Force -Path (Split-Path $Destino) | Out-Null
Copy-Item -Recurse -Path $Origen -Destination $Destino
Get-ChildItem -Path $Destino -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
Write-Host "Skill instalada en $Destino"

# 3. Datos ------------------------------------------------------------------
Write-Paso "3/4 Carpeta de datos"
$sicop = Join-Path $Destino 'scripts\sicop.py'
& $py $sicop init
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo 'init'." -ForegroundColor Red; exit 1 }

# 4. Acceso al panel --------------------------------------------------------
Write-Paso "4/4 Usuario del panel"
$datos = if ($env:SICOP_HOME) { $env:SICOP_HOME } else { Join-Path $env:USERPROFILE 'SICOP' }
if (Test-Path (Join-Path $datos 'data\panel_auth.json')) {
    Write-Host "El panel ya tiene usuario (para cambiarlo: $datos\sicop.cmd set-password)."
} elseif ($SinPassword) {
    Write-Host "Pendiente: ejecute  & `"$datos\sicop.cmd`" set-password" -ForegroundColor Yellow
} else {
    & $py $sicop set-password
}

Write-Paso "Verificacion"
& $py $sicop selftest

Write-Host ""
Write-Host "Listo. Siguiente paso:" -ForegroundColor Green
Write-Host "  En la app de Claude (pestana Code) escriba:  Configura los Programados de SICOP"
Write-Host "  Claude completa los datos de la empresa con usted y crea las 2 tareas automaticas."
Write-Host "  Panel: $datos\Abrir panel SICOP.cmd  ->  http://127.0.0.1:8787"
