"""Configuración leída del entorno (.env y variables del contenedor) al arrancar.

Sin Flask ni base de datos: recibe las variables como un diccionario, así que se prueba sin
importar app.py. En producción, una configuración insegura impide arrancar (RuntimeError).
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

NOMBRE_PREDETERMINADO = "Propuestas de ajuste al Estatuto"
VALORES_VERDADEROS = {"1", "true", "yes", "si", "sí", "on"}
CLAVE_SECRETA_MIN = 32
# Valores de ejemplo de las plantillas y de versiones anteriores: nunca sirven como SECRET_KEY.
CLAVES_DE_EJEMPLO = {
    "", "x", "coopetrol-local-dev-key", "cambie-esta-clave", "cambie-esta-clave-para-produccion",
}
MAX_CUERPO_PETICION = 30 * 1024 * 1024
DURACION_SESION = timedelta(minutes=30)

# Público de la instancia: la misma aplicación se publica para asociados (por defecto) y para
# empleados (AUDIENCIA=empleados en .env.empleados). Solo cambia cómo se nombra a quien participa.
TEXTOS_AUDIENCIA = {
    "asociados": {"persona": "asociado", "Persona": "Asociado", "PERSONA": "ASOCIADO",
                  "personas": "asociados", "Personas": "Asociados"},
    "empleados": {"persona": "empleado", "Persona": "Empleado", "PERSONA": "EMPLEADO",
                  "personas": "empleados", "Personas": "Empleados"},
}

log = logging.getLogger("estatutos")


@dataclass(frozen=True)
class Entorno:
    produccion: bool
    secret_key: str
    app_name: str
    public_url: str
    application_root: str
    session_cookie_name: str
    session_cookie_secure: bool
    audiencia: str
    textos: dict[str, str]
    detras_de_proxy: bool
    hsts_max_age: int
    usa_postgres: bool
    database_url: str
    sqlite_path: Path
    notificaciones_reintento_min: int
    admin_iniciales: str
    depuracion: bool

    def para_flask(self) -> dict[str, Any]:
        """Valores para app.config."""
        return {
            "SECRET_KEY": self.secret_key,
            "APP_NAME": self.app_name,
            # Los enlaces de los correos se arman SOLO con PUBLIC_URL, nunca con el Host de la
            # petición: así nadie puede hacer que el enlace de recuperación apunte a otro sitio.
            "PUBLIC_URL": self.public_url,
            "MAX_CONTENT_LENGTH": MAX_CUERPO_PETICION,
            # Ruta base de publicación (p. ej. /estatutos detrás del proxy). También fija la ruta
            # de la cookie de sesión para no mezclarla con otras aplicaciones.
            "APPLICATION_ROOT": self.application_root,
            "SESSION_COOKIE_NAME": self.session_cookie_name,
            "SESSION_COOKIE_HTTPONLY": True,
            "SESSION_COOKIE_SAMESITE": "Lax",
            "SESSION_COOKIE_SECURE": self.session_cookie_secure,
            "PERMANENT_SESSION_LIFETIME": DURACION_SESION,
        }


def bandera(valor: str | None, defecto: bool = False) -> bool:
    """true, 1, yes, sí, on → True; cualquier otro texto → False; sin definir → defecto."""
    if valor is None:
        return defecto
    return valor.strip().lower() in VALORES_VERDADEROS


def sin_comillas(valor: str | None) -> str:
    """Quita espacios y comillas envolventes (docker run --env-file las deja literales)."""
    texto = (valor or "").strip()
    if len(texto) >= 2 and texto[0] == texto[-1] and texto[0] in "'\"":
        texto = texto[1:-1]
    return texto


def entero(valor: str | None, nombre: str, defecto: int) -> int:
    texto = (valor or "").strip()
    if not texto:
        return defecto
    try:
        return int(texto)
    except ValueError:
        raise RuntimeError(f"{nombre} debe ser un número entero (valor recibido: {texto!r}).") from None


def url_publica_valida(valor: str) -> bool:
    """PUBLIC_URL absoluta (https:// o http://), sin parámetros ni fragmento."""
    try:
        partes = urlparse(valor)
    except ValueError:
        return False
    return partes.scheme in {"https", "http"} and bool(partes.netloc) and not partes.query and not partes.fragment


def clave_secreta(valor: str, produccion: bool) -> str:
    """SECRET_KEY válida. En producción, una clave de ejemplo o corta impide arrancar; en
    desarrollo se usa una clave aleatoria por ejecución, nunca una clave fija conocida."""
    if valor not in CLAVES_DE_EJEMPLO and len(valor) >= CLAVE_SECRETA_MIN:
        return valor
    if produccion:
        raise RuntimeError(
            f"SECRET_KEY no está definida o es insegura (mínimo {CLAVE_SECRETA_MIN} caracteres aleatorios)."
        )
    log.warning("SECRET_KEY insegura; se usa una clave temporal (las sesiones se pierden al reiniciar).")
    return secrets.token_hex(32)


def textos_de(audiencia: str) -> dict[str, str]:
    if audiencia not in TEXTOS_AUDIENCIA:
        raise RuntimeError(f"AUDIENCIA debe ser 'asociados' o 'empleados' (valor recibido: {audiencia!r}).")
    return dict(TEXTOS_AUDIENCIA[audiencia])


def leer_entorno(env: Mapping[str, str], carpeta_instancia: Path) -> Entorno:
    """Lee y valida la configuración. carpeta_instancia guarda la base SQLite si no se indica
    SQLITE_PATH."""
    produccion = (env.get("APP_ENV") or "development").strip().lower() == "production"
    secret_key = clave_secreta(sin_comillas(env.get("SECRET_KEY")), produccion)
    public_url = sin_comillas(env.get("PUBLIC_URL")).rstrip("/")
    if produccion and not url_publica_valida(public_url):
        raise RuntimeError(
            "PUBLIC_URL no está definida o no es válida (p. ej. https://sistemas.coopetrol.coop:8546/estatutos): "
            "sin ella no se pueden enviar los enlaces de acceso al panel."
        )
    audiencia = (env.get("AUDIENCIA") or "asociados").strip().lower()
    return Entorno(
        produccion=produccion,
        secret_key=secret_key,
        app_name=env.get("APP_NAME") or NOMBRE_PREDETERMINADO,
        public_url=public_url,
        application_root=env.get("APPLICATION_ROOT") or "/",
        session_cookie_name=env.get("SESSION_COOKIE_NAME") or "session",
        session_cookie_secure=bandera(env.get("SESSION_COOKIE_SECURE"), produccion),
        audiencia=audiencia,
        textos=textos_de(audiencia),
        detras_de_proxy=bandera(env.get("BEHIND_PROXY")),
        # HSTS aplica a todo el host (todos los puertos): solo se activa si HSTS_MAX_AGE > 0.
        hsts_max_age=entero(env.get("HSTS_MAX_AGE"), "HSTS_MAX_AGE", 0),
        usa_postgres=(env.get("DB_ENGINE") or "sqlite").strip().lower() in {"postgres", "postgresql"},
        database_url=(env.get("DATABASE_URL") or "").strip(),
        sqlite_path=Path(env.get("SQLITE_PATH") or carpeta_instancia / "app.db"),
        notificaciones_reintento_min=entero(
            env.get("NOTIFICACIONES_REINTENTO_MIN"), "NOTIFICACIONES_REINTENTO_MIN", 10
        ),
        admin_iniciales=env.get("ADMIN_INICIALES") or "",
        # El depurador de Werkzeug permite ejecutar código: solo con FLASK_DEBUG=true explícito.
        depuracion=bandera(env.get("FLASK_DEBUG")),
    )


def version_desplegada(archivo: Path) -> str:
    """Contenido del archivo VERSION: permite saber qué está corriendo y a cuál volver."""
    try:
        return archivo.read_text(encoding="utf-8").strip() or "desconocida"
    except OSError:
        return "desconocida"
