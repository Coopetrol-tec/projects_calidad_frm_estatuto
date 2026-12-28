import io
import time

import pytest

from configuracion.entorno import TEXTOS_AUDIENCIA
from conftest import CSRF, nuevo_cliente
from propuestas import servicio as servicio_propuestas
from propuestas.referencias import CAMPOS_REFERENCIA, regla_que_bloquea
from sesiones.asociado import MIEMBRO_INACTIVIDAD
from sesiones.limites import AttemptLimiter, texto_espera


def esperar(cond, segundos=10):
    fin = time.time() + segundos
    while time.time() < fin:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def cargar_base(admin, contenido, modo="reemplazar"):
    return admin.post("/admin/asociados/cargar", data={
        "_csrf_token": CSRF, "modo": modo,
        "base_asociados": (io.BytesIO(contenido.encode("utf-8")), "base.csv"),
    }, content_type="multipart/form-data", follow_redirects=True)


@pytest.fixture
def base(admin):
    cargar_base(admin,
                "cedula;nombre;fecha_expedicion;Correo Electrónico\n"
                "111;Ana Pérez;15/06/2015;Ana.Perez@Ejemplo.com\n"
                "222;Luis Gómez;01/01/2010;correo-malo\n"
                "333;Sin Correo;02/02/2012;\n"
                "1020304050;Diez Digitos;15/06/2015;diez@ejemplo.com\n")


@pytest.fixture
def referencia(app):
    with app.app.app_context():
        return next(
            i for i in app.load_structure()["items"]
            if i.get("articulo") and not regla_que_bloquea(app.get_statute_restrictions(), i)
        )


def ingresar(c, cedula, fecha):
    r = c.post("/validar", data={"_csrf_token": CSRF, "cedula": cedula,
                                 "fecha_expedicion": fecha, "consent": "on"},
               follow_redirects=True)
    # Al validar, la app renueva la sesión (evita fijación) y descarta el token CSRF.
    with c.session_transaction() as s:
        s["_csrf_token"] = CSRF
    return r


def proponer(c, item, tipo="Modificación"):
    r = c.post("/propuesta", data={
        "_csrf_token": CSRF,
        "capitulo": item.get("capitulo") or "", "articulo": item.get("articulo") or "",
        "paragrafo": item.get("paragrafo") or "", "numeral": item.get("numeral") or "",
        "literal": item.get("literal") or "", "pagina": str(item.get("page") or ""),
        "referencia_texto": "texto", "tipo_cambio": tipo,
        "propuesta": "Propuesta de prueba <b>con html</b>", "justificacion": "Justificación",
        "modalidad_propuesta": "Propuesta individual",
    }, headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()["proposal_id"]


def no_bloqueados(app):
    with app.app.app_context():
        reglas = app.get_statute_restrictions()
        return [i for i in app.load_structure()["items"] if not regla_que_bloquea(reglas, i)]


def ultima_notificacion(db):
    return db.execute(
        "SELECT estado, intentos, proposal_ids, destino FROM notifications ORDER BY id DESC"
    ).fetchone()


# --- Carga de la base de asociados -------------------------------------------

def test_carga_base_con_correo(admin, db):
    r = cargar_base(admin, "cedula;nombre;fecha_expedicion;correo\n"
                           "111;Ana;15/06/2015;Ana@Ejemplo.com\n222;Luis;01/01/2010;malo\n")
    html = r.get_data(as_text=True)
    assert "Con correo electrónico: 1" in html
    assert "formato inválido (no cargados): 1" in html
    assert db.execute("SELECT correo FROM associates WHERE cedula='111'").fetchone()[0] == "ana@ejemplo.com"
    assert db.execute("SELECT correo FROM associates WHERE cedula='222'").fetchone()[0] is None


def test_modo_agregar_sin_columna_conserva_correo(admin, base, db):
    cargar_base(admin, "cedula,nombre,fecha_expedicion\n111,Ana Pérez,15/06/2015\n", modo="agregar")
    assert db.execute("SELECT correo FROM associates WHERE cedula='111'").fetchone()[0] == "ana.perez@ejemplo.com"


def test_panel_muestra_version_y_correos(admin, base, app):
    html = admin.get("/admin/dashboard").get_data(as_text=True)
    assert f"v{app.APP_VERSION}" in html
    assert "con correo" in html


# --- Validación del número de documento --------------------------------------

@pytest.mark.parametrize("valor,ingresa", [
    ("1020304050", True),
    (" 1020304050 ", True),
    ("12345678901", False),
    ("1.020.304.050", False),
    ("10203O4050", False),
    ("-1020304050", False),
    ("１２３", False),
])
def test_validacion_documento(app, base, valor, ingresa):
    c = nuevo_cliente(app)
    html = ingresar(c, valor, "2015-06-15").get_data(as_text=True)
    with c.session_transaction() as s:
        assert bool(s.get("member_sid")) is ingresa
    if not ingresa:
        assert "solo admite números" in html


def test_formulario_tiene_pattern(cliente):
    html = cliente.get("/").get_data(as_text=True)
    assert 'pattern="[0-9]{1,10}"' in html


# --- Notificación al finalizar el registro -----------------------------------

def test_finalizar_envia_un_correo_consolidado(app, base, referencia, buzon, db):
    antes = len(buzon.mensajes)
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    p1 = proponer(c, referencia)
    p2 = proponer(c, referencia, "Adición")
    html = c.post("/finalizar", data={"_csrf_token": CSRF}, follow_redirects=True).get_data(as_text=True)
    assert "a***@ejemplo.com" in html
    assert esperar(lambda: len(buzon.mensajes) == antes + 1)

    import email
    from email import policy
    env = buzon.mensajes[-1]
    assert env.rcpt_tos == ["ana.perez@ejemplo.com"]
    msg = email.message_from_bytes(env.content, policy=policy.default)
    texto = msg.get_body(("plain",)).get_content()
    html_correo = msg.get_body(("html",)).get_content()
    assert "reformas" in msg["Subject"]
    assert "Apreciado(a) Ana Pérez" in texto
    assert "sus propuestas fueron registradas exitosamente" in texto
    assert f"#{p1}" in texto and f"#{p2}" in texto
    assert "<b>con html</b>" not in html_correo
    assert esperar(lambda: ultima_notificacion(db)[0] == "enviado")
    with c.session_transaction() as s:
        assert "member_sid" not in s


def test_con_seccion_mail_la_confirmacion_sigue_por_email(app, base, referencia, buzon, seccion_usuarios, db):
    antes, antes_usuarios = len(buzon.mensajes), len(seccion_usuarios.mensajes)
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    proponer(c, referencia)
    c.post("/finalizar", data={"_csrf_token": CSRF})
    assert esperar(lambda: len(buzon.mensajes) == antes + 1)
    assert buzon.mensajes[-1].mail_from == "no-responder@coopetrol.coop"
    assert esperar(lambda: ultima_notificacion(db)[0] == "enviado")
    assert len(seccion_usuarios.mensajes) == antes_usuarios


def test_doble_clic_no_duplica(app, base, referencia, buzon):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    proponer(c, referencia)
    with c.session_transaction() as s:
        copia = dict(s)
    antes = len(buzon.mensajes)
    c.post("/finalizar", data={"_csrf_token": CSRF})
    with c.session_transaction() as s:
        s.update(copia)
    c.post("/finalizar", data={"_csrf_token": CSRF})
    esperar(lambda: len(buzon.mensajes) > antes, 3)
    time.sleep(0.5)
    assert len(buzon.mensajes) == antes + 1


def test_sin_correo_finaliza_igual(app, base, referencia, db):
    c = nuevo_cliente(app)
    ingresar(c, "333", "2012-02-02")
    proponer(c, referencia)
    html = c.post("/finalizar", data={"_csrf_token": CSRF}, follow_redirects=True).get_data(as_text=True)
    assert "Registro finalizado." in html
    assert ultima_notificacion(db)[0] == "sin_destino"


def test_salir_y_finalizar_sin_propuestas_no_notifican(app, base, referencia, db):
    total = db.execute("SELECT COUNT(*) FROM notifications").fetchone()[0]
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    c.post("/finalizar", data={"_csrf_token": CSRF})
    c2 = nuevo_cliente(app)
    ingresar(c2, "111", "2015-06-15")
    proponer(c2, referencia)
    c2.post("/salir", data={"_csrf_token": CSRF})
    assert db.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == total


def test_smtp_caido_no_bloquea_y_registra_error(app, base, referencia, db, monkeypatch):
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto_cerrado = s.getsockname()[1]
    monkeypatch.setenv("EMAIL_PORT", str(puerto_cerrado))
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    proponer(c, referencia)
    inicio = time.time()
    r = c.post("/finalizar", data={"_csrf_token": CSRF})
    assert r.status_code == 302 and time.time() - inicio < 3
    assert esperar(lambda: ultima_notificacion(db)[0] == "error", 30)
    assert ultima_notificacion(db)[1] == 3


def test_sin_configuracion_smtp_queda_deshabilitado(app, base, referencia, db, monkeypatch):
    monkeypatch.setenv("EMAIL_HOST", "")
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    proponer(c, referencia)
    c.post("/finalizar", data={"_csrf_token": CSRF})
    assert ultima_notificacion(db)[0] == "deshabilitado"


# --- Mensaje del correo -------------------------------------------------------

def test_mensaje_singular_y_escapado():
    import notificaciones
    msg = notificaciones.construir_mensaje(
        "x@ejemplo.com", "<script>Ana</script>",
        [{"id": 1, "articulo": "25", "tipo_cambio": "Modificación", "created_at": "2026-11-11T10:30:00"}],
        "Propuestas")
    texto = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    assert "su propuesta fue registrada exitosamente" in texto
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "Comisión de reforma de estatutos" in texto


# --- Salir con la sesión vencida ----------------------------------------------

@pytest.mark.parametrize("ruta, destino", [("/salir", "/"), ("/admin/salir", "/admin")])
def test_salir_con_sesion_vencida_no_muestra_error_de_token(app, ruta, destino):
    # Página abierta con un token viejo, pero la sesión ya no existe (vencida o cerrada en otra pestaña).
    c = app.app.test_client()
    r = c.post(ruta, data={"_csrf_token": "token-de-una-sesion-que-ya-no-existe"})
    assert r.status_code == 302 and r.headers["Location"].endswith(destino)
    assert "ya había finalizado" in c.get(destino).get_data(as_text=True)


def test_otros_formularios_sin_token_valido_siguen_rechazados(app):
    c = app.app.test_client()
    assert c.post("/validar", data={"_csrf_token": "x", "cedula": "111"}).status_code == 400
    assert c.post("/admin", data={"_csrf_token": "x", "password": "x"}).status_code == 400


# --- Textos según la instancia (AUDIENCIA) -------------------------------------

def test_textos_por_defecto_dicen_asociado(app):
    html = app.app.test_client().get("/").get_data(as_text=True)
    assert "Valide su condición de asociado" in html and "empleado" not in html


def test_instancia_de_empleados_dice_empleado(app, admin, monkeypatch):
    monkeypatch.setattr(app, "TEXTOS", TEXTOS_AUDIENCIA["empleados"])
    html = app.app.test_client().get("/").get_data(as_text=True)
    assert "Valide su condición de empleado" in html and "presentadas por los empleados" in html
    assert "asociado" not in html.lower()
    panel = admin.get("/admin/dashboard").get_data(as_text=True)
    assert "Base de empleados" in panel and 'data-personas="empleados"' in panel
    assert "Base de asociados" not in panel

# --- Validación de la referencia seleccionada ----------------------------------

def test_acepta_la_referencia_mas_larga_del_estatuto(app, base):
    # El título del Capítulo VIII mide 69 caracteres; con el límite anterior (60) ninguno de sus
    # apartados se podía proponer ("La referencia seleccionada no es válida").
    item = max(no_bloqueados(app), key=lambda i: max(len(i.get(k) or "") for k in CAMPOS_REFERENCIA))
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    proponer(c, item)


def test_rechaza_referencia_manipulada(app, base, referencia):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    r = c.post("/propuesta", data={
        "_csrf_token": CSRF, "capitulo": "x" * (servicio_propuestas.MAX_CAMPO_REFERENCIA + 1),
        "articulo": referencia.get("articulo") or "", "pagina": "1", "referencia_texto": "texto",
        "tipo_cambio": "Modificación", "propuesta": "Propuesta de prueba",
        "justificacion": "Justificación", "modalidad_propuesta": "Propuesta individual",
    }, headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 422
    assert any("La referencia seleccionada no es válida" in e for e in r.get_json()["errors"])


# --- La referencia se valida contra el Estatuto procesado ---------------------

def enviar(c, item, **cambios):
    datos = {
        "_csrf_token": CSRF, "tipo_cambio": "Modificación", "propuesta": "Propuesta de prueba",
        "justificacion": "Justificación", "modalidad_propuesta": "Propuesta individual",
        "pagina": str(item.get("page") or ""), "referencia_texto": "texto",
        **{k: item.get(k) or "" for k in CAMPOS_REFERENCIA},
    }
    datos.update(cambios)
    return c.post("/propuesta", data=datos, headers={"X-Requested-With": "XMLHttpRequest"})


def total_propuestas(db):
    return db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]


@pytest.fixture
def articulo_bloqueado(app, db):
    """Un artículo sin parágrafo, numeral ni literal, bloqueado solo por su número (como la
    regla del Artículo 1 que trae la base)."""
    item = next(i for i in no_bloqueados(app)
                if (i.get("articulo") or "").isdigit() and not i.get("paragrafo")
                and not i.get("numeral") and not i.get("literal") and not i.get("continuation"))
    regla = db.execute(
        "INSERT INTO statute_restrictions (capitulo, articulo, paragrafo, numeral, literal, mensaje, active) "
        "VALUES (NULL, ?, NULL, NULL, NULL, 'Bloqueado en prueba', 1)", (item["articulo"],)
    ).lastrowid
    db.commit()
    yield item
    db.execute("DELETE FROM statute_restrictions WHERE id = ?", (regla,))
    db.commit()


@pytest.mark.parametrize("variante", ["0{}", "{}.", "{} ", "{}a"])
def test_variantes_de_un_articulo_bloqueado_no_lo_eluden(app, base, db, articulo_bloqueado, variante):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    antes = total_propuestas(db)
    r = enviar(c, articulo_bloqueado, articulo=variante.format(articulo_bloqueado["articulo"]))
    assert r.status_code == 422
    errores = r.get_json()["errors"]
    # " 5 " se recorta y vuelve a ser el artículo bloqueado; las demás no existen en el Estatuto.
    assert any("no coincide con el Estatuto vigente" in e or e == "Bloqueado en prueba" for e in errores)
    assert total_propuestas(db) == antes


def test_articulo_bloqueado_se_rechaza_aunque_cambien_mayusculas(app, base, db, articulo_bloqueado):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    antes = total_propuestas(db)
    r = enviar(c, articulo_bloqueado, capitulo=articulo_bloqueado["capitulo"].upper())
    assert r.status_code == 422
    assert "Bloqueado en prueba" in r.get_json()["errors"]
    assert total_propuestas(db) == antes


@pytest.mark.parametrize("cambios", [
    {"articulo": "999"},
    {"capitulo": "Capítulo inventado"},
    {"literal": "zz"},
])
def test_rechaza_referencias_que_no_existen(app, base, db, referencia, cambios):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    antes = total_propuestas(db)
    r = enviar(c, referencia, **cambios)
    assert r.status_code == 422
    assert any("no coincide con el Estatuto vigente" in e for e in r.get_json()["errors"])
    assert total_propuestas(db) == antes


def test_guarda_la_referencia_del_estatuto_y_no_la_del_navegador(app, base, db, referencia):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    r = enviar(c, referencia, capitulo=(referencia.get("capitulo") or "").upper(),
               pagina="999", referencia_texto="Texto que no está en el Estatuto")
    assert r.status_code == 200, r.get_data(as_text=True)
    fila = db.execute(
        "SELECT capitulo, articulo, pagina, referencia_texto FROM proposals WHERE id = ?",
        (r.get_json()["proposal_id"],)).fetchone()
    assert fila == (referencia.get("capitulo") or "", referencia.get("articulo") or "",
                    referencia["page"], (referencia.get("snippet") or referencia.get("label"))[:4000])


def test_continuacion_conserva_su_pagina_y_su_texto(app, base, db):
    libres = no_bloqueados(app)
    continuacion = next(i for i in libres if i.get("continuation"))
    clave = tuple(continuacion.get(k) or "" for k in CAMPOS_REFERENCIA)
    inicio = next(i for i in libres if not i.get("continuation")
                  and tuple(i.get(k) or "" for k in CAMPOS_REFERENCIA) == clave)
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    for item in (continuacion, inicio):
        r = enviar(c, item)
        assert r.status_code == 200, r.get_data(as_text=True)
        fila = db.execute("SELECT pagina, referencia_texto FROM proposals WHERE id = ?",
                          (r.get_json()["proposal_id"],)).fetchone()
        assert fila == (item["page"], (item.get("snippet") or item.get("label"))[:4000])


# --- Sesión del asociado en el servidor (SEC-07) ------------------------------

def test_la_cookie_no_lleva_datos_del_asociado(app, base):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    with c.session_transaction() as s:
        datos = dict(s)
    assert set(datos) <= {"member_sid", "_csrf_token", "_permanent", "_flashes"}
    assert "member_sid" in datos
    texto = str(datos)
    assert "111" not in texto and "Ana" not in texto and "2015" not in texto


def test_salir_revoca_la_sesion_aunque_se_conserve_la_cookie(app, base):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    with c.session_transaction() as s:
        copia = dict(s)
    assert c.get("/propuesta").status_code == 200
    c.post("/salir", data={"_csrf_token": CSRF})
    with c.session_transaction() as s:  # alguien reutiliza la cookie copiada
        s.update(copia)
    r = c.get("/propuesta")
    assert r.status_code == 302 and r.headers["Location"].endswith("/")


def test_la_sesion_vence_por_inactividad(app, base, db):
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    db.execute("UPDATE member_sessions SET ultimo_uso = ultimo_uso - ?", (MIEMBRO_INACTIVIDAD + 5,))
    db.commit()
    assert c.get("/propuesta").status_code == 302


# --- Límites de intentos persistentes (SEC-03) --------------------------------

def test_cinco_fallos_bloquean_la_cedula_en_cualquier_worker(app, base, db):
    for _ in range(5):
        html = ingresar(nuevo_cliente(app), "111", "2000-01-01").get_data(as_text=True)
    # Con la fecha correcta, desde otro navegador: sigue bloqueada.
    c = nuevo_cliente(app)
    html = ingresar(c, "111", "2015-06-15").get_data(as_text=True)
    assert "Demasiados intentos de validación. Espere 15 minutos" in html
    with c.session_transaction() as s:
        assert "member_sid" not in s
    # El bloqueo está en la base (no en la memoria del proceso) y sin la cédula legible.
    filas = db.execute("SELECT clave FROM limites_intentos WHERE ambito = 'asociado_cedula'").fetchall()
    assert filas and all(f[0] != "111" and len(f[0]) == 64 for f in filas)
    with app.app.test_request_context():
        otro_worker = AttemptLimiter("asociado_cedula", 5, 15 * 60)
        assert otro_worker.is_blocked("111")
        assert not otro_worker.is_blocked("222")


def test_la_espera_crece_con_cada_bloqueo_hasta_el_maximo(app, db):
    with app.app.test_request_context():
        limite = AttemptLimiter("prueba_creciente", 2, 60, max_block_seconds=150)
        esperas = []
        for _ in range(4):
            assert limite.register_failure("x") == 0
            esperas.append(limite.register_failure("x"))
            assert limite.is_blocked("x")
            # Termina el bloqueo (sin esperar de verdad).
            db.execute("UPDATE limites_intentos SET bloqueado_hasta = bloqueado_hasta - 1000, "
                       "ventana_inicio = ventana_inicio - 1000 WHERE ambito = 'prueba_creciente'")
            db.commit()
            assert not limite.is_blocked("x")
        assert esperas == [60, 120, 150, 150]
        limite.reset("x")
        assert db.execute("SELECT COUNT(*) FROM limites_intentos WHERE ambito = 'prueba_creciente'").fetchone()[0] == 0


def test_fallos_fuera_de_la_ventana_no_suman(app, db):
    with app.app.test_request_context():
        limite = AttemptLimiter("prueba_ventana", 2, 60)
        limite.register_failure("y")
        db.execute("UPDATE limites_intentos SET ventana_inicio = ventana_inicio - 61 WHERE ambito = 'prueba_ventana'")
        db.commit()
        assert limite.register_failure("y") == 0
        assert not limite.is_blocked("y")


@pytest.mark.parametrize("segundos, texto", [
    (1, "1 minuto"), (60, "1 minuto"), (61, "2 minutos"), (900, "15 minutos"),
    (3600, "1 hora"), (3660, "1 hora y 1 minuto"), (7500, "2 horas y 5 minutos"),
])
def test_texto_espera(app, segundos, texto):
    assert texto_espera(segundos) == texto


# --- Cuota diaria, modo de carga y tamaño del cuerpo (FUN-04, FUN-05, SEC-15) --

def fijar_cuota_diaria(admin, maximo):
    return admin.post("/admin/configuracion", data={"_csrf_token": CSRF, "max_propuestas_dia": str(maximo)},
                      follow_redirects=True)


@pytest.mark.cuota_diaria
def test_cuota_diaria_de_propuestas(app, admin, base, db, referencia):
    hoy = db.execute(
        "SELECT COUNT(*) FROM proposals WHERE cedula = '1020304050' AND created_at >= date('now', 'localtime')"
    ).fetchone()[0]
    try:
        assert "Configuración guardada." in fijar_cuota_diaria(admin, hoy + 2).get_data(as_text=True)
        c = nuevo_cliente(app)
        ingresar(c, "1020304050", "2015-06-15")
        assert enviar(c, referencia).status_code == 200
        assert enviar(c, referencia).status_code == 200
        antes = total_propuestas(db)
        r = enviar(c, referencia)
        assert r.status_code == 422
        assert r.get_json()["errors"] == [
            f"Alcanzó el máximo de {hoy + 2} propuestas por día. Podrá registrar más a partir de mañana."]
        assert total_propuestas(db) == antes

        # El Administrador sube el máximo en el panel: sigue registrando sin esperar ni desplegar.
        fijar_cuota_diaria(admin, hoy + 3)
        assert enviar(c, referencia).status_code == 200
        assert total_propuestas(db) == antes + 1
        detalle = db.execute(
            "SELECT detalle FROM admin_audit WHERE accion = 'configuracion_modificada' ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        assert detalle == f"campos=max_propuestas_dia ({hoy + 2} -> {hoy + 3})"
    finally:
        db.execute("UPDATE settings SET value = '30' WHERE key = 'max_propuestas_dia'")
        db.commit()


def test_modo_de_carga_invalido_no_toca_la_base(admin, base, db):
    antes = db.execute("SELECT COUNT(*) FROM associates").fetchone()[0]
    html = cargar_base(admin, "cedula;nombre;fecha_expedicion\n999;Nuevo;01/01/2001\n", modo="borrar").get_data(as_text=True)
    assert "Seleccione un modo de carga válido." in html
    assert db.execute("SELECT COUNT(*) FROM associates").fetchone()[0] == antes


def test_cuerpo_grande_en_ruta_publica_recibe_413(app):
    c = nuevo_cliente(app)
    r = c.post("/validar", data={"_csrf_token": CSRF, "cedula": "1", "relleno": "x" * (2 * 1024 * 1024)})
    assert r.status_code == 413
    assert "demasiado grande" in r.get_data(as_text=True)


def test_la_carga_de_la_base_admite_archivos_grandes(app, admin, db):
    filas = "".join(f"{900000000 + i};Persona {i};01/01/2001\n" for i in range(25000))
    contenido = "cedula;nombre;fecha_expedicion\n" + filas
    assert len(contenido.encode("utf-8")) > app.MAX_CUERPO_FORMULARIO
    html = cargar_base(admin, contenido, modo="agregar").get_data(as_text=True)
    assert "Base actualizada: 25000" in html
    db.execute("DELETE FROM associates WHERE cedula LIKE '9000%' AND nombre LIKE 'Persona %'")
    db.commit()


# --- Accesibilidad (UX-02, UX-03) ------------------------------------------------

def test_enlace_saltar_al_contenido_y_busquedas_con_etiqueta(app, admin, base):
    html = nuevo_cliente(app).get("/").get_data(as_text=True)
    assert 'href="#contenido">Saltar al contenido</a>' in html and '<main id="contenido"' in html
    c = nuevo_cliente(app)
    ingresar(c, "111", "2015-06-15")
    paginas = [c.get("/propuesta"), admin.get("/admin/dashboard"), admin.get("/admin/propuestas")]
    import re
    campos = [campo for pagina in paginas
              for campo in re.findall(r'<input[^>]*type="search"[^>]*>', pagina.get_data(as_text=True))]
    assert len(campos) == 4
    assert all("aria-label=" in campo for campo in campos), campos
