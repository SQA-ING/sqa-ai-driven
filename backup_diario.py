"""
backup_diario.py — SQA AI-Driven
Exporta PostgreSQL a GCS usando psycopg2 (sin pg_dump).
Se ejecuta diariamente via Cloud Scheduler + Cloud Run Job.
"""

import os
import json
import gzip
import datetime
import tempfile
import sys
from pathlib import Path

import psycopg2
import psycopg2.extras
from google.cloud import storage as gcs

# ── Config ────────────────────────────────────────────────────────────────────
DB_HOST     = os.getenv("DB_HOST", "34.41.0.211")
DB_PORT     = int(os.getenv("DB_PORT", "5432"))
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
GCS_BUCKET  = os.getenv("GCS_BUCKET", "sqa-ai-driven-pdfs")
GCS_PREFIX  = "backups/db"

TODAY = datetime.datetime.utcnow().strftime("%Y-%m-%d_%H%M")

TABLAS = [
    "usuarios", "proyectos", "ordenes_compra", "informes_inspeccion",
    "defectos", "equipos_inspeccionados", "ncr_registros", "audit_log",
    "proveedores", "notificaciones"
]


def log(msg):
    print(f"[BACKUP {TODAY}] {msg}", flush=True)


def get_conn():
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME,
        user=DB_USER, password=DB_PASSWORD, connect_timeout=10
    )


def export_db_to_gcs():
    """Exporta todas las tablas a JSON comprimido en GCS."""
    log("Conectando a PostgreSQL...")
    try:
        conn = get_conn()
    except Exception as e:
        log(f"ERROR conexión: {e}")
        return False

    backup_data = {"fecha": TODAY, "tablas": {}}
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # Obtener lista real de tablas
    cur.execute("""
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public'
        ORDER BY tablename
    """)
    tablas_reales = [r["tablename"] for r in cur.fetchall()]
    log(f"Tablas encontradas: {tablas_reales}")

    total_filas = 0
    for tabla in tablas_reales:
        try:
            cur.execute(f'SELECT * FROM "{tabla}"')
            filas = cur.fetchall()
            # Convertir a lista de dicts serializables
            rows = []
            for f in filas:
                row = {}
                for k, v in f.items():
                    if isinstance(v, (datetime.date, datetime.datetime)):
                        row[k] = v.isoformat()
                    elif isinstance(v, bytes):
                        row[k] = v.hex()
                    else:
                        row[k] = v
                rows.append(row)
            backup_data["tablas"][tabla] = rows
            total_filas += len(rows)
            log(f"  {tabla}: {len(rows)} filas")
        except Exception as e:
            log(f"  WARN {tabla}: {e}")
            conn.rollback()

    cur.close()
    conn.close()

    # Guardar como JSON comprimido
    dump_file = Path(tempfile.gettempdir()) / f"sqa_backup_{TODAY}.json.gz"
    with gzip.open(dump_file, "wt", encoding="utf-8") as f:
        json.dump(backup_data, f, ensure_ascii=False, default=str)

    size_mb = dump_file.stat().st_size / 1024 / 1024
    log(f"Backup: {total_filas} filas totales, {size_mb:.2f} MB comprimido")

    # Subir a GCS usando librería Python
    blob_name = f"{GCS_PREFIX}/{TODAY}/sqa_db.json.gz"
    try:
        client = gcs.Client()
        bucket = client.bucket(GCS_BUCKET)
        blob = bucket.blob(blob_name)
        blob.upload_from_filename(str(dump_file), content_type="application/gzip")
        dump_file.unlink(missing_ok=True)
        log(f"Backup subido a: gs://{GCS_BUCKET}/{blob_name}")
        return True
    except Exception as e:
        log(f"ERROR subiendo a GCS: {e}")
        dump_file.unlink(missing_ok=True)
        return False


def export_secrets_manifest():
    """Genera un índice de secretos (sin valores) para auditoría."""
    manifest = {
        "fecha": TODAY,
        "proyecto": "civil-clarity-497805-s8",
        "secrets_en_secret_manager": [
            "sqa-db-password", "sqa-teams-app-id",
            "sqa-teams-app-secret", "sqa-teams-tenant-id",
            "sqa-gemini-api-key", "sqa-slack-webhook",
        ],
        "cloud_run_services": ["sqa-ai-driven", "sqa-mcp-server"],
        "cloud_sql_instance": "civil-clarity-497805-s8:us-central1:sqa-db",
        "gcs_bucket": GCS_BUCKET,
        "nota": "Valores reales en Secret Manager. Este archivo es solo un índice."
    }
    try:
        client = gcs.Client()
        bucket = client.bucket(GCS_BUCKET)
        blob = bucket.blob(f"{GCS_PREFIX}/{TODAY}/secrets_manifest.json")
        blob.upload_from_string(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            content_type="application/json"
        )
        log(f"Manifiesto subido a: gs://{GCS_BUCKET}/{GCS_PREFIX}/{TODAY}/secrets_manifest.json")
    except Exception as e:
        log(f"WARN manifiesto: {e}")


def limpiar_backups_antiguos(dias=30):
    """Elimina backups con más de N días."""
    cutoff = datetime.datetime.utcnow() - datetime.timedelta(days=dias)
    try:
        client = gcs.Client()
        bucket = client.bucket(GCS_BUCKET)
        blobs = list(bucket.list_blobs(prefix=f"{GCS_PREFIX}/"))
        for blob in blobs:
            # blob.name = backups/db/2026-05-01_0300/sqa_db.json.gz
            parts = blob.name.split("/")
            if len(parts) >= 3:
                try:
                    fecha_str = parts[2].split("_")[0]
                    fecha = datetime.datetime.strptime(fecha_str, "%Y-%m-%d")
                    if fecha < cutoff:
                        blob.delete()
                        log(f"Eliminado: {blob.name}")
                except Exception:
                    pass
    except Exception as e:
        log(f"WARN limpieza: {e}")


if __name__ == "__main__":
    log("=== INICIO BACKUP DIARIO SQA ===")
    ok = export_db_to_gcs()
    export_secrets_manifest()
    limpiar_backups_antiguos(dias=30)
    log(f"=== FIN — {'OK' if ok else 'CON ERRORES'} ===")
    sys.exit(0 if ok else 1)
