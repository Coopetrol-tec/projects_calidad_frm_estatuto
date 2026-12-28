"""Sesiones, token CSRF y pista de auditoría (sesiones/ y auditoria.py). Los flujos de ingreso y
los límites de intentos se prueban por sus rutas en test_app.py y test_panel.py."""
import logging
import time

import pytest

import auditoria
import bd
from conftest import CSRF, nuevo_cliente
from sesiones.asociado import (
    MENSAJE_CIERRE_INACTIVIDAD,
    MENSAJE_SESION_VENCIDA,
    MIEMBRO_DURACION_MAXIMA,
    MIEMBRO_INACTIVIDAD,
    miembro_en_sesion,
)
from sesiones.panel import admin_en_sesion, huella_sesion
from sesiones.tokens import hash_token
from test_app import base, ingresar, referencia  # noqa: F401 (fixtures)


def test_el_token_csrf_con_caracteres_no_ascii_se_rechaza(app):
    c = nuevo_cliente(app)
    r = c.post("/validar", data={"_csrf_token": "ñ" * 48, "cedula": "111"})
    assert r.status_code == 400 and "token de seguridad" in r.get_data(as_text=True)
    assert nuevo_cliente(app).post("/validar", data={"cedula": "111"}).status_code == 400


def test_huellas():
    assert hash_token("abc") == hash_token("abc") != hash_token("abd")
    assert len(hash_token("abc")) == 64
    assert huella_sesion("hash-1") != huella_sesion("hash-2") and len(huella_sesion("hash-1")) == 32


def test_una_ruta_protegida_sin_guardia_falla_de_forma_explicita(app):
    with app.app.test_request_context():
        with pytest.raises(RuntimeError, match="sin admin_guard"):
            admin_en_sesion()
        with pytest.raises(RuntimeError, match="sin exigir_miembro"):
            miembro_en_sesion()


def test_la_sesion_del_asociado_vence_por_duracion_maxima(app, base, db):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    assert c.get("/propuesta").status_code == 200
    db.execute("UPDATE member_sessions SET creada = creada - ?", (MIEMBRO_DURACION_MAXIMA + 5,))
    db.commit()
    r = c.get("/propuesta")
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    with c.session_transaction() as s:
        assert "member_sid" not in s


def test_si_falla_la_pista_de_auditoria_la_accion_sigue(app, monkeypatch, caplog):
    def falla(*args, **kwargs):
        raise RuntimeError("base caída")

    with app.app.test_request_context(), caplog.at_level(logging.ERROR, logger="estatutos.auditoria"):
        monkeypatch.setattr(bd, "execute", falla)
        auditoria.registrar_accion("prueba", "detalle", usuario_id=1, ip="192.0.2.1")
    assert "No fue posible registrar la acción prueba" in caplog.text


def test_la_ip_sin_dato_del_servidor_queda_como_desconocida(app):
    with app.app.test_request_context(environ_base={"REMOTE_ADDR": ""}):
        assert auditoria.client_ip() == "desconocida"
    with app.app.test_request_context(environ_base={"REMOTE_ADDR": "192.0.2.7"}):
        assert auditoria.client_ip() == "192.0.2.7"



# --- Inactividad: la sesión sigue mientras se usa la página y se cierra tras 30 minutos sin uso ---

FETCH = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}


def _sid_hash(c):
    with c.session_transaction() as s:
        return hash_token(s["member_sid"])


def _ultimo_uso(db, c):
    return db.execute("SELECT ultimo_uso FROM member_sessions WHERE sid_hash = ?", (_sid_hash(c),)).fetchone()[0]


def _sin_uso(db, c, segundos):
    db.execute("UPDATE member_sessions SET ultimo_uso = ? WHERE sid_hash = ?", (time.time() - segundos, _sid_hash(c)))
    db.commit()


def test_la_actividad_en_la_pagina_mantiene_la_sesion(app, base, db):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    _sin_uso(db, c, MIEMBRO_INACTIVIDAD - 30)  # a punto de vencer
    r = c.post("/sesion/activa", data={"_csrf_token": CSRF}, headers=FETCH)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert _ultimo_uso(db, c) > time.time() - 5
    assert "Set-Cookie" in r.headers  # la cookie también se renueva
    # Aunque el último aviso sea reciente, cuenta como actividad desde ahora.
    _sin_uso(db, c, 20)
    c.post("/sesion/activa", data={"_csrf_token": CSRF}, headers=FETCH)
    assert _ultimo_uso(db, c) > time.time() - 5
    assert c.get("/propuesta").status_code == 200


def test_sin_uso_por_30_minutos_la_sesion_vence(app, base, db):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    _sin_uso(db, c, MIEMBRO_INACTIVIDAD + 5)
    r = c.post("/sesion/activa", data={"_csrf_token": CSRF}, headers=FETCH)
    assert r.status_code == 401
    assert r.get_json() == {"ok": False, "sesion_vencida": True, "errors": [MENSAJE_SESION_VENCIDA]}
    assert c.get("/propuesta").status_code == 302


def test_enviar_la_propuesta_con_la_sesion_vencida_lo_explica(app, base, db):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    _sin_uso(db, c, MIEMBRO_INACTIVIDAD + 5)
    r = c.post("/propuesta", data={"_csrf_token": CSRF, "propuesta": "Texto largo"}, headers=FETCH)
    assert r.status_code == 401 and r.get_json()["sesion_vencida"] is True
    assert r.get_json()["errors"] == [MENSAJE_SESION_VENCIDA]
    with c.session_transaction() as s:
        assert "_flashes" not in s  # ningún aviso pendiente para la página siguiente


def test_token_invalido_en_un_envio_del_formulario(app, base, caplog):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    with caplog.at_level(logging.WARNING, logger="estatutos.auditoria"):
        # Con fetch (la cookie de sesión venció y con ella el token): JSON que el formulario muestra.
        r = c.post("/propuesta", data={"_csrf_token": "otro" * 12}, headers=FETCH)
        assert r.status_code == 400 and r.get_json()["errors"] == [MENSAJE_SESION_VENCIDA]
        # Sin fetch, la respuesta de siempre.
        r = c.post("/propuesta", data={"_csrf_token": "otro" * 12})
        assert r.status_code == 400 and "token de seguridad no válido" in r.get_data(as_text=True)
    assert "Token de seguridad no válido ruta=proposal" in caplog.text


@pytest.mark.parametrize("token_valido", [True, False])
def test_el_cierre_por_inactividad_deja_un_aviso_que_no_se_oculta(app, base, token_valido):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    # Con el token vencido (la sesión ya no existía en el servidor) el aviso es el mismo.
    r = c.post("/salir", data={"_csrf_token": CSRF if token_valido else "x" * 48, "motivo": "inactividad"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    with c.session_transaction() as s:
        assert s["_flashes"] == [("sesion", MENSAJE_CIERRE_INACTIVIDAD)]
        assert "member_sid" not in s
    html = c.get("/").get_data(as_text=True)
    assert "flash--sesion" in html and "Su sesión se cerró porque la aplicación estuvo 30 minutos sin uso" in html
    assert c.get("/propuesta").status_code == 302
    # Salir con el botón sigue igual.
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    c.post("/salir", data={"_csrf_token": CSRF})
    with c.session_transaction() as s:
        assert s["_flashes"] == [("success", "Sesión finalizada.")]


def test_las_paginas_del_asociado_cargan_el_control_de_inactividad(app, base, referencia):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    # Sin JavaScript, el formulario lleva a /gracias/<id>, que también tiene el botón «Salir».
    r = c.post("/propuesta", data={
        "_csrf_token": CSRF, "capitulo": referencia.get("capitulo") or "", "articulo": referencia.get("articulo") or "",
        "paragrafo": referencia.get("paragrafo") or "", "numeral": referencia.get("numeral") or "",
        "literal": referencia.get("literal") or "", "pagina": str(referencia.get("page") or ""),
        "referencia_texto": "texto", "tipo_cambio": "Modificación", "propuesta": "Propuesta sin JavaScript",
        "justificacion": "Justificación", "modalidad_propuesta": "Propuesta individual",
    })
    assert r.status_code == 302 and "/gracias/" in r.headers["Location"]
    for html in (c.get("/propuesta").get_data(as_text=True), c.get(r.headers["Location"]).get_data(as_text=True)):
        assert "data-sesion-asociado" in html and 'data-actividad="/sesion/activa"' in html
        assert f'data-inactividad="{MIEMBRO_INACTIVIDAD}"' in html and "js/sesion.js" in html
