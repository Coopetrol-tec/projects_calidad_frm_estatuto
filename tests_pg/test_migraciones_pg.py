"""Migraciones en PostgreSQL, en un esquema propio que se borra al terminar (la base de la
aplicación, en el esquema public, no se toca)."""
import logging
import threading
from datetime import datetime

import psycopg
import pytest

import migraciones
from conftest import URL

ESQUEMA = "prueba_migraciones"
ULTIMA = migraciones.MIGRACIONES[-1][0]


@pytest.fixture
def conectar(pg):
    pg.execute(f"DROP SCHEMA IF EXISTS {ESQUEMA} CASCADE")
    pg.execute(f"CREATE SCHEMA {ESQUEMA}")

    def nueva():
        return psycopg.connect(URL, options=f"-c search_path={ESQUEMA}")

    yield nueva
    pg.execute(f"DROP SCHEMA IF EXISTS {ESQUEMA} CASCADE")


def test_la_base_de_la_aplicacion_esta_en_la_ultima_version_con_sus_restricciones(app, pg):
    assert migraciones.version_actual(pg, postgres=True) == ULTIMA
    nombres = {f[0] for f in pg.execute(
        "SELECT conname FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = 'public'"
    ).fetchall()}
    esperadas = {n for _, n, _ in migraciones.RESTRICCIONES_DOMINIO} | {f[1] for f in migraciones.CLAVES_FORANEAS}
    assert esperadas <= nombres


def test_base_1_4_0_con_datos_antiguos_se_actualiza(conectar, caplog):
    migraciones.aplicar(conectar, postgres=True, hasta=1)
    with conectar() as conn:
        uid = conn.execute(
            "INSERT INTO admin_users (nombre, correo, rol, created_at) "
            "VALUES ('U', 'u@pruebas.coop', 'admin', '2026-11-01T08:00:00') RETURNING id"
        ).fetchone()[0]
        buena = conn.execute(
            "INSERT INTO proposals (cedula, nombre, tipo_cambio, propuesta, consentimiento_at, created_at) "
            "VALUES ('1', 'P', 'Adición', 'x', '2026-11-01T09:15:00', '2026-11-01T09:15:00') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO proposals (cedula, nombre, tipo_cambio, propuesta, consentimiento_at, created_at) "
            "VALUES ('1', 'P', 'Modificacion', 'x', '2026-11-01T09:16:00', '2026-11-01T09:16:00')"
        )
        conn.execute(
            "INSERT INTO admin_password_tokens (user_id, token_hash, motivo, expires_at, created_at) "
            "VALUES (%s, 'h1', 'm', '2026-11-01T10:00:00', '2026-11-01T09:00:00'), "
            "(999999, 'h2', 'm', '2026-11-01T10:00:00', '2026-11-01T09:00:00')",
            (uid,),
        )
        conn.execute(
            "INSERT INTO admin_audit (created_at, usuario_id, accion) VALUES ('2026-11-02T10:00:00', %s, 'ingreso')",
            (uid,),
        )

    with caplog.at_level(logging.WARNING, logger="estatutos.auditoria"):
        assert migraciones.aplicar(conectar, postgres=True) == list(range(2, ULTIMA + 1))
    assert "ck_proposals_tipo_cambio" in " ".join(r.getMessage() for r in caplog.records)

    with conectar() as conn:
        assert conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 2
        assert [f[0] for f in conn.execute("SELECT token_hash FROM admin_password_tokens")] == ["h1"]
        creada = conn.execute("SELECT created_at FROM proposals WHERE id = %s", (buena,)).fetchone()[0]
        assert creada == "2026-11-01T09:15:00" + migraciones.desplazamiento_local()
        assert datetime.fromisoformat(creada).tzinfo is not None
        assert conn.execute("SELECT created_at FROM admin_audit").fetchone()[0] == "2026-11-02T10:00:00"
    with conectar() as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE proposals SET estado = 'archivada' WHERE id = %s", (buena,))
    with conectar() as conn, pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("INSERT INTO proposal_unions (proposal_id, destino_id) VALUES (%s, 999999)", (buena,))
    with conectar() as conn, pytest.raises(psycopg.errors.RaiseException, match="solo inserción"):
        conn.execute("DELETE FROM admin_audit")


def test_dos_procesos_que_arrancan_a_la_vez_aplican_las_migraciones_una_sola_vez(conectar):
    resultados, errores = [], []

    def arrancar():
        try:
            resultados.append(migraciones.aplicar(conectar, postgres=True))
        except Exception as exc:  # noqa: BLE001 - se informa en la aserción
            errores.append(exc)

    hilos = [threading.Thread(target=arrancar) for _ in range(3)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=60)
    assert not errores
    assert sorted(resultados, key=len) == [[], [], list(range(1, ULTIMA + 1))]
    with conectar() as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == ULTIMA
        assert conn.execute("SELECT COUNT(*) FROM statute_restrictions").fetchone()[0] == 1
