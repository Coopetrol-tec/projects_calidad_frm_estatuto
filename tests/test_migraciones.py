"""Migraciones versionadas del esquema (migraciones.py) sobre bases SQLite propias de cada prueba."""
import logging
import sqlite3
from datetime import datetime

import pytest

import bd
import migraciones

ULTIMA = migraciones.MIGRACIONES[-1][0]


@pytest.fixture
def conectar(tmp_path):
    ruta = tmp_path / "migraciones.db"

    def nueva():
        conn = sqlite3.connect(ruta)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    return nueva


def _propuesta(conn, tipo="Modificación", estado="pendiente", fecha="2026-11-01T09:15:00"):
    cur = conn.execute(
        "INSERT INTO proposals (cedula, nombre, articulo, tipo_cambio, propuesta, consentimiento_at, created_at, estado) "
        "VALUES ('123', 'Persona', '5', ?, 'Texto', ?, ?, ?)",
        (tipo, fecha, fecha, estado),
    )
    return cur.lastrowid


def _usuario(conn, correo="u@pruebas.coop"):
    return conn.execute(
        "INSERT INTO admin_users (nombre, correo, rol, activo, created_at) VALUES ('U', ?, 'admin', 1, '2026-11-01T08:00:00')",
        (correo,),
    ).lastrowid


def test_base_nueva_queda_en_la_ultima_version_y_es_idempotente(conectar):
    assert migraciones.aplicar(conectar, postgres=False) == list(range(1, ULTIMA + 1))
    assert migraciones.aplicar(conectar, postgres=False) == []
    conn = conectar()
    assert migraciones.version_actual(conn, postgres=False) == ULTIMA
    nombres = {f[0] for f in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"idx_proposals_cedula_fecha", "idx_proposals_estado", "idx_proposals_articulo"} <= nombres
    # La regla inicial se crea una sola vez.
    assert conn.execute("SELECT COUNT(*) FROM statute_restrictions").fetchone()[0] == 1


@pytest.mark.parametrize("sql", [
    "INSERT INTO proposals (cedula, nombre, tipo_cambio, propuesta, consentimiento_at, created_at, estado) "
    "VALUES ('1', 'P', 'Modificación', 'x', 'f', 'f', 'archivada')",
    "INSERT INTO proposals (cedula, nombre, tipo_cambio, propuesta, consentimiento_at, created_at) "
    "VALUES ('1', 'P', 'Cambio', 'x', 'f', 'f')",
    "INSERT INTO admin_users (nombre, correo, rol, created_at) VALUES ('U', 'x@p.coop', 'superusuario', 'f')",
    "INSERT INTO admin_users (nombre, correo, rol, activo, created_at) VALUES ('U', 'y@p.coop', 'admin', 2, 'f')",
    "INSERT INTO notifications (cedula, proposal_ids, estado, created_at) VALUES ('1', '1', 'perdida', 'f')",
    "INSERT INTO proposal_decisions (proposal_id, estado, observacion, usuario_nombre, created_at) "
    "VALUES (999999, 'aceptada', 'x', 'U', 'f')",
    "INSERT INTO proposal_unions (proposal_id, destino_id) VALUES (999998, 999999)",
    "INSERT INTO admin_password_tokens (user_id, token_hash, motivo, expires_at, created_at) "
    "VALUES (999999, 'h', 'm', 'f', 'f')",
])
def test_la_base_rechaza_datos_fuera_de_dominio_o_sin_referencia(conectar, sql):
    migraciones.aplicar(conectar, postgres=False)
    with conectar() as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql)


def test_borrar_una_propuesta_borra_sus_decisiones_y_uniones(conectar):
    migraciones.aplicar(conectar, postgres=False)
    with conectar() as conn:
        a, b = _propuesta(conn), _propuesta(conn)
        conn.execute(
            "INSERT INTO proposal_decisions (proposal_id, estado, observacion, usuario_nombre, created_at) "
            "VALUES (?, 'unificada', 'x', 'U', 'f')", (a,),
        )
        conn.execute("INSERT INTO proposal_unions (proposal_id, destino_id) VALUES (?, ?)", (a, b))
        conn.execute("DELETE FROM proposals WHERE id = ?", (a,))
        assert conn.execute("SELECT COUNT(*) FROM proposal_decisions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM proposal_unions").fetchone()[0] == 0


def test_un_usuario_con_historial_no_se_puede_borrar(conectar):
    migraciones.aplicar(conectar, postgres=False)
    with conectar() as conn:
        uid = _usuario(conn)
        conn.execute(
            "INSERT INTO admin_audit (created_at, usuario_id, accion) VALUES ('2026-12-24T08:00:00-05:00', ?, 'ingreso')",
            (uid,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM admin_users WHERE id = ?", (uid,))


def test_base_1_4_0_con_datos_antiguos_se_actualiza_sin_perder_filas(conectar, caplog):
    migraciones.aplicar(conectar, postgres=False, hasta=1)
    with conectar() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")  # la 1.4.0 no aplicaba claves foráneas en SQLite
        buena = _propuesta(conn)
        _propuesta(conn, tipo="Modificacion")  # sin tilde: fuera de dominio
        uid = _usuario(conn)
        conn.execute(
            "INSERT INTO admin_password_tokens (user_id, token_hash, motivo, expires_at, created_at) "
            "VALUES (?, 'h1', 'm', '2026-11-01T10:00:00', '2026-11-01T09:00:00'), "
            "(999999, 'h2', 'm', '2026-11-01T10:00:00', '2026-11-01T09:00:00')",
            (uid,),
        )
        conn.execute(  # decisión de una propuesta que ya no existe
            "INSERT INTO proposal_decisions (proposal_id, estado, observacion, usuario_nombre, created_at) "
            "VALUES (999999, 'aceptada', 'x', 'U', '2026-11-02T10:00:00')"
        )
        conn.execute(
            "INSERT INTO admin_audit (created_at, usuario_id, accion) VALUES ('2026-11-02T10:00:00', ?, 'ingreso')", (uid,)
        )

    with caplog.at_level(logging.WARNING, logger="estatutos.auditoria"):
        assert migraciones.aplicar(conectar, postgres=False) == list(range(2, ULTIMA + 1))
    avisos = " ".join(r.getMessage() for r in caplog.records)
    assert "ck_proposals_tipo_cambio" in avisos and "fk_decisions_propuesta" in avisos

    conn = conectar()
    assert conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM proposal_decisions").fetchone()[0] == 1
    # El enlace de un usuario inexistente se borra; el otro queda con su clave foránea.
    assert [f[0] for f in conn.execute("SELECT token_hash FROM admin_password_tokens")] == ["h1"]
    # Fechas sin zona → con el desplazamiento local; admin_audit no se toca (solo inserción).
    zona = migraciones.desplazamiento_local()
    fila = conn.execute("SELECT created_at, consentimiento_at FROM proposals WHERE id = ?", (buena,)).fetchone()
    assert fila[0] == fila[1] == "2026-11-01T09:15:00" + zona
    assert datetime.fromisoformat(fila[0]).tzinfo is not None
    expira = conn.execute("SELECT expires_at FROM admin_password_tokens").fetchone()[0]
    assert expira == "2026-11-01T10:00:00" + zona
    assert conn.execute("SELECT created_at FROM admin_audit").fetchone()[0] == "2026-11-02T10:00:00"
    # Las restricciones que los datos cumplen sí quedaron; las omitidas no.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE proposals SET estado = 'archivada' WHERE id = ?", (buena,))
    conn.execute("UPDATE proposals SET tipo_cambio = 'Otro' WHERE id = ?", (buena,))
    # Los disparadores de solo inserción sobrevivieron a la reconstrucción de admin_audit.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM admin_audit")


def test_si_una_migracion_falla_la_base_queda_como_estaba(conectar, monkeypatch):
    migraciones.aplicar(conectar, postgres=False, hasta=1)

    def rota(ctx):
        ctx.ejecutar("CREATE INDEX idx_que_no_debe_quedar ON proposals (nombre)")
        raise RuntimeError("falla simulada")

    monkeypatch.setattr(migraciones, "MIGRACIONES", migraciones.MIGRACIONES[:1] + ((2, "rota", rota),))
    with pytest.raises(RuntimeError, match="falla simulada"):
        migraciones.aplicar(conectar, postgres=False)
    conn = conectar()
    assert migraciones.version_actual(conn, postgres=False) == 1
    nombres = {f[0] for f in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_que_no_debe_quedar" not in nombres


def test_la_base_de_la_aplicacion_esta_en_la_ultima_version(app, db):
    assert migraciones.version_actual(db, postgres=False) == ULTIMA
    conn = bd.conectar()
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()
