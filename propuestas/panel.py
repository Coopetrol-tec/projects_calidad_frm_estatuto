"""Reglas del panel para las propuestas: búsqueda, paginación y decisiones de la Comisión.

Funciones puras: no usan Flask ni la base de datos. Lo que necesitan de la base (por ejemplo, el
estado de las propuestas con las que se unifica) lo reciben como función.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

ESTADOS = {"pendiente": "Pendiente", "aceptada": "Aceptada", "rechazada": "Rechazada", "unificada": "Unificada"}
DECISIONES = ("aceptada", "rechazada", "unificada", "pendiente")
MAX_OBSERVACION = 2000
MAX_UNIFICA = 20
MAX_TEXTO_UNIFICA = 300
MAX_BUSQUEDA = 200
MAX_DIGITOS_NUMERO = 12
PROPUESTAS_POR_PAGINA = 100

EstadosDe = Callable[[list[int]], Mapping[int, str]]


def leer_numeros(texto: str | None) -> list[int] | None:
    """'150, #162 y 170' → [150, 162, 170]; None si trae algo distinto de números."""
    texto = re.sub(r"\by\b", ",", (texto or "").lower())
    if not re.fullmatch(r"[\s#,;0-9]*", texto):
        return None
    numeros: list[int] = []
    for numero in re.findall(r"\d+", texto):
        if len(numero) <= MAX_DIGITOS_NUMERO and int(numero) not in numeros:
            numeros.append(int(numero))
    return numeros


def numero_buscado(busqueda: str) -> int | None:
    """La búsqueda «150» o «#150» también encuentra la propuesta número 150."""
    numero = busqueda.lstrip("#").strip()
    return int(numero) if numero.isdigit() and len(numero) <= MAX_DIGITOS_NUMERO else None


@dataclass(frozen=True)
class Pagina:
    numero: int
    paginas: int
    total: int
    por_pagina: int

    @property
    def desplazamiento(self) -> int:
        return (self.numero - 1) * self.por_pagina

    @property
    def desde(self) -> int:
        return self.desplazamiento + 1 if self.total else 0

    @property
    def hasta(self) -> int:
        return min(self.numero * self.por_pagina, self.total)


def paginar(total: int, pedida: int | None, por_pagina: int) -> Pagina:
    """Página válida más cercana a la pedida: una fuera de rango muestra la primera o la última."""
    paginas = max(1, math.ceil(total / por_pagina))
    return Pagina(numero=min(max(pedida or 1, 1), paginas), paginas=paginas, total=total, por_pagina=por_pagina)


@dataclass(frozen=True)
class Decision:
    """Decisión pedida desde el detalle de una propuesta, ya leída del formulario."""

    estado: str
    observacion: str
    unifica_texto: str
    destinos: list[int] = field(default_factory=list)

    @property
    def unifica_con(self) -> str | None:
        """Texto para el historial y la auditoría: «#150, #162», o None si no unifica."""
        return ", ".join(f"#{destino}" for destino in self.destinos) or None


def _validar_unificacion(propuesta_id: int, texto: str, estados_de: EstadosDe) -> tuple[list[int], list[str]]:
    """(destinos, errores) para la decisión «Unifica»."""
    destinos = leer_numeros(texto)
    if destinos is None:
        return [], ["En «Unifica con» escriba solo números de propuesta separados por coma (p. ej. 150, 162)."]
    if not destinos:
        return [], ["Indique el número de la propuesta con la que se unifica."]
    if propuesta_id in destinos:
        return [], ["Una propuesta no puede unificarse consigo misma."]
    if len(destinos) > MAX_UNIFICA:
        return [], [f"Se puede unificar con máximo {MAX_UNIFICA} propuestas a la vez."]
    encontradas = estados_de(destinos)
    errores = []
    faltan = [f"#{d}" for d in destinos if d not in encontradas]
    if faltan:
        errores.append(f"No existe la propuesta {', '.join(faltan)}.")
    # Una propuesta ya unificada remite a otra: se unifica con esa otra. Así no se forman ciclos.
    ya_unificadas = [f"#{d}" for d in destinos if encontradas.get(d) == "unificada"]
    if ya_unificadas:
        errores.append(f"La propuesta {', '.join(ya_unificadas)} ya está unificada con otra; unifique con aquella.")
    return destinos, errores


def validar_decision(formulario: Mapping[str, Any], propuesta_id: int,
                     estados_de: EstadosDe) -> tuple[Decision, list[str]]:
    """Acepta, Rechaza, Unifica o vuelve a Pendiente. La observación es obligatoria siempre.

    Devuelve la decisión y los errores; con errores, la decisión sirve para volver a llenar el
    formulario."""
    estado = str(formulario.get("decision") or "")
    observacion = str(formulario.get("observacion") or "").strip()
    unifica_texto = str(formulario.get("unifica_con") or "").strip()[:MAX_TEXTO_UNIFICA]
    errores = []
    destinos: list[int] = []
    if estado not in DECISIONES:
        errores.append("Elija Acepta, Rechaza o Unifica.")
    if not observacion:
        errores.append("Escriba las observaciones: son obligatorias para registrar la decisión.")
    elif len(observacion) > MAX_OBSERVACION:
        errores.append(f"Las observaciones admiten máximo {MAX_OBSERVACION} caracteres.")
    if estado == "unificada":
        destinos, errores_union = _validar_unificacion(propuesta_id, unifica_texto, estados_de)
        errores += errores_union
    return Decision(estado, observacion, unifica_texto, destinos), errores
