import psycopg2, os
from dotenv import load_dotenv
load_dotenv()
conn = psycopg2.connect(host=os.getenv('DB_HOST'), port=os.getenv('DB_PORT','5432'), dbname=os.getenv('DB_NAME'), user=os.getenv('DB_USER'), password=os.getenv('DB_PASSWORD'))
conn.autocommit = True
cur = conn.cursor()
sqls = [
    'ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS recibir_reporte_semanal BOOLEAN DEFAULT TRUE',
    'ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS telefono VARCHAR(20)',
    'ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS cargo VARCHAR(100)',
    'ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS empresa VARCHAR(100)',
    'ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS avatar_url TEXT',
    'ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS bio TEXT',
    'ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_numero VARCHAR(60)',
    'ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_gcs_path TEXT',
    'ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_generada BOOLEAN DEFAULT FALSE',
]
for sql in sqls:
    cur.execute(sql)
    print('OK:', sql[:50])
cur.close()
conn.close()
print('Migracion completada')
