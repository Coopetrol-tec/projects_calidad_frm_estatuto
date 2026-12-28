# Historial de versiones

Cada versión desplegada corresponde a un tag de git (`vX.Y.Z`) y a una imagen Docker
`coopetrol/estatutos:X.Y.Z`. Para volver a una versión anterior ver
"Volver a una versión anterior" en `DESPLIEGUE_DOCKER.md`.

## 1.6.4 — 2026-12-28

**Al desplegar:**
- Sin cambios en las variables del `.env` ni en los `.war` de Tomcat, y sin migración: al arrancar se
  crea el ajuste nuevo con el valor de antes (30). Volver a 1.6.3 con `-Revertir` sigue funcionando
  (vuelve a aplicar 30 fijo).

Máximo de propuestas por persona y día:

- El Administrador lo cambia en **Configuración** (campo «Máximo de propuestas por persona y día»),
  entre 1 y 1000. Aplica de inmediato, sin desplegar: quien llegó al máximo puede seguir registrando
  en cuanto se sube.
- Cada instancia (asociados y empleados) tiene su propio valor. El inicial sigue siendo 30.
- El cambio queda en la pista de auditoría con el valor anterior y el nuevo, por ejemplo
  `campos=max_propuestas_dia (30 -> 100)`.
- El resumen del panel muestra el máximo vigente. Con un máximo de 1, el aviso dice «1 propuesta».

## 1.6.3 — 2026-12-28

**Al desplegar:**
- Sin cambios en la base de datos, en las variables del `.env` ni en los `.war` de Tomcat. Volver a
  1.6.2 con `-Revertir` sigue funcionando.
- Incluye todo lo de 1.6.2 (correo en dos secciones): si se despliega directamente desde 1.6.1,
  aplican también las indicaciones de 1.6.2.

Sesión del asociado o empleado:

- La sesión ya no vence mientras la persona usa la página: escribir, hacer clic, desplazarse o mover
  el mouse cuenta como uso, y la página se lo informa al servidor como máximo una vez por minuto
  (`static/js/sesion.js`, ruta `/sesion/activa`). Antes, redactar una propuesta por más de 30 minutos
  hacía que el envío fallara con «No fue posible registrar la recomendación», porque escribir no llega
  al servidor hasta enviar.
- Tras 30 minutos sin uso, la página cierra la sesión sola y vuelve al inicio con un aviso que no se
  oculta solo. Dos minutos antes muestra «Por inactividad, su sesión se cerrará en menos de 2
  minutos» con el botón «Seguir en la aplicación».
- Si la sesión ya no existe en el servidor (por ejemplo, por la duración máxima de 8 horas), el
  formulario lo explica y conserva lo escrito para que la persona lo copie, en lugar del mensaje
  genérico. Un token de seguridad inválido queda en el registro con la ruta y la IP.

## 1.6.2 — 2026-12-28

**Al desplegar:**
- Sin cambios en la base de datos ni en los `.war` de Tomcat.
- Nueva sección opcional `MAIL_*` en el `.env` (ver `.env.production.example`). Si no se agrega, todo
  sigue saliendo por `EMAIL_*` como antes. Volver a 1.6.1 con `-Revertir` funciona, pero 1.6.1 ignora
  `MAIL_*`: los enlaces de acceso volverían a salir por `EMAIL_*`.

- El correo se configura en dos secciones del `.env`: **notificaciones de la aplicación** (`EMAIL_*`:
  la confirmación al finalizar el registro y su reintento) y **notificaciones de usuarios** (`MAIL_*`:
  los enlaces para crear o restablecer la contraseña del panel). Cada una puede usar su propio
  servidor, buzón y remitente. `MAIL_ENCRYPTION` admite `tls` (STARTTLS; en el puerto 465, TLS
  implícito) o `ssl`, y `MAIL_FROM_NAME` es el nombre visible del remitente.
- Si `MAIL_HOST` está definido pero la sección no se puede usar (`MAIL_MAILER` distinto de `smtp`,
  cifrado o puerto inválidos, sin remitente, o usuario y contraseña sin cifrado), la aplicación no
  arranca y el mensaje nombra la variable; al desplegar, el script lo detecta antes de reemplazar el
  contenedor.
- Al arrancar, el registro indica qué sección y qué servidor usa cada tipo de correo (sin usuario ni
  contraseña), y cada enlace de acceso emitido indica la sección. `actualizar.ps1` prueba la conexión
  con los dos servidores.

## 1.6.1 — 2026-12-24

**Al desplegar:**
- Sin cambios en la base de datos, en las variables del `.env` ni en los `.war` de Tomcat. Volver a
  1.6.0 con `-Revertir` sigue funcionando.
- Si el `.env` define `HSTS_MAX_AGE` o `NOTIFICACIONES_REINTENTO_MIN`, deben ser números enteros
  (como antes; ahora el mensaje de error nombra la variable).

`app.py` se divide en módulos por dominio (actividad 4.1 de la remediación, partes 1 a 5). Las
pantallas, los mensajes y los datos guardados no cambian.

- Las propuestas de los asociados salen de `app.py` a `propuestas/`: la validación del formulario
  queda en `servicio.py` (sin Flask ni base de datos, con pruebas propias en
  `tests/test_propuestas.py`), las consultas en `repositorio.py` y la referencia al Estatuto en
  `referencias.py`. El acceso a la base pasa a `bd.py`. La ruta `/propuesta` hace lo mismo que antes:
  mismos mensajes, códigos de respuesta y datos guardados.
- El panel de propuestas también sale de `app.py`: búsqueda, paginación y decisiones de la Comisión
  en `propuestas/panel.py`, el Excel en `propuestas/exportacion.py` y sus consultas en
  `propuestas/repositorio.py`. Las fechas pasan a `fechas.py`. El listado, el detalle, las
  decisiones y el Excel no cambian. Una prueba nueva comprueba que, si falla el registro del
  historial, la decisión no queda aplicada a medias.
- Las sesiones también salen de `app.py`, a `sesiones/`: la del asociado (`asociado.py`), la del panel
  con sus perfiles (`panel.py`), el token CSRF (`tokens.py`) y los límites de intentos
  (`limites.py`). La pista de auditoría pasa a `auditoria.py`. El ingreso, la salida y los
  vencimientos funcionan igual. Un token de seguridad con caracteres no ASCII ahora se rechaza
  con el mismo mensaje que cualquier token inválido (antes respondía un error del servidor).
- El ingreso al panel también sale de `app.py`, a `acceso/`: las reglas de la contraseña
  (`claves.py`), los enlaces para crearla o restablecerla (`enlaces.py`), los administradores
  iniciales y la verificación del ingreso (`usuarios.py`) y sus consultas (`repositorio.py`). El
  ingreso, la recuperación, la administración de usuarios y el comando `restablecer-admin`
  funcionan igual. Pruebas propias en `tests/test_acceso.py`.
- La configuración también sale de `app.py`, a `configuracion/`: la lectura y validación de las
  variables del entorno al arrancar (`entorno.py`) y los ajustes del panel (`ajustes.py` y
  `repositorio.py`). Cambios menores:
  - los ajustes del panel se guardan en una sola transacción (antes, uno por uno);
  - un valor no numérico en `HSTS_MAX_AGE` o `NOTIFICACIONES_REINTENTO_MIN` detiene el arranque con un
    mensaje que nombra la variable (antes, un error de Python sin ese dato);
  - `SQLITE_PATH` también se puede definir en `.env` (antes solo como variable del sistema).
- El CI rechaza funciones con complejidad ciclomática mayor a 15 (`ruff`, regla C901) y exige tipos
  en las firmas de los módulos nuevos (`mypy`).

## 1.6.0 — 2026-12-24

**Al desplegar:**
- El job de producción toma las carpetas del clon y de Tomcat de los secretos `PROD_APP_DIR` y
  `PROD_TOMCAT_WEBAPPS` del entorno `produccion` (ya creados). Si falta `PROD_APP_DIR`, el job se
  detiene sin cambiar nada. Después del despliegue, la variable de repositorio `PROD_APP_DIR` ya no
  se usa y se puede borrar.
- Sin cambios en la base de datos ni en los `.war` de Tomcat. Volver a 1.5.0 con `-Revertir` sigue
  funcionando.
- `actualizar.ps1` ejecutado a mano revisa el `.war` solo con `-Tomcat <carpeta webapps>` o con la
  variable `TOMCAT_WEBAPPS`; si no, lo avisa.

- Se retiraron archivos sin uso:
  - `seguridad.py`, un script de parcheo de un servidor anterior;
  - la dependencia `psycopg-pool`;
  - las configuraciones de otras arquitecturas: `docker-compose.yml` con `nginx/`, y
    `docker-compose.windows.yml` con `.env.production.windows.example`;
  - las carpetas expandidas de `deploy/tomcat`, que repetían el contenido de los `.war`.

  Los `.war` no cambian. `deploy/tomcat/README.md` describe su contenido y
  `tests/test_proxy_tomcat.py` lo comprueba en el CI.
- Archivos estáticos: la URL de CSS, JS e imágenes lleva `?v=` con la fecha de modificación del
  archivo, así que el navegador pide la versión nueva después de cada despliegue. Se quitaron los
  `?v=N` escritos a mano y la versión del nombre de `finalization_confirmation_v9.js` (ahora
  `confirmacion_final.js`) y de sus identificadores.
- El bloque CSS de la confirmación final estaba definido dos veces; queda uno, con los valores que
  ya se aplicaban.
- `docs/ARQUITECTURA.md` incluye las convenciones de código (idioma y nombres) para el código nuevo.
- **Carga del Estatuto**:
  - el PDF nuevo se procesa aparte y solo reemplaza al vigente (PDF, estructura e imágenes) si
    termina bien. Antes se reemplazaba primero, y si el procesamiento fallaba quedaba un PDF sin
    estructura;
  - se rechaza un PDF con más de 300 páginas, con páginas de más de unos 53 cm por lado o cuyo
    procesamiento supere 120 segundos. El Estatuto vigente tiene 56 páginas.
- `defusedxml` en las dependencias: `openpyxl` lo usa para leer de forma segura los Excel de la
  base de asociados.
- `SECURITY.md`: cómo reportar una vulnerabilidad de forma privada, plazos de respuesta y pruebas
  permitidas.
- El repositorio ya no contiene las direcciones, rutas ni cuentas de los servidores:
  - la documentación usa marcadores;
  - el despliegue de QA es una plantilla que `configurar-runner.sh` completa con el clon desde el
    que se ejecuta y su dueño;
  - en producción, la carpeta del clon y la de Tomcat son secretos del entorno `produccion`
    (`PROD_APP_DIR` y `PROD_TOMCAT_WEBAPPS`), que el log público del CI muestra como `***`.
    `actualizar.ps1` toma la carpeta de Tomcat de `-Tomcat` o de la variable `TOMCAT_WEBAPPS`.
- Los `.lock` y `SECURITY.md` también requieren la revisión del administrador del repositorio
  (`CODEOWNERS`).

## 1.5.0 — 2026-12-24

**Al desplegar:**
- El primer arranque aplica las migraciones 1 a 5. Revise en el log si alguna restricción se omitió
  por datos antiguos (`cmd /c "docker logs estatutos 2>&1 | findstr /i migraci"`).
- El contenedor pasa a correr como `ContainerUser`; `actualizar.ps1` ajusta los permisos de los
  volúmenes. Compruébelo con `docker exec estatutos whoami` (`user manager\containeruser`).
- Volver a 1.4.0 con `-Revertir` sigue funcionando. Esa versión mostraría algunas fechas con el
  sufijo de zona horaria (`-05:00`).

- **Migraciones versionadas del esquema** (`migraciones.py`, tabla `schema_migrations`): se aplican
  al arrancar, una sola vez, en una transacción y con bloqueo. Si una falla, la base queda como
  estaba y la aplicación no arranca, así que `actualizar.ps1` conserva la versión anterior.
- **Integridad en la base**:
  - claves foráneas en decisiones, uniones, enlaces de acceso y auditoría;
  - valores permitidos (`CHECK`) para estados, tipo de solicitud y perfiles;
  - índices para las consultas frecuentes.

  Una restricción que los datos existentes no cumplen se omite con un aviso en el log, en lugar de
  impedir el arranque.
- **Fechas con zona horaria**: se guardan en ISO 8601 con desplazamiento
  (`2026-12-24T10:30:00-05:00`). Las anteriores reciben el desplazamiento del servidor. En pantalla
  y en Excel se muestran en hora local.
- **Versiones del Estatuto**:
  - cada PDF queda registrado con su huella SHA-256 y una copia en `data/versiones`;
  - cada propuesta guarda la versión sobre la que se hizo, visible en el detalle (con enlace al
    PDF de esa versión) y en el Excel;
  - si ya hay propuestas, reemplazar el Estatuto exige confirmación;
  - el panel avisa qué textos no editables ya no existen en el documento nuevo;
  - al actualizar, el Estatuto vigente queda como primera versión y las propuestas existentes se
    asocian a ella.
- **Reintento de confirmaciones por correo**:
  - cada 10 minutos (`NOTIFICACIONES_REINTENTO_MIN`) se reenvían las que quedaron pendientes por un
    reinicio, las interrumpidas y las fallidas, hasta 8 intentos;
  - ninguna se envía dos veces, aunque haya varios procesos;
  - también se puede lanzar a mano con `python -m flask --app app reintentar-notificaciones`.
- **Contraseñas comunes**: el panel rechaza las más usadas y las que son una palabra o nombre común,
  el nombre de la entidad o parte del correo con números o símbolos al inicio o al final
  («Colombia2026!»). La lista es local (`utils/claves_comunes.txt`): la contraseña no sale del
  servidor. Las contraseñas actuales siguen sirviendo; la regla aplica al crear o cambiar una.
- El listado de propuestas se pagina de 100 en 100, conservando la búsqueda y el filtro.
- La estructura del Estatuto se lee una vez por cambio del archivo, no en cada petición.
- El CI revisa el estilo y los errores frecuentes con `ruff` y los tipos con `mypy`
  (configuración en `pyproject.toml`).
- **Pruebas en el navegador** (`tests_e2e`, Playwright): los recorridos del asociado, la Comisión y
  el Administrador, con revisión de accesibilidad (axe-core, WCAG 2.1 A y AA) en cada pantalla. Los
  despliegues esperan a que pasen.
- **Contenedor de producción sin privilegios**: la imagen de Windows corre como `ContainerUser` en
  lugar de `ContainerAdministrator`. `actualizar.ps1` da a ese usuario permiso sobre los volúmenes
  existentes antes de arrancar (también al revertir, sin afectar a las versiones anteriores).
- **Límites de recursos**: en producción, cada contenedor tiene hasta 2 GB de memoria y 2 CPU; en QA,
  la aplicación 1 GB, 2 CPU y 256 procesos, y PostgreSQL 1 GB, 1 CPU y 200 procesos.
- El CI construye y prueba la imagen de Windows en Windows Server 2025 (usuario, permisos de
  volúmenes anteriores, límites y healthcheck); el despliegue a producción espera esa prueba.
- Documentación nueva en `docs/`: requisitos con criterios de aceptación y sus pruebas
  (`REQUISITOS.md`), arquitectura con diagramas C4, modelo de datos, diccionario y decisiones
  (`ARQUITECTURA.md`) y plan de recuperación con RTO/RPO, runbook y rotación de secretos
  (`PLAN_RECUPERACION.md`).
- Accesibilidad: el enlace a la política de datos se distingue sin depender del color, y suben de
  contraste el paso pendiente del asistente, los textos de las tarjetas del tablero y el botón
  «Aceptar» al finalizar el registro.
- `deploy\probar-restauracion.ps1`: si PostgreSQL está en el mismo servidor, entra por `127.0.0.1`
  (antes usaba la dirección de `DATABASE_URL`, que `pg_hba.conf` no admite para `postgres`).
- Los mensajes de las herramientas de PostgreSQL ya no salen con caracteres cambiados en Windows
  PowerShell (`fall¾` en lugar de `falló`).

## 1.4.0 — 2026-12-23

- **Límites de intentos compartidos y persistentes**: los intentos fallidos de validación del
  asociado, de ingreso al panel y de enlaces de acceso se cuentan en la base, igual en todos los
  procesos y aunque se reinicie o se despliegue la aplicación. Cada bloqueo seguido dura más (hasta
  2 horas para asociados y 1 hora por cuenta del panel) y el mensaje indica cuánto falta.
- **Enlaces de contraseña del panel**: pedir un enlace nuevo ya no anula el que llegó antes; al usar
  uno se anulan todos y se levanta el bloqueo por intentos fallidos de esa cuenta. El enlace lleva
  el código en la parte final (`#t=…`), que el navegador no envía al servidor, así que no queda en
  los registros de acceso. Los enlaces enviados con la versión anterior siguen sirviendo hasta que
  vencen.
- **Sesión del asociado en el servidor**: la cookie solo lleva un identificador aleatorio (ya no el
  documento, el nombre ni la fecha de expedición), y al salir o finalizar la sesión deja de servir
  aunque se conserve la cookie. Vence tras 30 minutos sin uso u 8 horas en total.
- **Máximo 30 propuestas por persona y por día.**
- **Pista de auditoría del panel**: cada acción (ingreso, usuarios, cargas, restricciones,
  configuración, decisiones, exportación) queda en la tabla `admin_audit` con usuario, fecha e IP.
  La tabla no admite cambios ni borrados.
- Los formularios admiten hasta 512 KB (las cargas de la base y del Estatuto conservan su límite);
  el modo de carga de la base se valida.
- Correo: con usuario y contraseña SMTP se exige TLS o SSL, y los errores guardados enmascaran el
  correo del destinatario.
- Carga del Estatuto: un PDF dañado ya no produce un error en el servidor Windows.
- Accesibilidad: mejor contraste de botones, textos secundarios y bordes de campos; etiquetas en las
  búsquedas y enlace «Saltar al contenido».
- **Dependencias fijadas**: las imágenes y el CI instalan desde `requirements.lock` y
  `requirements-dev.lock` (versiones exactas con hash) y las imágenes base se fijan por digest. La
  imagen de Windows verifica la firma del instalador de Visual C++. El primer despliegue puede
  tardar más por la descarga de la imagen base de Windows.
- **CI**: `pip-audit`, `bandit`, cobertura mínima del 75 % y pruebas contra PostgreSQL 16
  (`tests_pg/`); comprueba que los `.lock` correspondan a `requirements*.txt`. Nuevas pruebas de
  restricciones, carga del Estatuto, configuración y confirmaciones.
- **Logs**: Docker rota los logs de los contenedores (5 × 10 MB) y, antes de reemplazar un
  contenedor, se archivan 180 días (`C:\ProgramData\EstatutosLogs` en producción,
  `/var/log/estatutos-qa` en QA).
- Producción y empleados solo despliegan versiones que pertenecen a `main`.
- `deploy\probar-restauracion.ps1`: restaura un respaldo diario en una base temporal, compara las
  filas por tabla, la borra y deja un acta con tiempos.
- Documentación: `README.md` y `DESPLIEGUE_DOCKER.md` reorganizados (arquitectura vigente,
  operación y anexo con las variantes no vigentes); dependencias y revisiones del CI en
  `docs/FLUJO_CI_CD.md`.

## 1.3.1 — 2026-12-23

- **Propuestas**: el servidor valida la referencia seleccionada contra el Estatuto procesado y
  guarda el capítulo, artículo, parágrafo, numeral, literal, página y texto citado tal como están
  en el Estatuto, no como los envía el navegador. Una referencia que no existe se rechaza con «La
  referencia seleccionada no coincide con el Estatuto vigente» y los apartados no habilitados para
  cambios se respetan siempre.
- **Runner de QA aislado**: corre con el usuario de sistema `estatutos-runner`, sin sudo ni Docker,
  en `/opt/actions-runner-estatutos`. El script de despliegue recibe solo el commit, lo trae de
  GitHub y únicamente despliega commits de `develop`. En el servidor:
  `sudo bash deploy/qa/configurar-runner.sh`.
- **Runners de QA y producción**: un hook de inicio de trabajo solo admite el despliegue de `ci.yml`
  disparado por un push a su rama; cualquier otro job falla sin ejecutarse. Producción:
  `deploy\configurar-runner-produccion.ps1`. El despliegue a producción comprueba además que el
  commit aprobado pertenece a `main`.
- **Respaldo diario cifrado de producción** (`deploy\programar-respaldo.ps1`): cada noche respalda
  las dos bases, las cifra (AES-256 + HMAC), comprueba que se pueden restaurar, las copia fuera del
  servidor y conserva 30 días. `deploy\restaurar-respaldo.ps1` descifra y verifica un respaldo.
- El respaldo previo a cada despliegue pasa la contraseña de PostgreSQL en `PGPASSWORD`, no en la
  línea de comandos.
- QA (publicado sin proxy): la aplicación deja de confiar en los encabezados `X-Forwarded-*`, y la
  imagen Linux ya no los acepta de cualquier origen en gunicorn.
- CI: acciones fijadas por SHA, pruebas de los hooks y del cifrado de respaldos, `CODEOWNERS` para
  CI/CD, despliegue y dependencias, y Dependabot con PR hacia `develop`.
- `docs/FLUJO_CI_CD.md`: PR obligatorio hacia `develop`, hooks de los runners, respaldo diario y
  restauración.

## 1.3.0 — 2026-12-23

- **Ingreso al panel con correo y contraseña**, en las dos instancias (asociados y empleados). Se
  retira la contraseña compartida (`ADMIN_PASSWORD_HASH` ya no se usa).
  - Perfiles: **Administrador** (todo el panel) y **Comisión** (solo el módulo de Propuestas:
    consultar y decidir).
  - Primer ingreso y recuperación con «¿Primer ingreso u olvidó su contraseña?»: enlace por correo
    de un solo uso que vence en 1 hora. La respuesta es la misma exista o no el correo, el enlace
    se arma con `PUBLIC_URL` (nunca con el dominio que envía el navegador) y la base solo guarda
    el hash del enlace.
  - Contraseñas de mínimo 10 caracteres con letras y números (hash scrypt). Al cambiar la
    contraseña, desactivar a alguien o cambiarle el perfil, su sesión abierta lo refleja de
    inmediato.
  - Límite de intentos por correo (5 en 15 minutos) y por IP; solicitudes de enlace limitadas
    por correo (3 por hora) y por IP. Todo queda en el log de auditoría.
  - Sección **Usuarios** (solo Administrador): crear (nombre, correo, perfil), cambiar perfil,
    activar/desactivar y reenviar el enlace. Nadie puede desactivarse ni quitarse el perfil de
    Administrador a sí mismo.
  - `ADMIN_INICIALES` en el `.env` de cada servidor crea los administradores iniciales (solo si
    su correo no existe). Los nombres y correos no están en el código.
  - Acceso de emergencia: `python -m flask --app app restablecer-admin <correo>`.
- **Decisión sobre cada propuesta**: al final del detalle, botones **Acepta**, **Rechaza** y
  **Unifica** con **Observaciones** obligatorias. «Unifica» une la propuesta a otra(s) por número
  (p. ej. dos propuestas iguales sobre el artículo 48); el enlace se ve en las dos. La decisión se
  puede cambiar (también volver a Pendiente) y cada cambio queda en el historial con quién, cuándo,
  estado y observación. El detalle lista las demás propuestas del mismo artículo para facilitar la
  unificación.
- Listado de propuestas: filtro y conteo por estado, búsqueda por número (`150` o `#150`) y
  búsqueda sin distinguir mayúsculas en PostgreSQL. El detalle muestra también la justificación,
  la modalidad y el grupo.
- Excel: columnas de estado, observaciones, «Unificada con», «Propuestas unificadas en esta»,
  quién decidió y cuándo, y una hoja «Historial de decisiones».
- Despliegue: `PUBLIC_URL` es obligatoria en producción; `actualizar.ps1` y `qa.sh` la validan
  antes de tocar nada y avisan si falta `ADMIN_INICIALES`.

## 1.2.4 — 2026-12-23

- Lectura del Estatuto corregida (parser versión 4):
  - Artículos 12, 46, 71, 73 y 76: en el PDF "Artículo" y "71." son dos fragmentos de la misma
    línea, y el formulario mostraba "Artículo 71 · Numeral 71" (más una zona vacía). Ahora es
    "Artículo 71".
  - Artículos 54 y 57: "PARÁGRAFO" y "1." partidos daban un "Parágrafo TRANSITORIO" vacío y un
    "Numeral 1"; ahora son "Parágrafo 1" y "Parágrafo 2", con sus literales.
  - Los 14 parágrafos sin número aparecían como "Parágrafo TRANSITORIO"; ahora son
    "Parágrafo único". Solo los 2 parágrafos transitorios reales conservan esa etiqueta.
- Al arrancar con una estructura de un parser anterior, la aplicación la regenera (sin redibujar
  las páginas) y corrige la referencia de las propuestas y restricciones ya guardadas; queda en el
  log de auditoría ("Estructura del Estatuto regenerada"). Si algo falla no cambia nada y lo
  reintenta en el siguiente arranque. No hace falta volver a cargar el PDF.

## 1.2.3 — 2026-12-23

- La aplicación no cambia: es la primera versión que se despliega sola. QA se actualiza en cada
  push a `develop` y producción (asociados y empleados) al fusionar en `main`, tras aprobar el
  despliegue en GitHub Actions; el tag `vX.Y.Z` lo crea el CI.
- `deploy/qa/instalar-runner.sh` y `deploy/instalar-runner-produccion.ps1`: instalan el runner de
  GitHub Actions de QA y de producción (versión fija con checksum verificado, servicio y, en QA,
  el permiso de despliegue). Comprueban antes de tocar nada que el servidor esté listo.
- `actualizar.ps1`: tras un despliegue correcto conserva las 5 imágenes de versión más recientes
  de la instancia (más la actual y la anterior) y los 20 respaldos de base más recientes, como QA.
- CI: valida la sintaxis de los scripts de PowerShell y que los que tienen tildes lleven BOM
  (Windows PowerShell 5.1 los leería mal).

## 1.2.2 — 2026-12-23

- Corrección: ningún apartado del Capítulo VIII se podía proponer ("La referencia seleccionada no
  es válida"). El título del capítulo mide 69 caracteres y la validación admitía 60 por campo;
  ahora admite 200 (`MAX_CAMPO_REFERENCIA`). Afecta a las instancias de asociados y de empleados.
- CI: `actions/checkout` y `actions/setup-python` actualizadas a v7 (Node.js 24); las versiones
  anteriores usaban Node.js 20, deprecado en GitHub Actions.
- Repositorio en GitHub: `main` solo recibe cambios por PR desde `develop`, fusionados por
  `Coopetrol-tec` y con las pruebas en verde (rulesets); no se pueden crear otras ramas. Entornos
  `qa` y `produccion` (este con aprobación). Falta instalar los runners para activar el despliegue
  automático: ver el estado en `docs/FLUJO_CI_CD.md`.
- `docs/FLUJO_CI_CD.md`: no marcar "Automatically delete head branches", porque GitHub intentaría
  borrar `develop` en cada fusión.

## 1.2.1 — 2026-12-04

- Variable `AUDIENCIA` (`asociados` por defecto, `empleados` en `.env.empleados`): en la instancia de
  empleados los textos visibles dicen "empleado" en lugar de "asociado" (inicio, formulario, página
  de no encontrado, mensajes y panel administrativo). La instancia de asociados no cambia.
- "Salir" con la sesión ya vencida (30 minutos) o cerrada en otra pestaña ya no muestra "token de
  seguridad no válido": cierra la sesión y vuelve al inicio (o al login del panel). Los demás
  formularios siguen exigiendo el token.
- `actualizar.ps1`: leer una variable ausente del `.env` (p. ej. `URL_PREFIX` en `.env.production`)
  detenía el despliegue de producción desde la 1.2.0; ahora devuelve vacío y se usa `/estatutos`.

## 1.2.0 — 2026-12-03

- Instancia de empleados: la misma aplicación publicada en `/estatutos-empleados` con base,
  volúmenes y configuración propios (`deploy\actualizar.ps1 -Entorno empleados`, contenedor
  `estatutos-empleados` en el puerto 8549, proxy `deploy/tomcat/estatutos-empleados.war`).
  Ver "Instancia de empleados" en `DESPLIEGUE_DOCKER.md`.
- El CI de producción también actualiza la instancia de empleados si el servidor tiene `.env.empleados`.
- `actualizar.ps1` comprueba la ruta de cada entorno (`URL_PREFIX`) y encuentra `pg_dump` en la
  instalación de PostgreSQL aunque no esté en el PATH (antes el despliegue `-NoInteractivo` se
  detenía sin respaldo).
- El healthcheck de `Dockerfile.windows` usa `URL_PREFIX` en lugar de `/estatutos` fijo.
- `.gitignore`/`.dockerignore`: excluyen `.env.empleados` y la carpeta `backup/`.

## 1.1.2 — 2026-11-11

- Flujo de ramas `main` (producción) y `develop` (QA) con CI/CD en GitHub Actions
  (`.github/workflows/ci.yml`, guía en `docs/FLUJO_CI_CD.md`).
- Pruebas automáticas con pytest (`tests/`, `requirements-dev.txt`).
- `deploy/qa.sh` despliega commits (no solo tags) y limpia imágenes de desarrollo antiguas;
  `deploy/qa/estatutos-qa-deploy` es el punto de entrada del runner de QA.
- `deploy/actualizar.ps1 -NoInteractivo` para el despliegue automático en producción.
- `SQLITE_PATH` configurable (usado por las pruebas).

## 1.1.1 — 2026-11-11

- Mejoras visuales (PR #3): "Validar" en el paso 1, botón "Descargar Estatuto Aquí", ancho
  mínimo en botones pequeños.
- Correo de confirmación: cierre "una mejor cooperativa" y firma de la Comisión de reforma de
  estatutos y actualización del código de buen gobierno de COOPETROL.
- Título por defecto del Estatuto: "Estatuto Coopetrol" (solo aplica a bases nuevas; en las
  existentes se cambia en el panel, "Nombre visible del documento").

## 1.1.0 — 2026-11-11 (producción)

Versión validada en QA (1.1.0-rc.4) que pasa a producción. Incluye todo lo de 1.1.0-rc.1 a rc.4.

- `deploy/actualizar.ps1` (producción Windows): imágenes por versión
  (`coopetrol/estatutos:windows-<versión>`), despliegue por tag (`-Version`), respaldo de la base
  antes de reemplazar el contenedor, vuelta automática si la versión nueva no responde y
  reversión manual (`-Revertir`, `-Revertir -A <versión>`).

## 1.1.0-rc.4 (QA) — 2026-11-11

- Nuevo texto del correo de confirmación (agradecimiento por participar en la reforma);
  se conserva la tabla con el detalle de las propuestas.

## 1.1.0-rc.3 (QA) — 2026-11-11

- Formulario de validación: el número de documento solo admite números, máximo 10 dígitos
  (filtro en el navegador y validación en el servidor).

## 1.1.0-rc.2 (QA) — 2026-11-11

- `deploy/qa.sh`: las operaciones de git se ejecutan como el usuario dueño del repositorio
  aunque el script corra con `sudo`. Admite servidores sin acceso a GitHub (remoto = bundle).

## 1.1.0-rc.1 (QA) — 2026-11-11

- Notificación por correo al asociado al pulsar **Finalizar registro**: un solo mensaje con
  todas las propuestas registradas en la sesión.
- Columna opcional `correo` en la base de asociados (carga CSV/Excel).
- Tabla `notifications` con el resultado de cada envío; resumen en el panel de administración.
- Archivo `VERSION`, visible en el panel de administración y en el log de arranque.
- Despliegue versionado de QA con reversión: `deploy/qa.sh`.

**Base de datos:** cambios solo aditivos (columna `associates.correo`, tabla `notifications`).
La versión 1.0.0 funciona sobre la base ya migrada, por lo que revertir no exige restaurar la base.

## 1.0.0 — 2026-11

- Versión en producción antes de las notificaciones (incluye la auditoría de seguridad).
