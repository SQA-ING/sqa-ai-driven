"""
Módulo de auditoría — SQA AI-Driven
Registra automáticamente todas las acciones sensibles del sistema.

Uso:
    from auditoria import registrar

    registrar(
        accion     = "LOGIN",
        entidad    = "usuarios",
        entidad_id = usuario_id,
        detalle    = {"correo": correo},
        request    = request        # objeto Flask request (para IP)
    )

Acciones estándar:
    LOGIN, LOGOUT, REGISTRO
    INFORME_SUBIDO, INFORME_APROBADO, INFORME_RECHAZADO
    ALERTA_CERRADA
    USUARIO_CREADO, ROL_ACTUALIZADO
    PROYECTO_CREADO, PROYECTO_VINCULADO
"""

import logging
import psycopg2
import os
import json
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)

DB_HOST     = os.getenv("DB_HOST")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")


def _conectar():
    instancia = os.getenv("INSTANCE_CONNECTION_NAME")
    if instancia:
        return psycopg2.connect(
            host=f"/cloudsql/{instancia}",
            dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
        )
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT,
        dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
    )


def registrar(
    accion:      str,
    entidad:     str  = None,
    entidad_id:  int  = None,
    detalle:     dict = None,
    usuario_id:  int  = None,
    usuario_correo: str = None,
    request      = None,        # Flask request object
):
    """
    Guarda un evento en audit_log.
    Nunca lanza excepciones — si falla, solo loguea un warning.
    """
    ip = None
    if request is not None:
        # Soporta proxies reversos (nginx, Cloud Run)
        ip = (
            request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or request.remote_addr
        )

    try:
        conn = _conectar()
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO audit_log
                (usuario_id, usuario_correo, accion, entidad, entidad_id, detalle, ip)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (
            usuario_id,
            usuario_correo,
            accion,
            entidad,
            entidad_id,
            json.dumps(detalle or {}),
            ip,
        ))
        cur.close()
        conn.close()
        log.debug("AUDIT [%s] usuario=%s entidad=%s id=%s",
                  accion, usuario_id, entidad, entidad_id)
    except Exception as e:
        log.warning("Auditoría no disponible: %s", e)


def obtener_log(limite: int = 100, usuario_id: int = None, accion: str = None) -> list:
    """Retorna entradas del log para el panel de auditoría."""
    try:
        conn = _conectar()
        from psycopg2.extras import RealDictCursor
        cur = conn.cursor(cursor_factory=RealDictCursor)

        filtros = []
        params  = []
        if usuario_id:
            filtros.append("usuario_id = %s")
            params.append(usuario_id)
        if accion:
            filtros.append("accion = %s")
            params.append(accion)

        where = ("WHERE " + " AND ".join(filtros)) if filtros else ""
        params.append(limite)

        cur.execute(f"""
            SELECT id, usuario_id, usuario_correo, accion,
                   entidad, entidad_id, detalle, ip,
                   timestamp AT TIME ZONE 'America/Santiago' AS timestamp_local
            FROM audit_log
            {where}
            ORDER BY timestamp DESC
            LIMIT %s
        """, params)

        rows = cur.fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        log.error("Error obteniendo audit log: %s", e)
        return []
