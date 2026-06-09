"""
scheduler.py — SQA AI-Driven v3
Automatizaciones programadas:
  1. check_ncr_vencidas()       → alerta Slack si NCR sin respuesta > X días
  2. check_proveedores_reincidentes() → alerta si proveedor acumula 2+ rechazos en 30 días
  3. resumen_diario()           → resumen Slack diario a las 18:00

Uso local:
    python scheduler.py                  # ejecuta las 3 tareas inmediatamente (modo test)
    python scheduler.py ncr              # solo alerta NCR
    python scheduler.py reincidentes     # solo reincidentes
    python scheduler.py resumen          # solo resumen diario

En Cloud Run Jobs (recomendado):
    Crear 2 jobs:
      - sqa-scheduler-diario  → cron "0 18 * * *"  → python scheduler.py resumen
      - sqa-scheduler-ncr     → cron "0 9 * * *"   → python scheduler.py ncr reincidentes
"""

import os
import sys
import logging
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv(override=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

DIAS_LIMITE_NCR        = int(os.getenv("DIAS_LIMITE_NCR", "7"))       # días sin respuesta → alerta
DIAS_VENTANA_REINCIDENTE = int(os.getenv("DIAS_VENTANA_REINCIDENTE", "30"))  # ventana para contar rechazos
RECHAZOS_LIMITE        = int(os.getenv("RECHAZOS_LIMITE", "2"))        # rechazos para considerar reincidente
SLACK_WEBHOOK_URL      = os.getenv("SLACK_WEBHOOK_URL", "")

DB_HOST     = os.getenv("DB_HOST", "34.41.0.211")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")


# ── DB ────────────────────────────────────────────────────────────────────────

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


# ── Slack ─────────────────────────────────────────────────────────────────────

def _slack(payload: dict) -> bool:
    if not SLACK_WEBHOOK_URL:
        log.error("SLACK_WEBHOOK_URL no configurada")
        return False
    import requests
    try:
        r = requests.post(SLACK_WEBHOOK_URL, json=payload, timeout=10)
        ok = r.status_code == 200
        log.info("Slack %s", "✓" if ok else f"✗ {r.status_code}: {r.text}")
        return ok
    except Exception as e:
        log.error("Error Slack: %s", e)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# TAREA 1 — Alertas NCR vencidas
# ─────────────────────────────────────────────────────────────────────────────

def check_ncr_vencidas():
    """
    Busca alertas de tipo NCR_ABIERTA que llevan más de DIAS_LIMITE_NCR días
    sin cerrarse y envía una tarjeta Slack con el listado.
    """
    log.info("── Tarea 1: Verificando NCRs vencidas (límite: %d días) ──", DIAS_LIMITE_NCR)

    try:
        conn = conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT
                a.id            AS alerta_id,
                a.numero_oc,
                a.mensaje,
                a.fecha_creacion,
                a.prioridad,
                DATE_PART('day', NOW() - a.fecha_creacion)::int AS dias_abierta,
                i.proveedor,
                i.inspector_nombre,
                i.resumen_conclusion
            FROM alertas a
            JOIN informes_inspeccion i ON i.id = a.informe_id
            WHERE a.tipo    = 'NCR_ABIERTA'
              AND a.estado  = 'abierta'
              AND a.fecha_creacion < NOW() - INTERVAL '%s days'
            ORDER BY a.fecha_creacion ASC
        """, (DIAS_LIMITE_NCR,))
        ncrs = cur.fetchall()
        conn.close()
    except Exception as e:
        log.error("DB error en check_ncr_vencidas: %s", e)
        return False

    if not ncrs:
        log.info("Sin NCRs vencidas. Todo al día.")
        return True

    log.info("Encontradas %d NCR(s) vencidas → enviando a Slack", len(ncrs))

    # Construir bloques Slack
    bloques = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"🔴 NCRs Sin Respuesta — {len(ncrs)} alerta(s) vencida(s)", "emoji": True}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"Las siguientes NCRs llevan más de *{DIAS_LIMITE_NCR} días* abiertas sin acción registrada:"}
        },
        {"type": "divider"}
    ]

    for ncr in ncrs:
        urgencia = "🚨" if ncr["dias_abierta"] > DIAS_LIMITE_NCR * 2 else "⚠️"
        bloques.append({
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*OC:*\n`{ncr['numero_oc']}`"},
                {"type": "mrkdwn", "text": f"*Días abierta:*\n{urgencia} `{ncr['dias_abierta']} días`"},
                {"type": "mrkdwn", "text": f"*Proveedor:*\n{ncr['proveedor'] or '—'}"},
                {"type": "mrkdwn", "text": f"*Inspector:*\n{ncr['inspector_nombre'] or '—'}"},
            ]
        })
        if ncr["resumen_conclusion"]:
            bloques.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"_{ncr['resumen_conclusion'][:200]}_"}
            })
        bloques.append({"type": "divider"})

    bloques.append({
        "type": "section",
        "text": {"type": "mrkdwn", "text": "Ingrese al *Dashboard SQA* para gestionar estas alertas."}
    })

    return _slack({"blocks": bloques})


# ─────────────────────────────────────────────────────────────────────────────
# TAREA 2 — Proveedores reincidentes
# ─────────────────────────────────────────────────────────────────────────────

def check_proveedores_reincidentes():
    """
    Detecta proveedores con >= RECHAZOS_LIMITE rechazos en los últimos
    DIAS_VENTANA_REINCIDENTE días y envía alerta Slack.
    Solo notifica si hay proveedores nuevos reincidentes hoy (compara con ayer).
    """
    log.info("── Tarea 2: Verificando proveedores reincidentes (ventana: %d días, mín: %d rechazos) ──",
             DIAS_VENTANA_REINCIDENTE, RECHAZOS_LIMITE)

    try:
        conn = conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT
                proveedor,
                COUNT(*)                                    AS total_rechazos,
                MAX(fecha_procesado)                        AS ultimo_rechazo,
                STRING_AGG(DISTINCT numero_oc, ', ')        AS ocs_afectadas,
                STRING_AGG(DISTINCT COALESCE(resumen_conclusion, ''), ' | ') AS resumen
            FROM informes_inspeccion
            WHERE estado         = 'rechazado'
              AND proveedor      IS NOT NULL
              AND proveedor      != 'Sin proveedor'
              AND fecha_procesado > NOW() - INTERVAL '%s days'
            GROUP BY proveedor
            HAVING COUNT(*) >= %s
            ORDER BY total_rechazos DESC
        """, (DIAS_VENTANA_REINCIDENTE, RECHAZOS_LIMITE))
        reincidentes = cur.fetchall()
        conn.close()
    except Exception as e:
        log.error("DB error en check_proveedores_reincidentes: %s", e)
        return False

    if not reincidentes:
        log.info("Sin proveedores reincidentes en los últimos %d días.", DIAS_VENTANA_REINCIDENTE)
        return True

    log.info("Encontrados %d proveedor(es) reincidente(s) → enviando a Slack", len(reincidentes))

    bloques = [
        {
            "type": "header",
            "text": {"type": "plain_text",
                     "text": f"⚠️ Proveedores Reincidentes — {len(reincidentes)} detectado(s)",
                     "emoji": True}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn",
                     "text": f"Proveedores con *{RECHAZOS_LIMITE}+ rechazos* en los últimos *{DIAS_VENTANA_REINCIDENTE} días*:"}
        },
        {"type": "divider"}
    ]

    for p in reincidentes:
        ultimo = p["ultimo_rechazo"]
        ultimo_str = ultimo.strftime("%d/%m/%Y") if ultimo else "—"
        nivel = "🔴" if p["total_rechazos"] >= RECHAZOS_LIMITE * 2 else "🟠"
        resumen_corto = (p["resumen"] or "")[:150].strip(" |")

        bloques.append({
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Proveedor:*\n{nivel} *{p['proveedor']}*"},
                {"type": "mrkdwn", "text": f"*Rechazos:*\n`{p['total_rechazos']}` en {DIAS_VENTANA_REINCIDENTE} días"},
                {"type": "mrkdwn", "text": f"*OCs afectadas:*\n`{p['ocs_afectadas'] or '—'}`"},
                {"type": "mrkdwn", "text": f"*Último rechazo:*\n{ultimo_str}"},
            ]
        })
        if resumen_corto:
            bloques.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"_{resumen_corto}_"}
            })
        bloques.append({"type": "divider"})

    bloques.append({
        "type": "section",
        "text": {"type": "mrkdwn",
                 "text": "Considere revisar el *historial completo* de estos proveedores en el Dashboard SQA."}
    })

    return _slack({"blocks": bloques})


# ─────────────────────────────────────────────────────────────────────────────
# TAREA 3 — Resumen diario
# ─────────────────────────────────────────────────────────────────────────────

def resumen_diario():
    """
    Genera y envía a Slack el resumen de actividad del día actual.
    Incluye: totales del día, acumulado general, NCRs abiertas, top proveedores.
    """
    log.info("── Tarea 3: Generando resumen diario ──")

    try:
        conn = conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # Totales del día (desde las 00:00 de hoy)
        cur.execute("""
            SELECT
                COUNT(*) FILTER (WHERE estado = 'aprobado')        AS aprobados_hoy,
                COUNT(*) FILTER (WHERE estado = 'rechazado')       AS rechazados_hoy,
                COUNT(*) FILTER (WHERE estado = 'en_espera')       AS en_espera_hoy,
                COUNT(*) FILTER (WHERE estado = 'revision_manual') AS revision_hoy,
                COUNT(*)                                            AS total_hoy
            FROM informes_inspeccion
            WHERE DATE(fecha_procesado) = CURRENT_DATE
        """)
        hoy = dict(cur.fetchone())

        # Acumulado total
        cur.execute("""
            SELECT
                COUNT(*) FILTER (WHERE estado = 'aprobado')        AS aprobados_total,
                COUNT(*) FILTER (WHERE estado = 'rechazado')       AS rechazados_total,
                COUNT(*)                                            AS total_general
            FROM informes_inspeccion
        """)
        total = dict(cur.fetchone())

        # NCRs abiertas
        cur.execute("SELECT COUNT(*) AS ncr_abiertas FROM alertas WHERE tipo = 'NCR_ABIERTA' AND estado = 'abierta'")
        ncr_abiertas = cur.fetchone()["ncr_abiertas"]

        # NCRs vencidas (> DIAS_LIMITE_NCR días)
        cur.execute("""
            SELECT COUNT(*) AS ncr_vencidas FROM alertas
            WHERE tipo = 'NCR_ABIERTA' AND estado = 'abierta'
              AND fecha_creacion < NOW() - INTERVAL '%s days'
        """, (DIAS_LIMITE_NCR,))
        ncr_vencidas = cur.fetchone()["ncr_vencidas"]

        # Top 3 proveedores rechazados en los últimos 7 días
        cur.execute("""
            SELECT proveedor, COUNT(*) AS rechazos
            FROM informes_inspeccion
            WHERE estado = 'rechazado'
              AND fecha_procesado > NOW() - INTERVAL '7 days'
              AND proveedor IS NOT NULL
            GROUP BY proveedor
            ORDER BY rechazos DESC
            LIMIT 3
        """)
        top_rechazados = cur.fetchall()

        # Informe más reciente del día
        cur.execute("""
            SELECT numero_oc, proveedor, estado, confianza_gemini
            FROM informes_inspeccion
            WHERE DATE(fecha_procesado) = CURRENT_DATE
            ORDER BY fecha_procesado DESC
            LIMIT 1
        """)
        ultimo = cur.fetchone()

        conn.close()

    except Exception as e:
        log.error("DB error en resumen_diario: %s", e)
        return False

    fecha_str = datetime.now().strftime("%A %d de %B, %Y").capitalize()

    # Calcular tasa de aprobación del día
    total_hoy = hoy["total_hoy"] or 0
    tasa = f"{hoy['aprobados_hoy'] / total_hoy * 100:.0f}%" if total_hoy > 0 else "—"

    bloques = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "📊 Resumen Diario — SQA AI-Driven", "emoji": True}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*{fecha_str}* · Reporte automático de las 18:00"}
        },
        {"type": "divider"},
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*Actividad de hoy:*"},
            "fields": [
                {"type": "mrkdwn", "text": f"✅ Aprobados\n`{hoy['aprobados_hoy']}`"},
                {"type": "mrkdwn", "text": f"🚨 Rechazados\n`{hoy['rechazados_hoy']}`"},
                {"type": "mrkdwn", "text": f"⏳ En Espera\n`{hoy['en_espera_hoy']}`"},
                {"type": "mrkdwn", "text": f"🔍 Revisión Manual\n`{hoy['revision_hoy']}`"},
                {"type": "mrkdwn", "text": f"📄 Total procesados\n`{total_hoy}`"},
                {"type": "mrkdwn", "text": f"📈 Tasa aprobación\n`{tasa}`"},
            ]
        },
        {"type": "divider"},
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Acumulado general:*\n`{total['total_general']}` informes totales"},
                {"type": "mrkdwn", "text": f"*NCRs abiertas:*\n🔴 `{ncr_abiertas}` ({ncr_vencidas} vencidas)"},
            ]
        },
    ]

    # Top proveedores rechazados (solo si hay)
    if top_rechazados:
        lineas = "\n".join(
            [f"{i+1}. *{r['proveedor']}* — `{r['rechazos']}` rechazo(s)" for i, r in enumerate(top_rechazados)]
        )
        bloques.append({"type": "divider"})
        bloques.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Top proveedores rechazados (7 días):*\n{lineas}"}
        })

    # Último informe del día
    if ultimo:
        estado_ico = {"aprobado": "✅", "rechazado": "🚨", "en_espera": "⏳", "revision_manual": "🔍"}.get(ultimo["estado"], "📄")
        confianza = f"{ultimo['confianza_gemini'] * 100:.0f}%" if ultimo["confianza_gemini"] else "—"
        bloques.append({"type": "divider"})
        bloques.append({
            "type": "section",
            "text": {"type": "mrkdwn",
                     "text": f"*Último informe del día:* {estado_ico} `{ultimo['numero_oc']}` — {ultimo['proveedor'] or '—'} (confianza: {confianza})"}
        })

    # Footer
    if total_hoy == 0:
        bloques.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": "_Sin actividad registrada hoy._"}
        })

    return _slack({"blocks": bloques})


# ─────────────────────────────────────────────────────────────────────────────
# Entrypoint
# ─────────────────────────────────────────────────────────────────────────────

TAREAS = {
    "ncr":          check_ncr_vencidas,
    "reincidentes": check_proveedores_reincidentes,
    "resumen":      resumen_diario,
}

if __name__ == "__main__":
    args = sys.argv[1:] or list(TAREAS.keys())  # sin args → ejecuta todo
    resultados = {}
    for arg in args:
        fn = TAREAS.get(arg)
        if not fn:
            log.warning("Tarea desconocida: '%s'. Opciones: %s", arg, list(TAREAS.keys()))
            continue
        log.info("▶ Ejecutando tarea: %s", arg)
        resultados[arg] = fn()

    print("\n── Resultados ──")
    for tarea, ok in resultados.items():
        print(f"  {'✅' if ok else '❌'} {tarea}")
