"""
Generador de Reporte Ejecutivo PDF — SQA AI-Driven (Mejora 10)
Produce un informe profesional con KPIs, punch list, tabla de informes y ROI.

Uso manual:
    python reporte_ejecutivo.py

Uso desde código:
    from reporte_ejecutivo import generar_reporte
    ruta = generar_reporte()   # retorna path del PDF generado

Envío automático por email (si EMAIL configurado en .env):
    python reporte_ejecutivo.py --email
"""

import os
import pathlib
import logging
import argparse
from datetime import datetime
from dotenv import load_dotenv

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import cm
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    HRFlowable, PageBreak
)

load_dotenv()
log = logging.getLogger(__name__)

# ── Colores corporativos ───────────────────────────────────────────────────────
AZUL_OSC  = colors.HexColor("#0f172a")
AZUL_MED  = colors.HexColor("#1e293b")
AZUL_BOR  = colors.HexColor("#334155")
AZUL_ACE  = colors.HexColor("#0284c7")
AZUL_CIAN = colors.HexColor("#38bdf8")
VERDE     = colors.HexColor("#10b981")
VERDE_OSC = colors.HexColor("#059669")
ROJO      = colors.HexColor("#ef4444")
AMARILLO  = colors.HexColor("#f59e0b")
MORADO    = colors.HexColor("#8b5cf6")
GRIS_TXT  = colors.HexColor("#64748b")
BLANCO    = colors.white
NEGRO     = colors.HexColor("#1a1a1a")
GRIS_FOND = colors.HexColor("#f8fafc")
GRIS_BOR  = colors.HexColor("#e2e8f0")


# ── Estilos ────────────────────────────────────────────────────────────────────
def E(name, **kw):
    return ParagraphStyle(name, **kw)

ST = {
    "titulo":    E("titulo",   fontSize=22, fontName="Helvetica-Bold",  textColor=BLANCO,    alignment=TA_LEFT),
    "subtitulo": E("sub",      fontSize=11, fontName="Helvetica",        textColor=AZUL_CIAN, alignment=TA_LEFT),
    "seccion":   E("sec",      fontSize=11, fontName="Helvetica-Bold",   textColor=AZUL_ACE,  spaceBefore=18, spaceAfter=6),
    "normal":    E("nor",      fontSize=9,  fontName="Helvetica",        textColor=NEGRO,     leading=13),
    "normal_b":  E("norb",     fontSize=9,  fontName="Helvetica-Bold",   textColor=NEGRO),
    "celda":     E("cel",      fontSize=8,  fontName="Helvetica",        textColor=NEGRO),
    "celda_b":   E("celb",     fontSize=8,  fontName="Helvetica-Bold",   textColor=NEGRO),
    "celda_w":   E("celw",     fontSize=8,  fontName="Helvetica-Bold",   textColor=BLANCO),
    "pie":       E("pie",      fontSize=7,  fontName="Helvetica",        textColor=GRIS_TXT,  alignment=TA_CENTER),
    "kpi_val":   E("kpiv",     fontSize=28, fontName="Helvetica-Bold",   textColor=BLANCO,    alignment=TA_CENTER),
    "kpi_lbl":   E("kpil",     fontSize=8,  fontName="Helvetica-Bold",   textColor=AZUL_CIAN, alignment=TA_CENTER, leading=10),
    "kpi_sub":   E("kpis",     fontSize=7,  fontName="Helvetica",        textColor=GRIS_TXT,  alignment=TA_CENTER),
    "chip_ok":   E("chok",     fontSize=8,  fontName="Helvetica-Bold",   textColor=VERDE,     alignment=TA_CENTER),
    "chip_err":  E("cherr",    fontSize=8,  fontName="Helvetica-Bold",   textColor=ROJO,      alignment=TA_CENTER),
    "chip_warn": E("chwrn",    fontSize=8,  fontName="Helvetica-Bold",   textColor=AMARILLO,  alignment=TA_CENTER),
    "chip_rev":  E("chrev",    fontSize=8,  fontName="Helvetica-Bold",   textColor=AZUL_CIAN, alignment=TA_CENTER),
    "derecha":   E("der",      fontSize=8,  fontName="Helvetica",        textColor=GRIS_TXT,  alignment=TA_RIGHT),
}


# ── Helpers de tabla ───────────────────────────────────────────────────────────
def ts_dark_header(col_widths=None):
    return TableStyle([
        ("BACKGROUND",    (0,0), (-1,0), AZUL_MED),
        ("TEXTCOLOR",     (0,0), (-1,0), AZUL_CIAN),
        ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 8),
        ("ROWBACKGROUNDS",(0,1), (-1,-1), [BLANCO, GRIS_FOND]),
        ("GRID",          (0,0), (-1,-1), 0.3, GRIS_BOR),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("LEFTPADDING",   (0,0), (-1,-1), 7),
        ("RIGHTPADDING",  (0,0), (-1,-1), 7),
        ("TOPPADDING",    (0,0), (-1,-1), 5),
        ("BOTTOMPADDING", (0,0), (-1,-1), 5),
    ])


def chip_estado(estado: str) -> Paragraph:
    mapa = {
        "aprobado":        ("✓ APROBADO",  ST["chip_ok"]),
        "rechazado":       ("✕ RECHAZADO", ST["chip_err"]),
        "en_espera":       ("⏳ EN ESPERA", ST["chip_warn"]),
        "revision_manual": ("🔍 REVISIÓN",  ST["chip_rev"]),
    }
    txt, st = mapa.get(estado, (estado.upper(), ST["celda"]))
    return Paragraph(txt, st)


def fmt_fecha(val) -> str:
    if not val:
        return "—"
    try:
        if hasattr(val, 'strftime'):
            return val.strftime("%d/%m/%y %H:%M")
        return str(val)[:16].replace("T", " ")
    except:
        return str(val)[:16]


def fmt_usd(n) -> str:
    try:
        return f"${int(n):,}".replace(",", ".")
    except:
        return "—"


# ── Datos desde DB ─────────────────────────────────────────────────────────────
def obtener_datos() -> dict:
    try:
        import db_manager
        resumen   = db_manager.obtener_resumen()
        informes  = db_manager.obtener_informes_recientes(limite=30)
        alertas   = db_manager.obtener_alertas_abiertas()

        # ROI
        rechazados = resumen.get("rechazados", 0)
        ncr        = resumen.get("informes_con_ncr", 0)
        total      = resumen.get("total", 0)
        costo_hora = float(os.getenv("COSTO_HORA_USD", "2500"))
        horas_rech = float(os.getenv("HORAS_POR_RECHAZO", "8"))
        costo_ncr  = float(os.getenv("COSTO_NCR_USD", "15000"))
        horas_insp = float(os.getenv("HORAS_INSPECTOR_USD", "4"))

        roi = {
            "rechazos": rechazados * horas_rech * costo_hora,
            "ncr":      ncr * costo_ncr,
            "inspector":total * horas_insp * (costo_hora / 10),
        }
        roi["total"] = roi["rechazos"] + roi["ncr"] + roi["inspector"]

        return {
            "resumen":  resumen,
            "informes": informes,
            "alertas":  alertas,
            "roi":      roi,
        }
    except Exception as e:
        log.error("Error obteniendo datos: %s", e)
        return {"resumen": {}, "informes": [], "alertas": [], "roi": {}}


# ── Traducciones ───────────────────────────────────────────────────────────────
_LABELS = {
    "es": {
        "title": "SISTEMA SQA", "generated": "Reporte generado el",
        "summary": "Resumen Ejecutivo", "inspections": "Inspecciones",
        "approved": "Aprobados", "rejected": "Rechazados", "pending": "Pendientes",
        "score": "Score Promedio", "savings": "Ahorro Estimado",
        "recent": "Informes Recientes", "alerts": "Alertas Abiertas",
        "col_num": "N° OC", "col_provider": "Proveedor", "col_type": "Tipo",
        "col_date": "Fecha", "col_score": "Score", "col_status": "Estado",
        "no_data": "Sin datos disponibles", "page": "Página",
        "roi_title": "ROI — Valor Generado por IA",
        "roi_rejected": "Rechazos Detectados", "roi_ncr": "NCRs Gestionadas",
        "roi_hours": "Horas Inspector", "roi_total": "Valor Total Estimado",
        "footer": "SQA AI-Driven · Generado automáticamente",
        "status_approved": "APROBADO", "status_rejected": "RECHAZADO",
        "status_pending": "EN ESPERA", "status_review": "REVISIÓN",
    },
    "en": {
        "title": "SQA SYSTEM", "generated": "Report generated on",
        "summary": "Executive Summary", "inspections": "Inspections",
        "approved": "Approved", "rejected": "Rejected", "pending": "Pending",
        "score": "Average Score", "savings": "Estimated Savings",
        "recent": "Recent Reports", "alerts": "Open Alerts",
        "col_num": "OC No.", "col_provider": "Supplier", "col_type": "Type",
        "col_date": "Date", "col_score": "Score", "col_status": "Status",
        "no_data": "No data available", "page": "Page",
        "roi_title": "ROI — Value Generated by AI",
        "roi_rejected": "Detected Rejections", "roi_ncr": "Managed NCRs",
        "roi_hours": "Inspector Hours", "roi_total": "Total Estimated Value",
        "footer": "SQA AI-Driven · Automatically generated",
        "status_approved": "APPROVED", "status_rejected": "REJECTED",
        "status_pending": "PENDING", "status_review": "REVIEW",
    }
}

def chip_estado_lang(estado: str, L: dict) -> "Paragraph":
    mapa = {
        "aprobado":        (L["status_approved"],  ST["chip_ok"]),
        "rechazado":       (L["status_rejected"],  ST["chip_err"]),
        "en_espera":       (L["status_pending"],   ST["chip_warn"]),
        "revision_manual": (L["status_review"],    ST["chip_rev"]),
    }
    txt, st = mapa.get(estado, (estado.upper(), ST["celda"]))
    return Paragraph(txt, st)


# ── Constructor del reporte ────────────────────────────────────────────────────
def generar_reporte(output_dir: str = "./reportes", lang: str = "es") -> str:
    L = _LABELS.get(lang, _LABELS["es"])
    pathlib.Path(output_dir).mkdir(parents=True, exist_ok=True)
    fecha_str  = datetime.now().strftime("%Y%m%d_%H%M")
    output     = f"{output_dir}/SQA_Report_{fecha_str}.pdf"

    doc = SimpleDocTemplate(
        output, pagesize=A4,
        leftMargin=2*cm, rightMargin=2*cm,
        topMargin=1.5*cm, bottomMargin=1.5*cm,
        title=f"Reporte Ejecutivo SQA AI-Driven — {datetime.now().strftime('%d/%m/%Y')}",
        author="SQA AI-Driven · SQA Ingenieros",
    )

    datos   = obtener_datos()
    resumen = datos["resumen"]
    informes= datos["informes"]
    alertas = datos["alertas"]
    roi     = datos["roi"]
    story   = []

    if lang == 'en':
        import calendar
        now = datetime.now()
        fecha_reporte = now.strftime(f"%B {now.day}, %Y · %H:%M hrs")
    else:
        fecha_reporte = datetime.now().strftime("%d de %B de %Y · %H:%M hrs").capitalize()

    # ── PORTADA ──────────────────────────────────────────────────────────────
    portada = Table([[
        Paragraph(L["title"], ST["titulo"]),
        Paragraph(f"{L['generated']}<br/>{fecha_reporte}", ST["derecha"]),
    ]], colWidths=[12*cm, 5*cm])
    portada.setStyle(TableStyle([
        ("BACKGROUND",   (0,0), (-1,-1), AZUL_OSC),
        ("LEFTPADDING",  (0,0), (-1,-1), 16),
        ("RIGHTPADDING", (0,0), (-1,-1), 16),
        ("TOPPADDING",   (0,0), (-1,-1), 20),
        ("BOTTOMPADDING",(0,0), (-1,-1), 20),
        ("VALIGN",       (0,0), (-1,-1), "MIDDLE"),
    ]))
    story.append(portada)

    # Línea decorativa
    story.append(Table([[""]], colWidths=[17*cm],
        style=TableStyle([("BACKGROUND",(0,0),(-1,-1), AZUL_ACE),
                           ("TOPPADDING",(0,0),(-1,-1),3),
                           ("BOTTOMPADDING",(0,0),(-1,-1),3)])))

    # Subtítulo
    sub_data = [[
        Paragraph("AI-DRIVEN INSPECTION CONTROL · SQA INGENIEROS CONSULTORES", ST["subtitulo"]),
        Paragraph("SQA AI-Driven v3", E("conf", fontSize=8, fontName="Helvetica-Bold",
                                    textColor=AZUL_CIAN, alignment=TA_RIGHT)),
    ]]
    sub_t = Table(sub_data, colWidths=[12*cm, 5*cm])
    sub_t.setStyle(TableStyle([
        ("BACKGROUND",   (0,0), (-1,-1), AZUL_MED),
        ("LEFTPADDING",  (0,0), (-1,-1), 16),
        ("RIGHTPADDING", (0,0), (-1,-1), 16),
        ("TOPPADDING",   (0,0), (-1,-1), 8),
        ("BOTTOMPADDING",(0,0), (-1,-1), 8),
    ]))
    story.append(sub_t)
    story.append(Spacer(1, 16))

    # ── KPIs ─────────────────────────────────────────────────────────────────
    story.append(Paragraph(f"1. {L['summary'].upper()}", ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    total      = resumen.get("total", 0)
    aprobados  = resumen.get("aprobados", 0)
    rechazados = resumen.get("rechazados", 0)
    en_espera  = resumen.get("en_espera", 0)
    revision   = resumen.get("revision", 0)
    al_abiertas= resumen.get("alertas_abiertas", 0)
    con_ncr    = resumen.get("informes_con_ncr", 0)
    tasa_aprob = f"{aprobados/total*100:.0f}%" if total else "—"

    def kpi_cell(valor, label, sublabel, color_bg):
        inner = Table([
            [Paragraph(str(valor), ST["kpi_val"])],
            [Paragraph(label,      ST["kpi_lbl"])],
            [Paragraph(sublabel,   ST["kpi_sub"])],
        ], colWidths=[3.2*cm])
        inner.setStyle(TableStyle([
            ("BACKGROUND",   (0,0), (-1,-1), color_bg),
            ("TOPPADDING",   (0,0), (-1,-1), 12),
            ("BOTTOMPADDING",(0,0), (-1,-1), 12),
            ("LEFTPADDING",  (0,0), (-1,-1), 4),
            ("RIGHTPADDING", (0,0), (-1,-1), 4),
            ("ROUNDEDCORNERS", (0,0), (-1,-1), [4,4,4,4]),
        ]))
        return inner

    _total_lbl   = "TOTAL" if lang=="en" else "TOTAL PROCESADOS"
    _approv_sub  = "no observations" if lang=="en" else "sin observaciones"
    _reject_sub  = "require action" if lang=="en" else "requieren acción"
    _alerts_lbl  = "OPEN ALERTS" if lang=="en" else "ALERTAS ABIERTAS"
    _alerts_sub  = "punch list" if lang=="en" else "en punch list"
    _ncr_sub     = "non-conformances" if lang=="en" else "no conformidades"

    kpis = Table([[
        kpi_cell(total,      _total_lbl,         "in system",        AZUL_MED),
        kpi_cell(aprobados,  L["approved"].upper(), _approv_sub,       colors.HexColor("#064e3b")),
        kpi_cell(rechazados, L["rejected"].upper(), _reject_sub,       colors.HexColor("#7f1d1d")),
        kpi_cell(al_abiertas,_alerts_lbl,         _alerts_sub,        colors.HexColor("#78350f")),
        kpi_cell(con_ncr,    "WITH NCR" if lang=="en" else "CON NCR", _ncr_sub, colors.HexColor("#4c1d95")),
    ]], colWidths=[3.3*cm]*5)
    kpis.setStyle(TableStyle([
        ("LEFTPADDING",  (0,0), (-1,-1), 3),
        ("RIGHTPADDING", (0,0), (-1,-1), 3),
        ("VALIGN",       (0,0), (-1,-1), "TOP"),
    ]))
    story.append(kpis)
    story.append(Spacer(1, 10))

    # Approval rate text
    if lang == "en":
        story.append(Paragraph(
            f"Approval rate: <b>{tasa_aprob}</b> · "
            f"Pending: <b>{en_espera}</b> · Manual review: <b>{revision}</b>",
            ST["normal"]
        ))
    else:
        story.append(Paragraph(
            f"Tasa de aprobación del período: <b>{tasa_aprob}</b> · "
            f"En espera: <b>{en_espera}</b> · Revisión manual: <b>{revision}</b>",
            ST["normal"]
        ))
    story.append(Spacer(1, 16))

    # ── ROI ───────────────────────────────────────────────────────────────────
    _roi_title = "2. SYSTEM-GENERATED VALUE (ESTIMATED ROI)" if lang=="en" else "2. VALOR GENERADO POR EL SISTEMA (ROI ESTIMADO)"
    story.append(Paragraph(_roi_title, ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    if lang == "en":
        roi_data = [
            [Paragraph("ITEM", ST["celda_w"]),
             Paragraph("CALCULATION", ST["celda_w"]),
             Paragraph("ESTIMATED VALUE (USD)", ST["celda_w"])],
            [Paragraph("Rejections detected on time", ST["celda"]),
             Paragraph(f"{rechazados} rejections x downtime hours avoided", ST["celda"]),
             Paragraph(fmt_usd(roi.get("rechazos",0)), ST["celda_b"])],
            [Paragraph("NCRs managed proactively", ST["celda"]),
             Paragraph(f"{con_ncr} NCR reports x penalty cost", ST["celda"]),
             Paragraph(fmt_usd(roi.get("ncr",0)), ST["celda_b"])],
            [Paragraph("Manual audit hours saved", ST["celda"]),
             Paragraph(f"{total} reports x inspector hours", ST["celda"]),
             Paragraph(fmt_usd(roi.get("inspector",0)), ST["celda_b"])],
            [Paragraph("TOTAL ESTIMATED ROI", ST["celda_w"]),
             Paragraph("", ST["celda"]),
             Paragraph(fmt_usd(roi.get("total",0)), ST["celda_w"])],
        ]
    else:
        roi_data = [
        [Paragraph("CONCEPTO", ST["celda_w"]),
         Paragraph("CÁLCULO", ST["celda_w"]),
         Paragraph("VALOR ESTIMADO (USD)", ST["celda_w"])],
        [Paragraph("Rechazos detectados a tiempo", ST["celda"]),
         Paragraph(f"{rechazados} rechazos × horas parada evitadas", ST["celda"]),
         Paragraph(fmt_usd(roi.get("rechazos",0)), ST["celda_b"])],
        [Paragraph("NCRs gestionadas oportunamente", ST["celda"]),
         Paragraph(f"{con_ncr} informes con NCR × costo penalidad", ST["celda"]),
         Paragraph(fmt_usd(roi.get("ncr",0)), ST["celda_b"])],
        [Paragraph("Horas de auditoría manual ahorradas", ST["celda"]),
         Paragraph(f"{total} informes × horas inspector", ST["celda"]),
         Paragraph(fmt_usd(roi.get("inspector",0)), ST["celda_b"])],
        [Paragraph("TOTAL ROI ESTIMADO", ST["celda_w"]),
         Paragraph("", ST["celda"]),
         Paragraph(fmt_usd(roi.get("total",0)), ST["celda_w"])],
    ]
    roi_t = Table(roi_data, colWidths=[6*cm, 7*cm, 4*cm])
    roi_t.setStyle(TableStyle([
        ("BACKGROUND",    (0,0), (-1,0), AZUL_MED),
        ("BACKGROUND",    (0,4), (-1,4), VERDE_OSC),
        ("ROWBACKGROUNDS",(0,1), (-1,3), [BLANCO, GRIS_FOND]),
        ("GRID",          (0,0), (-1,-1), 0.3, GRIS_BOR),
        ("FONTSIZE",      (0,0), (-1,-1), 8),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("LEFTPADDING",   (0,0), (-1,-1), 8),
        ("RIGHTPADDING",  (0,0), (-1,-1), 8),
        ("TOPPADDING",    (0,0), (-1,-1), 6),
        ("BOTTOMPADDING", (0,0), (-1,-1), 6),
        ("ALIGN",         (2,0), (2,-1), "RIGHT"),
    ]))
    story.append(roi_t)
    story.append(Paragraph(
        "* Valores estimados conservadores basados en parámetros configurables del sistema.",
        E("nota", fontSize=7, fontName="Helvetica", textColor=GRIS_TXT, spaceBefore=4)
    ))
    story.append(Spacer(1, 16))

    # ── MCP INTEGRATION ──────────────────────────────────────────────────────
    story.append(Paragraph("3. INTELIGENCIA ARTIFICIAL — MCP INTEGRATION", ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    # Stats de agentes desde MongoDB
    ncr_auto = 0
    decisiones_total = 0
    tokens_total = 0
    try:
        from pymongo import MongoClient
        mongo_uri = os.getenv("MONGO_URI", "")
        if mongo_uri:
            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=3000)
            db = client[os.getenv("MONGO_DB", "sqa_agents")]
            decisiones_total = db.agent_decisions.count_documents({})
            ncr_auto = db.ncr_logs.count_documents({})
            agg = list(db.agent_decisions.aggregate([{"$group": {"_id": None, "tokens": {"$sum": "$tokens_usados"}}}]))
            tokens_total = agg[0]["tokens"] if agg else 0
            client.close()
    except Exception:
        pass

    mcp_data = [
        [Paragraph("COMPONENTE IA", ST["celda_w"]),
         Paragraph("TECNOLOGÍA", ST["celda_w"]),
         Paragraph("FUNCIÓN", ST["celda_w"]),
         Paragraph("MÉTRICA", ST["celda_w"])],
        [Paragraph("Agente SQS", ST["celda_b"]),
         Paragraph("Gemini 2.0 Flash", ST["celda"]),
         Paragraph("Clasificación técnica + validación normativa", ST["celda"]),
         Paragraph(f"{decisiones_total} decisiones", ST["celda_b"])],
        [Paragraph("MCP Elastic", ST["celda_b"]),
         Paragraph("Elasticsearch 9.4", ST["celda"]),
         Paragraph("Normativas ASME/AWS/API en tiempo real (14 indexadas)", ST["celda"]),
         Paragraph("Consulta dinámica", ST["celda_b"])],
        [Paragraph("MCP MongoDB", ST["celda_b"]),
         Paragraph("MongoDB Atlas", ST["celda"]),
         Paragraph("Auditoría completa de decisiones de agentes IA", ST["celda"]),
         Paragraph(f"{tokens_total:,} tokens", ST["celda_b"])],
        [Paragraph("NCR Automática", ST["celda_b"]),
         Paragraph("ReportLab + GCS", ST["celda"]),
         Paragraph("Generación automática de PDF NCR en rechazo", ST["celda"]),
         Paragraph(f"{ncr_auto} NCRs auto", ST["celda_b"])],
    ]
    mcp_t = Table(mcp_data, colWidths=[3*cm, 3.5*cm, 7*cm, 3.5*cm])
    mcp_t.setStyle(ts_dark_header())
    story.append(mcp_t)
    story.append(Spacer(1, 16))

    # ── SCORE PROVEEDORES ────────────────────────────────────────────────────
    _sec4 = "4. QUALITY SCORE — SUPPLIERS" if lang=="en" else "4. SCORE DE CALIDAD — PROVEEDORES"
    story.append(Paragraph(_sec4, ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    try:
        from score_proveedor import ranking_proveedores
        ranking = ranking_proveedores(dias_historial=90, limite=10)
    except Exception:
        ranking = []

    if ranking:
        score_data = [
            [Paragraph("#", ST["celda_w"]),
             Paragraph("PROVEEDOR", ST["celda_w"]),
             Paragraph("SCORE", ST["celda_w"]),
             Paragraph("NIVEL", ST["celda_w"]),
             Paragraph("INSPECCIONES", ST["celda_w"]),
             Paragraph("APROBADOS", ST["celda_w"]),
             Paragraph("RECHAZADOS", ST["celda_w"]),
             Paragraph("TASA", ST["celda_w"])],
        ]
        for i, p in enumerate(ranking, 1):
            nivel = p.get("nivel", "—")
            st_nivel = ST["chip_ok"] if nivel=="EXCELENTE" else ST["chip_warn"] if nivel=="BUENO" else ST["chip_err"] if nivel=="CRÍTICO" else ST["celda"]
            score_data.append([
                Paragraph(str(i), ST["celda"]),
                Paragraph((p.get("proveedor","—") or "—")[:28], ST["celda_b"]),
                Paragraph(str(p.get("score","—")), ST["celda_b"]),
                Paragraph(f"{p.get('emoji','')} {nivel}", st_nivel),
                Paragraph(str(p.get("total_inspecciones",0)), ST["celda"]),
                Paragraph(str(p.get("aprobados",0)), ST["celda"]),
                Paragraph(str(p.get("rechazados",0)), ST["celda"]),
                Paragraph(f"{p.get('tasa_aprobacion_pct',0)}%", ST["celda"]),
            ])
        score_t = Table(score_data, colWidths=[0.7*cm, 4.5*cm, 1.5*cm, 2.2*cm, 2*cm, 1.8*cm, 2*cm, 1.4*cm])
        score_t.setStyle(ts_dark_header())
        story.append(score_t)
    else:
        story.append(Paragraph("Sin datos de proveedores disponibles para el período.", ST["normal"]))
    story.append(Spacer(1, 16))


    # ── MCP INTEGRATION ──────────────────────────────────────────────────────
    story.append(Paragraph("3. INTELIGENCIA ARTIFICIAL — MCP INTEGRATION", ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    ncr_auto = 0
    decisiones_total = 0
    tokens_total = 0
    try:
        from pymongo import MongoClient
        mongo_uri = os.getenv("MONGO_URI", "")
        if mongo_uri:
            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=3000)
            db = client[os.getenv("MONGO_DB", "sqa_agents")]
            decisiones_total = db.agent_decisions.count_documents({})
            ncr_auto = db.ncr_logs.count_documents({})
            agg = list(db.agent_decisions.aggregate([{"$group": {"_id": None, "tokens": {"$sum": "$tokens_usados"}}}]))
            tokens_total = agg[0]["tokens"] if agg else 0
            client.close()
    except Exception:
        pass

    mcp_data = [
        [Paragraph("COMPONENTE IA", ST["celda_w"]),
         Paragraph("TECNOLOGÍA", ST["celda_w"]),
         Paragraph("FUNCIÓN", ST["celda_w"]),
         Paragraph("MÉTRICA", ST["celda_w"])],
        [Paragraph("Agente SQS", ST["celda_b"]),
         Paragraph("Gemini 2.0 Flash", ST["celda"]),
         Paragraph("Clasificación técnica + validación normativa", ST["celda"]),
         Paragraph(f"{decisiones_total} decisiones", ST["celda_b"])],
        [Paragraph("MCP Elastic", ST["celda_b"]),
         Paragraph("Elasticsearch 9.4", ST["celda"]),
         Paragraph("Normativas ASME/AWS/API en tiempo real", ST["celda"]),
         Paragraph("14 normativas", ST["celda_b"])],
        [Paragraph("MCP MongoDB", ST["celda_b"]),
         Paragraph("MongoDB Atlas", ST["celda"]),
         Paragraph("Auditoría completa de decisiones IA", ST["celda"]),
         Paragraph(f"{tokens_total:,} tokens", ST["celda_b"])],
        [Paragraph("NCR Automática", ST["celda_b"]),
         Paragraph("ReportLab + GCS", ST["celda"]),
         Paragraph("PDF NCR generado automáticamente en rechazo", ST["celda"]),
         Paragraph(f"{ncr_auto} NCRs auto", ST["celda_b"])],
    ]
    mcp_t = Table(mcp_data, colWidths=[3*cm, 3.5*cm, 7*cm, 3.5*cm])
    mcp_t.setStyle(ts_dark_header())
    story.append(mcp_t)
    story.append(Spacer(1, 16))

    # ── SCORE PROVEEDORES ────────────────────────────────────────────────────
    _sec4 = "4. QUALITY SCORE — SUPPLIERS" if lang=="en" else "4. SCORE DE CALIDAD — PROVEEDORES"
    story.append(Paragraph(_sec4, ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    try:
        from score_proveedor import ranking_proveedores
        ranking = ranking_proveedores(dias_historial=90, limite=10)
    except Exception:
        ranking = []

    if ranking:
        score_data = [[
            Paragraph("#", ST["celda_w"]),
            Paragraph("PROVEEDOR", ST["celda_w"]),
            Paragraph("SCORE", ST["celda_w"]),
            Paragraph("NIVEL", ST["celda_w"]),
            Paragraph("INSPECC.", ST["celda_w"]),
            Paragraph("APROBADOS", ST["celda_w"]),
            Paragraph("RECHAZADOS", ST["celda_w"]),
            Paragraph("TASA", ST["celda_w"]),
        ]]
        for i, p in enumerate(ranking, 1):
            nivel = p.get("nivel", "—")
            st_nivel = ST["chip_ok"] if nivel == "EXCELENTE" else ST["chip_warn"] if nivel == "BUENO" else ST["chip_err"] if nivel == "CRÍTICO" else ST["celda"]
            score_data.append([
                Paragraph(str(i), ST["celda"]),
                Paragraph((p.get("proveedor", "—") or "—")[:28], ST["celda_b"]),
                Paragraph(str(p.get("score", "—")), ST["celda_b"]),
                Paragraph(f"{p.get('emoji','')} {nivel}", st_nivel),
                Paragraph(str(p.get("total_inspecciones", 0)), ST["celda"]),
                Paragraph(str(p.get("aprobados", 0)), ST["celda"]),
                Paragraph(str(p.get("rechazados", 0)), ST["celda"]),
                Paragraph(f"{p.get('tasa_aprobacion_pct', 0)}%", ST["celda"]),
            ])
        score_t = Table(score_data, colWidths=[0.7*cm, 4.5*cm, 1.5*cm, 2.2*cm, 2*cm, 1.8*cm, 2*cm, 1.4*cm])
        score_t.setStyle(ts_dark_header())
        story.append(score_t)
    else:
        story.append(Paragraph("Sin datos de proveedores para el período.", ST["normal"]))
    story.append(Spacer(1, 16))

    # ── PUNCH LIST ────────────────────────────────────────────────────────────
    _sec5 = "5. PUNCH LIST — OPEN ALERTS" if lang=="en" else "5. PUNCH LIST — ALERTAS ABIERTAS"
    story.append(Paragraph(_sec5, ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    if alertas:
        _a_tipo = "TYPE" if lang=="en" else "TIPO"
        _a_prio = "PRIORITY" if lang=="en" else "PRIORIDAD"
        _a_msg  = "MESSAGE" if lang=="en" else "MENSAJE"
        _a_insp = "INSPECTOR"
        al_data = [[
            Paragraph("OC", ST["celda_w"]),
            Paragraph(_a_tipo, ST["celda_w"]),
            Paragraph(_a_prio, ST["celda_w"]),
            Paragraph(_a_msg, ST["celda_w"]),
            Paragraph(_a_insp, ST["celda_w"]),
            Paragraph(L["col_date"], ST["celda_w"]),
        ]]
        for a in alertas[:20]:
            tipo     = a.get("tipo", "—")
            prioridad= a.get("prioridad", "media")
            st_prior = ST["chip_err"] if prioridad == "alta" else ST["chip_warn"] if prioridad == "media" else ST["celda"]
            al_data.append([
                Paragraph(a.get("numero_oc", "—")[:20], ST["celda_b"]),
                Paragraph(tipo, ST["chip_err"] if "RECHAZO" in tipo or "NCR" in tipo or "DETENIDA" in tipo
                                else ST["chip_warn"] if "RETRASO" in tipo or "EMBALAJE" in tipo
                                else ST["chip_rev"]),
                Paragraph(prioridad.upper(), st_prior),
                Paragraph((a.get("mensaje","") or "")[:60], ST["celda"]),
                Paragraph(a.get("inspector_nombre","—") or "—", ST["celda"]),
                Paragraph(fmt_fecha(a.get("fecha_creacion")), ST["celda"]),
            ])
        al_t = Table(al_data, colWidths=[2.8*cm, 2.5*cm, 1.8*cm, 5.5*cm, 2.5*cm, 2*cm])
        al_t.setStyle(ts_dark_header())
        story.append(al_t)
        if len(alertas) > 20:
            story.append(Paragraph(f"* Se muestran 20 de {len(alertas)} alertas abiertas.", ST["pie"]))
    else:
        story.append(Table([["✓  Sin alertas abiertas al momento de generar este reporte"]],
            colWidths=[17*cm],
            style=TableStyle([
                ("BACKGROUND",(0,0),(-1,-1), colors.HexColor("#064e3b")),
                ("TEXTCOLOR", (0,0),(-1,-1), VERDE),
                ("FONTNAME",  (0,0),(-1,-1), "Helvetica-Bold"),
                ("FONTSIZE",  (0,0),(-1,-1), 9),
                ("ALIGN",     (0,0),(-1,-1), "CENTER"),
                ("TOPPADDING",(0,0),(-1,-1), 10),
                ("BOTTOMPADDING",(0,0),(-1,-1), 10),
            ])
        ))
    story.append(Spacer(1, 16))

    # ── ÚLTIMOS INFORMES ──────────────────────────────────────────────────────
    story.append(PageBreak())
    _sec6 = "6. LAST PROCESSED REPORTS" if lang=="en" else "6. ÚLTIMOS INFORMES PROCESADOS"
    story.append(Paragraph(_sec6, ST["seccion"]))
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 8))

    if informes:
        _i_alerts = "ALERTS" if lang=="en" else "ALERTAS"
        _i_conf   = "CONFIDENCE" if lang=="en" else "CONFIANZA"
        inf_data = [[
            Paragraph("OC", ST["celda_w"]),
            Paragraph(L["col_provider"], ST["celda_w"]),
            Paragraph(L["col_status"], ST["celda_w"]),
            Paragraph(_i_alerts, ST["celda_w"]),
            Paragraph(_i_conf, ST["celda_w"]),
            Paragraph("INSPECTOR", ST["celda_w"]),
            Paragraph(L["col_date"], ST["celda_w"]),
        ]]
        for inf in informes:
            flags = []
            if inf.get("alerta_ncr"):            flags.append("NCR")
            if inf.get("alerta_oc_detenida"):    flags.append("DET")
            if inf.get("alerta_retraso_gantt"):  flags.append("RET")
            if inf.get("alerta_punch_list"):     flags.append("PCH")
            conf = inf.get("confianza_gemini")
            conf_str = f"{float(conf)*100:.0f}%" if conf else "—"
            inf_data.append([
                Paragraph((inf.get("numero_oc","—") or "—")[:18], ST["celda_b"]),
                Paragraph((inf.get("proveedor","—") or "—")[:22], ST["celda"]),
                chip_estado_lang(inf.get("estado","revision_manual"), L),
                Paragraph(" ".join(flags) or "—", ST["chip_warn"] if flags else ST["celda"]),
                Paragraph(conf_str, ST["celda"]),
                Paragraph((inf.get("inspector_nombre","—") or "—")[:18], ST["celda"]),
                Paragraph(fmt_fecha(inf.get("fecha_procesado")), ST["celda"]),
            ])
        inf_t = Table(inf_data, colWidths=[3*cm, 3.5*cm, 2.2*cm, 1.8*cm, 1.5*cm, 2.8*cm, 2.3*cm])
        inf_t.setStyle(ts_dark_header())
        story.append(inf_t)
    else:
        _no_inf = "No reports processed in this period." if lang=="en" else "Sin informes procesados en el período."
        story.append(Paragraph(_no_inf, ST["normal"]))

    story.append(Spacer(1, 20))

    # ── PIE DE PÁGINA ─────────────────────────────────────────────────────────
    story.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_BOR))
    story.append(Spacer(1, 6))
    _footer = (
        f"SQA AI-Driven v3 · SQA Ingenieros Consultores · "
        f"{'Automatically generated on' if lang=='en' else 'Generado automáticamente el'} {fecha_reporte} · "
        f"Gemini 2.5 Flash + MCP Elastic + MCP MongoDB"
    )
    story.append(Paragraph(_footer, ST["pie"]))

    doc.build(story)
    log.info("Reporte generado: %s", output)
    print(f"✅ Reporte generado: {output}")
    return output


# ── Envío por email ────────────────────────────────────────────────────────────
def enviar_reporte_por_email(ruta_pdf: str):
    try:
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from email.mime.base import MIMEBase
        from email import encoders

        smtp_host = os.getenv("EMAIL_SMTP_HOST", "smtp.gmail.com")
        smtp_port = int(os.getenv("EMAIL_SMTP_PORT", "587"))
        smtp_user = os.getenv("EMAIL_SMTP_USER", "")
        smtp_pass = os.getenv("EMAIL_SMTP_PASS", "")
        destinos  = [d.strip() for d in os.getenv("EMAIL_DESTINATARIOS", "").split(",") if d.strip()]

        if not smtp_user or not smtp_pass or not destinos:
            print("⚠ Email no configurado en .env — reporte guardado solo en disco.")
            return False

        msg = MIMEMultipart()
        msg["Subject"] = f"📊 Reporte Ejecutivo SQA — {datetime.now().strftime('%d/%m/%Y')}"
        msg["From"]    = f"SQA AI-Driven <{smtp_user}>"
        msg["To"]      = ", ".join(destinos)

        msg.attach(MIMEText(f"""
        <html><body style="font-family:Arial;color:#333;">
        <h2 style="color:#0284c7;">📊 Reporte Ejecutivo SQA AI-Driven</h2>
        <p>Adjunto encontrarás el reporte ejecutivo generado el {datetime.now().strftime('%d/%m/%Y a las %H:%M hrs')}.</p>
        <p>Este reporte incluye KPIs del período, punch list de alertas abiertas,
        tabla de últimos informes procesados y métricas de ROI estimado.</p>
        <br><p style="color:#888;font-size:12px;">SQA AI-Driven · SQA Ingenieros · Mensaje automático</p>
        </body></html>
        """, "html"))

        with open(ruta_pdf, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", f"attachment; filename={pathlib.Path(ruta_pdf).name}")
            msg.attach(part)

        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, destinos, msg.as_string())

        print(f"✅ Reporte enviado por email a: {destinos}")
        return True

    except Exception as e:
        print(f"✗ Error enviando email: {e}")
        return False


# ── Endpoint Flask para descarga on-demand ─────────────────────────────────────
def registrar_endpoint(app):
    """
    Llama esto desde app.py para agregar la ruta de descarga:
        from reporte_ejecutivo import registrar_endpoint
        registrar_endpoint(app)
    """
    from flask import send_file, session, redirect, url_for

    @app.route('/api/reporte/descargar')
    def descargar_reporte():
        if session.get('usuario_rol') not in ['supervisor', 'admin', 'superadmin']:
            return redirect(url_for('login'))
        ruta = generar_reporte()
        return send_file(ruta, as_attachment=True,
                         download_name=f"SQA_Reporte_{datetime.now().strftime('%Y%m%d')}.pdf")


# ── CLI ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", action="store_true", help="Enviar por email además de guardar")
    args = parser.parse_args()

    ruta = generar_reporte()
    if args.email:
        enviar_reporte_por_email(ruta)
