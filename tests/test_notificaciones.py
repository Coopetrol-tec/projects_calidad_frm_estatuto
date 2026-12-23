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
