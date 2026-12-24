"""Límites de intentos fallidos (validación de asociados, ingreso al panel y enlaces de acceso).

Se guardan en la tabla limites_intentos: los comparten todos los procesos y sobreviven a reinicios y
despliegues. La tabla no guarda la IP, el correo ni la cédula: solo un HMAC con SECRET_KEY.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import time

from flask import current_app

import bd


class AttemptLimiter:
    """Límite de intentos fallidos por clave (IP, correo, cédula), guardado en la base.

    Lo comparten todos los workers y sobrevive a reinicios y despliegues. Al llegar a
    max_attempts fallos dentro de la ventana la clave queda bloqueada; cada bloqueo seguido
    dura el doble que el anterior, hasta max_block_seconds, y la cuenta de bloqueos vuelve a
    empezar tras un día sin bloqueos. La tabla no guarda la IP, el correo ni la cédula: solo
    un HMAC con SECRET_KEY.
    """

    CALMA = 24 * 3600          # sin bloqueos durante este tiempo, la espera vuelve a la mínima
    CONSERVAR = 2 * 24 * 3600  # filas sin actividad que se pueden borrar

    def __init__(self, ambito: str, max_attempts: int, window_seconds: int, max_block_seconds: int = 0) -> None:
        self.ambito = ambito
        self.max_attempts = max_attempts
        self.window = window_seconds
        self.max_block = max(window_seconds, max_block_seconds)

    def _clave(self, key: str) -> str:
        mensaje = f"{self.ambito}:{key}".encode()
        return hmac.new(current_app.config["SECRET_KEY"].encode("utf-8"), mensaje, hashlib.sha256).hexdigest()

    def remaining(self, key: str) -> int:
        """Segundos que faltan para desbloquear la clave (0 si no está bloqueada)."""
        row = bd.fetchone(
            "SELECT bloqueado_hasta FROM limites_intentos WHERE ambito = ? AND clave = ?",
            (self.ambito, self._clave(key)),
        )
        restante = float(row["bloqueado_hasta"]) - time.time() if row else 0
        return math.ceil(restante) if restante > 0 else 0

    def is_blocked(self, key: str) -> bool:
        return self.remaining(key) > 0

    def register_failure(self, key: str) -> int:
        """Cuenta un fallo; devuelve los segundos de bloqueo si este fallo bloqueó la clave."""
        clave = self._clave(key)
        ahora = time.time()
        db = bd.conexion()
        try:
            # Un fallo fuera de la ventana abre una ventana nueva.
            bd.ejecutar_en(
                db,
                """
                INSERT INTO limites_intentos
                    (ambito, clave, fallos, ventana_inicio, bloqueos, bloqueado_hasta, actualizado)
                VALUES (?, ?, 1, ?, 0, 0, ?)
                ON CONFLICT (ambito, clave) DO UPDATE SET
                    fallos = CASE WHEN ? - limites_intentos.ventana_inicio > ? THEN 1
                                  ELSE limites_intentos.fallos + 1 END,
                    ventana_inicio = CASE WHEN ? - limites_intentos.ventana_inicio > ? THEN ?
                                          ELSE limites_intentos.ventana_inicio END,
                    actualizado = ?
                """,
                (self.ambito, clave, ahora, ahora, ahora, self.window, ahora, self.window, ahora, ahora),
            )
            # La fila queda bloqueada hasta el commit: dos workers no pueden contar el mismo bloqueo.
            bloquea = bd.ejecutar_en(
                db,
                """
                UPDATE limites_intentos
                SET bloqueos = CASE WHEN ? - bloqueado_hasta > ? THEN 1 ELSE bloqueos + 1 END,
                    fallos = 0, ventana_inicio = ?
                WHERE ambito = ? AND clave = ? AND fallos >= ?
                """,
                (ahora, self.CALMA, ahora, self.ambito, clave, self.max_attempts),
            ).rowcount == 1
            espera = 0
            if bloquea:
                row = bd.ejecutar_en(
                    db, "SELECT bloqueos FROM limites_intentos WHERE ambito = ? AND clave = ?", (self.ambito, clave),
                ).fetchone()
                seguidos = max(1, min(int(row["bloqueos"]), 30))
                espera = min(self.window * 2 ** (seguidos - 1), self.max_block)
                bd.ejecutar_en(
                    db, "UPDATE limites_intentos SET bloqueado_hasta = ? WHERE ambito = ? AND clave = ?",
                    (ahora + espera, self.ambito, clave),
                )
            if secrets.randbelow(100) == 0:  # limpieza ocasional de claves sin actividad
                bd.ejecutar_en(
                    db, "DELETE FROM limites_intentos WHERE actualizado < ? AND bloqueado_hasta < ?",
                    (ahora - self.CONSERVAR, ahora - self.CALMA),
                )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return espera

    def reset(self, key: str) -> None:
        bd.execute("DELETE FROM limites_intentos WHERE ambito = ? AND clave = ?", (self.ambito, self._clave(key)))


def texto_espera(segundos: int) -> str:
    """"15 minutos", "1 hora y 5 minutos"... para los mensajes de bloqueo."""
    minutos = max(1, math.ceil(segundos / 60))
    if minutos < 60:
        return "1 minuto" if minutos == 1 else f"{minutos} minutos"
    horas, resto = divmod(minutos, 60)
    texto = "1 hora" if horas == 1 else f"{horas} horas"
    if resto:
        texto += " y 1 minuto" if resto == 1 else f" y {resto} minutos"
    return texto


# Varias personas del panel pueden salir por la misma IP: el límite fuerte es por correo.
# El bloqueo por correo crece poco (máximo 1 hora) porque un tercero lo puede provocar; quien
# es dueño de la cuenta lo levanta al definir la contraseña con el enlace de recuperación.
admin_login_limiter = AttemptLimiter("admin_ip", 20, 15 * 60, max_block_seconds=2 * 3600)
admin_correo_limiter = AttemptLimiter("admin_correo", 5, 15 * 60, max_block_seconds=3600)
# Solicitudes de enlace (cuentan todas, no solo las fallidas) y enlaces inválidos.
recuperacion_ip_limiter = AttemptLimiter("recuperacion_ip", 10, 3600, max_block_seconds=4 * 3600)
recuperacion_correo_limiter = AttemptLimiter("recuperacion_correo", 3, 3600)
token_ip_limiter = AttemptLimiter("enlace_ip", 20, 15 * 60, max_block_seconds=4 * 3600)
# Asociados: un tercero puede bloquear una cédula ajena, así que la espera máxima es de 2 horas.
member_ip_limiter = AttemptLimiter("asociado_ip", 10, 15 * 60, max_block_seconds=2 * 3600)
member_cedula_limiter = AttemptLimiter("asociado_cedula", 5, 15 * 60, max_block_seconds=2 * 3600)
