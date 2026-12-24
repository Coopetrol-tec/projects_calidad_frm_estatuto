"""Pista de auditoría: registro «estatutos.auditoria» de la aplicación y tabla admin_audit.

admin_audit solo admite inserciones (ver migraciones.py) y no guarda datos personales de los
asociados: quién hizo qué, cuándo y desde qué IP.
"""

from __future__ import annotations

import logging
from typing import Any

from flask import request

import bd
import fechas
from sesiones.panel import current_admin

audit_log = logging.getLogger("estatutos.auditoria")


def client_ip() -> str:
    """IP del cliente. Detrás del proxy, ProxyFix ya la tomó de X-Forwarded-For."""
    return request.remote_addr or "desconocida"


def registrar_accion(accion: str, detalle: str = "", usuario_id: Any = None, ip: str | None = None) -> None:
    """Guarda la acción en admin_audit (solo inserción). Sin datos personales de asociados.

    Si falla, la acción ya hecha no se revierte: queda el error en el log de la aplicación.
    """
    if usuario_id is None:
        usuario = current_admin()
        usuario_id = usuario["id"] if usuario else None
    try:
        bd.execute(
            "INSERT INTO admin_audit (created_at, usuario_id, accion, detalle, ip) VALUES (?, ?, ?, ?, ?)",
            (fechas.ahora(), usuario_id, accion, str(detalle)[:1000], ip if ip is not None else client_ip()),
        )
    except Exception:
        bd.conexion().rollback()
        audit_log.exception("No fue posible registrar la acción %s en admin_audit", accion)
