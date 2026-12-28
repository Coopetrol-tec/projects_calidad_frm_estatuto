"""Rutas administrativas críticas (QA-01): restricciones, carga del Estatuto y configuración; y los
requisitos RF-03 (respuesta única al validar) y RF-09 (cada asociado ve solo sus confirmaciones)."""
import hashlib
import io
import shutil

import pytest

from conftest import CSRF, nuevo_cliente
from propuestas import panel as panel_propuestas
from test_app import (  # noqa: F401 (fixtures)
    CAMPOS_REFERENCIA,
    base,
    enviar,
    ingresar,
    no_bloqueados,
    proponer,
    referencia,
)


def acciones(db, accion):
    return db.execute("SELECT detalle FROM admin_audit WHERE accion = ? ORDER BY id", (accion,)).fetchall()


@pytest.fixture
def libre(app):
    """Un artículo sin restricciones ni subdivisiones."""
    return next(i for i in no_bloqueados(app)
                if (i.get("articulo") or "").isdigit() and not i.get("paragrafo")
                and not i.get("numeral") and not i.get("literal") and not i.get("continuation"))


def restringir(admin, item, mensaje="No editable en prueba"):
    return admin.post("/admin/restricciones/guardar", data={
        "_csrf_token": CSRF, "mensaje": mensaje, **{k: item.get(k) or "" for k in CAMPOS_REFERENCIA},
    }, follow_redirects=True)


def restriccion_activa(db, item):
    return db.execute(
        "SELECT id, mensaje FROM statute_restrictions WHERE active = 1 AND COALESCE(capitulo, '') = ? "
        "AND COALESCE(articulo, '') = ? AND COALESCE(paragrafo, '') = ? AND COALESCE(numeral, '') = ? "
        "AND COALESCE(literal, '') = ?", tuple(item.get(k) or "" for k in CAMPOS_REFERENCIA),
    ).fetchone()


# --- Restricciones (textos no editables) ------------------------------------------

def test_restriccion_bloquea_la_propuesta_y_al_retirarla_se_admite(app, admin, base, db, libre):
    html = restringir(admin, libre).get_data(as_text=True)
    assert "Texto marcado como no editable." in html
    regla = restriccion_activa(db, libre)
    assert regla and regla[1] == "No editable en prueba"
    assert acciones(db, "restriccion_creada")

    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    r = enviar(c, libre)
    assert r.status_code == 422 and "No editable en prueba" in r.get_json()["errors"]

    # Guardarla otra vez solo actualiza el mensaje (no duplica).
    assert "se actualizó su mensaje" in restringir(admin, libre, "Otro mensaje").get_data(as_text=True)
    assert restriccion_activa(db, libre) == (regla[0], "Otro mensaje")

    html = admin.post(f"/admin/restricciones/{regla[0]}/habilitar", data={"_csrf_token": CSRF},
                      follow_redirects=True).get_data(as_text=True)
    assert "volvió a quedar habilitado" in html
    assert restriccion_activa(db, libre) is None
    assert acciones(db, "restriccion_retirada")[-1] == (f"id={regla[0]}",)
    assert enviar(c, libre).status_code == 200


@pytest.mark.parametrize("cambios, error", [
    ({"articulo": "999"}, "no coincide con el Estatuto vigente"),
    (dict.fromkeys(CAMPOS_REFERENCIA, ""), "Seleccione en el Estatuto"),
])
def test_restriccion_invalida_no_se_guarda(admin, db, libre, cambios, error):
    antes = db.execute("SELECT COUNT(*) FROM statute_restrictions").fetchone()[0]
    html = restringir(admin, {**libre, **cambios}).get_data(as_text=True)
    assert error in html
    assert db.execute("SELECT COUNT(*) FROM statute_restrictions").fetchone()[0] == antes


def test_la_comision_no_gestiona_restricciones(comision, db, libre):
    r = comision.post("/admin/restricciones/guardar", data={
        "_csrf_token": CSRF, **{k: libre.get(k) or "" for k in CAMPOS_REFERENCIA}})
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/propuestas")
    assert restriccion_activa(db, libre) is None


# --- Carga del Estatuto ------------------------------------------------------------

@pytest.fixture
def estatuto_temporal(app, tmp_path, monkeypatch):
    """Rutas del Estatuto en una carpeta temporal: la carga real no toca data/ del proyecto."""
    pdf = tmp_path / "estatuto.pdf"
    shutil.copy(app.STATUTE_PDF, pdf)
    shutil.copy(app.STATUTE_STRUCTURE, tmp_path / "estatuto_structure.json")
    monkeypatch.setattr(app, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app, "STATUTE_PDF", pdf)
    monkeypatch.setattr(app, "STATUTE_STRUCTURE", tmp_path / "estatuto_structure.json")
    monkeypatch.setattr(app, "PAGE_IMAGES_DIR", tmp_path / "pages")
    monkeypatch.setattr(app, "STATUTE_VERSIONS_DIR", tmp_path / "versiones")
    return pdf


def subir_estatuto(admin, contenido, nombre="estatuto.pdf", confirmar=True):
    datos = {"_csrf_token": CSRF, "estatuto": (io.BytesIO(contenido), nombre)}
    if confirmar:
        datos["confirmar_reemplazo"] = "on"
    return admin.post("/admin/estatuto/cargar", data=datos, content_type="multipart/form-data", follow_redirects=True)


def version_vigente(db):
    return db.execute("SELECT id, sha256, origen, cargado_por FROM statute_versions WHERE vigente = 1").fetchone()


@pytest.mark.parametrize("contenido, nombre, error", [
    (b"%PDF-1.4 esto no es un PDF", "estatuto.pdf", "no es un PDF válido"),
    (b"texto plano", "estatuto.pdf", "no es un PDF válido"),
    (b"%PDF-1.4", "estatuto.docx", "debe ser un archivo PDF"),
])
def test_un_archivo_invalido_no_reemplaza_el_estatuto(admin, estatuto_temporal, contenido, nombre, error):
    original = estatuto_temporal.read_bytes()
    assert error in subir_estatuto(admin, contenido, nombre).get_data(as_text=True)
    assert estatuto_temporal.read_bytes() == original
    assert list(estatuto_temporal.parent.glob("tmp*.pdf")) == []  # sin temporales huérfanos


def _pdf(paginas):
    import pymupdf

    doc = pymupdf.open()
    for _ in range(paginas):
        doc.new_page()
    return doc.tobytes()


def test_un_pdf_fuera_de_limites_no_reemplaza_el_estatuto(app, admin, db, estatuto_temporal):
    original, antes = estatuto_temporal.read_bytes(), version_vigente(db)
    from utils.statute_parser import MAX_PAGINAS

    html = subir_estatuto(admin, _pdf(MAX_PAGINAS + 1)).get_data(as_text=True)
    assert "No se reemplazó el Estatuto: el PDF tiene 301 páginas y el máximo es 300." in html
    assert estatuto_temporal.read_bytes() == original and version_vigente(db) == antes
    assert list(estatuto_temporal.parent.glob("tmp*.pdf")) == []


def test_si_el_procesamiento_falla_el_estatuto_queda_como_estaba(app, admin, db, estatuto_temporal, monkeypatch):
    original, antes = estatuto_temporal.read_bytes(), version_vigente(db)
    estructura = app.STATUTE_STRUCTURE.read_bytes()

    def falla(*_args, **_kwargs):
        raise RuntimeError("falla de prueba")

    monkeypatch.setattr(app, "process_statute_pdf", falla)
    html = subir_estatuto(admin, original + b"\n% otra\n").get_data(as_text=True)
    assert "No se reemplazó el Estatuto: no fue posible procesar el PDF." in html
    assert estatuto_temporal.read_bytes() == original and version_vigente(db) == antes
    assert app.STATUTE_STRUCTURE.read_bytes() == estructura
    assert list(estatuto_temporal.parent.glob("tmp*.pdf")) == []


def test_cargar_el_estatuto_lo_procesa_y_registra_la_version(app, admin, db, estatuto_temporal):
    contenido = estatuto_temporal.read_bytes() + b"\n% copia de prueba\n"  # otra huella: versión nueva
    estatuto_temporal.unlink()
    html = subir_estatuto(admin, contenido).get_data(as_text=True)
    version = version_vigente(db)
    assert f"Estatuto actualizado correctamente (versión {version[0]}): 100 artículos" in html
    assert estatuto_temporal.read_bytes() == contenido
    with app.app.app_context():
        assert app.load_structure()["article_count"] == 100
    assert any(app.PAGE_IMAGES_DIR.glob("page_*.png"))
    assert version[1] == hashlib.sha256(contenido).hexdigest() and version[2] == "carga" and version[3]
    assert (app.STATUTE_VERSIONS_DIR / f"{version[1]}.pdf").read_bytes() == contenido
    assert acciones(db, "estatuto_cargado")[-1][0].startswith(f"version={version[0]} articulos=100 propuestas_existentes=")


def test_con_propuestas_el_reemplazo_exige_confirmacion(admin, db, estatuto_temporal, base, referencia):
    original = estatuto_temporal.read_bytes()
    total = db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]
    assert total
    html = subir_estatuto(admin, original + b"\n% otra\n", confirmar=False).get_data(as_text=True)
    assert f"Hay {total} propuestas registradas" in html and "marque la confirmación" in html
    assert estatuto_temporal.read_bytes() == original


def test_las_propuestas_conservan_la_version_sobre_la_que_se_hicieron(app, admin, db, estatuto_temporal, base, referencia):
    antes = version_vigente(db)[0]
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    anterior = proponer(c, referencia)
    assert db.execute("SELECT statute_version_id FROM proposals WHERE id = ?", (anterior,)).fetchone()[0] == antes

    subir_estatuto(admin, estatuto_temporal.read_bytes() + b"\n% version nueva\n")
    nueva = version_vigente(db)[0]
    assert nueva != antes
    ultima = proponer(c, referencia)
    versiones = dict(db.execute("SELECT id, statute_version_id FROM proposals WHERE id IN (?, ?)", (anterior, ultima)))
    assert versiones == {anterior: antes, ultima: nueva}

    detalle = admin.get(f"/admin/propuestas/{anterior}").get_data(as_text=True)
    assert f"/admin/estatuto/versiones/{antes}.pdf" in detalle
    panel = admin.get("/admin/dashboard").get_data(as_text=True)
    assert f"Ver PDF de la versión {nueva}" in panel and f"Ver PDF de la versión {antes}" in panel


def test_el_pdf_de_una_version_se_descarga_desde_el_panel(app, admin, db, estatuto_temporal):
    subir_estatuto(admin, estatuto_temporal.read_bytes() + b"\n% para descargar\n")
    vid, sha = version_vigente(db)[:2]
    r = admin.get(f"/admin/estatuto/versiones/{vid}.pdf")
    assert r.status_code == 200 and r.mimetype == "application/pdf"
    assert hashlib.sha256(r.get_data()).hexdigest() == sha
    assert admin.get("/admin/estatuto/versiones/999999.pdf").status_code == 404
    assert nuevo_cliente(app).get(f"/admin/estatuto/versiones/{vid}.pdf").status_code == 302


def test_avisa_los_textos_no_editables_que_no_estan_en_el_estatuto_nuevo(admin, db, estatuto_temporal):
    db.execute(
        "INSERT INTO statute_restrictions (articulo, mensaje, active) VALUES ('999', 'Artículo inexistente', 1)"
    )
    db.commit()
    try:
        html = subir_estatuto(admin, estatuto_temporal.read_bytes()).get_data(as_text=True)
        assert "textos no editables activos no se encuentran en el Estatuto nuevo" in html
    finally:
        db.execute("UPDATE statute_restrictions SET active = 0 WHERE articulo = '999'")
        db.commit()


def test_al_arrancar_registra_un_pdf_cambiado_fuera_del_panel(app, db, estatuto_temporal):
    estatuto_temporal.write_bytes(estatuto_temporal.read_bytes() + b"\n% cambiado en el servidor\n")
    vid = app.sincronizar_version_estatuto()
    assert vid and version_vigente(db)[:3] == (vid, hashlib.sha256(estatuto_temporal.read_bytes()).hexdigest(), "servidor")
    assert app.sincronizar_version_estatuto() is None  # sin cambios: no registra otra


# --- Configuración ---------------------------------------------------------------

def test_configuracion_valida_se_guarda(admin, db):
    r = admin.post("/admin/configuracion", data={
        "_csrf_token": CSRF, "admission_url": "https://www.coopetrol.coop/admision/",
        "privacy_url": "https://www.coopetrol.coop/datos.pdf", "statute_title": "Estatuto de prueba",
    }, follow_redirects=True)
    assert "Configuración guardada." in r.get_data(as_text=True)
    valores = dict(db.execute("SELECT key, value FROM settings").fetchall())
    assert valores["admission_url"] == "https://www.coopetrol.coop/admision/"
    assert valores["statute_title"] == "Estatuto de prueba"


@pytest.mark.parametrize("campo, valor, error", [
    ("admission_url", "javascript:alert(1)", "direcciones web completas"),
    ("privacy_url", "ftp://servidor/archivo", "direcciones web completas"),
    ("statute_title", "x" * 201, "máximo 200 caracteres"),
])
def test_configuracion_invalida_se_rechaza(admin, db, campo, valor, error):
    antes = dict(db.execute("SELECT key, value FROM settings").fetchall())
    r = admin.post("/admin/configuracion", data={"_csrf_token": CSRF, campo: valor}, follow_redirects=True)
    assert error in r.get_data(as_text=True)
    assert dict(db.execute("SELECT key, value FROM settings").fetchall()) == antes


def test_el_panel_muestra_y_guarda_el_maximo_diario(admin, db):
    panel = admin.get("/admin/dashboard").get_data(as_text=True)
    assert 'name="max_propuestas_dia" value="30" min="1" max="1000"' in panel
    assert "máximo de 30 propuestas por persona y día" in panel
    try:
        r = admin.post("/admin/configuracion", data={"_csrf_token": CSRF, "max_propuestas_dia": "120"},
                       follow_redirects=True)
        html = r.get_data(as_text=True)
        assert "Configuración guardada." in html and 'name="max_propuestas_dia" value="120"' in html
        assert db.execute("SELECT value FROM settings WHERE key = 'max_propuestas_dia'").fetchone()[0] == "120"
    finally:
        db.execute("UPDATE settings SET value = '30' WHERE key = 'max_propuestas_dia'")
        db.commit()


@pytest.mark.parametrize("valor", ["0", "1001", "abc"])
def test_maximo_diario_invalido_no_se_guarda(admin, db, valor):
    r = admin.post("/admin/configuracion", data={"_csrf_token": CSRF, "max_propuestas_dia": valor},
                   follow_redirects=True)
    assert "debe ser un número entero entre 1 y 1000" in r.get_data(as_text=True)
    assert db.execute("SELECT value FROM settings WHERE key = 'max_propuestas_dia'").fetchone()[0] == "30"


def test_la_comision_no_cambia_el_maximo_diario(comision, db):
    comision.post("/admin/configuracion", data={"_csrf_token": CSRF, "max_propuestas_dia": "999"})
    assert db.execute("SELECT value FROM settings WHERE key = 'max_propuestas_dia'").fetchone()[0] == "30"


# --- RF-03 y RF-09 ---------------------------------------------------------------

def test_rf02_sin_autorizacion_de_datos_no_ingresa(app, base, db):
    c = nuevo_cliente(app)
    r = c.post("/validar", data={"_csrf_token": CSRF, "cedula": "111", "fecha_expedicion": "2015-06-15"},
               follow_redirects=True)
    assert "Debe autorizar el tratamiento de datos personales" in r.get_data(as_text=True)
    with c.session_transaction() as s:
        assert "member_sid" not in s
    assert c.get("/propuesta").status_code == 302


def test_rf03_documento_inexistente_y_fecha_errada_responden_igual(app, base):
    inexistente = ingresar(nuevo_cliente(app), "555555", "2015-06-15")
    fecha_errada = ingresar(nuevo_cliente(app), "111", "2001-01-01")
    assert inexistente.status_code == fecha_errada.status_code == 200

    def quitar_csrf(html):
        return "\n".join(lin for lin in html.splitlines() if "_csrf_token" not in lin and "nonce" not in lin)

    assert quitar_csrf(inexistente.get_data(as_text=True)) == quitar_csrf(fecha_errada.get_data(as_text=True))


def test_rf09_cada_asociado_ve_solo_sus_confirmaciones(app, base, referencia):
    ana = nuevo_cliente(app)
    ingresar(ana, "111", "2015-06-15")
    propia = enviar(ana, referencia).get_json()["proposal_id"]
    luis = nuevo_cliente(app)
    ingresar(luis, "222", "2010-01-01")
    assert ana.get(f"/gracias/{propia}").status_code == 200
    r = luis.get(f"/gracias/{propia}")
    assert r.status_code == 302 and r.headers["Location"].endswith("/propuesta")
    assert nuevo_cliente(app).get(f"/gracias/{propia}").status_code == 302  # sin sesión


# --- Rendimiento: paginación y caché de la estructura (REN-01, REN-03) ----------------

def test_el_listado_de_propuestas_se_pagina_y_conserva_los_filtros(app, admin, db, monkeypatch):
    monkeypatch.setattr(panel_propuestas, "PROPUESTAS_POR_PAGINA", 5)
    db.executemany(
        "INSERT INTO proposals (cedula, nombre, articulo, tipo_cambio, propuesta, consentimiento_at, created_at) "
        "VALUES ('555', 'Paginación', '5', 'Adición', 'Propuesta de paginación', ?, ?)",
        [("2026-12-01T10:00:00-05:00", "2026-12-01T10:00:00-05:00")] * 6,
    )
    db.commit()
    total = db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]
    html = admin.get("/admin/propuestas").get_data(as_text=True)
    assert f"Mostrando 1–5 de {total}" in html and "pagina=2" in html
    assert html.count("/admin/propuestas/") >= 5
    ultima = (total + 4) // 5
    html = admin.get(f"/admin/propuestas?pagina={ultima + 7}").get_data(as_text=True)  # fuera de rango → última
    assert f"Página {ultima} de {ultima}" in html and "Siguiente" not in html
    html = admin.get("/admin/propuestas?estado=pendiente&q=Propuesta").get_data(as_text=True)
    if "pagina=2" in html:
        assert "estado=pendiente" in html.split('rel="next"')[1].split(">")[0]


def test_la_estructura_se_lee_una_vez_por_cambio_del_archivo(app, estatuto_temporal):
    with app.app.app_context():
        primera = app.load_structure()
        assert app.load_structure() is primera
        app.STATUTE_STRUCTURE.write_text('{"pages": [], "items": [], "article_count": 7}', encoding="utf-8")
        assert app.load_structure()["article_count"] == 7
