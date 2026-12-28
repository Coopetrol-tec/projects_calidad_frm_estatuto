# Arquitectura

Vista de la aplicación en dos niveles del modelo C4 (contexto y contenedores), su modelo de datos,
las decisiones de diseño vigentes y las convenciones de código. La operación (servidores, puertos,
despliegue) está en [DESPLIEGUE_DOCKER.md](../DESPLIEGUE_DOCKER.md) y los requisitos en
[REQUISITOS.md](REQUISITOS.md).

## 1. Contexto (C4, nivel 1)

```mermaid
flowchart LR
    asociado(["Asociado o empleado<br/>propone ajustes al Estatuto"])
    comision(["Comisión<br/>revisa y decide propuestas"])
    admin(["Administrador<br/>carga datos, configura y exporta"])
    app["Formulario de propuestas al Estatuto<br/>(esta aplicación)"]
    correo["Servidor de correo (SMTP)<br/>confirmaciones y enlaces de acceso"]
    github["GitHub<br/>código, CI y aprobación de despliegues"]

    asociado -- "valida sus datos y registra propuestas (HTTPS)" --> app
    comision -- "consulta y decide (HTTPS)" --> app
    admin -- "administra el panel (HTTPS)" --> app
    app -- "envía correos" --> correo
    github -- "despliega versiones aprobadas" --> app
```

## 2. Contenedores (C4, nivel 2)

```mermaid
flowchart TB
    navegador(["Navegador"])
    subgraph servidor["Servidor de producción (Windows Server 2025)"]
        tomcat["Tomcat 9<br/>HTTPS y enrutamiento por ruta"]
        subgraph docker["Docker (contenedores Windows, usuario sin privilegios)"]
            asociados["Aplicación: instancia de asociados<br/>Flask + Waitress"]
            empleados["Aplicación: instancia de empleados<br/>Flask + Waitress"]
        end
        volumenes[("Volúmenes por instancia<br/>PDF del Estatuto, versiones e imágenes")]
        pg[("PostgreSQL 16<br/>una base por instancia")]
        runner["Runner de GitHub Actions<br/>deploy\\actualizar.ps1"]
        respaldo["Tarea programada<br/>respaldo diario cifrado"]
    end
    smtp["Servidor SMTP"]

    navegador -- "HTTPS" --> tomcat
    tomcat -- "HTTP local" --> asociados
    tomcat -- "HTTP local" --> empleados
    asociados -- "SQL" --> pg
    empleados -- "SQL" --> pg
    asociados --- volumenes
    empleados --- volumenes
    asociados -- "SMTP con TLS" --> smtp
    empleados -- "SMTP con TLS" --> smtp
    runner -- "construye la imagen y reemplaza el contenedor" --> docker
    respaldo -- "pg_dump" --> pg
```

Dentro de cada contenedor:

| Componente | Archivo | Responsabilidad |
|---|---|---|
| Aplicación web | `app.py` | Rutas del asociado y del panel, carga de la base y del Estatuto; arma los demás módulos al arrancar |
| Configuración | `configuracion/` | `entorno.py` (variables del `.env` y del contenedor, validadas al arrancar: en producción una configuración insegura impide arrancar), `ajustes.py` (ajustes del panel y su validación) y `repositorio.py` (tabla `settings`). `entorno.py` y `ajustes.py` no usan Flask ni la base |
| Acceso a datos | `bd.py` | Conexión a SQLite o PostgreSQL, consultas con `?` en ambos motores, `INSERT` que devuelve el id |
| Acceso al panel | `acceso/` | `claves.py` (reglas de la contraseña y comparación con la guardada, sin Flask ni base), `enlaces.py` (enlaces de un solo uso para crear o restablecer la contraseña), `usuarios.py` (administradores iniciales e ingreso con correo y contraseña) y `repositorio.py` (consultas de usuarios y enlaces) |
| Sesiones | `sesiones/` | `tokens.py` (token CSRF y huella de los tokens guardados), `asociado.py` (sesión del asociado en `member_sessions`), `panel.py` (perfiles, usuario del panel y control de acceso por perfil) y `limites.py` (intentos fallidos en `limites_intentos`) |
| Auditoría | `auditoria.py` | Registro `estatutos.auditoria`, IP del cliente y acciones del panel en `admin_audit` |
| Fechas | `fechas.py` | Fecha actual en ISO 8601 con zona y formato para pantalla y Excel (filtro `fecha` de las plantillas) |
| Propuestas | `propuestas/` | `referencias.py` (apartado del Estatuto y restricciones), `servicio.py` (validación del asociado), `panel.py` (búsqueda, paginación y decisiones de la Comisión), `exportacion.py` (Excel) y `repositorio.py` (consultas). Solo `repositorio.py` usa la base; ninguno usa Flask |
| Migraciones | `migraciones.py` | Esquema versionado (`schema_migrations`), aplicado al arrancar en una transacción |
| Notificaciones | `notificaciones.py` | Correos de confirmación (sección `EMAIL_*`) y de acceso al panel (`MAIL_*`, o `EMAIL_*` si no está); reintentos en segundo plano |
| Procesamiento del Estatuto | `utils/statute_parser.py` | Del PDF a la estructura (capítulo, artículo, parágrafo, numeral, literal) y las zonas de clic |
| Contraseñas comunes | `utils/claves_comunes.py` | Rechazo de contraseñas comunes con una lista local |
| Interfaz | `templates/`, `static/js/` | Visor del Estatuto, formulario de propuesta y panel |

QA usa la misma aplicación en contenedores Linux (Gunicorn) con PostgreSQL en contenedor; ver
[DESPLIEGUE_DOCKER.md](../DESPLIEGUE_DOCKER.md#3-qa-linux).

## 3. Modelo de datos

```mermaid
erDiagram
    statute_versions ||--o{ proposals : "versión sobre la que se propuso"
    proposals ||--o{ proposal_decisions : "historial de decisiones"
    proposals ||--o{ proposal_unions : "unificada en"
    proposals ||--o{ proposal_unions : "recibe unificaciones"
    admin_users ||--o{ proposal_decisions : "decide"
    admin_users ||--o{ admin_password_tokens : "enlaces de acceso"
    admin_users ||--o{ admin_audit : "acciones"
    admin_users ||--o{ statute_versions : "carga"
    associates ||..o{ proposals : "cédula (sin clave foránea)"
    associates ||..o{ member_sessions : "cédula"
    associates ||..o{ notifications : "cédula"
```

`proposals.cedula` **no** referencia a `associates` a propósito: la base de asociados se reemplaza
completa en cada carga y las propuestas deben conservarse aunque la persona ya no esté en ella.

### Diccionario de datos

**DP** indica columnas con datos personales (Ley 1581 de 2012). Las fechas se guardan en ISO 8601
con zona horaria (`2026-12-24T10:30:00-05:00`).

| Tabla | Propósito | Columnas principales | DP |
|---|---|---|---|
| `associates` | Base autorizada para validar el ingreso; se reemplaza o amplía desde el panel | `cedula` (PK), `nombre`, `fecha_expedicion`, `correo`, `created_at` | Sí: todas salvo `created_at` |
| `proposals` | Cada propuesta registrada | `id`, `cedula`, `nombre`, referencia (`capitulo`, `articulo`, `paragrafo`, `numeral`, `literal`, `pagina`, `referencia_texto`), `tipo_cambio` (Modificación, Adición, Eliminación), `propuesta`, `justificacion`, `modalidad_propuesta`, `grupo_propuesta`, `consentimiento_at`, `estado` (pendiente, aceptada, rechazada, unificada) con `estado_observacion`, `estado_usuario`, `estado_at`, `statute_version_id` (FK) | Sí: `cedula`, `nombre` |
| `proposal_decisions` | Historial de decisiones sobre cada propuesta | `proposal_id` (FK, en cascada), `estado`, `observacion`, `unifica_con`, `usuario_id` (FK), `usuario_nombre`, `created_at` | Nombre de quien decide |
| `proposal_unions` | Relación entre una propuesta unificada y su destino | `proposal_id`, `destino_id` (FK, en cascada) | No |
| `statute_versions` | Cada PDF del Estatuto que estuvo vigente | `sha256` (único), `nombre_archivo`, `articulos`, `zonas`, `cargado_at`, `cargado_por` (FK), `origen` (carga, migracion, servidor), `vigente` (una sola a la vez) | No |
| `statute_restrictions` | Textos marcados como no editables | referencia (`capitulo` … `literal`), `mensaje`, `active` | No |
| `notifications` | Confirmaciones por correo y su estado de envío | `cedula`, `destino`, `proposal_ids`, `estado` (pendiente, enviando, enviado, error, sin_destino, deshabilitado), `intentos`, `ultimo_intento_at`, `error`, `sent_at` | Sí: `cedula`, `destino` |
| `member_sessions` | Sesiones del asociado en el servidor (la cookie solo lleva un identificador) | `sid_hash` (PK), `cedula`, `consent_at`, `proposal_ids`, `creada`, `ultimo_uso` | Sí: `cedula` |
| `limites_intentos` | Intentos fallidos y bloqueos, compartidos entre procesos | `ambito`, `clave` (huella, no el dato original), `fallos`, `bloqueos`, `bloqueado_hasta` | No (la clave es una huella) |
| `admin_users` | Usuarios del panel | `nombre`, `correo` (único), `rol` (admin, comision), `activo`, `password_hash`, `last_login_at` | Sí: `nombre`, `correo` |
| `admin_password_tokens` | Enlaces de un solo uso para crear o recuperar la contraseña | `user_id` (FK, en cascada), `token_hash` (solo la huella), `motivo`, `expires_at`, `used_at` | No |
| `admin_audit` | Pista de auditoría del panel, solo inserción | `created_at`, `usuario_id` (FK), `accion`, `detalle`, `ip` | Sí: `ip` |
| `settings` | Configuración editable desde el panel | `key`, `value` | No |
| `schema_migrations` | Migraciones aplicadas | `version`, `nombre`, `aplicada_at` | No |

## 4. Decisiones de arquitectura

Registro breve de las decisiones vigentes. Una decisión nueva se agrega al final; una que se
reemplaza se marca como sustituida, sin borrarla.

| N.º | Decisión | Motivo | Consecuencias |
|---|---|---|---|
| D-01 | Aplicación monolítica en Flask, con SQLite en desarrollo y PostgreSQL en QA y producción | Equipo pequeño y una sola necesidad de negocio; SQLite permite probar sin infraestructura | `tests_pg/` repite contra PostgreSQL los flujos que dependen del motor |
| D-02 | Producción en contenedores Windows detrás del Tomcat existente | El servidor y el nombre público ya existían y los comparte con otros sistemas | Imagen `Dockerfile.windows`; Tomcat solo enruta por ruta (`/estatutos`, `/estatutos-empleados`) |
| D-03 | Una instancia por público (asociados y empleados), con base y secretos propios | Datos y textos separados sin duplicar código | Ambas se despliegan juntas y con la misma versión |
| D-04 | Esquema versionado con migraciones numeradas que se aplican al arrancar | Cambios de esquema repetibles, atómicos y verificables en QA antes de producción | Una migración publicada no se modifica; cada una debe funcionar con la versión anterior de la aplicación (reversión sin tocar la base) |
| D-05 | Cada propuesta guarda la versión del Estatuto sobre la que se hizo | El Estatuto puede reemplazarse durante el proceso | `statute_versions` conserva cada PDF; reemplazarlo con propuestas existentes exige confirmación |
| D-06 | Sesión del asociado en el servidor; la cookie solo lleva un identificador | No exponer datos personales en el navegador y poder revocar sesiones | Tabla `member_sessions`; vencimiento por inactividad. `static/js/sesion.js` avisa al servidor mientras se usa la página y cierra la sesión tras 30 minutos sin uso |
| D-07 | Correos fuera de la transacción de la petición, con reintento en segundo plano | Una falla del servidor de correo no debe impedir finalizar el registro | Estados en `notifications`; un hilo por proceso y el comando `reintentar-notificaciones` |
| D-08 | Contraseñas comunes validadas con una lista local | La contraseña no debe salir del servidor | `utils/claves_comunes.txt` se regenera con el mismo módulo |
| D-09 | Contenedores sin privilegios de administrador y con límites de recursos | Reducir el impacto de una falla o un abuso | `ContainerUser` en Windows y `appuser` en Linux; permisos de volúmenes ajustados al desplegar |
| D-10 | Dependencias fijadas por hash e imágenes base por digest | Construcciones repetibles y sin paquetes alterados | Regenerar los `.lock` al cambiar `requirements*.txt` (el CI lo comprueba) |
| D-11 | `app.py` se divide por dominio y por partes, empezando por Propuestas: reglas en un servicio sin Flask ni base, SQL en un repositorio sobre `bd.py` | Un solo archivo de casi 2.900 líneas era difícil de revisar y de probar por partes | Los módulos nuevos no importan `app.py` (se puede ejecutar como `python app.py` sin importarlo dos veces); las rutas pasan a *Blueprints* cuando la sesión y la configuración también estén fuera de `app.py` |

## 5. Convenciones de código

Aplican al código nuevo. El código existente no se renombra solo por la convención: los nombres
de tablas y columnas cambiarían el esquema, y los de rutas, las direcciones que ya se usan.

| Tema | Convención | Ejemplos vigentes |
|---|---|---|
| Idioma | El dominio del negocio va en español: tablas, columnas, funciones, variables, mensajes, comentarios y archivos nuevos. Los términos de una biblioteca o protocolo se dejan como los usa (`request`, `session`, `hash`, `token`) | `statute_versions` (anterior a la convención) frente a `limites_intentos`, `registrar_accion`, `confirmacion_final.js` |
| Python | `snake_case`; constantes en mayúsculas; tipos en las firmas nuevas. `ruff` y `mypy` (configurados en `pyproject.toml`) se ejecutan en el CI | `MAX_CUERPO_FORMULARIO`, `validar_clave()` |
| Módulos | Reglas de negocio en funciones sin Flask ni base de datos; SQL en un repositorio que usa `bd.py`; ningún módulo importa `app.py`. La sesión, la auditoría y el acceso a datos usan Flask (`session`, `g`, `request`), pero no las rutas. Complejidad ciclomática de cada función ≤ 15 (`ruff`, regla C901) y firmas con tipos (`mypy`) | `propuestas/panel.py`, `propuestas/repositorio.py` |
| JavaScript | `camelCase` para funciones y variables; un archivo por pantalla o componente en `static/js/` | `iniciarModalidadPropuesta` |
| HTML y CSS | `id` en `camelCase`; clases CSS en minúsculas con guiones (bloque y `__elemento` donde ya se usa) | `#confirmacionFinalRegistro`, `.proposal-modal__dialog` |
| Archivos estáticos | Sin número de versión en el nombre ni `?v=` escrito a mano: `url_for('static', ...)` agrega `?v=` con la fecha de modificación del archivo | `js/confirmacion_final.js` |
| Esquema | Solo con una migración nueva al final de `MIGRACIONES` (ver la regla en el README) | `migraciones.py` |
| Commits y documentación | En español, en tiempo presente, explicando el porqué | — |
