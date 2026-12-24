"""Exportación de las propuestas a Excel: hoja de propuestas y hoja con el historial de decisiones.

Recibe las filas ya consultadas (repositorio.py) y devuelve el archivo; no usa Flask ni la base.
"""

from __future__ import annotations

import io
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from fechas import fecha_legible
from propuestas.panel import ESTADOS

_PREFIJOS_FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")
_RELLENO_ENCABEZADO = PatternFill("solid", fgColor="0B8F3A")

COLUMNAS_PROPUESTAS = [
    ("ID", 8), ("Cédula", 18), ("Nombre", 30), ("Capítulo", 34), ("Artículo", 12), ("Parágrafo", 14),
    ("Numeral", 12), ("Literal", 10), ("Página", 10), ("Texto de referencia", 65), ("Tipo de solicitud", 20),
    ("Propuesta", 70), ("Justificación", 70), ("Modalidad", 22), ("Grupo", 26), ("Autorización datos", 22),
    ("Fecha", 22), ("Estado", 14), ("Observaciones de la decisión", 60), ("Unificada con", 18),
    ("Propuestas unificadas en esta", 22), ("Decidido por", 28), ("Fecha de la decisión", 22),
    ("Versión del Estatuto", 12),
]
COLUMNAS_HISTORIAL = [
    ("Propuesta", 11), ("Estado", 14), ("Observaciones", 80), ("Unificada con", 18), ("Usuario", 30), ("Fecha", 22),
]


def excel_seguro(valor: Any) -> Any:
    """Neutraliza la inyección de fórmulas (CSV/Excel injection) en los textos exportados."""
    if isinstance(valor, str) and valor.startswith(_PREFIJOS_FORMULA):
        return "'" + valor
    return valor


def _hoja(hoja: Worksheet, columnas: list[tuple[str, int]], filas: Iterable[list[Any]]) -> None:
    hoja.append([titulo for titulo, _ in columnas])
    for celda in hoja[1]:
        celda.font = Font(color="FFFFFF", bold=True)
        celda.fill = _RELLENO_ENCABEZADO
    for valores in filas:
        hoja.append([excel_seguro(valor) for valor in valores])
        # Todo texto se guarda como texto literal: Excel nunca lo evalúa como fórmula.
        for celda in hoja[hoja.max_row]:
            if isinstance(celda.value, str):
                celda.data_type = "s"
    for celda, (_, ancho) in zip(hoja[1], columnas, strict=True):
        hoja.column_dimensions[celda.column_letter].width = ancho
    hoja.freeze_panes = "A2"
    hoja.auto_filter.ref = hoja.dimensions


def _estado(valor: Any) -> Any:
    return ESTADOS.get(valor or "pendiente", valor)


def _filas_propuestas(propuestas: Iterable[Any], uniones: Iterable[Any]) -> Iterable[list[Any]]:
    unifica_con: defaultdict[int, list[str]] = defaultdict(list)
    unificadas_aqui: defaultdict[int, list[str]] = defaultdict(list)
    for union in uniones:
        unifica_con[int(union["proposal_id"])].append(f"#{union['destino_id']}")
        unificadas_aqui[int(union["destino_id"])].append(f"#{union['proposal_id']}")
    for fila in propuestas:
        p = dict(fila)
        numero = int(p["id"])
        yield [
            p.get("id"), p.get("cedula"), p.get("nombre"), p.get("capitulo"), p.get("articulo"),
            p.get("paragrafo"), p.get("numeral"), p.get("literal"), p.get("pagina"), p.get("referencia_texto"),
            p.get("tipo_cambio"), p.get("propuesta"), p.get("justificacion"), p.get("modalidad_propuesta"),
            p.get("grupo_propuesta"), fecha_legible(p.get("consentimiento_at"), True),
            fecha_legible(p.get("created_at"), True), _estado(p.get("estado")), p.get("estado_observacion"),
            ", ".join(unifica_con[numero]), ", ".join(unificadas_aqui[numero]), p.get("estado_usuario"),
            fecha_legible(p.get("estado_at"), True), p.get("statute_version_id"),
        ]


def _filas_historial(historial: Iterable[Any]) -> Iterable[list[Any]]:
    for decision in historial:
        yield [
            decision["proposal_id"], ESTADOS.get(decision["estado"], decision["estado"]), decision["observacion"],
            decision["unifica_con"], decision["usuario_nombre"], fecha_legible(decision["created_at"], True),
        ]


def libro_de_propuestas(propuestas: Iterable[Any], uniones: Iterable[Any], historial: Iterable[Any]) -> io.BytesIO:
    """Archivo .xlsx listo para enviar, con el cursor al inicio."""
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Propuestas"
    _hoja(hoja, COLUMNAS_PROPUESTAS, _filas_propuestas(propuestas, uniones))
    _hoja(libro.create_sheet("Historial de decisiones"), COLUMNAS_HISTORIAL, _filas_historial(historial))
    archivo = io.BytesIO()
    libro.save(archivo)
    archivo.seek(0)
    return archivo
