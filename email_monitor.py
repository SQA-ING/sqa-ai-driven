"""
Monitor de correos SQA AI-Driven — dos cuentas simultáneas.
Pipeline: Email → Gemini → DB → Clasificador → Slack (Human-in-the-Loop)

Cuentas monitoreadas:
    - proyectos@sqaingenieros.com
    - admin@sqaingenieros.com
"""

import os
import time
import logging
import hashlib
import pathlib
from datetime import datetime, timezone

from imap_tools import MailBox, AND, MailMessageFlags
from dotenv import load_dotenv

load_dotenv()

# ── Configuración ─────────────────────────────────────────────────────────────

IMAP_HOST        = os.getenv("IMAP_HOST", "imap.gmail.com")
IMAP_PORT        = int(os.getenv("IMAP_PORT", "993"))
DOWNLOAD_DIR     = pathlib.Path(os.getenv("DOWNLOAD_DIR", "./pdfs_descargados"))
POLL_INTERVAL    = int(os.getenv("POLL_INTERVAL_SEG", "30"))
ASUNTO_FILTRO    = os.getenv("ASUNTO_FILTRO", "")
CARPETA_IMAP     = os.getenv("CARPETA_IMAP", "INBOX")

CUENTAS = [
    {"email": os.getenv("EMAIL", ""),    "password": os.getenv("EMAIL_PASSWORD", "")},
    {"email": os.getenv("EMAIL2", ""),   "password": os.getenv("EMAIL2_PASSWORD", "")},
]

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("monitor.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

# ── Utilidades ────────────────────────────────────────────────────────────────

def asegurar_directorios():
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

def nombre_seguro(filename):
    return "".join(c for c in filename if c.isalnum() or c in "._- ").strip()

def hash_contenido(data):
    return hashlib.md5(data).hexdigest()[:10]

def construir_ruta(fecha, filename, payload):
    mes_dir = DOWNLOAD_DIR / fecha.strftime("%Y-%m")
    mes_dir.mkdir(parents=True, exist_ok=True)
    prefijo = fecha.strftime("%Y%m%d")
    h = hash_contenido(payload)
    nombre = f"{prefijo}_{h}_{nombre_seguro(filename)}"
    return mes_dir / nombre

def ya_descargado(ruta):
    return ruta.exists()


# ── Pipeline ───────────────────────────────────────────────────────────────────

def al_descargar_pdf(ruta, asunto, remitente, cuenta):
    """
    Pipeline completo por cada PDF:
    1. Subir a GCS (almacenamiento permanente)
    2. Extraer con Gemini
    3. Guardar en DB
    4. Clasificar en carpeta
    5. Notificar Slack + Email + WhatsApp
    """
    log.info("── Pipeline: %s [%s] ──", ruta.name, cuenta)

    try:
        from extractor_gemini import extraer, EstadoInspeccion
        from clasificador import clasificar, resumen_carpetas
        from notificador_slack import enviar_alerta_interactiva
        from db_manager import guardar_resultado

        # 0. Subir a GCS
        gcs_path = ""
        try:
            from storage_gcs import subir_pdf
            pdf_bytes = ruta.read_bytes()
            gcs_path = subir_pdf(pdf_bytes, ruta.name, {
                'remitente': remitente, 'asunto': asunto, 'cuenta': cuenta,
                'nombre_original': ruta.name,
            })
            log.info("GCS → %s", gcs_path or "no disponible")
        except Exception as e:
            log.warning("GCS no disponible: %s", e)

        # 1. Extraer con Gemini
        resultado = extraer(ruta)
        log.info(
            "Gemini → OC: %-15s | Estado: %-16s | Confianza: %.0f%%",
            " / ".join(resultado.numero_oc) if resultado.numero_oc else "—",
            resultado.estado.value.upper(),
            resultado.confianza * 100,
        )

        # 2. Guardar en DB
        try:
            informe_id = guardar_resultado(resultado, remitente, asunto)
            log.info("DB → Informe ID: %d", informe_id)
            # Guardar ruta GCS en el informe
            if gcs_path and informe_id > 0:
                try:
                    import psycopg2
                    instancia = os.getenv("INSTANCE_CONNECTION_NAME")
                    if instancia:
                        conn = psycopg2.connect(
                            host=f"/cloudsql/{instancia}",
                            dbname=os.getenv("DB_NAME"), user=os.getenv("DB_USER"),
                            password=os.getenv("DB_PASSWORD")
                        )
                    else:
                        conn = psycopg2.connect(
                            host=os.getenv("DB_HOST"), port=os.getenv("DB_PORT", 5432),
                            dbname=os.getenv("DB_NAME"), user=os.getenv("DB_USER"),
                            password=os.getenv("DB_PASSWORD")
                        )
                    conn.autocommit = True
                    cur = conn.cursor()
                    cur.execute("UPDATE informes_inspeccion SET pdf_gcs_path=%s, pdf_nombre_original=%s WHERE id=%s;",
                               (gcs_path, ruta.name, informe_id))
                    cur.close(); conn.close()
                except Exception as eg:
                    log.warning("No se pudo guardar GCS path: %s", eg)
        except Exception as e:
            log.error("DB Error: %s", e)
            informe_id = -1

        # 3. Clasificar en carpeta
        ruta_final = clasificar(resultado)
        log.info("Carpeta → %s", ruta_final)

        # 4. Notificar si es crítico
        estados_a_notificar = {"rechazado", "revision_manual", "en_espera"}
        notificar_siempre = resultado.alertas.tiene_ncr or resultado.alertas.oc_detenida

        if resultado.estado.value in estados_a_notificar or notificar_siempre:
            # Slack
            enviado = enviar_alerta_interactiva(informe_id, resultado)
            log.info("Slack → %s", "✓" if enviado else "✗")

            # Email
            try:
                from notificador_email import enviar_alerta_rechazo_email
                enviar_alerta_rechazo_email(resultado, informe_id)
            except: pass

            # WhatsApp
            try:
                from notificador_whatsapp import enviar_alerta_whatsapp
                enviar_alerta_whatsapp(resultado, informe_id)
            except: pass

    except Exception as e:
        log.error("Error en pipeline: %s", e)


# ── Revisar bandeja ───────────────────────────────────────────────────────────

def revisar_cuenta(email, password) -> int:
    total = 0
    if not email or not password:
        return 0

    try:
        filtros = {"seen": False}
        if ASUNTO_FILTRO:
            filtros["subject"] = ASUNTO_FILTRO
        criterio = AND(**filtros)

        with MailBox(IMAP_HOST, port=IMAP_PORT).login(email, password) as mb:
            mb.folder.set(CARPETA_IMAP)
            mensajes = list(mb.fetch(criterio, mark_seen=False))

            if not mensajes:
                log.debug("[%s] Sin correos nuevos.", email)
                return 0

            log.info("[%s] Correos nuevos: %d", email, len(mensajes))

            for msg in mensajes:
                asunto    = msg.subject or "(sin asunto)"
                remitente = msg.from_ or "desconocido"
                fecha     = msg.date or datetime.now(timezone.utc)

                pdfs = [
                    a for a in msg.attachments
                    if a.filename and a.filename.lower().endswith(".pdf")
                ]

                if not pdfs:
                    mb.flag(msg.uid, [MailMessageFlags.SEEN], True)
                    continue

                exito = True
                for adjunto in pdfs:
                    try:
                        nombre  = adjunto.filename or f"sin_nombre_{msg.uid}.pdf"
                        payload = adjunto.payload
                        ruta    = construir_ruta(fecha, nombre, payload)

                        if ya_descargado(ruta):
                            log.info("Duplicado omitido: %s", ruta.name)
                            continue

                        ruta.write_bytes(payload)
                        log.info("Descargado: %s (%.1f KB)", ruta.name, len(payload) / 1024)
                        al_descargar_pdf(ruta, asunto, remitente, email)
                        total += 1

                    except OSError as e:
                        log.error("Error al guardar '%s': %s", adjunto.filename, e)
                        exito = False

                if exito:
                    mb.flag(msg.uid, [MailMessageFlags.SEEN], True)

    except Exception as e:
        log.error("[%s] Error IMAP: %s", email, e)

    return total


# ── Loop principal ────────────────────────────────────────────────────────────

def loop_principal():
    log.info("=" * 60)
    log.info("SQA AI-Driven — Monitor iniciado")
    for c in CUENTAS:
        if c["email"]:
            log.info("  → %s", c["email"])
    log.info("Intervalo: %ds | Carpeta: %s", POLL_INTERVAL, DOWNLOAD_DIR.resolve())
    log.info("=" * 60)
    asegurar_directorios()

    errores_consecutivos = 0

    while True:
        try:
            total = 0
            for cuenta in CUENTAS:
                total += revisar_cuenta(cuenta["email"], cuenta["password"])

            if total:
                log.info("Ciclo completo — %d PDF(s) procesados.", total)
            errores_consecutivos = 0

        except KeyboardInterrupt:
            log.info("Monitor detenido.")
            break

        except Exception as e:
            errores_consecutivos += 1
            espera = min(60 * errores_consecutivos, 600)
            log.error("Error #%d: %s — reintentando en %ds", errores_consecutivos, e, espera)
            time.sleep(espera)
            continue

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    cuentas_validas = [c for c in CUENTAS if c["email"] and c["password"]]
    if not cuentas_validas:
        raise SystemExit("ERROR: Define EMAIL y EMAIL_PASSWORD en el .env")
    loop_principal()
