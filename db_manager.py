"""
Módulo de base de datos — guarda resultados de Gemini en PostgreSQL.
Se conecta automáticamente usando las credenciales del .env

Uso:
    from db_manager import guardar_resultado, obtener_alertas_abiertas
"""

import os
import json
import logging
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

DB_HOST     = os.getenv("DB_HOST", "34.41.0.211")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")

log = logging.getLogger(__name__)


# ── Conexión ───────────────────────────────────────────────────────────────────

def conectar():
    instancia = os.getenv("INSTANCE_CONNECTION_NAME")
    if instancia:
        return psycopg2.connect(
            host=f"/cloudsql/{instancia}",
            dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
        )
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD
    )


# ── Escritura ──────────────────────────────────────────────────────────────────

def guardar_resultado(resultado, correo_origen="", asunto_correo="") -> int:
    """
    Guarda el resultado de Gemini en la base de datos.
    Crea o actualiza la OC, guarda el informe, defectos y alertas.
    Retorna el ID del informe creado.

    Compatible con el nuevo ResultadoExtraccion:
    - numero_oc es list[str]
    - defectos es list[Defecto] (dataclass con tipo, criticidad, fechas)
    - alertas es dataclass Alertas con flags booleanos
    """
    conn = None
    try:
        conn = conectar()
        conn.autocommit = False
        cur = conn.cursor()

        # numero_oc es ahora list[str] — usar primero; guardar todos como string
        numeros_oc  = resultado.numero_oc or []
        numero_oc   = numeros_oc[0] if numeros_oc else "SIN-OC"
        oc_adicionales = numeros_oc[1:] if len(numeros_oc) > 1 else []

        # ── 1. Crear/actualizar OC ──
        cur.execute("""
            INSERT INTO ordenes_compra (
                numero_oc, numeros_oc_adicionales, proveedor,
                proyecto, cliente_directo, cliente_final
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (numero_oc) DO UPDATE
            SET proveedor              = EXCLUDED.proveedor,
                numeros_oc_adicionales = EXCLUDED.numeros_oc_adicionales,
                proyecto               = COALESCE(EXCLUDED.proyecto, ordenes_compra.proyecto),
                cliente_directo        = COALESCE(EXCLUDED.cliente_directo, ordenes_compra.cliente_directo),
                cliente_final          = COALESCE(EXCLUDED.cliente_final, ordenes_compra.cliente_final),
                fecha_actualizacion    = NOW()
            RETURNING id
        """, (
            numero_oc,
            json.dumps(oc_adicionales),
            resultado.proveedor or "Sin proveedor",
            resultado.proyecto,
            resultado.cliente_directo,
            resultado.cliente_final,
        ))

        # ── 2. Guardar informe de inspección ──
        cur.execute("""
            INSERT INTO informes_inspeccion (
                numero_oc, numeros_oc_json,
                codigo_documento, numero_informe, formato_informe,
                estado, estado_oc,
                fecha_inspeccion, fecha_proxima_visita, numero_visita,
                inspector_nombre, inspector_empresa, proveedor,
                resumen_conclusion, recomendaciones,
                avance_programado_pct, avance_real_pct,
                packing_list_conforme, guias_despacho,
                seguridad_conforme, tiene_fotos,
                confianza_gemini, ruta_pdf, nombre_pdf,
                correo_origen, asunto_correo,
                alerta_ncr, alerta_retraso_gantt, alerta_punch_list,
                alerta_equipos_no_aceptados, alerta_oc_detenida,
                alerta_embalaje, alerta_reinspeccion
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s,
                %s, %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s,
                %s, %s,
                %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s
            )
            RETURNING id
        """, (
            numero_oc,
            json.dumps(numeros_oc),
            resultado.codigo_documento,
            resultado.numero_informe,
            resultado.formato.value if resultado.formato else None,
            resultado.estado.value,
            resultado.estado_oc,
            resultado.fecha_inspeccion if isinstance(resultado.fecha_inspeccion, (type(None),)) or (isinstance(resultado.fecha_inspeccion, str) and len(resultado.fecha_inspeccion) <= 10 and resultado.fecha_inspeccion[:4].isdigit()) else None,
            resultado.fecha_proxima_visita if isinstance(resultado.fecha_proxima_visita, (type(None),)) or (isinstance(resultado.fecha_proxima_visita, str) and len(resultado.fecha_proxima_visita) <= 10 and str(resultado.fecha_proxima_visita)[:4].isdigit()) else None,
            resultado.numero_visita,
            resultado.inspector_nombre,
            resultado.inspector_empresa,
            resultado.proveedor,
            resultado.resumen_conclusion,
            resultado.recomendaciones,
            resultado.avance_programado_pct,
            resultado.avance_real_pct,
            resultado.packing_list_conforme,
            json.dumps(resultado.guias_despacho or []),
            resultado.seguridad_conforme,
            resultado.tiene_fotos,
            resultado.confianza,
            resultado.ruta_pdf,
            os.path.basename(resultado.ruta_pdf),
            correo_origen,
            asunto_correo,
            resultado.alertas.tiene_ncr,
            resultado.alertas.tiene_retraso_gantt,
            resultado.alertas.tiene_punch_list,
            resultado.alertas.equipos_no_aceptados,
            resultado.alertas.oc_detenida,
            resultado.alertas.problema_embalaje_despacho,
            resultado.alertas.requiere_reinspeccion,
        ))

        informe_id = cur.fetchone()[0]

        # ── 3. Guardar equipos ──
        for eq in (resultado.equipos or []):
            cur.execute("""
                INSERT INTO equipos_inspeccionados (
                    informe_id, descripcion, tag, numero_serie,
                    cantidad_ordenada, cantidad_presentada, cantidad_aceptada,
                    avance_real_pct, avance_gantt_pct, estado_fat, comentario
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                informe_id,
                eq.descripcion, eq.tag, eq.numero_serie,
                eq.cantidad_ordenada, eq.cantidad_presentada, eq.cantidad_aceptada,
                eq.avance_real_pct, eq.avance_gantt_pct, eq.estado_fat, eq.comentario,
            ))

        # ── 4. Guardar defectos tipados ──
        for d in (resultado.defectos or []):
            cur.execute("""
                INSERT INTO defectos (
                    informe_id, tipo, numero_ncr, descripcion,
                    criticidad, fecha_emision, fecha_cierre, estado
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                informe_id,
                d.tipo,
                d.numero_ncr,
                d.descripcion,
                d.criticidad or "NO_CRITICA",
                d.fecha_emision,
                d.fecha_cierre,
                d.estado,
            ))

        # ── 5. Crear alertas en tabla alertas ──
        alertas = resultado.alertas
        _alertas_a_insertar = []

        if resultado.estado.value == "rechazado":
            _alertas_a_insertar.append(("RECHAZO", "alta",
                f"OC {numero_oc} rechazada — {resultado.resumen_conclusion or ''}"))

        if resultado.estado.value == "revision_manual":
            _alertas_a_insertar.append(("REVISION_MANUAL", "media",
                f"OC {numero_oc} requiere revisión manual"))

        if resultado.estado.value == "en_espera":
            _alertas_a_insertar.append(("EN_ESPERA", "media",
                f"OC {numero_oc} en espera de definición"))

        if alertas.tiene_ncr:
            _alertas_a_insertar.append(("NCR_ABIERTA", "alta",
                f"OC {numero_oc} tiene NCR(s) abierta(s)"))

        if alertas.oc_detenida:
            _alertas_a_insertar.append(("OC_DETENIDA", "alta",
                f"OC {numero_oc} detenida en fábrica"))

        if alertas.tiene_retraso_gantt:
            _alertas_a_insertar.append(("RETRASO_GANTT", "media",
                f"OC {numero_oc} presenta retraso vs carta Gantt"))

        if alertas.problema_embalaje_despacho:
            _alertas_a_insertar.append(("EMBALAJE", "media",
                f"OC {numero_oc} con problema de embalaje/despacho"))

        for tipo_alerta, prioridad, mensaje in _alertas_a_insertar:
            cur.execute("""
                INSERT INTO alertas (informe_id, numero_oc, tipo, prioridad, mensaje)
                VALUES (%s, %s, %s, %s, %s)
            """, (informe_id, numero_oc, tipo_alerta, prioridad, mensaje))

        # ── 6. Log del correo ──
        if correo_origen or asunto_correo:
            cur.execute("""
                INSERT INTO log_correos (
                    remitente, asunto, fecha_correo,
                    cantidad_pdfs, estado
                ) VALUES (%s, %s, NOW(), %s, %s)
            """, (correo_origen, asunto_correo, 1, "procesado"))

        conn.commit()
        log.info("  DB: Informe guardado — ID: %d | OC: %s | Estado: %s | Alertas: %d",
                 informe_id, numero_oc, resultado.estado.value, len(_alertas_a_insertar))
        return informe_id

    except Exception as e:
        if conn:
            conn.rollback()
        log.error("  DB Error al guardar resultado: %s", e)
        raise

    finally:
        if conn:
            conn.close()


# ── Lectura ────────────────────────────────────────────────────────────────────

def obtener_alertas_abiertas(proyecto_id: int = None) -> list:
    """Retorna alertas abiertas. Si proyecto_id, filtra por proyecto."""
    try:
        conn = conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if proyecto_id:
            cur.execute("""
                SELECT a.*, i.inspector_nombre, i.proveedor, i.fecha_inspeccion
                FROM alertas a
                JOIN informes_inspeccion i ON i.id = a.informe_id
                WHERE a.estado = 'abierta' AND a.proyecto_id = %s
                ORDER BY CASE a.prioridad WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END,
                         a.fecha_creacion DESC
                LIMIT 100
            """, (proyecto_id,))
        else:
            cur.execute("""
                SELECT a.*, i.inspector_nombre, i.proveedor, i.fecha_inspeccion
                FROM alertas a
                JOIN informes_inspeccion i ON i.id = a.informe_id
                WHERE a.estado = 'abierta'
                ORDER BY CASE a.prioridad WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END,
                         a.fecha_creacion DESC
                LIMIT 100
            """)
        alertas = cur.fetchall()
        conn.close()
        return [dict(a) for a in alertas]
    except Exception as e:
        log.error("DB Error al obtener alertas: %s", e)
        return []


def obtener_resumen(proyecto_id: int = None) -> dict:
    """Retorna resumen de inspecciones. Si proyecto_id, filtra por proyecto."""
    try:
        conn = conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        w = "WHERE proyecto_id = %s" if proyecto_id else ""
        p = (proyecto_id,) if proyecto_id else ()

        cur.execute(f"""
            SELECT
                COUNT(*) FILTER (WHERE estado = 'aprobado')        AS aprobados,
                COUNT(*) FILTER (WHERE estado = 'rechazado')       AS rechazados,
                COUNT(*) FILTER (WHERE estado = 'en_espera')       AS en_espera,
                COUNT(*) FILTER (WHERE estado = 'revision_manual') AS revision,
                COUNT(*)                                            AS total
            FROM informes_inspeccion {w}
        """, p)
        resumen = dict(cur.fetchone())

        wa = "WHERE a.estado = 'abierta' AND a.proyecto_id = %s" if proyecto_id else "WHERE a.estado = 'abierta'"
        cur.execute(f"SELECT COUNT(*) AS alertas_abiertas FROM alertas a {wa}", p)
        resumen["alertas_abiertas"] = cur.fetchone()["alertas_abiertas"]

        wn = "WHERE alerta_ncr = TRUE AND proyecto_id = %s" if proyecto_id else "WHERE alerta_ncr = TRUE"
        cur.execute(f"SELECT COUNT(*) AS con_ncr FROM informes_inspeccion {wn}", p)
        resumen["informes_con_ncr"] = cur.fetchone()["con_ncr"]

        conn.close()
        return resumen
    except Exception as e:
        log.error("DB Error al obtener resumen: %s", e)
        return {}


def obtener_informes_recientes(limite: int = 20, proyecto_id: int = None) -> list:
    """Retorna últimos informes. Si proyecto_id, filtra por proyecto."""
    try:
        conn = conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        w = "WHERE i.proyecto_id = %s" if proyecto_id else ""
        p = (proyecto_id, limite) if proyecto_id else (limite,)
        cur.execute(f"""
            SELECT
                i.id, i.numero_oc, i.codigo_documento, i.numero_informe,
                i.formato_informe, i.estado, i.fecha_inspeccion,
                i.inspector_nombre, i.proveedor, i.resumen_conclusion,
                i.confianza_gemini, i.alerta_ncr, i.alerta_retraso_gantt,
                i.alerta_punch_list, i.alerta_oc_detenida,
                i.fecha_procesado, i.pdf_gcs_path, i.pdf_nombre_original,
                i.proyecto_id, i.subido_por,
                i.score_gemini, i.ncr_numero, i.ncr_generada,
                COALESCE(i.ncr_estado, 'abierta') AS ncr_estado,
                p.codigo AS proyecto_codigo,
                u.nombre AS subido_por_nombre
            FROM informes_inspeccion i
            LEFT JOIN proyectos p ON p.id = i.proyecto_id
            LEFT JOIN usuarios u ON u.id = i.subido_por
            {w}
            ORDER BY i.fecha_procesado DESC
            LIMIT %s
        """, p)
        rows = cur.fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        log.error("DB Error al obtener informes recientes: %s", e)
        return []


def reparar_subido_por() -> int:
    """
    Rellena subido_por (INTEGER) para filas donde está NULL,
    extrayendo el ID desde correo_origen='web:123' o desde usuarios por email.
    Retorna número de filas reparadas.
    """
    try:
        conn = conectar()
        cur = conn.cursor()
        # Caso 1: correo_origen tiene formato 'web:123'
        cur.execute("""
            UPDATE informes_inspeccion
            SET subido_por = SUBSTRING(correo_origen FROM 5)::integer
            WHERE subido_por IS NULL
              AND correo_origen LIKE 'web:%'
              AND SUBSTRING(correo_origen FROM 5) ~ '^[0-9]+$'
        """)
        n1 = cur.rowcount
        # Caso 2: correo_origen es un email, buscar usuario
        cur.execute("""
            UPDATE informes_inspeccion i
            SET subido_por = u.id
            FROM usuarios u
            WHERE i.subido_por IS NULL
              AND i.correo_origen IS NOT NULL
              AND i.correo_origen NOT LIKE 'web:%'
              AND LOWER(u.correo) = LOWER(i.correo_origen)
        """)
        n2 = cur.rowcount
        conn.commit()
        conn.close()
        total = n1 + n2
        if total > 0:
            log.info("reparar_subido_por: %d filas reparadas (%d web: + %d email)", total, n1, n2)
        return total
    except Exception as e:
        log.warning("reparar_subido_por error: %s", e)
        return 0


def obtener_itp_por_oc(numero_oc: str) -> dict:
    """Retorna la configuración ITP para una OC, o {} si no existe."""
    try:
        conn = conectar()
        cur  = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT * FROM itp_configuraciones WHERE numero_oc = %s;",
            (numero_oc,)
        )
        row = cur.fetchone()
        conn.close()
        return dict(row) if row else {}
    except Exception as e:
        log.warning("ITP no disponible para OC %s: %s", numero_oc, e)
        return {}


def marcar_alerta_cerrada(alerta_id: int) -> bool:
    """Cierra una alerta del punch list."""
    try:
        conn = conectar()
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute("""
            UPDATE alertas
            SET estado = 'cerrada', fecha_cierre = NOW()
            WHERE id = %s
        """, (alerta_id,))
        conn.close()
        log.info("Alerta %d cerrada.", alerta_id)
        return True
    except Exception as e:
        log.error("DB Error al cerrar alerta: %s", e)
        return False


# ── CLI de diagnóstico ─────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    resumen = obtener_resumen()
    print("\n── Resumen SQA AI-Driven ──────────────────")
    print(f"  ✅ Aprobados:        {resumen.get('aprobados', 0)}")
    print(f"  🚨 Rechazados:       {resumen.get('rechazados', 0)}")
    print(f"  ⏳ En Espera:        {resumen.get('en_espera', 0)}")
    print(f"  🔍 Revisión Manual:  {resumen.get('revision', 0)}")
    print(f"  📦 Total:            {resumen.get('total', 0)}")
    print(f"  🔔 Alertas abiertas: {resumen.get('alertas_abiertas', 0)}")
    print(f"  🔴 Con NCR:          {resumen.get('informes_con_ncr', 0)}")
    print(f"  📅 Con retraso:      {resumen.get('informes_con_retraso', 0)}")
    print("───────────────────────────────────────────")
