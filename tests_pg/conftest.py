"""Pruebas contra PostgreSQL (el motor de QA y producción).

Se ejecutan aparte de tests/ porque app.py lee la configuración al importarse:
    PRUEBAS_POSTGRES_URL=postgresql://usuario@127.0.0.1:5432/base python -m pytest tests_pg
Sin PRUEBAS_POSTGRES_URL no se recogen. La base debe ser desechable: las pruebas crean y borran datos.
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

URL = (os.getenv("PRUEBAS_POSTGRES_URL") or "").strip()
CSRF = "c" * 48

if not URL:
    collect_ignore_glob = ["test_*.py"]
else:
    ROOT = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(ROOT))
    os.environ.update({
        "DB_ENGINE": "postgres",
        "DATABASE_URL": URL,
        "SQLITE_PATH": str(Path(tempfile.mkdtemp(prefix="estatutos-pg-")) / "no-usada.db"),
        "SECRET_KEY": "p" * 48,
        "PUBLIC_URL": "https://estatutos.pruebas/estatutos",
        "ADMIN_INICIALES": "",
        "APP_ENV": "development",
        "EMAIL_HOST": "",
        "MAIL_HOST": "",
        "DEFAULT_FROM_EMAIL": "",
    })
    import app as appmod  # noqa: E402


@pytest.fixture
def app():
    appmod.app.config["TESTING"] = True
    return appmod


@pytest.fixture
def pg():
    import psycopg

    with psycopg.connect(URL, autocommit=True) as conn:
        yield conn


@pytest.fixture(autouse=True)
def limites_limpios(pg):
    pg.execute("DELETE FROM limites_intentos")


def cliente(app):
    c = app.app.test_client()
    with c.session_transaction() as s:
        s["_csrf_token"] = CSRF
    return c
