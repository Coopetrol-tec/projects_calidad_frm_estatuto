"""Reglas de las propuestas de los asociados: qué se valida antes de registrar una.

Funciones puras: reciben el formulario, la estructura del Estatuto y las restricciones vigentes, y
devuelven la propuesta lista para guardar o los mensajes de error. No usan Flask ni la base de
datos: la ruta /propuesta (app.py) consulta lo que necesitan y repositorio.py guarda el resultado.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from propuestas.referencias import CAMPOS_REFERENCIA, regla_que_bloquea, resolver_referencia

TIPOS_CAMBIO = ("Modificación", "Adición", "Eliminación")
MODALIDAD_GRUPO = "Propuesta de grupo"
MODALIDADES_PROPUESTA = ("Propuesta individual", MODALIDAD_GRUPO)
GRUPOS_PROPUESTA = ("Consejo de Administración", "Agencia", "Administración")
MIN_PROPUESTA = 10
MAX_PROPUESTA = 10000
# Tope de cada campo de la referencia (capítulo, artículo, ...): solo descarta valores manipulados.
# Los títulos de capítulo incluyen el nombre completo: el del Capítulo VIII mide 69 caracteres.
MAX_CAMPO_REFERENCIA = 200
MAX_CAMPO_PAGINA = 5
# Texto citado del Estatuto que se guarda con la propuesta.
MAX_TEXTO_REFERENCIA = 4000

Formulario = Mapping[str, Any]


@dataclass(frozen=True)
class Propuesta:
    """Propuesta validada. La referencia, la página y el texto citado vienen del Estatuto vigente."""

    capitulo: str
    articulo: str
    paragrafo: str
    numeral: str
    literal: str
    pagina: int | None
    referencia_texto: str
    tipo_cambio: str
    texto: str
    justificacion: str
    modalidad: str
    grupo: str | None


@dataclass(frozen=True)
class _Contenido:
    tipo_cambio: str
    texto: str
    justificacion: str
    modalidad: str
    grupo: str | None


def _campo(formulario: Formulario, nombre: str) -> str:
    return str(formulario.get(nombre) or "").strip()


def cuota_diaria_alcanzada(propuestas_hoy: int, maximo: int) -> bool:
    """maximo: propuestas por cédula y día que fijó el Administrador (configuracion.ajustes.cuota_diaria)."""
    return propuestas_hoy >= maximo


def mensaje_cuota_diaria(maximo: int) -> str:
    propuestas = "propuesta" if maximo == 1 else "propuestas"
    return (f"Alcanzó el máximo de {maximo} {propuestas} por día. "
            "Podrá registrar más a partir de mañana.")


def _validar_referencia(formulario: Formulario, estructura: Mapping[str, Any],
                        reglas: Iterable[Mapping[str, Any]]) -> tuple[dict[str, Any] | None, list[str]]:
    """Ítem del Estatuto al que apunta la referencia enviada, o el error."""
    referencia = {campo: _campo(formulario, campo) for campo in CAMPOS_REFERENCIA}
    pagina = _campo(formulario, "pagina")
    if not any(referencia.values()):
        return None, ["Seleccione en el Estatuto el apartado que desea ajustar."]
    if any(len(valor) > MAX_CAMPO_REFERENCIA for valor in referencia.values()) or len(pagina) > MAX_CAMPO_PAGINA:
        return None, ["La referencia seleccionada no es válida. Selecciónela nuevamente en el Estatuto."]
    if not estructura.get("items"):
        return None, ["El Estatuto no está disponible en este momento. Intente más tarde."]
    item = resolver_referencia(estructura, referencia, pagina)
    if item is None:
        return None, ["La referencia seleccionada no coincide con el Estatuto vigente. "
                      "Selecciónela nuevamente en el Estatuto."]
    # La restricción se evalúa sobre la referencia del Estatuto, no sobre la que envió el navegador.
    bloqueo = regla_que_bloquea(reglas, item)
    if bloqueo:
        return None, [bloqueo.get("mensaje") or "Este texto no está habilitado para cambios."]
    return item, []


def _validar_contenido(formulario: Formulario) -> tuple[_Contenido, list[str]]:
    """Tipo de solicitud, texto, justificación, modalidad y grupo."""
    tipo_cambio = _campo(formulario, "tipo_cambio")
    texto = _campo(formulario, "propuesta")
    justificacion = _campo(formulario, "justificacion")
    modalidad = _campo(formulario, "modalidad_propuesta")
    grupo: str | None = _campo(formulario, "grupo_propuesta")
    errores = []
    if tipo_cambio not in TIPOS_CAMBIO:
        errores.append("Seleccione el tipo de solicitud.")
    if len(texto) < MIN_PROPUESTA:
        errores.append(f"Describa el ajuste propuesto con al menos {MIN_PROPUESTA} caracteres.")
    if not justificacion:
        errores.append("La justificación de la propuesta es obligatoria.")
    if modalidad not in MODALIDADES_PROPUESTA:
        errores.append("Seleccione una modalidad de propuesta válida.")
    elif modalidad != MODALIDAD_GRUPO:
        grupo = None
    elif grupo not in GRUPOS_PROPUESTA:
        errores.append("Seleccione el grupo que presenta la propuesta.")
    if len(texto) > MAX_PROPUESTA or len(justificacion) > MAX_PROPUESTA:
        errores.append(f"La propuesta y la justificación admiten máximo {MAX_PROPUESTA} caracteres cada una.")
    return _Contenido(tipo_cambio, texto, justificacion, modalidad, grupo), errores


def validar_propuesta(formulario: Formulario, estructura: Mapping[str, Any],
                      reglas: Iterable[Mapping[str, Any]]) -> tuple[Propuesta | None, list[str]]:
    """(propuesta, []) si el formulario es válido; (None, errores) si no, con todos los mensajes.

    Se guardan los valores del Estatuto, no los que envió el navegador: así la página y el texto
    citados no pueden alterarse."""
    item, errores = _validar_referencia(formulario, estructura, reglas)
    contenido, errores_contenido = _validar_contenido(formulario)
    errores += errores_contenido
    if errores or item is None:
        return None, errores
    capitulo, articulo, paragrafo, numeral, literal = (
        str(item.get(campo) or "").strip() for campo in CAMPOS_REFERENCIA)
    pagina = str(item.get("page") or "")
    return Propuesta(
        capitulo=capitulo, articulo=articulo, paragrafo=paragrafo, numeral=numeral, literal=literal,
        pagina=int(pagina) if pagina.isdigit() else None,
        referencia_texto=str(item.get("snippet") or item.get("label") or "").strip()[:MAX_TEXTO_REFERENCIA],
        tipo_cambio=contenido.tipo_cambio, texto=contenido.texto, justificacion=contenido.justificacion,
        modalidad=contenido.modalidad, grupo=contenido.grupo,
    ), []
