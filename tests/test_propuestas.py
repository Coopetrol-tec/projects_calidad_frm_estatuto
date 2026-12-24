"""Reglas de las propuestas (propuestas/referencias.py y propuestas/servicio.py), sin Flask ni base de
datos. Las rutas que las usan se prueban en test_app.py."""
import sqlite3

import pytest

from propuestas import servicio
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


def test_cuota_diaria(monkeypatch):
    monkeypatch.setattr(servicio, "MAX_PROPUESTAS_DIA", 30)
    assert not servicio.cuota_diaria_alcanzada(29)
    assert servicio.cuota_diaria_alcanzada(30)
    assert servicio.mensaje_cuota_diaria() == (
        "Alcanzó el máximo de 30 propuestas por día. Podrá registrar más a partir de mañana.")
