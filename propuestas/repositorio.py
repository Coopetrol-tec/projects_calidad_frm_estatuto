"""Consultas de las propuestas: registro del asociado, listado, detalle, decisiones y exportación.

Usa la conexión de la petición en curso (bd.py). Los nombres de tablas y columnas son anteriores a
la convención de nombres en español y no se cambian (ver docs/ARQUITECTURA.md § 5).
"""

from __future__ import annotations

from typing import Any

import bd
from propuestas.panel import ESTADOS, Decision, numero_buscado
from propuestas.servicio import Propuesta

INSERTAR_PROPUESTA = (
    "INSERT INTO proposals (cedula, nombre, capitulo, articulo, paragrafo, numeral, literal, pagina, "
    "referencia_texto, tipo_cambio, propuesta, consentimiento_at, created_at, justificacion, "
    "modalidad_propuesta, grupo_propuesta, statute_version_id) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def contar(cedula: str) -> int:
    """Propuestas registradas por la cédula, en todas las fechas."""
    return int(bd.fetchone("SELECT COUNT(*) AS total FROM proposals WHERE cedula = ?", (cedula,))["total"])


def contar_desde(cedula: str, desde: str) -> int:
    """Propuestas registradas por la cédula desde la fecha u hora ISO indicada (cuota diaria)."""
    fila = bd.fetchone(
        "SELECT COUNT(*) AS total FROM proposals WHERE cedula = ? AND created_at >= ?", (cedula, desde)
    )
    return int(fila["total"])


def insertar(propuesta: Propuesta, *, cedula: str, nombre: str, consentimiento_at: str, created_at: str,
             version_id: int | None) -> int:
    """Guarda la propuesta y devuelve su número."""
    return bd.insertar(INSERTAR_PROPUESTA, (
        cedula, nombre, propuesta.capitulo, propuesta.articulo, propuesta.paragrafo, propuesta.numeral,
        propuesta.literal, propuesta.pagina, propuesta.referencia_texto, propuesta.tipo_cambio, propuesta.texto,
        consentimiento_at, created_at, propuesta.justificacion, propuesta.modalidad, propuesta.grupo,
        version_id,
    ))


def es_del_asociado(propuesta_id: int, cedula: str) -> bool:
    return bd.fetchone("SELECT id FROM proposals WHERE id = ? AND cedula = ?", (propuesta_id, cedula)) is not None


# --- Panel: listado --------------------------------------------------------------------------

def _filtro(busqueda: str, estado: str) -> tuple[str, list[str | int]]:
    """WHERE del listado. Solo contiene textos fijos con marcadores "?"; los valores van en params."""
    condiciones: list[str] = []
    params: list[str | int] = []
    if busqueda:
        termino = f"%{busqueda.lower()}%"
        texto = "LOWER(cedula) LIKE ? OR LOWER(nombre) LIKE ? OR LOWER(articulo) LIKE ? OR LOWER(propuesta) LIKE ?"
        params += [termino, termino, termino, termino]
        numero = numero_buscado(busqueda)
        if numero is not None:
            texto += " OR id = ?"
            params.append(numero)
        condiciones.append(f"({texto})")
    if estado:
        condiciones.append("estado = ?")
        params.append(estado)
    return (f"WHERE {' AND '.join(condiciones)}" if condiciones else ""), params


def contar_filtradas(busqueda: str, estado: str) -> int:
    where, params = _filtro(busqueda, estado)
    return int(bd.fetchone(f"SELECT COUNT(*) AS total FROM proposals {where}", tuple(params))["total"])  # nosec B608


def listar_filtradas(busqueda: str, estado: str, limite: int, desplazamiento: int) -> list[Any]:
    """Página del listado, de la más reciente a la más antigua."""
    where, params = _filtro(busqueda, estado)
    consulta = (
        "SELECT id, cedula, nombre, capitulo, articulo, paragrafo, tipo_cambio, estado, created_at "
        f"FROM proposals {where} ORDER BY id DESC LIMIT ? OFFSET ?"  # nosec B608
    )
    return bd.fetchall(consulta, (*params, limite, desplazamiento))


def conteo_por_estado() -> dict[str, int]:
    """Propuestas de cada estado, con cero en los que no tienen ninguna."""
    conteo = dict.fromkeys(ESTADOS, 0)
    for fila in bd.fetchall("SELECT estado, COUNT(*) AS total FROM proposals GROUP BY estado"):
        if fila["estado"] in conteo:
            conteo[fila["estado"]] = int(fila["total"])
    return conteo


# --- Panel: detalle y decisiones -------------------------------------------------------------

def obtener(propuesta_id: int) -> Any:
    """Fila completa de la propuesta, o None."""
    return bd.fetchone("SELECT * FROM proposals WHERE id = ?", (propuesta_id,))


def estado_de(propuesta_id: int) -> str | None:
    fila = bd.fetchone("SELECT estado FROM proposals WHERE id = ?", (propuesta_id,))
    return fila["estado"] if fila else None


def estados(ids: list[int]) -> dict[int, str]:
    """{número: estado} de las propuestas que existen entre las indicadas."""
    if not ids:
        return {}
    marcas = ", ".join("?" for _ in ids)
    # Solo se interpolan marcadores "?"; los valores van como parámetros.
    filas = bd.fetchall(f"SELECT id, estado FROM proposals WHERE id IN ({marcas})", tuple(ids))  # nosec B608
    return {int(fila["id"]): fila["estado"] for fila in filas}


def unifica_con(propuesta_id: int) -> list[Any]:
    """Propuestas con las que esta se unificó."""
    return bd.fetchall(
        "SELECT p.id, p.nombre, p.estado FROM proposal_unions u JOIN proposals p ON p.id = u.destino_id "
        "WHERE u.proposal_id = ? ORDER BY p.id",
        (propuesta_id,),
    )


def unificadas_en(propuesta_id: int) -> list[Any]:
    """Propuestas que se unificaron con esta."""
    return bd.fetchall(
        "SELECT p.id, p.nombre, p.estado FROM proposal_unions u JOIN proposals p ON p.id = u.proposal_id "
        "WHERE u.destino_id = ? ORDER BY p.id",
        (propuesta_id,),
    )


def historial(propuesta_id: int) -> list[Any]:
    """Decisiones de la propuesta, de la más reciente a la más antigua."""
    return bd.fetchall(
        "SELECT estado, observacion, unifica_con, usuario_nombre, created_at "
        "FROM proposal_decisions WHERE proposal_id = ? ORDER BY id DESC",
        (propuesta_id,),
    )


def relacionadas(articulo: str, excluir_id: int, limite: int = 50) -> list[Any]:
    """Otras propuestas sobre el mismo artículo."""
    return bd.fetchall(
        "SELECT id, nombre, paragrafo, numeral, literal, tipo_cambio, estado FROM proposals "
        "WHERE articulo = ? AND id <> ? ORDER BY id LIMIT ?",
        (articulo, excluir_id, limite),
    )


def version_del_estatuto(version_id: int) -> Any:
    """Versión del Estatuto sobre la que se hizo la propuesta, o None."""
    return bd.fetchone("SELECT id, cargado_at, origen FROM statute_versions WHERE id = ?", (version_id,))


def registrar_decision(propuesta_id: int, decision: Decision, *, usuario_id: int, usuario_nombre: str,
                       momento: str) -> None:
    """Estado, uniones e historial en una sola transacción: si algo falla, no cambia nada."""
    conn = bd.conexion()
    try:
        bd.ejecutar_en(
            conn,
            "UPDATE proposals SET estado = ?, estado_observacion = ?, estado_usuario = ?, estado_at = ? WHERE id = ?",
            (decision.estado, decision.observacion, usuario_nombre, momento, propuesta_id),
        )
        bd.ejecutar_en(conn, "DELETE FROM proposal_unions WHERE proposal_id = ?", (propuesta_id,))
        for destino in decision.destinos:
            bd.ejecutar_en(
                conn, "INSERT INTO proposal_unions (proposal_id, destino_id) VALUES (?, ?)", (propuesta_id, destino)
            )
        bd.ejecutar_en(
            conn,
            "INSERT INTO proposal_decisions "
            "(proposal_id, estado, observacion, unifica_con, usuario_id, usuario_nombre, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (propuesta_id, decision.estado, decision.observacion, decision.unifica_con, usuario_id,
             usuario_nombre, momento),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# --- Panel: exportación ----------------------------------------------------------------------

def todas() -> list[Any]:
    return bd.fetchall("SELECT * FROM proposals ORDER BY id DESC")


def todas_las_uniones() -> list[Any]:
    return bd.fetchall("SELECT proposal_id, destino_id FROM proposal_unions ORDER BY proposal_id, destino_id")


def todo_el_historial() -> list[Any]:
    return bd.fetchall(
        "SELECT proposal_id, estado, observacion, unifica_con, usuario_nombre, created_at "
        "FROM proposal_decisions ORDER BY proposal_id DESC, id"
    )
