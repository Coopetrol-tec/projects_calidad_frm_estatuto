# Plan de recuperación y runbook

Cómo se recupera el servicio ante una falla, cuánto puede tardar y cuántos datos se pueden perder,
y qué hacer ante un incidente con datos personales. Los comandos de despliegue y respaldo están en
[DESPLIEGUE_DOCKER.md](../DESPLIEGUE_DOCKER.md).

- **Estado**: propuesta técnica (versión 1.5.0). Los objetivos deben aprobarlos Infraestructura,
  TI y el responsable del tratamiento de datos; hasta entonces son la referencia de trabajo.
- **Revisión**: después de cada simulacro, de cada incidente y al cambiar la infraestructura.

## 1. Objetivos

| Objetivo | Valor propuesto | Cómo se cumple |
|---|---|---|
| **RPO** (datos que se pueden perder) | 24 horas | Respaldo diario cifrado a las 01:30, con copia fuera del servidor; además, un respaldo antes de cada despliegue |
| **RTO** de una versión defectuosa | 15 minutos | Reversión automática si la versión nueva no responde; manual con `actualizar.ps1 -Revertir` (segundos) |
| **RTO** de una base dañada | 2 horas | Restaurar el último respaldo diario (la prueba del 2026-12-23 tardó 6 s en total) |
| **RTO** con pérdida del servidor | 2 días hábiles | Servidor nuevo con Docker y PostgreSQL, código desde GitHub y la base desde la copia externa |

## 2. Qué se respalda

| Elemento | Respaldo | Si se pierde |
|---|---|---|
| Bases PostgreSQL (asociados y empleados) | Diario cifrado (30 días) y antes de cada despliegue | Se restaura el último respaldo |
| Código y configuración de despliegue | GitHub (ramas, tags `vX.Y.Z`) | Se clona de nuevo |
| Archivos `.env*` (secretos) | Copia de TI fuera del servidor | Se regeneran los secretos (sección 5) |
| Clave de los respaldos (`clave.txt`) | Copia de TI fuera del servidor | **Los respaldos cifrados no se pueden leer**: verificar la copia en cada simulacro |
| Volúmenes: PDF vigente, versiones del Estatuto e imágenes | No entran en el respaldo diario | Las imágenes se regeneran del PDF. El PDF vigente y sus versiones deben recuperarse de la gestión documental de la cooperativa (**acción pendiente**: incluirlos en el respaldo diario) |

## 3. Escenarios

### 3.1 La versión nueva falla

1. Si no responde al desplegar, `actualizar.ps1` vuelve solo a la anterior.
2. Si el problema aparece después: `deploy\actualizar.ps1 -Revertir` (y `-Entorno empleados`).
   No toca la base: las migraciones son aditivas y la versión anterior funciona sobre la base
   actualizada.
3. Corregir en `develop`, probar en QA y publicar una versión nueva.

### 3.2 Datos dañados o borrados por error

1. Detener el contenedor de la instancia afectada (`docker stop estatutos`) para que no cambie más
   la base.
2. Elegir el respaldo: el diario de la fecha anterior al daño o el previo al último despliegue.
3. `deploy\restaurar-respaldo.ps1 -Archivo <respaldo.dump.enc>`: descifra, verifica e indica el
   comando `pg_restore`.
4. Restaurar sobre la base, arrancar el contenedor (`deploy\actualizar.ps1 -Revertir -A <versión
   actual>` o `docker start`) y comprobar el panel.
5. Borrar el archivo descifrado. Registrar el incidente (sección 4) e informar a la Comisión las
   propuestas registradas entre el respaldo y la restauración, que se pierden.

### 3.3 Pérdida del servidor

1. Infraestructura provee un servidor Windows Server 2025 con Docker (contenedores Windows),
   PostgreSQL 16 y Tomcat 9.
2. Restaurar los `.env*` y `clave.txt` desde la copia de TI; si no existen, regenerar los secretos
   (sección 5).
3. Restaurar las dos bases desde la copia externa del respaldo diario.
4. Clonar el repositorio, ejecutar `deploy\actualizar.ps1 -Version vX.Y.Z` para cada instancia y
   cargar el PDF del Estatuto desde el panel.
5. Reinstalar el runner y la tarea de respaldo (`deploy\instalar-runner-produccion.ps1`,
   `deploy\programar-respaldo.ps1`) y probar la restauración en el servidor nuevo.

## 4. Incidentes con datos personales

Aplica cuando datos de asociados, empleados o usuarios del panel pudieron conocerse, alterarse o
perderse sin autorización (Ley 1581 de 2012).

1. **Contener**: retirar la publicación si es necesario (borrar el `.war` de Tomcat), desactivar
   usuarios del panel comprometidos y rotar los secretos afectados (sección 5).
2. **Preservar evidencia**: logs archivados en `C:\ProgramData\EstatutosLogs`, `docker logs`, la
   tabla `admin_audit` y los logs de Tomcat. No borrar ni reiniciar antes de copiarlos.
3. **Evaluar**: qué datos, de cuántas personas, desde cuándo y por qué vía.
4. **Notificar**: el responsable del tratamiento reporta el incidente a la Superintendencia de
   Industria y Comercio en el Registro Nacional de Bases de Datos dentro del plazo vigente (hoy,
   15 días hábiles desde que se detecta) y decide, con el área jurídica, el aviso a los titulares.
5. **Corregir y cerrar**: causa raíz, corrección desplegada, lecciones aprendidas y actualización
   de este plan.

## 5. Rotación de secretos

| Secreto | Dónde | Cómo rotarlo | Efecto |
|---|---|---|---|
| `SECRET_KEY` | `.env.production`, `.env.empleados` | Valor nuevo de 64 caracteres aleatorios y volver a desplegar | Se cierran todas las sesiones, de asociados y del panel |
| Contraseña de la base | `DATABASE_URL` y PostgreSQL | `ALTER ROLE … PASSWORD …`, actualizar el `.env` y volver a desplegar | Ninguno si se hace en ese orden, en una ventana corta |
| Contraseñas del correo | `EMAIL_HOST_PASSWORD` (aplicación) y `MAIL_PASSWORD` (cuentas del panel) | Cambiarla en el servidor de correo, luego en el `.env` y volver a desplegar | Los correos fallidos entre tanto se reintentan |
| Clave de respaldos | `clave.txt` | Clave nueva; **conservar la anterior** mientras existan respaldos cifrados con ella (30 días) | Los respaldos nuevos usan la clave nueva |
| Deploy key y runner | GitHub y el servidor | Nueva deploy key de solo lectura; volver a registrar el runner | Ninguno |
| Contraseñas del panel | Cada usuario | Desactivar la cuenta (cierra su sesión), reactivarla y usar "Reenviar enlace" | La persona define una contraseña nueva con el enlace |

## 6. Simulacros

Al menos una vez por trimestre y después de cambios en PostgreSQL o en el servidor:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\probar-restauracion.ps1 -RespaldoNuevo
powershell -ExecutionPolicy Bypass -File deploy\probar-restauracion.ps1 -RespaldoNuevo -Instancia empleados
```

El acta queda en `C:\ProgramData\EstatutosRespaldo\actas` con los tiempos y la comparación de filas.

| Fecha | Alcance | Resultado | Tiempo total |
|---|---|---|---|
| 2026-12-23 | Restauración del respaldo cifrado de las dos bases en una base temporal | Correcta: todas las tablas con las mismas filas | 6 s (producción) |

Pendiente para el próximo simulacro: recuperar la clave de respaldos y los `.env*` desde la copia de
TI (no desde el servidor) y medir el escenario 3.3 completo en un servidor de prueba.
