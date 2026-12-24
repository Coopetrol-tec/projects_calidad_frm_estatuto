"""Los tres recorridos principales, en el navegador: asociado, Comisión y Administrador."""
import re

from axe_playwright_python.sync_playwright import Axe
from openpyxl import load_workbook
from playwright.sync_api import Page, expect

import bd
import fechas
from conftest import ADMIN, ASOCIADO, CLAVE, COMISION, appmod
from propuestas.referencias import regla_que_bloquea
from propuestas.repositorio import INSERTAR_PROPUESTA
from sesiones.panel import ROL_COMISION

AXE = Axe()
# WCAG 2.1 niveles A y AA. Se exigen sin hallazgos graves ni críticos; los menores se informan.
OPCIONES_AXE = {
    "runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]},
    "resultTypes": ["violations"],
}


def revisar_accesibilidad(page: Page, pantalla: str) -> None:
    # Las animaciones (p. ej. la apertura de un modal) cambian la opacidad y, con ella, el contraste.
    # (evaluate no está sujeto a la CSP de la página, que no admite evaluar texto como código).
    page.evaluate(
        "() => Promise.all(document.getAnimations()"
        ".filter(a => a.effect && a.effect.getComputedTiming().iterations !== Infinity)"
        ".map(a => a.finished.catch(() => null)))"
    )
    violaciones = AXE.run(page, options=OPCIONES_AXE).response["violations"]
    detalle = [
        f"[{v['impact']}] {v['id']}: {v['help']} ({len(v['nodes'])}: "
        + "; ".join(f"{n['target'][0]} -> {' '.join(n.get('failureSummary', '').split())}" for n in v["nodes"][:3])
        + ")"
        for v in violaciones
    ]
    for linea in detalle:
        print(f"axe {pantalla}: {linea}")
    graves = [d for d, v in zip(detalle, violaciones, strict=True) if v["impact"] in ("serious", "critical")]
    assert not graves, f"Accesibilidad en «{pantalla}»:\n" + "\n".join(graves)


def ingresar_panel(page: Page, correo: str) -> None:
    page.goto("/admin")
    revisar_accesibilidad(page, "Ingreso al panel")
    page.fill("input[name=correo]", correo)
    page.fill("input[name=password]", CLAVE)
    page.click("button[type=submit]:has-text('Ingresar')")


def _apartado_editable() -> dict:
    """Un artículo que ninguna restricción bloquea (los textos no editables abren un aviso)."""
    with appmod.app.app_context():
        reglas = appmod.get_statute_restrictions()
        return next(
            i for i in appmod.load_structure()["items"]
            if i.get("articulo") and not i.get("continuation") and not regla_que_bloquea(reglas, i)
        )


def _propuesta_sembrada() -> int:
    """Una propuesta como la que deja un asociado, para que la Comisión la decida."""
    item = next(
        i for i in appmod.load_structure()["items"]
        if i.get("articulo") and not i.get("continuation")
    )
    ahora = fechas.ahora()
    valores = (
        ASOCIADO["cedula"], ASOCIADO["nombre"], item.get("capitulo") or "", item.get("articulo") or "",
        item.get("paragrafo") or "", item.get("numeral") or "", item.get("literal") or "",
        str(item.get("page") or ""), "texto", "Modificación", "Propuesta para decidir en la prueba.",
        ahora, ahora, "Justificación.", "Propuesta individual", None, None,
    )
    conn = bd.conectar()
    try:
        pid = bd.ejecutar_en(conn, INSERTAR_PROPUESTA, valores).lastrowid
        conn.commit()
        return pid
    finally:
        conn.close()


def _estado(pid: int) -> str:
    conn = bd.conectar()
    try:
        return bd.ejecutar_en(conn, "SELECT estado FROM proposals WHERE id = ?", (pid,)).fetchone()[0]
    finally:
        conn.close()


def test_asociado_valida_sus_datos_registra_una_propuesta_y_finaliza(page: Page):
    page.goto("/")
    revisar_accesibilidad(page, "Inicio")
    page.fill("#cedula", ASOCIADO["cedula"])
    page.fill("input[name=fecha_expedicion]", ASOCIADO["fecha"])
    page.check("input[name=consent]")
    page.click("button[type=submit]:has-text('Validar')")
    expect(page).to_have_url(re.compile(r"/propuesta$"))
    page.wait_for_load_state("networkidle")
    zona = page.locator(f".pdf-hitbox[data-item-id='{_apartado_editable()['id']}']").first
    expect(zona).to_be_attached()
    revisar_accesibilidad(page, "Visor del Estatuto")

    zona.click()
    expect(page.locator("#proposalModal")).to_have_class(re.compile(r"\bis-open\b"))
    page.select_option("#tipoCambio", "Modificación")
    page.fill("#propuestaTexto", "Propuesta registrada en la prueba de extremo a extremo.")
    page.fill("#justificacion", "Justificación de la prueba de extremo a extremo.")
    page.select_option("#modalidad_propuesta", "Propuesta individual")
    revisar_accesibilidad(page, "Formulario de propuesta")
    page.click("#submitProposalButton")
    expect(page.locator("#proposalSuccessState")).to_be_visible()
    numero = int(page.locator("#successProposalId").inner_text().lstrip("#"))
    assert _estado(numero) == "pendiente"
    revisar_accesibilidad(page, "Propuesta registrada")

    page.click("button[type=submit]:has-text('Finalizar registro')")
    expect(page.locator("#confirmacionFinalRegistro")).to_be_visible()
    revisar_accesibilidad(page, "Confirmación al finalizar")


def test_comision_busca_y_decide_una_propuesta(page: Page):
    pid = _propuesta_sembrada()
    ingresar_panel(page, COMISION)
    # La Comisión entra directo al listado y no ve el tablero del Administrador.
    expect(page).to_have_url(re.compile(r"/admin/propuestas"))
    revisar_accesibilidad(page, "Listado de propuestas")
    page.fill("input[name=q]", str(pid))
    page.click("button[type=submit]:has-text('Buscar')")
    page.click(f"a:text-is('#{pid}')")
    expect(page).to_have_url(re.compile(rf"/admin/propuestas/{pid}"))
    revisar_accesibilidad(page, "Detalle de la propuesta")

    page.fill("textarea[name=observacion]", "Se acepta en la prueba de extremo a extremo.")
    page.click("button[name=decision][value=aceptada]")
    expect(page.locator(".flash")).to_be_visible()
    assert _estado(pid) == "aceptada"
    revisar_accesibilidad(page, "Propuesta decidida")
    page.goto("/admin/dashboard")
    expect(page).to_have_url(re.compile(r"/admin/propuestas"))


def test_administrador_carga_la_base_exporta_y_crea_un_usuario(page: Page, tmp_path):
    ingresar_panel(page, ADMIN)
    expect(page).to_have_url(re.compile(r"/admin/dashboard"))
    revisar_accesibilidad(page, "Tablero")

    page.goto("/admin/dashboard?section=asociados")
    formulario = page.locator("form[action$='/admin/asociados/cargar']")
    csv = f"cedula;nombre;fecha_expedicion\n{ASOCIADO['cedula']};{ASOCIADO['nombre']};15/06/2015\n"
    formulario.locator("input[name=base_asociados]").set_input_files(
        files=[{"name": "base.csv", "mimeType": "text/csv", "buffer": csv.encode("utf-8")}]
    )
    formulario.locator("select[name=modo]").select_option("agregar")
    formulario.locator("button[type=submit]").click()
    expect(page.locator(".flash")).to_be_visible()
    revisar_accesibilidad(page, "Base de asociados")

    with page.expect_download() as descarga:
        page.goto("/admin/dashboard")
        page.locator("a.quick-link:has-text('Descargar Excel')").click()
    ruta = tmp_path / "propuestas.xlsx"
    descarga.value.save_as(ruta)
    hoja = load_workbook(ruta)["Propuestas"]
    assert "Versión del Estatuto" in [c.value for c in hoja[1]]

    page.goto("/admin/usuarios")
    revisar_accesibilidad(page, "Usuarios del panel")
    formulario = page.locator("form[action$='/admin/usuarios/crear']")
    formulario.locator("input[name=nombre]").fill("Persona Nueva")
    formulario.locator("input[name=correo]").fill("persona-nueva@pruebas.coop")
    formulario.locator("select[name=rol]").select_option(ROL_COMISION)
    formulario.locator("button[type=submit]").click()
    expect(page.locator("table")).to_contain_text("persona-nueva@pruebas.coop")
    revisar_accesibilidad(page, "Usuario creado")
