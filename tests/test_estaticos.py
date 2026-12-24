"""Archivos estáticos: versión automática en la URL y sin versiones escritas a mano."""
import os
import re
from pathlib import Path

from flask import url_for

RAIZ = Path(__file__).resolve().parent.parent


def test_url_de_estaticos_lleva_la_fecha_de_modificacion(app):
    ruta = Path(app.app.static_folder) / "js" / "proposal.js"
    with app.app.test_request_context():
        url = url_for("static", filename="js/proposal.js")
        carpeta = url_for("static", filename="")
        inexistente = url_for("static", filename="js/no-existe.js")
        fuera = url_for("static", filename="../app.py")
    assert url.endswith(f"/static/js/proposal.js?v={int(os.stat(ruta).st_mtime)}")
    # La carpeta se usa como prefijo en el JavaScript: sin parámetros.
    assert carpeta.endswith("/static/")
    assert "?v=" not in inexistente and "?v=" not in fuera


def test_la_version_cambia_cuando_cambia_el_archivo(app):
    ruta = Path(app.app.static_folder) / "js" / "proposal.js"
    original = os.stat(ruta)
    try:
        os.utime(ruta, (original.st_atime, original.st_mtime + 3600))
        with app.app.test_request_context():
            url = url_for("static", filename="js/proposal.js")
        assert url.endswith(f"?v={int(original.st_mtime) + 3600}")
    finally:
        os.utime(ruta, ns=(original.st_atime_ns, original.st_mtime_ns))


def test_paginas_cargan_los_scripts_con_version(cliente):
    html = cliente.get("/").get_data(as_text=True)
    assert re.search(r'src="[^"]*/static/js/confirmacion_final\.js\?v=\d+"', html)
    assert re.search(r'href="[^"]*/static/css/styles\.css\?v=\d+"', html)


def test_sin_versiones_escritas_a_mano():
    """Ni ?v=N en las plantillas ni _vN en los nombres de archivos estáticos."""
    for plantilla in (RAIZ / "templates").glob("*.html"):
        assert not re.search(r"\?v=\d", plantilla.read_text(encoding="utf-8")), plantilla.name
    for archivo in (RAIZ / "static").rglob("*"):
        if archivo.is_file() and "generated" not in archivo.parts:
            assert not re.search(r"_v\d+\.", archivo.name), archivo.name
