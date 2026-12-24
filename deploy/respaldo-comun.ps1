# Funciones compartidas por actualizar.ps1, respaldo-diario.ps1, restaurar-respaldo.ps1,
# probar-restauracion.ps1 y las pruebas de tests\.
# Solo define funciones: se carga con ". $PSScriptRoot\respaldo-comun.ps1".
#
# Formato de un respaldo cifrado (.dump.enc):
#   "ESTRESP1" (8 bytes) | sal (16) | IV (16) | HMAC-SHA256 (32) | datos cifrados con AES-256-CBC
# De la clave de respaldo y la sal se derivan, con PBKDF2-SHA256, una clave de cifrado y otra de
# autenticación. El HMAC cubre la cabecera y los datos cifrados: si la clave no es la correcta o
# el archivo fue alterado, no se descifra.

$Script:RespaldoMagia = [Text.Encoding]::ASCII.GetBytes("ESTRESP1")
$Script:RespaldoIteraciones = 200000
$Script:RespaldoCabecera = 72   # magia + sal + IV + HMAC

# Valor de una variable en un archivo .env ("" si no está).
function Get-ValorEnv([string]$Archivo, [string]$Nombre) {
    $linea = Get-Content $Archivo | Where-Object { $_ -match "^$Nombre=" } | Select-Object -First 1
    if ($linea) { ($linea -replace "^$Nombre=", "").Trim() } else { "" }
}

# Separa la contraseña de una URL postgresql://usuario:clave@host:puerto/base, para pasarla a
# pg_dump en PGPASSWORD y no en la línea de comandos (visible en la lista de procesos).
function Get-ConexionPg([string]$Url) {
    $m = [regex]::Match($Url, '^(?<esquema>postgres(?:ql)?://)(?:(?<usuario>[^:@/]*)(?::(?<clave>[^@/]*))?@)?(?<resto>[^@]+)$')
    if (-not $m.Success) { throw "DATABASE_URL no tiene el formato postgresql://usuario:clave@host:puerto/base." }
    $usuario = $m.Groups['usuario'].Value
    $prefijo = if ($usuario) { "$usuario@" } else { "" }
    [pscustomobject]@{
        Url   = $m.Groups['esquema'].Value + $prefijo + $m.Groups['resto'].Value
        Clave = [Uri]::UnescapeDataString($m.Groups['clave'].Value)
    }
}

# Servidor, puerto y base de una URL postgresql://usuario:clave@host:puerto/base?opciones.
function Get-DestinoPg([string]$Url) {
    $m = [regex]::Match($Url, '^postgres(?:ql)?://(?:[^@]*@)?(?<host>[^:/?@]+)(?::(?<puerto>\d+))?/(?<base>[^/?]+)')
    if (-not $m.Success) { throw "DATABASE_URL no tiene el formato postgresql://usuario:clave@host:puerto/base." }
    [pscustomobject]@{
        Servidor = $m.Groups['host'].Value
        Puerto   = if ($m.Groups['puerto'].Success) { [int]$m.Groups['puerto'].Value } else { 5432 }
        Base     = [Uri]::UnescapeDataString($m.Groups['base'].Value)
    }
}

# Indica si un servidor es este mismo equipo: localhost, su nombre o una IP de sus interfaces (por
# ejemplo, la del adaptador de Docker por la que entran los contenedores). pg_hba.conf suele admitir
# al usuario administrador de PostgreSQL solo por la dirección local.
function Test-DireccionLocal([string]$Servidor) {
    if ($Servidor -in @("localhost", "127.0.0.1", "::1", [Environment]::MachineName)) { return $true }
    try {
        $propias = [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
            ForEach-Object { $_.GetIPProperties().UnicastAddresses } |
            ForEach-Object { $_.Address.ToString() }
    } catch { return $false }
    return ($Servidor -in @($propias))
}

# Ejecuta un comando nativo sin que su salida de error lo convierta en error fatal (PowerShell 5.1
# con ErrorActionPreference=Stop); el resultado se comprueba después con $LASTEXITCODE.
# En Windows PowerShell, la salida se lee con la página de códigos ANSI del sistema (la que usan las
# herramientas de PostgreSQL) y no con la de la consola: si no, «falló» se lee «fall¾».
function Invoke-Nativo([scriptblock]$Bloque) {
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $codificacion = $null
    if ($PSVersionTable.PSEdition -ne "Core") {
        try { $codificacion = [Console]::OutputEncoding; [Console]::OutputEncoding = [Text.Encoding]::Default }
        catch { $codificacion = $null }   # sin consola (tarea programada): se deja como está
    }
    try { & $Bloque } finally {
        $ErrorActionPreference = $previo
        if ($codificacion) { try { [Console]::OutputEncoding = $codificacion } catch { } }
    }
}

# Ruta de pg_dump / pg_restore: la del PATH o la de la instalación de PostgreSQL más reciente.
function Find-HerramientaPg([string]$Nombre) {
    $ruta = (Get-Command $Nombre -ErrorAction SilentlyContinue).Source
    if (-not $ruta) {
        $ruta = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\$Nombre.exe" -ErrorAction SilentlyContinue |
            Sort-Object { [int]($_.Directory.Parent.Name -replace '\D', '') } -Descending |
            Select-Object -First 1 -ExpandProperty FullName
    }
    $ruta
}

function Get-ClavesRespaldo([string]$Secreto, [byte[]]$Sal) {
    $kdf = New-Object System.Security.Cryptography.Rfc2898DeriveBytes(
        $Secreto, $Sal, $Script:RespaldoIteraciones, [System.Security.Cryptography.HashAlgorithmName]::SHA256)
    try { $b = $kdf.GetBytes(64) } finally { $kdf.Dispose() }
    [pscustomobject]@{ Cifrado = [byte[]]$b[0..31]; Autenticacion = [byte[]]$b[32..63] }
}

function Get-HmacRespaldo([string]$Ruta, [byte[]]$Clave, [byte[]]$Cabecera) {
    $hmac = New-Object System.Security.Cryptography.HMACSHA256(, $Clave)
    $fs = [IO.File]::OpenRead($Ruta)
    try {
        $hmac.TransformBlock($Cabecera, 0, $Cabecera.Length, $null, 0) | Out-Null
        $fs.Seek($Script:RespaldoCabecera, [IO.SeekOrigin]::Begin) | Out-Null
        $buf = New-Object byte[] 1048576
        while (($n = $fs.Read($buf, 0, $buf.Length)) -gt 0) { $hmac.TransformBlock($buf, 0, $n, $null, 0) | Out-Null }
        $hmac.TransformFinalBlock((New-Object byte[] 0), 0, 0) | Out-Null
        , [byte[]]$hmac.Hash
    } finally { $fs.Dispose(); $hmac.Dispose() }
}

function Test-BytesIguales([byte[]]$A, [byte[]]$B) {
    if ($A.Length -ne $B.Length) { return $false }
    $dif = 0
    for ($i = 0; $i -lt $A.Length; $i++) { $dif = $dif -bor ($A[$i] -bxor $B[$i]) }
    $dif -eq 0
}

# Lee la clave de respaldo (texto de al menos 32 caracteres).
function Read-ClaveRespaldo([string]$Archivo) {
    if (-not (Test-Path $Archivo)) { throw "No existe la clave de respaldo $Archivo." }
    $secreto = (Get-Content $Archivo -Raw).Trim()
    if ($secreto.Length -lt 32) { throw "La clave de respaldo de $Archivo es demasiado corta." }
    $secreto
}

function Protect-Respaldo([string]$Entrada, [string]$Salida, [string]$Secreto) {
    $sal = New-Object byte[] 16
    $iv = New-Object byte[] 16
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($sal); $rng.GetBytes($iv) } finally { $rng.Dispose() }
    $claves = Get-ClavesRespaldo $Secreto $sal
    [byte[]]$cabecera = $Script:RespaldoMagia + $sal + $iv

    $aes = [System.Security.Cryptography.Aes]::Create()
    $aes.KeySize = 256; $aes.Key = $claves.Cifrado; $aes.IV = $iv
    $aes.Mode = [System.Security.Cryptography.CipherMode]::CBC
    $aes.Padding = [System.Security.Cryptography.PaddingMode]::PKCS7
    $flujoSalida = [IO.File]::Open($Salida, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    $flujoEntrada = $null; $cifrador = $null
    try {
        $flujoSalida.Write($cabecera, 0, $cabecera.Length)
        $flujoSalida.Write((New-Object byte[] 32), 0, 32)   # el HMAC se escribe al final
        $cifrador = New-Object System.Security.Cryptography.CryptoStream(
            $flujoSalida, $aes.CreateEncryptor(), [System.Security.Cryptography.CryptoStreamMode]::Write)
        $flujoEntrada = [IO.File]::OpenRead($Entrada)
        $flujoEntrada.CopyTo($cifrador)
        $cifrador.FlushFinalBlock()
    } finally {
        if ($flujoEntrada) { $flujoEntrada.Dispose() }
        if ($cifrador) { $cifrador.Dispose() }
        $flujoSalida.Dispose(); $aes.Dispose()
    }
    $mac = Get-HmacRespaldo $Salida $claves.Autenticacion $cabecera
    $fs = [IO.File]::Open($Salida, [IO.FileMode]::Open, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $fs.Seek(40, [IO.SeekOrigin]::Begin) | Out-Null; $fs.Write($mac, 0, 32) } finally { $fs.Dispose() }
}

function Unprotect-Respaldo([string]$Entrada, [string]$Salida, [string]$Secreto) {
    $cabecera = New-Object byte[] $Script:RespaldoCabecera
    $fs = [IO.File]::OpenRead($Entrada)
    try { $leidos = $fs.Read($cabecera, 0, $cabecera.Length) } finally { $fs.Dispose() }
    if ($leidos -ne $cabecera.Length -or -not (Test-BytesIguales ([byte[]]$cabecera[0..7]) $Script:RespaldoMagia)) {
        throw "$Entrada no es un respaldo cifrado de estatutos."
    }
    $claves = Get-ClavesRespaldo $Secreto ([byte[]]$cabecera[8..23])
    $mac = Get-HmacRespaldo $Entrada $claves.Autenticacion ([byte[]]$cabecera[0..39])
    if (-not (Test-BytesIguales $mac ([byte[]]$cabecera[40..71]))) {
        throw "La clave no corresponde a $Entrada o el archivo fue alterado: no se descifra."
    }

    $aes = [System.Security.Cryptography.Aes]::Create()
    $aes.KeySize = 256; $aes.Key = $claves.Cifrado; $aes.IV = [byte[]]$cabecera[24..39]
    $aes.Mode = [System.Security.Cryptography.CipherMode]::CBC
    $aes.Padding = [System.Security.Cryptography.PaddingMode]::PKCS7
    $flujoEntrada = [IO.File]::OpenRead($Entrada)
    $descifrador = $null; $flujoSalida = $null
    try {
        $flujoEntrada.Seek($Script:RespaldoCabecera, [IO.SeekOrigin]::Begin) | Out-Null
        $descifrador = New-Object System.Security.Cryptography.CryptoStream(
            $flujoEntrada, $aes.CreateDecryptor(), [System.Security.Cryptography.CryptoStreamMode]::Read)
        $flujoSalida = [IO.File]::Open($Salida, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        $descifrador.CopyTo($flujoSalida)
    } finally {
        if ($flujoSalida) { $flujoSalida.Dispose() }
        if ($descifrador) { $descifrador.Dispose() }
        $flujoEntrada.Dispose(); $aes.Dispose()
    }
}

# Límites de recursos de cada contenedor de la aplicación: un pico (p. ej. al procesar un Estatuto
# nuevo) no agota el servidor, que comparte con PostgreSQL, Tomcat y el otro entorno.
function Get-LimitesContenedor {
    $cpus = [Math]::Min(2, [Environment]::ProcessorCount)
    return @("--memory", "2g", "--cpus", "$cpus")
}

# Desde 1.5.0 la imagen corre como ContainerUser, sin privilegios de administrador. Un volumen
# nuevo, o uno creado por una versión anterior, solo lo modifica ContainerAdministrator: se le da a
# ContainerUser permiso de modificación heredable. Es idempotente y una imagen anterior (que corre
# como administrador) funciona igual, así que también sirve al revertir. ContainerUser se indica
# por su SID (S-1-5-93-2-2, la cuenta virtual "User Manager\ContainerUser"): icacls no resuelve el nombre.
# $Volumenes: los argumentos "-v volumen:carpeta" de docker run. Devuelve $true si lo logró.
function Set-PermisosVolumenes([string]$Imagen, [string[]]$Volumenes) {
    $carpetas = foreach ($v in $Volumenes) { if ($v -ne "-v") { $v.Substring($v.IndexOf(":") + 1) } }
    $comando = ($carpetas | ForEach-Object { "icacls $_ /grant *S-1-5-93-2-2:(OI)(CI)M /Q" }) -join " && "
    $previo = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        docker run --rm --isolation process --user ContainerAdministrator @Volumenes $Imagen cmd /c $comando | Out-Null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $previo
    }
}

# Carpeta con acceso solo para SYSTEM y administradores (sin herencia). SID: independiente del idioma.
function Set-CarpetaPrivada([string]$Ruta) {
    New-Item -ItemType Directory -Force $Ruta | Out-Null
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in "S-1-5-18", "S-1-5-32-544") {
        $cuenta = New-Object System.Security.Principal.SecurityIdentifier($sid)
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
            $cuenta, "FullControl", "ContainerInherit,ObjectInherit", "None", "Allow")))
    }
    $acl.SetOwner((New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-544")))
    Set-Acl -Path $Ruta -AclObject $acl
}
