"""
Notificador Email — SQA AI-Driven (Mejora 4)
Envía alertas críticas y resúmenes ejecutivos por correo.

Requiere en .env:
    EMAIL_SMTP_HOST=smtp.gmail.com
    EMAIL_SMTP_PORT=587
    EMAIL_SMTP_USER=proyectos@sqaingenieros.com
    EMAIL_SMTP_PASS=tu_app_password
    EMAIL_DESTINATARIOS=jefe@empresa.com,otro@empresa.com

Para Gmail usar App Password (no la contraseña normal):
    Google Account → Seguridad → Verificación en 2 pasos → Contraseñas de aplicación
"""

import os
import smtplib
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)

SMTP_HOST      = os.getenv("EMAIL_SMTP_HOST", "smtp.gmail.com")
SMTP_PORT      = int(os.getenv("EMAIL_SMTP_PORT", "587"))
SMTP_USER      = os.getenv("EMAIL_SMTP_USER", "")
SMTP_PASS      = os.getenv("EMAIL_SMTP_PASS", "")
DESTINATARIOS  = [d.strip() for d in os.getenv("EMAIL_DESTINATARIOS", "").split(",") if d.strip()]
REMITENTE      = os.getenv("EMAIL_REMITENTE", SMTP_USER)


# ── Envío base ─────────────────────────────────────────────────────────────────

def _enviar(asunto: str, html: str, destinatarios: list = None) -> bool:
    """Envía un email HTML. Retorna True si tuvo éxito."""
    destinos = destinatarios or DESTINATARIOS
    if not destinos:
        log.warning("Email: sin destinatarios configurados en EMAIL_DESTINATARIOS")
        return False
    if not SMTP_USER or not SMTP_PASS:
        log.warning("Email: credenciales SMTP no configuradas en .env")
        return False

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = asunto
        msg["From"]    = f"SQA AI-Driven <{REMITENTE}>"
        msg["To"]      = ", ".join(destinos)
        msg.attach(MIMEText(html, "html", "utf-8"))

        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.sendmail(REMITENTE, destinos, msg.as_string())

        log.info("Email enviado → %s | Asunto: %s", destinos, asunto)
        return True
    except Exception as e:
        log.error("Error enviando email: %s", e)
        return False


# ── Templates HTML ─────────────────────────────────────────────────────────────

_BASE_STYLE = """
<style>
  body { font-family: Arial, sans-serif; background: #f4f6f9; margin: 0; padding: 20px; }
  .container { max-width: 600px; margin: 0 auto; background: #fff;
               border-radius: 8px; overflow: hidden;
               box-shadow: 0 2px 8px rgba(0,0,0,0.1); }
  .header { padding: 24px 32px; color: #fff; }
  .header h1 { margin: 0; font-size: 20px; font-weight: 700; }
  .header p  { margin: 4px 0 0; font-size: 13px; opacity: 0.85; }
  .body { padding: 28px 32px; }
  .field { margin-bottom: 14px; }
  .field label { font-size: 11px; font-weight: 700; color: #888;
                 text-transform: uppercase; letter-spacing: 0.5px; display: block; margin-bottom: 4px; }
  .field span  { font-size: 14px; color: #1a1a1a; font-weight: 500; }
  .alerta-box { background: #fff5f5; border-left: 4px solid #e53e3e;
                padding: 14px 16px; border-radius: 4px; margin: 16px 0; font-size: 13px; color: #333; }
  .alerta-box.warning { background: #fffbeb; border-color: #d69e2e; }
  .alerta-box.info    { background: #ebf8ff; border-color: #3182ce; }
  .btn { display: inline-block; background: #2b6cb0; color: #fff;
         padding: 12px 28px; border-radius: 6px; text-decoration: none;
         font-weight: 700; font-size: 14px; margin-top: 20px; }
  .footer { background: #f4f6f9; padding: 16px 32px; font-size: 11px;
             color: #999; text-align: center; border-top: 1px solid #e2e8f0; }
  table.kpis { width: 100%; border-collapse: collapse; margin: 16px 0; }
  table.kpis td { padding: 10px 12px; font-size: 13px; border: 1px solid #e2e8f0; }
  table.kpis td:first-child { font-weight: 700; color: #555; background: #f9f9f9; width: 55%; }
  .chip { display: inline-block; padding: 3px 10px; border-radius: 12px;
          font-size: 12px; font-weight: 700; }
  .chip-red    { background: #fed7d7; color: #c53030; }
  .chip-green  { background: #c6f6d5; color: #276749; }
  .chip-yellow { background: #fefcbf; color: #975a16; }
</style>
"""


def enviar_alerta_rechazo_email(resultado, informe_id: int) -> bool:
    """Envía email de alerta cuando un informe es rechazado o tiene NCR crítica."""
    oc_str    = " / ".join(resultado.numero_oc) if resultado.numero_oc else "SIN-OC"
    proveedor = resultado.proveedor or "Desconocido"
    inspector = resultado.inspector_nombre or "Sin inspector"
    proyecto  = resultado.proyecto or "Sin proyecto"
    fecha     = datetime.now().strftime("%d/%m/%Y %H:%M")
    estado    = resultado.estado.value.upper()

    color_header = "#c53030" if estado == "RECHAZADO" else "#d69e2e"

    alertas_html = ""
    a = resultado.alertas
    if a.tiene_ncr:               alertas_html += "<li>🔴 NCR abierta detectada</li>"
    if a.oc_detenida:             alertas_html += "<li>🛑 OC detenida en fábrica</li>"
    if a.tiene_retraso_gantt:     alertas_html += "<li>⏳ Retraso vs Carta Gantt</li>"
    if a.equipos_no_aceptados:    alertas_html += "<li>⚠️ Equipos no aceptados</li>"
    if a.problema_embalaje_despacho: alertas_html += "<li>📦 Problema embalaje/despacho</li>"
    if a.requiere_reinspeccion:   alertas_html += "<li>🔁 Requiere reinspección</li>"

    defectos_html = ""
    for d in (resultado.defectos or [])[:5]:
        ncr = f" <strong>[{d.numero_ncr}]</strong>" if d.numero_ncr else ""
        defectos_html += f"<li>{d.tipo}{ncr} — {d.descripcion}</li>"

    html = f"""<!DOCTYPE html><html><head>{_BASE_STYLE}</head><body>
    <div class="container">
      <div class="header" style="background:{color_header};">
        <h1>🚨 Informe {estado} — Acción Requerida</h1>
        <p>Sistema SQA AI-Driven · {fecha}</p>
      </div>
      <div class="body">
        <div class="field"><label>OC(s)</label><span><strong>{oc_str}</strong></span></div>
        <div class="field"><label>Proveedor</label><span>{proveedor}</span></div>
        <div class="field"><label>Proyecto</label><span>{proyecto}</span></div>
        <div class="field"><label>Inspector</label><span>{inspector}</span></div>
        <div class="field"><label>Confianza Gemini</label>
          <span>{resultado.confianza*100:.0f}% — Informe ID #{informe_id}</span></div>

        <div class="alerta-box">
          <strong>Alertas detectadas:</strong>
          <ul style="margin:8px 0 0; padding-left:18px;">{alertas_html or '<li>Sin alertas adicionales</li>'}</ul>
        </div>

        {'<div class="alerta-box warning"><strong>Defectos:</strong><ul style="margin:8px 0 0;padding-left:18px;">' + defectos_html + '</ul></div>' if defectos_html else ''}

        <div class="field"><label>Conclusión Gemini</label>
          <span style="color:#555;font-style:italic;">{resultado.resumen_conclusion or 'Sin conclusión registrada.'}</span></div>

        <a href="http://127.0.0.1:5000/" class="btn">Ver en Dashboard →</a>
      </div>
      <div class="footer">SQA AI-Driven · SQA Ingenieros · Este es un mensaje automático.</div>
    </div>
    </body></html>"""

    asunto = f"🚨 [{estado}] OC {oc_str} — {proveedor} | SQA AI-Driven"
    return _enviar(asunto, html)


def enviar_resumen_diario_email(resumen: dict) -> bool:
    """Envía el resumen ejecutivo diario por email."""
    fecha   = datetime.now().strftime("%A %d de %B, %Y").capitalize()
    total   = resumen.get("total", 0)
    aprobados  = resumen.get("aprobados", 0)
    rechazados = resumen.get("rechazados", 0)
    en_espera  = resumen.get("en_espera", 0)
    alertas    = resumen.get("alertas_abiertas", 0)
    ncr        = resumen.get("informes_con_ncr", 0)
    roi        = resumen.get("roi_usd", 0)

    tasa_aprobacion = (aprobados / total * 100) if total else 0
    chip_tasa = (
        f'<span class="chip chip-green">{tasa_aprobacion:.0f}% aprobación</span>'
        if tasa_aprobacion >= 80
        else f'<span class="chip chip-yellow">{tasa_aprobacion:.0f}% aprobación</span>'
        if tasa_aprobacion >= 60
        else f'<span class="chip chip-red">{tasa_aprobacion:.0f}% aprobación</span>'
    )

    html = f"""<!DOCTYPE html><html><head>{_BASE_STYLE}</head><body>
    <div class="container">
      <div class="header" style="background:#2b6cb0;">
        <h1>📊 Resumen Ejecutivo Diario</h1>
        <p>Sistema SQA AI-Driven · {fecha}</p>
      </div>
      <div class="body">
        <p style="font-size:14px;color:#555;margin-bottom:20px;">
          Resumen automático de actividad del sistema de inspección OC.
          {chip_tasa}
        </p>

        <table class="kpis">
          <tr><td>Total informes procesados</td><td><strong>{total}</strong></td></tr>
          <tr><td>✅ Aprobados</td><td><strong style="color:#276749">{aprobados}</strong></td></tr>
          <tr><td>🚨 Rechazados</td><td><strong style="color:#c53030">{rechazados}</strong></td></tr>
          <tr><td>⏳ En espera</td><td><strong style="color:#975a16">{en_espera}</strong></td></tr>
          <tr><td>🔔 Alertas abiertas</td><td><strong>{alertas}</strong></td></tr>
          <tr><td>🔴 Informes con NCR</td><td><strong>{ncr}</strong></td></tr>
          {'<tr><td>💰 ROI estimado acumulado</td><td><strong style="color:#276749">$' + f'{roi:,.0f}' + ' USD</strong></td></tr>' if roi else ''}
        </table>

        {'<div class="alerta-box"><strong>⚠️ Atención:</strong> Hay ' + str(alertas) + ' alerta(s) abiertas en el punch list que requieren revisión.</div>' if alertas > 0 else '<div class="alerta-box info">✅ Sin alertas abiertas pendientes. Todo al día.</div>'}

        <a href="http://127.0.0.1:5000/" class="btn">Abrir Dashboard →</a>
      </div>
      <div class="footer">SQA AI-Driven · SQA Ingenieros · Resumen automático generado a las {datetime.now().strftime("%H:%M")} hrs.</div>
    </div>
    </body></html>"""

    asunto = f"📊 Resumen SQA {datetime.now().strftime('%d/%m/%Y')} — {total} informes · {alertas} alertas abiertas"
    return _enviar(asunto, html)


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    print("Enviando test de resumen diario...")
    ok = enviar_resumen_diario_email({
        "total": 12, "aprobados": 8, "rechazados": 2,
        "en_espera": 1, "alertas_abiertas": 3, "informes_con_ncr": 2, "roi_usd": 45000
    })
    print("✅ Enviado" if ok else "❌ Falló — revisa credenciales SMTP en .env")
