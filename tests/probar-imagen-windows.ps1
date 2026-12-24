# Prueba la imagen de Windows como la despliega deploy\actualizar.ps1 (el CI la ejecuta en un
# runner Windows Server 2025 con Docker; también sirve en el servidor antes de un cambio):
#   - corre como ContainerUser, sin privilegios de administrador;
#   - los volúmenes de una versión anterior (archivos de ContainerAdministrator) quedan utilizables
#     después de Set-PermisosVolumenes;
#   - arranca con los límites de recursos, siembra sus volúmenes, escribe en ellos y responde.
# Uso:
#   docker build -f Dockerfile.windows -t estatutos:prueba .
#   powershell -NoProfile -File tests\probar-imagen-windows.ps1 -Imagen estatutos:prueba
param([Parameter(Mandatory = $true)] [string]$Imagen)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\deploy\respaldo-comun.ps1")   # Get-LimitesContenedor, Set-PermisosVolumenes

$id = Get-Random -Maximum 99999
$Vol = "estatuto_prueba$id"
$Contenedor = "estatutos-prueba-$id"
$Puerto = 18547
$volumenes = @(
    "-v", "${Vol}_data:C:\app\data",
    "-v", "${Vol}_pages:C:\app\static\generated\pages",
    "-v", "${Vol}_instance:C:\app\instance"
)
# Configuración mínima de producción, con SQLite dentro del volumen (sin PostgreSQL).
$envFile = Join-Path ([IO.Path]::GetTempPath()) "estatutos-prueba-$id.env"
@(
    "DB_ENGINE=sqlite",
    "SQLITE_PATH=C:\app\instance\app.db",
    "SECRET_KEY=$([guid]::NewGuid().ToString('N'))$([guid]::NewGuid().ToString('N'))",
    "PUBLIC_URL=https://estatutos.prueba/estatutos",
    "ADMIN_INICIALES=",
    "EMAIL_HOST="
) | Set-Content -Encoding ASCII $envFile

$script:fallos = 0
function Ok($cond, $msg) { if ($cond) { Write-Host "OK    $msg" } else { Write-Host "FALLA $msg"; $script:fallos++ } }
# docker con la salida de error como texto (en PowerShell 5.1 sería una excepción con "Stop").
function Invoke-Docker {
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { (& docker @args 2>&1 | ForEach-Object { "$_" } | Out-String).Trim() } finally { $ErrorActionPreference = $previo }
}

$responde = $false
try {
    # 1. Volúmenes "de una versión anterior": la versión 1.4.0 (como ContainerAdministrator) ya había
    #    copiado el Estatuto al volumen de datos y creado otros archivos. El de imágenes queda vacío
    #    para probar también la siembra de un volumen nuevo como ContainerUser.
    Invoke-Docker run --rm --isolation process --user ContainerAdministrator @volumenes $Imagen `
        cmd /c "xcopy /E /I /Y /Q C:\app\seed\data C:\app\data && echo anterior> C:\app\data\anterior.txt && echo anterior> C:\app\instance\anterior.txt" | Out-Null
    Ok ($LASTEXITCODE -eq 0) "volúmenes con archivos de una versión anterior"
    Invoke-Docker run --rm --isolation process @volumenes $Imagen cmd /c "echo nuevo>> C:\app\data\anterior.txt" | Out-Null
    Write-Host ("      Sin ajustar permisos, ContainerUser {0} modificarlos." -f $(if ($LASTEXITCODE) { "no puede" } else { "puede" }))

    # 2. Lo mismo que actualizar.ps1 antes de arrancar el contenedor.
    Ok (Set-PermisosVolumenes $Imagen $volumenes) "Set-PermisosVolumenes"
    $limites = Get-LimitesContenedor
    Invoke-Docker run -d --name $Contenedor --isolation process @limites --env-file $envFile `
        -p "${Puerto}:8000" @volumenes $Imagen | Out-Null
    Ok ($LASTEXITCODE -eq 0) "arranca con $($limites -join ' ')"

    # 3. Responde como en el servidor (Tomcat llama a /estatutos/ en el puerto publicado).
    for ($i = 0; $i -lt 60 -and -not $responde; $i++) {
        Start-Sleep -Seconds 3
        try { $responde = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "http://localhost:$Puerto/estatutos/").StatusCode -eq 200 } catch { }
    }
    Ok $responde "responde en /estatutos/"

    # 4. Usuario, privilegios y escritura en los volúmenes.
    $quien = Invoke-Docker exec $Contenedor whoami
    Ok ($quien -match "\\containeruser$") "corre como ContainerUser ($quien)"
    Invoke-Docker exec $Contenedor cmd /c "echo x> C:\Windows\prueba-sin-privilegios.txt" | Out-Null
    Ok ($LASTEXITCODE -ne 0) "no puede escribir en C:\Windows"
    Invoke-Docker exec $Contenedor cmd /c "echo nuevo>> C:\app\data\anterior.txt && echo nuevo>> C:\app\instance\anterior.txt && del C:\app\instance\anterior.txt" | Out-Null
    Ok ($LASTEXITCODE -eq 0) "modifica y borra archivos de la versión anterior"
    $archivos = "C:\app\data\estatuto.pdf", "C:\app\data\estatuto_structure.json", "C:\app\static\generated\pages\page_004.png", "C:\app\instance\app.db"
    foreach ($a in $archivos) {
        Invoke-Docker exec $Contenedor cmd /c "if exist $a (exit 0) else (exit 1)" | Out-Null
        Ok ($LASTEXITCODE -eq 0) "existe $a"
    }
    $memoria = Invoke-Docker inspect -f "{{.HostConfig.Memory}}" $Contenedor
    Ok ($memoria -eq "$(2GB)") "límite de memoria aplicado ($memoria bytes)"

    # 5. El healthcheck de la imagen también corre como ContainerUser.
    $salud = ""
    for ($i = 0; $i -lt 40 -and $salud -notin "healthy", "unhealthy"; $i++) {
        Start-Sleep -Seconds 5
        $salud = Invoke-Docker inspect -f "{{.State.Health.Status}}" $Contenedor
    }
    Ok ($salud -eq "healthy") "healthcheck ($salud)"
} finally {
    if ($script:fallos -or -not $responde) { Invoke-Docker logs --tail 60 $Contenedor | Write-Host }
    Invoke-Docker rm -f $Contenedor | Out-Null
    foreach ($v in "data", "pages", "instance") { Invoke-Docker volume rm "${Vol}_$v" | Out-Null }
    Remove-Item $envFile -Force -ErrorAction SilentlyContinue
}
Write-Host "Fallos: $script:fallos"
exit $script:fallos
