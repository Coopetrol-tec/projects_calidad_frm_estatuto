#!/usr/bin/env bash
# Hook "job started" del runner estatutos-qa (ACTIONS_RUNNER_HOOK_JOB_STARTED en su .env).
#
# El runner lo ejecuta antes de cada job y, si termina con error, no ejecuta el job (aparece
# fallido en el paso "Set up runner"). Solo admite el job de despliegue de QA del workflow
# ci.yml de este repositorio, disparado por un push a develop: cualquier otro trabajo (por
# ejemplo, un PR que modifique el workflow para usar este runner) se rechaza sin ejecutarse.
#
# Se instala como root en /usr/local/sbin (deploy/qa/configurar-runner.sh), fuera de la
# carpeta del runner, para que el runner no pueda modificarlo. El runner exige la extensión .sh.
set -u

REPO="Coopetrol-tec/projects_calidad_frm_estatuto"
RAMA="develop"
JOB="desplegar-qa"

rechazar() { echo "Runner estatutos-qa: trabajo rechazado ($1)." >&2; exit 1; }

[[ "${GITHUB_REPOSITORY:-}" == "$REPO" ]] || rechazar "repositorio no autorizado"
[[ "${GITHUB_EVENT_NAME:-}" == "push" ]] || rechazar "evento '${GITHUB_EVENT_NAME:-}' no autorizado"
[[ "${GITHUB_REF:-}" == "refs/heads/$RAMA" ]] || rechazar "rama no autorizada"
[[ "${GITHUB_WORKFLOW_REF:-}" == "$REPO/.github/workflows/ci.yml@refs/heads/$RAMA" ]] \
    || rechazar "workflow no autorizado"
[[ "${GITHUB_JOB:-}" == "$JOB" ]] || rechazar "job '${GITHUB_JOB:-}' no autorizado"
[[ "${GITHUB_SHA:-}" =~ ^[0-9a-f]{40}$ ]] || rechazar "commit inválido"

echo "Runner estatutos-qa: trabajo admitido ($GITHUB_JOB en ${GITHUB_SHA:0:7})."
