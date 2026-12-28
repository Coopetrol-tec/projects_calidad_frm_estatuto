# Actualiza /estatutos en el servidor sin dejarlo caído si algo falla.
# Uso (PowerShell como Administrador, desde la carpeta del proyecto):
#   Producción:            powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1
#   Una versión concreta:  powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Version v1.1.0
#   Volver a la anterior:  powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Revertir
#   Volver a una versión:  powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Revertir -A 1.0.0
#   QA (Windows):          agregue -Entorno qa a cualquiera de los anteriores
#   Empleados:             agregue -Entorno empleados (instancia aparte en /estatutos-empleados)
#
# Cada versión queda como imagen coopetrol/estatutos:windows-<version> (o qa-win-<version>,
# empleados-<version>), así volver atrás no exige reconstruir. Antes de reemplazar el
# contenedor se respalda la base. Tras un despliegue correcto se conservan las 5 imágenes de
# versión más recientes (más la actual y la anterior) y los 20 respaldos más recientes.
#
# El archivo de variables (.env.production / .env.qa / .env.empleados) NO viene del repositorio:
# vive solo en el servidor y este script nunca lo modifica. No lo copie desde el equipo local.
param(
    [ValidateSet("produccion", "qa", "empleados")]
    [string]$Entorno = "produccion",
    # Carpeta webapps de Tomcat del servidor. Por defecto, la variable de entorno TOMCAT_WEBAPPS
    # (el CI la toma del secreto PROD_TOMCAT_WEBAPPS). Vacío = no se revisa el .war de Tomcat.
    [string]$Tomcat = $env:TOMCAT_WEBAPPS,
    # Tag de git a desplegar (p. ej. v1.1.0). Vacío = git pull de la rama actual.
    [string]$Version = "",
    # Vuelve a la versión anterior (o a la indicada en -A) sin reconstruir.
    [switch]$Revertir,
    [string]$A = "",
    # Para el CI: nunca pregunta; si no puede respaldar la base, se detiene.
    [switch]$NoInteractivo
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
. (Join-Path $PSScriptRoot "respaldo-comun.ps1")   # Get-ConexionPg, Set-PermisosVolumenes, ...

$Repo = "coopetrol/estatutos"
# $War: proxy de Tomcat que publica el entorno (vacío = no se publica en Tomcat).
if ($Entorno -eq "qa") {
    $Imagen = "${Repo}:qa"; $Anterior = "${Repo}:qa-anterior"; $Prefijo = "qa-win"
    $Contenedor = "estatutos-qa"; $Puerto = 8548; $EnvFile = ".env.qa"; $Vol = "estatuto_qa"; $War = ""
} elseif ($Entorno -eq "empleados") {
    # Misma aplicación con base, volúmenes y configuración propios (base filtrada de empleados).
    $Imagen = "${Repo}:empleados"; $Anterior = "${Repo}:empleados-anterior"; $Prefijo = "empleados"
    $Contenedor = "estatutos-empleados"; $Puerto = 8549; $EnvFile = ".env.empleados"; $Vol = "estatuto_emp"
    $War = "estatutos-empleados.war"
} else {
    $Imagen = "${Repo}:windows"; $Anterior = "${Repo}:anterior"; $Prefijo = "windows"
    $Contenedor = "estatutos"; $Puerto = 8547; $EnvFile = ".env.production"; $Vol = "estatuto"
    $War = "estatutos.war"
}
$ActualFile = ".version_${Entorno}_actual"
$AnteriorFile = ".version_${Entorno}_anterior"

# Ejecuta un comando nativo ignorando su salida de error (en PowerShell 5.1, "2>$null"
# con ErrorActionPreference=Stop convierte cualquier aviso en error fatal).
function Silencioso([scriptblock]$Bloque) {
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $Bloque 2>&1 | Out-Null } finally { $ErrorActionPreference = $previo }
}
function Fallar($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Aviso($msg) { Write-Host "AVISO: $msg" -ForegroundColor Yellow }
function Info($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Valor($nombre) {
    # Cadena vacía si la variable no está en el archivo (p. ej. URL_PREFIX en .env.production).
    $linea = $envTxt | Where-Object { $_ -match "^$nombre=" } | Select-Object -First 1
    if ($linea) { ($linea -replace "^$nombre=", "").Trim() } else { "" }
}
function Leer($archivo) { if (Test-Path $archivo) { (Get-Content $archivo -Raw).Trim() } else { "" } }
function ImagenExiste($img) {
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { docker image inspect $img 2>&1 | Out-Null; return ($LASTEXITCODE -eq 0) } finally { $ErrorActionPreference = $previo }
}

$volumenes = @(
    "-v", "${Vol}_data:C:\app\data",
    "-v", "${Vol}_pages:C:\app\static\generated\pages",
    "-v", "${Vol}_instance:C:\app\instance"
)
# Logs: Docker rota los del contenedor en ejecución (5 archivos de 10 MB) y, antes de
# reemplazarlo (docker rm los borra), se archivan en $CarpetaLogs durante $DiasLogs días.
$DiasLogs = 180
$CarpetaLogs = Join-Path $env:ProgramData "EstatutosLogs\$Entorno"
$opcionesLog = @()
$previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
$driverLogs = (docker info --format "{{.LoggingDriver}}" 2>$null | Out-String).Trim()
$ErrorActionPreference = $previo
if ($driverLogs -in @("json-file", "local")) {
    $opcionesLog = @("--log-opt", "max-size=10m", "--log-opt", "max-file=5")
}
function ArchivarLogs {
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        docker container inspect $Contenedor 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { return }
        if (-not (Test-Path $CarpetaLogs)) { Set-CarpetaPrivada $CarpetaLogs }
        $archivo = Join-Path $CarpetaLogs ("{0}_{1}.log" -f $Contenedor, (Get-Date -Format "yyyyMMdd_HHmmss"))
        # cmd guarda stdout y stderr tal cual (PowerShell 5.1 envolvería cada línea de stderr).
        cmd /c "docker logs --timestamps $Contenedor > $archivo 2>&1"
        if ($LASTEXITCODE -eq 0) { Info "Logs del contenedor archivados: $archivo" }
        else { Aviso "No se pudieron archivar los logs de $Contenedor." }
        Get-ChildItem $CarpetaLogs -Filter "*.log" |
            Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$DiasLogs) } | Remove-Item -Force
    } catch {
        Aviso "No se pudieron archivar los logs de ${Contenedor}: $_"
    } finally {
        $ErrorActionPreference = $previo
    }
}
# Límites de memoria y CPU, y permisos de ContainerUser en los volúmenes (ver respaldo-comun.ps1).
$limites = Get-LimitesContenedor
function Iniciar($img) {
    ArchivarLogs
    Silencioso { docker rm -f $Contenedor }
    if (-not (Set-PermisosVolumenes $img $volumenes)) {
        Aviso "No se pudieron ajustar los permisos de los volúmenes de $Contenedor."
    }
    docker run -d --name $Contenedor --restart unless-stopped --isolation process @limites `
        --env-file $EnvFile -p "${Puerto}:8000" @opcionesLog @volumenes $img | Out-Null
    if ($LASTEXITCODE -ne 0) { Fallar "No se pudo iniciar el contenedor con $img." }
}
function Responde {
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 3
        try {
            $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "http://localhost:${Puerto}${Ruta}/"
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
    }
    return $false
}

if (-not (Test-Path $EnvFile)) { Fallar "No existe $EnvFile en el servidor." }
$envTxt = Get-Content $EnvFile
# Ruta pública de la aplicación (URL_PREFIX del .env; si no está, la de la imagen: /estatutos).
$Ruta = (Valor "URL_PREFIX").TrimEnd("/")
if (-not $Ruta) { $Ruta = "/estatutos" }

# ---------------------------------------------------------------------------
# Reversión: vuelve a una imagen ya construida, sin tocar código ni base de datos.
# ---------------------------------------------------------------------------
if ($Revertir) {
    $actual = Leer $ActualFile
    if ($A) {
        $destinoVer = $A.TrimStart("v"); $destino = "${Repo}:${Prefijo}-$destinoVer"
    } else {
        $destinoVer = Leer $AnteriorFile
        $destino = if ($destinoVer -and (ImagenExiste "${Repo}:${Prefijo}-$destinoVer")) { "${Repo}:${Prefijo}-$destinoVer" } else { $Anterior }
        if (-not $destinoVer) { $destinoVer = "anterior" }
    }
    if (-not (ImagenExiste $destino)) { Fallar "No existe la imagen $destino en este servidor." }
    Info "Revirtiendo de $(if ($actual) { $actual } else { '?' }) a $destinoVer ($destino). La base de datos no se modifica."
    Iniciar $destino
    if (-not (Responde)) { docker logs --tail 30 $Contenedor; Fallar "La versión $destinoVer no respondió." }
    docker tag $destino $Imagen | Out-Null
    if ($actual -and $actual -ne $destinoVer) { Set-Content $AnteriorFile $actual }
    Set-Content $ActualFile $destinoVer
    Write-Host "Versión $destinoVer en ejecución ($Entorno): http://localhost:${Puerto}${Ruta}/" -ForegroundColor Green
    exit 0
}

# 1. Validar el archivo de variables antes de tocar nada
if ($envTxt | Where-Object { $_ -match '^[A-Z_]+=["'']' }) {
    Fallar "$EnvFile tiene valores entre comillas; docker run --env-file las pasa literales. Quítelas."
}
if ((Valor "SECRET_KEY").Length -lt 32) { Fallar "SECRET_KEY debe tener al menos 32 caracteres aleatorios." }
if ((Valor "PUBLIC_URL") -notmatch '^https?://[^/?#\s]+(/[^?#\s]*)?$') {
    Fallar "Falta PUBLIC_URL en $EnvFile (dirección pública de la instancia, p. ej. https://sistemas.coopetrol.coop:8546/estatutos): con ella se arman los enlaces de acceso al panel."
}
if (-not (Valor "ADMIN_INICIALES")) {
    Aviso "$EnvFile no tiene ADMIN_INICIALES: si la base aún no tiene administradores, nadie podrá entrar al panel (use restablecer-admin)."
}
$usaPostgres = (Valor "DB_ENGINE") -match '^postgres'
if ($usaPostgres) {
    $dbUrl = Valor "DATABASE_URL"
    if (-not $dbUrl) { Fallar "$EnvFile usa PostgreSQL pero no tiene DATABASE_URL." }
    if ($dbUrl -match 'host\.docker\.internal|localhost|127\.0\.0\.1') {
        Fallar "DATABASE_URL debe usar la IP del host en la red nat de Docker (ipconfig: adaptador vEthernet (nat)); los contenedores Windows no resuelven host.docker.internal."
    }
}
# Correo en dos secciones: EMAIL_* (notificaciones de la aplicación) y MAIL_* (cuentas del panel:
# enlaces para crear o restablecer la contraseña). Sin MAIL_HOST, las cuentas usan EMAIL_*.
function ProbarSmtp($servidor, $puerto, $seccion) {
    if ($puerto -notmatch '^\d+$') { Fallar "El puerto de $seccion debe ser un número entero." }
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $ok = Test-NetConnection -ComputerName $servidor -Port ([int]$puerto) -InformationLevel Quiet -WarningAction SilentlyContinue
    $ErrorActionPreference = $previo
    if (-not $ok) { Aviso "El servidor no alcanza el SMTP de $seccion ($servidor, puerto $puerto); esos correos quedarán con estado 'error'." }
}
$hayMail = [bool](Valor "MAIL_HOST")
if (-not (Valor "EMAIL_HOST") -or -not (Valor "DEFAULT_FROM_EMAIL")) {
    $tambien = if ($hayMail) { "" } else { " ni los enlaces de acceso al panel" }
    Aviso "$EnvFile no tiene EMAIL_HOST / DEFAULT_FROM_EMAIL: no se enviarán correos al finalizar el registro$tambien."
} else {
    $smtpPuerto = if (Valor "EMAIL_PORT") { Valor "EMAIL_PORT" } else { "587" }
    ProbarSmtp (Valor "EMAIL_HOST") $smtpPuerto "EMAIL_*"
}
if ($hayMail) {
    # El resto de la sección (MAIL_MAILER, MAIL_ENCRYPTION, remitente) lo valida la aplicación al
    # arrancar, en la prueba del paso 4.
    $mailPuerto = if (Valor "MAIL_PORT") { Valor "MAIL_PORT" } elseif ((Valor "MAIL_ENCRYPTION") -eq "ssl") { "465" } else { "587" }
    ProbarSmtp (Valor "MAIL_HOST") $mailPuerto "MAIL_*"
    Info "Enlaces de acceso al panel: sección MAIL_* ($(Valor 'MAIL_HOST'))."
} else {
    Info "Enlaces de acceso al panel: sección EMAIL_* (MAIL_HOST vacío)."
}

$previa = Leer $ActualFile
if (-not $previa) { $previa = "anterior" }

# 2. Traer el código
if ($Version) {
    git fetch --tags origin +refs/heads/main:refs/remotes/origin/main
    if ($LASTEXITCODE -ne 0) { Fallar "git fetch falló." }
    # Producción y empleados solo despliegan versiones que ya están en main en GitHub.
    if ($Entorno -ne "qa") {
        git merge-base --is-ancestor "$Version^{commit}" origin/main
        if ($LASTEXITCODE -ne 0) { Fallar "La versión $Version no pertenece a main en GitHub: no se despliega en $Entorno." }
    }
    git checkout -q --detach $Version
    if ($LASTEXITCODE -ne 0) { Fallar "No se pudo cambiar al tag $Version (¿existe? ¿cambios locales sin commit?)." }
} else {
    git pull --ff-only
    if ($LASTEXITCODE -ne 0) { Fallar "git pull falló (¿cambios locales sin commit, o el código está en un tag? use -Version)." }
}
$ver = if (Test-Path VERSION) { (Get-Content VERSION -Raw).Trim() } else { "" }
if (-not $ver) { $ver = Get-Date -Format "yyyyMMdd-HHmm" }
$ImagenVersion = "${Repo}:${Prefijo}-$ver"
Info "Versión en ejecución: $previa  ->  versión nueva: $ver"

# 3. Construir la imagen nueva (respaldando la actual)
if (ImagenExiste $Imagen) { docker tag $Imagen $Anterior | Out-Null }
docker build -f Dockerfile.windows -t $ImagenVersion -t $Imagen .
if ($LASTEXITCODE -ne 0) {
    if (ImagenExiste $Anterior) { docker tag $Anterior $Imagen | Out-Null }
    Fallar "docker build falló. El contenedor actual sigue funcionando."
}

# 4. Probar configuración y base de datos con la imagen nueva ANTES de reemplazar el contenedor
docker run --rm --isolation process --env-file $EnvFile $ImagenVersion `
    python -c "import app; print('Configuracion y base de datos OK')"
if ($LASTEXITCODE -ne 0) {
    docker tag $Anterior $Imagen | Out-Null
    Fallar "La imagen nueva no arranca con $EnvFile (revise el mensaje anterior). El contenedor actual sigue funcionando."
}

# 5. Respaldar la base antes de reemplazar el contenedor
$fecha = Get-Date -Format "yyyyMMdd_HHmmss"
if ($usaPostgres) {
    # pg_dump del PATH o, si no está, el de la instalación de PostgreSQL más reciente del servidor.
    $pgDump = (Get-Command pg_dump -ErrorAction SilentlyContinue).Source
    if (-not $pgDump) {
        $pgDump = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\pg_dump.exe" -ErrorAction SilentlyContinue |
            Sort-Object { [int]$_.Directory.Parent.Name } -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    if ($pgDump) {
        New-Item -ItemType Directory -Force backups | Out-Null
        $respaldo = "backups\${Entorno}_${fecha}_antes_de_$ver.sql"
        # La contraseña va en PGPASSWORD: en la línea de comandos sería visible en la lista de procesos.
        try { $conexion = Get-ConexionPg $dbUrl } catch { docker tag $Anterior $Imagen | Out-Null; Fallar $_.Exception.Message }
        $env:PGPASSWORD = $conexion.Clave
        try { & $pgDump --clean --if-exists "--dbname=$($conexion.Url)" -f $respaldo }
        finally { Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue }
        if ($LASTEXITCODE -ne 0) { docker tag $Anterior $Imagen | Out-Null; Fallar "pg_dump falló; no se despliega." }
        Info "Respaldo de la base: $respaldo"
    } else {
        Aviso "pg_dump no está instalado en el servidor: haga un respaldo manual de PostgreSQL antes de continuar."
        $resp = if ($NoInteractivo) { "n" } else { Read-Host "¿Continuar sin respaldo automático? (s/N)" }
        if ($resp -notmatch '^[sS]') { docker tag $Anterior $Imagen | Out-Null; Fallar "Despliegue cancelado." }
    }
} else {
    # SQLite: copia consistente dentro del mismo volumen (C:\app\instance).
    $respaldo = "respaldo_${fecha}_antes_de_$ver.db"
    $py = "import sqlite3; s=sqlite3.connect(r'C:\app\instance\app.db'); d=sqlite3.connect(r'C:\app\instance\$respaldo'); s.backup(d); d.close(); print('ok')"
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $salida = docker exec $Contenedor python -c $py 2>&1
    $ErrorActionPreference = $previo
    if ($LASTEXITCODE -eq 0) {
        Info "Respaldo de la base: volumen ${Vol}_instance\$respaldo"
    } else {
        Aviso "No se pudo respaldar la base SQLite ($salida)."
        $resp = if ($NoInteractivo) { "n" } else { Read-Host "¿Continuar sin respaldo? (s/N)" }
        if ($resp -notmatch '^[sS]') { docker tag $Anterior $Imagen | Out-Null; Fallar "Despliegue cancelado." }
    }
}

# 6. Reemplazar el contenedor
Iniciar $ImagenVersion

# 7. El puerto interno es HTTP sin TLS: solo debe alcanzarse desde el propio servidor
#    (Tomcat). Se bloquea cualquier acceso remoto; el tráfico local (127.0.0.1) sigue permitido.
$regla = "Estatutos - bloquear acceso remoto al puerto $Puerto"
if (-not (Get-NetFirewallRule -DisplayName $regla -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $regla -Direction Inbound -Protocol TCP -LocalPort $Puerto `
        -RemoteAddress "0.0.0.0-126.255.255.255", "128.0.0.0-255.255.255.255" -Action Block | Out-Null
    Write-Host "Regla de firewall creada: $regla"
}

# 8. Verificar que responda; si no, volver automáticamente a la versión anterior
if (-not (Responde)) {
    docker logs --tail 30 $Contenedor
    Aviso "La versión $ver no respondió; se vuelve automáticamente a la anterior ($previa)."
    if (ImagenExiste $Anterior) {
        Iniciar $Anterior
        docker tag $Anterior $Imagen | Out-Null
        if (Responde) { Write-Host "Versión anterior restablecida." -ForegroundColor Yellow }
        else { Write-Host "ATENCIÓN: la versión anterior tampoco responde; revise docker logs $Contenedor." -ForegroundColor Red }
    }
    exit 1
}
if ($previa -ne $ver) { Set-Content $AnteriorFile $previa }
Set-Content $ActualFile $ver
# La imagen previa también queda con su versión, para poder volver a ella por número.
if ($previa -ne "anterior" -and (ImagenExiste $Anterior) -and -not (ImagenExiste "${Repo}:${Prefijo}-$previa")) {
    docker tag $Anterior "${Repo}:${Prefijo}-$previa" | Out-Null
}

# Limpieza: conserva las $ConservarImagenes imágenes de versión más recientes de este entorno
# (además de la actual y la anterior) y los $ConservarRespaldos respaldos de base más recientes.
# Un fallo aquí solo se avisa: la versión nueva ya está desplegada.
$ConservarImagenes = 5
$ConservarRespaldos = 20
$previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
try {
    # docker image ls lista de la imagen más reciente a la más antigua.
    $protegidas = @("${Prefijo}-$ver", "${Prefijo}-$previa", ($Anterior -replace "^${Repo}:", ""))
    $sobran = docker image ls $Repo --format "{{.Tag}}" |
        Where-Object { $_ -like "${Prefijo}-*" -and $protegidas -notcontains $_ } |
        Select-Object -Skip $ConservarImagenes
    foreach ($t in $sobran) {
        docker image rm "${Repo}:$t" 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { Write-Host "Imagen antigua eliminada: ${Repo}:$t" }
    }
    if ($usaPostgres) {
        Get-ChildItem backups -Filter "${Entorno}_*.sql" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -Skip $ConservarRespaldos |
            ForEach-Object { Remove-Item $_.FullName -Force; Write-Host "Respaldo antiguo eliminado: $($_.Name)" }
    } else {
        $py = "import glob,os; f=sorted(glob.glob(r'C:\app\instance\respaldo_*.db'),key=os.path.getmtime,reverse=True); [os.remove(x) for x in f[${ConservarRespaldos}:]]"
        docker exec $Contenedor python -c $py 2>&1 | Out-Null
    }
} catch {
    Aviso "No se pudo completar la limpieza de imágenes y respaldos antiguos: $_"
} finally {
    $ErrorActionPreference = $previo
}

# 9. Actualizar el proxy de Tomcat solo si cambió (producción y empleados; QA no usa Tomcat)
if ($War -and -not $Tomcat) {
    Aviso "No se revisó $War en Tomcat: indique la carpeta webapps con -Tomcat o la variable TOMCAT_WEBAPPS."
}
if ($War -and $Tomcat) {
    $origen = "deploy\tomcat\$War"
    $destino = Join-Path $Tomcat $War
    if ((Test-Path $origen) -and (-not (Test-Path $destino) -or
        (Get-FileHash $origen).Hash -ne (Get-FileHash $destino).Hash)) {
        Copy-Item $origen $destino -Force
        Write-Host "$War actualizado en Tomcat."
    }
}

Write-Host "Versión $ver desplegada ($Entorno): http://localhost:${Puerto}${Ruta}/" -ForegroundColor Green
Write-Host "Si algo falla: powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1$(if ($Entorno -ne 'produccion') { " -Entorno $Entorno" }) -Revertir   (vuelve a $previa)"
