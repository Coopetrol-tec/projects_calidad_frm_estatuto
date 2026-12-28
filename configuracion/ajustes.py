"""Ajustes que el Administrador cambia en el panel: enlaces de admisión y de tratamiento de datos,
título del Estatuto y máximo de propuestas por persona y día. Funciones puras: no usan Flask ni la
base de datos."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

# Propuestas por cédula en un mismo día: acota el abuso (la validación usa datos que no son secretos
# y no hay CAPTCHA). El Administrador lo ajusta en el panel, dentro de este rango.
CUOTA_DIARIA_INICIAL = 30
CUOTA_DIARIA_MAXIMA = 1000

DEFAULT_SETTINGS = {
    "admission_url": "https://www.coopetrol.coop/admision-virtual/",
    "privacy_url": "https://www.coopetrol.coop/wp-content/uploads/2024/09/Manual_de_Politicas_y_Procedimientos_para_el_Tratamiento_de_Datos_Personales_WEB.pdf",
    "statute_title": "Estatuto Coopetrol",
    "max_propuestas_dia": str(CUOTA_DIARIA_INICIAL),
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


def _cuota_valida(texto: str) -> bool:
    return texto.isascii() and texto.isdigit() and len(texto) <= 4 and 1 <= int(texto) <= CUOTA_DIARIA_MAXIMA


def cuota_diaria(vigentes: Mapping[str, str]) -> int:
    """Máximo de propuestas por cédula y día; el inicial si el valor guardado no sirve."""
    texto = str(vigentes.get("max_propuestas_dia") or "").strip()
    return int(texto) if _cuota_valida(texto) else CUOTA_DIARIA_INICIAL


def con_valores_iniciales(guardados: Mapping[str, str]) -> dict[str, str]:
    """Ajustes guardados, completados con los valores iniciales de los que falten."""
    return {**DEFAULT_SETTINGS, **guardados}


def _error_de_formato(valores: Mapping[str, str]) -> str | None:
    if any(valores[clave] and not safe_external_url(valores[clave]) for clave in CAMPOS_ENLACE):
        return "Los enlaces deben ser direcciones web completas que empiecen por https://."
    if len(valores["statute_title"]) > MAX_TITULO_ESTATUTO:
        return f"El título del Estatuto admite máximo {MAX_TITULO_ESTATUTO} caracteres."
    if valores["max_propuestas_dia"] and not _cuota_valida(valores["max_propuestas_dia"]):
        return f"El máximo de propuestas por persona y día debe ser un número entero entre 1 y {CUOTA_DIARIA_MAXIMA}."
    return None


def validar_ajustes(formulario: Mapping[str, Any]) -> tuple[dict[str, str], str | None]:
    """Ajustes que se deben guardar (un campo vacío no cambia) y el error, si lo hay."""
    valores = {clave: str(formulario.get(clave) or "").strip() for clave in DEFAULT_SETTINGS}
    error = _error_de_formato(valores)
    if error:
        return {}, error
    if valores["max_propuestas_dia"]:
        valores["max_propuestas_dia"] = str(int(valores["max_propuestas_dia"]))  # "050" -> "50"
    return {clave: valor for clave, valor in valores.items() if valor}, None


def campos_cambiados(nuevos: Mapping[str, str], anteriores: Mapping[str, str]) -> list[str]:
    return [clave for clave, valor in nuevos.items() if anteriores.get(clave) != valor]


def describir_cambios(nuevos: Mapping[str, str], anteriores: Mapping[str, str]) -> str:
    """Detalle para la pista de auditoría: los campos cambiados y, del máximo diario, de cuánto a cuánto."""
    partes = [
        f"{clave} ({anteriores.get(clave)} -> {nuevos[clave]})" if clave == "max_propuestas_dia" else clave
        for clave in campos_cambiados(nuevos, anteriores)
    ]
    return "campos=" + (",".join(partes) or "ninguno")
