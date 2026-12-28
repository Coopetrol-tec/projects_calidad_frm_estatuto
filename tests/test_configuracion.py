"""Configuración (configuracion/): variables del entorno al arrancar y ajustes del panel. Se prueba
sin importar app.py de nuevo: leer_entorno recibe las variables como un diccionario."""
import logging
from pathlib import Path

import pytest

import bd
from configuracion import ajustes
from configuracion import repositorio as repositorio_configuracion
from configuracion.entorno import (
    CLAVE_SECRETA_MIN,
    DURACION_SESION,
    NOMBRE_PREDETERMINADO,
    TEXTOS_AUDIENCIA,
    bandera,
    clave_secreta,
    leer_entorno,
    sin_comillas,
    url_publica_valida,
    version_desplegada,
)

CLAVE = "c" * CLAVE_SECRETA_MIN
INSTANCIA = Path("instancia")
PRODUCCION = {"APP_ENV": "production", "SECRET_KEY": CLAVE, "PUBLIC_URL": "https://estatutos.pruebas/estatutos"}


def test_valores_predeterminados_en_desarrollo():
    entorno = leer_entorno({"SECRET_KEY": CLAVE}, INSTANCIA)
    assert not entorno.produccion and entorno.secret_key == CLAVE
    assert entorno.app_name == NOMBRE_PREDETERMINADO and entorno.application_root == "/"
    assert entorno.session_cookie_name == "session" and not entorno.session_cookie_secure
    assert entorno.audiencia == "asociados" and entorno.textos == TEXTOS_AUDIENCIA["asociados"]
    assert not entorno.usa_postgres and entorno.sqlite_path == INSTANCIA / "app.db"
    assert entorno.hsts_max_age == 0 and entorno.notificaciones_reintento_min == 10
    assert not entorno.detras_de_proxy and not entorno.depuracion and entorno.admin_iniciales == ""


def test_produccion_valida():
    entorno = leer_entorno({**PRODUCCION, "PUBLIC_URL": "'https://estatutos.pruebas/estatutos/'",
                            "DB_ENGINE": " PostgreSQL ", "AUDIENCIA": "Empleados", "HSTS_MAX_AGE": "300"}, INSTANCIA)
    assert entorno.produccion and entorno.session_cookie_secure
    assert entorno.public_url == "https://estatutos.pruebas/estatutos"
    assert entorno.usa_postgres and entorno.textos["Personas"] == "Empleados" and entorno.hsts_max_age == 300
    config = entorno.para_flask()
    assert config["SECRET_KEY"] == CLAVE and config["PUBLIC_URL"] == entorno.public_url
    assert config["SESSION_COOKIE_HTTPONLY"] and config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert config["SESSION_COOKIE_SECURE"] and config["PERMANENT_SESSION_LIFETIME"] == DURACION_SESION
    assert not leer_entorno({**PRODUCCION, "SESSION_COOKIE_SECURE": "false"}, INSTANCIA).session_cookie_secure


@pytest.mark.parametrize("cambio, mensaje", [
    ({"SECRET_KEY": "cambie-esta-clave"}, "SECRET_KEY"),
    ({"SECRET_KEY": "corta"}, "SECRET_KEY"),
    ({"PUBLIC_URL": ""}, "PUBLIC_URL"),
    ({"PUBLIC_URL": "estatutos.pruebas"}, "PUBLIC_URL"),
    ({"AUDIENCIA": "proveedores"}, "AUDIENCIA"),
    ({"HSTS_MAX_AGE": "un año"}, "HSTS_MAX_AGE"),
    ({"NOTIFICACIONES_REINTENTO_MIN": "diez"}, "NOTIFICACIONES_REINTENTO_MIN"),
])
def test_configuracion_insegura_o_invalida_impide_arrancar(cambio, mensaje):
    with pytest.raises(RuntimeError, match=mensaje):
        leer_entorno({**PRODUCCION, **cambio}, INSTANCIA)


def test_en_desarrollo_una_clave_insegura_se_reemplaza_por_una_temporal(caplog):
    with caplog.at_level(logging.WARNING, logger="estatutos"):
        primera, segunda = clave_secreta("", False), clave_secreta("cambie-esta-clave", False)
    assert len(primera) == 64 and primera != segunda
    assert "clave temporal" in caplog.text


def test_lectura_de_variables():
    assert bandera("Sí") and bandera(" TRUE ") and bandera("1") and not bandera("no") and not bandera("")
    assert bandera(None, True) and not bandera(None)
    assert sin_comillas(' "valor" ') == "valor" and sin_comillas("'a'") == "a"
    assert sin_comillas("'") == "'" and sin_comillas(None) == ""


def test_url_publica():
    assert url_publica_valida("https://ejemplo.coop/estatutos")
    assert url_publica_valida("http://127.0.0.1:8546")
    for mala in ("", "ejemplo.coop", "ftp://ejemplo.coop", "https://", "https://e.coop/?a=1", "https://e.coop/#x",
                 "http://[::1"):
        assert not url_publica_valida(mala), mala


def test_version_desplegada(tmp_path):
    archivo = tmp_path / "VERSION"
    assert version_desplegada(archivo) == "desconocida"
    archivo.write_text("\n", encoding="utf-8")
    assert version_desplegada(archivo) == "desconocida"
    archivo.write_text("1.6.1\n", encoding="utf-8")
    assert version_desplegada(archivo) == "1.6.1"


def test_validacion_de_los_ajustes_del_panel():
    valores, error = ajustes.validar_ajustes({"admission_url": " https://e.coop/admision ", "statute_title": ""})
    assert error is None and valores == {"admission_url": "https://e.coop/admision"}
    for malo in ("javascript:alert(1)", "e.coop", "https://e.coop/" + "a" * ajustes.MAX_ENLACE, "http://[::1"):
        assert ajustes.validar_ajustes({"privacy_url": malo}) == (
            {}, "Los enlaces deben ser direcciones web completas que empiecen por https://.")
    valores, error = ajustes.validar_ajustes({"statute_title": "x" * (ajustes.MAX_TITULO_ESTATUTO + 1)})
    assert not valores and "máximo 200" in error
    assert ajustes.campos_cambiados({"a": "1", "b": "2"}, {"a": "1", "b": "3"}) == ["b"]
    assert ajustes.con_valores_iniciales({"statute_title": "Otro"})["statute_title"] == "Otro"
    assert ajustes.con_valores_iniciales({}) == ajustes.DEFAULT_SETTINGS


@pytest.mark.parametrize("guardado, esperado", [
    ("50", 50), (" 7 ", 7), ("1", 1), ("1000", 1000),
    # Valores que el panel no deja guardar: se usa el inicial, nunca "sin límite".
    ("0", 30), ("1001", 30), ("-5", 30), ("abc", 30), ("", 30), (None, 30), ("３０", 30), ("2.5", 30),
])
def test_cuota_diaria_vigente(guardado, esperado):
    assert ajustes.cuota_diaria({"max_propuestas_dia": guardado}) == esperado


def test_cuota_diaria_sin_ajuste_guardado_es_la_inicial():
    assert ajustes.cuota_diaria({}) == ajustes.CUOTA_DIARIA_INICIAL == 30
    assert ajustes.DEFAULT_SETTINGS["max_propuestas_dia"] == "30"


@pytest.mark.parametrize("enviado, guardado", [("100", "100"), (" 050 ", "50"), ("1", "1"), ("1000", "1000")])
def test_validacion_del_maximo_diario(enviado, guardado):
    assert ajustes.validar_ajustes({"max_propuestas_dia": enviado}) == ({"max_propuestas_dia": guardado}, None)


@pytest.mark.parametrize("enviado", ["0", "1001", "-5", "abc", "2.5", "３０", "1e3", "99999", "1" * 50])
def test_maximo_diario_invalido_se_rechaza(enviado):
    assert ajustes.validar_ajustes({"max_propuestas_dia": enviado, "statute_title": "Otro"}) == (
        {}, "El máximo de propuestas por persona y día debe ser un número entero entre 1 y 1000.")


def test_maximo_diario_vacio_no_cambia():
    assert ajustes.validar_ajustes({"max_propuestas_dia": "  ", "statute_title": "Otro"}) == (
        {"statute_title": "Otro"}, None)


def test_detalle_de_los_cambios_para_la_auditoria():
    anteriores = {"statute_title": "Estatuto", "max_propuestas_dia": "30"}
    assert ajustes.describir_cambios({"max_propuestas_dia": "100", "statute_title": "Otro"}, anteriores) == (
        "campos=max_propuestas_dia (30 -> 100),statute_title")
    assert ajustes.describir_cambios({"max_propuestas_dia": "30"}, anteriores) == "campos=ninguno"
    assert ajustes.describir_cambios({"statute_title": "Otro"}, anteriores) == "campos=statute_title"


def test_los_ajustes_se_guardan_juntos_o_ninguno(app, monkeypatch):
    original = bd.ejecutar_en
    llamadas = []

    def falla_en_el_segundo(conn, sql, params=()):
        llamadas.append(sql)
        if len(llamadas) == 2:
            raise RuntimeError("base caída")
        return original(conn, sql, params)

    with app.app.app_context():
        antes = repositorio_configuracion.get_settings()
        try:
            repositorio_configuracion.guardar_ajustes({"statute_title": "Título guardado"})
            assert repositorio_configuracion.get_settings()["statute_title"] == "Título guardado"
            monkeypatch.setattr(bd, "ejecutar_en", falla_en_el_segundo)
            with pytest.raises(RuntimeError):
                repositorio_configuracion.guardar_ajustes(
                    {"statute_title": "A medias", "admission_url": "https://e.coop/otra"}
                )
            monkeypatch.setattr(bd, "ejecutar_en", original)
            vigentes = repositorio_configuracion.get_settings()
            assert vigentes["statute_title"] == "Título guardado"
            assert vigentes["admission_url"] == antes["admission_url"]
        finally:
            monkeypatch.setattr(bd, "ejecutar_en", original)
            repositorio_configuracion.guardar_ajustes(antes)
