"""Consultas de la tabla proposals para el registro de propuestas de los asociados.

Usa la conexión de la petición en curso (bd.py). Los nombres de tablas y columnas son anteriores a
la convención de nombres en español y no se cambian (ver docs/ARQUITECTURA.md § 5).
"""

from __future__ import annotations

import bd
from propuestas.servicio import Propuesta

INSERTAR_PROPUESTA = (
    "INSERT INTO proposals (cedula, nombre, capitulo, articulo, paragrafo, numeral, literal, pagina, "
    "referencia_texto, tipo_cambio, propuesta, consentimiento_at, created_at, justificacion, "
    "modalidad_propuesta, grupo_propuesta, statute_version_id) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def contar(cedula: str) -> int:
    """Propuestas registradas por la cédula, en todas las fechas."""
    return int(bd.fetchone("SELECT COUNT(*) AS total FROM proposals WHERE cedula = ?", (cedula,))["total"])


def contar_desde(cedula: str, desde: str) -> int:
    """Propuestas registradas por la cédula desde la fecha u hora ISO indicada (cuota diaria)."""
    fila = bd.fetchone(
        "SELECT COUNT(*) AS total FROM proposals WHERE cedula = ? AND created_at >= ?", (cedula, desde)
    )
    return int(fila["total"])


def insertar(propuesta: Propuesta, *, cedula: str, nombre: str, consentimiento_at: str, created_at: str,
             version_id: int | None) -> int:
    """Guarda la propuesta y devuelve su número."""
    return bd.insertar(INSERTAR_PROPUESTA, (
        cedula, nombre, propuesta.capitulo, propuesta.articulo, propuesta.paragrafo, propuesta.numeral,
        propuesta.literal, propuesta.pagina, propuesta.referencia_texto, propuesta.tipo_cambio, propuesta.texto,
        consentimiento_at, created_at, propuesta.justificacion, propuesta.modalidad, propuesta.grupo,
        version_id,
    ))


def es_del_asociado(propuesta_id: int, cedula: str) -> bool:
    return bd.fetchone("SELECT id FROM proposals WHERE id = ? AND cedula = ?", (propuesta_id, cedula)) is not None
