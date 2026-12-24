"""Sesiones, token CSRF y pista de auditoría (sesiones/ y auditoria.py). Los flujos de ingreso y
los límites de intentos se prueban por sus rutas en test_app.py y test_panel.py."""
import logging

import pytest

import auditoria
import bd
from conftest import CSRF, nuevo_cliente
from sesiones.asociado import MIEMBRO_DURACION_MAXIMA, miembro_en_sesion
from sesiones.panel import admin_en_sesion, huella_sesion
from sesiones.tokens import hash_token
from test_app import base, ingresar  # noqa: F401 (fixtures)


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
