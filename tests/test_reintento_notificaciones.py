"""Reintento de confirmaciones pendientes o fallidas (ARQ-05)."""
from datetime import datetime, timedelta

import pytest

from conftest import nuevo_cliente
from test_app import base, ingresar, proponer, referencia  # noqa: F401 (fixtures)


@pytest.fixture
def propuesta(app, base, referencia):  # noqa: F811
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    return proponer(c, referencia)


def notificacion(db, ids, destino, estado="pendiente", intentos=0, hace=timedelta(hours=1), ultimo=None):
    creada = (datetime.now().astimezone() - hace).isoformat(timespec="seconds")
    cur = db.execute(
        "INSERT INTO notifications (cedula, destino, proposal_ids, estado, intentos, created_at, ultimo_intento_at) "
        "VALUES ('111', ?, ?, ?, ?, ?, ?)",
        (destino, ",".join(str(i) for i in ids), estado, intentos, creada, ultimo),
    )
    db.commit()
    return cur.lastrowid


def estado(db, nid):
    return db.execute("SELECT estado, intentos, error FROM notifications WHERE id = ?", (nid,)).fetchone()


def recibidos(buzon, destino):
    return [m for m in buzon.mensajes if destino in m.rcpt_tos]


def test_una_pendiente_abandonada_se_envia(app, db, buzon, propuesta):
    nid = notificacion(db, [propuesta], "pendiente-vieja@pruebas.coop")
    resumen = app.reintentar_notificaciones()
    assert resumen["enviadas"] >= 1
    assert estado(db, nid)[:2] == ("enviado", 1)
    mensaje = recibidos(buzon, "pendiente-vieja@pruebas.coop")
    assert len(mensaje) == 1 and f"#{propuesta}".encode() in mensaje[0].content


def test_una_pendiente_reciente_espera_al_envio_en_curso(app, db, buzon, propuesta):
    nid = notificacion(db, [propuesta], "pendiente-reciente@pruebas.coop", hace=timedelta(minutes=2))
    app.reintentar_notificaciones()
    assert estado(db, nid)[0] == "pendiente"
    assert not recibidos(buzon, "pendiente-reciente@pruebas.coop")


def test_una_fallida_se_reintenta_hasta_el_maximo(app, db, buzon, propuesta):
    reintentable = notificacion(db, [propuesta], "fallo-temporal@pruebas.coop", estado="error", intentos=3)
    agotada = notificacion(db, [propuesta], "fallo-agotado@pruebas.coop", estado="error",
                           intentos=app.NOTIFICACION_MAX_INTENTOS)
    app.reintentar_notificaciones()
    assert estado(db, reintentable)[:2] == ("enviado", 4)
    assert estado(db, agotada)[:2] == ("error", app.NOTIFICACION_MAX_INTENTOS)
    assert not recibidos(buzon, "fallo-agotado@pruebas.coop")


def test_una_reservada_por_otro_proceso_no_se_toma(app, db, buzon, propuesta):
    ahora = datetime.now().astimezone().isoformat(timespec="seconds")
    nid = notificacion(db, [propuesta], "en-curso@pruebas.coop", estado="enviando", ultimo=ahora)
    app.reintentar_notificaciones()
    assert estado(db, nid)[0] == "enviando"
    assert not recibidos(buzon, "en-curso@pruebas.coop")


def test_sin_propuestas_queda_en_error_con_el_motivo(app, db, buzon):
    nid = notificacion(db, [999999], "sin-propuestas@pruebas.coop")
    app.reintentar_notificaciones()
    fila = estado(db, nid)
    assert fila[:2] == ("error", 1) and "ya no existen" in fila[2]


def test_comando_de_consola(app, db, buzon, propuesta):
    nid = notificacion(db, [propuesta], "consola@pruebas.coop")
    resultado = app.app.test_cli_runner().invoke(args=["reintentar-notificaciones"])
    assert resultado.exit_code == 0 and "Enviadas:" in resultado.output
    assert estado(db, nid)[0] == "enviado"
