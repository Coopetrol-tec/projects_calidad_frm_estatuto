"""Sesión del asociado, guardada en la tabla member_sessions.

La cookie solo lleva un identificador aleatorio (sin cédula, nombre ni fecha de expedición) y la
sesión se puede cerrar desde el servidor. Vence por inactividad y por duración máxima.
"""

from __future__ import annotations

import secrets
import time
from typing import Any

from flask import flash, g, jsonify, redirect, request, session, url_for
from werkzeug.wrappers import Response

import bd
import fechas
from sesiones.tokens import hash_token

MIEMBRO_INACTIVIDAD = 30 * 60  # igual que la vida de la cookie
MIEMBRO_DURACION_MAXIMA = 8 * 3600
# Propuestas de la sesión que se recuerdan para el correo de confirmación.
MAX_PROPUESTAS_EN_SESION = 100
# Para el formulario de propuesta (fetch): si la sesión ya no existe, lo escrito sigue en pantalla.
MENSAJE_SESION_VENCIDA = (
    "Su sesión ya no está activa (se cierra tras 30 minutos sin actividad), así que lo que escribió no "
    "se envió. Sigue en el formulario: cópielo, recargue la página, valide de nuevo sus datos y péguelo."
)
# La página cierra la sesión sola tras MIEMBRO_INACTIVIDAD sin uso (static/js/sesion.js).
MENSAJE_CIERRE_INACTIVIDAD = (
    "Su sesión se cerró porque la aplicación estuvo 30 minutos sin uso. Para continuar, valide de nuevo sus datos."
)


def es_peticion_asincrona() -> bool:
    """El formulario de propuesta envía con fetch y espera JSON, no una página."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


def sesion_vencida_json(codigo: int) -> tuple[Response, int]:
    return jsonify({"ok": False, "sesion_vencida": True, "errors": [MENSAJE_SESION_VENCIDA]}), codigo


def iniciar_sesion_miembro(cedula: str) -> None:
    """Sesión nueva tras validar al asociado; borra de paso las sesiones vencidas."""
    sid = secrets.token_urlsafe(32)
    ahora = time.time()
    db = bd.conexion()
    try:
        bd.ejecutar_en(
            db, "DELETE FROM member_sessions WHERE ultimo_uso < ? OR creada < ?",
            (ahora - MIEMBRO_INACTIVIDAD, ahora - MIEMBRO_DURACION_MAXIMA),
        )
        bd.ejecutar_en(
            db,
            "INSERT INTO member_sessions (sid_hash, cedula, consent_at, proposal_ids, creada, ultimo_uso) "
            "VALUES (?, ?, ?, '', ?, ?)",
            (hash_token(sid), cedula, fechas.ahora(), ahora, ahora),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    # Sesión nueva al autenticarse (evita fijación de sesión).
    session.clear()
    session["member_sid"] = sid
    session.permanent = True
    g.pop("miembro", None)


def _vigente(fila: Any, ahora: float) -> bool:
    return bool(
        fila and ahora - float(fila["ultimo_uso"]) <= MIEMBRO_INACTIVIDAD
        and ahora - float(fila["creada"]) <= MIEMBRO_DURACION_MAXIMA
    )


def miembro_actual() -> dict[str, Any] | None:
    """Asociado en sesión ({cedula, consent_at, proposal_ids, sid_hash}) o None."""
    if "miembro" in g:
        return g.miembro
    miembro = None
    sid = session.get("member_sid")
    if isinstance(sid, str) and sid:
        sid_hash = hash_token(sid)
        fila = bd.fetchone(
            "SELECT cedula, consent_at, proposal_ids, creada, ultimo_uso FROM member_sessions WHERE sid_hash = ?",
            (sid_hash,),
        )
        ahora = time.time()
        if _vigente(fila, ahora):
            ids = [int(i) for i in (fila["proposal_ids"] or "").split(",") if i.isdigit()]
            miembro = {
                "sid_hash": sid_hash,
                "cedula": fila["cedula"],
                "consent_at": fila["consent_at"],
                "proposal_ids": ids[-MAX_PROPUESTAS_EN_SESION:],
            }
            if ahora - float(fila["ultimo_uso"]) > 60:
                bd.execute("UPDATE member_sessions SET ultimo_uso = ? WHERE sid_hash = ?", (ahora, sid_hash))
        else:
            if fila:
                bd.execute("DELETE FROM member_sessions WHERE sid_hash = ?", (sid_hash,))
            session.pop("member_sid", None)
    g.miembro = miembro
    return miembro


def miembro_en_sesion() -> dict[str, Any]:
    """Asociado en una ruta ya protegida con exigir_miembro."""
    miembro = miembro_actual()
    if miembro is None:
        raise RuntimeError("Ruta del asociado sin exigir_miembro: no hay sesión.")
    return miembro


def renovar_sesion_miembro(miembro: dict[str, Any]) -> None:
    """La página informa que la persona la está usando: cuenta como actividad desde ahora."""
    bd.execute("UPDATE member_sessions SET ultimo_uso = ? WHERE sid_hash = ?", (time.time(), miembro["sid_hash"]))


def registrar_propuesta_en_sesion(miembro: dict[str, Any], proposal_id: int) -> None:
    """Propuestas de esta sesión: se confirman en un solo correo al finalizar."""
    bd.execute(
        "UPDATE member_sessions SET proposal_ids = CASE WHEN proposal_ids = '' THEN ? "
        "ELSE proposal_ids || ',' || ? END WHERE sid_hash = ?",
        (str(int(proposal_id)), str(int(proposal_id)), miembro["sid_hash"]),
    )


def cerrar_sesion_miembro() -> None:
    sid = session.get("member_sid")
    if isinstance(sid, str) and sid:
        bd.execute("DELETE FROM member_sessions WHERE sid_hash = ?", (hash_token(sid),))
    g.pop("miembro", None)
    session.clear()


def exigir_miembro(persona: str) -> Response | None:
    """None si hay un asociado en sesión; si no, la redirección a la página de validación.

    persona es cómo se nombra a quien participa en la instancia («asociado» o «empleado»)."""
    if not miembro_actual():
        flash(f"Primero valide su condición de {persona}.", "warning")
        return redirect(url_for("index"))
    return None
