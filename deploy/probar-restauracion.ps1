# Prueba de restauración de los respaldos cifrados (plan de remediación, punto 2.2).
#
# Restaura un respaldo diario (.dump.enc) en una base TEMPORAL del mismo PostgreSQL, compara el
# número de filas de cada tabla con la base de origen, borra la base temporal y el archivo
# descifrado, y deja un acta con los tiempos en C:\ProgramData\EstatutosRespaldo\actas.
# No modifica la base de la aplicación ni detiene el contenedor.
#
# Uso (PowerShell como Administrador, desde la carpeta del proyecto):
#   powershell -ExecutionPolicy Bypass -File deploy\probar-restauracion.ps1 -RespaldoNuevo
# Opciones:
#   -RespaldoNuevo            toma antes un respaldo cifrado nuevo (respaldo-diario.ps1 -SoloLocal):
#                             así los conteos se comparan con el origen casi en el mismo momento.
#                             Sin esta opción se usa el respaldo más reciente de la instancia.
#   -Instancia empleados      prueba la base de empleados (por defecto, produccion)
#   -Archivo <ruta.dump.enc>  un respaldo concreto
#   -UsuarioAdmin postgres    usuario de PostgreSQL que puede crear y borrar bases (pide la contraseña)
#   -Servidor / -Puerto       dirección por la que entra el usuario administrador. Por defecto, la de
#                             DATABASE_URL; si es de este mismo servidor (p. ej. la IP del adaptador de
#                             Docker), 127.0.0.1, porque pg_hba.conf suele admitir a postgres solo ahí.
param(
    [ValidateSet("produccion", "empleados")][string]$Instancia = "produccion",
    [string]$AppDir = (Split-Path $PSScriptRoot -Parent),
    [string]$Archivo = "",
    [switch]$RespaldoNuevo,
    [string]$UsuarioAdmin = "postgres",
    [string]$Servidor = "",
    [int]$Puerto = 0,
    [string]$Base = "C:\ProgramData\EstatutosRespaldo"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "respaldo-comun.ps1")
function Fallar($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Info($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

$envFile = Join-Path $AppDir $(if ($Instancia -eq "empleados") { ".env.empleados" } else { ".env.production" })
if (-not (Test-Path $envFile)) { Fallar "No existe $envFile." }
if ((Get-ValorEnv $envFile "DB_ENGINE") -notmatch '^postgres') { Fallar "$Instancia no usa PostgreSQL." }
try { $origen = Get-DestinoPg (Get-ValorEnv $envFile "DATABASE_URL") } catch { Fallar $_.Exception.Message }
if (-not $Servidor) {
    $Servidor = if (Test-DireccionLocal $origen.Servidor) { "127.0.0.1" } else { $origen.Servidor }
}
if (-not $Puerto) { $Puerto = $origen.Puerto }
$psql = Find-HerramientaPg "psql"
$pgRestore = Find-HerramientaPg "pg_restore"
if (-not $psql -or -not $pgRestore) { Fallar "No se encontraron psql y pg_restore en el servidor." }

if ($RespaldoNuevo) {
    Info "Tomando un respaldo cifrado nuevo"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "respaldo-diario.ps1") -AppDir $AppDir -SoloLocal -Base $Base
    if ($LASTEXITCODE -ne 0) { Fallar "El respaldo nuevo falló (revise $Base\logs)." }
}
if (-not $Archivo) {
    $Archivo = Get-ChildItem (Join-Path $Base "diarios") -Filter "${Instancia}_*.dump.enc" -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
    if (-not $Archivo) { Fallar "No hay respaldos de $Instancia en $Base\diarios." }
}
if (-not (Test-Path $Archivo)) { Fallar "No existe $Archivo." }
$respaldo = Get-Item $Archivo

$seguro = Read-Host "Contraseña de $UsuarioAdmin en PostgreSQL ($Servidor`:$Puerto)" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($seguro)
try { $claveAdmin = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }

$fecha = Get-Date -Format "yyyyMMdd_HHmmss"
$temporal = "estatutos_prueba_restauracion_$fecha"
$carpetaTmp = Join-Path $Base "tmp"
$plano = Join-Path $carpetaTmp "restauracion_${Instancia}_$fecha.dump"
$actas = Join-Path $Base "actas"
if (-not (Test-Path $actas)) { Set-CarpetaPrivada $actas }
New-Item -ItemType Directory -Force $carpetaTmp | Out-Null
$conexion = @("-h", $Servidor, "-p", "$Puerto", "-U", $UsuarioAdmin)

# Ejecuta una consulta y devuelve las filas (columnas separadas por "|").
function Invoke-Psql([string]$BaseDatos, [string]$Sql) {
    $salida = Invoke-Nativo { & $psql @conexion -d $BaseDatos -X -q -t -A -F "|" -v ON_ERROR_STOP=1 -c $Sql 2>&1 }
    if ($LASTEXITCODE -ne 0) { throw "psql falló en ${BaseDatos}: $($salida -join ' ')" }
    @($salida | ForEach-Object { "$_" } | Where-Object { $_ -ne "" })
}
function Get-Conteos([string]$BaseDatos) {
    $tablas = Invoke-Psql $BaseDatos "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY 1"
    $conteos = [ordered]@{}
    if (-not $tablas) { return $conteos }
    $sql = ($tablas | ForEach-Object { "SELECT '$_', COUNT(*) FROM public.""$_""" }) -join " UNION ALL "
    foreach ($fila in Invoke-Psql $BaseDatos $sql) {
        $partes = $fila -split "\|"
        $conteos[$partes[0]] = [long]$partes[1]
    }
    $conteos
}

$tiempos = [ordered]@{}
$reloj = [Diagnostics.Stopwatch]::StartNew()
$creada = $false
$erroresRestore = ""
$resultado = "FALLIDA"
$detalleFalla = ""
$env:PGPASSWORD = $claveAdmin
try {
    Info "Descifrando $($respaldo.Name)"
    $t = [Diagnostics.Stopwatch]::StartNew()
    Unprotect-Respaldo $respaldo.FullName $plano (Read-ClaveRespaldo (Join-Path $Base "clave.txt"))
    $tiempos["Descifrado"] = $t.Elapsed

    Info "Creando la base temporal $temporal"
    Invoke-Psql "postgres" "CREATE DATABASE $temporal" | Out-Null
    $creada = $true

    Info "Restaurando (puede tardar unos minutos)"
    $t = [Diagnostics.Stopwatch]::StartNew()
    $salida = Invoke-Nativo { & $pgRestore @conexion --no-owner --no-privileges -d $temporal $plano 2>&1 }
    $tiempos["Restauración"] = $t.Elapsed
    if ($LASTEXITCODE -ne 0) {
        $erroresRestore = (($salida | ForEach-Object { "$_" }) | Select-Object -Last 5) -join " / "
        Write-Host "AVISO: pg_restore terminó con errores: $erroresRestore" -ForegroundColor Yellow
    }

    Info "Comparando conteos con la base de origen ($($origen.Base))"
    $t = [Diagnostics.Stopwatch]::StartNew()
    $restaurados = Get-Conteos $temporal
    $actuales = Get-Conteos $origen.Base
    $tiempos["Conteo"] = $t.Elapsed
    if ($restaurados.Count -eq 0) { throw "La base restaurada no tiene tablas." }
    $resultado = "CORRECTA"
} catch {
    $detalleFalla = $_.Exception.Message
    Write-Host "ERROR: $detalleFalla" -ForegroundColor Red
} finally {
    if ($creada) {
        try { Invoke-Psql "postgres" "DROP DATABASE IF EXISTS $temporal" | Out-Null; Info "Base temporal borrada." }
        catch { Write-Host "ATENCIÓN: no se pudo borrar la base temporal ${temporal}: bórrela a mano." -ForegroundColor Red }
    }
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    $claveAdmin = $null
    Remove-Item $plano -Force -ErrorAction SilentlyContinue
}
$tiempos["Total"] = $reloj.Elapsed

# Acta (sin datos personales: solo nombres de tablas, conteos y tiempos).
$filas = @()
$diferencias = 0
if ($resultado -eq "CORRECTA") {
    $nombres = @($restaurados.Keys) + @($actuales.Keys) | Sort-Object -Unique
    foreach ($tabla in $nombres) {
        $r = if ($restaurados.Contains($tabla)) { $restaurados[$tabla] } else { "-" }
        $o = if ($actuales.Contains($tabla)) { $actuales[$tabla] } else { "-" }
        $igual = "$r" -eq "$o"
        if (-not $igual) { $diferencias++ }
        $filas += "| $tabla | $r | $o | $(if ($igual) { 'Sí' } else { 'No' }) |"
    }
    if ($diferencias) { $resultado = "CORRECTA CON DIFERENCIAS" }
}
$acta = Join-Path $actas "restauracion_${Instancia}_$fecha.md"
$lineas = @(
    "# Acta de prueba de restauración",
    "",
    "| Campo | Valor |",
    "|---|---|",
    "| Fecha | $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') |",
    "| Servidor | $env:COMPUTERNAME |",
    "| Ejecutada por | $env:USERNAME |",
    "| Instancia | $Instancia |",
    "| Respaldo | $($respaldo.Name) ($([math]::Round($respaldo.Length / 1KB)) KB, $($respaldo.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))) |",
    "| Base temporal | $temporal (borrada al terminar) |",
    "| Resultado | **$resultado** |"
)
if ($detalleFalla) { $lineas += "| Falla | $detalleFalla |" }
if ($erroresRestore) { $lineas += "| Avisos de pg_restore | $erroresRestore |" }
$lineas += @("", "## Tiempos", "", "| Fase | Duración |", "|---|---|")
foreach ($fase in $tiempos.Keys) { $lineas += "| $fase | $($tiempos[$fase].ToString('hh\:mm\:ss')) |" }
if ($filas) {
    $lineas += @("", "## Filas por tabla", "", "| Tabla | Restaurada | Origen ahora | Coincide |", "|---|---:|---:|---|") + $filas
    if ($diferencias) {
        $lineas += @("", "Las diferencias corresponden a cambios hechos en la base de origen después del respaldo " +
            "(p. ej. propuestas nuevas). Para una comparación exacta, repita con -RespaldoNuevo en un horario sin uso.")
    }
}
Set-Content -Path $acta -Value $lineas -Encoding UTF8
Info "Acta: $acta"
if ($resultado -eq "FALLIDA") { exit 1 }
Write-Host "Restauración $($resultado.ToLower()) en $($tiempos['Total'].ToString('hh\:mm\:ss'))." -ForegroundColor Green
