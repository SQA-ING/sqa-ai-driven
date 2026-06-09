"""
Parche — crea tabla audit_log.
Correr UNA sola vez: python parche_auditoria.py
"""
import os, psycopg2
from dotenv import load_dotenv
load_dotenv()

conn = psycopg2.connect(
    host=os.getenv("DB_HOST"), port=os.getenv("DB_PORT", 5432),
    dbname=os.getenv("DB_NAME"), user=os.getenv("DB_USER"), password=os.getenv("DB_PASSWORD")
)
conn.autocommit = True
cur = conn.cursor()

cur.execute("""
    CREATE TABLE IF NOT EXISTS audit_log (
        id          SERIAL PRIMARY KEY,
        usuario_id  INTEGER,
        usuario_correo TEXT,
        accion      VARCHAR(80)  NOT NULL,
        entidad     VARCHAR(50),
        entidad_id  INTEGER,
        detalle     JSONB        DEFAULT '{}',
        ip          VARCHAR(45),
        timestamp   TIMESTAMPTZ  DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_audit_usuario  ON audit_log(usuario_id);
    CREATE INDEX IF NOT EXISTS idx_audit_accion   ON audit_log(accion);
    CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_log(timestamp DESC);
""")

cur.close()
conn.close()
print("✅ Tabla audit_log creada.")
