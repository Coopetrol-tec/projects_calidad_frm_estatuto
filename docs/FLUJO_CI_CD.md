# Flujo de trabajo y CI/CD

## Ramas

Solo existen dos ramas:

| Rama | Es | Se despliega en | Quién escribe |
|---|---|---|---|
| `main` | La versión estable, la única en producción | Producción (`https://sistemas.coopetrol.coop:8546/estatutos/`), con aprobación | Solo `Coopetrol-tec`, fusionando un PR desde `develop` |
| `develop` | La versión en pruebas | QA (red interna), automático | El equipo, por PR aprobado por `Coopetrol-tec`; `Coopetrol-tec` también con push directo |

No se pueden crear otras ramas en el repositorio (lo impide una regla): los colaboradores proponen
sus cambios desde un fork.

```text
  equipo ── PR (fork) ──► develop ──► Pruebas ──► Desplegar en QA (automático)
                        │
                        └── PR develop → main  (solo Coopetrol-tec puede fusionarlo)
                                 │
  main ◄── merge ────────────────┘
    └──► Pruebas ──► [Aprobación de Coopetrol-tec] ──► Desplegar en producción ──► tag vX.Y.Z
```

## Trabajo diario

1. Trabaje sobre `develop` actualizado.
   - **Colaboradores**: en su fork, cree una rama desde `develop`, haga commit y abra un PR hacia
     `develop` del repositorio. El CI ejecuta las pruebas en el PR; `Coopetrol-tec` lo revisa,
     lo aprueba y lo fusiona.
   - **`Coopetrol-tec`**: puede hacer commit y `git push` directo a `develop`.
2. Cada cambio que llega a `develop` ejecuta las pruebas y, si pasan, se despliega en QA. El avance
   se ve en la pestaña **Actions** del repositorio.
3. Si las pruebas fallan, no se despliega nada: corrija y vuelva a enviar el cambio.

El job **Pruebas** (obligatorio para fusionar en `develop` y en `main`) comprueba:

| Paso | Falla si |
|---|---|
| Instalar dependencias | un paquete no coincide con el hash de `requirements-dev.lock` |
| Los `.lock` corresponden a `requirements*.txt` | se cambió un `.txt` sin regenerar su `.lock` |
| `pip-audit` | alguna dependencia fijada tiene una vulnerabilidad conocida |
| `bandit` | hay un hallazgo de seguridad de severidad media o alta en el código |
| `ruff` | una regla de `pyproject.toml` no se cumple (errores frecuentes, imports, líneas de más de 120 caracteres) |
| `mypy` | un tipo no es coherente en los módulos listados en `pyproject.toml` |
| Scripts de despliegue | un `.sh` o `.ps1` no compila, o un `.ps1` con tildes no tiene BOM |
| Hooks y cifrado de respaldos | el hook de un runner admite un trabajo que debe rechazar, o el cifrado no se descifra igual |
| Pruebas (SQLite) | falla una prueba o la cobertura baja del 75 % |
| Pruebas con PostgreSQL | falla un flujo contra PostgreSQL 16 (servicio del job) |

El job **Extremo a extremo y accesibilidad** corre en paralelo: levanta la aplicación y recorre en
Google Chrome los flujos del asociado (validar, proponer, finalizar), de la Comisión (buscar y decidir) y
del Administrador (cargar la base, exportar el Excel, crear un usuario). En cada pantalla axe-core
revisa WCAG 2.1 A y AA y el job falla ante un hallazgo grave o crítico. Los despliegues a QA y a
producción esperan a los dos jobs.

El job **Imagen de Windows sin privilegios** (runner `windows-2025`) construye `Dockerfile.windows`
y ejecuta `tests/probar-imagen-windows.ps1`: la aplicación corre como `ContainerUser`, puede usar
volúmenes creados por una versión anterior después de `Set-PermisosVolumenes`, arranca con los
límites de recursos y pasa el healthcheck. Tarda varios minutos; no frena a QA (imagen de Linux),
pero el despliegue a producción lo espera.

## Dependencias

`requirements.txt` y `requirements-dev.txt` declaran rangos; las imágenes Docker y el CI instalan
desde `requirements.lock` y `requirements-dev.lock`, con versiones exactas y hashes, válidos en
Linux y Windows. Después de cambiar un `.txt`, o para actualizar una dependencia, regenere los dos
`.lock` (con `uv`, que viene en `requirements-dev.lock`) y súbalos en el mismo commit:

```bash
python -m uv pip compile --universal --python-version 3.12 --generate-hashes requirements.txt -o requirements.lock
python -m uv pip compile --universal --python-version 3.12 --generate-hashes requirements-dev.txt -c requirements.lock -o requirements-dev.lock
```

Sin `--upgrade` conserva las versiones fijadas; para actualizar una sola agregue
`--upgrade-package <nombre>` a ambos comandos (todas: `--upgrade`). Ante una alerta de `pip-audit`
o de Dependabot, actualice el paquete así en `develop`.

Las imágenes base (`Dockerfile`, `Dockerfile.windows` y `postgres` de `docker-compose.qa.yml`) se
fijan por digest y Dependabot propone cada semana las nuevas. El `postgres` del job **Pruebas** en
`ci.yml` no lo actualiza Dependabot: cuando cambie el de Compose, copie el mismo digest. Una imagen
base nueva de Windows puede tardar varios minutos en descargarse durante el despliegue.

## Publicar una versión en producción

1. En `develop`, suba el número en `VERSION` (p. ej. `1.1.2` → `1.2.0`) y describa los cambios
   en `CHANGELOG.md`. Haga push y valide en QA.
2. En GitHub, abra un PR **de `develop` a `main`**. El CI comprueba que:
   - las pruebas pasen;
   - el PR venga de `develop`;
   - la versión de `VERSION` no esté publicada todavía.
3. `Coopetrol-tec` fusiona el PR con **Create a merge commit**.
4. El job **Desplegar en producción** queda esperando: `Coopetrol-tec` entra a la ejecución en
   **Actions** y pulsa **Review deployments → produccion → Approve and deploy**.
5. Al terminar bien, el CI crea el tag `vX.Y.Z`.

Cada versión queda como imagen Docker propia en el servidor, con respaldo de la base previo.

## Volver a una versión anterior

- **Producción** (en el servidor, PowerShell como Administrador):
  `powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Revertir`
  (o `-Revertir -A 1.1.1` para una versión concreta).
- **QA**: `cd ~/estatutos-qa && sudo deploy/qa.sh revertir`.
- Para que el código vuelva atrás de forma permanente, revierta el commit en `develop`
  (`git revert`) y publique una versión nueva.

---

# Configuración inicial (una sola vez)

La cuenta `Coopetrol-tec` es personal y está en plan **Free**; como el repositorio es **público**,
las reglas de ramas y los entornos con aprobación están disponibles sin costo. Todo se hace con la
cuenta `Coopetrol-tec` en `https://github.com/Coopetrol-tec/projects_calidad_frm_estatuto`.

> **Orden importante:** configure los pasos 1 a 4 **antes** de activar los despliegues (paso 7).

**Estado (2026-12-23):** configuración completa. Runners `estatutos-qa` y `estatutos-prod`
instalados y `CICD_QA_ACTIVO` / `CICD_PRODUCCION_ACTIVO` en `true`: QA se despliega en cada push a
`develop` y producción al fusionar en `main`, tras la aprobación de `Coopetrol-tec`.
Runner de QA aislado (`configurar-runner.sh`), hook del runner de producción
(`configurar-runner-produccion.ps1`) y respaldo diario cifrado (`programar-respaldo.ps1 -SoloLocal`)
en funcionamiento. Pendiente: la carpeta externa para la copia del respaldo diario.

## 1. Opciones generales — *Settings → General*

- **Default branch**: `main`.
- En **Pull Requests**: deje marcado solo **Allow merge commits** (desmarque *squash* y *rebase*;
  si `main` y `develop` divergen en historia, cada PR traería conflictos).
- Deje **sin** marcar **Automatically delete head branches**: la rama de origen de todos los PR es
  `develop`, y GitHub intentaría borrarla en cada fusión.

## 2. Acciones — *Settings → Actions → General*

- **Fork pull request workflows from outside collaborators**: *Require approval for all external
  contributors*. El repositorio es público y hay runners en servidores internos.
- **Workflow permissions**: *Read repository contents and packages permissions*.
- **Actions permissions**: *Allow Coopetrol-tec, and select non-Coopetrol-tec, actions and reusable
  workflows*, con solo **Allow actions created by GitHub** marcado, y **Require actions to be pinned
  to a full-length commit SHA**. El workflow usa únicamente `actions/checkout` y `actions/setup-python`,
  fijadas por SHA; Dependabot propone las versiones nuevas.

## 3. Entornos — *Settings → Environments*

| Entorno | Deployment branches | Required reviewers |
|---|---|---|
| `qa` | *Selected branches*: `develop` | ninguno |
| `produccion` | *Selected branches*: `main` | `Coopetrol-tec` (deje **sin** marcar *Prevent self-review*) |

## 4. Reglas de ramas — *Settings → Rules → Rulesets → New branch ruleset*

Cree cuatro rulesets con **Enforcement status: Active**. `main` usa dos: la excepción del
administrador solo debe saltar la regla de quién fusiona, nunca las pruebas, y cada excepción
vale para todo el ruleset en el que se define.

**a) `main protegida`** (sin excepciones)
- *Target branches*: **Include default branch**.
- *Bypass list*: vacía.
- Reglas: **Restrict deletions**, **Block force pushes**, **Require a pull request before merging**
  (0 aprobaciones; *Allowed merge methods*: solo **Merge**) y **Require status checks to pass**
  con `Pruebas` y `Versión nueva`.

**a2) `main: fusiona solo el administrador`**
- *Target branches*: **Include default branch**.
- *Bypass list*: **Repository admin**, modo **For pull requests only**.
- Reglas: **Restrict updates**.

Resultado: nadie hace push directo a `main` y solo el administrador (`Coopetrol-tec`) puede
fusionar PR; los colaboradores pueden abrirlos, pero no fusionarlos. Por la regla *Restrict updates*,
cada PR muestra "Merging is blocked — Cannot update this protected ref": el administrador marca
**Merge without waiting for requirements to be met (bypass rules)** y fusiona. Esa casilla solo
salta a2; si las pruebas fallan, `main protegida` impide la fusión igual. En una emergencia real,
desactive temporalmente `main protegida` (*Enforcement status: Disabled*) y vuelva a activarla.

**b) `develop protegida`**
- *Target branches*: *Include by pattern* `develop`.
- *Bypass list*: **Repository admin**, modo **Always** (push directo del administrador).
- Reglas: **Restrict deletions**, **Block force pushes**, **Require a pull request before merging**
  (1 aprobación, **Dismiss stale approvals**, **Require review from Code Owners**; solo **Merge**)
  y **Require status checks to pass** con `Pruebas`.

Cada push a `develop` se despliega en QA con un runner interno: por eso solo llega a `develop` lo
que aprueba el administrador. `.github/CODEOWNERS` exige además su revisión en todo cambio de CI/CD,
scripts de despliegue, contenedores y dependencias.

**c) `solo main y develop`**
- *Target branches*: *Include all branches*; *Exclude by pattern* `main`, `develop` y
  `dependabot/**` (ramas de los PR de actualización de Dependabot; en una cuenta personal GitHub no
  admite la app como excepción).
- *Bypass list*: **Repository admin** (por si alguna vez se necesita una rama de emergencia).
- Reglas: **Restrict creations**.

## 5. Colaboradores — *Settings → Collaborators*

Invite a cada integrante con rol **Write**. Con las reglas anteriores proponen cambios por PR
hacia `develop` (desde su fork) y abren el PR de `develop` a `main`, pero no pueden modificar ninguna
de las dos ramas sin la aprobación del administrador.

## 5b. Seguridad del código — *Settings → Code security*

Active **Secret scanning** con **Push protection** (rechaza un push que contenga una contraseña o
token reconocible) y **Dependabot alerts**. Deje **sin** activar *Dependabot security updates*: sus
PR siempre apuntan a `main`, que solo acepta PR desde `develop`. Las actualizaciones llegan por los
PR hacia `develop` que programa `.github/dependabot.yml` (pip, acciones, imágenes de los Dockerfile
y de Compose); ante una alerta urgente, actualice la dependencia en `develop` sin esperar el PR
semanal. Dependabot actualiza `requirements*.txt` pero no los `.lock`: regenérelos en su PR (sección
[Dependencias](#dependencias)) o el CI lo rechazará.

## 6. Runners self-hosted

Los servidores están en la red interna; el runner solo abre conexiones salientes hacia GitHub.
El token de registro se obtiene en *Settings → Actions → Runners → New self-hosted runner* (vence
en una hora). Cada script descarga el runner (versión fija, con verificación del checksum), lo
registra como servicio y comprueba antes de tocar nada que el servidor esté listo.

Las condiciones `if` del workflow no bastan para proteger un runner: un PR puede modificar el
workflow. Por eso cada runner tiene un **hook de inicio de trabajo** (variable
`ACTIONS_RUNNER_HOOK_JOB_STARTED` en el `.env` del runner, script fuera de su carpeta) que, antes
de ejecutar cualquier job, comprueba repositorio, evento `push`, rama, workflow `ci.yml` de esa rama
y nombre del job. Si algo no coincide, el job falla en *Set up runner* sin ejecutar nada.

### 6.1 QA (Linux)

En el servidor de QA, como el usuario que despliega (dueño del clon `~/estatutos-qa`):

```bash
cd ~/estatutos-qa
git fetch https://github.com/Coopetrol-tec/projects_calidad_frm_estatuto.git develop
git checkout --detach FETCH_HEAD
bash deploy/qa/instalar-runner.sh <TOKEN>     # pide la contraseña de sudo una vez
```

El runner queda en `/opt/actions-runner-estatutos` y corre con el usuario de sistema
`estatutos-runner`, sin contraseña ni shell, **sin sudo y fuera del grupo docker**. Lo único que
puede ejecutar con privilegios es `/usr/local/sbin/estatutos-qa-deploy` (copia de root), que recibe
solo el SHA, trae ese commit **desde GitHub** (nunca de la carpeta del runner), comprueba que
pertenece a `develop` y despliega con `deploy/qa.sh`. El hook es
`/usr/local/sbin/estatutos-qa-validar-trabajo.sh` (el runner solo acepta hooks `.sh`, `.ps1` o `.js`).

`deploy/qa/estatutos-qa-deploy` es una plantilla: al instalarla, `configurar-runner.sh` le fija la
carpeta del clon y su dueño, que toma del clon desde el que se ejecuta. No están en el repositorio.

Si el runner ya estaba instalado (versión anterior: en `~/actions-runner-estatutos` del usuario que
despliega), o si cambian `deploy/qa/estatutos-qa-deploy` o `deploy/qa/estatutos-qa-validar-trabajo.sh`,
ejecute con el clon actualizado y sin un despliegue en curso:

```bash
cd ~/estatutos-qa && sudo bash deploy/qa/configurar-runner.sh
```

Lo mueve, cambia el usuario del servicio, instala los dos scripts y el permiso de sudo; se puede
repetir sin efectos adicionales y no pide un token nuevo.

### 6.2 Producción (Windows, PowerShell como Administrador)

```powershell
cd <carpeta del clon>
git fetch origin; git checkout --detach origin/main
powershell -ExecutionPolicy Bypass -File deploy\instalar-runner-produccion.ps1 -Token <TOKEN>
```

El servicio corre con una cuenta de **administrador local** (el script pide su contraseña sin mostrarla): es
la que tiene permisos de Docker y la deploy key (`.ssh\id_estatutos`) con la que el clon del
servidor hace `git fetch`. Si esa contraseña cambia, actualícela también en el servicio
`actions.runner.*.estatutos-prod`.

El script instala también el hook (`C:\ProgramData\EstatutosRunner\validar-trabajo.ps1`, que solo
los administradores pueden modificar). En un runner ya instalado, o si cambia
`deploy\validar-trabajo-produccion.ps1`, ejecute sin un despliegue en curso:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\configurar-runner-produccion.ps1
```

Antes de desplegar, el job comprueba además que el commit aprobado pertenece a `main` en GitHub.

## 7. Variables, secretos y activación

Variables del repositorio (*Settings → Secrets and variables → Actions → Variables*):

| Variable | Valor |
|---|---|
| `CICD_QA_ACTIVO` | `true`: activa el despliegue automático a QA (cuando el runner de QA esté instalado) |
| `CICD_PRODUCCION_ACTIVO` | `true`: activa el despliegue a producción (**solo** después del paso 3) |

Mientras una variable no valga `true`, el job correspondiente se omite y el CI solo ejecuta pruebas.

Secretos del entorno `produccion` (*Settings → Environments → produccion → Environment secrets*).
Son rutas, no claves. Van como secretos porque los logs de Actions de un repositorio público son
públicos, y los secretos aparecen en ellos como `***`:

| Secreto | Valor |
|---|---|
| `PROD_APP_DIR` | Carpeta del clon en el servidor de producción |
| `PROD_TOMCAT_WEBAPPS` | Carpeta `webapps` de Tomcat en ese servidor |

## 8. Respaldo diario cifrado de producción

Además del respaldo previo a cada despliegue, una tarea programada respalda cada noche las bases de
`/estatutos` y `/estatutos-empleados`, las cifra (AES-256 con autenticación HMAC), comprueba que se
descifran y que `pg_restore` las lee, y copia el resultado a una carpeta **fuera del servidor**.
Se conservan 30 días. En el servidor, PowerShell como Administrador (reemplace
`\\servidor\carpeta` por la carpeta de red real; mientras no exista, use `-SoloLocal` en su lugar):

```powershell
powershell -ExecutionPolicy Bypass -File deploy\programar-respaldo.ps1 -Destino \\servidor\carpeta
```

- La tarea corre como SYSTEM: la carpeta de red debe dar escritura a la cuenta de equipo del
  servidor; si no es posible, agregue `-Cuenta .\<usuario administrador>` (pide su contraseña).
- La primera vez crea la clave en `C:\ProgramData\EstatutosRespaldo\clave.txt` (solo SYSTEM y
  administradores). **Guarde una copia fuera del servidor** (gestor de contraseñas de TI): sin ella
  los respaldos no se pueden restaurar.
- Registro de cada ejecución: `C:\ProgramData\EstatutosRespaldo\logs`.
- Para restaurar: `deploy\restaurar-respaldo.ps1 -Archivo <respaldo.dump.enc>` descifra y verifica
  el archivo e indica el comando `pg_restore`; no modifica ninguna base por sí mismo.
- Para comprobar que se puede recuperar: `deploy\probar-restauracion.ps1 -RespaldoNuevo` restaura en
  una base temporal, compara filas por tabla, la borra y deja un acta con tiempos (ver
  [DESPLIEGUE_DOCKER.md](../DESPLIEGUE_DOCKER.md#respaldos)).

## Seguridad

- Los runners internos solo ejecutan el job de despliegue de `ci.yml` disparado por un `push` a su
  rama en este repositorio: lo garantiza el hook de cada runner (sección 6), no solo el `if` del
  workflow. Los PR desde forks de personas externas requieren además aprobación para ejecutarse.
- El runner de QA no tiene sudo ni Docker; el de producción corre como administrador del servidor,
  por lo que el hook y la aprobación del entorno `produccion` son sus controles principales.
- Nunca suba `.env`, `.env.qa` ni `.env.production`: viven solo en cada servidor (`.gitignore`).
- El repositorio es público: no incluya datos de asociados, contraseñas ni direcciones internas
  sensibles en el código, los issues o los logs del CI.
