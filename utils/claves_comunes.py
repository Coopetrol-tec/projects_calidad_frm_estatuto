"""Contraseñas comunes, sin consultar servicios externos.

Se rechaza una contraseña del panel si:
- es una de las más usadas;
- es una palabra o nombre común con números o símbolos solo al principio o al final
  («Colombia2026!», «2026valentina»);
- es el nombre de la entidad o de la aplicación con números («Coopetrol2026»), o una parte del
  correo de la persona;
- usa menos de 4 caracteres distintos («aaaa1111aa»).

La comparación ignora mayúsculas y tildes. La lista `claves_comunes.txt` se genera con este mismo
archivo a partir de «100k-most-used-passwords-NCSC.txt» del proyecto SecLists (licencia MIT,
Copyright (c) 2018 Daniel Miessler), que reúne las contraseñas más vistas en filtraciones:

    python utils/claves_comunes.py generar <ruta de la lista descargada>
"""

import functools
import re
import sys
import unicodedata
from pathlib import Path

LISTA = Path(__file__).with_name("claves_comunes.txt")

# Una contraseña exacta solo puede ser aceptada si cumple las demás reglas del panel (CLAVE_MIN y
# letras con números); las más cortas no se guardan porque ya se rechazan por longitud.
LONGITUD_EXACTA = 10
LONGITUD_PALABRA = 4

PALABRAS_DE_CONTEXTO = frozenset({
    "coopetrol", "cooperativa", "estatuto", "estatutos", "asociado", "asociados", "asociada",
    "comision", "administrador", "administradora", "admin", "panel", "propuesta", "propuestas",
    "clave", "contrasena", "password", "usuario",
})

ENCABEZADO = """\
# Contraseñas comunes que el panel rechaza (ver utils/claves_comunes.py, que también la genera).
# Fuente: 100k-most-used-passwords-NCSC.txt, proyecto SecLists, licencia MIT,
# Copyright (c) 2018 Daniel Miessler. En minúsculas y sin tildes: contraseñas exactas de
# 10 o más caracteres con letras y números, y palabras de 4 o más letras.
"""


def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes: «Contraseña» y «contrasena» cuentan igual."""
    descompuesto = unicodedata.normalize("NFKD", texto.strip().lower())
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def base(normalizada: str) -> str:
    """La parte central, sin los números y símbolos del principio y del final."""
    return re.sub(r"^[^a-z]+|[^a-z]+$", "", normalizada)


@functools.cache
def _comunes() -> frozenset[str]:
    with LISTA.open(encoding="utf-8") as archivo:
        return frozenset(
            linea.strip() for linea in archivo if linea.strip() and not linea.startswith("#")
        )


def es_comun(clave: str, correo: str = "") -> bool:
    normalizada = normalizar(clave)
    central = base(normalizada)
    if len(set(normalizada)) < 4:
        return True
    if central in PALABRAS_DE_CONTEXTO:
        return True
    comunes = _comunes()
    if normalizada in comunes or central in comunes:
        return True
    if correo:
        usuario = normalizar(correo.split("@", 1)[0])
        partes = {p for p in re.split(r"[^a-z0-9]+", usuario) if len(p) >= LONGITUD_PALABRA}
        partes |= {usuario, re.sub(r"[^a-z0-9]+", "", usuario)}
        if normalizada in partes or central in partes:
            return True
    return False


def generar(origen: Path, destino: Path = LISTA) -> int:
    """Filtra la lista descargada y escribe `destino`. Devuelve cuántas entradas quedaron."""
    entradas: set[str] = set()
    with origen.open(encoding="utf-8", errors="replace") as archivo:
        for linea in archivo:
            clave = normalizar(linea)
            # «$hex[...]» es como la fuente escribe las que no son texto; se omiten.
            if not clave or clave.startswith(("#", "$hex[")) or "\ufffd" in clave:
                continue
            letras = any(c.isalpha() for c in clave)
            numeros = any(c.isdigit() for c in clave)
            if len(clave) >= LONGITUD_EXACTA and letras and numeros:
                entradas.add(clave)
            central = base(clave)
            if len(central) >= LONGITUD_PALABRA and central.isascii() and central.isalpha():
                entradas.add(central)
    destino.write_text(ENCABEZADO + "\n".join(sorted(entradas)) + "\n", encoding="utf-8", newline="\n")
    return len(entradas)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "generar":
        sys.exit("Uso: python utils/claves_comunes.py generar <ruta de la lista descargada>")
    print(f"{generar(Path(sys.argv[2]))} entradas en {LISTA}")
