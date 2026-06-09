"""
Migración de base de datos — SQA AI-Driven v2
Agrega columnas nuevas a tablas existentes sin perder datos.

Ejecutar UNA SOLA VEZ en Cloud SQL:
    python migrar_db.py

Es idempotente: usa ADD COLUMN IF NOT EXISTS, seguro de re-ejecutar.
"""

import os
import logging
import psycopg2
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

DB_HOST     = os.getenv("DB_HOST", "34.41.0.211")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")


MIGRACIONES = [

    # ── ordenes_compra ───────────────────────────────────────────────────────
    """
    ALTER TABLE ordenes_compra
        ADD COLUMN IF NOT EXISTS numeros_oc_adicionales JSONB DEFAULT '[]',
        ADD COLUMN IF NOT EXISTS proyecto               TEXT,
        ADD COLUMN IF NOT EXISTS cliente_directo        TEXT,
        ADD COLUMN IF NOT EXISTS cliente_final          TEXT;
    """,

    # ── informes_inspeccion — columnas nuevas ────────────────────────────────
    """
    ALTER TABLE informes_inspeccion
        ADD COLUMN IF NOT EXISTS numeros_oc_json         JSONB  DEFAULT '[]',
        ADD COLUMN IF NOT EXISTS codigo_documento         TEXT,
        ADD COLUMN IF NOT EXISTS numero_informe           TEXT,
        ADD COLUMN IF NOT EXISTS formato_informe          TEXT,
        ADD COLUMN IF NOT EXISTS estado_oc                TEXT,
        ADD COLUMN IF NOT EXISTS fecha_proxima_visita     DATE,
        ADD COLUMN IF NOT EXISTS numero_visita            INTEGER,
        ADD COLUMN IF NOT EXISTS inspector_nombre         TEXT,
        ADD COLUMN IF NOT EXISTS inspector_empresa        TEXT,
        ADD COLUMN IF NOT EXISTS resumen_conclusion       TEXT,
        ADD COLUMN IF NOT EXISTS recomendaciones          TEXT,
        ADD COLUMN IF NOT EXISTS avance_programado_pct    NUMERIC(5,2),
        ADD COLUMN IF NOT EXISTS avance_real_pct          NUMERIC(5,2),
        ADD COLUMN IF NOT EXISTS packing_list_conforme    BOOLEAN,
        ADD COLUMN IF NOT EXISTS guias_despacho           JSONB DEFAULT '[]',
        ADD COLUMN IF NOT EXISTS seguridad_conforme       BOOLEAN,
        ADD COLUMN IF NOT EXISTS alerta_ncr               BOOLEAN DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS alerta_retraso_gantt     BOOLEAN DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS alerta_punch_list        BOOLEAN DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS alerta_equipos_no_aceptados BOOLEAN DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS alerta_oc_detenida       BOOLEAN DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS alerta_embalaje          BOOLEAN DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS alerta_reinspeccion      BOOLEAN DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS fecha_procesado          TIMESTAMPTZ DEFAULT NOW();
    """,

    # ── informes_inspeccion — renombrar descripcion → resumen_conclusion ─────
    # Solo si descripcion existe y resumen_conclusion no tiene datos aún
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'informes_inspeccion' AND column_name = 'descripcion'
        ) THEN
            UPDATE informes_inspeccion
            SET resumen_conclusion = descripcion
            WHERE resumen_conclusion IS NULL AND descripcion IS NOT NULL;
        END IF;
    END $$;
    """,

    # ── informes_inspeccion — soporte en_espera en columna estado ────────────
    """
    DO $$
    BEGIN
        -- Cambiar constraint si es un ENUM o CHECK
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'informes_inspeccion'
              AND column_name = 'estado'
              AND data_type = 'USER-DEFINED'
        ) THEN
            RAISE NOTICE 'estado es ENUM, agregando en_espera si no existe';
            BEGIN
                ALTER TYPE estado_inspeccion ADD VALUE IF NOT EXISTS 'en_espera';
            EXCEPTION WHEN others THEN
                RAISE NOTICE 'No se pudo modificar enum: %', SQLERRM;
            END;
        END IF;
    END $$;
    """,

    # ── equipos_inspeccionados — tabla nueva ─────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS equipos_inspeccionados (
        id                  SERIAL PRIMARY KEY,
        informe_id          INTEGER NOT NULL REFERENCES informes_inspeccion(id) ON DELETE CASCADE,
        descripcion         TEXT,
        tag                 TEXT,
        numero_serie        TEXT,
        cantidad_ordenada   INTEGER,
        cantidad_presentada INTEGER,
        cantidad_aceptada   INTEGER,
        avance_real_pct     NUMERIC(5,2),
        avance_gantt_pct    NUMERIC(5,2),
        estado_fat          TEXT,
        comentario          TEXT,
        fecha_creado        TIMESTAMPTZ DEFAULT NOW()
    );
    """,

    # ── defectos — agregar columnas tipadas ──────────────────────────────────
    """
    ALTER TABLE defectos
        ADD COLUMN IF NOT EXISTS tipo          TEXT DEFAULT 'OBSERVACION',
        ADD COLUMN IF NOT EXISTS numero_ncr    TEXT,
        ADD COLUMN IF NOT EXISTS fecha_emision DATE,
        ADD COLUMN IF NOT EXISTS fecha_cierre  DATE,
        ADD COLUMN IF NOT EXISTS estado        TEXT DEFAULT 'ABIERTO';
    """,

    # ── alertas — agregar columna prioridad ──────────────────────────────────
    """
    ALTER TABLE alertas
        ADD COLUMN IF NOT EXISTS prioridad     TEXT DEFAULT 'media',
        ADD COLUMN IF NOT EXISTS fecha_creacion TIMESTAMPTZ DEFAULT NOW();
    """,

    # ── Índices para el dashboard ────────────────────────────────────────────
    """
    CREATE INDEX IF NOT EXISTS idx_informes_estado
        ON informes_inspeccion(estado);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_informes_fecha
        ON informes_inspeccion(fecha_procesado DESC);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_informes_alerta_ncr
        ON informes_inspeccion(alerta_ncr) WHERE alerta_ncr = TRUE;
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_alertas_estado
        ON alertas(estado) WHERE estado = 'abierta';
    """,

    # ── Vista punch_list_activo actualizada ──────────────────────────────────
    """
    CREATE OR REPLACE VIEW punch_list_activo AS
    SELECT
        a.id,
        a.numero_oc,
        a.tipo,
        a.prioridad,
        a.mensaje,
        a.fecha_creacion,
        i.codigo_documento,
        i.formato_informe,
        i.inspector_nombre,
        i.proveedor,
        i.fecha_inspeccion,
        i.confianza_gemini
    FROM alertas a
    JOIN informes_inspeccion i ON i.id = a.informe_id
    WHERE a.estado = 'abierta'
    ORDER BY
        CASE a.prioridad WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END,
        a.fecha_creacion DESC;
    """,
]


def ejecutar_migraciones():
    conn = None
    try:
        conn = psycopg2.connect(
            host=DB_HOST, port=DB_PORT,
            dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
        )
        conn.autocommit = False
        cur = conn.cursor()

        log.info("Conectado a %s@%s/%s", DB_USER, DB_HOST, DB_NAME)
        log.info("Ejecutando %d migraciones...", len(MIGRACIONES))

        for i, sql in enumerate(MIGRACIONES, 1):
            try:
                cur.execute(sql)
                conn.commit()
                log.info("  [%d/%d] OK", i, len(MIGRACIONES))
            except Exception as e:
                conn.rollback()
                log.error("  [%d/%d] ERROR: %s", i, len(MIGRACIONES), e)
                log.error("  SQL: %s", sql[:200])
                raise

        log.info("✅ Migración completada sin errores.")

    except Exception as e:
        log.error("❌ Migración fallida: %s", e)
        raise
    finally:
        if conn:
            conn.close()


if __name__ == "__main__":
    ejecutar_migraciones()
