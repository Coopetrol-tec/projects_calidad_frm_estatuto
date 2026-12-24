"""Consultas propias de PostgreSQL: límites de intentos, sesiones de asociados, cuota diaria,
enlaces de contraseña y pista de auditoría de solo inserción."""
from datetime import date

import psycopg
import pytest
from werkzeug.security import generate_password_hash

from acceso.enlaces import emitir_token_clave
from conftest import CSRF, cliente
from propuestas import servicio as servicio_propuestas
from propuestas.referencias import CAMPOS_REFERENCIA, regla_que_bloquea
from sesiones.limites import AttemptLimiter, member_cedula_limiter

CEDULA = "7700770077"


@pytest.fixture
def asociado(pg):
    pg.execute(
        "INSERT INTO associates (cedula, nombre, fecha_expedicion, correo, created_at) "
        "VALUES (%s, 'Asociado PG', %s, NULL, '2026-01-01T00:00:00') "
        "ON CONFLICT (cedula) DO UPDATE SET fecha_expedicion = EXCLUDED.fecha_expedicion",
        (CEDULA, date(2015, 6, 15)),
    )
    yield CEDULA
    pg.execute("DELETE FROM proposals WHERE cedula = %s", (CEDULA,))
    pg.execute("DELETE FROM associates WHERE cedula = %s", (CEDULA,))


@pytest.fixture
def usuario(pg):
    correo = "pg-admin@pruebas.coop"
    pg.execute(
        "INSERT INTO admin_users (nombre, correo, rol, activo, password_hash, created_at) "
        "VALUES ('Admin PG', %s, 'admin', 1, %s, '2026-01-01T00:00:00') "
        "ON CONFLICT (correo) DO UPDATE SET activo = 1, password_hash = EXCLUDED.password_hash",
        (correo, generate_password_hash("Clave-pg-12345")),
    )
    return pg.execute("SELECT id, correo FROM admin_users WHERE correo = %s", (correo,)).fetchone()


def validar(c, cedula, fecha):
    r = c.post("/validar", data={"_csrf_token": CSRF, "cedula": cedula, "fecha_expedicion": fecha, "consent": "on"})
    with c.session_transaction() as s:
        s["_csrf_token"] = CSRF
    return r


def proponer(app, c):
    with app.app.app_context():
        reglas = app.get_statute_restrictions()
        item = next(i for i in app.load_structure()["items"] if i.get("articulo") and not regla_que_bloquea(reglas, i))
    return c.post("/propuesta", data={
        "_csrf_token": CSRF, "tipo_cambio": "Modificación", "propuesta": "Propuesta en PostgreSQL",
        "justificacion": "Prueba", "modalidad_propuesta": "Propuesta individual",
        "pagina": str(item.get("page") or ""), **{k: item.get(k) or "" for k in CAMPOS_REFERENCIA},
    }, headers={"X-Requested-With": "XMLHttpRequest"})


def test_esquema_creado(pg):
    tablas = {r[0] for r in pg.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'").fetchall()}
    assert {"limites_intentos", "member_sessions", "admin_audit"} <= tablas


def test_limite_con_espera_creciente(app, pg):
    with app.app.test_request_context():
        limite = AttemptLimiter("pg_prueba", 2, 60, max_block_seconds=100)
        assert limite.register_failure("x") == 0
        assert limite.register_failure("x") == 60
        assert 55 <= limite.remaining("x") <= 60
        pg.execute("UPDATE limites_intentos SET bloqueado_hasta = bloqueado_hasta - 1000, "
                   "ventana_inicio = ventana_inicio - 1000 WHERE ambito = 'pg_prueba'")
        assert not limite.is_blocked("x")
        limite.register_failure("x")
        assert limite.register_failure("x") == 100
        limite.reset("x")
        assert not limite.is_blocked("x")


def test_sesion_del_asociado_cuota_y_salida(app, pg, asociado, monkeypatch):
    c = cliente(app)
    assert validar(c, asociado, "2015-06-15").status_code == 302
    with c.session_transaction() as s:
        copia = dict(s)
    assert set(copia) <= {"member_sid", "_csrf_token", "_permanent", "_flashes"}

    monkeypatch.setattr(servicio_propuestas, "MAX_PROPUESTAS_DIA", 2)
    assert proponer(app, c).status_code == 200
    assert proponer(app, c).status_code == 200
    r = proponer(app, c)
    assert r.status_code == 422 and "máximo de 2 propuestas por día" in r.get_json()["errors"][0]
    ids = pg.execute("SELECT proposal_ids FROM member_sessions WHERE cedula = %s", (asociado,)).fetchone()[0]
    assert len(ids.split(",")) == 2

    c.post("/salir", data={"_csrf_token": CSRF})
    with c.session_transaction() as s:
        s.update(copia)
    assert c.get("/propuesta").status_code == 302


def test_cinco_fallos_bloquean_la_cedula(app, asociado):
    for _ in range(5):
        validar(cliente(app), asociado, "2000-01-01")
    r = validar(cliente(app), asociado, "2015-06-15")
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    with app.app.test_request_context():
        assert member_cedula_limiter.is_blocked(asociado)


def test_enlace_de_contraseña_y_auditoria(app, pg, usuario):
    with app.app.test_request_context():
        primero = emitir_token_clave(usuario[0], "recuperacion")
        segundo = emitir_token_clave(usuario[0], "recuperacion")
    c = cliente(app)
    assert c.post("/admin/clave", data={"_csrf_token": CSRF, "accion": "abrir", "token": primero}).status_code == 303
    r = c.post("/admin/clave", data={"_csrf_token": CSRF, "accion": "guardar",
                                     "password": "Nueva-clave-pg-1", "password2": "Nueva-clave-pg-1"})
    assert r.status_code == 302
    c = cliente(app)
    assert c.post("/admin/clave", data={"_csrf_token": CSRF, "accion": "abrir", "token": segundo}).status_code == 404

    fila = pg.execute("SELECT usuario_id, accion FROM admin_audit ORDER BY id DESC LIMIT 1").fetchone()
    assert fila == (usuario[0], "clave_definida_con_enlace")
    with pytest.raises(psycopg.errors.RaiseException, match="solo inserción"):
        pg.execute("UPDATE admin_audit SET accion = 'otra'")
    with pytest.raises(psycopg.errors.RaiseException, match="solo inserción"):
        pg.execute("DELETE FROM admin_audit")
    with pytest.raises(psycopg.errors.RaiseException, match="solo inserción"):
        pg.execute("TRUNCATE admin_audit")
