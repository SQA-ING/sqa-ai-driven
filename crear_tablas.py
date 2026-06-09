"""
Crea todas las tablas del sistema SQA AI-Driven en PostgreSQL.
Ejecutar una sola vez para inicializar la base de datos.

Uso:
    python crear_tablas.py
"""

import os
import psycopg2
from dotenv import load_dotenv

load_dotenv()

DB_HOST     = os.getenv("DB_HOST")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "postgres")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")

SQL = """
-- ── Tabla de Órdenes de Compra ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS ordenes_compra (
    id              SERIAL PRIMARY KEY,
    numero_oc       VARCHAR(50) UNIQUE NOT NULL,
    proveedor       VARCHAR(200),
    proyecto        VARCHAR(200),
    descripcion     TEXT,
    fecha_creacion  TIMESTAMP DEFAULT NOW(),
    fecha_actualizacion TIMESTAMP DEFAULT NOW()
);

-- ── Tabla de Informes de Inspección ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS informes_inspeccion (
    id                  SERIAL PRIMARY KEY,
    numero_oc           VARCHAR(50) REFERENCES ordenes_compra(numero_oc),
    estado              VARCHAR(20) NOT NULL CHECK (estado IN ('aprobado', 'rechazado', 'revision_manual')),
    fecha_inspeccion    DATE,
    fecha_recepcion     TIMESTAMP DEFAULT NOW(),
    proveedor           VARCHAR(200),
    descripcion         TEXT,
    confianza_gemini    FLOAT,
    tiene_fotos         BOOLEAN DEFAULT FALSE,
    descripcion_fotos   TEXT,
    ruta_pdf            TEXT,
    nombre_pdf          VARCHAR(200),
    correo_origen       VARCHAR(200),
    asunto_correo       VARCHAR(500),
    procesado           BOOLEAN DEFAULT TRUE
);

-- ── Tabla de Defectos ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS defectos (
    id                  SERIAL PRIMARY KEY,
    informe_id          INTEGER REFERENCES informes_inspeccion(id),
    descripcion         TEXT NOT NULL,
    criticidad          VARCHAR(20) DEFAULT 'media' CHECK (criticidad IN ('baja', 'media', 'alta', 'critica')),
    fecha_registro      TIMESTAMP DEFAULT NOW()
);

-- ── Tabla de Alertas (Punch List) ────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS alertas (
    id                  SERIAL PRIMARY KEY,
    informe_id          INTEGER REFERENCES informes_inspeccion(id),
    numero_oc           VARCHAR(50),
    tipo                VARCHAR(50) NOT NULL,
    mensaje             TEXT NOT NULL,
    estado              VARCHAR(20) DEFAULT 'abierta' CHECK (estado IN ('abierta', 'en_revision', 'cerrada')),
    notificado_slack    BOOLEAN DEFAULT FALSE,
    fecha_creacion      TIMESTAMP DEFAULT NOW(),
    fecha_cierre        TIMESTAMP
);

-- ── Tabla de Log de Correos Procesados ───────────────────────────────────────
CREATE TABLE IF NOT EXISTS log_correos (
    id                  SERIAL PRIMARY KEY,
    mensaje_id          VARCHAR(200),
    remitente           VARCHAR(200),
    asunto              VARCHAR(500),
    fecha_correo        TIMESTAMP,
    fecha_procesado     TIMESTAMP DEFAULT NOW(),
    cantidad_pdfs       INTEGER DEFAULT 0,
    estado              VARCHAR(20) DEFAULT 'procesado' CHECK (estado IN ('procesado', 'error', 'sin_pdf'))
);

-- ── Índices para búsquedas rápidas ───────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_informes_oc ON informes_inspeccion(numero_oc);
CREATE INDEX IF NOT EXISTS idx_informes_estado ON informes_inspeccion(estado);
CREATE INDEX IF NOT EXISTS idx_informes_fecha ON informes_inspeccion(fecha_recepcion);
CREATE INDEX IF NOT EXISTS idx_alertas_estado ON alertas(estado);
CREATE INDEX IF NOT EXISTS idx_alertas_oc ON alertas(numero_oc);

-- ── Vista resumen para dashboard ─────────────────────────────────────────────
CREATE OR REPLACE VIEW resumen_inspecciones AS
SELECT
    estado,
    COUNT(*) as total,
    DATE_TRUNC('month', fecha_recepcion) as mes
FROM informes_inspeccion
GROUP BY estado, DATE_TRUNC('month', fecha_recepcion)
ORDER BY mes DESC, estado;

-- ── Vista punch list activo ──────────────────────────────────────────────────
CREATE OR REPLACE VIEW punch_list_activo AS
SELECT
    a.id,
    a.numero_oc,
    a.tipo,
    a.mensaje,
    a.estado,
    a.fecha_creacion,
    i.proveedor,
    i.descripcion_fotos
FROM alertas a
LEFT JOIN informes_inspeccion i ON a.informe_id = i.id
WHERE a.estado = 'abierta'
ORDER BY a.fecha_creacion DESC;
"""

def crear_tablas():
    print("Conectando a la base de datos...")
    try:
        conn = psycopg2.connect(
            host=DB_HOST,
            port=DB_PORT,
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD
        )
        conn.autocommit = True
        cursor = conn.cursor()

        print("Creando tablas...")
        cursor.execute(SQL)

        # Verificar tablas creadas
        cursor.execute("""
            SELECT table_name 
            FROM information_schema.tables 
            WHERE table_schema = 'public'
            ORDER BY table_name;
        """)
        tablas = cursor.fetchall()

        print("\n✅ Tablas creadas exitosamente:")
        for tabla in tablas:
            print(f"   → {tabla[0]}")

        cursor.close()
        conn.close()
        print("\n✅ Base de datos lista para usar.")

    except Exception as e:
        print(f"\n❌ Error: {e}")
        raise

if __name__ == "__main__":
    crear_tablas()
