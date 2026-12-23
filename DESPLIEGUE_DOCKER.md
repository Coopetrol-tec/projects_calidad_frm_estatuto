# Despliegue con Docker en Windows Server

URL final: **https://sistemas.coopetrol.coop:8546/estatutos**

> **Producción actual:** ver la sección *Producción actual: contenedor Windows + Tomcat*. El resto
> de este documento describe la variante con contenedores Linux (nginx + PostgreSQL).

## Arquitectura

```text
Internet ──HTTPS:8546──► proxy (nginx, TLS) ──/estatutos/──► app (Flask + Gunicorn :8000) ──► db (PostgreSQL 16)
```

| Servicio | Imagen | Datos persistentes (volúmenes) |
|---|---|---|
| `proxy` | nginx:1.27-alpine | certificados en `./certs` (solo lectura) |
| `app` | se construye con `Dockerfile` | `estatuto_data` (PDF + estructura), `estatuto_pages` (imágenes), `estatuto_instance` |
| `db` | postgres:16-alpine | `pgdata` |

Solo se expone el puerto **8546**; la app y la base de datos no son accesibles desde fuera.

## 1. Requisito: Docker con contenedores Linux

Las imágenes son **Linux**. En Windows Server, Docker Engine (Mirantis/Moby) ejecuta por defecto
contenedores **Windows**, así que se necesita una de estas opciones:

- **Windows Server 2022/2025 con WSL2** + Docker Engine instalado dentro de la distribución Linux
  (Ubuntu). Recomendado: sin licencias adicionales.
- **Docker Desktop** (requiere suscripción paga en organizaciones de más de 250 empleados o
  ingresos > USD 10M, y Microsoft no lo soporta oficialmente en Windows Server).
- Alternativa: una VM Linux (Hyper-V) dentro del servidor con Docker.

Compruebe con `docker info` que aparezca `OSType: linux`.

## 2. Copiar el proyecto al servidor

Copie la carpeta completa (sin `.venv`, `.env` ni `instance/app.db`), por ejemplo a
`C:\apps\Frm_Estatuto` (o a `/opt/estatutos` si usa WSL2).

## 3. Certificado SSL

Coloque el certificado de `sistemas.coopetrol.coop` en la carpeta `certs/`:

```text
certs/fullchain.pem   (certificado + cadena intermedia)
certs/privkey.pem     (clave privada sin contraseña)
```

Si el certificado está en `.pfx` (lo habitual en Windows/IIS), conviértalo con OpenSSL:

```bash
openssl pkcs12 -in certificado.pfx -clcerts -nokeys -out certs/fullchain.pem
openssl pkcs12 -in certificado.pfx -cacerts -nokeys -chain >> certs/fullchain.pem
openssl pkcs12 -in certificado.pfx -nocerts -nodes -out certs/privkey.pem
```

## 4. Variables de entorno

```powershell
Copy-Item .env.production.example .env.production
```

Edite `.env.production` y defina como mínimo:

- `SECRET_KEY` → `python -c "import secrets; print(secrets.token_hex(32))"`
- `PUBLIC_URL` → la dirección pública de la instancia, sin `/` final
  (`https://sistemas.coopetrol.coop:8546/estatutos`).
- `ADMIN_INICIALES` → los administradores iniciales, `Nombre <correo>` separados por `;`, sin comillas.
- `POSTGRES_PASSWORD` y la **misma** clave dentro de `DATABASE_URL` (host `db`).

## 5. Construir y levantar

```powershell
docker compose build
docker compose up -d
docker compose ps          # los tres servicios deben quedar "healthy"/"running"
docker compose logs -f app
```

Abra https://sistemas.coopetrol.coop:8546/estatutos y el panel en `/estatutos/admin`.

## 6. Firewall de Windows

```powershell
New-NetFirewallRule -DisplayName "Estatutos HTTPS 8546" -Direction Inbound -Protocol TCP -LocalPort 8546 -Action Allow
```

Verifique que ningún otro servicio (p. ej. IIS) esté usando el puerto 8546:
`netstat -ano | findstr :8546`.

## 7. Migrar datos existentes (opcional)

Si ya hay datos en el PostgreSQL actual:

```bash
# En el servidor anterior
pg_dump -U estatuto_app -d formulario_estatuto -Fc -f estatuto.dump

# En el nuevo servidor
docker compose cp estatuto.dump db:/tmp/estatuto.dump
docker compose exec db pg_restore -U estatuto_app -d formulario_estatuto --clean --if-exists /tmp/estatuto.dump
docker compose restart app
```

Si en cambio se quiere conservar SQLite, ponga `DB_ENGINE=sqlite` en `.env.production`, elimine
el servicio `db` y copie el archivo: `docker compose cp instance/app.db app:/app/instance/app.db`.

## 8. Operación

| Tarea | Comando |
|---|---|
| Actualizar código | `docker compose build app; docker compose up -d app` |
| Ver logs | `docker compose logs -f app proxy` |
| Reiniciar | `docker compose restart` |
| Respaldo de BD | `docker compose exec db pg_dump -U estatuto_app -Fc formulario_estatuto > respaldo.dump` |
| Renovar certificado | reemplazar archivos en `certs/` y `docker compose restart proxy` |

Los contenedores tienen `restart: unless-stopped`: vuelven a arrancar solos cuando reinicia el
servidor, siempre que Docker esté configurado para iniciar con el sistema.

> Nota: al actualizar la imagen, el PDF y las imágenes del Estatuto **no** se sobrescriben, porque
> viven en volúmenes. Para cambiar el Estatuto use el panel administrativo.

## Producción actual: contenedor Windows + Tomcat

Así está desplegado hoy. El servidor es Windows Server 2025 en VMware, con Docker Engine en modo
contenedores Windows, sin Docker Compose ni WSL. El puerto 8546 lo atiende **Tomcat 9**
(`C:\prod\tomcat9java8\apache-tomcat-9.0.85`), que comparte con otros sistemas.

```text
Internet ─HTTPS:8546─► Tomcat 9 ─/estatutos/*─► estatutos.war (proxy) ─► 127.0.0.1:8547 ─► contenedor "estatutos" (Waitress)
```

| Elemento | Detalle |
|---|---|
| Código | `C:\Users\Administrador\Documents\estatutos\Frm_Estatuto` (clonado por SSH con la deploy key `.ssh\id_estatutos`) |
| Imagen | `coopetrol/estatutos:windows`, construida con `Dockerfile.windows` |
| Contenedor | `estatutos`, puerto local **8547** (no se abre en el firewall) |
| Base de datos | SQLite en el volumen `estatuto_instance` |
| Variables | `.env.production`, solo en el servidor. El hash de la contraseña va **sin comillas** |
| Proxy | `deploy/tomcat/estatutos.war` copiado en `webapps` de Tomcat |

### Instalación (ya realizada)

```powershell
Copy-Item .env.production.windows.example .env.production   # y completar valores
docker build -f Dockerfile.windows -t coopetrol/estatutos:windows .
docker run -d --name estatutos --restart unless-stopped --isolation process `
  --env-file .env.production -p 8547:8000 `
  -v estatuto_data:C:\app\data `
  -v estatuto_pages:C:\app\static\generated\pages `
  -v estatuto_instance:C:\app\instance `
  coopetrol/estatutos:windows
Copy-Item deploy\tomcat\estatutos.war C:\prod\tomcat9java8\apache-tomcat-9.0.85\webapps\
```

### Actualizar la aplicación

```powershell
cd C:\Users\Administrador\Documents\estatutos\Frm_Estatuto
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1                   # última versión de la rama
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Version v1.1.1   # un tag concreto
```

Cada versión queda como imagen `coopetrol/estatutos:windows-<versión>` (el número sale del archivo
`VERSION`). Antes de reemplazar el contenedor el script respalda la base: SQLite dentro del volumen
`estatuto_instance` (`respaldo_<fecha>_antes_de_<versión>.db`) o PostgreSQL con `pg_dump` en
`backups\` si está instalado. Si la versión nueva no responde, vuelve sola a la anterior.
Tras un despliegue correcto conserva, por instancia, las 5 imágenes de versión más recientes
(además de la actual y la anterior) y los 20 respaldos de base más recientes; borra los demás.

#### Volver a una versión anterior

```powershell
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Revertir          # a la anterior
powershell -ExecutionPolicy Bypass -File deploy\actualizar.ps1 -Revertir -A 1.1.0 # a una versión concreta
```

La reversión solo cambia la imagen del contenedor (segundos, sin reconstruir) y no toca la base:
los cambios de esquema son aditivos y las versiones anteriores funcionan sobre la base migrada.
Tras un `-Version`, el código queda en ese tag; para volver a la rama: `git checkout main`.

El script valida `.env.production`, hace `git pull`, construye la imagen, prueba la conexión a
PostgreSQL con la imagen nueva y solo entonces reemplaza el contenedor. Si algo falla antes de ese
punto, el contenedor actual sigue funcionando.

`.env.production` vive **solo en el servidor** (no está en git): no lo copie desde el equipo local.
`DATABASE_URL` debe usar `172.26.144.1`, no `host.docker.internal`, y los valores van sin comillas.
`docker restart` no vuelve a leer `.env.production`; después de editarlo hay que recrear el contenedor.

Los datos (base, PDF del Estatuto e imágenes) están en los volúmenes `estatuto_*` y no se pierden.

### Entorno de QA

El script `deploy\actualizar.ps1` despliega también un entorno de QA, separado de producción:

| | Producción | QA |
|---|---|---|
| Comando | `deploy\actualizar.ps1` | `deploy\actualizar.ps1 -Entorno qa` |
| Contenedor | `estatutos` | `estatutos-qa` |
| Puerto local | 8547 | 8548 |
| Variables | `.env.production` | `.env.qa` |
| Volúmenes | `estatuto_*` | `estatuto_qa_*` |

`.env.qa` se crea a partir de `.env.production.windows.example`, con su **propia** `SECRET_KEY`
y, si usa PostgreSQL, una base distinta a la de producción. El script no toca Tomcat en QA.

### Instancia de empleados

La misma aplicación se publica por segunda vez para empleados, con datos completamente separados
de los de asociados: `https://sistemas.coopetrol.coop:8546/estatutos-empleados/` (panel en
`/estatutos-empleados/admin`, donde se carga la base filtrada de empleados).

| | Asociados | Empleados |
|---|---|---|
| Comando | `deploy\actualizar.ps1` | `deploy\actualizar.ps1 -Entorno empleados` |
| Contenedor | `estatutos` | `estatutos-empleados` |
| Puerto local | 8547 | 8549 |
| Variables | `.env.production` | `.env.empleados` |
| Base PostgreSQL | `formulario_estatuto` (`estatuto_app`) | `formulario_estatuto_empleados` (`estatuto_emp_app`) |
| Volúmenes | `estatuto_*` | `estatuto_emp_*` |
| Proxy de Tomcat | `deploy\tomcat\estatutos.war` | `deploy\tomcat\estatutos-empleados.war` |

`.env.empleados` tiene su propia `SECRET_KEY`, su `PUBLIC_URL`
(`https://sistemas.coopetrol.coop:8546/estatutos-empleados`) y sus `ADMIN_INICIALES` (los usuarios
del panel son independientes en cada instancia, porque las bases están separadas), `URL_PREFIX` y
`APPLICATION_ROOT` en `/estatutos-empleados`, **`SESSION_COOKIE_NAME` distinto** (ambas
instancias comparten dominio; con el mismo nombre las sesiones se pisarían) y `AUDIENCIA=empleados`,
que cambia los textos "asociado" por "empleado" (sin la variable se usa `asociados`). El usuario
`estatuto_emp_app` solo tiene acceso a su base (regla propia en `pg_hba.conf`).

El CI despliega las dos instancias al publicar en `main` (la de empleados solo si el servidor tiene
`.env.empleados`). En un despliegue manual hay que ejecutar el script para cada una.

### Versiones y reversión (QA en Linux)

Cada versión es un tag de git (`v1.1.0`) y su número está en el archivo `VERSION`.
`deploy/qa.sh` construye una imagen por versión (`coopetrol/estatutos:1.1.0`), así las
anteriores quedan en el servidor y volver atrás toma segundos, sin reconstruir:

```bash
sudo deploy/qa.sh estado                  # versión actual, anterior, imágenes y copias de la base
sudo deploy/qa.sh desplegar v1.1.1   # respalda la base, despliega el tag y verifica
sudo deploy/qa.sh revertir                # vuelve a la versión anterior
sudo deploy/qa.sh revertir 1.0.0          # o a una versión concreta
```

- Si el servidor no tiene acceso a GitHub, su remoto `origin` es un *bundle*: en el equipo
  local `git bundle create estatutos.bundle --all` y cópielo a la ruta del remoto
  (`git remote get-url origin` en el servidor) antes de `desplegar`.
- `desplegar` guarda antes una copia de PostgreSQL en `backups/` y, si la versión nueva no
  responde, vuelve sola a la anterior.
- La primera vez, la versión en ejecución es la imagen `coopetrol/estatutos:qa`; `revertir`
  vuelve a ella.
- El script deja el repositorio en el tag desplegado (HEAD separado). Para volver a la rama:
  `git checkout main`.
- No use `docker compose -f docker-compose.qa.yml up -d` sin `APP_VERSION`: levantaría la
  imagen `:qa` (la anterior al versionado).
- Restaurar la base (solo si una versión dañara datos):
  `gunzip -c backups/<archivo>.sql.gz | sudo docker compose -f docker-compose.qa.yml exec -T db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'`
  (la copia incluye `DROP ... IF EXISTS`: reemplaza el contenido actual por el de la copia).

### Notificaciones por correo

Al pulsar **Finalizar registro**, la aplicación envía al asociado un correo que confirma las
propuestas registradas en esa sesión. Requisitos:

1. Agregar las variables `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`,
   `EMAIL_USE_TLS`, `EMAIL_USE_SSL` y `DEFAULT_FROM_EMAIL` a `.env.qa` / `.env.production`
   (ver los archivos `.env*.example`) y **recrear** el contenedor.
2. Cargar la base de asociados con la columna opcional `correo`
   (ver `plantillas/base_asociados_ejemplo.csv`).
3. Permitir la salida del servidor hacia el servidor SMTP (puerto 587 o 465).

El envío se hace en segundo plano con reintentos; cada intento queda en la tabla
`notifications` (`estado`: `pendiente`, `enviado`, `error`, `sin_destino`, `deshabilitado`).
Un fallo de correo nunca impide finalizar el registro.

### Requisitos de seguridad del arranque

La imagen se ejecuta con `APP_ENV=production` y **no arranca** si:

- `SECRET_KEY` falta, tiene menos de 32 caracteres o es un valor de ejemplo;
- falta `PUBLIC_URL` o no es una dirección `https://` / `http://` válida.

`deploy\actualizar.ps1` y `deploy/qa.sh` validan `PUBLIC_URL` antes de tocar nada y avisan si
falta `ADMIN_INICIALES`. `ADMIN_PASSWORD_HASH` ya no se usa (el panel tiene usuarios propios):
se puede borrar de los `.env`.

### Usuarios del panel

- Perfiles: **Administrador** (todo) y **Comisión** (solo Propuestas: consultar y decidir).
- `ADMIN_INICIALES` crea los administradores al arrancar, solo si su correo no existe; los cambios
  hechos después en **Usuarios** (perfil, desactivación) se respetan.
- Primer ingreso y olvido de contraseña: enlace por correo de un solo uso que vence en 1 hora
  (requiere las variables `EMAIL_*`).
- Acceso de emergencia, en el servidor:

  ```powershell
  docker exec -it estatutos python -m flask --app app restablecer-admin correo@coopetrol.coop
  docker exec -it estatutos-empleados python -m flask --app app restablecer-admin correo@coopetrol.coop
  ```

  En QA: `docker compose -f docker-compose.qa.yml exec app python -m flask --app app restablecer-admin correo@coopetrol.coop`.

El script crea una regla de firewall que bloquea el acceso remoto al puerto local (8547/8548),
que es HTTP sin TLS; solo Tomcat, desde el propio servidor, debe llegar a él.

### Respaldo de la base de datos

```powershell
New-Item -ItemType Directory -Force C:\respaldos | Out-Null
docker cp estatutos:C:\app\instance\app.db "C:\respaldos\estatutos_$(Get-Date -Format yyyyMMdd_HHmm).db"
```

### Diagnóstico

| Síntoma | Revisar |
|---|---|
| La URL da error 500/502 de Tomcat | `docker ps --filter name=estatutos` y `docker logs estatutos` |
| `localhost:8547/estatutos/` no responde | `docker logs estatutos` |
| `/estatutos` da 404 de Tomcat | Que exista `webapps\estatutos.war`, y revisar `logs\catalina.*.log` |
| Retirar la publicación | Borrar `webapps\estatutos.war`; Tomcat la retira sola |

## Alternativa: usar IIS como proxy en lugar de nginx

Si el puerto 8546 ya lo administra IIS con el certificado instalado, elimine el servicio `proxy`,
publique `app` en `127.0.0.1:8000` (`ports: ["127.0.0.1:8000:8000"]`) y cree en IIS (URL Rewrite +
ARR) una regla que reenvíe `estatutos/(.*)` a `http://127.0.0.1:8000/estatutos/{R:1}`, conservando
el host y agregando el encabezado `X-Forwarded-Proto: https`.
