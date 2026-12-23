"""Rutas administrativas críticas (QA-01): restricciones, carga del Estatuto y configuración; y los
requisitos RF-03 (respuesta única al validar) y RF-09 (cada asociado ve solo sus confirmaciones)."""
import io
import shutil

import pytest

from conftest import CSRF, nuevo_cliente
from test_app import CAMPOS_REFERENCIA, base, enviar, ingresar, no_bloqueados, referencia  # noqa: F401 (fixtures)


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
    ({k: "" for k in CAMPOS_REFERENCIA}, "Seleccione en el Estatuto"),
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
    monkeypatch.setattr(app, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app, "STATUTE_PDF", pdf)
    monkeypatch.setattr(app, "STATUTE_STRUCTURE", tmp_path / "estatuto_structure.json")
    monkeypatch.setattr(app, "PAGE_IMAGES_DIR", tmp_path / "pages")
    return pdf


def subir_estatuto(admin, contenido, nombre="estatuto.pdf"):
    return admin.post("/admin/estatuto/cargar", data={
        "_csrf_token": CSRF, "estatuto": (io.BytesIO(contenido), nombre),
    }, content_type="multipart/form-data", follow_redirects=True)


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


def test_cargar_el_estatuto_lo_procesa(app, admin, db, estatuto_temporal):
    contenido = estatuto_temporal.read_bytes()
    estatuto_temporal.unlink()
    html = subir_estatuto(admin, contenido).get_data(as_text=True)
    assert "Estatuto actualizado correctamente: 100 artículos" in html
    assert estatuto_temporal.read_bytes() == contenido
    with app.app.app_context():
        assert app.load_structure()["article_count"] == 100
    assert any(app.PAGE_IMAGES_DIR.glob("page_*.png"))
    assert acciones(db, "estatuto_cargado")[-1] == ("articulos=100",)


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


# --- RF-03 y RF-09 ---------------------------------------------------------------

def test_rf03_documento_inexistente_y_fecha_errada_responden_igual(app, base):
    inexistente = ingresar(nuevo_cliente(app), "555555", "2015-06-15")
    fecha_errada = ingresar(nuevo_cliente(app), "111", "2001-01-01")
    assert inexistente.status_code == fecha_errada.status_code == 200
    quitar_csrf = lambda html: "\n".join(l for l in html.splitlines() if "_csrf_token" not in l and "nonce" not in l)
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
