"""Acceso a la base de datos: SQLite en desarrollo y pruebas, PostgreSQL en QA y producción.

Las consultas se escriben con "?" como marcador; con PostgreSQL se convierten a "%s". Las filas se
leen por nombre de columna en ambos motores (sqlite3.Row y dict_row de psycopg).

app.py llama a configurar() al arrancar, después de leer el .env, y registra cerrar_conexion() al
terminar cada petición. Este módulo no importa app.py: así lo pueden usar los repositorios de cada
dominio (por ejemplo, propuestas/repositorio.py) sin importaciones circulares.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flask import g


@dataclass(frozen=True)
class Configuracion:
    usa_postgres: bool
    database_url: str
    sqlite_path: Path


_config = Configuracion(usa_postgres=False, database_url="", sqlite_path=Path("instance") / "app.db")


def configurar(*, usa_postgres: bool, database_url: str, sqlite_path: Path) -> None:
    global _config
    _config = Configuracion(usa_postgres=usa_postgres, database_url=database_url, sqlite_path=Path(sqlite_path))


def usa_postgres() -> bool:
    return _config.usa_postgres


def conectar() -> Any:
    """Conexión nueva. Fuera de una petición (arranque, migraciones, comandos), quien la abre la cierra."""
    if _config.usa_postgres:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                'DATABASE_URL apunta a PostgreSQL, pero falta psycopg. Instale: pip install "psycopg[binary]"'
            ) from exc
        return psycopg.connect(_config.database_url, row_factory=dict_row)

    conn = sqlite3.connect(_config.sqlite_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def conexion() -> Any:
    """Conexión de la petición en curso: se abre la primera vez que se pide y se cierra al terminar."""
    if "db" not in g:
        g.db = conectar()
    return g.db


def cerrar_conexion(exception: BaseException | None = None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def adaptar_sql(sql: str) -> str:
    return sql.replace("?", "%s") if _config.usa_postgres else sql


def ejecutar_en(conn: Any, sql: str, params: Any = ()) -> Any:
    """Ejecuta en la conexión indicada, sin confirmar. Devuelve el cursor."""
    cur = conn.cursor()
    cur.execute(adaptar_sql(sql), params)
    return cur


def fetchone(sql: str, params: Any = ()) -> Any:
    return ejecutar_en(conexion(), sql, params).fetchone()


def fetchall(sql: str, params: Any = ()) -> list[Any]:
    return ejecutar_en(conexion(), sql, params).fetchall()


def execute(sql: str, params: Any = (), commit: bool = True) -> Any:
    conn = conexion()
    cur = ejecutar_en(conn, sql, params)
    if commit:
        conn.commit()
    return cur


def insertar_en(conn: Any, sql: str, params: Any = ()) -> int:
    """INSERT que devuelve el id generado (PostgreSQL: RETURNING id; SQLite: lastrowid). No confirma."""
    if _config.usa_postgres:
        return int(ejecutar_en(conn, sql + " RETURNING id", params).fetchone()["id"])
    return int(ejecutar_en(conn, sql, params).lastrowid)


def insertar(sql: str, params: Any = ()) -> int:
    """INSERT en la conexión de la petición, confirmado. Devuelve el id generado."""
    conn = conexion()
    nuevo_id = insertar_en(conn, sql, params)
    conn.commit()
    return nuevo_id
