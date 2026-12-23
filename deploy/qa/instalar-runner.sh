#!/usr/bin/env bash
# Instala (una sola vez) el runner de GitHub Actions que despliega QA en cada push a develop.
#
# Uso, como pqrs en el servidor de QA, con el clon actualizado:
#   cd ~/estatutos-qa
#   git fetch https://github.com/Coopetrol-tec/projects_calidad_frm_estatuto.git develop
#   git checkout --detach FETCH_HEAD
#   bash deploy/qa/instalar-runner.sh <TOKEN>
#
# El token se genera en GitHub: Settings → Actions → Runners → New self-hosted runner
# (vence en una hora). Pide la contraseña de sudo una vez.
set -euo pipefail

TOKEN="${1:-}"
REPO_URL="https://github.com/Coopetrol-tec/projects_calidad_frm_estatuto"
RUNNER_VERSION="2.339.1"
RUNNER_SHA256="54f810059f43463d2caf9d57fec2fc04fab8f57fd207c6d77be57ff7f07ba11f"
APP_USER="pqrs"
APP_DIR="/home/pqrs/estatutos-qa"
RUNNER_DIR="/home/pqrs/actions-runner-estatutos"   # debe coincidir con RUNNER_WORK de estatutos-qa-deploy

fallar() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

[[ -n "$TOKEN" ]] || fallar "Indique el token: bash deploy/qa/instalar-runner.sh <TOKEN>"

# 1. Comprobaciones previas: no se cambia nada si alguna falla.
[[ "$(whoami)" == "$APP_USER" ]] || fallar "Ejecútelo como $APP_USER."
[[ "$(uname -m)" == "x86_64" ]] || fallar "Arquitectura $(uname -m): este script instala el runner linux-x64."
[[ "$(cd "$(dirname "$0")/../.." && pwd)" == "$APP_DIR" ]] || fallar "Ejecútelo desde el clon $APP_DIR."
[[ -f "$APP_DIR/.env.qa" ]] || fallar "No existe $APP_DIR/.env.qa."
[[ -z "$(git -C "$APP_DIR" status --porcelain --untracked-files=no)" ]] \
    || fallar "Hay cambios locales sin commit en $APP_DIR: el despliegue automático los rechazaría."
[[ ! -f "$RUNNER_DIR/.runner" ]] || fallar "Ya hay un runner configurado en $RUNNER_DIR."
curl -fsS -o /dev/null --max-time 15 https://api.github.com \
    || fallar "El servidor no alcanza https://api.github.com: el runner necesita salida HTTPS hacia GitHub."
sudo -v || fallar "Se necesita sudo para instalar el servicio y el permiso de despliegue."
sudo docker info >/dev/null 2>&1 || fallar "Docker no responde."
sudo docker compose version >/dev/null 2>&1 || fallar "Falta el plugin docker compose."

# 2. Descargar y verificar el runner.
info "Descargando el runner $RUNNER_VERSION"
mkdir -p "$RUNNER_DIR"
cd "$RUNNER_DIR"
archivo="actions-runner-linux-x64-$RUNNER_VERSION.tar.gz"
curl -fsSL -o "$archivo" "https://github.com/actions/runner/releases/download/v$RUNNER_VERSION/$archivo"
echo "$RUNNER_SHA256  $archivo" | sha256sum -c --quiet - || { rm -f "$archivo"; fallar "El checksum del runner no coincide."; }
tar xzf "$archivo"
rm -f "$archivo"

# El runner (.NET) necesita libicu; installdependencies.sh la instala si falta.
if ! ldconfig -p | grep -q libicu; then
    info "Instalando dependencias del runner"
    sudo ./bin/installdependencies.sh
fi

# 3. Registrar el runner y dejarlo como servicio (arranca solo con el servidor).
info "Registrando el runner estatutos-qa"
./config.sh --unattended --url "$REPO_URL" --token "$TOKEN" \
    --name estatutos-qa --labels estatutos-qa --work _work
sudo ./svc.sh install "$APP_USER"
sudo ./svc.sh start

# 4. Permiso de despliegue: sudo sin contraseña SOLO para un script propiedad de root,
#    que el runner no puede modificar.
info "Instalando el permiso de despliegue"
sudo install -o root -g root -m 0755 "$APP_DIR/deploy/qa/estatutos-qa-deploy" /usr/local/sbin/estatutos-qa-deploy
regla="$(mktemp)"
echo "$APP_USER ALL=(root) NOPASSWD: /usr/local/sbin/estatutos-qa-deploy" > "$regla"
sudo visudo -cf "$regla" >/dev/null || { rm -f "$regla"; fallar "La regla de sudoers no es válida."; }
sudo install -o root -g root -m 0440 "$regla" /etc/sudoers.d/estatutos-qa
rm -f "$regla"
sudo -n -l /usr/local/sbin/estatutos-qa-deploy >/dev/null || fallar "El permiso de despliegue no quedó activo."

sudo ./svc.sh status | sed -n '1,6p'
info "Runner instalado. En GitHub (Settings → Actions → Runners) debe aparecer estatutos-qa como Idle."
