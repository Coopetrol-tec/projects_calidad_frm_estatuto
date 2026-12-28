"""Notificaciones por correo electrónico.

Dos canales, cada uno con su sección de variables del entorno (.env / .env.qa / .env.production):

- "aplicacion" (EMAIL_*): la confirmación al asociado al finalizar el registro y su reintento.
- "usuarios" (MAIL_*): las cuentas del panel, es decir, los enlaces para crear o restablecer la
  contraseña. Si MAIL_HOST está vacío, este canal usa la misma sección EMAIL_*.

El envío se hace en un hilo aparte para que la petición nunca quede esperando al servidor de correo.
"""

import logging
import os
import re
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from html import escape
from typing import Any, Literal

log = logging.getLogger("estatutos.notificaciones")

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
MAX_CORREO = 254
REINTENTOS = (0, 10, 60)  # segundos de espera antes de cada intento
SMTP_TIMEOUT = 20

Canal = Literal["aplicacion", "usuarios"]
# MAIL_ENCRYPTION (como en Laravel): tls = STARTTLS, salvo en el puerto 465, que es TLS implícito.
CIFRADOS_MAIL = {"": "", "null": "", "none": "", "tls": "tls", "starttls": "tls", "ssl": "ssl", "smtps": "ssl"}
_SIN_TLS = {
    "EMAIL": "EMAIL_HOST_USER y EMAIL_HOST_PASSWORD requieren EMAIL_USE_TLS=true o EMAIL_USE_SSL=true",
    "MAIL": "MAIL_USERNAME y MAIL_PASSWORD requieren MAIL_ENCRYPTION=tls o MAIL_ENCRYPTION=ssl",
}


def _env(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env(name)
    if not value:
        return default
    return value.lower() in {"1", "true", "yes", "si", "sí", "on"}


def _seccion_aplicacion() -> dict[str, Any]:
    port_raw = _env("EMAIL_PORT")
    use_ssl = _env_bool("EMAIL_USE_SSL")
    return {
        "seccion": "EMAIL",
        "host": _env("EMAIL_HOST"),
        "port": int(port_raw) if port_raw.isdigit() else (465 if use_ssl else 587),
        "user": _env("EMAIL_HOST_USER"),
        "password": _env("EMAIL_HOST_PASSWORD"),
        "use_tls": _env_bool("EMAIL_USE_TLS"),
        "use_ssl": use_ssl,
        "from": _env("DEFAULT_FROM_EMAIL") or _env("EMAIL_HOST_USER"),
    }


def _seccion_usuarios() -> dict[str, Any]:
    cifrado = CIFRADOS_MAIL.get(_env("MAIL_ENCRYPTION").lower())  # None si no se reconoce
    port_raw = _env("MAIL_PORT")
    port = int(port_raw) if port_raw.isdigit() else (465 if cifrado == "ssl" else 587)
    use_ssl = cifrado == "ssl" or (cifrado == "tls" and port == 465)
    direccion = _env("MAIL_FROM_ADDRESS") or _env("MAIL_USERNAME")
    nombre = _env("MAIL_FROM_NAME")
    return {
        "seccion": "MAIL",
        "host": _env("MAIL_HOST"),
        "port": port,
        "user": _env("MAIL_USERNAME"),
        "password": _env("MAIL_PASSWORD"),
        "use_tls": cifrado == "tls" and not use_ssl,
        "use_ssl": use_ssl,
        "from": formataddr((nombre, direccion)) if nombre and direccion else direccion,
    }


def configuracion(canal: Canal = "aplicacion") -> dict[str, Any]:
    """Servidor y remitente del canal. "usuarios" usa la sección MAIL_* si tiene MAIL_HOST; si no,
    la misma de la aplicación (EMAIL_*), como antes de existir la sección."""
    if canal == "usuarios" and _env("MAIL_HOST"):
        return _seccion_usuarios()
    return _seccion_aplicacion()


def correo_configurado(canal: Canal = "aplicacion") -> bool:
    cfg = configuracion(canal)
    return bool(cfg["host"] and cfg["from"])


CANALES: tuple[Canal, ...] = ("aplicacion", "usuarios")


def resumen_configuracion() -> str:
    """Qué sección y servidor usa cada canal, sin usuario ni contraseña (registro de arranque)."""
    partes = []
    for canal in CANALES:
        cfg = configuracion(canal)
        servidor = f"{cfg['host']}:{cfg['port']}" if correo_configurado(canal) else "sin configurar"
        partes.append(f"{canal}={cfg['seccion']}_* {servidor}")
    return " | ".join(partes)


def _error_seccion_usuarios() -> str:
    mailer = _env("MAIL_MAILER").lower()
    if mailer not in ("", "smtp"):
        return f"MAIL_MAILER solo admite smtp (valor recibido: {mailer!r})."
    cifrado = _env("MAIL_ENCRYPTION").lower()
    if cifrado not in CIFRADOS_MAIL:
        return f"MAIL_ENCRYPTION debe ser tls, ssl o vacío (valor recibido: {cifrado!r})."
    puerto = _env("MAIL_PORT")
    if puerto and not puerto.isdigit():
        return f"MAIL_PORT debe ser un número entero (valor recibido: {puerto!r})."
    cfg = _seccion_usuarios()
    if not normalizar_correo(parseaddr(cfg["from"])[1]):
        return ("MAIL_HOST está definido pero falta MAIL_FROM_ADDRESS (remitente de los correos de acceso "
                "al panel) o no es un correo válido.")
    if cfg["user"] and cfg["password"] and not (cfg["use_tls"] or cfg["use_ssl"]):
        return f"{_SIN_TLS['MAIL']}: la contraseña del buzón viajaría sin cifrar."
    return ""


def validar_configuracion() -> None:
    """Detiene el arranque si la sección MAIL_* tiene MAIL_HOST pero no se puede usar. Al desplegar,
    el script prueba `import app` antes de reemplazar el contenedor: el error se ve ahí."""
    error = _error_seccion_usuarios() if _env("MAIL_HOST") else ""
    if error:
        raise RuntimeError(error)


def normalizar_correo(value) -> str:
    """Devuelve el correo en minúsculas si es válido; cadena vacía si no."""
    text = str(value or "").strip().strip("<>").strip().lower()
    if not text or len(text) > MAX_CORREO or not EMAIL_RE.match(text):
        return ""
    return text


def enmascarar_correo(correo: str) -> str:
    """j***@dominio.com: se muestra en pantalla y en registros sin exponer el dato completo."""
    if not correo or "@" not in correo:
        return ""
    usuario, dominio = correo.split("@", 1)
    return f"{usuario[:1]}***@{dominio}"


def _referencia(p) -> str:
    partes = []
    for campo, etiqueta in (
        ("capitulo", "Capítulo"),
        ("articulo", "Artículo"),
        ("paragrafo", "Parágrafo"),
        ("numeral", "Numeral"),
        ("literal", "Literal"),
    ):
        valor = (p.get(campo) or "").strip()
        if valor:
            partes.append(valor if valor.lower().startswith(etiqueta.lower()) else f"{etiqueta} {valor}")
    return " · ".join(partes) or "—"


def _fecha(valor: str) -> str:
    # created_at se guarda como ISO 'YYYY-MM-DDTHH:MM:SS'.
    texto = (valor or "").replace("T", " ")
    if re.match(r"^\d{4}-\d{2}-\d{2}", texto):
        return f"{texto[8:10]}/{texto[5:7]}/{texto[0:4]}{texto[10:16]}"
    return texto


def construir_mensaje(destino: str, nombre: str, propuestas, app_name: str) -> EmailMessage:
    cfg = configuracion()
    total = len(propuestas)
    plural = total != 1
    asunto = (
        "Confirmación: registro exitoso de su"
        + (" reforma" if not plural else "s reformas")
        + " al Estatuto - COOPETROL"
    )
    agradecimiento = (
        "Reciba nuestro más sincero agradecimiento por participar en el proceso de reforma "
        "al Estatuto de COOPETROL. Su interés, compromiso y aportes contribuyen al "
        "crecimiento y fortalecimiento de nuestra cooperativa."
    )
    confirmacion = (
        "Le confirmamos que sus propuestas fueron registradas exitosamente."
        if plural else
        "Le confirmamos que su propuesta fue registrada exitosamente."
    )
    cierre = (
        "Gracias por ser protagonista de este proceso y ayudarnos a construir juntos "
        "una mejor cooperativa."
    )
    pie = "Este es un mensaje automático; por favor no responda a este correo."

    # Texto plano
    lineas = [f"Apreciado(a) {nombre}:", "", agradecimiento, "", confirmacion, ""]
    for p in propuestas:
        lineas.append(
            f"- Registro #{p['id']} | {_referencia(p)} | {p.get('tipo_cambio') or ''} | {_fecha(p.get('created_at'))}"
        )
    lineas += ["", cierre, "", "Atentamente,", "Comisión de reforma de estatutos y actualización del código de buen gobierno de COOPETROL", "", pie]
    texto = "\n".join(lineas)

    # HTML (todos los datos se escapan)
    filas = "".join(
        "<tr>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb'>#{escape(str(p['id']))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb'>{escape(_referencia(p))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb'>{escape(p.get('tipo_cambio') or '')}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb;white-space:nowrap'>{escape(_fecha(p.get('created_at')))}</td>"
        "</tr>"
        for p in propuestas
    )
    html = f"""<!doctype html>
<html lang="es"><body style="margin:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#1f2937">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="padding:24px 12px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border-radius:8px;overflow:hidden">
<tr><td style="background:#0B8F3A;color:#ffffff;padding:20px 24px;font-size:18px;font-weight:bold">{escape(app_name)}</td></tr>
<tr><td style="padding:24px">
<p style="margin:0 0 12px">Apreciado(a) <strong>{escape(nombre)}</strong>:</p>
<p style="margin:0 0 12px">{escape(agradecimiento)}</p>
<p style="margin:0 0 16px">{escape(confirmacion)}</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;font-size:14px">
<tr style="background:#f0fdf4;text-align:left">
<th style="padding:8px">Registro</th><th style="padding:8px">Apartado</th><th style="padding:8px">Tipo</th><th style="padding:8px">Fecha</th>
</tr>
{filas}
</table>
<p style="margin:16px 0 0;padding:12px;background:#f9fafb;border-left:4px solid #0B8F3A">{escape(cierre)}</p>
<p style="margin:20px 0 0">Atentamente,<br><strong>Comisión de reforma de estatutos y actualización del código de buen gobierno de COOPETROL</strong></p>
</td></tr>
<tr><td style="padding:12px 24px;background:#f9fafb;color:#6b7280;font-size:12px">{escape(pie)}</td></tr>
</table>
</td></tr></table>
</body></html>"""

    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = cfg["from"]
    msg["To"] = destino
    msg["Date"] = formatdate(localtime=True)
    dominio = parseaddr(cfg["from"])[1].split("@")[-1] or None
    msg["Message-ID"] = make_msgid(domain=dominio)
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")
    return msg


def construir_mensaje_acceso(destino, nombre, enlace, motivo, app_name, instancia, horas_vigencia=1) -> EmailMessage:
    """Enlace de un solo uso para crear (motivo="activacion") o restablecer la contraseña del panel."""
    cfg = configuracion("usuarios")
    primera_vez = motivo == "activacion"
    accion = "crear" if primera_vez else "restablecer"
    panel = f"panel de administración de {app_name} ({instancia})"
    asunto = f"{'Cree' if primera_vez else 'Restablezca'} su contraseña del panel de administración - COOPETROL"
    intro = (
        f"Se le habilitó el acceso al {panel}. Para ingresar, primero cree su contraseña."
        if primera_vez else
        f"Recibimos una solicitud para restablecer su contraseña del {panel}."
    )
    vigencia = (
        f"El enlace vence en {horas_vigencia} hora{'s' if horas_vigencia != 1 else ''} y sirve una sola vez. "
        "Si vence, solicite uno nuevo desde la pantalla de ingreso con la opción "
        "«¿Primer ingreso u olvidó su contraseña?»."
    )
    aviso = (
        "Si usted no solicitó este correo, ignórelo: su contraseña no cambia mientras no use el enlace."
    )
    pie = "Este es un mensaje automático; por favor no responda a este correo."

    texto = "\n".join([
        f"Hola, {nombre}:", "", intro, "", f"Para {accion} su contraseña abra este enlace:", enlace, "",
        vigencia, "", aviso, "", pie,
    ])
    html = f"""<!doctype html>
<html lang="es"><body style="margin:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#1f2937">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="padding:24px 12px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border-radius:8px;overflow:hidden">
<tr><td style="background:#0B8F3A;color:#ffffff;padding:20px 24px;font-size:18px;font-weight:bold">{escape(app_name)} · {escape(instancia)}</td></tr>
<tr><td style="padding:24px">
<p style="margin:0 0 12px">Hola, <strong>{escape(nombre)}</strong>:</p>
<p style="margin:0 0 20px">{escape(intro)}</p>
<p style="margin:0 0 20px;text-align:center"><a href="{escape(enlace, quote=True)}" style="display:inline-block;background:#0B8F3A;color:#ffffff;text-decoration:none;font-weight:bold;padding:12px 22px;border-radius:8px">{escape(accion.capitalize())} contraseña</a></p>
<p style="margin:0 0 12px;font-size:13px;color:#4b5563">Si el botón no funciona, copie esta dirección en su navegador:<br><span style="word-break:break-all">{escape(enlace)}</span></p>
<p style="margin:0 0 12px">{escape(vigencia)}</p>
<p style="margin:0;padding:12px;background:#f9fafb;border-left:4px solid #0B8F3A">{escape(aviso)}</p>
</td></tr>
<tr><td style="padding:12px 24px;background:#f9fafb;color:#6b7280;font-size:12px">{escape(pie)}</td></tr>
</table>
</td></tr></table>
</body></html>"""

    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = cfg["from"]
    msg["To"] = destino
    msg["Date"] = formatdate(localtime=True)
    dominio = parseaddr(cfg["from"])[1].split("@")[-1] or None
    msg["Message-ID"] = make_msgid(domain=dominio)
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")
    return msg


class CorreoSinTLS(RuntimeError):
    pass


def enviar(msg: EmailMessage, canal: Canal = "aplicacion") -> None:
    cfg = configuracion(canal)
    if cfg["user"] and cfg["password"] and not (cfg["use_tls"] or cfg["use_ssl"]):
        # La contraseña del buzón viajaría sin cifrar: no se envía.
        raise CorreoSinTLS(_SIN_TLS[cfg["seccion"]])
    contexto = ssl.create_default_context()
    servidor: smtplib.SMTP
    if cfg["use_ssl"]:
        servidor = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=SMTP_TIMEOUT, context=contexto)
    else:
        servidor = smtplib.SMTP(cfg["host"], cfg["port"], timeout=SMTP_TIMEOUT)
    with servidor:
        if cfg["use_tls"] and not cfg["use_ssl"]:
            servidor.starttls(context=contexto)
        if cfg["user"] and cfg["password"]:
            servidor.login(cfg["user"], cfg["password"])
        servidor.send_message(msg)


_CORREO_EN_TEXTO = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def limpiar_error(exc: Exception) -> str:
    """Texto del error apto para guardar: los servidores SMTP incluyen el destinatario completo
    (p. ej. SMTPRecipientsRefused), que se enmascara como en el resto de registros."""
    texto = f"{type(exc).__name__}: {exc}"
    return _CORREO_EN_TEXTO.sub(lambda m: enmascarar_correo(m.group(0)), texto)[:500]


def enviar_en_segundo_plano(msg: EmailMessage, al_terminar, canal: Canal = "aplicacion") -> None:
    """Envía con reintentos en un hilo daemon.

    al_terminar(estado, intentos, error) se invoca al final con estado
    'enviado' o 'error' para registrar el resultado.
    """

    def tarea():
        ultimo_error = ""
        for intento, espera in enumerate(REINTENTOS, start=1):
            if espera:
                time.sleep(espera)
            try:
                enviar(msg, canal)
                al_terminar("enviado", intento, "")
                return
            except Exception as exc:  # noqa: BLE001 - se registra y se reintenta
                ultimo_error = limpiar_error(exc)
                log.warning(
                    "Fallo enviando notificación intento=%s destino=%s error=%s",
                    intento, enmascarar_correo(str(msg["To"])), ultimo_error,
                )
        al_terminar("error", len(REINTENTOS), ultimo_error)

    threading.Thread(target=tarea, name="notificacion-correo", daemon=True).start()
