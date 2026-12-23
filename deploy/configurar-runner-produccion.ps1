# Instala en el runner de producción (estatutos-prod) el hook que valida cada trabajo antes de
# ejecutarlo: solo admite el despliegue de producción del workflow ci.yml disparado por un push a
# main de este repositorio. Se puede repetir sin efectos adicionales.
#
# Uso (PowerShell como Administrador, en la carpeta del proyecto, con el clon actualizado y sin
# un despliegue en curso):
#   powershell -ExecutionPolicy Bypass -File deploy\configurar-runner-produccion.ps1
param(
    [string]$RunnerDir = "C:\actions-runner-estatutos",
    [string]$HookDir = "C:\ProgramData\EstatutosRunner"
)

$ErrorActionPreference = "Stop"
function Fallar($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Info($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

# 1. Comprobaciones previas: no se cambia nada si alguna falla.
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fallar "Ejecute PowerShell como Administrador."
}
$origen = Join-Path $PSScriptRoot "validar-trabajo-produccion.ps1"
if (-not (Test-Path $origen)) { Fallar "Falta $origen (actualice el clon)." }
$errores = $null
[System.Management.Automation.Language.Parser]::ParseFile($origen, [ref]$null, [ref]$errores) | Out-Null
if ($errores) { Fallar "validar-trabajo-produccion.ps1 tiene errores de sintaxis." }
if (-not (Test-Path (Join-Path $RunnerDir ".runner"))) { Fallar "No hay un runner configurado en $RunnerDir." }
$servicio = Get-Service "actions.runner.*.estatutos-prod" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $servicio) { Fallar "No existe el servicio del runner estatutos-prod." }
$trabajando = Get-Process Runner.Worker -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith($RunnerDir, [StringComparison]::OrdinalIgnoreCase) }
if ($trabajando) { Fallar "El runner está ejecutando un trabajo; espere a que termine y repita." }

# 2. Carpeta del hook: escritura solo para SYSTEM y administradores; lectura para los usuarios.
#    Se usan SID para no depender del idioma de Windows (Administradores / Administrators).
Info "Instalando el hook en $HookDir"
New-Item -ItemType Directory -Force $HookDir | Out-Null
$acl = New-Object System.Security.AccessControl.DirectorySecurity
$acl.SetAccessRuleProtection($true, $false)
$permisos = [ordered]@{ "S-1-5-18" = "FullControl"; "S-1-5-32-544" = "FullControl"; "S-1-5-32-545" = "ReadAndExecute" }
foreach ($sid in $permisos.Keys) {
    $cuenta = New-Object System.Security.Principal.SecurityIdentifier($sid)
    $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
        $cuenta, $permisos[$sid], "ContainerInherit,ObjectInherit", "None", "Allow")))
}
$acl.SetOwner((New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-544")))
Set-Acl -Path $HookDir -AclObject $acl
$hook = Join-Path $HookDir "validar-trabajo.ps1"
Copy-Item $origen $hook -Force

# 3. Registrar el hook en el .env del runner (se conservan las demás variables).
$envFile = Join-Path $RunnerDir ".env"
$lineas = @()
if (Test-Path $envFile) {
    $lineas = @(Get-Content $envFile | Where-Object { $_ -and $_ -notmatch '^ACTIONS_RUNNER_HOOK_JOB_STARTED=' })
}
$lineas += "ACTIONS_RUNNER_HOOK_JOB_STARTED=$hook"
[IO.File]::WriteAllLines($envFile, [string[]]$lineas, (New-Object Text.UTF8Encoding($false)))

# 4. El runner lee su .env al iniciar.
Info "Reiniciando $($servicio.Name)"
Restart-Service -Name $servicio.Name
Start-Sleep -Seconds 5
if ((Get-Service -Name $servicio.Name).Status -ne "Running") { Fallar "El servicio $($servicio.Name) no quedó en ejecución." }

Write-Host "Hook de validación: $hook"
Info "Listo. El próximo despliegue mostrará 'trabajo admitido' en el paso Set up runner."
