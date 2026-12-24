"""Acceso al panel (acceso/): contraseñas, ingreso, enlaces de un solo uso y usuarios iniciales.
Los flujos completos se prueban por sus rutas en test_panel.py."""
from werkzeug.security import generate_password_hash

import notificaciones
from acceso import repositorio
from acceso.claves import CLAVE_MAX, CLAVE_MIN, clave_coincide, validar_clave
from acceso.enlaces import (
    MAX_TOKEN,
    emitir_token_clave,
    enviar_enlace_clave,
    token_vigente,
    token_vigente_por_id,
    url_publica_valida,
)
from acceso.usuarios import usuario_que_ingresa
from conftest import CLAVE_PRUEBAS, usuario_panel


def test_la_clave_solo_coincide_con_su_hash():
    guardado = generate_password_hash(CLAVE_PRUEBAS)
    assert clave_coincide(guardado, CLAVE_PRUEBAS)
    assert not clave_coincide(guardado, CLAVE_PRUEBAS + "x")
    assert not clave_coincide(None, CLAVE_PRUEBAS)
    assert not clave_coincide("", "")
    assert not clave_coincide("hash-que-no-es-de-werkzeug", CLAVE_PRUEBAS)
    assert not clave_coincide("metodo-raro$sal$huella", CLAVE_PRUEBAS)
    larga = "a1" * CLAVE_MAX
    assert not clave_coincide(generate_password_hash(larga), larga)


def test_mensajes_de_la_clave():
    def falta(clave, confirmacion=None, correo="juan.perez@pruebas.coop"):
        return " ".join(validar_clave(clave, clave if confirmacion is None else confirmacion, correo))

    assert f"al menos {CLAVE_MIN}" in falta("Ab1")
    assert f"máximo {CLAVE_MAX}" in falta("Ab1" * CLAVE_MAX)
    assert "letras y números" in falta("solo-letras-sin-numeros")
    assert "no puede ser su correo" in falta("juan.perez@pruebas.coop")
    assert "no coinciden" in falta(CLAVE_PRUEBAS, CLAVE_PRUEBAS + "x")
    assert falta(CLAVE_PRUEBAS) == ""


def test_url_publica():
    assert url_publica_valida("https://ejemplo.coop/estatutos")
    assert url_publica_valida("http://127.0.0.1:8546")
    for mala in ("", "ejemplo.coop", "ftp://ejemplo.coop", "https://", "https://e.coop/?a=1", "https://e.coop/#x",
                 "http://[::1"):
        assert not url_publica_valida(mala), mala


def test_solo_ingresa_un_usuario_activo_con_su_clave(app):
    usuario_panel(app, "activo@pruebas.coop", rol="comision")
    usuario_panel(app, "inactivo@pruebas.coop", activo=False)
    usuario_panel(app, "sin-clave@pruebas.coop", clave=None)
    with app.app.app_context():
        usuario = usuario_que_ingresa("activo@pruebas.coop", CLAVE_PRUEBAS)
        assert usuario and usuario["correo"] == "activo@pruebas.coop" and usuario["rol"] == "comision"
        assert usuario_que_ingresa("activo@pruebas.coop", "otra-clave-123") is None
        assert usuario_que_ingresa("inactivo@pruebas.coop", CLAVE_PRUEBAS) is None
        assert usuario_que_ingresa("sin-clave@pruebas.coop", CLAVE_PRUEBAS) is None
        assert usuario_que_ingresa("nadie@pruebas.coop", CLAVE_PRUEBAS) is None
        assert usuario_que_ingresa("", CLAVE_PRUEBAS) is None


def test_un_usuario_con_rol_desconocido_no_ingresa(monkeypatch):
    # La base lo impide (CHECK ck_admin_users_rol); la verificación es una segunda barrera.
    fila = {"id": 1, "activo": 1, "rol": "otro", "password_hash": generate_password_hash(CLAVE_PRUEBAS)}
    monkeypatch.setattr(repositorio, "usuario_por_correo", lambda correo: fila)
    assert usuario_que_ingresa("rol-raro@pruebas.coop", CLAVE_PRUEBAS) is None
    fila["rol"] = "admin"
    assert usuario_que_ingresa("rol-raro@pruebas.coop", CLAVE_PRUEBAS) == fila


def test_el_enlace_sirve_una_sola_vez(app):
    uid = usuario_panel(app, "enlace@pruebas.coop")
    with app.app.app_context():
        assert token_vigente("") is None and token_vigente("x" * (MAX_TOKEN + 1)) is None
        assert token_vigente_por_id("1") is None
        info = token_vigente(emitir_token_clave(uid, "recuperacion"))
        assert info and token_vigente_por_id(info["token_id"]) == info
        nuevo = generate_password_hash("Otra-clave-segura-456")
        assert repositorio.definir_clave_con_enlace(info["token_id"], uid, nuevo, "2026-12-24T10:00:00")
        assert not repositorio.definir_clave_con_enlace(info["token_id"], uid, "otro", "2026-12-24T10:00:01")
        assert token_vigente_por_id(info["token_id"]) is None
        assert repositorio.usuario_por_id(uid)["password_hash"] == nuevo


def test_sin_correo_o_sin_public_url_no_se_emite_el_enlace(app, db, monkeypatch):
    uid = usuario_panel(app, "sin-envio@pruebas.coop")
    usuario = {"id": uid, "nombre": "Sin envío", "correo": "sin-envio@pruebas.coop"}
    with app.app.test_request_context():
        monkeypatch.setattr(notificaciones, "correo_configurado", lambda: False)
        assert "no está configurado" in enviar_enlace_clave(usuario, "activacion", "Asociados")
        monkeypatch.setattr(notificaciones, "correo_configurado", lambda: True)
        monkeypatch.setitem(app.app.config, "PUBLIC_URL", "")
        assert "falta PUBLIC_URL" in enviar_enlace_clave(usuario, "activacion", "Asociados")
    assert db.execute("SELECT COUNT(*) FROM admin_password_tokens WHERE user_id = ?", (uid,)).fetchone()[0] == 0
