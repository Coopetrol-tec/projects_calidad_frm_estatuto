#!/usr/bin/env bash
# Aísla el runner de GitHub Actions de QA (estatutos-qa) y deja instalado el despliegue.
#
# Uso, en el servidor de QA, con el clon en una versión que traiga este script:
#   cd ~/estatutos-qa && sudo bash deploy/qa/configurar-runner.sh
#
# Se puede repetir sin efectos adicionales. Qué hace:
#   1. Crea el usuario de sistema estatutos-runner: sin contraseña ni shell, sin sudo y fuera
#      del grupo docker. El runner corre con ese usuario, no con pqrs.
#   2. Si el runner sigue en /home/pqrs/actions-runner-estatutos, lo mueve a
#      /opt/actions-runner-estatutos y lo deja como propiedad de ese usuario.
#   3. Instala como root, fuera del alcance del runner, el script de despliegue y el hook que
#      valida cada trabajo antes de ejecutarlo.
#   4. Permite a estatutos-runner (y ya no a pqrs) ejecutar con sudo solo el script de despliegue.
#   5. Reinstala el servicio del runner con ese usuario y lo inicia.
# No se pide un token nuevo a GitHub: el runner conserva su registro.
set -euo pipefail

RUNNER_USER="estatutos-runner"
RUNNER_HOME="/var/lib/estatutos-runner"
RUNNER_DIR="/opt/actions-runner-estatutos"
RUNNER_DIR_ANTERIOR="/home/pqrs/actions-runner-estatutos"
APP_DIR="/home/pqrs/estatutos-qa"
DEPLOY="/usr/local/sbin/estatutos-qa-deploy"
# El runner solo ejecuta hooks terminados en .sh, .ps1 o .js.
HOOK="/usr/local/sbin/estatutos-qa-validar-trabajo.sh"
SUDOERS="/etc/sudoers.d/estatutos-qa"
ORIGEN="$(cd "$(dirname "$0")" && pwd)"

fallar() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }
trabajando() { pgrep -f -- "$1/bin/Runner.Worker" >/dev/null 2>&1; }
detener_servicio() {  # $1 = carpeta del runner
    if [[ -f "$1/.service" ]]; then
        (cd "$1" && ./svc.sh stop && ./svc.sh uninstall)
    fi
}

# 1. Comprobaciones previas: no se cambia nada si alguna falla.
[[ "$(id -u)" == "0" ]] || fallar "Ejecútelo con sudo: sudo bash deploy/qa/configurar-runner.sh"
[[ "$ORIGEN" == "$APP_DIR/deploy/qa" ]] || fallar "Ejecútelo desde el clon $APP_DIR."
for f in estatutos-qa-deploy estatutos-qa-validar-trabajo.sh; do
    [[ -f "$ORIGEN/$f" ]] || fallar "Falta $ORIGEN/$f (actualice el clon)."
    bash -n "$ORIGEN/$f" || fallar "$f tiene errores de sintaxis."
done
if [[ -f "$RUNNER_DIR_ANTERIOR/.runner" && -f "$RUNNER_DIR/.runner" ]]; then
    fallar "Hay un runner configurado en $RUNNER_DIR_ANTERIOR y otro en $RUNNER_DIR; deje solo uno."
fi
if [[ -f "$RUNNER_DIR_ANTERIOR/.runner" ]]; then
    actual="$RUNNER_DIR_ANTERIOR"
elif [[ -f "$RUNNER_DIR/.runner" ]]; then
    actual="$RUNNER_DIR"
else
    fallar "No hay un runner configurado; instálelo con deploy/qa/instalar-runner.sh."
fi
trabajando "$actual" && fallar "El runner está ejecutando un trabajo; espere a que termine y repita."
command -v visudo >/dev/null || fallar "Falta visudo."

# 2. Usuario dedicado, sin privilegios.
if ! id "$RUNNER_USER" >/dev/null 2>&1; then
    info "Creando el usuario $RUNNER_USER"
    useradd --system --user-group --create-home --home-dir "$RUNNER_HOME" \
        --shell /usr/sbin/nologin "$RUNNER_USER"
fi
for grupo in sudo admin wheel docker adm lxd; do
    if id -nG "$RUNNER_USER" | tr ' ' '\n' | grep -qx "$grupo"; then
        info "Quitando a $RUNNER_USER del grupo $grupo"
        gpasswd -d "$RUNNER_USER" "$grupo" >/dev/null
    fi
done

# 3. Detener el servicio actual y mover el runner a su carpeta definitiva.
info "Deteniendo el servicio del runner"
detener_servicio "$actual"
if [[ "$actual" != "$RUNNER_DIR" ]]; then
    info "Moviendo el runner a $RUNNER_DIR"
    mv "$actual" "$RUNNER_DIR"
fi
chown -R "$RUNNER_USER:$RUNNER_USER" "$RUNNER_DIR"
chmod 750 "$RUNNER_DIR"

# 4. Script de despliegue y hook: de root y fuera de la carpeta del runner.
info "Instalando $DEPLOY y $HOOK"
install -o root -g root -m 0755 "$ORIGEN/estatutos-qa-deploy" "$DEPLOY"
install -o root -g root -m 0755 "$ORIGEN/estatutos-qa-validar-trabajo.sh" "$HOOK"
rm -f /usr/local/sbin/estatutos-qa-validar-trabajo   # nombre anterior, sin extensión

envf="$RUNNER_DIR/.env"
touch "$envf"
sed -i '/^ACTIONS_RUNNER_HOOK_JOB_STARTED=/d' "$envf"
[[ -s "$envf" && -n "$(tail -c1 "$envf")" ]] && echo >> "$envf"
echo "ACTIONS_RUNNER_HOOK_JOB_STARTED=$HOOK" >> "$envf"
chown "$RUNNER_USER:$RUNNER_USER" "$envf"

# 5. sudo sin contraseña solo para el script de despliegue, y solo para el usuario del runner.
info "Actualizando el permiso de despliegue ($SUDOERS)"
regla="$(mktemp)"
printf '# Runner de GitHub Actions de estatutos (QA): solo puede ejecutar el despliegue.\n%s ALL=(root) NOPASSWD: %s\n' \
    "$RUNNER_USER" "$DEPLOY" > "$regla"
visudo -cf "$regla" >/dev/null || { rm -f "$regla"; fallar "La regla de sudoers no es válida."; }
install -o root -g root -m 0440 "$regla" "$SUDOERS"
rm -f "$regla"

# 6. Servicio con el usuario dedicado.
info "Instalando el servicio con el usuario $RUNNER_USER"
cd "$RUNNER_DIR"
./svc.sh install "$RUNNER_USER"
./svc.sh start
servicio="$(cat .service)"
sleep 5
systemctl is-active --quiet "$servicio" || fallar "El servicio $servicio no quedó activo; revise: journalctl -u $servicio"

# 7. Verificaciones finales.
sudo -n -l -U "$RUNNER_USER" "$DEPLOY" >/dev/null || fallar "El permiso de despliegue no quedó activo."
if sudo -n -l -U "$RUNNER_USER" /bin/bash >/dev/null 2>&1; then
    fallar "$RUNNER_USER puede ejecutar otros comandos con sudo; revise /etc/sudoers.d."
fi
grupos="$(id -nG "$RUNNER_USER")"
[[ " $grupos " != *" docker "* && " $grupos " != *" sudo "* ]] || fallar "$RUNNER_USER sigue en docker o sudo."

echo "Usuario del servicio: $(systemctl show -p User --value "$servicio") (grupos: $grupos)"
echo "Hook de validación:   $(grep '^ACTIONS_RUNNER_HOOK_JOB_STARTED=' "$envf" | cut -d= -f2)"
info "Runner aislado. En GitHub (Settings → Actions → Runners) estatutos-qa debe aparecer como Idle."
