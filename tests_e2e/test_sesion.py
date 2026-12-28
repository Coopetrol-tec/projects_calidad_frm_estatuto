"""Inactividad en el navegador (static/js/sesion.js), con el reloj simulado de Playwright: la sesión
sigue mientras la persona usa la página y se cierra sola tras 30 minutos sin uso."""
import re

from playwright.sync_api import Page, expect
from test_flujos import _apartado_editable, revisar_accesibilidad

import bd
from conftest import ASOCIADO


def _abrir_formulario(page: Page) -> None:
    page.clock.install()  # antes de cargar: Date y los temporizadores de la página quedan simulados
    page.goto("/")
    page.fill("#cedula", ASOCIADO["cedula"])
    page.fill("input[name=fecha_expedicion]", ASOCIADO["fecha"])
    page.check("input[name=consent]")
    page.click("button[type=submit]:has-text('Validar')")
    expect(page).to_have_url(re.compile(r"/propuesta$"))
    page.wait_for_load_state("networkidle")
    page.locator(f".pdf-hitbox[data-item-id='{_apartado_editable()['id']}']").first.click()
    expect(page.locator("#proposalModal")).to_have_class(re.compile(r"\bis-open\b"))
    # Al abrirse, el modal pone el foco en el primer campo (a los 40 ms): se espera antes de adelantar
    # el reloj, como pasa en el uso real.
    expect(page.locator("#tipoCambio")).to_be_focused()


def test_mientras_se_escribe_la_sesion_no_se_cierra(page: Page):
    _abrir_formulario(page)
    texto = page.locator("#propuestaTexto")
    # 33 minutos escribiendo: cada minuto la página avisa al servidor y nunca muestra el aviso.
    for _ in range(31):
        with page.expect_response(re.compile(r"/sesion/activa$")) as respuesta:
            texto.press_sequentially("a")
            page.clock.fast_forward("01:05")
        assert respuesta.value.status == 200
    expect(page).to_have_url(re.compile(r"/propuesta$"))
    expect(page.locator(".aviso-inactividad")).to_have_count(0)
    expect(texto).to_have_value("a" * 31)


def test_tras_30_minutos_sin_uso_avisa_y_cierra_la_sesion(page: Page):
    _abrir_formulario(page)
    page.clock.fast_forward("28:05")
    aviso = page.locator(".aviso-inactividad")
    expect(aviso).to_be_visible()
    expect(aviso.get_by_role("button", name="Seguir en la aplicación")).to_be_focused()
    revisar_accesibilidad(page, "Aviso de inactividad")
    aviso.get_by_role("button", name="Seguir en la aplicación").click()
    expect(aviso).to_have_count(0)

    page.clock.fast_forward("29:00")  # el botón reinició la cuenta: aún no se cierra
    expect(page).to_have_url(re.compile(r"/propuesta$"))
    page.clock.fast_forward("01:10")
    expect(page).to_have_url(re.compile(r"/$"))
    mensaje = page.locator(".flash--sesion")
    expect(mensaje).to_contain_text("30 minutos sin uso")
    page.clock.fast_forward("00:10")
    expect(mensaje).to_be_visible()  # no se oculta solo
    revisar_accesibilidad(page, "Sesión cerrada por inactividad")
    page.goto("/propuesta")
    expect(page).to_have_url(re.compile(r"/$"))  # la sesión quedó cerrada en el servidor


def test_si_la_sesion_vencio_en_el_servidor_lo_escrito_se_conserva(page: Page):
    _abrir_formulario(page)
    page.fill("#propuestaTexto", "Texto largo que la persona no debe perder.")
    conn = bd.conectar()
    try:  # p. ej. la duración máxima de 8 horas, o salió desde otra pestaña
        bd.ejecutar_en(conn, "UPDATE member_sessions SET ultimo_uso = ultimo_uso - 7200 WHERE cedula = ?",
                       (ASOCIADO["cedula"],))
        conn.commit()
    finally:
        conn.close()
    with page.expect_response(re.compile(r"/sesion/activa$")) as respuesta:
        page.clock.fast_forward("01:05")
    assert respuesta.value.status == 401
    errores = page.locator("#proposalErrors")
    expect(errores).to_contain_text("Su sesión ya no está activa")
    expect(page.locator("#propuestaTexto")).to_have_value("Texto largo que la persona no debe perder.")
    expect(page).to_have_url(re.compile(r"/propuesta$"))
    revisar_accesibilidad(page, "Sesión vencida con texto sin enviar")
