# Hook "job started" del runner estatutos-prod (ACTIONS_RUNNER_HOOK_JOB_STARTED en su .env).
#
# El runner lo ejecuta antes de cada job y, si termina con error, no ejecuta el job (aparece
# fallido en el paso "Set up runner"). Solo admite el job de despliegue de producción del
# workflow ci.yml de este repositorio, disparado por un push a main: cualquier otro trabajo (por
# ejemplo, un PR que modifique el workflow para usar este runner) se rechaza sin ejecutarse.
#
# deploy\configurar-runner-produccion.ps1 lo copia a C:\ProgramData\EstatutosRunner, fuera de la
# carpeta del runner y con permisos de escritura solo para administradores.
$Repo = "Coopetrol-tec/projects_calidad_frm_estatuto"
$Rama = "main"
$Job = "desplegar-produccion"

function Rechazar([string]$Motivo) {
    Write-Host "Runner estatutos-prod: trabajo rechazado ($Motivo)."
    exit 1
}

if ($env:GITHUB_REPOSITORY -cne $Repo) { Rechazar "repositorio no autorizado" }
if ($env:GITHUB_EVENT_NAME -cne "push") { Rechazar "evento '$env:GITHUB_EVENT_NAME' no autorizado" }
if ($env:GITHUB_REF -cne "refs/heads/$Rama") { Rechazar "rama no autorizada" }
if ($env:GITHUB_WORKFLOW_REF -cne "$Repo/.github/workflows/ci.yml@refs/heads/$Rama") { Rechazar "workflow no autorizado" }
if ($env:GITHUB_JOB -cne $Job) { Rechazar "job '$env:GITHUB_JOB' no autorizado" }
if ("$env:GITHUB_SHA" -cnotmatch '^[0-9a-f]{40}$') { Rechazar "commit inválido" }

Write-Host "Runner estatutos-prod: trabajo admitido ($env:GITHUB_JOB en $($env:GITHUB_SHA.Substring(0, 7)))."
exit 0
