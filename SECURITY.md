# Política de seguridad

Este repositorio contiene el formulario de recomendaciones al Estatuto de COOPETROL. Agradecemos
que nos informe de cualquier vulnerabilidad que encuentre.

## Versiones con soporte

Solo la versión publicada más reciente (rama `main`, último tag `vX.Y.Z`) recibe correcciones de
seguridad.

## Cómo reportar una vulnerabilidad

Use el reporte privado de GitHub: pestaña **Security** de este repositorio → **Report a
vulnerability**. Solo lo ven los administradores del repositorio.

- **No** abra un issue ni un pull request público, ni publique el detalle antes de que se corrija.
- **No** incluya datos personales de asociados ni de empleados. Si la vulnerabilidad los expone,
  descríbala sin copiarlos.

Incluya, si puede:

- qué componente o ruta afecta y en qué versión;
- los pasos para reproducirla;
- el impacto que estima;
- una propuesta de corrección, si la tiene.

## Qué puede esperar

| Etapa | Plazo |
|---|---|
| Acuse de recibo | 5 días hábiles |
| Evaluación inicial y severidad | 10 días hábiles |
| Corrección de severidad crítica o alta | 30 días calendario |
| Corrección de severidad media o baja | En la siguiente versión planificada |

Le informaremos el avance por el mismo reporte. Cuando la corrección esté desplegada podremos
reconocer su aporte, si así lo desea.

## Pruebas permitidas

- Pruebe sobre su propia instalación local (ver el README): no necesita datos reales.
- **No** haga pruebas contra el servicio en producción: ni de denegación de servicio ni
  automatizadas, y nada que acceda a datos de terceros o los modifique.
- La ingeniería social y las pruebas sobre otros sistemas de COOPETROL quedan fuera del alcance.

## Datos personales

COOPETROL trata los datos personales conforme a la Ley 1581 de 2012 y a su política de tratamiento
de datos. Si un incidente compromete datos personales, se gestiona según el plan de respuesta de
[docs/PLAN_RECUPERACION.md](docs/PLAN_RECUPERACION.md).
