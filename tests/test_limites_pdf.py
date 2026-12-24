"""Límites del procesamiento del PDF del Estatuto y lectura segura de los Excel."""
import itertools
import json
from pathlib import Path

import pymupdf
import pytest

from utils import statute_parser
from utils.statute_parser import MAX_PAGINAS, PdfFueraDeLimites, process_statute_pdf, revisar_limites

PDF_REAL = Path(__file__).resolve().parent.parent / "data" / "estatuto.pdf"


def pdf_en_memoria(paginas=1, ancho=612, alto=792) -> bytes:
    doc = pymupdf.open()
    for _ in range(paginas):
        doc.new_page(width=ancho, height=alto)
    return doc.tobytes()


def test_el_estatuto_vigente_esta_dentro_de_los_limites():
    with pymupdf.open(PDF_REAL) as doc:
        revisar_limites(doc)


@pytest.mark.parametrize("paginas, ancho, alto, mensaje", [
    (MAX_PAGINAS + 1, 612, 792, f"el PDF tiene {MAX_PAGINAS + 1} páginas y el máximo es {MAX_PAGINAS}"),
    (1, 612, 5000, "la página 1 mide 22 x 176 cm y el máximo por lado es 53 cm"),
])
def test_rechaza_pdf_fuera_de_limites(paginas, ancho, alto, mensaje):
    with (pymupdf.open(stream=pdf_en_memoria(paginas, ancho, alto), filetype="pdf") as doc,
          pytest.raises(PdfFueraDeLimites, match=mensaje)):
        revisar_limites(doc)


@pytest.fixture
def estatuto_procesado(tmp_path):
    """Estructura e imágenes 'vigentes' que un procesamiento fallido no debe tocar."""
    estructura = tmp_path / "estructura.json"
    estructura.write_text('{"vigente": true}', encoding="utf-8")
    paginas = tmp_path / "pages"
    paginas.mkdir()
    (paginas / "page_004.png").write_bytes(b"imagen vigente")
    return estructura, paginas


def _sin_cambios(estructura, paginas):
    assert json.loads(estructura.read_text(encoding="utf-8")) == {"vigente": True}
    assert [p.name for p in paginas.iterdir()] == ["page_004.png"]  # sin temporales
    assert (paginas / "page_004.png").read_bytes() == b"imagen vigente"
    assert [p.name for p in estructura.parent.glob(".nueva-*")] == []


def test_si_excede_el_tiempo_no_cambia_el_estatuto_vigente(estatuto_procesado, monkeypatch):
    estructura, paginas = estatuto_procesado
    # Pasa la revisión inicial y la de las dos primeras imágenes; en la tercera ya "pasaron" 1000 s.
    relojes = itertools.chain([0, 0, 0, 0], itertools.repeat(1000))
    monkeypatch.setattr(statute_parser.time, "monotonic", lambda: next(relojes))
    with pytest.raises(PdfFueraDeLimites, match="superó 120 segundos"):
        process_statute_pdf(PDF_REAL, estructura, paginas)
    _sin_cambios(estructura, paginas)


def test_si_falla_el_procesamiento_no_cambia_el_estatuto_vigente(estatuto_procesado, monkeypatch):
    estructura, paginas = estatuto_procesado

    def falla(*_args, **_kwargs):
        raise RuntimeError("falla al guardar la imagen")

    monkeypatch.setattr(pymupdf.Pixmap, "save", falla)
    with pytest.raises(RuntimeError):
        process_statute_pdf(PDF_REAL, estructura, paginas)
    _sin_cambios(estructura, paginas)


def test_al_terminar_reemplaza_estructura_e_imagenes(estatuto_procesado):
    estructura, paginas = estatuto_procesado
    (paginas / "page_099.png").write_bytes(b"de un Estatuto anterior con mas paginas")
    resultado = process_statute_pdf(PDF_REAL, estructura, paginas)
    assert json.loads(estructura.read_text(encoding="utf-8"))["article_count"] == resultado["article_count"] == 100
    nombres = sorted(p.name for p in paginas.iterdir())
    assert nombres == [f"page_{n:03d}.png" for n in range(4, 57)]
    assert (paginas / "page_004.png").read_bytes().startswith(b"\x89PNG")


def test_openpyxl_lee_los_excel_con_defusedxml():
    """La carga de la base de asociados (.xlsx) no expande entidades XML."""
    from openpyxl.xml import DEFUSEDXML

    assert DEFUSEDXML
