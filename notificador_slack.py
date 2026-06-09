"""
Notificador Slack — SQA AI-Driven v3
Envía tarjetas Block Kit con botones de moderación interactivos.

Exporta:
    enviar_alerta_interactiva(informe_id, resultado)   ← API principal
    enviar_alerta_rechazo(resultado)                   ← alias para email_monitor
    enviar_resumen_diario(resumen)
"""

import os
import logging
import requests
from dotenv import load_dotenv

load_dotenv(override=True)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")


# ── Helpers internos ───────────────────────────────────────────────────────────

def _formatear_alertas(alertas) -> str:
    items = []
    if alertas.tiene_ncr:                  items.append("🔴 NCR abierta")
    if alertas.oc_detenida:                items.append("🛑 OC detenida")
    if alertas.tiene_retraso_gantt:        items.append("⏳ Retraso vs Gantt")
    if alertas.tiene_punch_list:           items.append("📋 Punch list pendiente")
    if alertas.equipos_no_aceptados:       items.append("⚠️ Equipos no aceptados")
    if alertas.problema_embalaje_despacho: items.append("📦 Problema embalaje/despacho")
    if alertas.requiere_reinspeccion:      items.append("🔁 Requiere reinspección")
    return "\n".join(items) if items else "Ninguna alerta adicional"


def _formatear_defectos(defectos: list, max_items: int = 5) -> str:
    if not defectos:
        return "_Sin defectos registrados_"
    lineas = []
    for d in defectos[:max_items]:
        ncr = f" `NCR: {d.numero_ncr}`" if getattr(d, "numero_ncr", None) else ""
        lineas.append(f"• [{d.tipo}]{ncr} {d.descripcion}")
    if len(defectos) > max_items:
        lineas.append(f"_... y {len(defectos) - max_items} defecto(s) más en el sistema._")
    return "\n".join(lineas)


def _enviar_webhook(payload: dict) -> bool:
    if not SLACK_WEBHOOK_URL:
        log.error("SLACK_WEBHOOK_URL no configurada en .env")
        return False
    try:
        resp = requests.post(SLACK_WEBHOOK_URL, json=payload, timeout=10)
        if resp.status_code == 200:
            log.info("Slack ✓ mensaje enviado")
            return True
        log.error("Slack rechazó el mensaje — código %d: %s", resp.status_code, resp.text)
        return False
    except Exception as e:
        log.error("Error de red al conectar con Slack: %s", e)
        return False


# ── API pública ────────────────────────────────────────────────────────────────

def enviar_alerta_interactiva(informe_id: int, resultado) -> bool:
    """
    Envía tarjeta Block Kit con botones Aprobar / Descartar.
    Llamar desde email_monitor o app.py tras guardar en DB.
    """
    oc_str     = " / ".join(resultado.numero_oc) if resultado.numero_oc else "SIN-OC"
    estado     = resultado.estado.value.upper()
    proveedor  = resultado.proveedor or "Desconocido"
    proyecto   = resultado.proyecto or "Sin proyecto"
    inspector  = resultado.inspector_nombre or "Sin inspector"
    conclusion = resultado.resumen_conclusion or "Sin conclusión registrada."

    HEADERS = {
        "APROBADO":        ("✅", "Informe Aprobado"),
        "RECHAZADO":       ("🚨", "Informe Rechazado — Revisión Requerida"),
        "EN_ESPERA":       ("⏳", "Informe En Espera de Definición"),
        "REVISION_MANUAL": ("🔍", "Informe Requiere Revisión Manual"),
    }
    emoji, titulo = HEADERS.get(estado, ("📄", f"Nuevo Informe — {estado}"))

    payload = {
        "blocks": [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": f"{emoji} {titulo}", "emoji": True}
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*OC(s):*\n`{oc_str}`"},
                    {"type": "mrkdwn", "text": f"*Informe ID:*\n`{informe_id}`"},
                    {"type": "mrkdwn", "text": f"*Proveedor:*\n{proveedor}"},
                    {"type": "mrkdwn", "text": f"*Proyecto:*\n{proyecto}"},
                    {"type": "mrkdwn", "text": f"*Inspector:*\n{inspector}"},
                    {"type": "mrkdwn", "text": f"*Confianza Gemini:*\n{resultado.confianza * 100:.0f}%"},
                ]
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Conclusión:*\n_{conclusion}_"}
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Alertas detectadas:*\n{_formatear_alertas(resultado.alertas)}"}
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Defectos:*\n{_formatear_defectos(resultado.defectos)}"}
            },
            {"type": "divider"},
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "¿Aprobar e ingestar este informe o marcarlo como Falso Positivo?"}
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "👍 Aprobar e Ingestar", "emoji": True},
                        "style": "primary",
                        "action_id": "aprobar_alerta",
                        "value": str(informe_id)
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "👎 Descartar (Falso Positivo)", "emoji": True},
                        "style": "danger",
                        "action_id": "descartar_alerta",
                        "value": str(informe_id)
                    }
                ]
            }
        ]
    }

    return _enviar_webhook(payload)


def enviar_alerta_rechazo(resultado) -> bool:
    """
    Alias de compatibilidad — llamado desde email_monitor.py.
    Requiere que resultado tenga el atributo _informe_id seteado
    por el monitor antes de llamar esta función.
    """
    informe_id = getattr(resultado, "_informe_id", -1)
    return enviar_alerta_interactiva(informe_id, resultado)


def enviar_resumen_diario(resumen: dict) -> bool:
    """Envía un resumen de actividad diaria al canal Slack."""
    payload = {
        "blocks": [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": "📊 Resumen Diario — SQA AI-Driven", "emoji": True}
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Total procesados:*\n`{resumen.get('total', 0)}`"},
                    {"type": "mrkdwn", "text": f"*Alertas abiertas:*\n`{resumen.get('alertas_abiertas', 0)}`"},
                    {"type": "mrkdwn", "text": f"✅ Aprobados: `{resumen.get('aprobados', 0)}`"},
                    {"type": "mrkdwn", "text": f"🚨 Rechazados: `{resumen.get('rechazados', 0)}`"},
                    {"type": "mrkdwn", "text": f"⏳ En Espera: `{resumen.get('en_espera', 0)}`"},
                    {"type": "mrkdwn", "text": f"🔍 Revisión Manual: `{resumen.get('revision', 0)}`"},
                    {"type": "mrkdwn", "text": f"🔴 Con NCR: `{resumen.get('informes_con_ncr', 0)}`"},
                ]
            }
        ]
    }
    return _enviar_webhook(payload)


if __name__ == "__main__":
    print("Enviando test de resumen diario...")
    ok = enviar_resumen_diario({
        "aprobados": 3, "rechazados": 1, "en_espera": 2,
        "revision": 0, "total": 6, "alertas_abiertas": 4, "informes_con_ncr": 1
    })
    print("✅ Enviado" if ok else "❌ Falló")
