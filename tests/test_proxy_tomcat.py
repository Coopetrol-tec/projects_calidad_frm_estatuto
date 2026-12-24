"""Configuración de los .war con los que Tomcat publica cada instancia (ver deploy/tomcat/README.md).

Los .war son binarios: estas pruebas dejan a la vista, en el CI, lo que hacen.
"""
import re
import zipfile
from pathlib import Path

import pytest

TOMCAT = Path(__file__).resolve().parent.parent / "deploy" / "tomcat"
ACTUALIZAR = Path(__file__).resolve().parent.parent / "deploy" / "actualizar.ps1"

DESTINOS = {
    "estatutos.war": ("http://127.0.0.1:8547/estatutos", 8547),
    "estatutos-empleados.war": ("http://127.0.0.1:8549/estatutos-empleados", 8549),
}
LIBRERIAS = {
    "WEB-INF/lib/smiley-http-proxy-servlet-1.12.1.jar",
    "WEB-INF/lib/httpclient-4.5.14.jar",
    "WEB-INF/lib/httpcore-4.4.16.jar",
    "WEB-INF/lib/commons-codec-1.15.jar",
    "WEB-INF/lib/commons-logging-1.2.jar",
}


def _parametros(web_xml: bytes) -> dict[str, str]:
    texto = web_xml.decode("utf-8")
    return dict(re.findall(r"<param-name>([^<]+)</param-name>\s*<param-value>([^<]*)</param-value>", texto))


@pytest.mark.parametrize("war", sorted(DESTINOS))
def test_war_reenvia_a_su_contenedor(war):
    destino, puerto = DESTINOS[war]
    with zipfile.ZipFile(TOMCAT / war) as z:
        archivos = {i.filename for i in z.infolist() if not i.is_dir()}
        assert archivos == {"WEB-INF/web.xml", "META-INF/context.xml"} | LIBRERIAS
        assert all("\\" not in nombre for nombre in archivos)
        parametros = _parametros(z.read("WEB-INF/web.xml"))
        contexto = z.read("META-INF/context.xml")

    assert parametros["targetUri"] == destino
    assert parametros["forwardip"] == "true"
    assert parametros["preserveHost"] == "true"
    assert parametros["preserveCookies"] == "true"
    assert parametros["http.protocol.handle-redirects"] == "false"
    assert parametros["http.socket.timeout"] == parametros["http.read.timeout"] == "180000"
    # El proxy pierde SameSite al reescribir las cookies; Tomcat lo vuelve a poner en este contexto.
    # (Los comentarios del context.xml de estatutos.war están en Latin-1: se busca el atributo en bytes.)
    assert b'sameSiteCookies="lax"' in contexto
    # El puerto coincide con el que publica actualizar.ps1 para esa instancia.
    asignacion = re.search(rf'\$Puerto = (\d+);[^\n]*\n[^\n]*\$War = "{re.escape(war)}"',
                           ACTUALIZAR.read_text(encoding="utf-8-sig"))
    assert asignacion and int(asignacion.group(1)) == puerto


def test_solo_estan_los_war_y_su_documentacion():
    assert sorted(p.name for p in TOMCAT.iterdir()) == ["README.md", *sorted(DESTINOS)]
