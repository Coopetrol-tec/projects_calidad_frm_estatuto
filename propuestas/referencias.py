"""Referencias a un apartado del Estatuto: capítulo, artículo, parágrafo, numeral y literal.

Las usan las propuestas (qué apartado se quiere cambiar), las restricciones del panel (qué
apartados no admiten cambios) y la corrección de referencias al reprocesar el Estatuto.
Funciones puras: no usan Flask ni la base de datos.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

CAMPOS_REFERENCIA = ("capitulo", "articulo", "paragrafo", "numeral", "literal")


def valor_referencia(valor: Any) -> str:
    """Valor comparable de un campo: sin espacios a los lados y sin distinguir mayúsculas."""
    return str(valor or "").strip().casefold()


def clave_referencia(fuente: Any) -> tuple[str, ...]:
    """Clave comparable de una referencia (ítem del JSON del Estatuto o fila de la base)."""
    if isinstance(fuente, Mapping):
        return tuple(valor_referencia(fuente.get(campo)) for campo in CAMPOS_REFERENCIA)
    return tuple(valor_referencia(fuente[campo]) for campo in CAMPOS_REFERENCIA)


def resolver_referencia(estructura: Mapping[str, Any], referencia: Mapping[str, Any],
                        pagina: Any = "") -> dict[str, Any] | None:
    """Ítem del Estatuto procesado que corresponde a la referencia, o None si no existe.

    Un mismo apartado puede continuar en la página siguiente (dos ítems con la misma
    referencia): se prefiere el de la página indicada y, si ninguno coincide, el primero."""
    buscada = clave_referencia(referencia)
    if not any(buscada):
        return None
    coincidencias = [item for item in estructura.get("items", []) if clave_referencia(item) == buscada]
    if not coincidencias:
        return None
    pagina = str(pagina or "").strip()
    for item in coincidencias:
        if str(item.get("page") or "") == pagina:
            return item
    return coincidencias[0]


def regla_que_bloquea(reglas: Iterable[Mapping[str, Any]],
                      referencia: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Primera restricción activa que cubre la referencia, o None si el apartado admite cambios.

    Un campo vacío en la regla cubre cualquier valor: la regla {"articulo": "5"} bloquea el
    artículo 5 con todos sus parágrafos, numerales y literales."""
    buscada = dict(zip(CAMPOS_REFERENCIA, clave_referencia(referencia), strict=True))
    for regla in reglas:
        if all(not valor_referencia(regla.get(campo)) or valor_referencia(regla.get(campo)) == buscada[campo]
               for campo in CAMPOS_REFERENCIA):
            return regla
    return None
