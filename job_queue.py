"""
Cola de procesamiento asíncrono — SQA AI-Driven
Reemplaza Cloud Tasks con una tabla jobs en PostgreSQL.

Flujo:
    1. app.py encola el PDF con encolar_job()
    2. Este worker corre en paralelo (python job_queue.py)
    3. Procesa los jobs pendientes cada N segundos
    4. Si falla, reintenta hasta MAX_REINTENTOS y marca como 'fallido'

Levantar worker:
    python job_queue.py

En producción levantarlo como servicio o con supervisord.
"""

import os
import time
import logging
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("worker.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("worker")

DB_HOST     = os.getenv("DB_HOST", "34.41.0.211")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")

POLL_INTERVAL  = int(os.getenv("WORKER_POLL_SEG", "10"))   # revisar cada 10s
MAX_REINTENTOS = 3


# ── DB ─────────────────────────────────────────────────────────────────────────

def conectar():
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


def crear_tabla_jobs():
    """Crea la tabla si no existe — idempotente."""
    conn = conectar()
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id           SERIAL PRIMARY KEY,
            tipo         VARCHAR(50)  NOT NULL DEFAULT 'procesar_pdf',
            payload      JSONB        NOT NULL DEFAULT '{}',
            estado       VARCHAR(20)  NOT NULL DEFAULT 'pendiente'
                         CHECK (estado IN ('pendiente','procesando','completado','fallido')),
            intentos     INTEGER      NOT NULL DEFAULT 0,
            error_msg    TEXT,
            creado_en    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            procesado_en TIMESTAMPTZ
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_pendientes
            ON jobs (estado, creado_en)
            WHERE estado = 'pendiente';
    """)
    cur.close()
    conn.close()
    log.info("Tabla jobs lista.")


# ── Encolar (llamar desde app.py) ──────────────────────────────────────────────

def encolar_job(tipo: str, payload: dict) -> int:
    """
    Encola un job. Retorna el ID del job creado.

    Uso desde app.py:
        from job_queue import encolar_job
        job_id = encolar_job('procesar_pdf', {
            'ruta_pdf':   ruta_pdf,
            'usuario_id': usuario_id,
            'proyecto_id': proyecto_id,
        })
    """
    import json
    conn = conectar()
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO jobs (tipo, payload) VALUES (%s, %s) RETURNING id;",
        (tipo, json.dumps(payload))
    )
    job_id = cur.fetchone()[0]
    cur.close()
    conn.close()
    log.info("Job encolado → ID: %d | tipo: %s", job_id, tipo)
    return job_id


# ── Procesadores ───────────────────────────────────────────────────────────────

def procesar_pdf(payload: dict):
    """Pipeline completo para un PDF encolado."""
    import pathlib
    from extractor_gemini import extraer
    from clasificador import clasificar
    from db_manager import guardar_resultado
    from notificador_slack import enviar_alerta_interactiva

    ruta_pdf    = payload.get("ruta_pdf", "")
    usuario_id  = payload.get("usuario_id", 0)

    ruta = pathlib.Path(ruta_pdf)
    if not ruta.exists():
        raise FileNotFoundError(f"PDF no encontrado: {ruta_pdf}")

    # 1. Gemini
    resultado  = extraer(ruta)
    log.info(
        "Gemini → OC: %s | Estado: %s | Confianza: %.0f%%",
        " / ".join(resultado.numero_oc) if resultado.numero_oc else "—",
        resultado.estado.value.upper(),
        resultado.confianza * 100,
    )

    # 2. DB
    informe_id = guardar_resultado(
        resultado,
        correo_origen=f"web_upload:usuario_{usuario_id}",
        asunto_correo="Carga manual desde portal"
    )
    log.info("DB → Informe ID: %d", informe_id)

    # 2b. Guardar ruta GCS, nombre original y proyecto_id en el informe
    gcs_path = payload.get('pdf_gcs_path', '')
    nombre_original = payload.get('pdf_nombre_original', '')
    proyecto_id = payload.get('proyecto_id')
    try:
        conn_upd = conectar()
        cur_upd = conn_upd.cursor()
        cur_upd.execute("""
            UPDATE informes_inspeccion
            SET pdf_gcs_path = %s, pdf_nombre_original = %s, subido_por = %s, proyecto_id = %s
            WHERE id = %s;
        """, (gcs_path or None, nombre_original or None, usuario_id, proyecto_id or None, informe_id))
        conn_upd.commit()
        cur_upd.close()
        conn_upd.close()
        # Also update alertas for this informe with the proyecto_id
        if proyecto_id:
            conn_upd2 = conectar()
            if conn_upd2:
                try:
                    cur_upd2 = conn_upd2.cursor()
                    cur_upd2.execute("UPDATE alertas SET proyecto_id = %s WHERE informe_id = %s;",
                                    (proyecto_id, informe_id))
                    conn_upd2.commit()
                    cur_upd2.close()
                finally:
                    conn_upd2.close()
    except Exception as e:
        log.warning("No se pudo guardar metadata del informe: %s", e)

    # 3. Clasificar
    clasificar(resultado)


    # 4. NCR automática si es RECHAZADO
    if resultado.estado.value == "rechazado":
        try:
            from ncr_generator import generar_ncr_si_aplica
            numero_ncr = generar_ncr_si_aplica(informe_id, resultado)
            if numero_ncr:
                log.info("NCR generada → %s", numero_ncr)
            else:
                log.warning("NCR no generada para informe %d", informe_id)
        except Exception as e:
            log.error("Error generando NCR (no es fatal): %s", e)

    # 5. Slack
    estados_a_notificar = {"rechazado", "revision_manual", "en_espera"}
    if (resultado.estado.value in estados_a_notificar
            or resultado.alertas.tiene_ncr
            or resultado.alertas.oc_detenida):
        enviado = enviar_alerta_interactiva(informe_id, resultado)
        log.info("Slack → %s", "✓" if enviado else "✗")


PROCESADORES = {
    "procesar_pdf": procesar_pdf,
}


# ── Worker loop ────────────────────────────────────────────────────────────────

def obtener_siguiente_job(conn):
    """Toma el job más antiguo pendiente con lock para evitar doble proceso."""
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute("""
        UPDATE jobs
        SET estado   = 'procesando',
            intentos = intentos + 1
        WHERE id = (
            SELECT id FROM jobs
            WHERE estado = 'pendiente'
            ORDER BY creado_en ASC
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        RETURNING *;
    """)
    job = cur.fetchone()
    conn.commit()
    cur.close()
    return dict(job) if job else None


def marcar_completado(conn, job_id: int):
    cur = conn.cursor()
    cur.execute("""
        UPDATE jobs
        SET estado = 'completado', procesado_en = NOW()
        WHERE id = %s;
    """, (job_id,))
    conn.commit()
    cur.close()


def marcar_fallido(conn, job_id: int, error: str, intentos: int):
    nuevo_estado = 'pendiente' if intentos < MAX_REINTENTOS else 'fallido'
    cur = conn.cursor()
    cur.execute("""
        UPDATE jobs
        SET estado    = %s,
            error_msg = %s,
            procesado_en = CASE WHEN %s = 'fallido' THEN NOW() ELSE NULL END
        WHERE id = %s;
    """, (nuevo_estado, str(error)[:500], nuevo_estado, job_id))
    conn.commit()
    cur.close()
    log.warning(
        "Job %d → %s (intento %d/%d): %s",
        job_id, nuevo_estado.upper(), intentos, MAX_REINTENTOS, str(error)[:120]
    )
    # Si agotó reintentos → notificar Slack para revisión manual humana
    if nuevo_estado == 'fallido':
        _notificar_fallo_critico(job_id, error)


def _notificar_fallo_critico(job_id: int, error: str):
    """Envía alerta Slack cuando un job agota todos sus reintentos."""
    try:
        import requests, os
        webhook = os.getenv("SLACK_WEBHOOK_URL", "")
        if not webhook:
            return
        requests.post(webhook, json={
            "blocks": [
                {
                    "type": "header",
                    "text": {"type": "plain_text", "text": "🚨 PDF Sin Procesar — Revisión Manual Requerida", "emoji": True}
                },
                {
                    "type": "section",
                    "fields": [
                        {"type": "mrkdwn", "text": f"*Job ID:*\n`{job_id}`"},
                        {"type": "mrkdwn", "text": f"*Error:*\n`{str(error)[:200]}`"},
                        {"type": "mrkdwn", "text": "*Acción requerida:*\nRevisar el PDF manualmente en la carpeta uploads/ y procesar desde el portal."},
                    ]
                }
            ]
        }, timeout=10)
        log.info("Alerta de fallo crítico enviada a Slack — job %d", job_id)
    except Exception as e:
        log.warning("No se pudo notificar fallo a Slack: %s", e)


def loop_worker():
    log.info("=" * 55)
    log.info("SQA Worker — iniciado (poll cada %ds)", POLL_INTERVAL)
    log.info("=" * 55)

    crear_tabla_jobs()

    while True:
        try:
            conn = conectar()
            job  = obtener_siguiente_job(conn)

            if job:
                log.info("Procesando job %d — tipo: %s", job["id"], job["tipo"])
                procesador = PROCESADORES.get(job["tipo"])

                if procesador:
                    try:
                        procesador(job["payload"])
                        marcar_completado(conn, job["id"])
                        log.info("Job %d completado ✓", job["id"])
                    except Exception as e:
                        marcar_fallido(conn, job["id"], e, job["intentos"])
                else:
                    marcar_fallido(conn, job["id"],
                                   f"Tipo desconocido: {job['tipo']}", MAX_REINTENTOS)

            conn.close()

        except KeyboardInterrupt:
            log.info("Worker detenido.")
            break
        except Exception as e:
            log.error("Error crítico en worker: %s", e)

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    loop_worker()
