"""Migraciones versionadas del esquema (SQLite y PostgreSQL).

Cada migración tiene un número y se aplica una sola vez; las aplicadas quedan en la tabla
``schema_migrations``. Todas las pendientes se aplican en UNA transacción, con un bloqueo
(``pg_advisory_xact_lock`` en PostgreSQL, ``BEGIN IMMEDIATE`` en SQLite) para que dos procesos que
arrancan a la vez no las apliquen dos veces: si una falla, la base queda como estaba.

Reglas para agregar una migración:
- Número siguiente al último y nombre corto. Nunca se modifica una migración ya publicada.
- Solo cambios compatibles con la versión anterior de la aplicación (agregar tablas, columnas,
  índices o restricciones que esa versión cumpla): así ``actualizar.ps1 -Revertir`` sigue
  funcionando sin restaurar la base. Un cambio incompatible exige restaurar el respaldo que
  ``actualizar.ps1`` toma antes de desplegar.
- Los valores de dominio se copian en la migración (no se importan de app.py): una migración
  debe producir siempre el mismo resultado.
"""
import logging
import re
from datetime import datetime

log = logging.getLogger("estatutos.auditoria")

# Identificador del bloqueo de PostgreSQL (número arbitrario, propio de esta aplicación).
BLOQUEO_PG = 7406213


class Contexto:
    """Cursor y utilidades comunes a los dos motores."""

    def __init__(self, conn, postgres: bool):
        self.conn = conn
        self.cur = conn.cursor()
        self.postgres = postgres
        self.id_col = "BIGSERIAL PRIMARY KEY" if postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        self.ref_col = "BIGINT" if postgres else "INTEGER"
        self.real_col = "DOUBLE PRECISION" if postgres else "REAL"

    def ejecutar(self, sql: str, params=()):
        self.cur.execute(sql.replace("?", "%s") if self.postgres else sql, params)
        return self.cur

    def valor(self, sql: str, params=()):
        fila = self.ejecutar(sql, params).fetchone()
        if fila is None:
            return None
        return next(iter(fila.values())) if isinstance(fila, dict) else fila[0]

    def filas(self, sql: str, params=()):
        return [dict(f) if isinstance(f, dict) else tuple(f) for f in self.ejecutar(sql, params).fetchall()]

    def tablas(self) -> set:
        if self.postgres:
            sql = "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"
        else:
            sql = "SELECT name FROM sqlite_master WHERE type = 'table'"
        return {self._primero(f) for f in self.ejecutar(sql).fetchall()}

    def columnas(self, tabla: str) -> set:
        if self.postgres:
            filas = self.ejecutar(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = ?",
                (tabla,),
            ).fetchall()
            return {self._primero(f) for f in filas}
        return {f[1] for f in self.ejecutar(f"PRAGMA table_info({tabla})").fetchall()}

    def agregar_columna(self, tabla: str, definicion: str):
        nombre = definicion.split()[0]
        if nombre not in self.columnas(tabla):
            self.ejecutar(f"ALTER TABLE {tabla} ADD COLUMN {definicion}")

    @staticmethod
    def _primero(fila):
        return next(iter(fila.values())) if isinstance(fila, dict) else fila[0]


# -----------------------------------------------------------------------------
# 1. Esquema inicial: el de la versión 1.4.0. Idempotente: en una base existente no cambia nada.
# -----------------------------------------------------------------------------
def _m001_esquema_inicial(ctx: Contexto):
    pg = ctx.postgres
    id_col, ref_col, real_col = ctx.id_col, ctx.ref_col, ctx.real_col
    sentencias = [
        "CREATE TABLE IF NOT EXISTS associates (cedula TEXT PRIMARY KEY, created_at TEXT NOT NULL)",
        f"""
        CREATE TABLE IF NOT EXISTS proposals (
            id {id_col},
            cedula TEXT NOT NULL,
            nombre TEXT NOT NULL,
            capitulo TEXT,
            articulo TEXT,
            paragrafo TEXT,
            numeral TEXT,
            literal TEXT,
            pagina INTEGER,
            referencia_texto TEXT,
            tipo_cambio TEXT NOT NULL,
            propuesta TEXT NOT NULL,
            consentimiento_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        f"""
        CREATE TABLE IF NOT EXISTS notifications (
            id {id_col},
            cedula TEXT NOT NULL,
            destino TEXT,
            proposal_ids TEXT NOT NULL,
            estado TEXT NOT NULL,
            intentos INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            created_at TEXT NOT NULL,
            sent_at TEXT
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS statute_restrictions (
            id {id_col},
            capitulo TEXT,
            articulo TEXT,
            paragrafo TEXT,
            numeral TEXT,
            literal TEXT,
            mensaje TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS admin_users (
            id {id_col},
            nombre TEXT NOT NULL,
            correo TEXT NOT NULL UNIQUE,
            rol TEXT NOT NULL,
            activo INTEGER NOT NULL DEFAULT 1,
            password_hash TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            last_login_at TEXT
        )
        """,
        # Solo se guarda el SHA-256 del token: quien lea la base no puede usar los enlaces.
        f"""
        CREATE TABLE IF NOT EXISTS admin_password_tokens (
            id {id_col},
            user_id {ref_col} NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            motivo TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS proposal_decisions (
            id {id_col},
            proposal_id {ref_col} NOT NULL,
            estado TEXT NOT NULL,
            observacion TEXT NOT NULL,
            unifica_con TEXT,
            usuario_id {ref_col},
            usuario_nombre TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_proposal_decisions_proposal ON proposal_decisions (proposal_id)",
        # Unificación vigente: proposal_id se unifica con destino_id.
        f"""
        CREATE TABLE IF NOT EXISTS proposal_unions (
            proposal_id {ref_col} NOT NULL,
            destino_id {ref_col} NOT NULL,
            PRIMARY KEY (proposal_id, destino_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_proposal_unions_destino ON proposal_unions (destino_id)",
        # Límites de intentos compartidos por todos los procesos (clave = HMAC, sin datos legibles).
        f"""
        CREATE TABLE IF NOT EXISTS limites_intentos (
            ambito TEXT NOT NULL,
            clave TEXT NOT NULL,
            fallos INTEGER NOT NULL DEFAULT 0,
            ventana_inicio {real_col} NOT NULL,
            bloqueos INTEGER NOT NULL DEFAULT 0,
            bloqueado_hasta {real_col} NOT NULL DEFAULT 0,
            actualizado {real_col} NOT NULL,
            PRIMARY KEY (ambito, clave)
        )
        """,
        # Sesiones de asociados: solo el SHA-256 del identificador que lleva la cookie.
        f"""
        CREATE TABLE IF NOT EXISTS member_sessions (
            sid_hash TEXT PRIMARY KEY,
            cedula TEXT NOT NULL,
            consent_at TEXT NOT NULL,
            proposal_ids TEXT NOT NULL DEFAULT '',
            creada {real_col} NOT NULL,
            ultimo_uso {real_col} NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_member_sessions_uso ON member_sessions (ultimo_uso)",
        # Pista de auditoría del panel: quién hizo qué y cuándo. Solo inserción (disparadores abajo).
        f"""
        CREATE TABLE IF NOT EXISTS admin_audit (
            id {id_col},
            created_at TEXT NOT NULL,
            usuario_id {ref_col},
            accion TEXT NOT NULL,
            detalle TEXT NOT NULL DEFAULT '',
            ip TEXT NOT NULL DEFAULT ''
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_admin_audit_fecha ON admin_audit (created_at)",
    ]
    if pg:
        sentencias += [
            """
            CREATE OR REPLACE FUNCTION admin_audit_solo_insercion() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'admin_audit es de solo inserción';
            END
            $$
            """,
            """
            CREATE OR REPLACE TRIGGER admin_audit_sin_cambios BEFORE UPDATE OR DELETE ON admin_audit
            FOR EACH ROW EXECUTE FUNCTION admin_audit_solo_insercion()
            """,
            """
            CREATE OR REPLACE TRIGGER admin_audit_sin_vaciar BEFORE TRUNCATE ON admin_audit
            FOR EACH STATEMENT EXECUTE FUNCTION admin_audit_solo_insercion()
            """,
        ]
    else:
        sentencias += [
            """
            CREATE TRIGGER IF NOT EXISTS admin_audit_sin_actualizar BEFORE UPDATE ON admin_audit
            BEGIN SELECT RAISE(ABORT, 'admin_audit es de solo inserción'); END
            """,
            """
            CREATE TRIGGER IF NOT EXISTS admin_audit_sin_borrar BEFORE DELETE ON admin_audit
            BEGIN SELECT RAISE(ABORT, 'admin_audit es de solo inserción'); END
            """,
        ]
    for sentencia in sentencias:
        ctx.ejecutar(sentencia)

    # Columnas agregadas en versiones anteriores a las tablas originales.
    ctx.agregar_columna("associates", "nombre TEXT")
    ctx.agregar_columna("associates", f"fecha_expedicion {'DATE' if pg else 'TEXT'}")
    ctx.agregar_columna("associates", "correo TEXT")
    for columna in ("justificacion", "modalidad_propuesta", "grupo_propuesta"):
        ctx.agregar_columna("proposals", f"{columna} TEXT")
    ctx.agregar_columna("proposals", "estado TEXT NOT NULL DEFAULT 'pendiente'")
    for columna in ("estado_observacion", "estado_usuario", "estado_at"):
        ctx.agregar_columna("proposals", f"{columna} TEXT")

    # Regla inicial solicitada: solo si la base no tiene ninguna. Después el administrador decide
    # (si la desactiva, no se vuelve a crear).
    if not ctx.valor("SELECT COUNT(*) FROM statute_restrictions"):
        ctx.ejecutar(
            "INSERT INTO statute_restrictions (capitulo, articulo, paragrafo, numeral, literal, mensaje, active) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            (None, "1", None, None, None, "Este texto no está habilitado para cambios."),
        )


# -----------------------------------------------------------------------------
# 2. Integridad: claves foráneas, valores de dominio e índices.
# -----------------------------------------------------------------------------
ESTADOS_PROPUESTA = "'pendiente', 'aceptada', 'rechazada', 'unificada'"
RESTRICCIONES_DOMINIO = (
    ("proposals", "ck_proposals_estado", f"estado IN ({ESTADOS_PROPUESTA})"),
    ("proposals", "ck_proposals_tipo_cambio", "tipo_cambio IN ('Modificación', 'Adición', 'Eliminación')"),
    ("proposal_decisions", "ck_decisions_estado", f"estado IN ({ESTADOS_PROPUESTA})"),
    ("admin_users", "ck_admin_users_rol", "rol IN ('admin', 'comision')"),
    ("admin_users", "ck_admin_users_activo", "activo IN (0, 1)"),
    ("statute_restrictions", "ck_restrictions_active", "active IN (0, 1)"),
    (
        "notifications", "ck_notifications_estado",
        "estado IN ('pendiente', 'enviando', 'enviado', 'error', 'sin_destino', 'deshabilitado')",
    ),
)
# (tabla, nombre, columna, tabla referida, acción al borrar). Los usuarios del panel nunca se
# borran (se desactivan): las referencias a ellos impiden borrar uno con historial.
# proposals.cedula no referencia a associates a propósito: la base de asociados se reemplaza y las
# propuestas deben conservarse.
CLAVES_FORANEAS = (
    ("admin_password_tokens", "fk_tokens_usuario", "user_id", "admin_users", "CASCADE"),
    ("proposal_decisions", "fk_decisions_propuesta", "proposal_id", "proposals", "CASCADE"),
    ("proposal_decisions", "fk_decisions_usuario", "usuario_id", "admin_users", None),
    ("proposal_unions", "fk_unions_propuesta", "proposal_id", "proposals", "CASCADE"),
    ("proposal_unions", "fk_unions_destino", "destino_id", "proposals", "CASCADE"),
    ("admin_audit", "fk_audit_usuario", "usuario_id", "admin_users", None),
)
INDICES = (
    "CREATE INDEX IF NOT EXISTS idx_proposals_cedula_fecha ON proposals (cedula, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_proposals_estado ON proposals (estado)",
    "CREATE INDEX IF NOT EXISTS idx_proposals_articulo ON proposals (articulo)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_estado ON notifications (estado)",
    "CREATE INDEX IF NOT EXISTS idx_tokens_usuario ON admin_password_tokens (user_id)",
)


def _sql_clave_foranea(nombre, columna, referida, al_borrar):
    accion = f" ON DELETE {al_borrar}" if al_borrar else ""
    return f"CONSTRAINT {nombre} FOREIGN KEY ({columna}) REFERENCES {referida} (id){accion}"


def _restricciones_aplicables(ctx: Contexto) -> dict:
    """{tabla: [definiciones]} de las restricciones que los datos existentes ya cumplen. Las que no
    se cumplen se omiten con un aviso: un dato antiguo fuera de dominio no impide arrancar, y la
    restricción se puede agregar a mano después de corregirlo."""
    por_tabla: dict[str, list[str]] = {}
    for tabla, nombre, condicion in RESTRICCIONES_DOMINIO:
        malas = ctx.valor(f"SELECT COUNT(*) FROM {tabla} WHERE NOT ({condicion})")  # nosec B608
        if malas:
            log.warning("Migración: se omite %s (%s filas de %s no la cumplen)", nombre, malas, tabla)
            continue
        por_tabla.setdefault(tabla, []).append(f"CONSTRAINT {nombre} CHECK ({condicion})")
    for tabla, nombre, columna, referida, al_borrar in CLAVES_FORANEAS:
        huerfanas = ctx.valor(
            f"SELECT COUNT(*) FROM {tabla} WHERE {columna} IS NOT NULL "  # nosec B608
            f"AND {columna} NOT IN (SELECT id FROM {referida})"
        )
        if huerfanas:
            log.warning("Migración: se omite %s (%s filas de %s sin referencia)", nombre, huerfanas, tabla)
            continue
        por_tabla.setdefault(tabla, []).append(_sql_clave_foranea(nombre, columna, referida, al_borrar))
    return por_tabla


def _reconstruir_sqlite(ctx: Contexto, tabla: str, restricciones: list):
    """SQLite no agrega restricciones a una tabla existente: se crea una copia con ellas, se pasan
    los datos y se reemplaza (procedimiento de la documentación de SQLite, con las claves
    foráneas desactivadas). Se conservan índices y disparadores."""
    sql = ctx.valor("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (tabla,))
    nueva = f"{tabla}__nueva"
    encabezado = r"^\s*CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?[\"'`]?\w+[\"'`]?"
    sql = re.sub(encabezado, f"CREATE TABLE {nueva}", sql, flags=re.I)
    cierre = sql.rstrip().rfind(")")
    sql = sql[:cierre].rstrip() + ",\n    " + ",\n    ".join(restricciones) + "\n)"
    anexos = [
        f[0] for f in ctx.ejecutar(
            "SELECT sql FROM sqlite_master WHERE tbl_name = ? AND type IN ('index', 'trigger') AND sql IS NOT NULL",
            (tabla,),
        ).fetchall()
    ]
    ctx.ejecutar(sql)
    ctx.ejecutar(f"INSERT INTO {nueva} SELECT * FROM {tabla}")  # nosec B608
    ctx.ejecutar(f"DROP TABLE {tabla}")
    ctx.ejecutar(f"ALTER TABLE {nueva} RENAME TO {tabla}")
    for anexo in anexos:
        ctx.ejecutar(anexo)


def _m002_integridad(ctx: Contexto):
    # Enlaces de usuarios inexistentes: no sirven para nada y bloquearían la clave foránea.
    ctx.ejecutar("DELETE FROM admin_password_tokens WHERE user_id NOT IN (SELECT id FROM admin_users)")
    for tabla, restricciones in _restricciones_aplicables(ctx).items():
        if ctx.postgres:
            for restriccion in restricciones:
                ctx.ejecutar(f"ALTER TABLE {tabla} ADD {restriccion}")
        else:
            _reconstruir_sqlite(ctx, tabla, restricciones)
    for indice in INDICES:
        ctx.ejecutar(indice)


# -----------------------------------------------------------------------------
# 3. Fechas con zona horaria: las fechas se guardan como texto ISO 8601 con desplazamiento
#    (2026-12-24T10:30:00-05:00). Las anteriores, sin zona, se escribieron con la hora local del
#    servidor: se les agrega su desplazamiento actual. admin_audit no se toca (es de solo
#    inserción); quien la lea interpreta las fechas sin zona como hora local.
# -----------------------------------------------------------------------------
COLUMNAS_FECHA = (
    ("proposals", "created_at"), ("proposals", "consentimiento_at"), ("proposals", "estado_at"),
    ("associates", "created_at"),
    ("notifications", "created_at"), ("notifications", "sent_at"),
    ("admin_users", "created_at"), ("admin_users", "updated_at"), ("admin_users", "last_login_at"),
    ("admin_password_tokens", "created_at"), ("admin_password_tokens", "expires_at"),
    ("admin_password_tokens", "used_at"),
    ("proposal_decisions", "created_at"),
    ("member_sessions", "consent_at"),
)


def desplazamiento_local() -> str:
    """Desplazamiento de la hora local del servidor, p. ej. '-05:00'."""
    return datetime.now().astimezone().isoformat()[-6:]


def _m003_fechas_con_zona(ctx: Contexto):
    zona = desplazamiento_local()
    for tabla, columna in COLUMNAS_FECHA:
        ctx.ejecutar(
            f"UPDATE {tabla} SET {columna} = {columna} || ? "  # nosec B608
            f"WHERE length({columna}) = 19 AND substr({columna}, 11, 1) = 'T'",
            (zona,),
        )


# -----------------------------------------------------------------------------
# 4. Versiones del Estatuto: cada PDF cargado queda registrado con su huella SHA-256 y cada
#    propuesta indica la versión sobre la que se hizo. Solo una versión vigente a la vez.
#    La versión inicial (y la asignación de las propuestas anteriores) la registra la aplicación
#    al arrancar, porque necesita leer el PDF.
# -----------------------------------------------------------------------------
def _m004_versiones_estatuto(ctx: Contexto):
    ctx.ejecutar(
        f"""
        CREATE TABLE IF NOT EXISTS statute_versions (
            id {ctx.id_col},
            sha256 TEXT NOT NULL UNIQUE,
            nombre_archivo TEXT NOT NULL DEFAULT '',
            articulos INTEGER NOT NULL DEFAULT 0,
            zonas INTEGER NOT NULL DEFAULT 0,
            cargado_at TEXT NOT NULL,
            cargado_por {ctx.ref_col} CONSTRAINT fk_versions_usuario REFERENCES admin_users (id),
            origen TEXT NOT NULL CONSTRAINT ck_versions_origen CHECK (origen IN ('carga', 'migracion', 'servidor')),
            vigente INTEGER NOT NULL DEFAULT 0 CONSTRAINT ck_versions_vigente CHECK (vigente IN (0, 1))
        )
        """
    )
    ctx.ejecutar(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_statute_versions_vigente ON statute_versions (vigente) WHERE vigente = 1"
    )
    ctx.agregar_columna(
        "proposals",
        f"statute_version_id {ctx.ref_col} CONSTRAINT fk_proposals_version REFERENCES statute_versions (id)",
    )
    ctx.ejecutar("CREATE INDEX IF NOT EXISTS idx_proposals_version ON proposals (statute_version_id)")


# -----------------------------------------------------------------------------
# 5. Reintento de notificaciones: fecha del último intento, para espaciar los reintentos y
#    detectar envíos interrumpidos (estado 'enviando').
# -----------------------------------------------------------------------------
def _m005_reintento_notificaciones(ctx: Contexto):
    ctx.agregar_columna("notifications", "ultimo_intento_at TEXT")


MIGRACIONES = (
    (1, "esquema inicial (1.4.0)", _m001_esquema_inicial),
    (2, "claves foráneas, dominios e índices", _m002_integridad),
    (3, "fechas con zona horaria", _m003_fechas_con_zona),
    (4, "versiones del Estatuto", _m004_versiones_estatuto),
    (5, "reintento de notificaciones", _m005_reintento_notificaciones),
)


def version_actual(conn, postgres: bool) -> int:
    ctx = Contexto(conn, postgres)
    if "schema_migrations" not in ctx.tablas():
        return 0
    return int(ctx.valor("SELECT COALESCE(MAX(version), 0) FROM schema_migrations") or 0)


def aplicar(conectar, postgres: bool, hasta: int | None = None) -> list:
    """Aplica las migraciones pendientes (hasta la versión indicada, para las pruebas).
    Devuelve los números aplicados."""
    conn = conectar()
    aplicadas_ahora = []
    try:
        if postgres:
            ctx = Contexto(conn, postgres)
            ctx.ejecutar("SELECT pg_advisory_xact_lock(?)", (BLOQUEO_PG,))
        else:
            # Las claves foráneas se desactivan durante la reconstrucción de tablas (solo se
            # puede cambiar fuera de una transacción) y BEGIN IMMEDIATE toma el bloqueo de escritura.
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("BEGIN IMMEDIATE")
            ctx = Contexto(conn, postgres)
        ctx.ejecutar(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version INTEGER PRIMARY KEY, nombre TEXT NOT NULL, aplicada_at TEXT NOT NULL)"
        )
        hechas = {fila[0] if not isinstance(fila, dict) else fila["version"]
                  for fila in ctx.ejecutar("SELECT version FROM schema_migrations").fetchall()}
        for numero, nombre, migracion in MIGRACIONES:
            if numero in hechas or (hasta is not None and numero > hasta):
                continue
            migracion(ctx)
            ctx.ejecutar(
                "INSERT INTO schema_migrations (version, nombre, aplicada_at) VALUES (?, ?, ?)",
                (numero, nombre, datetime.now().astimezone().isoformat(timespec="seconds")),
            )
            aplicadas_ahora.append(numero)
        if not postgres:
            problemas = conn.execute("PRAGMA foreign_key_check").fetchall()
            if problemas:
                raise RuntimeError(f"La migración dejó {len(problemas)} referencias inválidas.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    for numero in aplicadas_ahora:
        log.info("Migración aplicada: %s", numero)
    return aplicadas_ahora
