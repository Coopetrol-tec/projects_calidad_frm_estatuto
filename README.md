# Formulario de recomendaciones al Estatuto - COOPETROL

Aplicación web en **Python + Flask** para que los asociados (y, en una instancia aparte, los
empleados) de COOPETROL consulten el Estatuto y registren propuestas de modificación, adición o
eliminación, y para que la Comisión las revise.

| Entorno | Dónde | Base de datos |
|---|---|---|
| Producción | Windows Server, contenedores Windows detrás de Tomcat: `/estatutos` y `/estatutos-empleados` | PostgreSQL 16 |
| QA | Servidor Linux con Docker Compose | PostgreSQL 16 |
| Desarrollo local y pruebas | Su equipo | SQLite (sin instalar nada más) |

Despliegue y operación: [DESPLIEGUE_DOCKER.md](DESPLIEGUE_DOCKER.md). Ramas y CI/CD:
[docs/FLUJO_CI_CD.md](docs/FLUJO_CI_CD.md). Historial: [CHANGELOG.md](CHANGELOG.md).
Requisitos y criterios de aceptación: [docs/REQUISITOS.md](docs/REQUISITOS.md). Arquitectura,
modelo de datos y decisiones: [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md). Recuperación ante
fallas e incidentes: [docs/PLAN_RECUPERACION.md](docs/PLAN_RECUPERACION.md).

## Funcionalidades

### Vista del asociado
- Validación con número de documento y fecha de expedición contra la base cargada por el
  administrador. La respuesta es la misma si el documento no existe o la fecha no coincide.
- Autorización de tratamiento de datos personales con enlace configurable.
- Visor interactivo del Estatuto: al hacer clic en un capítulo, artículo, parágrafo, numeral o
  literal se precarga la referencia. Búsqueda por artículo o palabras.
- Propuesta con tipo de solicitud, texto propuesto, justificación y modalidad (individual o de
  grupo). La referencia se valida contra el Estatuto vigente y respeta los textos bloqueados.
- Varias propuestas por persona (máximo por día ajustable en el panel; 30 al inicio) y correo de
  confirmación al finalizar.

### Panel administrativo (`/admin`)
- Ingreso con **correo y contraseña**, dos perfiles:
  - **Administrador**: acceso completo, incluida la sección **Usuarios**;
  - **Comisión**: solo **Propuestas** (consultar y decidir).
- Primer ingreso y recuperación de contraseña con un enlace por correo (un solo uso, vence en 1 hora).
- Decisiones **Acepta**, **Rechaza** y **Unifica** con observaciones obligatorias e historial.
- Carga de la base de asociados, reemplazo del PDF del Estatuto, textos no editables, configuración
  (enlaces, título y máximo de propuestas por persona y día).
- Búsqueda y filtro de propuestas, y exportación a Excel con estado, observaciones e historial.
- Cada acción queda en la tabla `admin_audit` (usuario, fecha, IP), que no admite cambios ni borrados.

## 1. Desarrollo local (Visual Studio Code, Windows)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --require-hashes -r requirements-dev.lock
Copy-Item .env.example .env
python app.py
```

La aplicación queda en `http://127.0.0.1:5000` y el panel en `http://127.0.0.1:5000/admin`.
Con `DB_ENGINE=sqlite` (valor del `.env.example`) crea sola `instance/app.db`.

## 2. Pruebas

```powershell
python -m pytest -q tests                      # SQLite; no necesita nada más
```

`tests_pg/` repite los flujos que dependen del motor contra PostgreSQL, el de QA y producción. Use
una base **desechable**:

```powershell
$env:PRUEBAS_POSTGRES_URL = "postgresql://usuario@127.0.0.1:5432/base_de_pruebas"
python -m pytest -q tests_pg
```

El CI ejecuta las dos, con cobertura mínima del 75 %, además de `bandit`, `pip-audit`, `ruff` y
`mypy`. Las dos últimas se configuran en `pyproject.toml` y se corren igual en local:

```powershell
python -m ruff check .
python -m mypy
```

`tests_e2e/` recorre los flujos en un navegador real y revisa la accesibilidad con axe-core:

```powershell
python -m playwright install chromium            # una vez; o use Edge: --browser-channel msedge
python -m pytest -q tests_e2e
```

## 3. Acceso al panel

El panel no usa una contraseña compartida: cada persona entra con su correo y su contraseña.

- `ADMIN_INICIALES` (en el `.env` de cada servidor, **no** en el código: el repositorio es público)
  lista los administradores que se crean al arrancar si su correo aún no existe:

  ```env
  ADMIN_INICIALES=Nombre Apellido <correo@coopetrol.coop>; Otra Persona <otra@coopetrol.coop>
  ```

- Cada uno crea su contraseña en `/admin` → **¿Primer ingreso u olvidó su contraseña?**. El enlace
  se arma con `PUBLIC_URL`, nunca con el dominio que envía el navegador. En local, sin servidor de
  correo, use el acceso de emergencia.
- Los demás usuarios (Administrador o Comisión) se crean en **Usuarios**, dentro del panel.
- Acceso de emergencia (sin correo, o si nadie puede entrar):

  ```powershell
  python -m flask --app app restablecer-admin su-correo@coopetrol.coop
  ```

  Pide la contraseña nueva sin mostrarla y deja ese correo como Administrador activo.

## 4. Base de asociados

Archivos `.csv`, `.xlsx` o `.xlsm` con las columnas `cedula`, `nombre` y `fecha_expedicion`, y
`correo` opcional (para la confirmación por correo). Ejemplo con datos ficticios:
`plantillas/base_asociados_ejemplo.csv`.

1. Entre a `/admin` y abra **Base de asociados**.
2. Cargue el archivo y elija **Reemplazar la base vigente** o **Agregar a la base actual**.
3. Valide en el formulario público con un documento y su fecha de expedición.

Las cédulas se normalizan (sin puntos, espacios ni guiones) y los duplicados se unifican.

## 5. Estatuto interactivo

El proyecto incluye `data/estatuto.pdf` con su estructura (`data/estatuto_structure.json`) y las
imágenes del visor. Al reemplazar el Estatuto desde el panel, la aplicación procesa el PDF de nuevo
con PyMuPDF y conserva las propuestas y restricciones existentes sobre la nueva estructura.

El PDF nuevo se procesa aparte. Solo reemplaza al vigente (PDF, estructura e imágenes) si termina
bien. Se rechaza el PDF con más de 300 páginas, con páginas de más de unos 53 cm por lado o cuyo
procesamiento tarde más de 120 segundos (`MAX_*` en `utils/statute_parser.py`).

## 6. Dependencias

`requirements.txt` (aplicación) y `requirements-dev.txt` (pruebas y revisiones) declaran los rangos
permitidos. Las imágenes y el CI instalan desde `requirements.lock` y `requirements-dev.lock`:
versiones exactas verificadas por hash, válidas en Linux y Windows. Tras cambiar un `.txt`,
regenere los dos `.lock` (comandos en [docs/FLUJO_CI_CD.md](docs/FLUJO_CI_CD.md#dependencias)); el
CI falla si no corresponden.

## 7. Archivos principales

```text
acceso/                 ingreso al panel: contraseñas, enlaces de acceso y usuarios
app.py                  aplicación Flask (rutas y seguridad)
auditoria.py            pista de auditoría (registro y tabla admin_audit)
bd.py                   acceso a la base (SQLite o PostgreSQL)
configuracion/          variables del entorno y ajustes del panel
fechas.py               fechas guardadas (ISO 8601) y su formato en pantalla y Excel
propuestas/             propuestas: validación, decisiones de la Comisión, Excel y consultas
sesiones/               sesión del asociado y del panel, CSRF y límites de intentos
migraciones.py          esquema de la base, versionado (se aplica solo al arrancar)
notificaciones.py       correos de confirmación y de acceso al panel
serve.py                arranque con Waitress (contenedor Windows)
utils/statute_parser.py procesamiento del PDF del Estatuto
utils/claves_comunes.*  contraseñas comunes que el panel rechaza
templates/, static/     vistas, estilos y JavaScript
data/                   Estatuto incluido (PDF y estructura)
plantillas/             ejemplo de base de asociados
deploy/                 scripts de despliegue, respaldo y runners
deploy/tomcat/          proxy de Tomcat de cada instancia (.war)
tests/, tests_pg/       pruebas automáticas (SQLite y PostgreSQL)
tests_e2e/              recorridos en el navegador con revisión de accesibilidad
Dockerfile*             imágenes de QA (Linux) y de producción (Windows)
docker-compose.qa.yml   QA: aplicación y PostgreSQL
```

### Cambios en la base de datos

El esquema se define en `migraciones.py`: cada cambio es una función numerada que se agrega al
final de `MIGRACIONES`. Al arrancar, la aplicación aplica las pendientes una sola vez, en una
transacción y con bloqueo (tabla `schema_migrations`); si una falla, la base queda como estaba y la
aplicación no arranca. Reglas:

- Nunca modifique una migración ya publicada: agregue otra.
- Cada migración debe funcionar con la versión anterior de la aplicación, para poder revertir la
  imagen sin tocar la base (agregar columnas o tablas, no renombrar ni borrar).
- Pruébela en `tests/test_migraciones.py` y `tests_pg/test_migraciones_pg.py`.

### Correos pendientes

Cada proceso reintenta, cada 10 minutos (`NOTIFICACIONES_REINTENTO_MIN`), las confirmaciones que
quedaron pendientes o con error (hasta 8 intentos). Para lanzarlo a mano:

```powershell
python -m flask --app app reintentar-notificaciones
docker exec estatutos python -m flask --app app reintentar-notificaciones   # en producción
```

## 8. Seguridad y datos personales

- No suba archivos `.env*` ni bases de datos: viven solo en cada servidor.
- No incluya datos reales de asociados, contraseñas ni nombres de administradores en el código,
  los issues, los PR ni los logs del CI: el repositorio es público.
- La sesión del asociado se guarda en el servidor: la cookie no lleva su documento, nombre ni fecha.
- Las direcciones, rutas y cuentas de los servidores tampoco van en el repositorio: se documentan
  con marcadores (`<servidor de QA>`, `<carpeta del clon>`) y en producción son secretos del
  entorno (ver [docs/FLUJO_CI_CD.md § 7](docs/FLUJO_CI_CD.md#7-variables-secretos-y-activación)).
- Para reportar una vulnerabilidad, siga [SECURITY.md](SECURITY.md): reporte privado, nunca un issue.
