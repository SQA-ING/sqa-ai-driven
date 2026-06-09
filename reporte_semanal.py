"""
reporte_semanal.py — SQA AI-Driven v3
Genera y envía por email el reporte PDF ejecutivo semanal.

- Se ejecuta todos los lunes a las 08:00 (Cloud Run Job)
- Envía solo a usuarios con rol supervisor/admin/superadmin
  Y con recibir_reporte_semanal = TRUE en su perfil
- Usa admin@sqaingenieros.com como remitente (app password Gmail)

Uso:
    python reporte_semanal.py          # ejecuta ahora (prueba)
    python reporte_semanal.py --test   # genera PDF local sin enviar email
"""

import os
import io
import sys
import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv(override=True)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────
EMAIL_REMITENTE  = os.getenv("EMAIL_REMITENTE",  "admin@sqaingenieros.com")
EMAIL_APP_PASS   = os.getenv("EMAIL_APP_PASSWORD", "")  # App password Gmail
EMAIL_SMTP_HOST  = "smtp.gmail.com"
EMAIL_SMTP_PORT  = 465  # SSL

DB_HOST     = os.getenv("DB_HOST", "34.41.0.211")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")


# ── DB ────────────────────────────────────────────────────────────────────────

def _db():
    from db_manager import conectar
    return conectar()


def _migrar_columna_reporte():
    """Agrega columna recibir_reporte_semanal si no existe — idempotente."""
    try:
        conn = _db()
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute("""
            ALTER TABLE usuarios
            ADD COLUMN IF NOT EXISTS recibir_reporte_semanal BOOLEAN DEFAULT TRUE;
        """)
        conn.close()
        log.info("Columna recibir_reporte_semanal OK")
    except Exception as e:
        log.warning("Migración columna: %s", e)


def _obtener_destinatarios() -> list:
    """
    Retorna lista de dicts {nombre, correo} de usuarios con:
    - rol IN (supervisor, admin, superadmin)
    - recibir_reporte_semanal = TRUE
    - correo no nulo
    """
    try:
        from psycopg2.extras import RealDictCursor
        conn = _db()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT nombre, correo
            FROM usuarios
            WHERE rol IN ('supervisor', 'admin', 'superadmin')
              AND (recibir_reporte_semanal IS NULL OR recibir_reporte_semanal = TRUE)
              AND correo IS NOT NULL
              AND correo != ''
            ORDER BY nombre
        """)
        dest = [dict(r) for r in cur.fetchall()]
        conn.close()
        log.info("Destinatarios: %d usuario(s)", len(dest))
        return dest
    except Exception as e:
        log.error("Error obteniendo destinatarios: %s", e)
        return []


def _obtener_datos_semana() -> dict:
    """Recopila todos los KPIs de la semana anterior (lunes a domingo)."""
    try:
        from psycopg2.extras import RealDictCursor
        conn = _db()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # Rango de la semana anterior
        hoy = datetime.now().date()
        lunes_pasado = hoy - timedelta(days=hoy.weekday() + 7)
        domingo_pasado = lunes_pasado + timedelta(days=6)

        # KPIs de la semana
        cur.execute("""
            SELECT
                COUNT(*)                                            AS total,
                COUNT(*) FILTER (WHERE estado = 'aprobado')        AS aprobados,
                COUNT(*) FILTER (WHERE estado = 'rechazado')       AS rechazados,
                COUNT(*) FILTER (WHERE estado = 'en_espera')       AS en_espera,
                COUNT(*) FILTER (WHERE estado = 'revision_manual') AS revision_manual,
                COUNT(*) FILTER (WHERE alerta_ncr = TRUE)          AS con_ncr,
                ROUND(AVG(confianza_gemini) * 100, 1)              AS confianza_prom
            FROM informes_inspeccion
            WHERE DATE(fecha_procesado) BETWEEN %s AND %s
        """, (lunes_pasado, domingo_pasado))
        semana = dict(cur.fetchone())

        # NCRs abiertas acumuladas
        cur.execute("""
            SELECT COUNT(*) AS ncr_abiertas
            FROM alertas
            WHERE tipo = 'NCR_ABIERTA' AND estado = 'abierta'
        """)
        semana["ncr_abiertas"] = cur.fetchone()["ncr_abiertas"]

        # NCRs vencidas (> 7 días)
        cur.execute("""
            SELECT COUNT(*) AS ncr_vencidas
            FROM alertas
            WHERE tipo = 'NCR_ABIERTA' AND estado = 'abierta'
              AND fecha_creacion < NOW() - INTERVAL '7 days'
        """)
        semana["ncr_vencidas"] = cur.fetchone()["ncr_vencidas"]

        # Top 5 proveedores de la semana
        cur.execute("""
            SELECT
                proveedor,
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE estado = 'aprobado')  AS aprobados,
                COUNT(*) FILTER (WHERE estado = 'rechazado') AS rechazados
            FROM informes_inspeccion
            WHERE DATE(fecha_procesado) BETWEEN %s AND %s
              AND proveedor IS NOT NULL
            GROUP BY proveedor
            ORDER BY total DESC
            LIMIT 5
        """, (lunes_pasado, domingo_pasado))
        semana["top_proveedores"] = [dict(r) for r in cur.fetchall()]

        # Acumulado total del sistema
        cur.execute("""
            SELECT COUNT(*) AS total_sistema,
                   COUNT(*) FILTER (WHERE estado = 'aprobado') AS aprobados_total,
                   COUNT(*) FILTER (WHERE estado = 'rechazado') AS rechazados_total
            FROM informes_inspeccion
        """)
        semana["acumulado"] = dict(cur.fetchone())

        # Tasa aprobación semana
        total = semana["total"] or 0
        semana["tasa_aprobacion"] = round(
            semana["aprobados"] / total * 100, 1
        ) if total > 0 else 0

        semana["fecha_inicio"] = lunes_pasado.strftime("%d/%m/%Y")
        semana["fecha_fin"]    = domingo_pasado.strftime("%d/%m/%Y")
        semana["semana_num"]   = lunes_pasado.isocalendar()[1]

        conn.close()
        return semana

    except Exception as e:
        log.error("Error obteniendo datos semana: %s", e)
        return {}


# ── Generación PDF ────────────────────────────────────────────────────────────

def _generar_pdf_reporte(datos: dict) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table,
        TableStyle, HRFlowable
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors
    from reportlab.lib.units import inch
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter,
                            leftMargin=0.85*inch, rightMargin=0.85*inch,
                            topMargin=0.75*inch, bottomMargin=0.75*inch)
    styles = getSampleStyleSheet()

    def s(name, **kw):
        st = styles[name].clone(name + str(abs(hash(str(kw)))))
        for k, v in kw.items(): setattr(st, k, v)
        return st

    azul       = colors.HexColor("#0284c7")
    azul_claro = colors.HexColor("#e0f2fe")
    gris_osc   = colors.HexColor("#1e293b")
    gris_claro = colors.HexColor("#f8fafc")
    verde      = colors.HexColor("#059669")
    rojo       = colors.HexColor("#dc2626")
    amarillo   = colors.HexColor("#d97706")

    story = []

    # ── Encabezado ──
    story.append(Paragraph(
        "SQA INGENIEROS CONSULTORES",
        s("Title", fontSize=14, alignment=TA_CENTER, spaceAfter=2)
    ))
    story.append(Paragraph(
        "REPORTE EJECUTIVO SEMANAL — SISTEMA AI-DRIVEN",
        s("Normal", fontSize=10, alignment=TA_CENTER,
          fontName="Helvetica-Bold", textColor=azul, spaceAfter=2)
    ))
    story.append(Paragraph(
        f"Semana {datos.get('semana_num','—')}  ·  "
        f"{datos.get('fecha_inicio','—')} al {datos.get('fecha_fin','—')}  ·  "
        f"Generado {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        s("Normal", fontSize=8, alignment=TA_CENTER,
          textColor=colors.HexColor("#64748b"), spaceAfter=4)
    ))
    story.append(HRFlowable(width="100%", thickness=2, color=azul, spaceAfter=12))

    # ── KPIs principales ──
    story.append(Paragraph("RESUMEN DE LA SEMANA", s("Heading2", fontSize=10, spaceAfter=6)))

    tasa = datos.get("tasa_aprobacion", 0)
    color_tasa = verde if tasa >= 80 else (amarillo if tasa >= 50 else rojo)

    kpi_data = [
        ["📄 Total procesados", "✅ Aprobados", "🚨 Rechazados", "⏳ En espera", "📈 Tasa aprobación"],
        [
            str(datos.get("total", 0)),
            str(datos.get("aprobados", 0)),
            str(datos.get("rechazados", 0)),
            str(int((datos.get("en_espera", 0) or 0) + (datos.get("revision_manual", 0) or 0))),
            f"{tasa}%",
        ]
    ]
    t_kpi = Table(kpi_data, colWidths=[1.2*inch]*5)
    t_kpi.setStyle(TableStyle([
        ("BACKGROUND",    (0,0), (-1,0), gris_osc),
        ("TEXTCOLOR",     (0,0), (-1,0), colors.white),
        ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 9),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("BACKGROUND",    (0,1), (-1,1), azul_claro),
        ("FONTNAME",      (0,1), (-1,1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,1), (-1,1), 18),
        ("TEXTCOLOR",     (2,1), (2,1), rojo),
        ("TEXTCOLOR",     (4,1), (4,1), color_tasa),
        ("GRID",          (0,0), (-1,-1), 0.3, colors.HexColor("#cbd5e1")),
        ("TOPPADDING",    (0,1), (-1,1), 10),
        ("BOTTOMPADDING", (0,1), (-1,1), 10),
    ]))
    story.append(t_kpi)
    story.append(Spacer(1, 12))

    # ── NCRs ──
    ncr_ab = datos.get("ncr_abiertas", 0)
    ncr_vc = datos.get("ncr_vencidas", 0)
    ncr_sem = datos.get("con_ncr", 0)
    confianza = datos.get("confianza_prom") or 0

    ncr_data = [
        ["🔴 NCRs abiertas (acum.)", "⚠️ NCRs vencidas (+7 días)", "🔍 Con NCR esta semana", "🤖 Confianza Gemini prom."],
        [str(ncr_ab), str(ncr_vc), str(ncr_sem), f"{confianza}%"]
    ]
    t_ncr = Table(ncr_data, colWidths=[1.5*inch]*4)
    t_ncr.setStyle(TableStyle([
        ("BACKGROUND",    (0,0), (-1,0), colors.HexColor("#7f1d1d") if ncr_ab > 0 else gris_osc),
        ("TEXTCOLOR",     (0,0), (-1,0), colors.white),
        ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 9),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("BACKGROUND",    (0,1), (-1,1), colors.HexColor("#fef2f2") if ncr_ab > 0 else gris_claro),
        ("FONTNAME",      (0,1), (-1,1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,1), (-1,1), 16),
        ("TEXTCOLOR",     (0,1), (1,1), rojo if ncr_ab > 0 else verde),
        ("GRID",          (0,0), (-1,-1), 0.3, colors.HexColor("#cbd5e1")),
        ("TOPPADDING",    (0,1), (-1,1), 8),
        ("BOTTOMPADDING", (0,1), (-1,1), 8),
    ]))
    story.append(t_ncr)
    story.append(Spacer(1, 14))

    # ── Top proveedores ──
    top = datos.get("top_proveedores", [])
    if top:
        story.append(Paragraph("TOP PROVEEDORES — ACTIVIDAD DE LA SEMANA",
                               s("Heading2", fontSize=10, spaceAfter=6)))
        prov_data = [["#", "Proveedor", "Total", "✅ Aprobados", "🚨 Rechazados", "Tasa"]]
        for i, p in enumerate(top, 1):
            total_p = p["total"] or 1
            tasa_p = round(p["aprobados"] / total_p * 100)
            color_fila = colors.HexColor("#fef2f2") if p["rechazados"] > 0 else colors.HexColor("#f0fdf4")
            prov_data.append([
                str(i),
                p["proveedor"][:35],
                str(p["total"]),
                str(p["aprobados"]),
                str(p["rechazados"]),
                f"{tasa_p}%",
            ])
        t_prov = Table(prov_data, colWidths=[0.3*inch, 2.8*inch, 0.6*inch, 0.8*inch, 0.8*inch, 0.6*inch])
        t_prov.setStyle(TableStyle([
            ("BACKGROUND",    (0,0), (-1,0), gris_osc),
            ("TEXTCOLOR",     (0,0), (-1,0), colors.white),
            ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
            ("FONTSIZE",      (0,0), (-1,-1), 8.5),
            ("ALIGN",         (0,0), (-1,-1), "CENTER"),
            ("ALIGN",         (1,0), (1,-1), "LEFT"),
            ("ROWBACKGROUNDS",(0,1), (-1,-1), [colors.HexColor("#f8fafc"), colors.white]),
            ("GRID",          (0,0), (-1,-1), 0.3, colors.HexColor("#cbd5e1")),
            ("LEFTPADDING",   (0,0), (-1,-1), 5),
            ("TOPPADDING",    (0,0), (-1,-1), 4),
            ("BOTTOMPADDING", (0,0), (-1,-1), 4),
        ]))
        story.append(t_prov)
        story.append(Spacer(1, 14))

    # ── Acumulado sistema ──
    acu = datos.get("acumulado", {})
    story.append(Paragraph("ACUMULADO TOTAL DEL SISTEMA",
                           s("Heading2", fontSize=10, spaceAfter=6)))
    acu_data = [
        ["Total informes procesados", "Aprobados histórico", "Rechazados histórico"],
        [
            str(acu.get("total_sistema", 0)),
            str(acu.get("aprobados_total", 0)),
            str(acu.get("rechazados_total", 0)),
        ]
    ]
    t_acu = Table(acu_data, colWidths=[2.0*inch]*3)
    t_acu.setStyle(TableStyle([
        ("BACKGROUND",    (0,0), (-1,0), azul),
        ("TEXTCOLOR",     (0,0), (-1,0), colors.white),
        ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 9),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("BACKGROUND",    (0,1), (-1,1), azul_claro),
        ("FONTNAME",      (0,1), (-1,1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,1), (-1,1), 16),
        ("GRID",          (0,0), (-1,-1), 0.3, colors.HexColor("#cbd5e1")),
        ("TOPPADDING",    (0,1), (-1,1), 8),
        ("BOTTOMPADDING", (0,1), (-1,1), 8),
    ]))
    story.append(t_acu)
    story.append(Spacer(1, 16))

    # ── Footer ──
    story.append(HRFlowable(width="100%", thickness=0.5,
                            color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    story.append(Paragraph(
        f"Reporte generado automáticamente por SQA AI-Driven v3  ·  "
        f"{datetime.now().strftime('%d/%m/%Y %H:%M')}  ·  "
        f"Para ajustar preferencias de envío, ingrese a su perfil en el sistema.",
        s("Normal", fontSize=7, textColor=colors.HexColor("#94a3b8"),
          alignment=TA_CENTER)
    ))

    doc.build(story)
    buf.seek(0)
    return buf.read()


# ── Envío de email ────────────────────────────────────────────────────────────

def _enviar_email(destinatario: dict, pdf_bytes: bytes, datos: dict) -> bool:
    """Envía el reporte PDF a un destinatario."""
    nombre   = destinatario.get("nombre", "Equipo SQA")
    correo   = destinatario["correo"]
    semana   = datos.get("semana_num", "—")
    f_inicio = datos.get("fecha_inicio", "—")
    f_fin    = datos.get("fecha_fin", "—")
    total    = datos.get("total", 0)
    tasa     = datos.get("tasa_aprobacion", 0)

    msg = MIMEMultipart()
    msg["From"]    = f"SQA AI-Driven <{EMAIL_REMITENTE}>"
    msg["To"]      = correo
    msg["Subject"] = f"📊 Reporte Semanal SQA — Semana {semana} ({f_inicio} al {f_fin})"

    # Cuerpo HTML
    cuerpo = f"""
<html><body style="font-family:Arial,sans-serif;background:#f8fafc;padding:20px;">
  <div style="max-width:560px;margin:0 auto;background:#fff;border-radius:10px;
              border:1px solid #e2e8f0;overflow:hidden;">
    <div style="background:#0f172a;padding:24px 28px;">
      <div style="font-size:13px;font-weight:800;color:#fff;letter-spacing:0.5px;">
        SQA INGENIEROS CONSULTORES
      </div>
      <div style="font-size:11px;color:#38bdf8;margin-top:4px;">
        Sistema AI-Driven — Reporte Automático
      </div>
    </div>
    <div style="padding:24px 28px;">
      <p style="color:#1e293b;font-size:15px;margin:0 0 16px;">
        Hola <strong>{nombre}</strong>,
      </p>
      <p style="color:#475569;font-size:13px;line-height:1.6;margin:0 0 20px;">
        Adjunto encontrará el reporte ejecutivo de la
        <strong>Semana {semana}</strong> ({f_inicio} al {f_fin}).
      </p>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:20px;">
        <div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:14px;text-align:center;">
          <div style="font-size:28px;font-weight:800;color:#059669;">{total}</div>
          <div style="font-size:11px;color:#64748b;margin-top:2px;">Informes procesados</div>
        </div>
        <div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:14px;text-align:center;">
          <div style="font-size:28px;font-weight:800;color:#0284c7;">{tasa}%</div>
          <div style="font-size:11px;color:#64748b;margin-top:2px;">Tasa de aprobación</div>
        </div>
      </div>
      <p style="color:#94a3b8;font-size:11px;margin:0;">
        Para dejar de recibir este reporte, ingrese a su perfil en el sistema
        y desactive la opción <em>"Recibir reporte semanal"</em>.
      </p>
    </div>
    <div style="background:#f8fafc;padding:14px 28px;border-top:1px solid #e2e8f0;
                font-size:10px;color:#94a3b8;text-align:center;">
      SQA AI-Driven v3 · Enviado automáticamente cada lunes a las 08:00
    </div>
  </div>
</body></html>
"""
    msg.attach(MIMEText(cuerpo, "html"))

    # Adjuntar PDF
    nombre_pdf = f"Reporte-SQA-Semana{semana}-{f_inicio.replace('/','')}.pdf"
    part = MIMEBase("application", "octet-stream")
    part.set_payload(pdf_bytes)
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f'attachment; filename="{nombre_pdf}"')
    msg.attach(part)

    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT, context=ctx) as srv:
            srv.login(EMAIL_REMITENTE, EMAIL_APP_PASS)
            srv.sendmail(EMAIL_REMITENTE, correo, msg.as_string())
        log.info("Email enviado → %s (%s)", nombre, correo)
        return True
    except Exception as e:
        log.error("Error enviando email a %s: %s", correo, e)
        return False


# ── Función principal ─────────────────────────────────────────────────────────

def generar_y_enviar_reporte() -> dict:
    """
    Genera el PDF con los KPIs de la semana y lo envía a todos
    los supervisores/admins que tienen el reporte activado.
    Retorna resumen de resultados.
    """
    log.info("── Reporte Semanal SQA ──────────────────────────────")

    # Migración columna (idempotente)
    _migrar_columna_reporte()

    # Obtener datos
    datos = _obtener_datos_semana()
    if not datos:
        log.error("Sin datos para generar reporte")
        return {"error": "Sin datos"}

    log.info("Semana %s: %d informes, %.1f%% aprobación",
             datos.get("semana_num"), datos.get("total", 0),
             datos.get("tasa_aprobacion", 0))

    # Generar PDF
    try:
        pdf_bytes = _generar_pdf_reporte(datos)
        log.info("PDF generado — %d bytes", len(pdf_bytes))
    except Exception as e:
        log.error("Error generando PDF: %s", e)
        return {"error": str(e)}

    # Obtener destinatarios
    destinatarios = _obtener_destinatarios()
    if not destinatarios:
        log.warning("Sin destinatarios — nadie tiene el reporte activado")
        return {"enviados": 0, "pdf_bytes": len(pdf_bytes)}

    # Enviar
    enviados = 0
    fallidos = []
    for dest in destinatarios:
        if _enviar_email(dest, pdf_bytes, datos):
            enviados += 1
        else:
            fallidos.append(dest["correo"])

    log.info("Reporte enviado: %d/%d exitosos", enviados, len(destinatarios))
    if fallidos:
        log.warning("Fallidos: %s", ", ".join(fallidos))

    return {
        "enviados":      enviados,
        "total_dest":    len(destinatarios),
        "fallidos":      fallidos,
        "semana":        datos.get("semana_num"),
        "total_informes":datos.get("total", 0),
        "pdf_bytes":     len(pdf_bytes),
    }


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    modo_test = "--test" in sys.argv

    if modo_test:
        # Genera PDF local sin enviar email
        logging.basicConfig(level=logging.INFO)
        print("── Modo TEST — generando PDF local sin enviar email ──")
        _migrar_columna_reporte()
        datos = _obtener_datos_semana()
        if not datos:
            print("❌ Sin datos en la DB")
            sys.exit(1)
        pdf = _generar_pdf_reporte(datos)
        nombre = f"Reporte-SQA-Semana{datos.get('semana_num','0')}-TEST.pdf"
        with open(nombre, "wb") as f:
            f.write(pdf)
        print(f"✅ PDF generado: {nombre} ({len(pdf):,} bytes)")
        print(f"   Semana {datos['semana_num']}: {datos['total']} informes, "
              f"{datos['tasa_aprobacion']}% aprobación")
    else:
        resultado = generar_y_enviar_reporte()
        print("\n── Resultado ──")
        for k, v in resultado.items():
            if k != "pdf_bytes":
                print(f"  {k}: {v}")
