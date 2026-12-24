#!/usr/bin/env bash
# Aísla el runner de GitHub Actions de QA (estatutos-qa) y deja instalado el despliegue.
#
# Uso, en el servidor de QA, desde el clon de QA (su dueño es el usuario que despliega) y en una
# versión que traiga este script:
#   cd <clon de QA> && sudo bash deploy/qa/configurar-runner.sh
#
# Se puede repetir sin efectos adicionales. Qué hace:
#   1. Crea el usuario de sistema estatutos-runner: sin contraseña ni shell, sin sudo y fuera
#      del grupo docker. El runner corre con ese usuario, no con el dueño del clon.
#   2. Si el runner sigue en ~/actions-runner-estatutos del dueño del clon (versión anterior), lo
#      mueve a /opt/actions-runner-estatutos y lo deja como propiedad de ese usuario.
#   3. Instala como root, fuera del alcance del runner, el script de despliegue (con la carpeta del
#      clon y su dueño fijados) y el hook que valida cada trabajo antes de ejecutarlo.
#   4. Permite a estatutos-runner (y a nadie más) ejecutar con sudo solo el script de despliegue.
#   5. Reinstala el servicio del runner con ese usuario y lo inicia.
# No se pide un token nuevo a GitHub: el runner conserva su registro.
set -euo pipefail

RUNNER_USER="estatutos-runner"
RUNNER_HOME="/var/lib/estatutos-runner"
RUNNER_DIR="/opt/actions-runner-estatutos"
DEPLOY="/usr/local/sbin/estatutos-qa-deploy"
# El runner solo ejecuta hooks terminados en .sh, .ps1 o .js.
HOOK="/usr/local/sbin/estatutos-qa-validar-trabajo.sh"
SUDOERS="/etc/sudoers.d/estatutos-qa"
ORIGEN="$(cd "$(dirname "$0")" && pwd)"
# El clon de QA es el que contiene este script, y quien despliega es su dueño.
APP_DIR="$(cd "$ORIGEN/../.." && pwd)"
APP_USER="$(stat -c %U "$APP_DIR")"
RUNNER_DIR_ANTERIOR="$(getent passwd "$APP_USER" | cut -d: -f6 || true)/actions-runner-estatutos"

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
[[ -d "$APP_DIR/.git" && -f "$APP_DIR/.env.qa" ]] || fallar "Ejecútelo desde el clon de QA (con .env.qa)."
[[ "$APP_DIR" =~ ^/[A-Za-z0-9._/-]+$ ]] || fallar "La ruta del clon ($APP_DIR) tiene caracteres no admitidos."
[[ "$APP_USER" =~ ^[a-z_][a-z0-9_-]*$ && "$APP_USER" != "root" && "$APP_USER" != "$RUNNER_USER" ]] \
    || fallar "El clon debe pertenecer al usuario que despliega (no a root ni a $RUNNER_USER)."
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
desplegar="$(mktemp)"
sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@APP_USER@|$APP_USER|g" "$ORIGEN/estatutos-qa-deploy" > "$desplegar"
bash -n "$desplegar" || { rm -f "$desplegar"; fallar "El script de despliegue generado tiene errores."; }
install -o root -g root -m 0755 "$desplegar" "$DEPLOY"
rm -f "$desplegar"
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
echo "Despliegue:           $DEPLOY (clon $APP_DIR, usuario $APP_USER)"
echo "Hook de validación:   $(grep '^ACTIONS_RUNNER_HOOK_JOB_STARTED=' "$envf" | cut -d= -f2)"
info "Runner aislado. En GitHub (Settings → Actions → Runners) estatutos-qa debe aparecer como Idle."
