"""
Parche rápido — agrega columnas faltantes a tabla alertas.
Correr UNA sola vez: python parche_alertas.py
"""
import os
from dotenv import load_dotenv
import psycopg2

load_dotenv()

conn = psycopg2.connect(
    host=os.getenv("DB_HOST"), port=os.getenv("DB_PORT", 5432),
    dbname=os.getenv("DB_NAME"), user=os.getenv("DB_USER"), password=os.getenv("DB_PASSWORD")
)
conn.autocommit = True
cur = conn.cursor()

parches = [
    "ALTER TABLE alertas ADD COLUMN IF NOT EXISTS estado VARCHAR(20) DEFAULT 'abierta';",
    "ALTER TABLE alertas ADD COLUMN IF NOT EXISTS prioridad VARCHAR(20) DEFAULT 'media';",
    "ALTER TABLE alertas ADD COLUMN IF NOT EXISTS fecha_creacion TIMESTAMPTZ DEFAULT NOW();",
    "ALTER TABLE alertas ADD COLUMN IF NOT EXISTS fecha_cierre TIMESTAMPTZ;",
    "ALTER TABLE alertas ADD COLUMN IF NOT EXISTS estado_moderacion VARCHAR(20) DEFAULT 'pendiente';",
]

for sql in parches:
    cur.execute(sql)
    print(f"✓ {sql[:60]}...")

cur.close()
conn.close()
print("\n✅ Parche aplicado.")
