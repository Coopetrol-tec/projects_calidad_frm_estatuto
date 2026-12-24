"""Contraseñas del panel: reglas para definirlas y comparación con la guardada.

Funciones puras: no usan Flask ni la base de datos.
"""

from __future__ import annotations

import secrets

from werkzeug.security import check_password_hash, generate_password_hash

from utils import claves_comunes

CLAVE_MIN = 10
CLAVE_MAX = 128
# Se compara contra este hash cuando el correo no existe, para que la respuesta tarde lo mismo
# y no delate qué correos tienen cuenta.
HASH_FICTICIO = generate_password_hash(secrets.token_hex(16))


def validar_clave(clave: str, confirmacion: str, correo: str = "") -> list[str]:
    """Mensajes de lo que le falta a la contraseña; lista vacía si se puede usar."""
    errores = []
    if len(clave) < CLAVE_MIN:
        errores.append(f"La contraseña debe tener al menos {CLAVE_MIN} caracteres.")
    if len(clave) > CLAVE_MAX:
        errores.append(f"La contraseña admite máximo {CLAVE_MAX} caracteres.")
    if not any(c.isalpha() for c in clave) or not any(c.isdigit() for c in clave):
        errores.append("La contraseña debe combinar letras y números.")
    if correo and clave.strip().lower() in {correo.lower(), correo.split("@", 1)[0].lower()}:
        errores.append("La contraseña no puede ser su correo.")
    elif claves_comunes.es_comun(clave, correo):
        errores.append(
            "La contraseña es muy común o es una palabra conocida, un nombre o parte de su correo con "
            "números o símbolos al inicio o al final. Use una frase de varias palabras."
        )
    if clave != confirmacion:
        errores.append("Las dos contraseñas no coinciden.")
    return errores


def clave_coincide(guardado: str | None, clave: str) -> bool:
    """True si la contraseña corresponde al hash guardado.

    Sin hash guardado (correo inexistente o cuenta sin contraseña) se compara igual contra
    HASH_FICTICIO: la respuesta tarda lo mismo y nunca coincide."""
    try:
        coincide = check_password_hash(guardado or HASH_FICTICIO, clave)
    except ValueError:
        return False
    return coincide and bool(guardado) and bool(clave) and len(clave) <= CLAVE_MAX
