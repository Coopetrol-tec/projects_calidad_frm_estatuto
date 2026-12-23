# Historial de versiones

Cada versión desplegada corresponde a un tag de git (`vX.Y.Z`) y a una imagen Docker
`coopetrol/estatutos:X.Y.Z`. Para volver a una versión anterior ver
"Versiones y reversión" en `DESPLIEGUE_DOCKER.md`.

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
