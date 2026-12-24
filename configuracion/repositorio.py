"""Consultas de la tabla settings (ajustes del panel)."""

from __future__ import annotations

from collections.abc import Mapping

import bd
from configuracion.ajustes import DEFAULT_SETTINGS, con_valores_iniciales

_GUARDAR = (
    "INSERT INTO settings(key, value) VALUES (?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
)


def get_settings() -> dict[str, str]:
    """Ajustes vigentes: los guardados y, de los que falten, el valor inicial."""
    filas = bd.fetchall("SELECT key, value FROM settings")
    return con_valores_iniciales({fila["key"]: fila["value"] for fila in filas})


def guardar_ajustes(valores: Mapping[str, str]) -> None:
    """Guarda todos los valores en una sola transacción."""
    conn = bd.conexion()
    try:
        for clave, valor in valores.items():
            bd.ejecutar_en(conn, _GUARDAR, (clave, valor))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def sembrar_ajustes_iniciales() -> None:
    """Al arrancar: crea los ajustes que aún no existen, sin cambiar los que el panel ya guardó."""
    conn = bd.conectar()
    try:
        for clave, valor in DEFAULT_SETTINGS.items():
            bd.ejecutar_en(
                conn, "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING", (clave, valor)
            )
        conn.commit()
    finally:
        conn.close()
