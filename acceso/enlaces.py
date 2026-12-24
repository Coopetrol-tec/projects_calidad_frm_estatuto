"""Enlaces de acceso por correo: crear la contraseña (activación) o restablecerla (recuperación).

Cada enlace sirve una sola vez y vence en TOKEN_VIGENCIA. En la base se guarda la huella del token,
nunca el token. El enlace se arma con PUBLIC_URL, nunca con el Host que envió el navegador.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from flask import current_app, request, url_for

import fechas
import notificaciones
from acceso import repositorio
from sesiones.tokens import hash_token

TOKEN_VIGENCIA = timedelta(hours=1)
MAX_TOKEN = 100
MENSAJE_RECUPERACION = (
    "Si el correo corresponde a un usuario activo del panel, en unos minutos recibirá un enlace "
    "para crear o restablecer su contraseña. El enlace vence en 1 hora y sirve una sola vez."
)

audit_log = logging.getLogger("estatutos.auditoria")


def url_publica_valida(valor: str) -> bool:
    """PUBLIC_URL absoluta (https:// o http://), sin parámetros ni fragmento."""
    try:
        partes = urlparse(valor)
    except ValueError:
        return False
    return partes.scheme in {"https", "http"} and bool(partes.netloc) and not partes.query and not partes.fragment


def emitir_token_clave(user_id: int, motivo: str) -> str:
    """Enlace nuevo de un solo uso, válido por TOKEN_VIGENCIA.

    Los enlaces anteriores siguen sirviendo hasta que venzan: así nadie puede anular el enlace
    de otra persona pidiendo uno nuevo con su correo. Al usar cualquiera, se anulan todos.
    """
    token = secrets.token_urlsafe(32)
    ahora = datetime.now().astimezone()
    repositorio.guardar_enlace(
        user_id, hash_token(token), motivo,
        vence=(ahora + TOKEN_VIGENCIA).isoformat(timespec="seconds"), momento=ahora.isoformat(timespec="seconds"),
    )
    return token


def _si_vigente(fila: Any) -> dict[str, Any] | None:
    if not fila or int(fila["activo"]) != 1:
        return None
    vence = fechas.como_fecha(fila["expires_at"])
    if vence is None or vence < datetime.now().astimezone():
        return None
    return dict(fila)


def token_vigente(token: str) -> dict[str, Any] | None:
    """Enlace sin usar ni vencer, de un usuario activo, o None."""
    if not token or len(token) > MAX_TOKEN:
        return None
    return _si_vigente(repositorio.enlace_pendiente_por_hash(hash_token(token)))


def token_vigente_por_id(token_id: Any) -> dict[str, Any] | None:
    if not isinstance(token_id, int):
        return None
    return _si_vigente(repositorio.enlace_pendiente_por_id(token_id))


def enlace_publico(endpoint: str, **values: Any) -> str:
    """URL absoluta armada con PUBLIC_URL (nunca con el Host que envió el navegador)."""
    base = current_app.config["PUBLIC_URL"]
    if not url_publica_valida(base):
        return ""
    path = url_for(endpoint, **values)
    root = request.script_root or ""
    if root and path.startswith(root):
        path = path[len(root):]
    return str(base + path)


def enlace_clave(token: str) -> str:
    """Enlace del correo. El token va en el fragmento (#t=...): el navegador no lo envía en la
    URL, así que no queda en los registros de acceso del proxy ni de la aplicación."""
    base = enlace_publico("admin_set_password")
    return f"{base}#t={token}" if base else ""


def _registrar_envio_acceso(user_id: int, motivo: str) -> Callable[[str, int, str | None], None]:
    def terminado(estado: str, intentos: int, error: str | None) -> None:
        registrar = audit_log.info if estado == "enviado" else audit_log.error
        registrar(
            "Correo de acceso usuario=%s motivo=%s estado=%s intentos=%s %s",
            user_id, motivo, estado, intentos, error or "",
        )
    return terminado


def enviar_enlace_clave(user: dict[str, Any], motivo: str, instancia: str) -> str:
    """Emite el enlace y lo envía por correo en segundo plano.

    instancia es cómo se nombra a quienes participan («Asociados» o «Empleados»). Devuelve "" si
    el envío quedó en curso, o el motivo por el que no se pudo enviar.
    """
    if not notificaciones.correo_configurado():
        return "el envío de correo no está configurado en este servidor (EMAIL_HOST / DEFAULT_FROM_EMAIL)"
    if not url_publica_valida(current_app.config["PUBLIC_URL"]):
        return "falta PUBLIC_URL en la configuración del servidor"
    token = emitir_token_clave(user["id"], motivo)
    mensaje = notificaciones.construir_mensaje_acceso(
        destino=user["correo"],
        nombre=user["nombre"],
        enlace=enlace_clave(token),
        motivo=motivo,
        app_name=current_app.config["APP_NAME"],
        instancia=instancia,
        horas_vigencia=int(TOKEN_VIGENCIA.total_seconds() // 3600),
    )
    notificaciones.enviar_en_segundo_plano(mensaje, _registrar_envio_acceso(user["id"], motivo))
    audit_log.info("Enlace de acceso emitido usuario=%s motivo=%s", user["id"], motivo)
    return ""
