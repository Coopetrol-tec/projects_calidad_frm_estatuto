"""Fechas que se guardan y se muestran: ISO 8601 con la zona horaria del servidor.

Sin Flask ni base de datos: lo usan app.py (también como filtro «fecha» de las plantillas) y la
exportación de propuestas a Excel.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any


def ahora() -> str:
    """Fecha y hora actuales en ISO 8601 con la zona del servidor (2026-12-24T10:30:00-05:00)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def como_fecha(texto: Any) -> datetime | None:
    """Fecha guardada → datetime con zona. Las fechas sin zona (anteriores a la migración 3 o de
    admin_audit) se interpretan como hora local del servidor. Lanza ValueError si no es una fecha."""
    if not texto:
        return None
    valor = texto if isinstance(texto, datetime) else datetime.fromisoformat(str(texto))
    return valor if valor.tzinfo else valor.astimezone()


def fecha_legible(texto: Any, segundos: bool = False) -> str:
    """Fecha para mostrar en pantalla o en Excel, en hora local: 2026-12-24 10:30."""
    try:
        valor = como_fecha(texto)
    except ValueError:
        return str(texto)
    if valor is None:
        return ""
    return valor.astimezone().strftime("%Y-%m-%d %H:%M:%S" if segundos else "%Y-%m-%d %H:%M")
