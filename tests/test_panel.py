"""Panel administrativo: ingreso por correo, perfiles, enlaces de acceso, usuarios y decisiones."""
import email
import io
import re
import time
from datetime import datetime
from email import policy

import pytest
from openpyxl import load_workbook

from acceso.claves import validar_clave
from acceso.enlaces import MENSAJE_RECUPERACION, emitir_token_clave
from acceso.usuarios import parse_admin_iniciales, seed_admin_users
from conftest import CLAVE_PRUEBAS, CSRF, iniciar_sesion_panel, nuevo_cliente, usuario_panel


def esperar(cond, segundos=10):
    fin = time.time() + segundos
    while time.time() < fin:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def ingresar_panel(app, correo, clave=CLAVE_PRUEBAS, c=None, **kw):
    c = c or nuevo_cliente(app)
    r = c.post("/admin", data={"_csrf_token": CSRF, "correo": correo, "password": clave}, **kw)
    with c.session_transaction() as s:  # el ingreso renueva la sesión y su token
        s["_csrf_token"] = CSRF
    return c, r


def crear_propuesta(db, articulo="48", nombre="Persona Prueba", cedula="999"):
    cur = db.execute(
        "INSERT INTO proposals (cedula, nombre, capitulo, articulo, tipo_cambio, propuesta, consentimiento_at, created_at) "
        "VALUES (?, ?, 'CAPÍTULO I', ?, 'Modificación', 'Texto propuesto', '2026-01-01T00:00:00', '2026-01-01T00:00:00')",
        (cedula, nombre, articulo),
    )
    db.commit()
    return cur.lastrowid


def decidir(c, pid, decision, observacion="Revisada en comisión", unifica_con="", **kw):
    return c.post(f"/admin/propuestas/{pid}/decision", data={
        "_csrf_token": CSRF, "decision": decision, "observacion": observacion, "unifica_con": unifica_con,
    }, **kw)


def ultimo_correo(buzon):
    return email.message_from_bytes(buzon.mensajes[-1].content, policy=policy.default)


def enlace_del_correo(msg):
    texto = msg.get_body(("plain",)).get_content()
    return re.search(r"https://\S+/admin/clave#t=\S+", texto).group(0)


def abrir_enlace(c, token):
    """Lo que hace abrir-enlace.js: envía el token del fragmento por POST."""
    return c.post("/admin/clave", data={"_csrf_token": CSRF, "accion": "abrir", "token": token})


def guardar_clave(c, clave, repetida=None):
    return c.post("/admin/clave", data={
        "_csrf_token": CSRF, "accion": "guardar", "password": clave, "password2": repetida or clave,
    })


# --- Administradores iniciales (ADMIN_INICIALES) -------------------------------

def test_parse_admin_iniciales(app):
    entradas = parse_admin_iniciales(
        "Diego Pérez <DPerez@Coop.coop>;  ; sin-correo ; ana@coop.coop\n Repetido <dperez@coop.coop>"
    )
    assert entradas == [("Diego Pérez", "dperez@coop.coop"), ("ana", "ana@coop.coop")]


def test_admin_iniciales_se_crean_sin_contraseña(app, db):
    filas = dict(db.execute(
        "SELECT correo, rol FROM admin_users WHERE correo IN ('admin@pruebas.coop', 'otra@pruebas.coop')"
    ).fetchall())
    assert filas == {"admin@pruebas.coop": "admin", "otra@pruebas.coop": "admin"}
    assert db.execute("SELECT password_hash FROM admin_users WHERE correo = 'otra@pruebas.coop'").fetchone()[0] is None


def test_sembrar_no_pisa_cambios_hechos_en_el_panel(app, db):
    usuario_panel(app, "sembrado@pruebas.coop", rol="comision", activo=False)
    with app.app.app_context():
        assert seed_admin_users([("Sembrado", "sembrado@pruebas.coop")]) == 0
    assert db.execute("SELECT rol, activo FROM admin_users WHERE correo = 'sembrado@pruebas.coop'").fetchone() == ("comision", 0)


# --- Ingreso ---------------------------------------------------------------------

def test_admin_ingresa_al_dashboard_y_comision_a_propuestas(app):
    usuario_panel(app, "a1@pruebas.coop", rol="admin")
    usuario_panel(app, "c1@pruebas.coop", rol="comision")
    _, r = ingresar_panel(app, "A1@Pruebas.coop")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/dashboard")
    _, r = ingresar_panel(app, "c1@pruebas.coop")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/propuestas")


@pytest.mark.parametrize("correo, clave", [
    ("a1@pruebas.coop", "otra-clave-999"),        # contraseña errada
    ("noexiste@pruebas.coop", CLAVE_PRUEBAS),     # correo sin cuenta
    ("otra@pruebas.coop", ""),                     # cuenta sin contraseña aún
])
def test_ingreso_fallido_da_un_mensaje_generico(app, correo, clave):
    usuario_panel(app, "a1@pruebas.coop")
    c, r = ingresar_panel(app, correo, clave)
    assert r.status_code == 200
    assert "Correo o contraseña incorrectos." in r.get_data(as_text=True)
    assert c.get("/admin/dashboard").status_code == 302


def test_usuario_inactivo_no_ingresa(app):
    usuario_panel(app, "inactivo@pruebas.coop", activo=False)
    _, r = ingresar_panel(app, "inactivo@pruebas.coop")
    assert "Correo o contraseña incorrectos." in r.get_data(as_text=True)


def test_bloqueo_por_correo_tras_cinco_fallos(app):
    usuario_panel(app, "bloqueo@pruebas.coop")
    for _ in range(5):
        ingresar_panel(app, "bloqueo@pruebas.coop", "mala-clave-123")
    _, r = ingresar_panel(app, "bloqueo@pruebas.coop")  # aun con la clave correcta
    assert r.status_code == 429


def test_desactivar_cierra_la_sesion_abierta(app, db):
    uid = usuario_panel(app, "sesion@pruebas.coop")
    c, _ = ingresar_panel(app, "sesion@pruebas.coop")
    assert c.get("/admin/dashboard").status_code == 200
    db.execute("UPDATE admin_users SET activo = 0 WHERE id = ?", (uid,))
    db.commit()
    r = c.get("/admin/dashboard")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin")


def test_cambiar_contraseña_invalida_sesiones_anteriores(app):
    usuario_panel(app, "huella@pruebas.coop")
    c, _ = ingresar_panel(app, "huella@pruebas.coop")
    usuario_panel(app, "huella@pruebas.coop", clave="Otra-clave-456")
    assert c.get("/admin/dashboard").status_code == 302


def test_la_contraseña_compartida_ya_no_existe(app):
    assert "ADMIN_PASSWORD_HASH" not in app.app.config and "ADMIN_PASSWORD" not in app.app.config
    html = app.app.test_client().get("/admin").get_data(as_text=True)
    assert 'name="correo"' in html and "Primer ingreso u olvidó su contraseña" in html


# --- Perfil Comisión -------------------------------------------------------------

@pytest.mark.parametrize("ruta", ["/admin/dashboard", "/admin/exportar.xlsx", "/admin/usuarios"])
def test_comision_solo_entra_a_propuestas(comision, ruta):
    r = comision.get(ruta)
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/propuestas")


def test_comision_no_modifica_configuracion(app, comision, db):
    r = comision.post("/admin/configuracion", data={"_csrf_token": CSRF, "statute_title": "Hackeado"})
    assert r.status_code == 302
    assert db.execute("SELECT value FROM settings WHERE key = 'statute_title'").fetchone()[0] != "Hackeado"


def test_comision_consulta_y_decide(app, comision, db):
    pid = crear_propuesta(db)
    assert comision.get("/admin/propuestas").status_code == 200
    html = comision.get(f"/admin/propuestas/{pid}").get_data(as_text=True)
    assert "Acepta" in html and "Rechaza" in html and "Unifica" in html
    assert "Volver al panel" not in html  # la Comisión no tiene dashboard
    r = decidir(comision, pid, "rechazada", "No procede")
    assert r.status_code == 302
    assert db.execute("SELECT estado, estado_usuario FROM proposals WHERE id = ?", (pid,)).fetchone() == (
        "rechazada", "Comisión Panel")


# --- Enlaces de acceso (primer ingreso y recuperación) ---------------------------

def test_recuperar_envia_enlace_con_public_url_y_permite_crear_contraseña(app, buzon, db):
    usuario_panel(app, "nuevo@pruebas.coop", nombre="Nuevo Usuario", clave=None)
    antes = len(buzon.mensajes)
    # El Host de la petición no influye en el enlace (evita envenenar el enlace de recuperación).
    malicioso = "http://sitio-malicioso.example"
    atacante = app.app.test_client()
    with atacante.session_transaction(base_url=malicioso) as s:
        s["_csrf_token"] = CSRF
    r = atacante.post("/admin/recuperar", base_url=malicioso,
                      data={"_csrf_token": CSRF, "correo": "Nuevo@Pruebas.coop"})
    assert r.status_code == 302
    assert esperar(lambda: len(buzon.mensajes) == antes + 1)
    msg = ultimo_correo(buzon)
    assert buzon.mensajes[-1].rcpt_tos == ["nuevo@pruebas.coop"]
    assert "Cree su contraseña" in msg["Subject"]
    enlace = enlace_del_correo(msg)
    # El token va en el fragmento: el navegador no lo envía y no queda en los logs de acceso.
    assert enlace.startswith("https://estatutos.pruebas/estatutos/admin/clave#t=")
    token = enlace.split("#t=", 1)[1]
    # Solo se guarda el hash del token.
    assert db.execute("SELECT COUNT(*) FROM admin_password_tokens WHERE token_hash = ?", (token,)).fetchone()[0] == 0

    c = nuevo_cliente(app)
    pagina = c.get("/admin/clave")  # la URL que pide el navegador no lleva el token
    html = pagina.get_data(as_text=True)
    assert pagina.status_code == 200 and pagina.headers["Referrer-Policy"] == "no-referrer"
    assert "abrir-enlace.js" in html and 'name="accion" value="abrir"' in html
    r = abrir_enlace(c, token)
    assert r.status_code == 303 and r.headers["Location"].endswith("/admin/clave")
    with c.session_transaction() as s:
        assert token not in str(dict(s))  # la sesión guarda el id del enlace, no el token
    pagina = c.get("/admin/clave")
    assert pagina.status_code == 200 and "Cree su contraseña" in pagina.get_data(as_text=True)
    r = guardar_clave(c, "corta1")
    assert r.status_code == 422 and "al menos 10 caracteres" in r.get_data(as_text=True)
    r = guardar_clave(c, "Colombia2026!")
    assert r.status_code == 422 and "muy común" in r.get_data(as_text=True)
    r = guardar_clave(c, "Nueva-clave-789")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin")
    # Un solo uso.
    c = nuevo_cliente(app)
    assert abrir_enlace(c, token).status_code == 404
    _, r = ingresar_panel(app, "nuevo@pruebas.coop", "Nueva-clave-789")
    assert r.headers["Location"].endswith("/admin/dashboard")


def test_recuperar_con_correo_desconocido_responde_igual_y_no_envia(app, buzon):
    antes = len(buzon.mensajes)
    c = nuevo_cliente(app)
    r = c.post("/admin/recuperar", data={"_csrf_token": CSRF, "correo": "nadie@pruebas.coop"}, follow_redirects=True)
    assert MENSAJE_RECUPERACION in r.get_data(as_text=True)
    time.sleep(0.5)
    assert len(buzon.mensajes) == antes


def test_pedir_otro_enlace_no_anula_el_vigente_y_usar_uno_anula_todos(app, db):
    uid = usuario_panel(app, "vence@pruebas.coop")
    with app.app.test_request_context():
        primero = emitir_token_clave(uid, "recuperacion")
        segundo = emitir_token_clave(uid, "recuperacion")
    # Un tercero que pida enlaces con el correo ajeno no deja sin servir el que ya llegó.
    c = nuevo_cliente(app)
    assert abrir_enlace(c, primero).status_code == 303
    assert guardar_clave(c, "Primera-clave-123").status_code == 302
    c = nuevo_cliente(app)
    assert abrir_enlace(c, segundo).status_code == 404


def test_enlace_vencido_no_sirve(app, db):
    uid = usuario_panel(app, "vence2@pruebas.coop")
    with app.app.test_request_context():
        token = emitir_token_clave(uid, "recuperacion")
    c = nuevo_cliente(app)
    assert abrir_enlace(c, token).status_code == 303
    db.execute("UPDATE admin_password_tokens SET expires_at = '2000-01-01T00:00:00' WHERE user_id = ?", (uid,))
    db.commit()
    # Ya abierto en la sesión, tampoco sirve al vencer.
    assert c.get("/admin/clave").status_code == 200  # vuelve a la página que lee el enlace
    assert guardar_clave(c, "Otra-clave-456").status_code == 404
    assert abrir_enlace(nuevo_cliente(app), token).status_code == 404


def test_enlace_anterior_con_token_en_la_ruta_sigue_sirviendo(app):
    uid = usuario_panel(app, "anterior@pruebas.coop")
    with app.app.test_request_context():
        token = emitir_token_clave(uid, "recuperacion")
    c = nuevo_cliente(app)
    r = c.get(f"/admin/clave/{token}")
    assert r.status_code == 303 and r.headers["Location"].endswith("/admin/clave")
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert guardar_clave(c, "Anterior-clave-123").status_code == 302
    assert nuevo_cliente(app).get(f"/admin/clave/{token}").status_code == 404


def test_definir_la_clave_levanta_el_bloqueo_por_correo(app, buzon):
    usuario_panel(app, "bloqueada@pruebas.coop")
    for _ in range(5):  # un tercero agota los intentos de esta cuenta
        ingresar_panel(app, "bloqueada@pruebas.coop", "mala-clave-123")
    _, r = ingresar_panel(app, "bloqueada@pruebas.coop")
    assert r.status_code == 429 and "Espere 15 minutos" in r.get_data(as_text=True)
    uid = usuario_panel(app, "bloqueada@pruebas.coop")
    with app.app.test_request_context():
        token = emitir_token_clave(uid, "recuperacion")
    c = nuevo_cliente(app)
    abrir_enlace(c, token)
    assert guardar_clave(c, "Recuperada-clave-123").status_code == 302
    _, r = ingresar_panel(app, "bloqueada@pruebas.coop", "Recuperada-clave-123")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/dashboard")


# --- Usuarios ----------------------------------------------------------------------

def test_admin_crea_usuario_y_se_envia_el_enlace(app, admin, buzon, db):
    antes = len(buzon.mensajes)
    r = admin.post("/admin/usuarios/crear", data={
        "_csrf_token": CSRF, "nombre": "  Comisionada   Uno ", "correo": "Comisionada1@Pruebas.coop", "rol": "comision",
    }, follow_redirects=True)
    assert "Usuario creado" in r.get_data(as_text=True)
    assert db.execute("SELECT nombre, rol, activo FROM admin_users WHERE correo = 'comisionada1@pruebas.coop'").fetchone() == (
        "Comisionada Uno", "comision", 1)
    assert esperar(lambda: len(buzon.mensajes) == antes + 1)
    assert buzon.mensajes[-1].rcpt_tos == ["comisionada1@pruebas.coop"]

    r = admin.post("/admin/usuarios/crear", data={
        "_csrf_token": CSRF, "nombre": "Otra", "correo": "comisionada1@pruebas.coop", "rol": "admin",
    }, follow_redirects=True)
    assert "Ya existe un usuario con ese correo." in r.get_data(as_text=True)


def test_admin_no_puede_desactivarse_ni_quitarse_el_perfil(app, admin, db):
    uid = db.execute("SELECT id FROM admin_users WHERE correo = 'panel-admin@pruebas.coop'").fetchone()[0]
    r = admin.post(f"/admin/usuarios/{uid}/activo", data={"_csrf_token": CSRF, "activo": "0"}, follow_redirects=True)
    assert "No puede desactivarse a sí mismo." in r.get_data(as_text=True)
    r = admin.post(f"/admin/usuarios/{uid}/rol", data={"_csrf_token": CSRF, "rol": "comision"}, follow_redirects=True)
    assert "No puede quitarse a sí mismo el perfil de Administrador." in r.get_data(as_text=True)
    assert db.execute("SELECT rol, activo FROM admin_users WHERE id = ?", (uid,)).fetchone() == ("admin", 1)


def test_admin_cambia_perfil_y_desactiva_a_otro(app, admin, db):
    otro = usuario_panel(app, "otro@pruebas.coop", rol="admin")
    admin.post(f"/admin/usuarios/{otro}/rol", data={"_csrf_token": CSRF, "rol": "comision"})
    admin.post(f"/admin/usuarios/{otro}/activo", data={"_csrf_token": CSRF, "activo": "0"})
    assert db.execute("SELECT rol, activo FROM admin_users WHERE id = ?", (otro,)).fetchone() == ("comision", 0)
    html = admin.get("/admin/usuarios").get_data(as_text=True)
    assert "otro@pruebas.coop" in html and "Inactivo" in html
    admin.post(f"/admin/usuarios/{otro}/activo", data={"_csrf_token": CSRF, "activo": "1"})
    assert db.execute("SELECT activo FROM admin_users WHERE id = ?", (otro,)).fetchone()[0] == 1


def test_reenviar_enlace(app, admin, buzon):
    otro = usuario_panel(app, "reenvio@pruebas.coop", clave=None)
    antes = len(buzon.mensajes)
    r = admin.post(f"/admin/usuarios/{otro}/enlace", data={"_csrf_token": CSRF}, follow_redirects=True)
    assert "un enlace nuevo" in r.get_data(as_text=True)
    assert esperar(lambda: len(buzon.mensajes) == antes + 1)
    assert buzon.mensajes[-1].rcpt_tos == ["reenvio@pruebas.coop"]


def test_con_seccion_mail_el_enlace_sale_por_ese_servidor(app, admin, buzon, seccion_usuarios):
    otro = usuario_panel(app, "seccion-mail@pruebas.coop", clave=None)
    antes, antes_aplicacion = len(seccion_usuarios.mensajes), len(buzon.mensajes)
    r = admin.post(f"/admin/usuarios/{otro}/enlace", data={"_csrf_token": CSRF}, follow_redirects=True)
    assert "un enlace nuevo" in r.get_data(as_text=True)
    assert esperar(lambda: len(seccion_usuarios.mensajes) == antes + 1)
    sobre = seccion_usuarios.mensajes[-1]
    assert sobre.rcpt_tos == ["seccion-mail@pruebas.coop"] and sobre.mail_from == "cuentas@pruebas.coop"
    msg = ultimo_correo(seccion_usuarios)
    assert msg["From"] == "COOPETROL Estatutos <cuentas@pruebas.coop>"
    assert "Cree su contraseña" in msg["Subject"]
    assert "@pruebas.coop>" in msg["Message-ID"]
    time.sleep(0.3)
    assert len(buzon.mensajes) == antes_aplicacion  # nada por el servidor de la aplicación


def test_comando_de_emergencia_restablece_un_administrador(app, db):
    usuario_panel(app, "emergencia@pruebas.coop", rol="comision", activo=False)
    resultado = app.app.test_cli_runner().invoke(
        args=["restablecer-admin", "Emergencia@Pruebas.coop"], input="Llave-de-acceso-7\nLlave-de-acceso-7\n",
    )
    assert resultado.exit_code == 0, resultado.output
    assert db.execute("SELECT rol, activo FROM admin_users WHERE correo = 'emergencia@pruebas.coop'").fetchone() == ("admin", 1)
    _, r = ingresar_panel(app, "emergencia@pruebas.coop", "Llave-de-acceso-7")
    assert r.headers["Location"].endswith("/admin/dashboard")

    debil = app.app.test_cli_runner().invoke(args=["restablecer-admin", "x@pruebas.coop"], input="corta\ncorta\n")
    assert debil.exit_code != 0


# --- Decisiones sobre las propuestas ---------------------------------------------

def test_observaciones_son_obligatorias(app, admin, db):
    pid = crear_propuesta(db)
    r = decidir(admin, pid, "aceptada", observacion="   ")
    assert r.status_code == 422 and "son obligatorias" in r.get_data(as_text=True)
    assert db.execute("SELECT estado FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "pendiente"


def test_acepta_registra_estado_e_historial(app, admin, db):
    pid = crear_propuesta(db)
    assert decidir(admin, pid, "aceptada", "Se acoge").status_code == 302
    assert db.execute("SELECT estado, estado_observacion FROM proposals WHERE id = ?", (pid,)).fetchone() == (
        "aceptada", "Se acoge")
    html = admin.get(f"/admin/propuestas/{pid}").get_data(as_text=True)
    assert "Se acoge" in html and "Admin Panel" in html and "Cambiar la decisión" in html


@pytest.mark.parametrize("texto, error", [
    ("", "Indique el número de la propuesta"),
    ("propuesta de Ana", "solo números de propuesta"),
    ("99999999", "No existe la propuesta #99999999"),
])
def test_unifica_valida_el_destino(app, admin, db, texto, error):
    pid = crear_propuesta(db)
    r = decidir(admin, pid, "unificada", unifica_con=texto)
    assert r.status_code == 422 and error in r.get_data(as_text=True)


def test_unifica_consigo_misma_no_se_permite(app, admin, db):
    pid = crear_propuesta(db)
    r = decidir(admin, pid, "unificada", unifica_con=str(pid))
    assert r.status_code == 422 and "consigo misma" in r.get_data(as_text=True)


def test_unifica_enlaza_ambas_propuestas_y_se_puede_revertir(app, admin, db):
    destino = crear_propuesta(db, nombre="Johana Prueba")
    otra = crear_propuesta(db, nombre="Tercera Prueba")
    pid = crear_propuesta(db, nombre="Diego Prueba")
    r = decidir(admin, pid, "unificada", "Dicen lo mismo", unifica_con=f"#{destino} y {otra}")
    assert r.status_code == 302
    assert db.execute("SELECT destino_id FROM proposal_unions WHERE proposal_id = ? ORDER BY destino_id", (pid,)).fetchall() == [
        (destino,), (otra,)]
    assert f"#{pid}" in admin.get(f"/admin/propuestas/{destino}").get_data(as_text=True)  # visible en la otra
    # La propuesta del medio no puede unificarse con la que ya está unificada (evita ciclos).
    r = decidir(admin, destino, "unificada", unifica_con=str(pid))
    assert r.status_code == 422 and "ya está unificada" in r.get_data(as_text=True)

    assert decidir(admin, pid, "pendiente", "Se revisa de nuevo").status_code == 302
    assert db.execute("SELECT COUNT(*) FROM proposal_unions WHERE proposal_id = ?", (pid,)).fetchone()[0] == 0
    historial = db.execute(
        "SELECT estado, unifica_con FROM proposal_decisions WHERE proposal_id = ? ORDER BY id", (pid,)
    ).fetchall()
    assert historial == [("unificada", f"#{destino}, #{otra}"), ("pendiente", None)]


def test_si_falla_el_historial_la_decision_no_queda_a_medias(app, admin, db, monkeypatch):
    import bd

    destino = crear_propuesta(db)
    pid = crear_propuesta(db)
    original = bd.ejecutar_en

    def fallar_en_el_historial(conn, sql, params=()):
        if sql.startswith("INSERT INTO proposal_decisions"):
            raise RuntimeError("falla simulada")
        return original(conn, sql, params)

    monkeypatch.setattr(bd, "ejecutar_en", fallar_en_el_historial)
    r = decidir(admin, pid, "unificada", "Dicen lo mismo", unifica_con=str(destino), follow_redirects=True)
    assert "No fue posible registrar la decisión" in r.get_data(as_text=True)
    assert db.execute("SELECT estado FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "pendiente"
    assert db.execute("SELECT COUNT(*) FROM proposal_unions WHERE proposal_id = ?", (pid,)).fetchone()[0] == 0


def test_listado_filtra_por_estado_y_busca_por_numero(app, admin, db):
    pid = crear_propuesta(db, nombre="Filtro Estado")
    decidir(admin, pid, "rechazada", "No")
    html = admin.get("/admin/propuestas?estado=rechazada").get_data(as_text=True)
    assert f"#{pid}" in html and "Rechazadas" in html
    assert f">#{pid}<" not in admin.get("/admin/propuestas?estado=aceptada").get_data(as_text=True)
    assert f">#{pid}<" in admin.get(f"/admin/propuestas?q=%23{pid}").get_data(as_text=True)


def test_excel_incluye_estado_unificacion_e_historial(app, admin, db):
    destino = crear_propuesta(db)
    pid = crear_propuesta(db)
    decidir(admin, pid, "unificada", "=HIPERVINCULO(\"x\")", unifica_con=str(destino))
    wb = load_workbook(io.BytesIO(admin.get("/admin/exportar.xlsx").data))
    ws = wb["Propuestas"]
    encabezados = [c.value for c in ws[1]]
    for titulo in ("Estado", "Observaciones de la decisión", "Unificada con", "Propuestas unificadas en esta"):
        assert titulo in encabezados
    filas = {row[0]: dict(zip(encabezados, row, strict=True)) for row in ws.iter_rows(min_row=2, values_only=True)}
    assert filas[pid]["Estado"] == "Unificada" and filas[pid]["Unificada con"] == f"#{destino}"
    assert filas[destino]["Propuestas unificadas en esta"] == f"#{pid}"
    assert filas[pid]["Observaciones de la decisión"].startswith("'=")  # sin inyección de fórmulas
    historial = list(wb["Historial de decisiones"].iter_rows(min_row=2, values_only=True))
    assert any(fila[0] == pid and fila[1] == "Unificada" for fila in historial)


def test_enter_en_un_campo_no_registra_una_decision(app, admin, db):
    html = admin.get(f"/admin/propuestas/{crear_propuesta(db)}").get_data(as_text=True)
    formulario = html[html.index('id="decision"'):]
    primer_boton = re.search(r"<button[^>]*>", formulario).group(0)
    assert "disabled" in primer_boton


# --- Pista de auditoría del panel (BD-08) ------------------------------------------

def acciones(db, accion):
    return db.execute(
        "SELECT usuario_id, detalle FROM admin_audit WHERE accion = ? ORDER BY id", (accion,)
    ).fetchall()


def test_las_acciones_del_panel_quedan_con_usuario_y_fecha(app, admin, db):
    uid = db.execute("SELECT id FROM admin_users WHERE correo = 'panel-admin@pruebas.coop'").fetchone()[0]
    admin.post("/admin/configuracion", data={"_csrf_token": CSRF, "statute_title": "Estatuto de prueba auditada"})
    otro = usuario_panel(app, "auditado@pruebas.coop", rol="comision")
    admin.post(f"/admin/usuarios/{otro}/rol", data={"_csrf_token": CSRF, "rol": "admin"})
    admin.get("/admin/exportar.xlsx")
    assert acciones(db, "configuracion_modificada")[-1] == (uid, "campos=statute_title")
    assert acciones(db, "perfil_cambiado")[-1] == (uid, f"usuario={otro} comision->admin")
    assert acciones(db, "exportacion_excel")[-1][0] == uid
    fecha = db.execute("SELECT created_at FROM admin_audit ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert datetime.fromisoformat(fecha).tzinfo is not None  # ISO 8601 con zona horaria


def test_el_ingreso_y_la_decision_quedan_registrados(app, db):
    uid = usuario_panel(app, "decide@pruebas.coop", rol="comision")
    c, _ = ingresar_panel(app, "decide@pruebas.coop")
    pid = crear_propuesta(db)
    decidir(c, pid, "aceptada")
    assert acciones(db, "ingreso")[-1] == (uid, "rol=comision")
    assert acciones(db, "decision_propuesta")[-1] == (uid, f"propuesta={pid} pendiente->aceptada")


def test_la_pista_de_auditoria_es_de_solo_insercion(app, admin, db):
    import sqlite3

    admin.post("/admin/configuracion", data={"_csrf_token": CSRF, "statute_title": "Otro título"})
    with pytest.raises(sqlite3.DatabaseError, match="solo inserción"):
        db.execute("UPDATE admin_audit SET accion = 'otra'")
    with pytest.raises(sqlite3.DatabaseError, match="solo inserción"):
        db.execute("DELETE FROM admin_audit")
    db.rollback()


# --- Contraseñas comunes (lista local, sin servicios externos) -----------------

@pytest.mark.parametrize("clave", [
    "qwerty12345",      # de las más usadas
    "1q2w3e4r5t",
    "Colombia2026!",    # palabra común con números y símbolos al final
    "2026valentina",    # nombre común con números al principio
    "Contraseña2026",   # sin importar tildes ni mayúsculas
    "Coopetrol2026",    # nombre de la entidad
    "Estatutos-2026",
    "aaaa1111aa",       # menos de 4 caracteres distintos
    "Perez2026!!",      # parte del correo
    "juanperez2026",
])
def test_rechaza_contraseñas_comunes(app, clave):
    errores = validar_clave(clave, clave, "juan.perez@pruebas.coop")
    assert any("muy común" in e for e in errores), errores


@pytest.mark.parametrize("clave", [CLAVE_PRUEBAS, "MiPerroLuna2026", "tierra-cafe-loma-7", "Montaña#Verde92"])
def test_admite_frases_y_combinaciones_poco_comunes(app, clave):
    assert validar_clave(clave, clave, "juan.perez@pruebas.coop") == []


def test_la_lista_de_contraseñas_comunes_se_genera_igual(app, tmp_path):
    from utils import claves_comunes

    origen = tmp_path / "fuente.txt"
    origen.write_text("123456\nPassword123\n#comentario\n$hex[41]\nDragón1\nqwerty12345\nab12\n", encoding="utf-8")
    destino = tmp_path / "lista.txt"
    assert claves_comunes.generar(origen, destino) == 5
    lineas = [x for x in destino.read_text(encoding="utf-8").splitlines() if not x.startswith("#")]
    # Exactas de 10+ con letras y números, y la palabra central de 4+ letras, sin tildes.
    assert lineas == ["dragon", "password", "password123", "qwerty", "qwerty12345"]
    # La lista incluida en el repositorio está completa y se lee una sola vez.
    assert len(claves_comunes._comunes()) > 30000
