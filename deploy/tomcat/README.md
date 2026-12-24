# Proxy de Tomcat

Tomcat publica cada instancia con un `.war` que solo reenvía las peticiones al contenedor. No
contiene código de la aplicación. `deploy\actualizar.ps1` copia el `.war` a `webapps` cuando
cambia, y Tomcat lo vuelve a desplegar solo.

| Archivo | Ruta pública | Destino |
|---|---|---|
| `estatutos.war` | `/estatutos/*` | `http://127.0.0.1:8547/estatutos` |
| `estatutos-empleados.war` | `/estatutos-empleados/*` | `http://127.0.0.1:8549/estatutos-empleados` |

Contenido de cada `.war`:

- `WEB-INF/web.xml`: `ProxyServlet` de [smiley-http-proxy-servlet](https://github.com/mitre/HTTP-Proxy-Servlet)
  con `targetUri` (el destino), `forwardip` (envía `X-Forwarded-For` y `X-Forwarded-Proto`),
  `preserveHost`, `preserveCookies`, sin seguir redirecciones, y 180 s de espera (reprocesar el
  PDF del Estatuto puede tardar).
- `META-INF/context.xml`: vuelve a poner `SameSite=Lax` en las cookies, que el proxy pierde al
  reescribirlas. Solo afecta a ese contexto.
- `WEB-INF/lib/`: `smiley-http-proxy-servlet` 1.12.1, `httpclient` 4.5.14, `httpcore` 4.4.16,
  `commons-codec` 1.15 y `commons-logging` 1.2.

`tests/test_proxy_tomcat.py` comprueba esos valores en el CI.

## Cambiar la configuración

Un `.war` es un ZIP. Para cambiar un parámetro, extraiga el archivo, edítelo y vuelva a
comprimirlo con las mismas rutas internas (con `/`, no `\`):

```bash
python - <<'EOF'
import zipfile
origen, destino = "deploy/tomcat/estatutos.war", "estatutos-nuevo.war"
with zipfile.ZipFile(origen) as z, zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as n:
    for item in z.infolist():
        datos = z.read(item)
        if item.filename == "WEB-INF/web.xml":
            datos = datos.replace(b"180000", b"240000")  # el cambio que necesite
        n.writestr(item, datos)
EOF
```

Reemplace el `.war` del repositorio por el nuevo, actualice la tabla de arriba y la prueba, y
despliegue como cualquier otra versión.

No use `Compress-Archive` de Windows PowerShell 5.1: guarda las rutas con `\` y Tomcat no
encuentra `WEB-INF/web.xml`.
