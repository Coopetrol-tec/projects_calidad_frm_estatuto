"""Consultas de los usuarios del panel (admin_users) y de sus enlaces de acceso (admin_password_tokens).

Usa bd.py. Las funciones que reciben conn trabajan fuera de una petición (arranque y comandos de
consola); las demás usan la conexión de la petición en curso.
"""

from __future__ import annotations

from typing import Any

import bd

_ANULAR_ENLACES = "UPDATE admin_password_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL"


# --- Usuarios --------------------------------------------------------------------------------

def usuario_por_correo(correo: str) -> Any:
    return bd.fetchone(
        "SELECT id, nombre, correo, rol, activo, password_hash FROM admin_users WHERE correo = ?", (correo,)
    )


def usuario_por_id(usuario_id: int) -> dict[str, Any] | None:
    fila = bd.fetchone(
        "SELECT id, nombre, correo, rol, activo, password_hash FROM admin_users WHERE id = ?", (usuario_id,)
    )
    return dict(fila) if fila else None


def listar_usuarios() -> list[Any]:
    """Usuarios del panel, activos primero, con una marca de si ya definieron su contraseña."""
    return bd.fetchall(
        "SELECT id, nombre, correo, rol, activo, created_at, last_login_at, "
        "CASE WHEN password_hash IS NULL THEN 0 ELSE 1 END AS tiene_clave "
        "FROM admin_users ORDER BY activo DESC, nombre"
    )


def crear_usuario(nombre: str, correo: str, rol: str, momento: str) -> int:
    """Usuario activo sin contraseña (la define con el enlace del correo). Devuelve su id."""
    try:
        return bd.insertar(
            "INSERT INTO admin_users (nombre, correo, rol, activo, created_at) VALUES (?, ?, ?, 1, ?)",
            (nombre, correo, rol, momento),
        )
    except Exception:
        bd.conexion().rollback()
        raise


def cambiar_rol(usuario_id: int, rol: str, momento: str) -> None:
    bd.execute("UPDATE admin_users SET rol = ?, updated_at = ? WHERE id = ?", (rol, momento, usuario_id))


def cambiar_activo(usuario_id: int, activo: bool, momento: str) -> None:
    """Activa o desactiva al usuario; al desactivarlo, sus enlaces pendientes dejan de servir."""
    conn = bd.conexion()
    try:
        bd.ejecutar_en(
            conn, "UPDATE admin_users SET activo = ?, updated_at = ? WHERE id = ?",
            (1 if activo else 0, momento, usuario_id),
        )
        if not activo:
            bd.ejecutar_en(conn, _ANULAR_ENLACES, (momento, usuario_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def registrar_ingreso(usuario_id: int, momento: str) -> None:
    bd.execute("UPDATE admin_users SET last_login_at = ? WHERE id = ?", (momento, usuario_id))


def sembrar_administradores(conn: Any, entradas: list[tuple[str, str]], rol: str, momento: str) -> tuple[int, int]:
    """Crea con el perfil indicado cada correo que aún no exista, sin confirmar.

    Devuelve (creados, administradores activos)."""
    creados = 0
    for nombre, correo in entradas:
        cur = bd.ejecutar_en(
            conn,
            "INSERT INTO admin_users (nombre, correo, rol, activo, created_at) VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT (correo) DO NOTHING",
            (nombre, correo, rol, momento),
        )
        creados += max(cur.rowcount, 0)
    fila = bd.ejecutar_en(
        conn, "SELECT COUNT(*) AS total FROM admin_users WHERE activo = 1 AND rol = ?", (rol,)
    ).fetchone()
    activos = int(fila["total"] if hasattr(fila, "keys") else fila[0])
    return creados, activos


def restablecer_administrador(correo: str, nombre: str, rol: str, password_hash: str, momento: str) -> int:
    """Acceso de emergencia por consola: deja el correo activo, con el perfil y la contraseña
    indicados, anula sus enlaces pendientes y lo registra en admin_audit. Devuelve el id."""
    conn = bd.conectar()
    try:
        existente = bd.ejecutar_en(conn, "SELECT id FROM admin_users WHERE correo = ?", (correo,)).fetchone()
        if existente:
            usuario_id = int(existente["id"])
            bd.ejecutar_en(
                conn,
                "UPDATE admin_users SET rol = ?, activo = 1, password_hash = ?, updated_at = ? WHERE id = ?",
                (rol, password_hash, momento, usuario_id),
            )
        else:
            usuario_id = bd.insertar_en(
                conn,
                "INSERT INTO admin_users (nombre, correo, rol, activo, password_hash, created_at) "
                "VALUES (?, ?, ?, 1, ?, ?)",
                (nombre, correo, rol, password_hash, momento),
            )
        bd.ejecutar_en(conn, _ANULAR_ENLACES, (momento, usuario_id))
        bd.ejecutar_en(
            conn,
            "INSERT INTO admin_audit (created_at, usuario_id, accion, detalle, ip) VALUES (?, ?, ?, ?, ?)",
            (momento, usuario_id, "restablecer_admin_consola", "acceso de emergencia", "consola"),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return usuario_id


# --- Enlaces de acceso -----------------------------------------------------------------------

def guardar_enlace(usuario_id: int, token_hash: str, motivo: str, vence: str, momento: str) -> None:
    bd.execute(
        "INSERT INTO admin_password_tokens (user_id, token_hash, motivo, expires_at, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (usuario_id, token_hash, motivo, vence, momento),
    )


def enlace_pendiente_por_hash(token_hash: str) -> Any:
    """Enlace sin usar, con los datos de su usuario, o None."""
    return bd.fetchone(
        "SELECT t.id AS token_id, t.user_id, t.motivo, t.expires_at, u.nombre, u.correo, u.activo "
        "FROM admin_password_tokens t JOIN admin_users u ON u.id = t.user_id "
        "WHERE t.token_hash = ? AND t.used_at IS NULL",
        (token_hash,),
    )


def enlace_pendiente_por_id(token_id: int) -> Any:
    return bd.fetchone(
        "SELECT t.id AS token_id, t.user_id, t.motivo, t.expires_at, u.nombre, u.correo, u.activo "
        "FROM admin_password_tokens t JOIN admin_users u ON u.id = t.user_id "
        "WHERE t.id = ? AND t.used_at IS NULL",
        (token_id,),
    )


def definir_clave_con_enlace(token_id: int, usuario_id: int, password_hash: str, momento: str) -> bool:
    """Marca el enlace como usado, anula los demás del usuario y guarda la contraseña, en una sola
    transacción. False si el enlace ya se había usado (dos envíos simultáneos: vale el primero)."""
    conn = bd.conexion()
    try:
        usado = bd.ejecutar_en(
            conn, "UPDATE admin_password_tokens SET used_at = ? WHERE id = ? AND used_at IS NULL", (momento, token_id)
        ).rowcount
        if usado != 1:
            conn.rollback()
            return False
        bd.ejecutar_en(conn, _ANULAR_ENLACES, (momento, usuario_id))
        bd.ejecutar_en(
            conn, "UPDATE admin_users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (password_hash, momento, usuario_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return True
