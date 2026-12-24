"""Estructura del Estatuto: lectura del PDF (encabezados partidos, parágrafos sin número) y
corrección de las referencias guardadas cuando cambia la versión del parser."""
import json
from pathlib import Path

import pytest

from conftest import ROOT
from propuestas.referencias import clave_referencia
from utils.statute_parser import PARSER_VERSION, process_statute_pdf

PDF = ROOT / "data" / "estatuto.pdf"
V3 = Path(__file__).parent / "datos" / "estructura_v3.json"


@pytest.fixture(scope="module")
def estructura(tmp_path_factory):
    destino = tmp_path_factory.mktemp("estructura") / "estatuto_structure.json"
    return process_statute_pdf(str(PDF), str(destino), str(destino.parent / "paginas"), render_images=False)


@pytest.fixture(scope="module")
def v3():
    return json.loads(V3.read_text(encoding="utf-8"))


def items_de(estructura, articulo):
    return [i for i in estructura["items"] if i["articulo"] == articulo and not i.get("continuation")]


def capitulo_de(estructura, articulo):
    return items_de(estructura, articulo)[0]["capitulo"]


# --- Lectura del PDF ------------------------------------------------------------

@pytest.mark.parametrize("articulo", ["12", "46", "71", "73", "76"])
def test_articulo_partido_en_el_pdf_no_genera_numeral(estructura, articulo):
    # En el PDF "Artículo" y "71." son dos fragmentos de la misma línea visual.
    primero = items_de(estructura, articulo)[0]
    assert primero["kind"] == "article" and primero["label"] == f"Artículo {articulo}"
    assert primero["snippet"].startswith(f"Artículo {articulo}.")
    assert not any(i["numeral"] == articulo for i in items_de(estructura, articulo))


def test_numerales_reales_iguales_al_articulo_se_conservan(estructura):
    etiquetas = {i["label"] for i in estructura["items"]}
    assert {"Artículo 10 · Numeral 10", "Artículo 13 · Numeral 13"} <= etiquetas


def test_paragrafos(estructura):
    paragrafos = [i for i in estructura["items"] if i["kind"] == "paragraph" and not i.get("continuation")]
    # "PARÁGRAFO" + "1." partidos en el PDF: antes daban "Parágrafo TRANSITORIO" + "Numeral 1".
    for articulo, numero in (("54", "1"), ("57", "2")):
        assert f"Artículo {articulo} · Parágrafo {numero}" in {i["label"] for i in paragrafos}
    transitorios = [i for i in paragrafos if i["paragrafo"] == "TRANSITORIO"]
    assert len(transitorios) == 2
    assert all(i["snippet"].upper().startswith("PARÁGRAFO TRANSITORIO") for i in transitorios)
    unicos = [i for i in paragrafos if i["paragrafo"] == "único"]
    assert len(unicos) == 14
    assert len({i["articulo"] for i in unicos}) == 14   # nunca dos "únicos" en un artículo
    assert all(i["snippet"].strip() for i in estructura["items"])


def test_el_json_del_repositorio_esta_al_dia(estructura):
    # Es la semilla de las instalaciones nuevas: debe regenerarse cuando cambia el parser.
    guardado = json.loads((ROOT / "data" / "estatuto_structure.json").read_text(encoding="utf-8"))
    assert guardado["parser_version"] == PARSER_VERSION
    assert guardado["items"] == estructura["items"]


# --- Corrección de referencias al cambiar el parser ------------------------------------

def test_mapeo_de_referencias_v3_a_v4(app, v3, estructura):
    m = app.map_statute_references(v3["items"], estructura["items"])
    assert len(m) == 40

    def clave(articulo, paragrafo="", numeral="", literal=""):
        return clave_referencia({"capitulo": capitulo_de(estructura, articulo), "articulo": articulo,
                             "paragrafo": paragrafo, "numeral": numeral, "literal": literal})

    cap = capitulo_de
    assert m[clave("71", numeral="71")] == (cap(estructura, "71"), "71", "", "", "")
    assert m[clave("54", "TRANSITORIO", "1")] == (cap(estructura, "54"), "54", "1", "", "")
    assert m[clave("54", "TRANSITORIO", "1", "A")] == (cap(estructura, "54"), "54", "1", "", "A")
    assert m[clave("18", "TRANSITORIO")] == (cap(estructura, "18"), "18", "único", "", "")
    # Lo que ya estaba bien no se toca.
    assert clave("10", numeral="10") not in m
    for t in (i for i in estructura["items"] if i["paragrafo"] == "TRANSITORIO"):
        assert clave(t["articulo"], "TRANSITORIO") not in m


def test_regenerar_corrige_propuestas_y_restricciones(app, v3, estructura, db, tmp_path):
    cap71, cap54 = capitulo_de(estructura, "71"), capitulo_de(estructura, "54")
    fila = "INSERT INTO proposals (cedula, nombre, capitulo, articulo, paragrafo, numeral, literal, " \
           "tipo_cambio, propuesta, consentimiento_at, created_at) VALUES ('mig', 'Migración', ?, ?, ?, ?, '', " \
           "'Modificación', 'texto', '2026-12-23', '2026-12-23')"
    afectada = db.execute(fila, (cap71, "71", "", "71")).lastrowid
    intacta = db.execute(fila, (cap71, "72", "", "")).lastrowid
    regla = db.execute(
        "INSERT INTO statute_restrictions (capitulo, articulo, paragrafo, numeral, literal, mensaje, active) "
        "VALUES (?, '54', 'TRANSITORIO', '', '', 'bloqueado', 0)", (cap54,)).lastrowid
    db.commit()
    try:
        destino = tmp_path / "estatuto_structure.json"
        mapping, totales = app.upgrade_statute_structure(v3, structure_path=destino)

        assert json.loads(destino.read_text(encoding="utf-8"))["parser_version"] == PARSER_VERSION
        assert totales["proposals"] >= 1 and totales["statute_restrictions"] == 1
        consulta = "SELECT articulo, paragrafo, numeral FROM {} WHERE id = ?"
        assert db.execute(consulta.format("proposals"), (afectada,)).fetchone() == ("71", "", "")
        assert db.execute(consulta.format("proposals"), (intacta,)).fetchone() == ("72", "", "")
        assert db.execute(consulta.format("statute_restrictions"), (regla,)).fetchone() == ("54", "1", "")
    finally:
        db.execute("DELETE FROM proposals WHERE cedula = 'mig'")
        db.execute("DELETE FROM statute_restrictions WHERE id = ?", (regla,))
        db.commit()


def test_si_falla_la_base_no_se_reemplaza_el_json(app, v3, tmp_path, monkeypatch):
    destino = tmp_path / "estatuto_structure.json"
    destino.write_text('{"parser_version": 3, "items": []}', encoding="utf-8")

    def base_caida(*args, **kwargs):
        raise RuntimeError("base caída")

    monkeypatch.setattr(app, "migrate_statute_references", base_caida)
    with pytest.raises(RuntimeError):
        app.upgrade_statute_structure(v3, structure_path=destino)
    assert json.loads(destino.read_text(encoding="utf-8"))["parser_version"] == 3
    assert not list(tmp_path.glob("*.nuevo.json"))   # se reintenta en el siguiente arranque
