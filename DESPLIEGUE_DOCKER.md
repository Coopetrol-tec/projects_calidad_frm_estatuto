# Despliegue y operación

Guía para quien administra los servidores. El flujo de ramas, el CI/CD y la configuración de
GitHub están en [docs/FLUJO_CI_CD.md](docs/FLUJO_CI_CD.md).

1. [Arquitectura vigente](#1-arquitectura-vigente)
2. [Producción (Windows + Tomcat)](#2-producción-windows--tomcat)
3. [QA (Linux)](#3-qa-linux)
4. [Operación](#4-operación): respaldos, logs, correo, usuarios del panel, diagnóstico
5. [Anexo: variantes no vigentes](#anexo-variantes-no-vigentes)

## 1. Arquitectura vigente

```text
Producción (Windows Server 2025, Docker en modo contenedores Windows, sin Compose ni WSL)

Internet ─HTTPS:8546─► Tomcat 9 ─/estatutos/*───────────► 127.0.0.1:8547 ─► contenedor "estatutos" (Waitress)
                                 └/estatutos-empleados/*─► 127.0.0.1:8549 ─► contenedor "estatutos-empleados"
                                                                               │
                                              PostgreSQL 16 en el host ◄───────┘ (una base por instancia)

QA (Linux, red interna, Docker Compose)

Red interna ─HTTP:8546─► contenedor "app" (Gunicorn) ─► contenedor "db" (PostgreSQL 16)
```

| | Producción | Empleados | QA |
|---|---|---|---|
| URL | `https://sistemas.coopetrol.coop:8546/estatutos/` | `…:8546/estatutos-empleados/` | `http://<servidor de QA>:8546/estatutos/` (red interna) |
| Rama | `main` | `main` | `develop` |
| Contenedor | `estatutos` (puerto local 8547) | `estatutos-empleados` (8549) | `app` y `db` de `docker-compose.qa.yml` |
| Imagen | `Dockerfile.windows` | `Dockerfile.windows` | `Dockerfile` |
| Variables | `.env.production` | `.env.empleados` | `.env.qa` |
| Base de datos | PostgreSQL del host (`formulario_estatuto`) | PostgreSQL del host (`formulario_estatuto_empleados`) | PostgreSQL en contenedor |
| Volúmenes | `estatuto_*` | `estatuto_emp_*` | `estatuto_*`, `pgdata` |
| Despliegue | CI con aprobación → `deploy\actualizar.ps1` | igual, misma versión | CI en cada push → `deploy/qa.sh` |

- Los archivos `.env*` viven **solo en cada servidor**: no están en git ni se copian desde un equipo
  local. Los valores van sin comillas.
- El PDF del Estatuto y sus imágenes viven en volúmenes: actualizar la imagen no los cambia. El
  Estatuto se cambia desde el panel.
- Las imágenes base y las dependencias de Python están fijadas (digest y `requirements.lock` con
  hashes): una misma versión se construye igual en cualquier momento.

## 2. Producción (Windows + Tomcat)

| Elemento | Detalle |
|---|---|
| Código | Clon del repositorio en el servidor, con la deploy key `.ssh\id_estatutos`. Su carpeta es el secreto `PROD_APP_DIR` del entorno `produccion` |
| Proxy | `deploy\tomcat\estatutos.war` y `estatutos-empleados.war` en la carpeta `webapps` de Tomcat 9 (secreto `PROD_TOMCAT_WEBAPPS`), que comparte el puerto 8546 con otros sistemas. Contenido: [deploy/tomcat/README.md](deploy/tomcat/README.md) |
| Base de datos | PostgreSQL 16 del host; `DATABASE_URL` usa la IP del host en la red `nat` de Docker (`ipconfig`, adaptador `vEthernet (nat)`), porque los contenedores Windows no resuelven `host.docker.internal` |
| Firewall | `actualizar.ps1` bloquea el acceso remoto a los puertos locales 8547/8549 (HTTP sin TLS): solo Tomcat llega a ellos |
| Usuario del contenedor | `ContainerUser`, sin privilegios de administrador (desde 1.5.0); solo escribe en sus volúmenes |
| Recursos | Cada contenedor: hasta 2 GB de memoria y 2 CPU |

### Actualizar

Lo normal es el CI: al fusionar en `main` y aprobar el despliegue, el runner ejecuta
`deploy\actualizar.ps1` para las dos instancias. A mano (PowerShell como Administrador, en la
carpeta del código):

```powershell
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Version v1.4.0
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Entorno empleados -Version v1.4.0
```

Para que revise también el `.war` de Tomcat, agregue `-Tomcat <carpeta webapps>` o defina antes
`$env:TOMCAT_WEBAPPS`; sin eso, avisa y no lo toca.

El script:

1. Valida el `.env` (`SECRET_KEY`, `PUBLIC_URL`, `DATABASE_URL`, correo) antes de tocar nada.
2. Trae la versión y comprueba que pertenece a `main` en GitHub.
3. Construye la imagen `coopetrol/estatutos:windows-<versión>` (o `empleados-<versión>`) y prueba
   con ella la configuración y la conexión a la base.
4. Respalda la base con `pg_dump` en `backups\<instancia>_<fecha>_antes_de_<versión>.sql`.
5. Archiva los logs del contenedor actual y lo reemplaza; si la versión nueva no responde, vuelve
   sola a la anterior. Antes de arrancarlo da a `ContainerUser` permiso de modificación sobre los
   volúmenes (los de versiones anteriores solo los modificaba `ContainerAdministrator`), y lo
   arranca con los límites de memoria y CPU (`Get-LimitesContenedor` en `respaldo-comun.ps1`).
6. Conserva las 5 imágenes y los 20 respaldos previos más recientes, y actualiza el `.war` de
   Tomcat si cambió.

### Volver a una versión anterior

```powershell
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Revertir           # a la anterior
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Revertir -A 1.3.1  # a una versión concreta
```

Solo cambia la imagen del contenedor (segundos, sin reconstruir) y no toca la base: los cambios de
esquema son aditivos y las versiones anteriores funcionan sobre la base migrada. Agregue
`-Entorno empleados` para esa instancia.

### Variables y requisitos del arranque

La imagen corre con `APP_ENV=production` y **no arranca** si `SECRET_KEY` falta, tiene menos de 32
caracteres o es un valor de ejemplo, o si `PUBLIC_URL` no es una dirección válida. Además:

- `ADMIN_INICIALES` crea los administradores iniciales (ver [Usuarios del panel](#usuarios-del-panel)).
- `docker restart` no vuelve a leer el `.env`: después de editarlo, vuelva a desplegar.
- `HSTS_MAX_AGE` activa la cabecera HSTS; aplica a **todo** `sistemas.coopetrol.coop`, así que solo
  se activa si ningún otro servicio de ese nombre se publica por `http://`.

### Instancia de empleados

Misma aplicación y versión, con datos completamente separados. `.env.empleados` tiene su propia
`SECRET_KEY`, `PUBLIC_URL` (`…/estatutos-empleados`) y `ADMIN_INICIALES`; `URL_PREFIX` y
`APPLICATION_ROOT` en `/estatutos-empleados`; **`SESSION_COOKIE_NAME` distinto** (las instancias
comparten dominio) y `AUDIENCIA=empleados`, que cambia "asociado" por "empleado" en los textos.
El usuario de base de datos de empleados solo accede a su base (regla propia en `pg_hba.conf`).
El CI la despliega solo si el servidor tiene `.env.empleados`.

## 3. QA (Linux)

El CI despliega cada push a `develop` con un runner aislado (ver
[docs/FLUJO_CI_CD.md § 6.1](docs/FLUJO_CI_CD.md#61-qa-linux)).
A mano, en el clon de QA (`~/estatutos-qa` del usuario que despliega):

```bash
sudo deploy/qa.sh estado              # versión actual, anterior, imágenes y copias de la base
sudo deploy/qa.sh desplegar v1.4.0    # respalda la base, despliega y verifica
sudo deploy/qa.sh revertir            # vuelve a la versión anterior (o: revertir 1.3.1)
```

- Cada versión queda como imagen `coopetrol/estatutos:<versión>`; revertir no reconstruye nada.
- `desplegar` guarda antes una copia de la base en `backups/` (conserva 20) y, si la versión nueva no
  responde, vuelve sola a la anterior.
- No use `docker compose -f docker-compose.qa.yml up -d` sin `APP_VERSION`: levantaría la imagen
  `:qa`, anterior al versionado.
- Restaurar la base de QA (reemplaza el contenido actual):
  `gunzip -c backups/<archivo>.sql.gz | sudo docker compose -f docker-compose.qa.yml exec -T db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'`
- QA se publica por HTTP en la red interna, sin proxy: por eso tiene `BEHIND_PROXY=false` y
  `SESSION_COOKIE_SECURE=false`. Use solo datos de prueba.

## 4. Operación

### Respaldos

| Respaldo | Cuándo | Dónde | Cifrado |
|---|---|---|---|
| Previo al despliegue | En cada despliegue | `backups\` del clon (producción) y `backups/` (QA) | No: borre los antiguos si salen del servidor |
| Diario | 01:30, tarea "Estatutos - respaldo diario" | `C:\ProgramData\EstatutosRespaldo\diarios` y la carpeta externa, 30 días | Sí (AES-256 + HMAC) |

- Programar o cambiar el respaldo diario: `deploy\programar-respaldo.ps1` (ver
  [docs/FLUJO_CI_CD.md § 8](docs/FLUJO_CI_CD.md#8-respaldo-diario-cifrado-de-producción)).
- La clave está en `C:\ProgramData\EstatutosRespaldo\clave.txt`, con una copia guardada por TI
  fuera del servidor. Sin ella, los respaldos diarios no se pueden leer.
- **Restaurar**: `deploy\restaurar-respaldo.ps1 -Archivo <respaldo.dump.enc>` descifra y verifica el
  archivo e indica el comando `pg_restore`; no modifica ninguna base por sí mismo. Detenga el
  contenedor antes de restaurar sobre la base de la aplicación y borre el archivo descifrado al
  terminar.
- **Probar la restauración** (recomendado cada trimestre y tras cambios en PostgreSQL):

  ```powershell
  powershell -ExecutionPolicy Bypass -File deploy\probar-restauracion.ps1 -RespaldoNuevo
  ```

  Toma un respaldo cifrado nuevo, lo restaura en una base **temporal** del mismo PostgreSQL (pide la
  contraseña del usuario `postgres`), compara las filas de cada tabla con la base de origen, borra la
  base temporal y deja un acta con los tiempos en `C:\ProgramData\EstatutosRespaldo\actas`. No toca
  la base de la aplicación. Agregue `-Instancia empleados` para la otra base.

  Si PostgreSQL está en el mismo servidor, el script entra por `127.0.0.1`: `pg_hba.conf` admite al
  usuario `postgres` solo por la dirección local, no por la del adaptador de Docker que usa la
  aplicación. Con otra configuración, indique la dirección con `-Servidor`.

### Logs

| Dónde | Qué | Retención |
|---|---|---|
| `docker logs estatutos` (y `estatutos-empleados`) | Contenedor en ejecución | 5 archivos de 10 MB (rotación de Docker) |
| `C:\ProgramData\EstatutosLogs\<instancia>\` | Logs de cada contenedor reemplazado | 180 días (solo administradores) |
| QA: `docker compose -f docker-compose.qa.yml logs app` | Contenedor en ejecución | 5 archivos de 10 MB |
| QA: `/var/log/estatutos-qa/` | Logs de cada contenedor reemplazado (`.log.gz`) | 180 días (solo root) |

Los logs registran ingresos, bloqueos y acciones con IP y correos enmascarados; las acciones del
panel quedan además en la tabla `admin_audit` de cada base, que no admite cambios ni borrados.

### Correo

El correo tiene dos secciones en el `.env` (ver `.env*.example`):

| Sección | Variables | Correos |
|---|---|---|
| Notificaciones de la aplicación | `EMAIL_*` y `DEFAULT_FROM_EMAIL` | Confirmación al finalizar el registro (y su reintento) |
| Notificaciones de usuarios | `MAIL_*` | Enlaces para crear o restablecer la contraseña del panel |

Si `MAIL_HOST` está vacío, los enlaces de acceso usan la sección `EMAIL_*`. Con usuario y contraseña
SMTP se exige cifrado: `EMAIL_USE_TLS=true` (puerto 587) o `EMAIL_USE_SSL=true` (465), y
`MAIL_ENCRYPTION=tls` o `ssl`; sin él no se envía. Si `MAIL_HOST` está definido pero la sección no se
puede usar, la aplicación no arranca y el mensaje nombra la variable. El servidor debe poder salir a
los dos SMTP; `actualizar.ps1` lo comprueba. Al arrancar, el registro del contenedor indica qué
sección y servidor usa cada tipo de correo. El envío se hace en segundo plano con reintentos; las
confirmaciones quedan en la tabla `notifications` y un fallo de correo nunca impide finalizar el
registro. Las variables se leen al crear el contenedor: tras cambiarlas, vuelva a desplegar (un
`docker restart` no basta).

### Usuarios del panel

- Perfiles: **Administrador** (todo) y **Comisión** (solo Propuestas: consultar y decidir).
- `ADMIN_INICIALES` (`Nombre <correo>; Otra <correo>`) crea administradores al arrancar, solo si su
  correo no existe; los cambios hechos después en **Usuarios** se respetan.
- Primer ingreso y olvido de contraseña: enlace por correo de un solo uso que vence en 1 hora.
- Tras 5 intentos fallidos, la cuenta espera 15 minutos (luego más, hasta 1 hora). Definir la
  contraseña con un enlace levanta el bloqueo.
- Acceso de emergencia, en el servidor:

  ```powershell
  docker exec -it estatutos python -m flask --app app restablecer-admin correo@coopetrol.coop
  docker exec -it estatutos-empleados python -m flask --app app restablecer-admin correo@coopetrol.coop
  ```

  En QA: `docker compose -f docker-compose.qa.yml exec app python -m flask --app app restablecer-admin correo@coopetrol.coop`.

### Diagnóstico

| Síntoma | Revisar |
|---|---|
| La URL da error 500/502 de Tomcat | `docker ps --filter name=estatutos` y `docker logs --tail 100 estatutos` |
| `http://localhost:8547/estatutos/` no responde | `docker logs estatutos`; que PostgreSQL esté en marcha |
| `/estatutos` da 404 de Tomcat | Que exista `webapps\estatutos.war` y revisar `logs\catalina.*.log` |
| Un asociado o administrador dice estar bloqueado | Esperar el tiempo indicado en pantalla; el administrador puede usar el enlace de recuperación |
| Retirar la publicación | Borrar `webapps\estatutos.war`; Tomcat la retira sola |
| `docker logs` muestra `PermissionError` o `Acceso denegado` en `C:\app\data` | Volver a desplegar (ajusta los permisos), o una vez: `docker run --rm --isolation process --user ContainerAdministrator -v estatuto_data:C:\app\data coopetrol/estatutos:windows icacls C:\app\data /grant "*S-1-5-93-2-2:(OI)(CI)M"` (el SID de `ContainerUser`) (igual para `_pages` e `_instance`) |
| Quién ejecuta la aplicación | `docker exec estatutos whoami` debe responder `user manager\containeruser` |

## Anexo: variantes no vigentes

Siguen disponibles en los scripts; **no** describen cómo está desplegado hoy. Las configuraciones
de otras arquitecturas (Linux con nginx en `docker-compose.yml`, Windows con SQLite en
`docker-compose.windows.yml`) se retiraron en 1.6.0: siguen en el historial de git hasta la 1.5.0.

### QA en Windows

`deploy\actualizar.ps1 -Entorno qa` despliega un contenedor `estatutos-qa` (puerto 8548, `.env.qa`,
volúmenes `estatuto_qa_*`) en el servidor Windows. Se usó antes de tener el servidor de QA en Linux.

### SQLite en producción

Las primeras versiones guardaban los datos en SQLite (`instance/app.db` en el volumen
`estatuto_instance`). Hoy SQLite solo se usa en desarrollo local y en las pruebas automáticas;
`actualizar.ps1` aún respalda una instancia SQLite si la encuentra.
