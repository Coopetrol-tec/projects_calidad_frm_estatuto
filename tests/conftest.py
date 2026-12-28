"""Configuración de pruebas: base SQLite temporal y servidor SMTP en memoria.

Las variables se fijan ANTES de importar app.py, que lee la configuración al importarse.
"""
import os
import socket
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_TMP = Path(tempfile.mkdtemp(prefix="estatutos-pruebas-"))
SMTP_PORT = _puerto_libre()
SMTP_PORT_USUARIOS = _puerto_libre()
os.environ.update({
    "DB_ENGINE": "sqlite",
    "SQLITE_PATH": str(_TMP / "app.db"),
    "SECRET_KEY": "k" * 48,
    "PUBLIC_URL": "https://estatutos.pruebas/estatutos",
    "ADMIN_INICIALES": "Admin Pruebas <admin@pruebas.coop>; correo-invalido; Otra Admin <otra@pruebas.coop>",
    "APP_ENV": "development",
    "EMAIL_HOST": "127.0.0.1",
    "EMAIL_PORT": str(SMTP_PORT),
    "EMAIL_USE_TLS": "false",
    "EMAIL_USE_SSL": "false",
    "EMAIL_HOST_USER": "",
    "EMAIL_HOST_PASSWORD": "",
    "DEFAULT_FROM_EMAIL": "COOPETROL <no-responder@coopetrol.coop>",
    # Sin sección MAIL_*: los enlaces de acceso usan EMAIL_* (ver la fixture seccion_usuarios).
    "MAIL_HOST": "",
    "NOTIFICACIONES_REINTENTO_MIN": "0",
})

import app as appmod  # noqa: E402
import notificaciones  # noqa: E402
from propuestas import servicio as servicio_propuestas  # noqa: E402
from sesiones.panel import huella_sesion  # noqa: E402

CSRF = "t" * 48


class _Buzon:
    def __init__(self):
        self.mensajes = []

    async def handle_DATA(self, server, session, envelope):
        self.mensajes.append(envelope)
        return "250 OK"


def _servidor_smtp(puerto):
    from aiosmtpd.controller import Controller

    handler = _Buzon()
    ctrl = Controller(handler, hostname="127.0.0.1", port=puerto)
    ctrl.start()
    return handler, ctrl


@pytest.fixture(scope="session")
def buzon():
    handler, ctrl = _servidor_smtp(SMTP_PORT)
    yield handler
    ctrl.stop()


@pytest.fixture(scope="session")
def buzon_usuarios():
    """Segundo servidor SMTP: el de la sección MAIL_* (cuentas del panel)."""
    handler, ctrl = _servidor_smtp(SMTP_PORT_USUARIOS)
    yield handler
    ctrl.stop()


@pytest.fixture
def seccion_usuarios(monkeypatch, buzon_usuarios):
    """Activa la sección MAIL_* apuntando a buzon_usuarios."""
    for nombre, valor in {
        "MAIL_MAILER": "smtp", "MAIL_HOST": "127.0.0.1", "MAIL_PORT": str(SMTP_PORT_USUARIOS),
        "MAIL_USERNAME": "", "MAIL_PASSWORD": "", "MAIL_ENCRYPTION": "",
        "MAIL_FROM_ADDRESS": "cuentas@pruebas.coop", "MAIL_FROM_NAME": "COOPETROL Estatutos",
    }.items():
        monkeypatch.setenv(nombre, valor)
    return buzon_usuarios


@pytest.fixture(autouse=True)
def reintentos_rapidos(monkeypatch):
    monkeypatch.setattr(notificaciones, "REINTENTOS", (0, 0.1, 0.1))


@pytest.fixture
def app():
    appmod.app.config["TESTING"] = True
    return appmod


def pytest_configure(config):
    config.addinivalue_line("markers", "cuota_diaria: la prueba aplica el máximo diario de propuestas real")


@pytest.fixture(autouse=True)
def sin_cuota_diaria(request, monkeypatch):
    """Las pruebas registran muchas propuestas con las mismas cédulas el mismo día; la cuota se
    prueba aparte, en las marcadas con @pytest.mark.cuota_diaria."""
    if request.node.get_closest_marker("cuota_diaria") is None:
        monkeypatch.setattr(servicio_propuestas, "cuota_diaria_alcanzada", lambda propuestas_hoy, maximo: False)


@pytest.fixture(autouse=True)
def limites_limpios():
    """Los límites de intentos viven en la base: cada prueba empieza sin bloqueos."""
    import sqlite3

    conn = sqlite3.connect(appmod.SQLITE_PATH)
    try:
        conn.execute("DELETE FROM limites_intentos")
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def db(app):
    import sqlite3

    conn = sqlite3.connect(app.SQLITE_PATH)
    yield conn
    conn.close()


CLAVE_PRUEBAS = "Clave-de-pruebas-123"


def usuario_panel(app, correo, rol="admin", nombre=None, clave=CLAVE_PRUEBAS, activo=True):
    """Crea (o deja como se indica) un usuario del panel y devuelve su id."""
    import sqlite3

    from werkzeug.security import generate_password_hash

    conn = sqlite3.connect(app.SQLITE_PATH)
    try:
        conn.execute(
            "INSERT INTO admin_users (nombre, correo, rol, activo, created_at) VALUES (?, ?, ?, 1, '2026-01-01T00:00:00') "
            "ON CONFLICT (correo) DO NOTHING",
            (nombre or correo.split("@")[0], correo, rol),
        )
        conn.execute(
            "UPDATE admin_users SET rol = ?, activo = ?, password_hash = ? WHERE correo = ?",
            (rol, 1 if activo else 0, generate_password_hash(clave) if clave else None, correo),
        )
        conn.commit()
        return conn.execute("SELECT id FROM admin_users WHERE correo = ?", (correo,)).fetchone()[0]
    finally:
        conn.close()


def iniciar_sesion_panel(app, c, correo):
    import sqlite3

    conn = sqlite3.connect(app.SQLITE_PATH)
    try:
        uid, password_hash = conn.execute(
            "SELECT id, password_hash FROM admin_users WHERE correo = ?", (correo,)
        ).fetchone()
    finally:
        conn.close()
    with c.session_transaction() as s:
        s["admin_uid"] = uid
        s["admin_auth"] = huella_sesion(password_hash)
    return c


def nuevo_cliente(app, admin=False, rol="admin"):
    c = app.app.test_client()
    with c.session_transaction() as s:
        s["_csrf_token"] = CSRF
    if admin:
        correo = "panel-admin@pruebas.coop" if rol == "admin" else "panel-comision@pruebas.coop"
        usuario_panel(app, correo, rol=rol, nombre="Admin Panel" if rol == "admin" else "Comisión Panel")
        iniciar_sesion_panel(app, c, correo)
    return c


@pytest.fixture
def cliente(app):
    return nuevo_cliente(app)


@pytest.fixture
def admin(app):
    return nuevo_cliente(app, admin=True)


@pytest.fixture
def comision(app):
    return nuevo_cliente(app, admin=True, rol="comision")
