"""Usuarios del panel: administradores iniciales y verificación del ingreso con correo y contraseña."""

from __future__ import annotations

import logging
import re
from typing import Any

import bd
import fechas
import notificaciones
from acceso import repositorio
from acceso.claves import clave_coincide
from sesiones.panel import ROL_ADMIN, ROLES

audit_log = logging.getLogger("estatutos.auditoria")


def parse_admin_iniciales(texto: str | None) -> list[tuple[str, str]]:
    """ADMIN_INICIALES="Nombre <correo>; Nombre <correo>" → [(nombre, correo)].

    Los nombres y correos de los administradores no van en el código (el repositorio es
    público): se definen en el .env de cada servidor.
    """
    resultado: list[tuple[str, str]] = []
    for posicion, parte in enumerate(re.split(r"[;\n]", texto or ""), start=1):
        parte = parte.strip()
        if not parte:
            continue
        coincidencia = re.fullmatch(r"(.*?)<([^<>]+)>", parte)
        nombre, correo = (coincidencia.group(1), coincidencia.group(2)) if coincidencia else ("", parte)
        correo = notificaciones.normalizar_correo(correo)
        if not correo:
            audit_log.error("ADMIN_INICIALES: la entrada %s no tiene un correo válido; se omite.", posicion)
            continue
        nombre = " ".join(nombre.split())[:120] or correo.split("@", 1)[0]
        if correo not in {c for _, c in resultado}:
            resultado.append((nombre, correo))
    return resultado


def seed_admin_users(entradas: list[tuple[str, str]], conn: Any = None) -> int:
    """Crea como Administrador cada correo que aún no exista. Devuelve cuántos creó.

    Un usuario ya existente no se toca: los cambios hechos en el panel (rol, desactivación)
    se respetan aunque el correo siga en ADMIN_INICIALES.
    """
    propia = conn is None
    conn = conn or bd.conectar()
    try:
        creados, activos = repositorio.sembrar_administradores(conn, entradas, ROL_ADMIN, fechas.ahora())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if propia:
            conn.close()
    if creados:
        audit_log.info("Administradores iniciales creados=%s", creados)
    if not activos:
        audit_log.warning(
            "No hay administradores activos: defina ADMIN_INICIALES en el .env o use "
            "'python -m flask --app app restablecer-admin <correo>'."
        )
    return creados


def usuario_que_ingresa(correo: str, clave: str) -> dict[str, Any] | None:
    """Usuario activo, con perfil válido, cuyo correo y contraseña coinciden; si no, None.

    Siempre se compara una contraseña, exista o no el correo: la respuesta tarda lo mismo."""
    fila = repositorio.usuario_por_correo(correo) if correo else None
    if not clave_coincide(fila["password_hash"] if fila else None, clave) or fila is None:
        return None
    if int(fila["activo"]) != 1 or fila["rol"] not in ROLES:
        return None
    return dict(fila)
