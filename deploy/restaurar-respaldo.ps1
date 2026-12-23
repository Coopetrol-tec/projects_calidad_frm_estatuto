# Descifra un respaldo diario (.dump.enc) y comprueba que pg_restore lo lee. No modifica ninguna
# base: imprime el comando para restaurarlo, que se ejecuta a mano y con cuidado (reemplaza datos).
#
# Uso (PowerShell como Administrador):
#   powershell -ExecutionPolicy Bypass -File deploy\restaurar-respaldo.ps1 -Archivo <ruta\produccion_AAAAMMDD_HHMMSS.dump.enc>
# Opciones:
#   -Salida <ruta.dump>   dónde dejar el respaldo descifrado (por defecto, junto al cifrado)
#   -Clave <ruta>         archivo con la clave (por defecto C:\ProgramData\EstatutosRespaldo\clave.txt;
#                         en otro servidor, la copia guardada por TI)
# El archivo descifrado contiene datos personales: bórrelo en cuanto termine la restauración.
param(
    [Parameter(Mandatory = $true)][string]$Archivo,
    [string]$Salida = "",
    [string]$Clave = "C:\ProgramData\EstatutosRespaldo\clave.txt"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "respaldo-comun.ps1")
function Fallar($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Info($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

if (-not (Test-Path $Archivo)) { Fallar "No existe $Archivo." }
if (-not $Salida) { $Salida = $Archivo -replace '\.enc$', '' }
if ($Salida -eq $Archivo) { Fallar "Indique -Salida: el archivo no termina en .enc." }
if (Test-Path $Salida) { Fallar "Ya existe $Salida; bórrelo o indique otra -Salida." }

try {
    Unprotect-Respaldo $Archivo $Salida (Read-ClaveRespaldo $Clave)
} catch {
    Fallar $_.Exception.Message
}
Info "Respaldo descifrado: $Salida"

$pgRestore = Find-HerramientaPg "pg_restore"
if ($pgRestore) {
    Invoke-Nativo { & $pgRestore --list $Salida | Out-Null }
    if ($LASTEXITCODE -ne 0) { Fallar "pg_restore no pudo leer $Salida." }
    Info "pg_restore lee el respaldo completo."
    Write-Host ""
    Write-Host "Para restaurarlo (REEMPLAZA los datos de la base indicada; detenga antes el contenedor):"
    Write-Host "  `$env:PGPASSWORD = '<contraseña>'"
    Write-Host "  & '$pgRestore' --clean --if-exists --no-owner --dbname=postgresql://<usuario>@<host>:<puerto>/<base> '$Salida'"
    Write-Host "  Remove-Item Env:PGPASSWORD; Remove-Item '$Salida'"
} else {
    Write-Host "pg_restore no está en este equipo: copie $Salida a un servidor con PostgreSQL para restaurarlo."
}
