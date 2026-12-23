# Respaldo diario cifrado de las bases PostgreSQL de producción (estatutos y empleados).
#
# Lo ejecuta la tarea programada "Estatutos - respaldo diario" (ver deploy\programar-respaldo.ps1,
# que copia este script a C:\ProgramData\EstatutosRespaldo\bin). Manual, como Administrador:
#   powershell -ExecutionPolicy Bypass -File deploy\respaldo-diario.ps1 -Destino \\servidor\respaldos\estatutos
#
# Por cada instancia con archivo de variables (.env.production, .env.empleados) en PostgreSQL:
#   1. pg_dump en formato custom (comprimido); la contraseña va en PGPASSWORD, no en la línea de comandos.
#   2. Cifra el respaldo con la clave de C:\ProgramData\EstatutosRespaldo\clave.txt (ver respaldo-comun.ps1).
#   3. Comprueba que el archivo cifrado se descifra idéntico y que pg_restore lo lee.
#   4. Lo guarda en C:\ProgramData\EstatutosRespaldo\diarios y lo copia a -Destino (fuera del servidor).
#   5. Borra en ambos lugares los respaldos cifrados de más de -Dias días.
# Termina con código 1 si algo falla, para que la tarea programada lo muestre como error.
param(
    [string]$AppDir = (Split-Path $PSScriptRoot -Parent),
    [string]$Destino = "",
    [switch]$SoloLocal,
    [int]$Dias = 30,
    [string]$Base = "C:\ProgramData\EstatutosRespaldo"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "respaldo-comun.ps1")

$Locales = Join-Path $Base "diarios"
$Temporal = Join-Path $Base "tmp"
$Logs = Join-Path $Base "logs"
$Instancias = [ordered]@{ produccion = ".env.production"; empleados = ".env.empleados" }

New-Item -ItemType Directory -Force $Locales, $Temporal, $Logs | Out-Null
Start-Transcript -Path (Join-Path $Logs ("respaldo_{0:yyyyMM}.log" -f (Get-Date))) -Append | Out-Null
$fallas = 0
function Falla($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; $script:fallas++ }
function Info($msg) { Write-Host ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg) }

try {
    if (-not $Destino -and -not $SoloLocal) { throw "Indique -Destino (carpeta fuera del servidor) o -SoloLocal." }
    if ($Destino -and -not (Test-Path $Destino)) { throw "No se alcanza el destino $Destino con la cuenta $env:USERNAME." }
    $secreto = Read-ClaveRespaldo (Join-Path $Base "clave.txt")
    $pgDump = Find-HerramientaPg "pg_dump"
    $pgRestore = Find-HerramientaPg "pg_restore"
    if (-not $pgDump -or -not $pgRestore) { throw "No se encontraron pg_dump y pg_restore en el servidor." }
    $fecha = Get-Date -Format "yyyyMMdd_HHmmss"
    $hechos = 0

    foreach ($instancia in $Instancias.Keys) {
        $envFile = Join-Path $AppDir $Instancias[$instancia]
        if (-not (Test-Path $envFile)) { continue }
        if ((Get-ValorEnv $envFile "DB_ENGINE") -notmatch '^postgres') { Info "$instancia no usa PostgreSQL; se omite."; continue }
        $plano = Join-Path $Temporal "${instancia}_$fecha.dump"
        $prueba = Join-Path $Temporal "${instancia}_${fecha}_prueba.dump"
        $cifrado = Join-Path $Locales "${instancia}_$fecha.dump.enc"
        try {
            $conexion = Get-ConexionPg (Get-ValorEnv $envFile "DATABASE_URL")
            Info "Respaldando $instancia"
            $env:PGPASSWORD = $conexion.Clave
            try {
                Invoke-Nativo { & $pgDump --format=custom "--dbname=$($conexion.Url)" "--file=$plano" }
                if ($LASTEXITCODE -ne 0) { throw "pg_dump falló (código $LASTEXITCODE)." }
            } finally { Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue }

            Protect-Respaldo $plano $cifrado $secreto
            Unprotect-Respaldo $cifrado $prueba $secreto
            if ((Get-FileHash $plano).Hash -ne (Get-FileHash $prueba).Hash) { throw "El respaldo descifrado no coincide con el original." }
            Invoke-Nativo { & $pgRestore --list $prueba | Out-Null }
            if ($LASTEXITCODE -ne 0) { throw "pg_restore no pudo leer el respaldo." }
            Info ("  {0} ({1:N1} MB) verificado" -f $cifrado, ((Get-Item $cifrado).Length / 1MB))

            if ($Destino) {
                $carpeta = Join-Path $Destino $instancia
                New-Item -ItemType Directory -Force $carpeta | Out-Null
                $copia = Join-Path $carpeta (Split-Path $cifrado -Leaf)
                Copy-Item $cifrado $copia -Force
                if ((Get-FileHash $copia).Hash -ne (Get-FileHash $cifrado).Hash) { throw "La copia en $carpeta no coincide." }
                Info "  copiado a $carpeta"
            }
            $hechos++
        } catch {
            Falla "${instancia}: $($_.Exception.Message)"
            if (Test-Path $cifrado) { Remove-Item $cifrado -Force }
        } finally {
            Remove-Item $plano, $prueba -Force -ErrorAction SilentlyContinue
        }
    }
    if ($hechos -eq 0 -and $fallas -eq 0) { throw "No hay instancias en PostgreSQL con archivo .env en $AppDir." }

    # Retención: solo archivos con el nombre de este script (<instancia>_<fecha>.dump.enc).
    $limite = (Get-Date).AddDays(-$Dias)
    $carpetas = @($Locales)
    if ($Destino) { $carpetas += $Instancias.Keys | ForEach-Object { Join-Path $Destino $_ } }
    foreach ($carpeta in $carpetas) {
        if (-not (Test-Path $carpeta)) { continue }
        Get-ChildItem $carpeta -Filter "*.dump.enc" |
            Where-Object { $_.Name -match '^[a-z]+_\d{8}_\d{6}\.dump\.enc$' -and $_.LastWriteTime -lt $limite } |
            ForEach-Object { Remove-Item $_.FullName -Force; Info "  eliminado por antigüedad: $($_.FullName)" }
    }
} catch {
    Falla $_.Exception.Message
} finally {
    Info ("Fin del respaldo: {0}" -f $(if ($fallas) { "$fallas error(es)" } else { "correcto" }))
    Stop-Transcript | Out-Null
}
exit ([int]($fallas -gt 0))
