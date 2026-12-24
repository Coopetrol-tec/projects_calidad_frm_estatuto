"""Ajustes que el Administrador cambia en el panel: enlaces de admisión y de tratamiento de datos,
y título del Estatuto. Funciones puras: no usan Flask ni la base de datos."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

DEFAULT_SETTINGS = {
    "admission_url": "https://www.coopetrol.coop/admision-virtual/",
    "privacy_url": "https://www.coopetrol.coop/wp-content/uploads/2024/09/Manual_de_Politicas_y_Procedimientos_para_el_Tratamiento_de_Datos_Personales_WEB.pdf",
    "statute_title": "Estatuto Coopetrol",
}
CAMPOS_ENLACE = ("admission_url", "privacy_url")
MAX_ENLACE = 500
MAX_TITULO_ESTATUTO = 200


def safe_external_url(value: str) -> bool:
    """Solo enlaces https:// (o http://) absolutos; evita javascript:, data:, etc."""
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return parsed.scheme in {"https", "http"} and bool(parsed.netloc) and len(value) <= MAX_ENLACE


def con_valores_iniciales(guardados: Mapping[str, str]) -> dict[str, str]:
    """Ajustes guardados, completados con los valores iniciales de los que falten."""
    return {**DEFAULT_SETTINGS, **guardados}


def validar_ajustes(formulario: Mapping[str, Any]) -> tuple[dict[str, str], str | None]:
    """Ajustes que se deben guardar (un campo vacío no cambia) y el error, si lo hay."""
    valores = {clave: str(formulario.get(clave) or "").strip() for clave in DEFAULT_SETTINGS}
    if any(valores[clave] and not safe_external_url(valores[clave]) for clave in CAMPOS_ENLACE):
        return {}, "Los enlaces deben ser direcciones web completas que empiecen por https://."
    if len(valores["statute_title"]) > MAX_TITULO_ESTATUTO:
        return {}, f"El título del Estatuto admite máximo {MAX_TITULO_ESTATUTO} caracteres."
    return {clave: valor for clave, valor in valores.items() if valor}, None


def campos_cambiados(nuevos: Mapping[str, str], anteriores: Mapping[str, str]) -> list[str]:
    return [clave for clave, valor in nuevos.items() if anteriores.get(clave) != valor]
