"""Envío de correo: TLS obligatorio con credenciales y errores sin destinatarios completos."""
import smtplib

import pytest

import notificaciones


def test_el_error_smtp_no_guarda_el_destinatario_completo():
    exc = smtplib.SMTPRecipientsRefused({"ana.perez@ejemplo.com": (550, b"5.1.1 <ana.perez@ejemplo.com> unknown")})
    texto = notificaciones.limpiar_error(exc)
    assert "ana.perez@ejemplo.com" not in texto
    assert "a***@ejemplo.com" in texto and texto.startswith("SMTPRecipientsRefused")


def test_no_envia_credenciales_sin_tls(monkeypatch):
    monkeypatch.setenv("EMAIL_HOST_USER", "buzon@ejemplo.com")
    monkeypatch.setenv("EMAIL_HOST_PASSWORD", "secreto")
    monkeypatch.setenv("EMAIL_USE_TLS", "false")
    monkeypatch.setenv("EMAIL_USE_SSL", "false")

    def no_debe_conectar(*args, **kwargs):
        raise AssertionError("no debe abrir la conexión SMTP")

    monkeypatch.setattr(smtplib, "SMTP", no_debe_conectar)
    with pytest.raises(notificaciones.CorreoSinTLS):
        notificaciones.enviar(notificaciones.EmailMessage())


# --- Dos secciones: EMAIL_* (aplicación) y MAIL_* (cuentas del panel) -------------

MAIL_VARIABLES = ("MAIL_MAILER", "MAIL_HOST", "MAIL_PORT", "MAIL_USERNAME", "MAIL_PASSWORD",
                  "MAIL_ENCRYPTION", "MAIL_FROM_ADDRESS", "MAIL_FROM_NAME")


@pytest.fixture
def mail(monkeypatch):
    """Fija la sección MAIL_*; las variables no indicadas quedan sin definir."""
    def fijar(**valores):
        for nombre in MAIL_VARIABLES:
            monkeypatch.delenv(nombre, raising=False)
        for nombre, valor in valores.items():
            monkeypatch.setenv(nombre, valor)
    return fijar


def test_sin_mail_host_los_usuarios_usan_la_seccion_email(mail):
    mail(MAIL_MAILER="smtp", MAIL_ENCRYPTION="tls", MAIL_PORT="587")  # plantilla sin servidor
    assert notificaciones.configuracion("usuarios") == notificaciones.configuracion("aplicacion")
    assert notificaciones.configuracion("usuarios")["seccion"] == "EMAIL"
    notificaciones.validar_configuracion()  # sin MAIL_HOST no se valida la sección


def test_con_mail_host_los_usuarios_usan_la_seccion_mail(mail):
    mail(MAIL_MAILER="smtp", MAIL_HOST="smtp.cuentas.ejemplo", MAIL_PORT="587", MAIL_USERNAME="buzon@ejemplo.com",
         MAIL_PASSWORD="secreto", MAIL_ENCRYPTION="tls", MAIL_FROM_ADDRESS="cuentas@ejemplo.com",
         MAIL_FROM_NAME="COOPETROL Estatutos")
    cfg = notificaciones.configuracion("usuarios")
    assert cfg == {
        "seccion": "MAIL", "host": "smtp.cuentas.ejemplo", "port": 587, "user": "buzon@ejemplo.com",
        "password": "secreto", "use_tls": True, "use_ssl": False,
        "from": "COOPETROL Estatutos <cuentas@ejemplo.com>",
    }
    # La aplicación sigue con EMAIL_*.
    assert notificaciones.configuracion("aplicacion")["seccion"] == "EMAIL"
    assert notificaciones.configuracion()["host"] == "127.0.0.1"
    notificaciones.validar_configuracion()
    resumen = notificaciones.resumen_configuracion()
    assert "aplicacion=EMAIL_* 127.0.0.1:" in resumen and "usuarios=MAIL_* smtp.cuentas.ejemplo:587" in resumen
    assert "secreto" not in resumen and "buzon@" not in resumen


@pytest.mark.parametrize("cifrado,puerto,tls,ssl_,puerto_final", [
    ("tls", "587", True, False, 587),
    ("TLS", "", True, False, 587),
    ("tls", "465", False, True, 465),   # como en Laravel: tls en el 465 es TLS implícito
    ("ssl", "", False, True, 465),
    ("ssl", "2465", False, True, 2465),
    ("", "25", False, False, 25),
    ("null", "", False, False, 587),
])
def test_cifrado_de_la_seccion_mail(mail, cifrado, puerto, tls, ssl_, puerto_final):
    mail(MAIL_HOST="smtp.ejemplo", MAIL_PORT=puerto, MAIL_ENCRYPTION=cifrado, MAIL_FROM_ADDRESS="a@ejemplo.com")
    cfg = notificaciones.configuracion("usuarios")
    assert (cfg["use_tls"], cfg["use_ssl"], cfg["port"]) == (tls, ssl_, puerto_final)


def test_remitente_de_la_seccion_mail(mail):
    mail(MAIL_HOST="smtp.ejemplo", MAIL_USERNAME="buzon@ejemplo.com")
    assert notificaciones.configuracion("usuarios")["from"] == "buzon@ejemplo.com"
    mail(MAIL_HOST="smtp.ejemplo", MAIL_FROM_ADDRESS="cuentas@ejemplo.com", MAIL_FROM_NAME="Comisión, Estatutos")
    remitente = notificaciones.configuracion("usuarios")["from"]
    msg = notificaciones.construir_mensaje_acceso(
        "x@ejemplo.com", "X", "https://e/admin/clave#t=1", "recuperacion", "App", "Asociados")
    assert msg["From"].addresses[0].display_name == "Comisión, Estatutos"
    assert msg["From"].addresses[0].addr_spec == "cuentas@ejemplo.com"
    assert remitente.endswith("<cuentas@ejemplo.com>")


@pytest.mark.parametrize("valores,mensaje", [
    ({"MAIL_MAILER": "log"}, "MAIL_MAILER solo admite smtp"),
    ({"MAIL_ENCRYPTION": "starttls-o-no"}, "MAIL_ENCRYPTION debe ser tls, ssl o vacío"),
    ({"MAIL_PORT": "587a"}, "MAIL_PORT debe ser un número entero"),
    ({"MAIL_FROM_ADDRESS": ""}, "falta MAIL_FROM_ADDRESS"),
    ({"MAIL_FROM_ADDRESS": "no-es-correo"}, "falta MAIL_FROM_ADDRESS"),
    ({"MAIL_USERNAME": "buzon@ejemplo.com", "MAIL_PASSWORD": "secreto", "MAIL_ENCRYPTION": ""},
     "MAIL_USERNAME y MAIL_PASSWORD requieren MAIL_ENCRYPTION"),
])
def test_la_seccion_mail_mal_configurada_impide_arrancar(mail, valores, mensaje):
    base = {"MAIL_MAILER": "smtp", "MAIL_HOST": "smtp.ejemplo", "MAIL_ENCRYPTION": "tls",
            "MAIL_FROM_ADDRESS": "cuentas@ejemplo.com"}
    mail(**{**base, **valores})
    with pytest.raises(RuntimeError, match=mensaje) as error:
        notificaciones.validar_configuracion()
    assert "secreto" not in str(error.value)


def test_la_seccion_mail_no_envia_credenciales_sin_cifrado(mail, monkeypatch):
    mail(MAIL_HOST="smtp.ejemplo", MAIL_USERNAME="buzon@ejemplo.com", MAIL_PASSWORD="secreto",
         MAIL_FROM_ADDRESS="cuentas@ejemplo.com")

    def no_debe_conectar(*args, **kwargs):
        raise AssertionError("no debe abrir la conexión SMTP")

    monkeypatch.setattr(smtplib, "SMTP", no_debe_conectar)
    with pytest.raises(notificaciones.CorreoSinTLS, match="MAIL_ENCRYPTION"):
        notificaciones.enviar(notificaciones.EmailMessage(), "usuarios")
