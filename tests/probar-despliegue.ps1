# Pruebas de los scripts de despliegue que no dependen de un servidor: hooks de validación de los
# runners y cifrado de los respaldos. Las ejecuta el CI (pwsh en Linux):
#   pwsh -NoProfile -File tests/probar-despliegue.ps1
$ErrorActionPreference = "Stop"
$raiz = Split-Path $PSScriptRoot -Parent
$deploy = Join-Path $raiz "deploy"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("prueba-despliegue-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
$script:fallos = 0
function Ok($cond, $msg) { if ($cond) { Write-Host "OK    $msg" } else { Write-Host "FALLA $msg"; $script:fallos++ } }

# --- Hooks de los runners --------------------------------------------------------------
$R = "Coopetrol-tec/projects_calidad_frm_estatuto"
$motor = (Get-Process -Id $PID).Path
# El propio CI define estas variables: se borran para que cada caso parta de cero.
$variables = "GITHUB_REPOSITORY", "GITHUB_EVENT_NAME", "GITHUB_REF", "GITHUB_WORKFLOW_REF", "GITHUB_JOB", "GITHUB_SHA"
foreach ($k in $variables) { [Environment]::SetEnvironmentVariable($k, $null) }
function Hook([string]$Tipo, [hashtable]$Vars) {
    $ErrorActionPreference = "Continue"   # la salida de error de un hook que rechaza no es fatal aquí
    foreach ($k in $Vars.Keys) { [Environment]::SetEnvironmentVariable($k, $Vars[$k]) }
    try {
        if ($Tipo -eq "prod") {
            $salida = & $motor -NoProfile -Command ". '$deploy/validar-trabajo-produccion.ps1'" 2>&1
        } else {
            $salida = & bash -e "$deploy/qa/estatutos-qa-validar-trabajo.sh" 2>&1
        }
        Write-Host "      $salida"
        $LASTEXITCODE
    } finally {
        foreach ($k in $Vars.Keys) { [Environment]::SetEnvironmentVariable($k, $null) }
    }
}
foreach ($caso in @(
        @{ Tipo = "prod"; Rama = "main"; Job = "desplegar-produccion" },
        @{ Tipo = "qa"; Rama = "develop"; Job = "desplegar-qa" })) {
    $base = @{ GITHUB_REPOSITORY = $R; GITHUB_EVENT_NAME = "push"; GITHUB_REF = "refs/heads/$($caso.Rama)"
        GITHUB_WORKFLOW_REF = "$R/.github/workflows/ci.yml@refs/heads/$($caso.Rama)"; GITHUB_JOB = $caso.Job
        GITHUB_SHA = "85a1fa1bd6f97ef158cfe359943f23ac01fc5c4e" }
    $otra = if ($caso.Rama -eq "main") { "develop" } else { "main" }
    $variantes = [ordered]@{
        "admite el despliegue de $($caso.Rama)"  = @{}
        "rechaza pull_request"                   = @{ GITHUB_EVENT_NAME = "pull_request"; GITHUB_REF = "refs/pull/1/merge"
                                                      GITHUB_WORKFLOW_REF = "$R/.github/workflows/ci.yml@refs/pull/1/merge" }
        "rechaza la rama $otra"                  = @{ GITHUB_REF = "refs/heads/$otra"; GITHUB_WORKFLOW_REF = "$R/.github/workflows/ci.yml@refs/heads/$otra" }
        "rechaza otro workflow"                  = @{ GITHUB_WORKFLOW_REF = "$R/.github/workflows/otro.yml@refs/heads/$($caso.Rama)" }
        "rechaza otro job"                       = @{ GITHUB_JOB = "pruebas" }
        "rechaza un fork"                        = @{ GITHUB_REPOSITORY = "otro/projects_calidad_frm_estatuto" }
        "rechaza sin SHA"                        = @{ GITHUB_SHA = "" }
    }
    foreach ($nombre in $variantes.Keys) {
        $vars = $base.Clone(); foreach ($k in $variantes[$nombre].Keys) { $vars[$k] = $variantes[$nombre][$k] }
        $esperado = if ($variantes[$nombre].Count -eq 0) { 0 } else { 1 }
        Ok ((Hook $caso.Tipo $vars) -eq $esperado) "hook $($caso.Tipo): $nombre"
    }
    Ok ((Hook $caso.Tipo @{}) -eq 1) "hook $($caso.Tipo): rechaza sin variables"
}

# El runner solo ejecuta hooks terminados en .sh, .ps1 o .js (si no, falla el job sin ejecutarlo).
$qa = Select-String -Path "$deploy/qa/configurar-runner.sh" -Pattern '^HOOK="([^"]+)"' | Select-Object -First 1
Ok ($qa -and $qa.Matches[0].Groups[1].Value -match '\.sh$') "hook qa: se instala con extensión .sh"
$prod = Select-String -Path "$deploy/configurar-runner-produccion.ps1" -Pattern 'Join-Path \$HookDir "([^"]+)"' | Select-Object -First 1
Ok ($prod -and $prod.Matches[0].Groups[1].Value -match '\.ps1$') "hook prod: se instala con extensión .ps1"

# --- Cifrado de respaldos --------------------------------------------------------------
. (Join-Path $deploy "respaldo-comun.ps1")
$secreto = [Convert]::ToBase64String([byte[]](1..48 | ForEach-Object { Get-Random -Maximum 256 }))
$plano = Join-Path $tmp "plano.dump"
$bytes = New-Object byte[] (3MB + 13); (New-Object Random 7).NextBytes($bytes); [IO.File]::WriteAllBytes($plano, $bytes)
$cifrado = Join-Path $tmp "a.dump.enc"
Protect-Respaldo $plano $cifrado $secreto
$cab = [IO.File]::ReadAllBytes($cifrado)
Ok ([Text.Encoding]::ASCII.GetString($cab, 0, 8) -eq "ESTRESP1") "respaldo: cabecera"
Ok (-not (Test-BytesIguales ([byte[]]$cab[72..1095]) ([byte[]]$bytes[0..1023]))) "respaldo: el contenido queda cifrado"
$descifrado = Join-Path $tmp "b.dump"
Unprotect-Respaldo $cifrado $descifrado $secreto
Ok ((Get-FileHash $plano).Hash -eq (Get-FileHash $descifrado).Hash) "respaldo: se descifra idéntico"

function Rechaza([scriptblock]$Bloque, [string]$Texto) {
    try { & $Bloque; $false } catch { $_.Exception.Message -match $Texto }
}
Ok (Rechaza { Unprotect-Respaldo $cifrado (Join-Path $tmp "c.dump") ($secreto + "x") } "alterado") "respaldo: clave incorrecta no descifra"
Ok (-not (Test-Path (Join-Path $tmp "c.dump"))) "respaldo: clave incorrecta no deja archivo"
$alterado = [IO.File]::ReadAllBytes($cifrado); $alterado[5000] = $alterado[5000] -bxor 1
[IO.File]::WriteAllBytes((Join-Path $tmp "d.dump.enc"), $alterado)
Ok (Rechaza { Unprotect-Respaldo (Join-Path $tmp "d.dump.enc") (Join-Path $tmp "e.dump") $secreto } "alterado") "respaldo: archivo alterado no descifra"
Ok (Rechaza { Unprotect-Respaldo $plano (Join-Path $tmp "f.dump") $secreto } "no es un respaldo") "respaldo: archivo ajeno se rechaza"
$vacio = Join-Path $tmp "vacio.dump"; [IO.File]::WriteAllBytes($vacio, (New-Object byte[] 0))
Protect-Respaldo $vacio (Join-Path $tmp "vacio.enc") $secreto
Unprotect-Respaldo (Join-Path $tmp "vacio.enc") (Join-Path $tmp "vacio2.dump") $secreto
Ok ((Get-Item (Join-Path $tmp "vacio2.dump")).Length -eq 0) "respaldo: archivo vacío ida y vuelta"
Ok (Rechaza { Protect-Respaldo $plano $cifrado $secreto } ".") "respaldo: no sobrescribe un archivo existente"

# --- Conexión a PostgreSQL sin contraseña en la línea de comandos ----------------------------
$c = Get-ConexionPg "postgresql://usr:p%40ss%3Aw0rd@172.26.144.1:5432/estatutos?sslmode=disable"
Ok ($c.Url -eq "postgresql://usr@172.26.144.1:5432/estatutos?sslmode=disable" -and $c.Clave -eq "p@ss:w0rd") "conexión: clave codificada"
$c = Get-ConexionPg "postgres://usr:a:b@host/db"
Ok ($c.Url -eq "postgres://usr@host/db" -and $c.Clave -eq "a:b") "conexión: clave con dos puntos"
$c = Get-ConexionPg "postgresql://host:5432/db"
Ok ($c.Url -eq "postgresql://host:5432/db" -and $c.Clave -eq "") "conexión: sin usuario"
Ok (Rechaza { Get-ConexionPg "mysql://u:p@h/d" } "formato") "conexión: otro motor se rechaza"
$d = Get-DestinoPg "postgresql://usr:p%40ss@172.26.144.1:5433/estatutos?sslmode=disable"
Ok ($d.Servidor -eq "172.26.144.1" -and $d.Puerto -eq 5433 -and $d.Base -eq "estatutos") "destino: servidor, puerto y base"
$d = Get-DestinoPg "postgres://usr:a:b@host/db_emp"
Ok ($d.Servidor -eq "host" -and $d.Puerto -eq 5432 -and $d.Base -eq "db_emp") "destino: puerto por defecto"
Ok (Rechaza { Get-DestinoPg "postgresql://host:5432" } "formato") "destino: sin base se rechaza"
Ok ((Test-DireccionLocal "127.0.0.1") -and (Test-DireccionLocal "localhost")) "local: 127.0.0.1 y localhost"
Ok (Test-DireccionLocal ([Environment]::MachineName)) "local: nombre del equipo"
$ipPropia = [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
    ForEach-Object { $_.GetIPProperties().UnicastAddresses } | ForEach-Object { $_.Address } |
    Where-Object { $_.AddressFamily -eq "InterNetwork" -and -not [Net.IPAddress]::IsLoopback($_) } |
    Select-Object -First 1
if ($ipPropia) { Ok (Test-DireccionLocal $ipPropia.ToString()) "local: IP de una interfaz propia ($ipPropia)" }
Ok (-not (Test-DireccionLocal "203.0.113.10") -and -not (Test-DireccionLocal "db.example.org")) "local: dirección ajena no es local"

# --- Contenedor de Windows (actualizar.ps1) --------------------------------------------------
# «docker» se reemplaza por una función que registra la llamada: se prueba el comando exacto.
$limites = Get-LimitesContenedor
Ok ($limites[0] -eq "--memory" -and $limites[1] -eq "2g" -and $limites[2] -eq "--cpus" -and
    [int]$limites[3] -ge 1 -and [int]$limites[3] -le 2) "límites: $($limites -join ' ')"
function docker { $script:llamada = $args; $global:LASTEXITCODE = $script:codigoDocker }
$vols = @("-v", "est_data:C:\app\data", "-v", "est_pages:C:\app\static\generated\pages")
$script:codigoDocker = 0
$ok = Set-PermisosVolumenes "coopetrol/estatutos:windows-1.5.0" $vols
$esperado = @("run", "--rm", "--isolation", "process", "--user", "ContainerAdministrator") + $vols + @(
    "coopetrol/estatutos:windows-1.5.0", "cmd", "/c",
    "icacls C:\app\data /grant *S-1-5-93-2-2:(OI)(CI)M /Q && icacls C:\app\static\generated\pages /grant *S-1-5-93-2-2:(OI)(CI)M /Q")
Ok ($ok -eq $true -and ($script:llamada -join "|") -eq ($esperado -join "|")) "permisos de volúmenes: comando como ContainerAdministrator"
$script:codigoDocker = 1
Ok ((Set-PermisosVolumenes "img" $vols) -eq $false) "permisos de volúmenes: informa la falla"
Remove-Item Function:\docker

Remove-Item $tmp -Recurse -Force
Write-Host "Fallos: $script:fallos"
exit $script:fallos
