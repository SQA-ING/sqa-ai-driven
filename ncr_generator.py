"""
ncr_generator.py — SQA AI-Driven v3
Genera automáticamente el documento NCR en PDF cuando Gemini clasifica
un informe como RECHAZADO, lo sube a GCS y notifica por Slack.

Uso:
    from ncr_generator import generar_ncr_si_aplica
    generar_ncr_si_aplica(informe_id, resultado)   # llamar desde job_queue o app.py

CLI (prueba):
    python ncr_generator.py <informe_id>
"""

import os
import io
import logging
from datetime import datetime
from dotenv import load_dotenv

load_dotenv(override=True)

log = logging.getLogger(__name__)

GCS_BUCKET = os.getenv("GCS_BUCKET", "sqa-ai-driven-pdfs")


# ─────────────────────────────────────────────────────────────────────────────
# Generación del PDF NCR
# ─────────────────────────────────────────────────────────────────────────────

def _generar_pdf_ncr(datos: dict) -> bytes:
    """
    Genera el PDF de la NCR en memoria y retorna los bytes.
    datos: dict con campos del informe y defectos.
    """
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table,
        TableStyle, HRFlowable
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors
    from reportlab.lib.units import inch
    from reportlab.lib.enums import TA_CENTER, TA_LEFT

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=letter,
        leftMargin=0.85*inch, rightMargin=0.85*inch,
        topMargin=0.75*inch,  bottomMargin=0.75*inch
    )

    styles = getSampleStyleSheet()

    def s(name, **kw):
        st = styles[name].clone(name + str(abs(hash(str(kw)))))
        for k, v in kw.items(): setattr(st, k, v)
        return st

    rojo       = colors.HexColor("#b30000")
    rojo_claro = colors.HexColor("#f8d7da")
    gris_oscuro= colors.HexColor("#2c3e50")
    gris_claro = colors.HexColor("#ecf0f1")

    story = []

    # ── Encabezado ──
    story.append(Paragraph(
        "SQA INGENIEROS CONSULTORES",
        s("Title", fontSize=13, alignment=TA_CENTER, spaceAfter=2)
    ))
    story.append(Paragraph(
        "REPORTE DE NO CONFORMIDAD — NCR",
        s("Normal", fontSize=10, alignment=TA_CENTER, spaceAfter=2,
          fontName="Helvetica-Bold", textColor=rojo)
    ))
    story.append(HRFlowable(width="100%", thickness=2, color=rojo, spaceAfter=10))

    # ── Número NCR destacado ──
    ncr_num = datos.get("numero_ncr", "NCR-PENDIENTE")
    story.append(Paragraph(
        f"N° {ncr_num}",
        s("Normal", fontSize=16, alignment=TA_CENTER, fontName="Helvetica-Bold",
          textColor=rojo, spaceAfter=8)
    ))

    # ── Tabla de identificación ──
    fecha_emision = datos.get("fecha_emision", datetime.now().strftime("%d/%m/%Y"))
    id_tabla = [
        ["Código Informe Origen:", datos.get("codigo_documento", "—")],
        ["Orden de Compra:",       datos.get("numero_oc", "—")],
        ["Proyecto:",              datos.get("proyecto", "—")],
        ["Proveedor / Contratista:", datos.get("proveedor", "—")],
        ["Inspector emisor:",      datos.get("inspector_nombre", "—")],
        ["Fecha de inspección:",   str(datos.get("fecha_inspeccion", "—"))],
        ["Fecha emisión NCR:",     fecha_emision],
        ["Estado NCR:",            "ABIERTA"],
    ]
    t_id = Table(id_tabla, colWidths=[2.3*inch, 4.1*inch])
    t_id.setStyle(TableStyle([
        ("FONTNAME",   (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE",   (0, 0), (-1, -1), 8.5),
        ("BACKGROUND", (0, 0), (0, -1), gris_claro),
        ("GRID",       (0, 0), (-1, -1), 0.3, colors.HexColor("#cccccc")),
        ("LEFTPADDING",(0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN",     (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(t_id)
    story.append(Spacer(1, 12))

    # ── Descripción de no conformidades ──
    story.append(Paragraph(
        "1. DESCRIPCIÓN DE NO CONFORMIDADES DETECTADAS",
        s("Heading2", fontSize=10, spaceAfter=4)
    ))

    defectos = datos.get("defectos", [])
    if defectos:
        def_data = [["N°", "Tipo", "Descripción", "Norma / Cláusula", "Criticidad"]]
        for i, d in enumerate(defectos, 1):
            def_data.append([
                str(i),
                d.get("tipo", "—"),
                d.get("descripcion", "—")[:120],
                d.get("numero_ncr", d.get("norma", "—")),
                d.get("criticidad", "—"),
            ])
        t_def = Table(def_data, colWidths=[0.3*inch, 1.0*inch, 2.8*inch, 1.4*inch, 0.8*inch])
        t_def.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, 0), gris_oscuro),
            ("TEXTCOLOR",     (0, 0), (-1, 0), colors.white),
            ("FONTNAME",      (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE",      (0, 0), (-1, -1), 7.5),
            ("ALIGN",         (0, 0), (-1, -1), "LEFT"),
            ("VALIGN",        (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS",(0, 1), (-1, -1), [rojo_claro, colors.white]),
            ("GRID",          (0, 0), (-1, -1), 0.3, colors.HexColor("#cccccc")),
            ("LEFTPADDING",   (0, 0), (-1, -1), 4),
            ("TOPPADDING",    (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(t_def)
    else:
        story.append(Paragraph(
            datos.get("resumen_conclusion", "Ver informe de inspección adjunto."),
            s("Normal", fontSize=9, spaceAfter=4)
        ))

    story.append(Spacer(1, 10))

    # ── Resumen / Conclusión ──
    story.append(Paragraph(
        "2. RESUMEN TÉCNICO (GENERADO POR GEMINI AI)",
        s("Heading2", fontSize=10, spaceAfter=4)
    ))
    story.append(Paragraph(
        datos.get("resumen_conclusion", "Sin resumen disponible."),
        s("Normal", fontSize=9, spaceAfter=6)
    ))
    story.append(Spacer(1, 4))

    # ── Acción correctiva requerida ──
    story.append(Paragraph(
        "3. ACCIÓN CORRECTIVA REQUERIDA",
        s("Heading2", fontSize=10, spaceAfter=4)
    ))
    acciones_data = [
        ["Campo", "Detalle"],
        ["Acción requerida:", datos.get("accion_requerida", "Corregir defectos indicados y reinspeccionar.")],
        ["Responsable:", datos.get("proveedor", "Contratista")],
        ["Plazo estimado:", datos.get("plazo_correccion", "A definir con supervisor")],
        ["Próxima visita:", str(datos.get("fecha_proxima_visita", "A coordinar"))],
    ]
    t_acc = Table(acciones_data, colWidths=[1.8*inch, 4.6*inch])
    t_acc.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (-1, 0), rojo),
        ("TEXTCOLOR",     (0, 0), (-1, 0), colors.white),
        ("FONTNAME",      (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME",      (0, 1), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE",      (0, 0), (-1, -1), 8.5),
        ("BACKGROUND",    (0, 1), (0, -1), rojo_claro),
        ("GRID",          (0, 0), (-1, -1), 0.3, colors.HexColor("#cccccc")),
        ("LEFTPADDING",   (0, 0), (-1, -1), 6),
        ("TOPPADDING",    (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(t_acc)
    story.append(Spacer(1, 14))

    # ── Firmas ──
    story.append(HRFlowable(width="100%", thickness=0.5,
                            color=colors.HexColor("#cccccc"), spaceAfter=8))
    firmas = [
        ["Inspector SQA", "Supervisor Proyecto", "Representante Contratista"],
        ["\n\n___________________", "\n\n___________________", "\n\n___________________"],
        [datos.get("inspector_nombre", ""), "", ""],
        [f"Fecha: {fecha_emision}", "Fecha: ____________", "Fecha: ____________"],
    ]
    t_f = Table(firmas, colWidths=[2.1*inch, 2.1*inch, 2.1*inch])
    t_f.setStyle(TableStyle([
        ("FONTNAME",      (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",      (0, 0), (-1, -1), 8),
        ("ALIGN",         (0, 0), (-1, -1), "CENTER"),
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING",   (0, 0), (-1, -1), 4),
        ("TOPPADDING",    (0, 0), (-1, -1), 2),
    ]))
    story.append(t_f)
    story.append(Spacer(1, 8))

    # ── Footer ──
    story.append(Paragraph(
        f"Documento generado automáticamente por SQA AI-Driven · {datetime.now().strftime('%d/%m/%Y %H:%M')} · "
        f"Confianza Gemini: {datos.get('confianza_gemini', 0) * 100:.0f}%",
        s("Normal", fontSize=7, textColor=colors.HexColor("#888888"), alignment=TA_CENTER)
    ))

    doc.build(story)
    buf.seek(0)
    return buf.read()


# ─────────────────────────────────────────────────────────────────────────────
# Subida a GCS
# ─────────────────────────────────────────────────────────────────────────────

def _subir_ncr_a_gcs(pdf_bytes: bytes, numero_ncr: str) -> str | None:
    """Sube el PDF de la NCR a GCS y retorna la ruta gs://..."""
    try:
        from google.cloud import storage
        client = storage.Client()
        bucket = client.bucket(GCS_BUCKET)
        nombre = f"ncrs/{numero_ncr}.pdf"
        blob = bucket.blob(nombre)
        blob.upload_from_string(pdf_bytes, content_type="application/pdf")
        ruta = f"gs://{GCS_BUCKET}/{nombre}"
        log.info("NCR subida a GCS: %s", ruta)
        return ruta
    except Exception as e:
        log.error("Error subiendo NCR a GCS: %s", e)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Guardar ruta NCR en DB
# ─────────────────────────────────────────────────────────────────────────────

def _guardar_ncr_en_db(informe_id: int, numero_ncr: str, ruta_gcs: str):
    """Actualiza el informe con el número y ruta GCS de la NCR generada."""
    try:
        from db_manager import conectar
        conn = conectar()
        conn.autocommit = True
        cur = conn.cursor()
        # Actualizar informe con datos de NCR
        cur.execute("""
            UPDATE informes_inspeccion
            SET ncr_numero   = %s,
                ncr_gcs_path = %s,
                ncr_generada  = TRUE
            WHERE id = %s
        """, (numero_ncr, ruta_gcs, informe_id))
        # Actualizar alertas NCR con número
        cur.execute("""
            UPDATE alertas
            SET mensaje = mensaje || ' — NCR: ' || %s
            WHERE informe_id = %s AND tipo = 'NCR_ABIERTA'
        """, (numero_ncr, informe_id))
        conn.close()
        log.info("NCR registrada en DB — informe %d: %s", informe_id, numero_ncr)
    except Exception as e:
        log.warning("No se pudo guardar NCR en DB (puede que falten columnas): %s", e)
        # No es fatal — la NCR igual se generó y subió a GCS


# ─────────────────────────────────────────────────────────────────────────────
# Notificación Slack con link al PDF
# ─────────────────────────────────────────────────────────────────────────────

def _notificar_ncr_slack(datos: dict, numero_ncr: str, ruta_gcs: str):
    """Envía tarjeta Slack con el link al PDF de la NCR."""
    from notificador_slack import _enviar_webhook

    # Generar URL pública (si el bucket es público) o URL firmada
    url_pdf = ruta_gcs  # por ahora la ruta GCS; ajustar si tienes URL firmada

    payload = {
        "blocks": [
            {
                "type": "header",
                "text": {"type": "plain_text",
                         "text": f"📋 NCR Generada Automáticamente — {numero_ncr}", "emoji": True}
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*OC:*\n`{datos.get('numero_oc', '—')}`"},
                    {"type": "mrkdwn", "text": f"*Proveedor:*\n{datos.get('proveedor', '—')}"},
                    {"type": "mrkdwn", "text": f"*Proyecto:*\n{datos.get('proyecto', '—')}"},
                    {"type": "mrkdwn", "text": f"*Inspector:*\n{datos.get('inspector_nombre', '—')}"},
                ]
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn",
                         "text": f"*Defectos detectados:* {len(datos.get('defectos', []))}\n"
                                 f"_{datos.get('resumen_conclusion', '')[:200]}_"}
            },
            {"type": "divider"},
            {
                "type": "section",
                "text": {"type": "mrkdwn",
                         "text": f"📄 NCR guardada en GCS:\n`{url_pdf}`"}
            },
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn",
                     "text": f"Generada automáticamente · {datetime.now().strftime('%d/%m/%Y %H:%M')} · "
                             f"Confianza Gemini: {datos.get('confianza_gemini', 0) * 100:.0f}%"}
                ]
            }
        ]
    }
    _enviar_webhook(payload)


# ─────────────────────────────────────────────────────────────────────────────
# API principal
# ─────────────────────────────────────────────────────────────────────────────

def generar_ncr_si_aplica(informe_id: int, resultado) -> str | None:
    """
    Punto de entrada principal.
    Si el resultado es RECHAZADO, genera el PDF NCR, lo sube a GCS y notifica.
    Retorna el número de NCR generado, o None si no aplica.

    Compatible con ResultadoExtraccion (dataclass) o dict.
    """
    # Determinar estado
    if hasattr(resultado, "estado"):
        estado = resultado.estado.value if hasattr(resultado.estado, "value") else str(resultado.estado)
    else:
        estado = resultado.get("estado", "")

    if estado != "rechazado":
        log.info("Informe %d no es RECHAZADO (%s) — NCR no aplica.", informe_id, estado)
        return None

    log.info("── Generando NCR para informe %d ──", informe_id)

    # Construir datos normalizados (soporta dataclass y dict)
    def _get(obj, key, default=""):
        if hasattr(obj, key):
            val = getattr(obj, key)
            return val if val is not None else default
        return obj.get(key, default) if isinstance(obj, dict) else default

    # Número NCR: NCR-YYYY-<OC>-<ID>
    ocs = _get(resultado, "numero_oc", [])
    if isinstance(ocs, list):
        oc_str = ocs[0] if ocs else "SIN-OC"
    else:
        oc_str = str(ocs) or "SIN-OC"

    ano = datetime.now().strftime("%Y")
    numero_ncr = f"NCR-{ano}-{oc_str.replace('OC-', '')}-{informe_id:03d}"

    # Normalizar defectos
    defectos_raw = _get(resultado, "defectos", [])
    defectos = []
    for d in defectos_raw:
        if hasattr(d, "__dict__"):
            defectos.append(d.__dict__)
        elif isinstance(d, dict):
            defectos.append(d)

    datos = {
        "numero_ncr":          numero_ncr,
        "numero_oc":           oc_str,
        "codigo_documento":    _get(resultado, "codigo_documento"),
        "proyecto":            _get(resultado, "proyecto"),
        "proveedor":           _get(resultado, "proveedor"),
        "inspector_nombre":    _get(resultado, "inspector_nombre"),
        "fecha_inspeccion":    _get(resultado, "fecha_inspeccion"),
        "fecha_proxima_visita":_get(resultado, "fecha_proxima_visita"),
        "resumen_conclusion":  _get(resultado, "resumen_conclusion"),
        "recomendaciones":     _get(resultado, "recomendaciones"),
        "confianza_gemini":    _get(resultado, "confianza", 0),
        "defectos":            defectos,
        "accion_requerida":    _get(resultado, "recomendaciones",
                                    "Corregir todos los defectos indicados y solicitar reinspección."),
        "plazo_correccion":    "4 semanas (estimado según criticidad)",
        "fecha_emision":       datetime.now().strftime("%d/%m/%Y"),
    }

    # 1 — Generar PDF
    try:
        pdf_bytes = _generar_pdf_ncr(datos)
        log.info("PDF NCR generado — %d bytes", len(pdf_bytes))
    except Exception as e:
        log.error("Error generando PDF NCR: %s", e)
        return None

    # 2 — Subir a GCS
    ruta_gcs = _subir_ncr_a_gcs(pdf_bytes, numero_ncr)

    # 3 — Guardar en DB
    if ruta_gcs:
        _guardar_ncr_en_db(informe_id, numero_ncr, ruta_gcs)

    # 4 — Notificar Slack
    try:
        _notificar_ncr_slack(datos, numero_ncr, ruta_gcs or "GCS no disponible")
    except Exception as e:
        log.warning("Slack NCR falló (no es fatal): %s", e)

    log.info("✅ NCR generada: %s", numero_ncr)
    return numero_ncr


# ─────────────────────────────────────────────────────────────────────────────
# CLI de prueba — genera NCR de ejemplo con datos ficticios
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s")

    print("── Test NCR Generator ── generando PDF de prueba local...")

    datos_test = {
        "numero_ncr":       "NCR-2026-001965-TEST",
        "numero_oc":        "OC-001965",
        "codigo_documento": "UPMC21-0000-QA-QAC-TEST003",
        "proyecto":         "Expansión Planta Filtros — Proyecto Minero Norte",
        "proveedor":        "Soldaduras del Norte SpA",
        "inspector_nombre": "Carlos Henríquez M.",
        "fecha_inspeccion": "04/06/2026",
        "fecha_proxima_visita": "18/06/2026",
        "confianza_gemini": 0.97,
        "resumen_conclusion": (
            "La línea L-4501 presenta grieta transversal y falta de penetración en junta J-004, "
            "porosidad agrupada en J-007, y socavado fuera de tolerancia en J-009. "
            "Agravado por soldador con WQT vencido (ASME IX QW-322)."
        ),
        "accion_requerida": "Remoción y resoldadura de juntas J-004, J-007 y J-009. Recalificación de soldador.",
        "plazo_correccion": "4 semanas",
        "defectos": [
            {"tipo": "Grieta transversal",       "descripcion": "Grieta 12mm en junta J-004",
             "criticidad": "CRÍTICO",             "norma": "AWS D1.1 / ASME B31.3"},
            {"tipo": "Falta de penetración",     "descripcion": "Penetración incompleta en raíz J-004",
             "criticidad": "CRÍTICO",             "norma": "AWS D1.1 6.10"},
            {"tipo": "Porosidad agrupada",       "descripcion": "8 indicaciones en 50mm — junta J-007",
             "criticidad": "MAYOR",               "norma": "AWS D1.1 Tabla 6.1"},
            {"tipo": "Socavado fuera tolerancia","descripcion": "1.2mm profundidad en J-009 (límite 0.8mm)",
             "criticidad": "MAYOR",               "norma": "AWS D1.1 6.9.1"},
            {"tipo": "WQT vencido",              "descripcion": "Soldador Pedro Díaz A. — vencido 15/03/2026",
             "criticidad": "CRÍTICO",             "norma": "ASME IX QW-322"},
        ],
    }

    pdf_bytes = _generar_pdf_ncr(datos_test)
    salida = "NCR-2026-001965-TEST.pdf"
    with open(salida, "wb") as f:
        f.write(pdf_bytes)
    print(f"✅ PDF generado localmente: {salida} ({len(pdf_bytes):,} bytes)")
    print("   Revísalo antes de hacer deploy.")
