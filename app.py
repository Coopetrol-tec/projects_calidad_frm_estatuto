import csv
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import click
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash, safe_join
from werkzeug.utils import secure_filename

import migraciones
import notificaciones
from utils import claves_comunes
from utils.statute_parser import PARSER_VERSION, PdfFueraDeLimites, process_statute_pdf, revisar_limites

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
INSTANCE_DIR = BASE_DIR / "instance"
PAGE_IMAGES_DIR = BASE_DIR / "static" / "generated" / "pages"
STATUTE_PDF = DATA_DIR / "estatuto.pdf"
STATUTE_STRUCTURE = DATA_DIR / "estatuto_structure.json"
# Copia de cada versión cargada del Estatuto (nombre = SHA-256 del PDF), para la trazabilidad.
STATUTE_VERSIONS_DIR = DATA_DIR / "versiones"
SQLITE_PATH = Path(os.getenv("SQLITE_PATH") or INSTANCE_DIR / "app.db")  # configurable para pruebas

for directory in (DATA_DIR, INSTANCE_DIR, PAGE_IMAGES_DIR):
    directory.mkdir(parents=True, exist_ok=True)

load_dotenv(BASE_DIR / ".env")

DATABASE_URL = (os.getenv("DATABASE_URL") or "").strip()
DB_ENGINE = (os.getenv("DB_ENGINE") or "sqlite").strip().lower()
USE_POSTGRES = DB_ENGINE in {"postgres", "postgresql"}


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


def _env_secret(name: str) -> str:
    """Lee un secreto quitando comillas envolventes (docker run --env-file las deja literales)."""
    value = (os.getenv(name) or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


# En producción (contenedores Docker) la configuración insegura impide arrancar.
IS_PRODUCTION = (os.getenv("APP_ENV") or "development").strip().lower() == "production"
_PLACEHOLDER_SECRETS = {
    "", "x", "coopetrol-local-dev-key", "cambie-esta-clave", "cambie-esta-clave-para-produccion",
}


def _load_secret_key() -> str:
    key = _env_secret("SECRET_KEY")
    if key in _PLACEHOLDER_SECRETS or len(key) < 32:
        if IS_PRODUCTION:
            raise RuntimeError(
                "SECRET_KEY no está definida o es insegura (mínimo 32 caracteres aleatorios)."
            )
        # Desarrollo local: clave aleatoria por ejecución, nunca una clave fija conocida.
        logging.getLogger("estatutos").warning(
            "SECRET_KEY insegura; se usa una clave temporal (las sesiones se pierden al reiniciar)."
        )
        return secrets.token_hex(32)
    return key


app = Flask(__name__)
app.config.update(
    SECRET_KEY=_load_secret_key(),
    APP_NAME=os.getenv("APP_NAME") or "Propuestas de ajuste al Estatuto",
    # Dirección pública de la instancia (p. ej. https://sistemas.coopetrol.coop:8546/estatutos).
    # Los enlaces de los correos se arman SOLO con ella, nunca con el Host de la petición:
    # así nadie puede hacer que el enlace de recuperación apunte a otro sitio.
    PUBLIC_URL=_env_secret("PUBLIC_URL").rstrip("/"),
    MAX_CONTENT_LENGTH=30 * 1024 * 1024,
    # Ruta base de publicación (p. ej. /estatutos detrás del proxy). También fija
    # la ruta de la cookie de sesión para no mezclarla con otras aplicaciones.
    APPLICATION_ROOT=os.getenv("APPLICATION_ROOT") or "/",
    SESSION_COOKIE_NAME=os.getenv("SESSION_COOKIE_NAME") or "session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=_env_flag("SESSION_COOKIE_SECURE", IS_PRODUCTION),
)

def _public_url_valida(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return parsed.scheme in {"https", "http"} and bool(parsed.netloc) and not parsed.query and not parsed.fragment


if IS_PRODUCTION and not _public_url_valida(app.config["PUBLIC_URL"]):
    raise RuntimeError(
        "PUBLIC_URL no está definida o no es válida (p. ej. https://sistemas.coopetrol.coop:8546/estatutos): "
        "sin ella no se pueden enviar los enlaces de acceso al panel."
    )

# Público de la instancia: la misma aplicación se publica para asociados (por defecto) y para
# empleados (AUDIENCIA=empleados en .env.empleados). Solo cambia cómo se nombra a quien participa.
TEXTOS_AUDIENCIA = {
    "asociados": {"persona": "asociado", "Persona": "Asociado", "PERSONA": "ASOCIADO",
                  "personas": "asociados", "Personas": "Asociados"},
    "empleados": {"persona": "empleado", "Persona": "Empleado", "PERSONA": "EMPLEADO",
                  "personas": "empleados", "Personas": "Empleados"},
}
AUDIENCIA = (os.getenv("AUDIENCIA") or "asociados").strip().lower()
if AUDIENCIA not in TEXTOS_AUDIENCIA:
    raise RuntimeError(f"AUDIENCIA debe ser 'asociados' o 'empleados' (valor recibido: {AUDIENCIA!r}).")
TEXTOS = TEXTOS_AUDIENCIA[AUDIENCIA]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
audit_log = logging.getLogger("estatutos.auditoria")

# Versión desplegada: permite saber qué está corriendo y a cuál volver si algo falla.
try:
    APP_VERSION = (BASE_DIR / "VERSION").read_text(encoding="utf-8").strip() or "desconocida"
except OSError:
    APP_VERSION = "desconocida"
audit_log.info("Iniciando aplicación versión=%s", APP_VERSION)

# Detrás de un proxy inverso (Tomcat en producción) se respetan X-Forwarded-For/Proto/Host/Port.
if _env_flag("BEHIND_PROXY", False):
    app.wsgi_app = ProxyFix(app.wsgi_app,  # type: ignore[method-assign]
                            x_for=1, x_proto=1, x_host=1, x_port=1)


app.permanent_session_lifetime = timedelta(minutes=30)
DEFAULT_SETTINGS = {
    "admission_url": "https://www.coopetrol.coop/admision-virtual/",
    "privacy_url": "https://www.coopetrol.coop/wp-content/uploads/2024/09/Manual_de_Politicas_y_Procedimientos_para_el_Tratamiento_de_Datos_Personales_WEB.pdf",
    "statute_title": "Estatuto Coopetrol",
}


# -----------------------------------------------------------------------------
# Base de datos: SQLite por defecto; PostgreSQL con DB_ENGINE=postgres y DATABASE_URL.
# -----------------------------------------------------------------------------
def _connect_database():
    if USE_POSTGRES:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                'DATABASE_URL apunta a PostgreSQL, pero falta psycopg. Instale: pip install "psycopg[binary]"'
            ) from exc
        return psycopg.connect(DATABASE_URL, row_factory=dict_row)

    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = _connect_database()
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _sql(sql: str) -> str:
    if USE_POSTGRES:
        return sql.replace("?", "%s")
    return sql


def fetchone(sql: str, params=()):
    cur = get_db().cursor()
    cur.execute(_sql(sql), params)
    return cur.fetchone()


def fetchall(sql: str, params=()):
    cur = get_db().cursor()
    cur.execute(_sql(sql), params)
    return cur.fetchall()


def execute(sql: str, params=(), commit=True):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(_sql(sql), params)
    if commit:
        conn.commit()
    return cur


def _direct_execute(conn, sql: str, params=()):
    cur = conn.cursor()
    cur.execute(sql.replace("?", "%s") if USE_POSTGRES else sql, params)
    return cur


def init_db():
    """Aplica las migraciones pendientes (ver migraciones.py) y los valores iniciales de la
    configuración. Se ejecuta al importar la aplicación, antes de atender peticiones."""
    aplicadas = migraciones.aplicar(_connect_database, USE_POSTGRES)
    if aplicadas:
        audit_log.info("Esquema de la base actualizado: migraciones %s", aplicadas)
    conn = _connect_database()
    try:
        for key, value in DEFAULT_SETTINGS.items():
            _direct_execute(
                conn,
                "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                (key, value),
            )
        conn.commit()
    finally:
        conn.close()


init_db()


# -----------------------------------------------------------------------------
# Utility helpers
# -----------------------------------------------------------------------------
def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_hex(24)
        session["_csrf_token"] = token
    return token


# Los formularios públicos y del panel son pequeños: solo las cargas de la base y del Estatuto
# necesitan hasta MAX_CONTENT_LENGTH. Se registra antes que csrf_protect, que lee el formulario.
MAX_CUERPO_FORMULARIO = 512 * 1024
RUTAS_CARGA_ARCHIVOS = {"admin_load_associates", "admin_load_statute"}


@app.before_request
def limitar_cuerpo():
    if request.method in ("POST", "PUT", "PATCH") and request.endpoint not in RUTAS_CARGA_ARCHIVOS:
        if (request.content_length or 0) > MAX_CUERPO_FORMULARIO:
            return "La solicitud es demasiado grande.", 413
        request.max_content_length = MAX_CUERPO_FORMULARIO  # también sin Content-Length (chunked)


@app.errorhandler(413)
def cuerpo_demasiado_grande(_error):
    return "La solicitud es demasiado grande.", 413


@app.before_request
def csrf_protect():
    if request.method == "POST":
        expected = session.get("_csrf_token")
        received = request.form.get("_csrf_token")
        if not expected or not received or not secrets.compare_digest(expected, received):
            # "Salir" con la sesión ya vencida (30 min) o cerrada en otra pestaña: el token ya no
            # existe, pero el resultado pedido (quedar sin sesión) se cumple igual. Cerrar sesión
            # sin token no expone nada, así que se completa en lugar de mostrar un error.
            if request.endpoint in ("member_logout", "admin_logout"):
                cerrar_sesion_miembro()
                flash("Su sesión ya había finalizado.", "success")
                return redirect(url_for("admin_login" if request.endpoint == "admin_logout" else "index"))
            return "Solicitud inválida: token de seguridad no válido.", 400


def csp_nonce():
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


# HSTS aplica a todo el host (todos los puertos): solo se activa si HSTS_MAX_AGE > 0
# y ningún otro servicio de sistemas.coopetrol.coop se publica por http://.
HSTS_MAX_AGE = int(os.getenv("HSTS_MAX_AGE") or 0)


@app.after_request
def security_headers(response):
    headers = response.headers
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{csp_nonce()}'; "
        "style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'",
    )
    if HSTS_MAX_AGE > 0:
        headers.setdefault("Strict-Transport-Security", f"max-age={HSTS_MAX_AGE}")
    if request.endpoint in ("admin_set_password", "admin_set_password_anterior"):
        # Páginas del enlace de acceso: nunca se envían como Referer a ningún sitio.
        headers["Referrer-Policy"] = "no-referrer"
    # Las páginas y descargas pueden contener datos personales: no se guardan en caché.
    # Los archivos estáticos (CSS, JS, imágenes) conservan su caché normal.
    if request.endpoint != "static":
        headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        headers["Pragma"] = "no-cache"
    return response


@app.context_processor
def inject_globals():
    return {
        "csrf_token": csrf_token,
        "csp_nonce": csp_nonce,
        "settings": get_settings(),
        "app_name": app.config["APP_NAME"],
        "app_version": APP_VERSION,
        "t": TEXTOS,
        "admin_actual": current_admin,
        "ROLES": ROLES,
        "ROL_ADMIN": ROL_ADMIN,
        "ESTADOS": ESTADOS,
    }


@app.url_defaults
def version_de_estaticos(endpoint, values):
    """url_for('static', ...) agrega ?v=<fecha de modificación del archivo>.

    El navegador conserva en caché CSS, JS e imágenes, y pide el archivo de nuevo cuando cambia
    (al desplegar una versión), sin poner números de versión a mano en las plantillas ni en el
    nombre. La carpeta (filename='') queda sin versión: el JavaScript le agrega rutas.
    """
    if endpoint != "static" or not values.get("filename") or "v" in values:
        return
    ruta = safe_join(str(app.static_folder), values["filename"])
    if ruta and os.path.isfile(ruta):
        values["v"] = int(os.path.getmtime(ruta))


def normalize_cedula(value) -> str:
    return re.sub(r"\D", "", "" if value is None else str(value))


def normalize_fecha_expedicion(value) -> str:
    """Devuelve la fecha en YYYY-MM-DD o cadena vacía si no es válida."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()

    text = str(value).strip()
    if not text:
        return ""

    # Excel/CSV puede traer hora junto a la fecha.
    if " " in text and re.match(r"^\d{4}-\d{2}-\d{2} ", text):
        text = text.split(" ", 1)[0]

    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def get_settings():
    rows = fetchall("SELECT key, value FROM settings")
    values = {row["key"]: row["value"] for row in rows}
    for key, value in DEFAULT_SETTINGS.items():
        values.setdefault(key, value)
    return values


def save_setting(key: str, value: str):
    execute(
        """
        INSERT INTO settings(key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )


# La estructura (cientos de KB) se lee una vez por cambio del archivo, no en cada petición.
# Quien la usa no la modifica: es compartida por todas las peticiones del proceso.
_estructura_en_memoria: dict[str, Any] = {"clave": None, "valor": None}


def load_structure():
    try:
        estado = STATUTE_STRUCTURE.stat()
    except OSError:
        return {"pages": [], "items": [], "article_count": 0}
    clave = (str(STATUTE_STRUCTURE), estado.st_mtime_ns, estado.st_size)
    if _estructura_en_memoria["clave"] == clave:
        return _estructura_en_memoria["valor"]
    try:
        valor = json.loads(STATUTE_STRUCTURE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"pages": [], "items": [], "article_count": 0}
    _estructura_en_memoria.update(clave=clave, valor=valor)
    return valor


def ensure_statute_processed():
    if not STATUTE_PDF.exists():
        return
    if not STATUTE_STRUCTURE.exists() or not any(PAGE_IMAGES_DIR.glob("page_*.png")):
        process_statute_pdf(str(STATUTE_PDF), str(STATUTE_STRUCTURE), str(PAGE_IMAGES_DIR))
        return
    anterior = load_structure()
    if int(anterior.get("parser_version") or 0) < PARSER_VERSION:
        upgrade_statute_structure(anterior)


REF_FIELDS = ("capitulo", "articulo", "paragrafo", "numeral", "literal")


def _ref_key(source) -> tuple:
    """Clave comparable de una referencia (ítem del JSON o fila de la base)."""
    return tuple(_ref_value(source.get(f) if isinstance(source, dict) else source[f]) for f in REF_FIELDS)


def map_statute_references(old_items, new_items) -> dict:
    """Relaciona cada referencia de la estructura anterior con la del ítem que ocupa su misma
    posición (página e inicio de la zona) en la nueva. Devuelve {clave anterior: valores nuevos}
    solo para las que cambian. Una clave anterior con más de un destino es ambigua y se omite."""
    nuevos_por_pagina: dict[int, list[dict]] = {}
    for item in new_items:
        if not item.get("continuation") and item.get("region"):
            nuevos_por_pagina.setdefault(item["page"], []).append(item)
    destinos: dict[tuple, set[tuple]] = {}
    for old in old_items:
        candidatos = nuevos_por_pagina.get(old.get("page"))
        if old.get("continuation") or not old.get("region") or not candidatos:
            continue
        y = old["region"][1]
        dentro = [n for n in candidatos if n["region"][1] - 2 <= y <= n["region"][3]]
        nuevo = min(dentro or candidatos, key=lambda n: abs(n["region"][1] - y))
        destinos.setdefault(_ref_key(old), set()).add(tuple(nuevo.get(f) or "" for f in REF_FIELDS))
    mapping = {}
    for clave, opciones in destinos.items():
        if len(opciones) == 1:
            valores = next(iter(opciones))
            if _ref_key(dict(zip(REF_FIELDS, valores, strict=True))) != clave:
                mapping[clave] = valores
    return mapping


def migrate_statute_references(mapping, conn=None) -> dict:
    """Aplica el mapeo a las propuestas y restricciones guardadas, en una sola transacción."""
    totales = {"proposals": 0, "statute_restrictions": 0}
    if not mapping:
        return totales
    propia = conn is None
    conn = conn or _connect_database()
    try:
        # Los nombres de tabla vienen de la lista fija de arriba, no de la petición.
        for tabla in totales:
            filas = _direct_execute(
                conn, f"SELECT id, capitulo, articulo, paragrafo, numeral, literal FROM {tabla}"  # nosec B608
            ).fetchall()
            for fila in filas:
                nuevos = mapping.get(_ref_key(fila))
                if nuevos:
                    _direct_execute(
                        conn,
                        f"UPDATE {tabla} SET capitulo = ?, articulo = ?, paragrafo = ?, numeral = ?, literal = ? WHERE id = ?",  # nosec B608  # noqa: E501
                        (*nuevos, fila["id"]),
                    )
                    totales[tabla] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if propia:
            conn.close()
    return totales


def upgrade_statute_structure(anterior, structure_path=None, conn=None):
    """Regenera el JSON con el parser actual (mismo PDF; las imágenes no cambian) y corrige las
    referencias de propuestas y restricciones. El JSON nuevo reemplaza al anterior solo si la base
    se actualizó: si algo falla no cambia nada y se reintenta en el siguiente arranque."""
    structure_path = Path(structure_path or STATUTE_STRUCTURE)
    temporal = structure_path.with_name(structure_path.stem + ".nuevo.json")
    try:
        nueva = process_statute_pdf(str(STATUTE_PDF), str(temporal), str(PAGE_IMAGES_DIR), render_images=False)
        mapping = map_statute_references(anterior.get("items", []), nueva["items"])
        totales = migrate_statute_references(mapping, conn)
        os.replace(temporal, structure_path)
    finally:
        temporal.unlink(missing_ok=True)
    audit_log.info(
        "Estructura del Estatuto regenerada parser=%s->%s referencias_corregidas=%s propuestas=%s restricciones=%s",
        anterior.get("parser_version"), PARSER_VERSION, len(mapping),
        totales["proposals"], totales["statute_restrictions"],
    )
    return mapping, totales


# -----------------------------------------------------------------------------
# Versiones del Estatuto: cada PDF queda registrado con su huella y cada propuesta guarda la
# versión sobre la que se hizo (las propuestas no cambian al reemplazar el Estatuto).
# -----------------------------------------------------------------------------
ORIGENES_VERSION = {
    "carga": "Cargada en el panel",
    "migracion": "Vigente al activar el control de versiones",
    "servidor": "Reemplazada directamente en el servidor",
}


def sha256_archivo(ruta) -> str:
    huella = hashlib.sha256()
    with open(ruta, "rb") as archivo:
        for bloque in iter(lambda: archivo.read(1024 * 1024), b""):
            huella.update(bloque)
    return huella.hexdigest()


def registrar_version_estatuto(conn, origen, articulos=0, zonas=0, nombre_archivo="", usuario_id=None,
                               asignar_anteriores=False, sha=None) -> int:
    """Registra el PDF vigente como versión (o reactiva la misma si ya existía), guarda su copia
    en data/versiones y la deja como única vigente. Quien llama confirma la transacción."""
    sha = sha or sha256_archivo(STATUTE_PDF)
    STATUTE_VERSIONS_DIR.mkdir(parents=True, exist_ok=True)
    copia = STATUTE_VERSIONS_DIR / f"{sha}.pdf"
    if not copia.exists():
        shutil.copyfile(STATUTE_PDF, copia)
    fila = _direct_execute(conn, "SELECT id FROM statute_versions WHERE sha256 = ?", (sha,)).fetchone()
    if fila:
        version_id = int(fila["id"])
        if articulos or zonas:
            _direct_execute(
                conn, "UPDATE statute_versions SET articulos = ?, zonas = ? WHERE id = ?",
                (int(articulos), int(zonas), version_id),
            )
    else:
        sql = (
            "INSERT INTO statute_versions (sha256, nombre_archivo, articulos, zonas, cargado_at, cargado_por, origen) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)"
        )
        params = (sha, (nombre_archivo or "")[:200], int(articulos), int(zonas), _ahora(), usuario_id, origen)
        if USE_POSTGRES:
            version_id = int(_direct_execute(conn, sql + " RETURNING id", params).fetchone()["id"])
        else:
            version_id = int(_direct_execute(conn, sql, params).lastrowid)
    _direct_execute(conn, "UPDATE statute_versions SET vigente = 0 WHERE vigente = 1 AND id <> ?", (version_id,))
    _direct_execute(conn, "UPDATE statute_versions SET vigente = 1 WHERE id = ?", (version_id,))
    if asignar_anteriores:
        _direct_execute(
            conn, "UPDATE proposals SET statute_version_id = ? WHERE statute_version_id IS NULL", (version_id,)
        )
    return version_id


def sincronizar_version_estatuto():
    """Al arrancar. La primera vez registra el Estatuto vigente y le asigna las propuestas ya
    registradas; si el PDF se cambió fuera del panel, lo registra como una versión nueva."""
    if not STATUTE_PDF.exists():
        return None
    conn = _connect_database()
    try:
        total = int(_direct_execute(conn, "SELECT COUNT(*) AS total FROM statute_versions").fetchone()["total"])
        vigente = _direct_execute(conn, "SELECT sha256 FROM statute_versions WHERE vigente = 1").fetchone()
        sha = sha256_archivo(STATUTE_PDF)
        if vigente and vigente["sha256"] == sha:
            return None
        estructura = load_structure()
        version_id = registrar_version_estatuto(
            conn, "servidor" if total else "migracion",
            articulos=estructura.get("article_count", 0), zonas=len(estructura.get("items", [])),
            nombre_archivo=STATUTE_PDF.name, asignar_anteriores=not total, sha=sha,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    audit_log.info("Versión del Estatuto registrada al iniciar id=%s origen=%s", version_id,
                   "servidor" if total else "migracion")
    return version_id


def version_vigente_id():
    fila = fetchone("SELECT id FROM statute_versions WHERE vigente = 1")
    return int(fila["id"]) if fila else None


def _ahora() -> str:
    """Fecha y hora actuales en ISO 8601 con la zona del servidor (2026-12-24T10:30:00-05:00)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _fecha(texto):
    """Fecha guardada → datetime con zona. Las fechas sin zona (anteriores a la migración 3 o de
    admin_audit) se interpretan como hora local del servidor."""
    if not texto:
        return None
    valor = texto if isinstance(texto, datetime) else datetime.fromisoformat(str(texto))
    return valor if valor.tzinfo else valor.astimezone()


@app.template_filter("fecha")
def fecha_legible(texto, segundos=False) -> str:
    """Fecha para mostrar en pantalla o en Excel, en hora local: 2026-12-24 10:30."""
    try:
        valor = _fecha(texto)
    except ValueError:
        return str(texto)
    if valor is None:
        return ""
    return valor.astimezone().strftime("%Y-%m-%d %H:%M:%S" if segundos else "%Y-%m-%d %H:%M")


def _huella_sesion(password_hash: str) -> str:
    """Cambia con la contraseña: al cambiarla, las sesiones abiertas con la anterior dejan de valer."""
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:32]


def current_admin():
    """Usuario del panel en sesión, leído de la base en cada petición.

    Si lo desactivan, le cambian el rol o cambia su contraseña, el efecto es inmediato.
    """
    if "admin_user" in g:
        return g.admin_user
    user = None
    uid = session.get("admin_uid")
    if uid:
        row = fetchone(
            "SELECT id, nombre, correo, rol, activo, password_hash FROM admin_users WHERE id = ?",
            (uid,),
        )
        huella = session.get("admin_auth") or ""
        if (
            row and int(row["activo"]) == 1 and row["password_hash"] and row["rol"] in ROLES
            and secrets.compare_digest(huella, _huella_sesion(row["password_hash"]))
        ):
            user = {key: row[key] for key in ("id", "nombre", "correo", "rol")}
        else:
            session.pop("admin_uid", None)
            session.pop("admin_auth", None)
    g.admin_user = user
    return user


def admin_landing(rol: str) -> str:
    """Primera pantalla de cada perfil: la Comisión solo trabaja en Propuestas."""
    return url_for("admin_dashboard") if rol == ROL_ADMIN else url_for("admin_proposals")


def admin_guard(*roles):
    """None si el usuario en sesión tiene uno de los roles; si no, la redirección que corresponda.

    Sin roles explícitos solo entra el Administrador.
    """
    user = current_admin()
    if not user:
        return redirect(url_for("admin_login"))
    if user["rol"] not in (roles or (ROL_ADMIN,)):
        audit_log.warning("Acceso denegado por rol usuario=%s rol=%s ruta=%s", user["id"], user["rol"], request.path)
        flash("Su perfil no tiene acceso a esa sección.", "error")
        return redirect(admin_landing(user["rol"]))
    return None


# Sesión del asociado guardada en la base: la cookie solo lleva un identificador aleatorio (sin
# cédula, nombre ni fecha de expedición) y la sesión se puede cerrar desde el servidor.
MIEMBRO_INACTIVIDAD = 30 * 60  # igual que la vida de la cookie
MIEMBRO_DURACION_MAXIMA = 8 * 3600


def iniciar_sesion_miembro(cedula: str):
    sid = secrets.token_urlsafe(32)
    ahora = time.time()
    db = get_db()
    try:
        _direct_execute(
            db, "DELETE FROM member_sessions WHERE ultimo_uso < ? OR creada < ?",
            (ahora - MIEMBRO_INACTIVIDAD, ahora - MIEMBRO_DURACION_MAXIMA),
        )
        _direct_execute(
            db,
            "INSERT INTO member_sessions (sid_hash, cedula, consent_at, proposal_ids, creada, ultimo_uso) "
            "VALUES (?, ?, ?, '', ?, ?)",
            (_hash_token(sid), cedula, _ahora(), ahora, ahora),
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


def miembro_actual():
    """Asociado en sesión ({cedula, consent_at, proposal_ids, sid_hash}) o None."""
    if "miembro" in g:
        return g.miembro
    miembro = None
    sid = session.get("member_sid")
    if isinstance(sid, str) and sid:
        sid_hash = _hash_token(sid)
        row = fetchone(
            "SELECT cedula, consent_at, proposal_ids, creada, ultimo_uso FROM member_sessions WHERE sid_hash = ?",
            (sid_hash,),
        )
        ahora = time.time()
        if (
            row and ahora - float(row["ultimo_uso"]) <= MIEMBRO_INACTIVIDAD
            and ahora - float(row["creada"]) <= MIEMBRO_DURACION_MAXIMA
        ):
            miembro = {
                "sid_hash": sid_hash,
                "cedula": row["cedula"],
                "consent_at": row["consent_at"],
                "proposal_ids": [int(i) for i in (row["proposal_ids"] or "").split(",") if i.isdigit()][-100:],
            }
            if ahora - float(row["ultimo_uso"]) > 60:
                execute("UPDATE member_sessions SET ultimo_uso = ? WHERE sid_hash = ?", (ahora, sid_hash))
        else:
            if row:
                execute("DELETE FROM member_sessions WHERE sid_hash = ?", (sid_hash,))
            session.pop("member_sid", None)
    g.miembro = miembro
    return miembro


def registrar_propuesta_en_sesion(miembro, proposal_id: int):
    """Propuestas de esta sesión: se confirman en un solo correo al finalizar."""
    execute(
        "UPDATE member_sessions SET proposal_ids = CASE WHEN proposal_ids = '' THEN ? "
        "ELSE proposal_ids || ',' || ? END WHERE sid_hash = ?",
        (str(int(proposal_id)), str(int(proposal_id)), miembro["sid_hash"]),
    )


def cerrar_sesion_miembro():
    sid = session.get("member_sid")
    if isinstance(sid, str) and sid:
        execute("DELETE FROM member_sessions WHERE sid_hash = ?", (_hash_token(sid),))
    g.pop("miembro", None)
    session.clear()


def member_guard():
    if not miembro_actual():
        flash(f"Primero valide su condición de {TEXTOS['persona']}.", "warning")
        return redirect(url_for("index"))
    return None


CLAVE_MIN = 10
CLAVE_MAX = 128
TOKEN_VIGENCIA = timedelta(hours=1)
# Se compara contra este hash cuando el correo no existe, para que la respuesta tarde lo mismo
# y no delate qué correos tienen cuenta.
_HASH_FICTICIO = generate_password_hash(secrets.token_hex(16))


def validar_clave(clave: str, confirmacion: str, correo: str = "") -> list:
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


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def emitir_token_clave(user_id, motivo: str) -> str:
    """Enlace nuevo de un solo uso, válido por TOKEN_VIGENCIA.

    Los enlaces anteriores siguen sirviendo hasta que venzan: así nadie puede anular el enlace
    de otra persona pidiendo uno nuevo con su correo. Al usar cualquiera, se anulan todos.
    """
    token = secrets.token_urlsafe(32)
    ahora = datetime.now().astimezone()
    execute(
        "INSERT INTO admin_password_tokens (user_id, token_hash, motivo, expires_at, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            user_id, _hash_token(token), motivo,
            (ahora + TOKEN_VIGENCIA).isoformat(timespec="seconds"), ahora.isoformat(timespec="seconds"),
        ),
    )
    return token


_CONSULTA_ENLACE = """
    SELECT t.id AS token_id, t.user_id, t.motivo, t.expires_at, u.nombre, u.correo, u.activo
    FROM admin_password_tokens t JOIN admin_users u ON u.id = t.user_id
    WHERE {condicion} AND t.used_at IS NULL
"""


def _token_si_vigente(row):
    if not row or int(row["activo"]) != 1 or _fecha(row["expires_at"]) < datetime.now().astimezone():
        return None
    return dict(row)


def token_vigente(token: str):
    if not token or len(token) > 100:
        return None
    return _token_si_vigente(fetchone(_CONSULTA_ENLACE.format(condicion="t.token_hash = ?"), (_hash_token(token),)))


def token_vigente_por_id(token_id):
    if not isinstance(token_id, int):
        return None
    return _token_si_vigente(fetchone(_CONSULTA_ENLACE.format(condicion="t.id = ?"), (token_id,)))


def enlace_clave(token: str) -> str:
    """Enlace del correo. El token va en el fragmento (#t=...): el navegador no lo envía en la
    URL, así que no queda en los registros de acceso del proxy ni de la aplicación."""
    base = enlace_publico("admin_set_password")
    return f"{base}#t={token}" if base else ""


def enlace_publico(endpoint: str, **values) -> str:
    """URL absoluta armada con PUBLIC_URL (nunca con el Host que envió el navegador)."""
    base = app.config["PUBLIC_URL"]
    if not _public_url_valida(base):
        return ""
    path = url_for(endpoint, **values)
    root = request.script_root or ""
    if root and path.startswith(root):
        path = path[len(root):]
    return base + path


def _registrar_envio_acceso(user_id, motivo):
    def done(estado, intentos, error):
        registrar = audit_log.info if estado == "enviado" else audit_log.error
        registrar(
            "Correo de acceso usuario=%s motivo=%s estado=%s intentos=%s %s",
            user_id, motivo, estado, intentos, error or "",
        )
    return done


def enviar_enlace_clave(user, motivo: str) -> str:
    """Emite el enlace y lo envía por correo en segundo plano.

    Devuelve "" si el envío quedó en curso o el motivo por el que no se pudo enviar.
    """
    if not notificaciones.correo_configurado():
        return "el envío de correo no está configurado en este servidor (EMAIL_HOST / DEFAULT_FROM_EMAIL)"
    if not _public_url_valida(app.config["PUBLIC_URL"]):
        return "falta PUBLIC_URL en la configuración del servidor"
    token = emitir_token_clave(user["id"], motivo)
    mensaje = notificaciones.construir_mensaje_acceso(
        destino=user["correo"],
        nombre=user["nombre"],
        enlace=enlace_clave(token),
        motivo=motivo,
        app_name=app.config["APP_NAME"],
        instancia=TEXTOS["Personas"],
        horas_vigencia=int(TOKEN_VIGENCIA.total_seconds() // 3600),
    )
    notificaciones.enviar_en_segundo_plano(mensaje, _registrar_envio_acceso(user["id"], motivo))
    audit_log.info("Enlace de acceso emitido usuario=%s motivo=%s", user["id"], motivo)
    return ""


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

    def __init__(self, ambito: str, max_attempts: int, window_seconds: int, max_block_seconds: int = 0):
        self.ambito = ambito
        self.max_attempts = max_attempts
        self.window = window_seconds
        self.max_block = max(window_seconds, max_block_seconds)

    def _clave(self, key) -> str:
        mensaje = f"{self.ambito}:{key}".encode()
        return hmac.new(app.config["SECRET_KEY"].encode("utf-8"), mensaje, hashlib.sha256).hexdigest()

    def remaining(self, key) -> int:
        """Segundos que faltan para desbloquear la clave (0 si no está bloqueada)."""
        row = fetchone(
            "SELECT bloqueado_hasta FROM limites_intentos WHERE ambito = ? AND clave = ?",
            (self.ambito, self._clave(key)),
        )
        restante = float(row["bloqueado_hasta"]) - time.time() if row else 0
        return math.ceil(restante) if restante > 0 else 0

    def is_blocked(self, key) -> bool:
        return self.remaining(key) > 0

    def register_failure(self, key) -> int:
        """Cuenta un fallo; devuelve los segundos de bloqueo si este fallo bloqueó la clave."""
        clave = self._clave(key)
        ahora = time.time()
        db = get_db()
        try:
            # Un fallo fuera de la ventana abre una ventana nueva.
            _direct_execute(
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
            bloquea = _direct_execute(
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
                row = _direct_execute(
                    db, "SELECT bloqueos FROM limites_intentos WHERE ambito = ? AND clave = ?", (self.ambito, clave),
                ).fetchone()
                seguidos = max(1, min(int(row["bloqueos"]), 30))
                espera = min(self.window * 2 ** (seguidos - 1), self.max_block)
                _direct_execute(
                    db, "UPDATE limites_intentos SET bloqueado_hasta = ? WHERE ambito = ? AND clave = ?",
                    (ahora + espera, self.ambito, clave),
                )
            if secrets.randbelow(100) == 0:  # limpieza ocasional de claves sin actividad
                _direct_execute(
                    db, "DELETE FROM limites_intentos WHERE actualizado < ? AND bloqueado_hasta < ?",
                    (ahora - self.CONSERVAR, ahora - self.CALMA),
                )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return espera

    def reset(self, key):
        execute("DELETE FROM limites_intentos WHERE ambito = ? AND clave = ?", (self.ambito, self._clave(key)))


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


def client_ip() -> str:
    return request.remote_addr or "desconocida"


def safe_external_url(value: str) -> bool:
    """Solo enlaces https:// (o http://) absolutos; evita javascript:, data:, etc."""
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return parsed.scheme in {"https", "http"} and bool(parsed.netloc) and len(value) <= 500


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def excel_safe(value):
    """Neutraliza inyección de fórmulas (CSV/Excel injection) en textos exportados."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _associate_header_indexes(header):
    normalized = [str(v).strip().lower() if v is not None else "" for v in header]
    aliases = {
        "cedula": {"cedula", "cédula", "documento", "identificacion", "identificación", "numero_documento"},
        "nombre": {"nombre", "nombres", "nombre_completo", "nombres_apellidos", "nombres y apellidos"},
        "fecha_expedicion": {
            "fecha_expedicion", "fecha expedicion", "fecha de expedicion", "fecha_expedición", "fecha de expedición",
        },
        # Opcional: si no viene, se conserva el correo ya cargado.
        "correo": {
            "correo", "correo_electronico", "correo electronico", "correo electrónico", "correo_electrónico",
            "email", "e-mail", "mail",
        },
    }
    result = {}
    for field, choices in aliases.items():
        for i, value in enumerate(normalized):
            if value in choices:
                result[field] = i
                break
    missing = [field for field in ("cedula", "nombre", "fecha_expedicion") if field not in result]
    if missing:
        raise ValueError(
            "La base debe contener las columnas cedula, nombre y fecha_expedicion. "
            f"Faltan: {', '.join(missing)}."
        )
    return result


def _fila_asociado(row, idx):
    def valor(campo):
        pos = idx.get(campo)
        return row[pos] if pos is not None and pos < len(row) else None

    return {campo: valor(campo) for campo in ("cedula", "nombre", "fecha_expedicion", "correo")}


def _read_csv_associates(file_storage):
    raw = file_storage.read()
    text = raw.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;	|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        header = next(reader)
    except StopIteration:
        return []
    idx = _associate_header_indexes(header)
    return [_fila_asociado(row, idx) for row in reader]


def _read_excel_associates(file_storage):
    wb = load_workbook(file_storage, read_only=True, data_only=True)
    ws = wb.active
    iterator = ws.iter_rows(values_only=True)
    try:
        header = next(iterator)
    except StopIteration:
        return []
    idx = _associate_header_indexes(header)
    return [_fila_asociado(row, idx) for row in iterator]


ROL_ADMIN = "admin"
ROL_COMISION = "comision"
ROLES = {ROL_ADMIN: "Administrador", ROL_COMISION: "Comisión"}
ESTADOS = {"pendiente": "Pendiente", "aceptada": "Aceptada", "rechazada": "Rechazada", "unificada": "Unificada"}


def parse_admin_iniciales(texto):
    """ADMIN_INICIALES="Nombre <correo>; Nombre <correo>" → [(nombre, correo)].

    Los nombres y correos de los administradores no van en el código (el repositorio es
    público): se definen en el .env de cada servidor.
    """
    resultado: list[tuple[str, str]] = []
    for posicion, parte in enumerate(re.split(r"[;\n]", texto or ""), start=1):
        parte = parte.strip()
        if not parte:
            continue
        coincidencia = re.fullmatch(r"(.*?)<([^<>]+)>", parte)
        nombre, correo = (coincidencia.group(1), coincidencia.group(2)) if coincidencia else ("", parte)
        correo = notificaciones.normalizar_correo(correo)
        if not correo:
            audit_log.error("ADMIN_INICIALES: la entrada %s no tiene un correo válido; se omite.", posicion)
            continue
        nombre = " ".join(nombre.split())[:120] or correo.split("@", 1)[0]
        if correo not in {c for _, c in resultado}:
            resultado.append((nombre, correo))
    return resultado


def seed_admin_users(entradas, conn=None):
    """Crea como Administrador cada correo que aún no exista. Devuelve cuántos creó.

    Un usuario ya existente no se toca: los cambios hechos en el panel (rol, desactivación)
    se respetan aunque el correo siga en ADMIN_INICIALES.
    """
    propia = conn is None
    conn = conn or _connect_database()
    creados = 0
    try:
        ahora = _ahora()
        for nombre, correo in entradas:
            cur = _direct_execute(
                conn,
                "INSERT INTO admin_users (nombre, correo, rol, activo, created_at) VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT (correo) DO NOTHING",
                (nombre, correo, ROL_ADMIN, ahora),
            )
            creados += max(cur.rowcount, 0)
        cur = _direct_execute(
            conn, "SELECT COUNT(*) AS total FROM admin_users WHERE activo = 1 AND rol = ?", (ROL_ADMIN,)
        )
        fila = cur.fetchone()
        activos = int(fila["total"] if hasattr(fila, "keys") else fila[0])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if propia:
            conn.close()
    if creados:
        audit_log.info("Administradores iniciales creados=%s", creados)
    if not activos:
        audit_log.warning(
            "No hay administradores activos: defina ADMIN_INICIALES en el .env o use "
            "'python -m flask --app app restablecer-admin <correo>'."
        )
    return creados


def get_statute_restrictions():
    rows = fetchall(
        """
        SELECT id, capitulo, articulo, paragrafo, numeral, literal, mensaje
        FROM statute_restrictions
        WHERE active = 1
        ORDER BY id
        """
    )
    return [dict(row) for row in rows]


def _ref_value(value):
    return str(value or "").strip().casefold()


def find_blocking_restriction(capitulo="", articulo="", paragrafo="", numeral="", literal=""):
    reference = {
        "capitulo": _ref_value(capitulo),
        "articulo": _ref_value(articulo),
        "paragrafo": _ref_value(paragrafo),
        "numeral": _ref_value(numeral),
        "literal": _ref_value(literal),
    }
    for rule in get_statute_restrictions():
        matches = True
        for field in ("capitulo", "articulo", "paragrafo", "numeral", "literal"):
            required = _ref_value(rule.get(field))
            if required and required != reference[field]:
                matches = False
                break
        if matches:
            return rule
    return None


def resolve_statute_reference(structure, reference, pagina=""):
    """Ítem del Estatuto procesado que corresponde a la referencia, o None si no existe.

    Un mismo apartado puede continuar en la página siguiente (dos ítems con la misma
    referencia): se prefiere el de la página indicada y, si ninguno coincide, el primero."""
    wanted = _ref_key(reference)
    if not any(wanted):
        return None
    matches = [item for item in structure.get("items", []) if _ref_key(item) == wanted]
    if not matches:
        return None
    pagina = str(pagina or "").strip()
    for item in matches:
        if str(item.get("page") or "") == pagina:
            return item
    return matches[0]


seed_admin_users(parse_admin_iniciales(os.getenv("ADMIN_INICIALES")))

try:
    ensure_statute_processed()
except Exception:
    # La aplicación debe arrancar igual; el Administrador puede volver a cargar el Estatuto.
    audit_log.exception("No fue posible procesar el Estatuto al iniciar")
try:
    sincronizar_version_estatuto()
except Exception:
    audit_log.exception("No fue posible registrar la versión del Estatuto al iniciar")


# -----------------------------------------------------------------------------
# Public / associate experience
# -----------------------------------------------------------------------------
@app.route("/")
def index():
    if miembro_actual():
        return redirect(url_for("proposal"))
    return render_template("index.html", statute_available=STATUTE_PDF.exists())


MEMBER_DOCUMENT_RE = re.compile(r"[0-9]{1,10}")


@app.route("/validar", methods=["POST"])
def validate_member():
    cedula_raw = (request.form.get("cedula") or "").strip()
    cedula = normalize_cedula(cedula_raw)
    fecha_expedicion = normalize_fecha_expedicion(request.form.get("fecha_expedicion"))
    consent = request.form.get("consent") == "on"

    if not cedula_raw:
        flash("Ingrese su número de documento.", "error")
        return redirect(url_for("index"))
    # Misma regla que el formulario: solo dígitos, máximo 10.
    if not MEMBER_DOCUMENT_RE.fullmatch(cedula_raw):
        flash("El número de documento solo admite números, máximo 10 dígitos.", "error")
        return redirect(url_for("index"))
    if not fecha_expedicion:
        flash("Ingrese una fecha de expedición válida.", "error")
        return redirect(url_for("index"))
    if not consent:
        flash("Debe autorizar el tratamiento de datos personales para continuar.", "error")
        return redirect(url_for("index"))

    ip = client_ip()
    espera = max(member_ip_limiter.remaining(ip), member_cedula_limiter.remaining(cedula))
    if espera:
        audit_log.warning("Validación bloqueada por exceso de intentos ip=%s", ip)
        flash(f"Demasiados intentos de validación. Espere {texto_espera(espera)} e intente nuevamente.", "error")
        return redirect(url_for("index"))

    associate = fetchone(
        "SELECT cedula, nombre, fecha_expedicion FROM associates WHERE cedula = ?",
        (cedula,),
    )
    stored_date = normalize_fecha_expedicion(associate["fecha_expedicion"]) if associate else ""
    nombre = ((associate["nombre"] if associate else "") or "").strip()

    # Respuesta única para cédula inexistente, fecha errada o registro incompleto:
    # así no se puede averiguar quién es asociado de Coopetrol (Ley 1581 de 2012).
    if not associate or not stored_date or stored_date != fecha_expedicion or not nombre:
        member_ip_limiter.register_failure(ip)
        member_cedula_limiter.register_failure(cedula)
        if associate and stored_date == fecha_expedicion and not nombre:
            audit_log.warning("Asociado sin nombre en la base (validación rechazada).")
        return render_template("not_member.html")

    member_ip_limiter.reset(ip)
    member_cedula_limiter.reset(cedula)
    iniciar_sesion_miembro(cedula)
    return redirect(url_for("proposal"))


TIPOS_CAMBIO = ("Modificación", "Adición", "Eliminación")
MODALIDADES_PROPUESTA = ("Propuesta individual", "Propuesta de grupo")
GRUPOS_PROPUESTA = ("Consejo de Administración", "Agencia", "Administración")
MAX_PROPUESTA = 10000
# Propuestas por cédula en un mismo día: acota el abuso sin afectar el uso normal.
MAX_PROPUESTAS_DIA = 30
INSERTAR_PROPUESTA = (
    "INSERT INTO proposals (cedula, nombre, capitulo, articulo, paragrafo, numeral, literal, pagina, "
    "referencia_texto, tipo_cambio, propuesta, consentimiento_at, created_at, justificacion, "
    "modalidad_propuesta, grupo_propuesta, statute_version_id) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
# Tope de cada campo de la referencia (capítulo, artículo, ...): solo descarta valores manipulados.
# Los títulos de capítulo incluyen el nombre completo: el del Capítulo VIII mide 69 caracteres.
MAX_CAMPO_REFERENCIA = 200


@app.route("/propuesta", methods=["GET", "POST"])
def proposal():
    guard = member_guard()
    if guard:
        return guard

    miembro = miembro_actual()
    cedula = miembro["cedula"]
    associate = fetchone("SELECT cedula, nombre FROM associates WHERE cedula = ?", (cedula,))
    if not associate:
        cerrar_sesion_miembro()
        flash("Su registro ya no se encuentra en la base vigente. Valide nuevamente.", "warning")
        return redirect(url_for("index"))

    nombre = (associate["nombre"] or "").strip()
    count_row = fetchone("SELECT COUNT(*) AS total FROM proposals WHERE cedula = ?", (cedula,))
    previous_count = int(count_row["total"])
    structure = load_structure()
    restrictions = get_statute_restrictions()
    form = {}

    if request.method == "POST":
        form = request.form.to_dict()
        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
        tipo_cambio = (request.form.get("tipo_cambio") or "").strip()
        propuesta_texto = (request.form.get("propuesta") or "").strip()
        capitulo = (request.form.get("capitulo") or "").strip()
        articulo = (request.form.get("articulo") or "").strip()
        paragrafo = (request.form.get("paragrafo") or "").strip()
        numeral = (request.form.get("numeral") or "").strip()
        literal = (request.form.get("literal") or "").strip()
        pagina_raw = (request.form.get("pagina") or "").strip()
        referencia_texto = (request.form.get("referencia_texto") or "").strip()
        justificacion = (request.form.get("justificacion") or "").strip()
        modalidad_propuesta = (request.form.get("modalidad_propuesta") or "").strip()
        grupo_propuesta: str | None = (request.form.get("grupo_propuesta") or "").strip()

        errors = []
        reference = {"capitulo": capitulo, "articulo": articulo, "paragrafo": paragrafo,
                     "numeral": numeral, "literal": literal}
        if not any(reference.values()):
            errors.append("Seleccione en el Estatuto el apartado que desea ajustar.")
        elif any(len(v) > MAX_CAMPO_REFERENCIA for v in reference.values()) or len(pagina_raw) > 5:
            errors.append("La referencia seleccionada no es válida. Selecciónela nuevamente en el Estatuto.")
        elif not structure.get("items"):
            errors.append("El Estatuto no está disponible en este momento. Intente más tarde.")
        else:
            item = resolve_statute_reference(structure, reference, pagina_raw)
            if item is None:
                errors.append("La referencia seleccionada no coincide con el Estatuto vigente. "
                              "Selecciónela nuevamente en el Estatuto.")
            else:
                # Se guardan los valores del Estatuto, no los que envió el navegador: así la
                # restricción se evalúa sobre la referencia real y la página y el texto citados
                # no pueden alterarse.
                capitulo, articulo, paragrafo, numeral, literal = (
                    str(item.get(field) or "").strip() for field in REF_FIELDS)
                pagina_raw = str(item.get("page") or "")
                referencia_texto = str(item.get("snippet") or item.get("label") or "").strip()[:4000]
                blocked = find_blocking_restriction(capitulo, articulo, paragrafo, numeral, literal)
                if blocked:
                    errors.append(blocked.get("mensaje") or "Este texto no está habilitado para cambios.")
        if tipo_cambio not in TIPOS_CAMBIO:
            errors.append("Seleccione el tipo de solicitud.")
        if len(propuesta_texto) < 10:
            errors.append("Describa el ajuste propuesto con al menos 10 caracteres.")
        if not justificacion:
            errors.append("La justificación de la propuesta es obligatoria.")
        if modalidad_propuesta not in MODALIDADES_PROPUESTA:
            errors.append("Seleccione una modalidad de propuesta válida.")
        elif modalidad_propuesta == "Propuesta de grupo":
            if grupo_propuesta not in GRUPOS_PROPUESTA:
                errors.append("Seleccione el grupo que presenta la propuesta.")
        else:
            grupo_propuesta = None
        if len(propuesta_texto) > MAX_PROPUESTA or len(justificacion) > MAX_PROPUESTA:
            errors.append(f"La propuesta y la justificación admiten máximo {MAX_PROPUESTA} caracteres cada una.")
        del_dia = fetchone(
            "SELECT COUNT(*) AS total FROM proposals WHERE cedula = ? AND created_at >= ?",
            (cedula, date.today().isoformat()),
        )
        if int(del_dia["total"]) >= MAX_PROPUESTAS_DIA:
            audit_log.warning("Cuota diaria de propuestas alcanzada")
            errors = [
                f"Alcanzó el máximo de {MAX_PROPUESTAS_DIA} propuestas por día. "
                "Podrá registrar más a partir de mañana."
            ]

        if errors:
            if is_ajax:
                return jsonify({"ok": False, "errors": errors}), 422
            for message in errors:
                flash(message, "error")
        else:
            created_at = _ahora()
            consentimiento_at = miembro["consent_at"] or created_at
            pagina = int(pagina_raw) if pagina_raw.isdigit() else None
            version_id = version_vigente_id()

            valores = (
                cedula, nombre, capitulo, articulo, paragrafo, numeral, literal,
                pagina, referencia_texto, tipo_cambio, propuesta_texto,
                consentimiento_at, created_at, justificacion, modalidad_propuesta, grupo_propuesta,
                version_id,
            )
            if USE_POSTGRES:
                cur = execute(INSERTAR_PROPUESTA + " RETURNING id", valores, commit=False)
                proposal_id = cur.fetchone()["id"]
                get_db().commit()
            else:
                proposal_id = execute(INSERTAR_PROPUESTA, valores).lastrowid

            registrar_propuesta_en_sesion(miembro, proposal_id)

            if is_ajax:
                updated_count = int(
                    fetchone("SELECT COUNT(*) AS total FROM proposals WHERE cedula = ?", (cedula,))["total"]
                )
                return jsonify({
                    "ok": True,
                    "proposal_id": proposal_id,
                    "previous_count": updated_count,
                    "message": "Recomendación registrada correctamente.",
                })

            return redirect(url_for("thanks", proposal_id=proposal_id))

    return render_template(
        "proposal.html",
        cedula=cedula,
        nombre=nombre,
        previous_count=previous_count,
        statute_available=STATUTE_PDF.exists(),
        statute_data=structure,
        statute_restrictions=restrictions,
        form=form,
    )


@app.route("/gracias/<int:proposal_id>")
def thanks(proposal_id):
    guard = member_guard()
    if guard:
        return guard
    # Un asociado solo puede ver la confirmación de sus propias propuestas.
    own = fetchone(
        "SELECT id FROM proposals WHERE id = ? AND cedula = ?",
        (proposal_id, miembro_actual()["cedula"]),
    )
    if not own:
        return redirect(url_for("proposal"))
    return render_template("thanks.html", proposal_id=proposal_id)


@app.route("/estatuto.pdf")
def statute_pdf():
    if not STATUTE_PDF.exists():
        return "No hay Estatuto cargado.", 404
    return send_file(STATUTE_PDF, mimetype="application/pdf", conditional=True)


@app.route("/salir", methods=["POST"])
def member_logout():
    cerrar_sesion_miembro()
    flash("Sesión finalizada.", "success")
    return redirect(url_for("index"))


def _record_notification_result(notification_id):
    """Callback del hilo de envío: guarda el resultado con su propia conexión."""

    def done(estado, intentos, error):
        conn = None
        try:
            conn = _connect_database()
            _direct_execute(
                conn,
                "UPDATE notifications SET estado = ?, intentos = ?, error = ?, sent_at = ? WHERE id = ?",
                (
                    estado, intentos, error or None,
                    _ahora() if estado == "enviado" else None,
                    notification_id,
                ),
            )
            conn.commit()
        except Exception:
            audit_log.exception("No fue posible registrar el resultado de la notificación id=%s", notification_id)
        finally:
            if conn is not None:
                conn.close()
        audit_log.info("Notificación id=%s estado=%s intentos=%s", notification_id, estado, intentos)

    return done


def notify_registration_finished(cedula, proposal_ids):
    """Registra y envía (en segundo plano) la confirmación del registro.

    Devuelve el correo enmascarado si el envío quedó en curso, o "" si no se envía.
    Nunca lanza excepción: un fallo de correo no debe impedir finalizar el registro.
    """
    try:
        placeholders = ", ".join("?" for _ in proposal_ids)
        proposals = [
            dict(row) for row in fetchall(
                "SELECT id, capitulo, articulo, paragrafo, numeral, literal, tipo_cambio, created_at "  # nosec B608
                f"FROM proposals WHERE cedula = ? AND id IN ({placeholders}) ORDER BY id",
                (cedula, *proposal_ids),
            )
        ]
        if not proposals:
            return ""

        associate = fetchone("SELECT nombre, correo FROM associates WHERE cedula = ?", (cedula,))
        nombre = ((associate["nombre"] if associate else "") or "").strip()
        destino = notificaciones.normalizar_correo(associate["correo"] if associate else "")
        ids_text = ",".join(str(p["id"]) for p in proposals)
        now = _ahora()

        # Doble clic o reenvío del formulario: la cookie de sesión aún trae los mismos IDs.
        if fetchone(
            "SELECT id FROM notifications WHERE cedula = ? AND proposal_ids = ?",
            (cedula, ids_text),
        ):
            return ""

        if not destino:
            estado = "sin_destino"
        elif not notificaciones.correo_configurado():
            estado = "deshabilitado"
        else:
            estado = "pendiente"

        insert_sql = (
            "INSERT INTO notifications (cedula, destino, proposal_ids, estado, intentos, created_at) "
            "VALUES (?, ?, ?, ?, 0, ?)"
        )
        params = (cedula, destino or None, ids_text, estado, now)
        if USE_POSTGRES:
            cur = execute(insert_sql + " RETURNING id", params, commit=False)
            notification_id = cur.fetchone()["id"]
            get_db().commit()
        else:
            notification_id = execute(insert_sql, params).lastrowid

        audit_log.info(
            "Finalización de registro notificacion=%s estado=%s propuestas=%s destino=%s",
            notification_id, estado, ids_text, notificaciones.enmascarar_correo(destino),
        )
        if estado != "pendiente":
            return ""

        message = notificaciones.construir_mensaje(destino, nombre, proposals, app.config["APP_NAME"])
        notificaciones.enviar_en_segundo_plano(message, _record_notification_result(notification_id))
        return notificaciones.enmascarar_correo(destino)
    except Exception:
        audit_log.exception("Error preparando la notificación de finalización de registro")
        return ""


# Reintento de confirmaciones: las que quedaron 'pendiente' porque la aplicación se reinició durante
# el envío en segundo plano, las interrumpidas ('enviando') y las que fallaron ('error'), hasta un
# máximo de intentos. Cada una se reserva con un UPDATE condicional antes de enviarla: aunque varios
# procesos revisen a la vez, ningún correo sale dos veces.
NOTIFICACION_ESPERA_PENDIENTE = timedelta(minutes=15)
NOTIFICACION_ESPERA_ERROR = timedelta(minutes=30)
NOTIFICACION_MAX_INTENTOS = 8


def _notificacion_vencida(fila, ahora) -> bool:
    estado = fila["estado"]
    referencia = _fecha(fila["ultimo_intento_at"] or fila["created_at"])
    if estado in ("pendiente", "enviando"):
        return referencia + NOTIFICACION_ESPERA_PENDIENTE <= ahora
    return int(fila["intentos"]) < NOTIFICACION_MAX_INTENTOS and referencia + NOTIFICACION_ESPERA_ERROR <= ahora


def reintentar_notificaciones() -> dict:
    """Envía las confirmaciones pendientes o fallidas que ya cumplieron su espera. Devuelve el
    resumen {'enviadas': n, 'fallidas': n}."""
    resumen = {"enviadas": 0, "fallidas": 0}
    if not notificaciones.correo_configurado():
        return resumen
    conn = _connect_database()
    try:
        ahora = datetime.now().astimezone()
        candidatas = [
            dict(f) for f in _direct_execute(
                conn,
                "SELECT id, cedula, destino, proposal_ids, estado, intentos, created_at, ultimo_intento_at "
                "FROM notifications WHERE estado IN ('pendiente', 'enviando', 'error') ORDER BY id",
            ).fetchall()
        ]
        conn.commit()
        for fila in candidatas:
            if not fila["destino"] or not _notificacion_vencida(fila, ahora):
                continue
            reservada = _direct_execute(
                conn,
                "UPDATE notifications SET estado = 'enviando', ultimo_intento_at = ? "
                "WHERE id = ? AND estado = ? AND intentos = ?",
                (_ahora(), fila["id"], fila["estado"], fila["intentos"]),
            ).rowcount
            conn.commit()
            if reservada != 1:
                continue  # otro proceso la tomó
            intentos = int(fila["intentos"]) + 1
            try:
                ids = [int(i) for i in fila["proposal_ids"].split(",") if i.strip().isdigit()]
                marcas = ", ".join("?" for _ in ids)
                propuestas = [dict(p) for p in _direct_execute(
                    conn,
                    "SELECT id, capitulo, articulo, paragrafo, numeral, literal, tipo_cambio, created_at "  # nosec B608
                    f"FROM proposals WHERE cedula = ? AND id IN ({marcas}) ORDER BY id",
                    (fila["cedula"], *ids),
                ).fetchall()] if ids else []
                if not propuestas:
                    raise ValueError("las propuestas de la notificación ya no existen")
                asociado = _direct_execute(
                    conn, "SELECT nombre FROM associates WHERE cedula = ?", (fila["cedula"],)
                ).fetchone()
                nombre = ((asociado["nombre"] if asociado else "") or "").strip()
                mensaje = notificaciones.construir_mensaje(fila["destino"], nombre, propuestas, app.config["APP_NAME"])
                notificaciones.enviar(mensaje)
                _direct_execute(
                    conn,
                    "UPDATE notifications SET estado = 'enviado', intentos = ?, error = NULL, sent_at = ? WHERE id = ?",
                    (intentos, _ahora(), fila["id"]),
                )
                resumen["enviadas"] += 1
            except Exception as exc:  # noqa: BLE001 - se registra y se reintenta en otra ronda
                _direct_execute(
                    conn, "UPDATE notifications SET estado = 'error', intentos = ?, error = ? WHERE id = ?",
                    (intentos, notificaciones.limpiar_error(exc), fila["id"]),
                )
                resumen["fallidas"] += 1
            conn.commit()
            audit_log.info("Reintento de notificación id=%s intento=%s", fila["id"], intentos)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return resumen


# El reintento corre en un hilo de cada proceso, que arranca con la primera petición (no al
# importar: gunicorn --preload crea los procesos con fork después de importar).
NOTIFICACIONES_REINTENTO_MIN = int(os.getenv("NOTIFICACIONES_REINTENTO_MIN") or 10)
_hilo_reintentos = {"iniciado": False}
_hilo_reintentos_lock = threading.Lock()


def _ciclo_reintentos():
    while True:
        time.sleep(NOTIFICACIONES_REINTENTO_MIN * 60)
        try:
            resumen = reintentar_notificaciones()
            if resumen["enviadas"] or resumen["fallidas"]:
                audit_log.info(
                    "Reintento de notificaciones enviadas=%s fallidas=%s", resumen["enviadas"], resumen["fallidas"]
                )
        except Exception:
            audit_log.exception("Error en el reintento periódico de notificaciones")


@app.before_request
def iniciar_reintentos():
    if NOTIFICACIONES_REINTENTO_MIN <= 0 or _hilo_reintentos["iniciado"]:
        return
    with _hilo_reintentos_lock:
        if not _hilo_reintentos["iniciado"]:
            _hilo_reintentos["iniciado"] = True
            threading.Thread(target=_ciclo_reintentos, name="reintento-notificaciones", daemon=True).start()


@app.cli.command("reintentar-notificaciones")
def reintentar_notificaciones_cli():
    """Envía ya las confirmaciones pendientes o fallidas que cumplieron su espera."""
    resumen = reintentar_notificaciones()
    click.echo(f"Enviadas: {resumen['enviadas']} · Fallidas: {resumen['fallidas']}")


@app.route("/finalizar", methods=["POST"])
def member_finish():
    """Botón "Finalizar registro": notifica al asociado y cierra la sesión."""
    miembro = miembro_actual()
    masked = ""
    if miembro and miembro["proposal_ids"]:
        masked = notify_registration_finished(miembro["cedula"], miembro["proposal_ids"])

    cerrar_sesion_miembro()
    if masked:
        flash(f"Registro finalizado. Enviamos la confirmación a su correo {masked}.", "success")
    else:
        flash("Registro finalizado.", "success")
    return redirect(url_for("index"))


# -----------------------------------------------------------------------------
# Administration
# -----------------------------------------------------------------------------
@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    user = current_admin()
    if user:
        return redirect(admin_landing(user["rol"]))

    correo_form = ""
    if request.method == "POST":
        ip = client_ip()
        correo_form = (request.form.get("correo") or "").strip()[:254]
        correo = notificaciones.normalizar_correo(correo_form)
        clave_limite = correo or correo_form.lower()
        espera = max(admin_login_limiter.remaining(ip), admin_correo_limiter.remaining(clave_limite))
        if espera:
            audit_log.warning(
                "Login admin bloqueado por exceso de intentos ip=%s correo=%s",
                ip, notificaciones.enmascarar_correo(correo),
            )
            flash(
                f"Demasiados intentos fallidos. Espere {texto_espera(espera)} e intente nuevamente, "
                "o use «¿Primer ingreso u olvidó su contraseña?» para definir una nueva.",
                "error",
            )
            return render_template("admin_login.html", correo=correo_form), 429

        password = request.form.get("password") or ""
        row = fetchone(
            "SELECT id, rol, activo, password_hash FROM admin_users WHERE correo = ?", (correo,)
        ) if correo else None
        guardado = row["password_hash"] if row and row["password_hash"] else _HASH_FICTICIO
        try:
            coincide = check_password_hash(guardado, password) and bool(password) and len(password) <= CLAVE_MAX
        except ValueError:
            coincide = False
        if coincide and row and row["password_hash"] and int(row["activo"]) == 1 and row["rol"] in ROLES:
            admin_login_limiter.reset(ip)
            admin_correo_limiter.reset(clave_limite)
            # Sesión nueva al autenticarse (evita fijación de sesión).
            session.clear()
            session["admin_uid"] = row["id"]
            session["admin_auth"] = _huella_sesion(row["password_hash"])
            session.permanent = True
            g.pop("admin_user", None)
            execute("UPDATE admin_users SET last_login_at = ? WHERE id = ?", (_ahora(), row["id"]))
            audit_log.info("Login admin exitoso usuario=%s rol=%s ip=%s", row["id"], row["rol"], ip)
            registrar_accion("ingreso", f"rol={row['rol']}", usuario_id=row["id"])
            return redirect(admin_landing(row["rol"]))
        admin_login_limiter.register_failure(ip)
        admin_correo_limiter.register_failure(clave_limite)
        audit_log.warning("Login admin fallido ip=%s correo=%s", ip, notificaciones.enmascarar_correo(correo))
        flash("Correo o contraseña incorrectos.", "error")

    return render_template("admin_login.html", correo=correo_form)


MENSAJE_RECUPERACION = (
    "Si el correo corresponde a un usuario activo del panel, en unos minutos recibirá un enlace "
    "para crear o restablecer su contraseña. El enlace vence en 1 hora y sirve una sola vez."
)


@app.route("/admin/recuperar", methods=["GET", "POST"])
def admin_forgot():
    """Primer ingreso u olvido de contraseña: la respuesta es la misma exista o no el correo."""
    if request.method == "POST":
        ip = client_ip()
        correo = notificaciones.normalizar_correo(request.form.get("correo"))
        espera = max(
            recuperacion_ip_limiter.remaining(ip),
            recuperacion_correo_limiter.remaining(correo) if correo else 0,
        )
        if espera:
            audit_log.warning(
                "Recuperación bloqueada por exceso de solicitudes ip=%s correo=%s",
                ip, notificaciones.enmascarar_correo(correo),
            )
            flash(f"Demasiadas solicitudes. Espere {texto_espera(espera)} e intente nuevamente.", "error")
            return render_template("admin_forgot.html"), 429
        recuperacion_ip_limiter.register_failure(ip)
        if correo:
            recuperacion_correo_limiter.register_failure(correo)
            row = fetchone(
                "SELECT id, nombre, correo, activo, password_hash FROM admin_users WHERE correo = ?", (correo,)
            )
            if row and int(row["activo"]) == 1:
                motivo = "recuperacion" if row["password_hash"] else "activacion"
                problema = enviar_enlace_clave(dict(row), motivo)
                if problema:
                    audit_log.error("No se envió el enlace de acceso usuario=%s: %s", row["id"], problema)
            else:
                audit_log.info(
                    "Recuperación pedida para un correo sin cuenta activa ip=%s correo=%s",
                    ip, notificaciones.enmascarar_correo(correo),
                )
        flash(MENSAJE_RECUPERACION, "success")
        return redirect(url_for("admin_login"))
    return render_template("admin_forgot.html")


def _abrir_enlace_clave(token: str):
    """Canjea el token del enlace por su id en la sesión y redirige a /admin/clave, sin token."""
    ip = client_ip()
    espera = token_ip_limiter.remaining(ip)
    if espera:
        return render_template("admin_set_password.html", valido=False, espera=texto_espera(espera)), 429
    info = token_vigente(token)
    if not info:
        token_ip_limiter.register_failure(ip)
        audit_log.warning("Enlace de acceso inválido o vencido ip=%s", ip)
        session.pop("clave_token_id", None)
        return render_template("admin_set_password.html", valido=False), 404
    session["clave_token_id"] = info["token_id"]
    return redirect(url_for("admin_set_password"), code=303)


@app.route("/admin/clave", methods=["GET", "POST"])
def admin_set_password():
    """Enlace del correo: crea o restablece la contraseña. Un solo uso, vence en 1 hora.

    El enlace trae el token en el fragmento (#t=...). La página lo lee con JavaScript, lo envía
    por POST (accion=abrir) y el servidor guarda en la sesión solo el id del enlace.
    """
    if request.method == "POST" and request.form.get("accion") == "abrir":
        return _abrir_enlace_clave((request.form.get("token") or "").strip())

    info = token_vigente_por_id(session.get("clave_token_id"))
    if not info:
        session.pop("clave_token_id", None)
        if request.method == "GET":
            return render_template("admin_set_password.html", abriendo=True)
        return render_template("admin_set_password.html", valido=False), 404

    errores = []
    if request.method == "POST":
        password = request.form.get("password") or ""
        errores = validar_clave(password, request.form.get("password2") or "", info["correo"])
        if not errores:
            ahora = _ahora()
            db = get_db()
            try:
                usado = execute(
                    "UPDATE admin_password_tokens SET used_at = ? WHERE id = ? AND used_at IS NULL",
                    (ahora, info["token_id"]), commit=False,
                ).rowcount
                if usado != 1:  # dos envíos simultáneos del mismo enlace: solo vale el primero
                    db.rollback()
                    session.pop("clave_token_id", None)
                    return render_template("admin_set_password.html", valido=False), 404
                # Usado un enlace, los demás del mismo usuario dejan de servir.
                execute(
                    "UPDATE admin_password_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                    (ahora, info["user_id"]), commit=False,
                )
                execute(
                    "UPDATE admin_users SET password_hash = ?, updated_at = ? WHERE id = ?",
                    (generate_password_hash(password), ahora, info["user_id"]), commit=False,
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            # Quien tiene el enlace es dueño del correo: se levanta el bloqueo por intentos fallidos.
            admin_correo_limiter.reset(info["correo"])
            audit_log.info(
                "Contraseña definida con enlace usuario=%s motivo=%s ip=%s",
                info["user_id"], info["motivo"], client_ip(),
            )
            registrar_accion("clave_definida_con_enlace", f"motivo={info['motivo']}", usuario_id=info["user_id"])
            session.clear()
            flash("Contraseña guardada. Ya puede ingresar con su correo y la nueva contraseña.", "success")
            return redirect(url_for("admin_login"))

    return render_template(
        "admin_set_password.html", valido=True, info=info, errores=errores,
        clave_min=CLAVE_MIN,
    ), (422 if errores else 200)


@app.route("/admin/clave/<token>")
def admin_set_password_anterior(token):
    """Enlaces enviados antes de la versión 1.4.0 (token en la ruta). Vencen en 1 hora, así que
    esta ruta se puede retirar en la versión siguiente."""
    return _abrir_enlace_clave(token)


# --- Usuarios del panel (solo Administrador) ---------------------------------
def registrar_accion(accion: str, detalle: str = "", usuario_id=None, ip=None):
    """Guarda la acción en admin_audit (solo inserción). Sin datos personales de asociados.

    Si falla, la acción ya hecha no se revierte: queda el error en el log de la aplicación.
    """
    if usuario_id is None:
        usuario = current_admin()
        usuario_id = usuario["id"] if usuario else None
    try:
        execute(
            "INSERT INTO admin_audit (created_at, usuario_id, accion, detalle, ip) VALUES (?, ?, ?, ?, ?)",
            (_ahora(), usuario_id, accion, str(detalle)[:1000], ip if ip is not None else client_ip()),
        )
    except Exception:
        get_db().rollback()
        audit_log.exception("No fue posible registrar la acción %s en admin_audit", accion)


def _usuario_por_id(user_id):
    row = fetchone("SELECT id, nombre, correo, rol, activo, password_hash FROM admin_users WHERE id = ?", (user_id,))
    return dict(row) if row else None


@app.route("/admin/usuarios")
def admin_users():
    guard = admin_guard()
    if guard:
        return guard
    rows = fetchall(
        """
        SELECT id, nombre, correo, rol, activo, created_at, last_login_at,
               CASE WHEN password_hash IS NULL THEN 0 ELSE 1 END AS tiene_clave
        FROM admin_users ORDER BY activo DESC, nombre
        """
    )
    return render_template(
        "admin_users.html", usuarios=rows, correo_configurado=notificaciones.correo_configurado(),
        volver_a="resumen",
    )


def _avisar_envio(problema: str, exito: str):
    if problema:
        flash(f"No se pudo enviar el enlace: {problema}. Puede reenviarlo más tarde desde esta lista.", "warning")
    else:
        flash(exito, "success")


@app.route("/admin/usuarios/crear", methods=["POST"])
def admin_create_user():
    guard = admin_guard()
    if guard:
        return guard
    nombre = " ".join((request.form.get("nombre") or "").split())[:120]
    correo = notificaciones.normalizar_correo(request.form.get("correo"))
    rol = request.form.get("rol") or ""
    if not nombre or not correo or rol not in ROLES:
        flash("Escriba el nombre, un correo válido y el perfil del usuario.", "error")
        return redirect(url_for("admin_users"))
    if fetchone("SELECT id FROM admin_users WHERE correo = ?", (correo,)):
        flash("Ya existe un usuario con ese correo.", "error")
        return redirect(url_for("admin_users"))
    try:
        execute(
            "INSERT INTO admin_users (nombre, correo, rol, activo, created_at) VALUES (?, ?, ?, 1, ?)",
            (nombre, correo, rol, _ahora()),
        )
    except Exception:
        get_db().rollback()
        audit_log.exception("No fue posible crear el usuario del panel")
        flash("No fue posible crear el usuario. Verifique que el correo no esté registrado.", "error")
        return redirect(url_for("admin_users"))
    nuevo = dict(fetchone("SELECT id, nombre, correo, rol FROM admin_users WHERE correo = ?", (correo,)))
    audit_log.info("Usuario del panel creado usuario=%s rol=%s por=%s", nuevo["id"], rol, current_admin()["id"])
    registrar_accion("usuario_creado", f"usuario={nuevo['id']} rol={rol}")
    problema = enviar_enlace_clave(nuevo, "activacion")
    _avisar_envio(
        problema, f"Usuario creado. Enviamos a {correo} el enlace para crear su contraseña (vence en 1 hora)."
    )
    return redirect(url_for("admin_users"))


@app.route("/admin/usuarios/<int:user_id>/rol", methods=["POST"])
def admin_user_role(user_id):
    guard = admin_guard()
    if guard:
        return guard
    yo = current_admin()
    rol = request.form.get("rol") or ""
    usuario = _usuario_por_id(user_id)
    if not usuario or rol not in ROLES:
        flash("Usuario o perfil no válido.", "error")
    elif user_id == yo["id"] and rol != ROL_ADMIN:
        flash("No puede quitarse a sí mismo el perfil de Administrador.", "error")
    elif usuario["rol"] != rol:
        execute("UPDATE admin_users SET rol = ?, updated_at = ? WHERE id = ?", (rol, _ahora(), user_id))
        audit_log.info("Perfil cambiado usuario=%s %s->%s por=%s", user_id, usuario["rol"], rol, yo["id"])
        registrar_accion("perfil_cambiado", f"usuario={user_id} {usuario['rol']}->{rol}")
        flash(f"{usuario['nombre']} ahora tiene el perfil {ROLES[rol]}.", "success")
    return redirect(url_for("admin_users"))


@app.route("/admin/usuarios/<int:user_id>/activo", methods=["POST"])
def admin_user_active(user_id):
    guard = admin_guard()
    if guard:
        return guard
    yo = current_admin()
    activo = request.form.get("activo") == "1"
    usuario = _usuario_por_id(user_id)
    if not usuario:
        flash("Usuario no encontrado.", "error")
    elif user_id == yo["id"] and not activo:
        flash("No puede desactivarse a sí mismo.", "error")
    else:
        ahora = _ahora()
        execute(
            "UPDATE admin_users SET activo = ?, updated_at = ? WHERE id = ?",
            (1 if activo else 0, ahora, user_id), commit=False,
        )
        if not activo:  # sus enlaces pendientes dejan de servir
            execute(
                "UPDATE admin_password_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (ahora, user_id), commit=False,
            )
        get_db().commit()
        audit_log.info("Usuario %s usuario=%s por=%s", "activado" if activo else "desactivado", user_id, yo["id"])
        registrar_accion("usuario_activado" if activo else "usuario_desactivado", f"usuario={user_id}")
        flash(f"{usuario['nombre']} quedó {'activo' if activo else 'inactivo'}.", "success")
    return redirect(url_for("admin_users"))


@app.route("/admin/usuarios/<int:user_id>/enlace", methods=["POST"])
def admin_user_link(user_id):
    guard = admin_guard()
    if guard:
        return guard
    usuario = _usuario_por_id(user_id)
    if not usuario:
        flash("Usuario no encontrado.", "error")
    elif int(usuario["activo"]) != 1:
        flash("Active el usuario antes de enviarle el enlace.", "error")
    else:
        motivo = "recuperacion" if usuario["password_hash"] else "activacion"
        problema = enviar_enlace_clave(usuario, motivo)
        audit_log.info("Enlace reenviado usuario=%s por=%s", user_id, current_admin()["id"])
        registrar_accion("enlace_reenviado", f"usuario={user_id} motivo={motivo}")
        _avisar_envio(problema, f"Enviamos a {usuario['correo']} un enlace nuevo (vence en 1 hora).")
    return redirect(url_for("admin_users"))


@app.route("/admin/dashboard")
def admin_dashboard():
    guard = admin_guard()
    if guard:
        return guard

    stats = {
        "associates": int(fetchone("SELECT COUNT(*) AS total FROM associates")["total"]),
        "associates_with_email": int(fetchone(
            "SELECT COUNT(*) AS total FROM associates WHERE correo IS NOT NULL AND correo <> ''"
        )["total"]),
        "notifications_sent": int(fetchone(
            "SELECT COUNT(*) AS total FROM notifications WHERE estado = 'enviado'"
        )["total"]),
        "notifications_failed": int(fetchone(
            "SELECT COUNT(*) AS total FROM notifications WHERE estado = 'error'"
        )["total"]),
        "proposals": int(fetchone("SELECT COUNT(*) AS total FROM proposals")["total"]),
        "unique_submitters": int(fetchone("SELECT COUNT(DISTINCT cedula) AS total FROM proposals")["total"]),
        "repeat_submitters": int(fetchone(
            "SELECT COUNT(*) AS total FROM (SELECT cedula FROM proposals GROUP BY cedula HAVING COUNT(*) > 1) t"
        )["total"]),
    }
    columnas = "id, cedula, nombre, articulo, paragrafo, tipo_cambio, estado, created_at"
    recent = fetchall(f"SELECT {columnas} FROM proposals ORDER BY id DESC LIMIT 10")  # nosec B608
    dashboard_proposals = fetchall(f"SELECT {columnas} FROM proposals ORDER BY id DESC LIMIT 250")  # nosec B608
    structure = load_structure()
    restrictions = get_statute_restrictions()
    versiones = fetchall(
        """
        SELECT v.id, v.cargado_at, v.origen, v.articulos, v.vigente, v.nombre_archivo, COUNT(p.id) AS propuestas
        FROM statute_versions v LEFT JOIN proposals p ON p.statute_version_id = v.id
        GROUP BY v.id, v.cargado_at, v.origen, v.articulos, v.vigente, v.nombre_archivo
        ORDER BY v.id DESC
        """
    )

    return render_template(
        "admin_dashboard.html",
        statute_versions=versiones,
        origenes_version=ORIGENES_VERSION,
        stats=stats,
        recent=recent,
        dashboard_proposals=dashboard_proposals,
        statute_available=STATUTE_PDF.exists(),
        statute_data=structure,
        statute_restrictions=restrictions,
        restriction_count=len(restrictions),
        structure_count=len(structure.get("items", [])),
        article_count=structure.get("article_count", 0),
        database_mode="PostgreSQL" if USE_POSTGRES else "SQLite local",
    )


def _structure_has_reference(structure, reference):
    """Comprueba que una restricción provenga realmente del Estatuto procesado."""
    return resolve_statute_reference(structure, reference) is not None


@app.route("/admin/restricciones/guardar", methods=["POST"])
def admin_save_restriction():
    guard = admin_guard()
    if guard:
        return guard

    reference = {
        "capitulo": (request.form.get("capitulo") or "").strip(),
        "articulo": (request.form.get("articulo") or "").strip(),
        "paragrafo": (request.form.get("paragrafo") or "").strip(),
        "numeral": (request.form.get("numeral") or "").strip(),
        "literal": (request.form.get("literal") or "").strip(),
    }
    mensaje = (request.form.get("mensaje") or "").strip()[:300] or "Este texto no está habilitado para cambios."

    if not any(reference.values()):
        flash("Seleccione en el Estatuto el texto que desea marcar como no editable.", "error")
        return redirect(url_for("admin_dashboard", section="restricciones"))

    structure = load_structure()
    if not _structure_has_reference(structure, reference):
        flash("La referencia seleccionada no coincide con el Estatuto vigente.", "error")
        return redirect(url_for("admin_dashboard", section="restricciones"))

    params = tuple(reference[field] for field in ("capitulo", "articulo", "paragrafo", "numeral", "literal"))
    existing = fetchone(
        """
        SELECT id FROM statute_restrictions
        WHERE active = 1
          AND COALESCE(capitulo, '') = ?
          AND COALESCE(articulo, '') = ?
          AND COALESCE(paragrafo, '') = ?
          AND COALESCE(numeral, '') = ?
          AND COALESCE(literal, '') = ?
        LIMIT 1
        """,
        params,
    )

    referencia_txt = " ".join(f"{k}={v}" for k, v in reference.items() if v)
    if existing:
        execute("UPDATE statute_restrictions SET mensaje = ? WHERE id = ?", (mensaje, existing["id"]))
        registrar_accion("restriccion_actualizada", f"id={existing['id']} {referencia_txt}")
        flash("La restricción ya existía; se actualizó su mensaje.", "success")
    else:
        # Si la misma referencia existía desactivada, se reactiva en lugar de duplicarla.
        inactive = fetchone(
            """
            SELECT id FROM statute_restrictions
            WHERE active = 0
              AND COALESCE(capitulo, '') = ?
              AND COALESCE(articulo, '') = ?
              AND COALESCE(paragrafo, '') = ?
              AND COALESCE(numeral, '') = ?
              AND COALESCE(literal, '') = ?
            ORDER BY id DESC LIMIT 1
            """,
            params,
        )
        if inactive:
            execute(
                "UPDATE statute_restrictions SET mensaje = ?, active = 1 WHERE id = ?",
                (mensaje, inactive["id"]),
            )
        else:
            execute(
                """
                INSERT INTO statute_restrictions
                    (capitulo, articulo, paragrafo, numeral, literal, mensaje, active)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                """,
                params + (mensaje,),
            )
        registrar_accion("restriccion_creada", referencia_txt)
        flash("Texto marcado como no editable.", "success")

    return redirect(url_for("admin_dashboard", section="restricciones"))


@app.route("/admin/restricciones/<int:restriction_id>/habilitar", methods=["POST"])
def admin_enable_restriction(restriction_id):
    guard = admin_guard()
    if guard:
        return guard

    row = fetchone("SELECT id FROM statute_restrictions WHERE id = ? AND active = 1", (restriction_id,))
    if not row:
        flash("La restricción ya no estaba activa.", "warning")
    else:
        execute("UPDATE statute_restrictions SET active = 0 WHERE id = ?", (restriction_id,))
        registrar_accion("restriccion_retirada", f"id={restriction_id}")
        flash("El texto volvió a quedar habilitado para recibir cambios.", "success")
    return redirect(url_for("admin_dashboard", section="restricciones"))


MODOS_CARGA = ("reemplazar", "agregar")


@app.route("/admin/asociados/cargar", methods=["POST"])
def admin_load_associates():
    guard = admin_guard()
    if guard:
        return guard

    uploaded = request.files.get("base_asociados")
    mode = request.form.get("modo") or ""
    if mode not in MODOS_CARGA:
        flash("Seleccione un modo de carga válido.", "error")
        return redirect(url_for("admin_dashboard", section="asociados"))
    if not uploaded or not uploaded.filename:
        flash(f"Seleccione el archivo de {TEXTOS['personas']}.", "error")
        return redirect(url_for("admin_dashboard", section="asociados"))

    filename = secure_filename(uploaded.filename).lower()
    try:
        if filename.endswith(".csv"):
            raw_rows = _read_csv_associates(uploaded)
        elif filename.endswith((".xlsx", ".xlsm")):
            raw_rows = _read_excel_associates(uploaded)
        else:
            flash("Formato no permitido. Use CSV, XLSX o XLSM.", "error")
            return redirect(url_for("admin_dashboard", section="asociados"))
    except ValueError as exc:
        # Errores de formato redactados por la propia aplicación (columnas faltantes).
        flash(f"No fue posible leer el archivo: {exc}", "error")
        return redirect(url_for("admin_dashboard", section="asociados"))
    except Exception:
        audit_log.exception("Error leyendo la base de asociados")
        flash("No fue posible leer el archivo. Verifique que sea un CSV o Excel válido.", "error")
        return redirect(url_for("admin_dashboard", section="asociados"))

    created_at = _ahora()
    cleaned = {}
    ignored = 0
    with_email = 0
    invalid_email = 0
    for row in raw_rows:
        cedula = normalize_cedula(row.get("cedula"))
        nombre = str(row.get("nombre") or "").strip()
        fecha_iso = normalize_fecha_expedicion(row.get("fecha_expedicion"))
        if not cedula or not nombre or not fecha_iso:
            ignored += 1
            continue
        fecha_db = date.fromisoformat(fecha_iso) if USE_POSTGRES else fecha_iso
        raw_email = str(row.get("correo") or "").strip()
        correo = notificaciones.normalizar_correo(raw_email) or None
        if correo:
            with_email += 1
        elif raw_email:
            invalid_email += 1
        cleaned[cedula] = (cedula, nombre, fecha_db, correo, created_at)

    values = list(cleaned.values())
    if not values:
        flash("El archivo no contiene registros válidos con cédula, nombre y fecha de expedición.", "error")
        return redirect(url_for("admin_dashboard", section="asociados"))

    conn = get_db()
    cur = conn.cursor()
    try:
        if mode == "reemplazar":
            cur.execute("DELETE FROM associates")
        cur.executemany(
            _sql(
                """
                INSERT INTO associates(cedula, nombre, fecha_expedicion, correo, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cedula) DO UPDATE SET
                    nombre = excluded.nombre,
                    fecha_expedicion = excluded.fecha_expedicion,
                    correo = COALESCE(excluded.correo, associates.correo),
                    created_at = excluded.created_at
                """
            ),
            values,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    audit_log.info(
        "Base de asociados cargada modo=%s validos=%s omitidos=%s con_correo=%s correo_invalido=%s ip=%s",
        mode, len(values), ignored, with_email, invalid_email, client_ip(),
    )
    registrar_accion(
        "base_cargada",
        f"modo={mode} validos={len(values)} omitidos={ignored} con_correo={with_email} correo_invalido={invalid_email}",
    )
    flash(
        f"Base actualizada: {len(values)} {TEXTOS['personas']} válidos. Filas omitidas: {ignored}. "
        f"Con correo electrónico: {with_email}. Correos con formato inválido (no cargados): {invalid_email}. "
        "La carga se realizó de forma masiva.",
        "success",
    )
    return redirect(url_for("admin_dashboard", section="asociados"))


PDF_INVALIDO = "El archivo no es un PDF válido o está protegido con contraseña."


def motivo_pdf_rechazado(contenido: bytes) -> str | None:
    """None si el PDF se puede procesar; si no, el motivo que se muestra al administrador."""
    if contenido[:5] != b"%PDF-":
        return PDF_INVALIDO
    import pymupdf

    try:
        # Desde memoria: si el PDF está dañado, PyMuPDF no deja el temporal abierto (en Windows
        # impediría borrarlo).
        with pymupdf.open(stream=contenido, filetype="pdf") as doc:
            if doc.page_count == 0 or doc.needs_pass:
                return PDF_INVALIDO
            revisar_limites(doc)
    except PdfFueraDeLimites as error:  # antes que ValueError, de la que deriva
        return f"No se reemplazó el Estatuto: {error}"
    except (RuntimeError, ValueError):
        return PDF_INVALIDO
    return None


@app.route("/admin/estatuto/cargar", methods=["POST"])
def admin_load_statute():
    guard = admin_guard()
    if guard:
        return guard

    uploaded = request.files.get("estatuto")
    if not uploaded or not uploaded.filename:
        flash("Seleccione el archivo PDF del Estatuto.", "error")
        return redirect(url_for("admin_dashboard", section="estatuto"))

    if not secure_filename(uploaded.filename).lower().endswith(".pdf"):
        flash("El documento debe ser un archivo PDF.", "error")
        return redirect(url_for("admin_dashboard", section="estatuto"))

    # Con propuestas registradas, el reemplazo exige confirmación expresa: las propuestas no cambian
    # y quedan asociadas a la versión sobre la que se hicieron.
    propuestas_existentes = int(fetchone("SELECT COUNT(*) AS total FROM proposals")["total"])
    if propuestas_existentes and request.form.get("confirmar_reemplazo") != "on":
        flash(
            f"Hay {propuestas_existentes} propuestas registradas sobre el Estatuto vigente. Para reemplazarlo, "
            "marque la confirmación: las propuestas seguirán asociadas a la versión sobre la que se hicieron.",
            "error",
        )
        return redirect(url_for("admin_dashboard", section="estatuto"))

    # Se valida y se procesa desde un archivo temporal: el Estatuto vigente (PDF, estructura e
    # imágenes) solo se reemplaza si todo termina bien.
    fd, tmp_name = tempfile.mkstemp(suffix=".pdf", dir=DATA_DIR)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        try:
            uploaded.save(tmp_path)
            motivo = motivo_pdf_rechazado(tmp_path.read_bytes())
        except Exception:
            audit_log.exception("Error validando el PDF del Estatuto")
            motivo = PDF_INVALIDO
        if motivo:
            flash(motivo, "error")
            return redirect(url_for("admin_dashboard", section="estatuto"))
        try:
            result = process_statute_pdf(str(tmp_path), str(STATUTE_STRUCTURE), str(PAGE_IMAGES_DIR))
        except PdfFueraDeLimites as error:
            audit_log.warning("Estatuto rechazado por los límites de procesamiento: %s", error)
            flash(f"No se reemplazó el Estatuto: {error}", "error")
            return redirect(url_for("admin_dashboard", section="estatuto"))
        except Exception:
            audit_log.exception("Error procesando el PDF del Estatuto")
            flash("No se reemplazó el Estatuto: no fue posible procesar el PDF. Revise el registro de la "
                  "aplicación.", "error")
            return redirect(url_for("admin_dashboard", section="estatuto"))
        os.replace(tmp_path, STATUTE_PDF)
    finally:
        tmp_path.unlink(missing_ok=True)

    articulos, zonas = result.get("article_count", 0), len(result.get("items", []))
    try:
        conn = get_db()
        version_id = registrar_version_estatuto(
            conn, "carga", articulos=articulos, zonas=zonas,
            nombre_archivo=secure_filename(uploaded.filename), usuario_id=current_admin()["id"],
        )
        conn.commit()
    except Exception:
        # Al arrancar, sincronizar_version_estatuto registra el PDF vigente si falta su versión.
        audit_log.exception("Error registrando la versión del Estatuto")
        flash("El Estatuto se reemplazó, pero no se pudo registrar su versión. Revise el registro de la "
              "aplicación.", "error")
        return redirect(url_for("admin_dashboard", section="estatuto"))
    audit_log.info("Estatuto reemplazado ip=%s version=%s articulos=%s", client_ip(), version_id, articulos)
    registrar_accion(
        "estatuto_cargado",
        f"version={version_id} articulos={articulos} propuestas_existentes={propuestas_existentes}",
    )
    flash(
        f"Estatuto actualizado correctamente (versión {version_id}): {articulos} artículos "
        f"y {zonas} zonas seleccionables.",
        "success",
    )
    sin_referencia = [r for r in get_statute_restrictions() if not _structure_has_reference(result, r)]
    if sin_referencia:
        flash(
            f"{len(sin_referencia)} textos no editables activos no se encuentran en el Estatuto nuevo. "
            "Revíselos en «Textos no editables».",
            "error",
        )
    return redirect(url_for("admin_dashboard", section="estatuto"))


@app.route("/admin/estatuto/versiones/<int:version_id>.pdf")
def admin_statute_version_pdf(version_id):
    """PDF de una versión del Estatuto (la que citan las propuestas hechas sobre ella)."""
    guard = admin_guard(ROL_ADMIN, ROL_COMISION)
    if guard:
        return guard
    fila = fetchone("SELECT sha256 FROM statute_versions WHERE id = ?", (version_id,))
    copia = STATUTE_VERSIONS_DIR / f"{fila['sha256']}.pdf" if fila else None
    if not copia or not copia.exists():
        return "Versión no encontrada.", 404
    return send_file(copia, mimetype="application/pdf", conditional=True,
                     download_name=f"estatuto_version_{version_id}.pdf")


@app.route("/admin/configuracion", methods=["POST"])
def admin_settings():
    guard = admin_guard()
    if guard:
        return guard

    values = {key: (request.form.get(key) or "").strip() for key in ("admission_url", "privacy_url", "statute_title")}
    for key in ("admission_url", "privacy_url"):
        if values[key] and not safe_external_url(values[key]):
            flash("Los enlaces deben ser direcciones web completas que empiecen por https://.", "error")
            return redirect(url_for("admin_dashboard", section="configuracion"))
    if len(values["statute_title"]) > 200:
        flash("El título del Estatuto admite máximo 200 caracteres.", "error")
        return redirect(url_for("admin_dashboard", section="configuracion"))
    anteriores = get_settings()
    cambiados = []
    for key, value in values.items():
        if value:
            save_setting(key, value)
            if anteriores.get(key) != value:
                cambiados.append(key)
    audit_log.info("Configuración modificada ip=%s", client_ip())
    registrar_accion("configuracion_modificada", "campos=" + (",".join(cambiados) or "ninguno"))
    flash("Configuración guardada.", "success")
    return redirect(url_for("admin_dashboard", section="configuracion"))


PROPUESTAS_POR_PAGINA = 100


@app.route("/admin/propuestas")
def admin_proposals():
    guard = admin_guard(ROL_ADMIN, ROL_COMISION)
    if guard:
        return guard

    q = (request.args.get("q") or "").strip()[:200]
    estado = request.args.get("estado") or ""
    if estado not in ESTADOS:
        estado = ""
    condiciones: list[str] = []
    params: list[str | int] = []
    if q:
        term = f"%{q.lower()}%"
        busqueda = "LOWER(cedula) LIKE ? OR LOWER(nombre) LIKE ? OR LOWER(articulo) LIKE ? OR LOWER(propuesta) LIKE ?"
        params += [term, term, term, term]
        numero = q.lstrip("#").strip()
        if numero.isdigit() and len(numero) <= 12:  # "150" o "#150": también busca por número de propuesta
            busqueda += " OR id = ?"
            params.append(int(numero))
        condiciones.append(f"({busqueda})")
    if estado:
        condiciones.append("estado = ?")
        params.append(estado)
    # condiciones solo contiene textos fijos con marcadores "?"; los valores van en params.
    where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
    total = int(fetchone(f"SELECT COUNT(*) AS total FROM proposals {where}", tuple(params))["total"])  # nosec B608
    paginas = max(1, math.ceil(total / PROPUESTAS_POR_PAGINA))
    pagina = min(max(request.args.get("pagina", 1, type=int) or 1, 1), paginas)
    consulta = (
        "SELECT id, cedula, nombre, capitulo, articulo, paragrafo, tipo_cambio, estado, created_at "
        f"FROM proposals {where} ORDER BY id DESC LIMIT ? OFFSET ?"  # nosec B608
    )
    rows = fetchall(consulta, (*params, PROPUESTAS_POR_PAGINA, (pagina - 1) * PROPUESTAS_POR_PAGINA))
    conteo = dict.fromkeys(ESTADOS, 0)
    for row in fetchall("SELECT estado, COUNT(*) AS total FROM proposals GROUP BY estado"):
        if row["estado"] in conteo:
            conteo[row["estado"]] = int(row["total"])
    return render_template(
        "admin_proposals.html", rows=rows, q=q, estado=estado, conteo=conteo,
        total=total, pagina=pagina, paginas=paginas,
        desde=(pagina - 1) * PROPUESTAS_POR_PAGINA + 1 if total else 0,
        hasta=min(pagina * PROPUESTAS_POR_PAGINA, total),
    )


MAX_OBSERVACION = 2000
MAX_UNIFICA = 20
DECISIONES = ("aceptada", "rechazada", "unificada", "pendiente")


def parse_ids_propuestas(texto: str):
    """'150, #162 y 170' → [150, 162, 170]; None si trae algo distinto de números."""
    texto = re.sub(r"\by\b", ",", (texto or "").lower())
    if not re.fullmatch(r"[\s#,;0-9]*", texto):
        return None
    ids = []
    for numero in re.findall(r"\d+", texto):
        if len(numero) <= 12 and int(numero) not in ids:
            ids.append(int(numero))
    return ids


def _validar_unificacion(proposal_id, texto):
    """Devuelve (destinos, errores) para la decisión «Unifica»."""
    destinos = parse_ids_propuestas(texto)
    if destinos is None:
        return [], ["En «Unifica con» escriba solo números de propuesta separados por coma (p. ej. 150, 162)."]
    if not destinos:
        return [], ["Indique el número de la propuesta con la que se unifica."]
    if proposal_id in destinos:
        return [], ["Una propuesta no puede unificarse consigo misma."]
    if len(destinos) > MAX_UNIFICA:
        return [], [f"Se puede unificar con máximo {MAX_UNIFICA} propuestas a la vez."]
    marcas = ", ".join("?" for _ in destinos)
    encontradas = {
        int(row["id"]): row["estado"]
        # Solo se interpolan marcadores "?"; los valores van como parámetros.
        for row in fetchall(f"SELECT id, estado FROM proposals WHERE id IN ({marcas})", tuple(destinos))  # nosec B608
    }
    errores = []
    faltan = [f"#{d}" for d in destinos if d not in encontradas]
    if faltan:
        errores.append(f"No existe la propuesta {', '.join(faltan)}.")
    # Una propuesta ya unificada remite a otra: se unifica con esa otra. Así no se forman ciclos.
    ya_unificadas = [f"#{d}" for d in destinos if encontradas.get(d) == "unificada"]
    if ya_unificadas:
        errores.append(
            f"La propuesta {', '.join(ya_unificadas)} ya está unificada con otra; unifique con aquella."
        )
    return destinos, errores


def _render_proposal_detail(proposal_id, errores=None, form=None, status=200):
    proposal_row = fetchone("SELECT * FROM proposals WHERE id = ?", (proposal_id,))
    if not proposal_row:
        return "Propuesta no encontrada.", 404
    unifica_con = fetchall(
        """
        SELECT p.id, p.nombre, p.estado FROM proposal_unions u JOIN proposals p ON p.id = u.destino_id
        WHERE u.proposal_id = ? ORDER BY p.id
        """,
        (proposal_id,),
    )
    unificadas_aqui = fetchall(
        """
        SELECT p.id, p.nombre, p.estado FROM proposal_unions u JOIN proposals p ON p.id = u.proposal_id
        WHERE u.destino_id = ? ORDER BY p.id
        """,
        (proposal_id,),
    )
    historial = fetchall(
        """
        SELECT estado, observacion, unifica_con, usuario_nombre, created_at
        FROM proposal_decisions WHERE proposal_id = ? ORDER BY id DESC
        """,
        (proposal_id,),
    )
    relacionadas = []
    if proposal_row["articulo"]:
        relacionadas = fetchall(
            """
            SELECT id, nombre, paragrafo, numeral, literal, tipo_cambio, estado FROM proposals
            WHERE articulo = ? AND id <> ? ORDER BY id LIMIT 50
            """,
            (proposal_row["articulo"], proposal_id),
        )
    version = None
    if proposal_row["statute_version_id"]:
        version = fetchone(
            "SELECT id, cargado_at, origen FROM statute_versions WHERE id = ?", (proposal_row["statute_version_id"],)
        )
    if form is None:
        form = {"observacion": "", "unifica_con": ", ".join(str(row["id"]) for row in unifica_con)}
    return render_template(
        "admin_proposal_detail.html",
        proposal=proposal_row, unifica_con=unifica_con, unificadas_aqui=unificadas_aqui,
        historial=historial, relacionadas=relacionadas, errores=errores or [], form=form,
        max_observacion=MAX_OBSERVACION,
        version=version,
    ), status


@app.route("/admin/propuestas/<int:proposal_id>")
def admin_proposal_detail(proposal_id):
    guard = admin_guard(ROL_ADMIN, ROL_COMISION)
    if guard:
        return guard
    return _render_proposal_detail(proposal_id)


@app.route("/admin/propuestas/<int:proposal_id>/decision", methods=["POST"])
def admin_proposal_decide(proposal_id):
    """Acepta, Rechaza, Unifica (o vuelve a Pendiente). La observación es obligatoria siempre."""
    guard = admin_guard(ROL_ADMIN, ROL_COMISION)
    if guard:
        return guard
    user = current_admin()
    actual = fetchone("SELECT id, estado FROM proposals WHERE id = ?", (proposal_id,))
    if not actual:
        return "Propuesta no encontrada.", 404

    decision = request.form.get("decision") or ""
    observacion = (request.form.get("observacion") or "").strip()
    unifica_texto = (request.form.get("unifica_con") or "").strip()[:300]
    errores, destinos = [], []
    if decision not in DECISIONES:
        errores.append("Elija Acepta, Rechaza o Unifica.")
    if not observacion:
        errores.append("Escriba las observaciones: son obligatorias para registrar la decisión.")
    elif len(observacion) > MAX_OBSERVACION:
        errores.append(f"Las observaciones admiten máximo {MAX_OBSERVACION} caracteres.")
    if decision == "unificada":
        destinos, errores_union = _validar_unificacion(proposal_id, unifica_texto)
        errores += errores_union
    if errores:
        return _render_proposal_detail(
            proposal_id, errores=errores, status=422,
            form={"observacion": observacion[:MAX_OBSERVACION], "unifica_con": unifica_texto},
        )

    ahora = _ahora()
    unifica_txt = ", ".join(f"#{d}" for d in destinos) or None
    db = get_db()
    try:
        execute(
            "UPDATE proposals SET estado = ?, estado_observacion = ?, estado_usuario = ?, estado_at = ? WHERE id = ?",
            (decision, observacion, user["nombre"], ahora, proposal_id), commit=False,
        )
        execute("DELETE FROM proposal_unions WHERE proposal_id = ?", (proposal_id,), commit=False)
        for destino in destinos:
            execute(
                "INSERT INTO proposal_unions (proposal_id, destino_id) VALUES (?, ?)",
                (proposal_id, destino), commit=False,
            )
        execute(
            "INSERT INTO proposal_decisions "
            "(proposal_id, estado, observacion, unifica_con, usuario_id, usuario_nombre, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (proposal_id, decision, observacion, unifica_txt, user["id"], user["nombre"], ahora), commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()
        audit_log.exception("No fue posible registrar la decisión de la propuesta id=%s", proposal_id)
        flash("No fue posible registrar la decisión. Intente nuevamente.", "error")
        return redirect(url_for("admin_proposal_detail", proposal_id=proposal_id))

    audit_log.info(
        "Decisión de propuesta id=%s estado=%s->%s unifica_con=%s usuario=%s",
        proposal_id, actual["estado"], decision, unifica_txt or "", user["id"],
    )
    registrar_accion(
        "decision_propuesta",
        f"propuesta={proposal_id} {actual['estado']}->{decision}"
        + (f" unifica_con={unifica_txt}" if unifica_txt else ""),
        usuario_id=user["id"],
    )
    detalle = f" con {unifica_txt}" if unifica_txt else ""
    flash(f"Propuesta #{proposal_id}: {ESTADOS[decision]}{detalle}.", "success")
    return redirect(url_for("admin_proposal_detail", proposal_id=proposal_id))


@app.route("/admin/exportar.xlsx")
def admin_export():
    guard = admin_guard()
    if guard:
        return guard

    rows = fetchall("SELECT * FROM proposals ORDER BY id DESC")
    unifica_con, unificadas_aqui = defaultdict(list), defaultdict(list)
    for union in fetchall("SELECT proposal_id, destino_id FROM proposal_unions ORDER BY proposal_id, destino_id"):
        unifica_con[int(union["proposal_id"])].append(f"#{union['destino_id']}")
        unificadas_aqui[int(union["destino_id"])].append(f"#{union['proposal_id']}")
    historial = fetchall(
        "SELECT proposal_id, estado, observacion, unifica_con, usuario_nombre, created_at "
        "FROM proposal_decisions ORDER BY proposal_id DESC, id"
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "Propuestas"
    header_fill = PatternFill("solid", fgColor="0B8F3A")

    def encabezado(hoja, titulos):
        hoja.append(titulos)
        for cell in hoja[1]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = header_fill

    def fila(hoja, valores):
        hoja.append([excel_safe(value) for value in valores])
        # Todo texto se guarda como texto literal: Excel nunca lo evalúa como fórmula.
        for cell in hoja[hoja.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"

    def ajustar(hoja, anchos):
        for col, width in anchos.items():
            hoja.column_dimensions[col].width = width
        hoja.freeze_panes = "A2"
        hoja.auto_filter.ref = hoja.dimensions

    encabezado(ws, [
        "ID", "Cédula", "Nombre", "Capítulo", "Artículo", "Parágrafo", "Numeral", "Literal",
        "Página", "Texto de referencia", "Tipo de solicitud", "Propuesta", "Justificación",
        "Modalidad", "Grupo", "Autorización datos", "Fecha",
        "Estado", "Observaciones de la decisión", "Unificada con", "Propuestas unificadas en esta",
        "Decidido por", "Fecha de la decisión", "Versión del Estatuto",
    ])
    for row in rows:
        data = dict(row)
        pid = int(data["id"])
        fila(ws, [
            data.get("id"), data.get("cedula"), data.get("nombre"), data.get("capitulo"),
            data.get("articulo"), data.get("paragrafo"), data.get("numeral"), data.get("literal"),
            data.get("pagina"), data.get("referencia_texto"), data.get("tipo_cambio"),
            data.get("propuesta"), data.get("justificacion"), data.get("modalidad_propuesta"),
            data.get("grupo_propuesta"), fecha_legible(data.get("consentimiento_at"), True),
            fecha_legible(data.get("created_at"), True),
            ESTADOS.get(data.get("estado") or "pendiente", data.get("estado")),
            data.get("estado_observacion"), ", ".join(unifica_con[pid]), ", ".join(unificadas_aqui[pid]),
            data.get("estado_usuario"), fecha_legible(data.get("estado_at"), True),
            data.get("statute_version_id"),
        ])
    ajustar(ws, {
        "A": 8, "B": 18, "C": 30, "D": 34, "E": 12, "F": 14, "G": 12, "H": 10,
        "I": 10, "J": 65, "K": 20, "L": 70, "M": 70, "N": 22, "O": 26, "P": 22, "Q": 22,
        "R": 14, "S": 60, "T": 18, "U": 22, "V": 28, "W": 22, "X": 12,
    })

    ws_historial = wb.create_sheet("Historial de decisiones")
    encabezado(ws_historial, ["Propuesta", "Estado", "Observaciones", "Unificada con", "Usuario", "Fecha"])
    for decision in historial:
        fila(ws_historial, [
            decision["proposal_id"], ESTADOS.get(decision["estado"], decision["estado"]),
            decision["observacion"], decision["unifica_con"], decision["usuario_nombre"],
            fecha_legible(decision["created_at"], True),
        ])
    ajustar(ws_historial, {"A": 11, "B": 14, "C": 80, "D": 18, "E": 30, "F": 22})

    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)
    audit_log.info(
        "Exportación de propuestas a Excel registros=%s usuario=%s ip=%s", len(rows), current_admin()["id"], client_ip()
    )
    registrar_accion("exportacion_excel", f"registros={len(rows)}")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return send_file(
        stream,
        as_attachment=True,
        download_name=f"propuestas_estatuto_{stamp}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.route("/admin/salir", methods=["POST"])
def admin_logout():
    user = current_admin()
    if user:
        registrar_accion("salida", usuario_id=user["id"])
    session.clear()
    audit_log.info("Logout admin usuario=%s ip=%s", user["id"] if user else "-", client_ip())
    flash("Sesión administrativa finalizada.", "success")
    return redirect(url_for("admin_login"))


@app.cli.command("restablecer-admin")
@click.argument("correo")
@click.option("--nombre", default="", help="Nombre para mostrar si el usuario no existe.")
def restablecer_admin(correo, nombre):
    """Acceso de emergencia: deja CORREO como Administrador activo con una contraseña nueva.

    Uso en el servidor (pide la contraseña sin mostrarla):
    docker exec -it estatutos python -m flask --app app restablecer-admin correo@coopetrol.coop
    """
    correo_n = notificaciones.normalizar_correo(correo)
    if not correo_n:
        raise click.ClickException("El correo no es válido.")
    clave = click.prompt("Nueva contraseña", hide_input=True, confirmation_prompt="Repita la contraseña")
    errores = validar_clave(clave, clave, correo_n)
    if errores:
        raise click.ClickException(" ".join(errores))
    ahora = _ahora()
    conn = _connect_database()
    try:
        existente = _direct_execute(conn, "SELECT id FROM admin_users WHERE correo = ?", (correo_n,)).fetchone()
        if existente:
            user_id = existente["id"]
            _direct_execute(
                conn,
                "UPDATE admin_users SET rol = ?, activo = 1, password_hash = ?, updated_at = ? WHERE id = ?",
                (ROL_ADMIN, generate_password_hash(clave), ahora, user_id),
            )
        else:
            nombre = " ".join(nombre.split())[:120] or correo_n.split("@", 1)[0]
            _direct_execute(
                conn,
                "INSERT INTO admin_users (nombre, correo, rol, activo, password_hash, created_at) "
                "VALUES (?, ?, ?, 1, ?, ?)",
                (nombre, correo_n, ROL_ADMIN, generate_password_hash(clave), ahora),
            )
            user_id = _direct_execute(conn, "SELECT id FROM admin_users WHERE correo = ?", (correo_n,)).fetchone()["id"]
        _direct_execute(
            conn, "UPDATE admin_password_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (ahora, user_id),
        )
        _direct_execute(
            conn,
            "INSERT INTO admin_audit (created_at, usuario_id, accion, detalle, ip) VALUES (?, ?, ?, ?, ?)",
            (ahora, user_id, "restablecer_admin_consola", "acceso de emergencia", "consola"),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    audit_log.warning("Acceso de emergencia: administrador restablecido por consola usuario=%s", user_id)
    click.echo(f"Listo: {correo_n} es Administrador activo y ya puede ingresar al panel.")


if __name__ == "__main__":
    # El depurador de Werkzeug permite ejecutar código: solo con FLASK_DEBUG=true explícito.
    app.run(host="127.0.0.1", port=5000, debug=_env_flag("FLASK_DEBUG", False))
