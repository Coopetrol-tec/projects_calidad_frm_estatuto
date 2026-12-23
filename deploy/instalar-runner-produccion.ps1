# Instala (una sola vez) el runner de GitHub Actions que despliega producción al fusionar en main.
#
# Uso (PowerShell como Administrador, en la carpeta del proyecto, con el clon actualizado):
#   git fetch origin; git checkout --detach origin/main
#   powershell -ExecutionPolicy Bypass -File deploy\instalar-runner-produccion.ps1 -Token <TOKEN>
#
# El token se genera en GitHub: Settings → Actions → Runners → New self-hosted runner (vence en
# una hora). El servicio corre con la cuenta Administrador, que es la que tiene permisos de Docker
# y la deploy key del clon; el script pide su contraseña sin mostrarla. Si esa contraseña cambia,
# hay que actualizarla también en el servicio "actions.runner.*.estatutos-prod".
param(
    [Parameter(Mandatory = $true)][string]$Token,
    [string]$RunnerDir = "C:\actions-runner-estatutos",
    [string]$Cuenta = ".\Administrador"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # con la barra de progreso, Invoke-WebRequest es muy lento
$RepoUrl = "https://github.com/Coopetrol-tec/projects_calidad_frm_estatuto"
$RunnerVersion = "2.339.1"
$RunnerSha256 = "f9db00513c1fd98332b2a58c3a4ddc9598074e90f729f465c71a3057048ec54d"
$AppDir = Split-Path $PSScriptRoot -Parent

function Fallar($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Info($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
# Ejecuta un comando nativo sin que su salida de error detenga el script; devuelve si terminó bien.
function Funciona([scriptblock]$Bloque) {
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $Bloque 2>&1 | Out-Null; return ($LASTEXITCODE -eq 0) } finally { $ErrorActionPreference = $previo }
}

# 1. Comprobaciones previas: no se cambia nada si alguna falla.
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fallar "Ejecute PowerShell como Administrador."
}
if (-not (Test-Path (Join-Path $AppDir ".env.production"))) { Fallar "No existe .env.production en $AppDir." }
if (Test-Path (Join-Path $RunnerDir ".runner")) { Fallar "Ya hay un runner configurado en $RunnerDir." }
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 https://api.github.com | Out-Null }
catch { Fallar "El servidor no alcanza https://api.github.com: el runner necesita salida HTTPS hacia GitHub." }
if (-not (Funciona { docker info })) { Fallar "Docker no responde." }
if (-not (Funciona { git -C $AppDir fetch --dry-run origin })) {
    Fallar "git fetch falla en ${AppDir}: el despliegue automático lo necesita (revise la deploy key)."
}
$previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
$cambios = git -C $AppDir status --porcelain --untracked-files=no 2>$null
$ErrorActionPreference = $previo
if ($cambios) { Fallar "Hay cambios locales sin commit en ${AppDir}: el despliegue automático no podría cambiar de versión." }

$segura = Read-Host "Contraseña de $Cuenta (para el servicio del runner)" -AsSecureString
$clave = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($segura))
if (-not $clave) { Fallar "La contraseña no puede estar vacía." }

# 2. Descargar y verificar el runner.
Info "Descargando el runner $RunnerVersion"
New-Item -ItemType Directory -Force $RunnerDir | Out-Null
$zip = Join-Path $env:TEMP "actions-runner-win-x64-$RunnerVersion.zip"
Invoke-WebRequest -UseBasicParsing -OutFile $zip `
    "https://github.com/actions/runner/releases/download/v$RunnerVersion/actions-runner-win-x64-$RunnerVersion.zip"
if ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne $RunnerSha256) {
    Remove-Item $zip -Force
    Fallar "El checksum del runner no coincide."
}
Expand-Archive $zip -DestinationPath $RunnerDir -Force
Remove-Item $zip -Force

# 3. Registrar el runner como servicio de Windows (arranca solo con el servidor).
Info "Registrando el runner estatutos-prod"
Set-Location $RunnerDir
& .\config.cmd --unattended --url $RepoUrl --token $Token --name estatutos-prod --labels estatutos-prod `
    --work _work --runasservice --windowslogonaccount $Cuenta --windowslogonpassword $clave
if ($LASTEXITCODE -ne 0) { Fallar "config.cmd falló (revise el token y la contraseña)." }

$servicio = Get-Service "actions.runner.*.estatutos-prod" -ErrorAction SilentlyContinue
if (-not $servicio -or $servicio.Status -ne "Running") { Fallar "El servicio del runner no quedó en ejecución." }
Write-Host "Servicio $($servicio.Name): $($servicio.Status)"

# 4. Hook que rechaza cualquier trabajo distinto del despliegue de main (reinicia el servicio).
& (Join-Path $PSScriptRoot "configurar-runner-produccion.ps1") -RunnerDir $RunnerDir
if ($LASTEXITCODE -ne 0) { Fallar "No se pudo instalar el hook de validación del runner." }
Info "Runner instalado. En GitHub (Settings → Actions → Runners) debe aparecer estatutos-prod como Idle."
