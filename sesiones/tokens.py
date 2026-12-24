"""Token CSRF de los formularios y huella de los tokens que se guardan en la base."""

from __future__ import annotations

import hashlib
import secrets

from flask import session


def csrf_token() -> str:
    """Token CSRF de la sesión; se crea la primera vez que una página lo pide."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_hex(24)
        session["_csrf_token"] = token
    return str(token)


def csrf_valido(recibido: str | None) -> bool:
    """True si el token enviado con el formulario es el de la sesión."""
    esperado = session.get("_csrf_token")
    if not esperado or not recibido:
        return False
    # Se comparan bytes: compare_digest rechaza textos con caracteres fuera de ASCII.
    return secrets.compare_digest(str(esperado).encode("utf-8"), recibido.encode("utf-8"))


def hash_token(token: str) -> str:
    """SHA-256 del token: en la base se guarda la huella, nunca el token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
