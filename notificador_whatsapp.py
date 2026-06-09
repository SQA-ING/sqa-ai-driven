"""
Notificador WhatsApp — SQA AI-Driven
Envía alertas de inspección por WhatsApp usando la API de Meta Cloud.

SETUP (una sola vez):
1. Ve a https://developers.facebook.com/ → Crear App → Business → WhatsApp
2. En WhatsApp > Getting Started, obtienes:
   - WHATSAPP_TOKEN  (token temporal o permanente)
   - WHATSAPP_PHONE_ID (ID del número de teléfono)
3. Agrega números destino en WhatsApp > Configuration > Webhook
4. Pon estas variables en tu .env:
   WHATSAPP_TOKEN=tu_token
   WHATSAPP_PHONE_ID=tu_phone_id
   WHATSAPP_DESTINATARIOS=56988681816,56912345678

Para producción:
- Verifica tu negocio en Meta Business
- Solicita un número de teléfono dedicado
- Crea templates de mensajes aprobados por Meta
"""

import os
import logging
import requests
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)

WHATSAPP_TOKEN    = os.getenv("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_ID = os.getenv("WHATSAPP_PHONE_ID", "")
DESTINATARIOS     = [d.strip() for d in os.getenv("WHATSAPP_DESTINATARIOS", "").split(",") if d.strip()]

API_URL = f"https://graph.facebook.com/v21.0/{WHATSAPP_PHONE_ID}/messages"


def _enviar_mensaje(numero: str, texto: str) -> bool:
    """Envía un mensaje de texto por WhatsApp Cloud API."""
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_ID:
        log.warning("WhatsApp: credenciales no configuradas en .env")
        return False

    # Asegurar formato internacional sin +
    numero = numero.replace("+", "").replace(" ", "")
    if not numero.startswith("56"):
        numero = "56" + numero

    try:
        resp = requests.post(API_URL, json={
            "messaging_product": "whatsapp",
            "to": numero,
            "type": "text",
            "text": {"body": texto}
        }, headers={
            "Authorization": f"Bearer {WHATSAPP_TOKEN}",
            "Content-Type": "application/json"
        }, timeout=15)

        if resp.status_code in (200, 201):
            log.info("WhatsApp ✓ → %s", numero)
            return True
        else:
            log.warning("WhatsApp ✗ → %s: %s", numero, resp.text[:200])
            return False
    except Exception as e:
        log.error("WhatsApp error: %s", e)
        return False


def enviar_alerta_whatsapp(resultado, informe_id: int) -> bool:
    """Envía alerta de inspección a todos los destinatarios configurados."""
    if not DESTINATARIOS:
        log.debug("WhatsApp: sin destinatarios configurados")
        return False

    oc_str    = " / ".join(resultado.numero_oc) if resultado.numero_oc else "SIN-OC"
    estado    = resultado.estado.value.upper()
    proveedor = resultado.proveedor or "Desconocido"
    inspector = resultado.inspector_nombre or "Sin inspector"
    confianza = f"{resultado.confianza*100:.0f}%" if resultado.confianza else "—"

    # Construir alertas
    alertas = []
    a = resultado.alertas
    if a.tiene_ncr:               alertas.append("🔴 NCR abierta")
    if a.oc_detenida:             alertas.append("🛑 OC detenida en fábrica")
    if a.tiene_retraso_gantt:     alertas.append("⚠️ Retraso vs Carta Gantt")
    if a.equipos_no_aceptados:    alertas.append("⚠️ Equipos no aceptados")
    if a.requiere_reinspeccion:   alertas.append("🔁 Requiere reinspección")

    emoji = "🚨" if estado == "RECHAZADO" else "⚠️" if estado == "EN_ESPERA" else "🔍"

    texto = f"""{emoji} *ALERTA SQA AI-Driven*

📋 *OC:* {oc_str}
📊 *Estado:* {estado}
🏭 *Proveedor:* {proveedor}
👤 *Inspector:* {inspector}
🤖 *Confianza IA:* {confianza}
🆔 *Informe:* #{informe_id}

{chr(10).join(alertas) if alertas else '✅ Sin alertas adicionales'}

{f'📝 {resultado.resumen_conclusion[:150]}...' if resultado.resumen_conclusion and len(resultado.resumen_conclusion) > 20 else ''}

_Sistema SQA AI-Driven · Alerta automática_"""

    exitos = 0
    for num in DESTINATARIOS:
        if _enviar_mensaje(num, texto):
            exitos += 1

    return exitos > 0


def enviar_resumen_whatsapp(resumen: dict) -> bool:
    """Envía resumen diario por WhatsApp."""
    if not DESTINATARIOS:
        return False

    total      = resumen.get("total", 0)
    aprobados  = resumen.get("aprobados", 0)
    rechazados = resumen.get("rechazados", 0)
    alertas    = resumen.get("alertas_abiertas", 0)
    ncr        = resumen.get("informes_con_ncr", 0)

    texto = f"""📊 *Resumen Diario SQA AI-Driven*

📋 Total informes: *{total}*
✅ Aprobados: *{aprobados}*
🚨 Rechazados: *{rechazados}*
🔔 Alertas abiertas: *{alertas}*
🔴 Con NCR: *{ncr}*

{'⚠️ Hay ' + str(alertas) + ' alerta(s) pendientes de revisión.' if alertas > 0 else '✅ Todo al día, sin alertas pendientes.'}

_Sistema SQA AI-Driven · Resumen automático_"""

    exitos = 0
    for num in DESTINATARIOS:
        if _enviar_mensaje(num, texto):
            exitos += 1
    return exitos > 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Enviando test WhatsApp...")
    ok = enviar_resumen_whatsapp({
        "total": 12, "aprobados": 8, "rechazados": 2,
        "alertas_abiertas": 3, "informes_con_ncr": 2
    })
    print("✅ Enviado" if ok else "❌ Falló — revisa credenciales en .env")
