# Programa el respaldo diario cifrado de las bases de producción (tarea "Estatutos - respaldo diario").
#
# Uso (PowerShell como Administrador, en la carpeta del proyecto):
#   powershell -ExecutionPolicy Bypass -File deploy\programar-respaldo.ps1 -Destino \\servidor\respaldos\estatutos
# Opciones:
#   -Hora 01:30        hora diaria de ejecución (por defecto 01:30)
#   -Cuenta .\usuario  cuenta de la tarea si SYSTEM no tiene acceso a -Destino (pide su contraseña;
#                      debe ser administradora del servidor)
#   -SoloLocal         sin copia externa (no cumple el respaldo fuera del servidor; solo transitorio)
#   -Dias 30           días que se conservan los respaldos
#
# Qué hace (se puede repetir para cambiar las opciones):
#   1. Crea C:\ProgramData\EstatutosRespaldo con acceso solo para SYSTEM y administradores.
#   2. Copia allí respaldo-diario.ps1 y respaldo-comun.ps1 (así la tarea no depende de la versión
#      del clon que esté desplegada).
#   3. Crea la clave de cifrado si no existe. GUARDE UNA COPIA DE ELLA FUERA DEL SERVIDOR (gestor de
#      contraseñas de TI): sin la clave, los respaldos no se pueden restaurar.
#   4. Ejecuta un respaldo de prueba y, si funciona, registra la tarea diaria.
param(
    [string]$Destino = "",
    [switch]$SoloLocal,
    [string]$Hora = "01:30",
    [string]$Cuenta = "",
    [int]$Dias = 30
)

$ErrorActionPreference = "Stop"
$Base = "C:\ProgramData\EstatutosRespaldo"
$Tarea = "Estatutos - respaldo diario"
$AppDir = Split-Path $PSScriptRoot -Parent
. (Join-Path $PSScriptRoot "respaldo-comun.ps1")

function Fallar($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Aviso($msg) { Write-Host "AVISO: $msg" -ForegroundColor Yellow }
function Info($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

# 1. Comprobaciones previas: no se cambia nada si alguna falla.
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Fallar "Ejecute PowerShell como Administrador." }
if (-not $Destino -and -not $SoloLocal) { Fallar "Indique -Destino (carpeta compartida fuera del servidor) o, solo de forma transitoria, -SoloLocal." }
if ($Destino -and $Destino -notmatch '^\\\\') { Aviso "$Destino no es una carpeta de red: el respaldo debe quedar fuera de este servidor." }
if ($Destino -and -not (Test-Path $Destino)) { Fallar "No se alcanza $Destino desde esta sesión." }
if ($Hora -notmatch '^([01]\d|2[0-3]):[0-5]\d$') { Fallar "La hora debe tener el formato HH:mm (p. ej. 01:30)." }
if (-not (Find-HerramientaPg "pg_dump") -or -not (Find-HerramientaPg "pg_restore")) { Fallar "No se encontraron pg_dump y pg_restore." }
foreach ($f in "respaldo-diario.ps1", "respaldo-comun.ps1") {
    $errores = $null
    [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $f), [ref]$null, [ref]$errores) | Out-Null
    if ($errores) { Fallar "$f tiene errores de sintaxis." }
}
$clave = $null
if ($Cuenta) {
    $segura = Read-Host "Contraseña de $Cuenta (para la tarea programada)" -AsSecureString
    $clave = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($segura))
    if (-not $clave) { Fallar "La contraseña no puede estar vacía." }
}

# 2. Carpeta privada y scripts.
Info "Preparando $Base"
Set-CarpetaPrivada $Base
$bin = Join-Path $Base "bin"
New-Item -ItemType Directory -Force $bin | Out-Null
Copy-Item (Join-Path $PSScriptRoot "respaldo-diario.ps1"), (Join-Path $PSScriptRoot "respaldo-comun.ps1") $bin -Force

# 3. Clave de cifrado (48 bytes aleatorios en Base64).
$archivoClave = Join-Path $Base "clave.txt"
if (-not (Test-Path $archivoClave)) {
    $bytes = New-Object byte[] 48
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    [IO.File]::WriteAllText($archivoClave, [Convert]::ToBase64String($bytes), (New-Object Text.UTF8Encoding($false)))
    Aviso "Se creó la clave de cifrado $archivoClave. Guarde una copia fuera del servidor; sin ella no se puede restaurar."
}

# 4. Respaldo de prueba con las mismas opciones de la tarea.
$argumentos = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$bin\respaldo-diario.ps1`"",
                "-AppDir", "`"$AppDir`"", "-Dias", "$Dias")
if ($Destino) { $argumentos += @("-Destino", "`"$Destino`"") } else { $argumentos += "-SoloLocal" }
Info "Respaldo de prueba"
$proceso = Start-Process powershell.exe -ArgumentList $argumentos -Wait -PassThru -NoNewWindow
if ($proceso.ExitCode -ne 0) { Fallar "El respaldo de prueba falló; revise $Base\logs. No se programó la tarea." }

# 5. Tarea diaria.
$accion = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ($argumentos -join " ")
$disparador = New-ScheduledTaskTrigger -Daily -At $Hora
$opciones = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
if ($Cuenta) {
    Register-ScheduledTask -TaskName $Tarea -Action $accion -Trigger $disparador -Settings $opciones `
        -User $Cuenta -Password $clave -RunLevel Highest -Force | Out-Null
} else {
    $quien = New-ScheduledTaskPrincipal -UserId "S-1-5-18" -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName $Tarea -Action $accion -Trigger $disparador -Settings $opciones `
        -Principal $quien -Force | Out-Null
}
$registrada = Get-ScheduledTask -TaskName $Tarea
Info "Tarea '$Tarea' programada a las $Hora ($($registrada.Principal.UserId))."
if ($SoloLocal) { Aviso "Los respaldos quedan solo en este servidor: programe de nuevo con -Destino cuando haya carpeta externa." }
if (-not $Cuenta -and $Destino) {
    Aviso "La tarea corre como SYSTEM: la carpeta $Destino debe dar escritura a la cuenta de equipo de este servidor; si no, use -Cuenta."
}
Write-Host "Probar la tarea ahora:  Start-ScheduledTask -TaskName '$Tarea'   (resultado en $Base\logs)"
