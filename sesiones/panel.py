"""Sesión del panel: perfiles, usuario en sesión y control de acceso por perfil.

El usuario se lee de la base en cada petición: si lo desactivan, le cambian el perfil o cambia su
contraseña, el efecto es inmediato.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from typing import Any

from flask import flash, g, redirect, request, session, url_for
from werkzeug.wrappers import Response

import bd

ROL_ADMIN = "admin"
ROL_COMISION = "comision"
ROLES = {ROL_ADMIN: "Administrador", ROL_COMISION: "Comisión"}

audit_log = logging.getLogger("estatutos.auditoria")


def huella_sesion(password_hash: str) -> str:
    """Cambia con la contraseña: al cambiarla, las sesiones abiertas con la anterior dejan de valer."""
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:32]


def iniciar_sesion_admin(usuario_id: int, password_hash: str) -> None:
    """Sesión nueva al autenticarse (evita fijación de sesión)."""
    session.clear()
    session["admin_uid"] = usuario_id
    session["admin_auth"] = huella_sesion(password_hash)
    session.permanent = True
    g.pop("admin_user", None)


def _sesion_valida(fila: Any, huella: str) -> bool:
    return bool(
        fila and int(fila["activo"]) == 1 and fila["password_hash"] and fila["rol"] in ROLES
        and secrets.compare_digest(huella, huella_sesion(fila["password_hash"]))
    )


def current_admin() -> dict[str, Any] | None:
    """Usuario del panel en sesión ({id, nombre, correo, rol}) o None."""
    if "admin_user" in g:
        return g.admin_user
    user = None
    uid = session.get("admin_uid")
    if uid:
        fila = bd.fetchone(
            "SELECT id, nombre, correo, rol, activo, password_hash FROM admin_users WHERE id = ?", (uid,)
        )
        if _sesion_valida(fila, session.get("admin_auth") or ""):
            user = {clave: fila[clave] for clave in ("id", "nombre", "correo", "rol")}
        else:
            session.pop("admin_uid", None)
            session.pop("admin_auth", None)
    g.admin_user = user
    return user


def admin_en_sesion() -> dict[str, Any]:
    """Usuario del panel en una ruta ya protegida con admin_guard."""
    user = current_admin()
    if user is None:
        raise RuntimeError("Ruta del panel sin admin_guard: no hay usuario en sesión.")
    return user


def admin_landing(rol: str) -> str:
    """Primera pantalla de cada perfil: la Comisión solo trabaja en Propuestas."""
    return url_for("admin_dashboard") if rol == ROL_ADMIN else url_for("admin_proposals")


def admin_guard(*roles: str) -> Response | None:
    """None si el usuario en sesión tiene uno de los perfiles; si no, la redirección que corresponda.

    Sin perfiles explícitos solo entra el Administrador.
    """
    user = current_admin()
    if not user:
        return redirect(url_for("admin_login"))
    if user["rol"] not in (roles or (ROL_ADMIN,)):
        audit_log.warning("Acceso denegado por rol usuario=%s rol=%s ruta=%s", user["id"], user["rol"], request.path)
        flash("Su perfil no tiene acceso a esa sección.", "error")
        return redirect(admin_landing(user["rol"]))
    return None
