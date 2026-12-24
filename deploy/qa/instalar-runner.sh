#!/usr/bin/env bash
# Instala (una sola vez) el runner de GitHub Actions que despliega QA en cada push a develop.
# Si el runner ya existe, no use este script: use deploy/qa/configurar-runner.sh.
#
# Uso, en el servidor de QA, como el usuario dueño del clon de QA y con el clon actualizado:
#   cd <clon de QA>
#   git fetch https://github.com/Coopetrol-tec/projects_calidad_frm_estatuto.git develop
#   git checkout --detach FETCH_HEAD
#   bash deploy/qa/instalar-runner.sh <TOKEN>
#
# El token se genera en GitHub: Settings → Actions → Runners → New self-hosted runner
# (vence en una hora). Pide la contraseña de sudo una vez. El runner queda en
# /opt/actions-runner-estatutos y corre con el usuario estatutos-runner, sin sudo ni docker.
set -euo pipefail

TOKEN="${1:-}"
REPO_URL="https://github.com/Coopetrol-tec/projects_calidad_frm_estatuto"
RUNNER_VERSION="2.339.1"
RUNNER_SHA256="54f810059f43463d2caf9d57fec2fc04fab8f57fd207c6d77be57ff7f07ba11f"
# El clon de QA es el que contiene este script, y quien lo ejecuta es su dueño.
APP_USER="$(whoami)"
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
RUNNER_USER="estatutos-runner"
RUNNER_HOME="/var/lib/estatutos-runner"
RUNNER_DIR="/opt/actions-runner-estatutos"   # debe coincidir con configurar-runner.sh

fallar() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

[[ -n "$TOKEN" ]] || fallar "Indique el token: bash deploy/qa/instalar-runner.sh <TOKEN>"

# 1. Comprobaciones previas: no se cambia nada si alguna falla.
[[ "$(stat -c %U "$APP_DIR")" == "$APP_USER" ]] || fallar "Ejecútelo como el dueño del clon $APP_DIR."
[[ "$(uname -m)" == "x86_64" ]] || fallar "Arquitectura $(uname -m): este script instala el runner linux-x64."
[[ -f "$APP_DIR/.env.qa" ]] || fallar "No existe $APP_DIR/.env.qa."
[[ -z "$(git -C "$APP_DIR" status --porcelain --untracked-files=no)" ]] \
    || fallar "Hay cambios locales sin commit en $APP_DIR: el despliegue automático los rechazaría."
[[ ! -f "$RUNNER_DIR/.runner" ]] || fallar "Ya hay un runner configurado en $RUNNER_DIR (use configurar-runner.sh)."
[[ ! -f "$HOME/actions-runner-estatutos/.runner" ]] \
    || fallar "Ya hay un runner en $HOME/actions-runner-estatutos: use sudo bash deploy/qa/configurar-runner.sh."
curl -fsS -o /dev/null --max-time 15 https://api.github.com \
    || fallar "El servidor no alcanza https://api.github.com: el runner necesita salida HTTPS hacia GitHub."
sudo -v || fallar "Se necesita sudo para instalar el servicio y el permiso de despliegue."
sudo docker info >/dev/null 2>&1 || fallar "Docker no responde."
sudo docker compose version >/dev/null 2>&1 || fallar "Falta el plugin docker compose."

# 2. Usuario dedicado (sin contraseña, sin shell, sin sudo ni docker).
if ! id "$RUNNER_USER" >/dev/null 2>&1; then
    info "Creando el usuario $RUNNER_USER"
    sudo useradd --system --user-group --create-home --home-dir "$RUNNER_HOME" \
        --shell /usr/sbin/nologin "$RUNNER_USER"
fi

# 3. Descargar y verificar el runner.
info "Descargando el runner $RUNNER_VERSION"
archivo="$(mktemp -d)/actions-runner-linux-x64-$RUNNER_VERSION.tar.gz"
curl -fsSL -o "$archivo" "https://github.com/actions/runner/releases/download/v$RUNNER_VERSION/$(basename "$archivo")"
echo "$RUNNER_SHA256  $archivo" | sha256sum -c --quiet - || { rm -f "$archivo"; fallar "El checksum del runner no coincide."; }
sudo install -d -m 0750 "$RUNNER_DIR"
sudo tar xzf "$archivo" -C "$RUNNER_DIR"
sudo chown -R "$RUNNER_USER:$RUNNER_USER" "$RUNNER_DIR"
rm -rf "$(dirname "$archivo")"

# El runner (.NET) necesita libicu; installdependencies.sh la instala si falta.
if ! ldconfig -p | grep -q libicu; then
    info "Instalando dependencias del runner"
    (cd "$RUNNER_DIR" && sudo ./bin/installdependencies.sh)
fi

# 4. Registrar el runner con el usuario dedicado.
info "Registrando el runner estatutos-qa"
(cd "$RUNNER_DIR" && sudo -u "$RUNNER_USER" ./config.sh --unattended --url "$REPO_URL" --token "$TOKEN" \
    --name estatutos-qa --labels estatutos-qa --work _work)

# 5. Servicio, script de despliegue, hook de validación y permiso de sudo.
sudo bash "$APP_DIR/deploy/qa/configurar-runner.sh"
