"""Pruebas de extremo a extremo: la aplicación corre en un hilo y Playwright la usa en un navegador
real, como una persona. En cada pantalla axe-core revisa la accesibilidad (WCAG 2.1 A y AA).

Se ejecutan aparte de tests/ porque app.py lee la configuración al importarse:
    python -m playwright install chromium        # una vez
    python -m pytest -q tests_e2e
En Windows se puede usar el Edge instalado, sin descargar navegadores:
    python -m pytest -q tests_e2e --browser-channel msedge
"""
import io
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PUERTO = _puerto_libre()
URL = f"http://127.0.0.1:{PUERTO}"
os.environ.update({
    "DB_ENGINE": "sqlite",
    "SQLITE_PATH": str(Path(tempfile.mkdtemp(prefix="estatutos-e2e-")) / "app.db"),
    "SECRET_KEY": "e" * 48,
    "PUBLIC_URL": URL,
    "ADMIN_INICIALES": "",
    "APP_ENV": "development",
    "EMAIL_HOST": "",
    "MAIL_HOST": "",
    "DEFAULT_FROM_EMAIL": "",
    "NOTIFICACIONES_REINTENTO_MIN": "0",
})

import app as appmod  # noqa: E402
import bd  # noqa: E402
import fechas  # noqa: E402
from sesiones.panel import ROL_ADMIN, ROL_COMISION, huella_sesion  # noqa: E402

CLAVE = "Frase-de-pruebas-e2e-7"
ASOCIADO = {"cedula": "71234567", "fecha": "2015-06-15", "nombre": "Asociada de Prueba"}
ADMIN = "admin-e2e@pruebas.coop"
COMISION = "comision-e2e@pruebas.coop"


def _usuario(correo: str, rol: str, nombre: str) -> None:
    from werkzeug.security import generate_password_hash

    conn = bd.conectar()
    try:
        bd.ejecutar_en(
            conn,
            "INSERT INTO admin_users (nombre, correo, rol, activo, password_hash, created_at) "
            "VALUES (?, ?, ?, 1, ?, ?)",
            (nombre, correo, rol, generate_password_hash(CLAVE), fechas.ahora()),
        )
        conn.commit()
    finally:
        conn.close()


def _cargar_asociados() -> None:
    """Carga la base con el mismo formulario del panel, desde un cliente de pruebas de Flask."""
    cliente = appmod.app.test_client()
    conn = bd.conectar()
    try:
        uid, huella = bd.ejecutar_en(
            conn, "SELECT id, password_hash FROM admin_users WHERE correo = ?", (ADMIN,)
        ).fetchone()
    finally:
        conn.close()
    with cliente.session_transaction() as s:
        s["_csrf_token"] = "x" * 48
        s["admin_uid"] = uid
        s["admin_auth"] = huella_sesion(huella)
    csv = f"cedula;nombre;fecha_expedicion\n{ASOCIADO['cedula']};{ASOCIADO['nombre']};15/06/2015\n"
    r = cliente.post("/admin/asociados/cargar", data={
        "_csrf_token": "x" * 48, "modo": "reemplazar",
        "base_asociados": (io.BytesIO(csv.encode("utf-8")), "base.csv"),
    }, content_type="multipart/form-data")
    assert r.status_code == 302, r.get_data(as_text=True)


@pytest.fixture(scope="session")
def base_url():
    """La aplicación servida en un puerto libre, con un Administrador, una persona de la Comisión y
    un asociado. pytest-playwright usa este valor para resolver page.goto("/...")."""
    from werkzeug.serving import make_server

    _usuario(ADMIN, ROL_ADMIN, "Administración E2E")
    _usuario(COMISION, ROL_COMISION, "Comisión E2E")
    _cargar_asociados()
    servidor = make_server("127.0.0.1", PUERTO, appmod.app, threaded=True)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    yield URL
    servidor.shutdown()


@pytest.fixture
def browser_context_args(browser_context_args):
    return {**browser_context_args, "locale": "es-CO", "accept_downloads": True}
