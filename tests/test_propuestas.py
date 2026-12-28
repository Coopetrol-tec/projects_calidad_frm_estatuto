"""Reglas de las propuestas (paquete propuestas/, sin Flask ni base de datos) y fechas.py. Las rutas
que las usan se prueban en test_app.py, test_panel.py y test_rutas_admin.py."""
import io
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from openpyxl import load_workbook

from fechas import fecha_legible
from propuestas import panel, servicio
from propuestas.exportacion import excel_seguro, libro_de_propuestas
from propuestas.panel import Decision, leer_numeros, numero_buscado, paginar, validar_decision
from propuestas.referencias import clave_referencia, regla_que_bloquea, resolver_referencia
from propuestas.servicio import Propuesta, validar_propuesta

ESTRUCTURA = {"items": [
    {"capitulo": "Cap I", "articulo": "5", "page": 4, "snippet": "inicio"},
    {"capitulo": "Cap I", "articulo": "5", "page": 5, "snippet": "sigue", "continuation": True},
    {"capitulo": "Cap I", "articulo": "6", "paragrafo": "1", "page": 5, "label": "Parágrafo 1"},
]}
VALIDO = {
    "capitulo": " cap i ", "articulo": "5", "pagina": "4", "referencia_texto": "texto del navegador",
    "tipo_cambio": "Modificación", "propuesta": "Texto propuesto suficiente", "justificacion": "Motivo",
    "modalidad_propuesta": "Propuesta individual", "grupo_propuesta": "Agencia",
}


def con(**cambios):
    return {**VALIDO, **cambios}


# --- Referencias ----------------------------------------------------------------------------

def test_resolver_referencia():
    referencia = {"capitulo": " cap i ", "articulo": "5"}
    assert resolver_referencia(ESTRUCTURA, referencia, "5")["snippet"] == "sigue"
    assert resolver_referencia(ESTRUCTURA, referencia, "9")["snippet"] == "inicio"
    assert resolver_referencia(ESTRUCTURA, {"capitulo": "Cap I", "articulo": "05"}) is None
    assert resolver_referencia(ESTRUCTURA, {}) is None
    assert resolver_referencia({"items": []}, referencia) is None


def test_la_clave_de_una_fila_de_la_base_es_la_del_item():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    fila = conn.execute("SELECT 'CAP I' AS capitulo, ' 6 ' AS articulo, '1' AS paragrafo, "
                        "NULL AS numeral, '' AS literal").fetchone()
    assert clave_referencia(fila) == clave_referencia(ESTRUCTURA["items"][2]) == ("cap i", "6", "1", "", "")


def test_un_campo_vacio_en_la_restriccion_cubre_cualquier_valor():
    articulo = {"articulo": "6", "mensaje": "Artículo 6 bloqueado"}
    paragrafo_2 = {"articulo": "6", "paragrafo": "2", "mensaje": "Parágrafo 2 bloqueado"}
    item = ESTRUCTURA["items"][2]
    assert regla_que_bloquea([paragrafo_2], item) is None
    assert regla_que_bloquea([paragrafo_2, articulo], item) is articulo
    assert regla_que_bloquea([{"capitulo": "CAP I "}], item) == {"capitulo": "CAP I "}
    assert regla_que_bloquea([articulo], ESTRUCTURA["items"][0]) is None
    assert regla_que_bloquea([], item) is None


# --- Validación del formulario --------------------------------------------------------------

def test_la_propuesta_valida_lleva_la_referencia_del_estatuto():
    propuesta, errores = validar_propuesta(con(pagina="5"), ESTRUCTURA, [])
    assert errores == []
    assert propuesta == Propuesta(
        capitulo="Cap I", articulo="5", paragrafo="", numeral="", literal="", pagina=5,
        referencia_texto="sigue", tipo_cambio="Modificación", texto="Texto propuesto suficiente",
        justificacion="Motivo", modalidad="Propuesta individual", grupo=None,
    )


def test_la_propuesta_de_grupo_conserva_el_grupo_y_el_texto_citado_sale_de_la_etiqueta():
    propuesta, _ = validar_propuesta(
        con(articulo="6", paragrafo="1", pagina="", modalidad_propuesta="Propuesta de grupo"), ESTRUCTURA, [])
    assert propuesta is not None
    assert (propuesta.grupo, propuesta.referencia_texto, propuesta.pagina) == ("Agencia", "Parágrafo 1", 5)


@pytest.mark.parametrize("cambios, error", [
    ({"capitulo": "", "articulo": ""}, "Seleccione en el Estatuto el apartado que desea ajustar."),
    ({"capitulo": "x" * (servicio.MAX_CAMPO_REFERENCIA + 1)}, "La referencia seleccionada no es válida."),
    ({"pagina": "123456"}, "La referencia seleccionada no es válida."),
    ({"articulo": "99"}, "La referencia seleccionada no coincide con el Estatuto vigente."),
    ({"tipo_cambio": "Otro"}, "Seleccione el tipo de solicitud."),
    ({"propuesta": "corto"}, "Describa el ajuste propuesto con al menos 10 caracteres."),
    ({"justificacion": "   "}, "La justificación de la propuesta es obligatoria."),
    ({"modalidad_propuesta": "Otra"}, "Seleccione una modalidad de propuesta válida."),
    ({"modalidad_propuesta": "Propuesta de grupo", "grupo_propuesta": "Otro"},
     "Seleccione el grupo que presenta la propuesta."),
    ({"justificacion": "x" * (servicio.MAX_PROPUESTA + 1)}, "admiten máximo 10000 caracteres cada una."),
])
def test_formulario_invalido(cambios, error):
    propuesta, errores = validar_propuesta(con(**cambios), ESTRUCTURA, [])
    assert propuesta is None
    assert len(errores) == 1 and error in errores[0]


def test_sin_estatuto_procesado_no_se_registran_propuestas():
    assert validar_propuesta(VALIDO, {"items": []}, []) == (
        None, ["El Estatuto no está disponible en este momento. Intente más tarde."])


def test_un_apartado_restringido_muestra_el_mensaje_de_la_restriccion():
    con_mensaje = [{"articulo": "5", "mensaje": "El artículo 5 no se modifica."}]
    assert validar_propuesta(VALIDO, ESTRUCTURA, con_mensaje) == (None, ["El artículo 5 no se modifica."])
    assert validar_propuesta(VALIDO, ESTRUCTURA, [{"articulo": "5", "mensaje": ""}]) == (
        None, ["Este texto no está habilitado para cambios."])


def test_se_informan_todos_los_errores_juntos():
    _, errores = validar_propuesta(con(articulo="99", tipo_cambio="", justificacion=""), ESTRUCTURA, [])
    assert len(errores) == 3


@pytest.mark.cuota_diaria
def test_cuota_diaria():
    assert not servicio.cuota_diaria_alcanzada(29, 30)
    assert servicio.cuota_diaria_alcanzada(30, 30)
    assert servicio.cuota_diaria_alcanzada(31, 30)
    assert not servicio.cuota_diaria_alcanzada(30, 100)
    assert servicio.mensaje_cuota_diaria(30) == (
        "Alcanzó el máximo de 30 propuestas por día. Podrá registrar más a partir de mañana.")
    assert servicio.mensaje_cuota_diaria(1) == (
        "Alcanzó el máximo de 1 propuesta por día. Podrá registrar más a partir de mañana.")


# --- Panel: búsqueda, paginación y decisiones ------------------------------------------------

def test_leer_numeros_de_propuesta():
    assert leer_numeros("150, #162 y 170; 150") == [150, 162, 170]
    assert leer_numeros("  ") == []
    assert leer_numeros("150 o 162") is None
    assert leer_numeros("1234567890123") == []


def test_buscar_por_numero_de_propuesta():
    assert numero_buscado("#150") == numero_buscado("150") == 150
    assert numero_buscado("Ana") is None
    assert numero_buscado("1" * 13) is None


@pytest.mark.parametrize("total, pedida, esperado", [
    (0, 1, (1, 1, 0, 0, 0)),
    (12, 3, (3, 3, 11, 12, 10)),
    (12, 99, (3, 3, 11, 12, 10)),
    (12, None, (1, 3, 1, 5, 0)),
    (12, -2, (1, 3, 1, 5, 0)),
])
def test_paginar(total, pedida, esperado):
    p = paginar(total, pedida, 5)
    assert (p.numero, p.paginas, p.desde, p.hasta, p.desplazamiento) == esperado


def estados_de(encontradas):
    def consultar(ids):
        return {i: e for i, e in encontradas.items() if i in ids}
    return consultar


def sin_consulta(ids):
    raise AssertionError("no debía consultar la base")


def test_decision_valida():
    decision, errores = validar_decision({"decision": "aceptada", "observacion": " Procede "}, 7, sin_consulta)
    assert errores == [] and decision == Decision("aceptada", "Procede", "")
    assert decision.unifica_con is None


def test_unificacion_valida():
    decision, errores = validar_decision(
        {"decision": "unificada", "observacion": "Igual", "unifica_con": "150 y #162"}, 7,
        estados_de({150: "pendiente", 162: "aceptada"}))
    assert errores == [] and decision.destinos == [150, 162] and decision.unifica_con == "#150, #162"


@pytest.mark.parametrize("formulario, error", [
    ({"decision": "otra", "observacion": "x"}, "Elija Acepta, Rechaza o Unifica."),
    ({"decision": "rechazada", "observacion": "  "}, "Escriba las observaciones"),
    ({"decision": "rechazada", "observacion": "x" * (panel.MAX_OBSERVACION + 1)}, "admiten máximo 2000 caracteres"),
    ({"decision": "unificada", "observacion": "x", "unifica_con": "150 o 162"}, "escriba solo números"),
    ({"decision": "unificada", "observacion": "x", "unifica_con": ""}, "Indique el número de la propuesta"),
    ({"decision": "unificada", "observacion": "x", "unifica_con": "7"}, "no puede unificarse consigo misma"),
    ({"decision": "unificada", "observacion": "x", "unifica_con": ",".join(str(i) for i in range(100, 121))},
     "máximo 20 propuestas"),
])
def test_decision_invalida_sin_consultar_la_base(formulario, error):
    _, errores = validar_decision(formulario, 7, sin_consulta)
    assert len(errores) == 1 and error in errores[0]


def test_unificar_con_propuestas_inexistentes_o_ya_unificadas():
    _, errores = validar_decision(
        {"decision": "unificada", "observacion": "x", "unifica_con": "150, 160, 170"}, 7,
        estados_de({150: "unificada", 170: "pendiente"}))
    assert errores == ["No existe la propuesta #160.",
                       "La propuesta #150 ya está unificada con otra; unifique con aquella."]


def test_con_errores_la_decision_conserva_lo_escrito():
    decision, errores = validar_decision(
        {"decision": "", "observacion": "Texto escrito", "unifica_con": "9" * 400}, 7, sin_consulta)
    assert errores and decision.observacion == "Texto escrito" and len(decision.unifica_texto) == 300


# --- Exportación y fechas --------------------------------------------------------------------

@pytest.mark.parametrize("valor, esperado", [
    ("=1+1", "'=1+1"), ("＝HYPERLINK()", "'＝HYPERLINK()"), ("@SUMA", "'@SUMA"), ("texto", "texto"), (5, 5),
    (None, None),
])
def test_excel_seguro(valor, esperado):
    assert excel_seguro(valor) == esperado


def test_libro_de_propuestas():
    propuestas = [
        {"id": 2, "cedula": "111", "nombre": "=Ana", "estado": "unificada", "created_at": "2026-12-24T10:30:00",
         "consentimiento_at": None, "estado_at": None},
        {"id": 1, "cedula": "222", "nombre": "Luis", "estado": None, "created_at": "2026-12-23T08:00:00"},
    ]
    uniones = [{"proposal_id": 2, "destino_id": 1}]
    historial = [{"proposal_id": 2, "estado": "unificada", "observacion": "+igual", "unifica_con": "#1",
                  "usuario_nombre": "Comisión", "created_at": "2026-12-24T11:00:00"}]
    libro = load_workbook(io.BytesIO(libro_de_propuestas(propuestas, uniones, historial).read()))
    hoja, hoja_historial = libro["Propuestas"], libro["Historial de decisiones"]
    filas = [[c.value for c in fila] for fila in hoja.iter_rows()]
    assert filas[0][:3] == ["ID", "Cédula", "Nombre"] and len(filas[0]) == 24
    assert filas[1][2] == "'=Ana" and filas[1][16] == "2026-12-24 10:30:00"
    assert (filas[1][17], filas[1][19], filas[2][17], filas[2][20]) == ("Unificada", "#1", "Pendiente", "#2")
    assert hoja.freeze_panes == "A2" and hoja.column_dimensions["X"].width == 12
    assert [c.value for c in hoja_historial[2]] == [2, "Unificada", "'+igual", "#1", "Comisión", "2026-12-24 11:00:00"]


def test_fecha_legible():
    con_zona = datetime(2026, 12, 24, 15, 30, tzinfo=timezone(timedelta(hours=0)))
    assert fecha_legible(con_zona) == con_zona.astimezone().strftime("%Y-%m-%d %H:%M")
    assert fecha_legible("2026-12-24T10:30:15") == "2026-12-24 10:30"
    assert fecha_legible("2026-12-24T10:30:15", segundos=True) == "2026-12-24 10:30:15"
    assert fecha_legible("") == fecha_legible(None) == ""
    assert fecha_legible("no es fecha") == "no es fecha"
