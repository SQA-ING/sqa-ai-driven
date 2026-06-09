"""
score_proveedor.py — SQA AI-Driven v3
Calcula y expone el score de calidad de cada proveedor basado en
su historial de inspecciones en la DB.

Score de 0 a 100 basado en:
  - Tasa de aprobación (50 pts)
  - Tiempo de respuesta a NCRs (20 pts)
  - Reincidencia de rechazos (20 pts)
  - Volumen de inspecciones (10 pts — más inspecciones = más confiable el score)

Uso standalone:
    python score_proveedor.py                     # imprime ranking completo
    python score_proveedor.py "Aceros Central"    # score de un proveedor específico

Uso como módulo:
    from score_proveedor import calcular_score, ranking_proveedores

Uso como Blueprint Flask (agregar a app.py):
    from score_proveedor import score_bp
    app.register_blueprint(score_bp)

    Endpoints disponibles:
        GET /api/proveedores/scores              → ranking completo
        GET /api/proveedores/<nombre>/score      → score individual
"""

import os
import sys
import logging
from datetime import datetime
from dotenv import load_dotenv

load_dotenv(override=True)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Lógica de cálculo
# ─────────────────────────────────────────────────────────────────────────────

def _db():
    from db_manager import conectar
    return conectar()


def calcular_score(proveedor: str, dias_historial: int = 90) -> dict:
    """
    Calcula el score de calidad de un proveedor en los últimos `dias_historial` días.
    Retorna dict con score, desglose y metadata.
    """
    try:
        from psycopg2.extras import RealDictCursor
        conn = _db()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # ── Totales de inspecciones ──
        cur.execute("""
            SELECT
                COUNT(*)                                            AS total,
                COUNT(*) FILTER (WHERE estado = 'aprobado')        AS aprobados,
                COUNT(*) FILTER (WHERE estado = 'rechazado')       AS rechazados,
                COUNT(*) FILTER (WHERE estado = 'en_espera')       AS en_espera,
                COUNT(*) FILTER (WHERE estado = 'revision_manual') AS revision_manual,
                COUNT(*) FILTER (WHERE alerta_ncr = TRUE)          AS con_ncr,
                AVG(confianza_gemini)                               AS confianza_promedio,
                MAX(fecha_procesado)                                AS ultima_inspeccion,
                MIN(fecha_procesado)                                AS primera_inspeccion
            FROM informes_inspeccion
            WHERE proveedor ILIKE %s
              AND fecha_procesado > NOW() - (%s || ' days')::INTERVAL
        """, (proveedor, str(dias_historial)))
        fila = cur.fetchone()
        datos = dict(fila) if fila else {}

        total = datos.get("total") or 0
        if total == 0:
            conn.close()
            return {
                "proveedor":  proveedor,
                "score":      None,
                "nivel":      "SIN_DATOS",
                "mensaje":    f"Sin inspecciones en los últimos {dias_historial} días.",
                "total":      0,
            }

        aprobados  = datos["aprobados"]  or 0
        rechazados = datos["rechazados"] or 0
        con_ncr    = datos["con_ncr"]    or 0

        # ── Tiempo promedio de cierre de NCRs ──
        cur.execute("""
            SELECT
                AVG(EXTRACT(EPOCH FROM (fecha_cierre - fecha_creacion)) / 86400)::int
                    AS dias_promedio_cierre_ncr,
                COUNT(*) FILTER (WHERE estado = 'abierta') AS ncr_abiertas,
                COUNT(*) FILTER (WHERE estado = 'cerrada') AS ncr_cerradas
            FROM alertas a
            JOIN informes_inspeccion i ON i.id = a.informe_id
            WHERE a.tipo = 'NCR_ABIERTA'
              AND i.proveedor ILIKE %s
              AND a.fecha_creacion > NOW() - INTERVAL '%s days'
        """, (proveedor, dias_historial))
        ncr_data = dict(cur.fetchone())

        # ── Reincidencia: rechazos en últimos 30 días ──
        cur.execute("""
            SELECT COUNT(*) AS rechazos_30d
            FROM informes_inspeccion
            WHERE proveedor ILIKE %s
              AND estado = 'rechazado'
              AND fecha_procesado > NOW() - INTERVAL '30 days'
        """, (proveedor,))
        rechazos_30d = cur.fetchone()["rechazos_30d"] or 0

        conn.close()

        # ── Cálculo del score ──

        # 1. Tasa de aprobación (0-50 pts)
        tasa_aprobacion = aprobados / total if total > 0 else 0
        pts_aprobacion = round(tasa_aprobacion * 50)

        # 2. Tiempo respuesta NCR (0-20 pts)
        dias_cierre = ncr_data.get("dias_promedio_cierre_ncr") or 0
        ncr_abiertas = ncr_data.get("ncr_abiertas") or 0
        if ncr_abiertas == 0 and con_ncr == 0:
            pts_ncr = 20  # sin NCRs = perfecto
        elif dias_cierre == 0:
            pts_ncr = 5   # NCRs pero sin cerrar ninguna
        elif dias_cierre <= 7:
            pts_ncr = 20
        elif dias_cierre <= 14:
            pts_ncr = 15
        elif dias_cierre <= 30:
            pts_ncr = 8
        else:
            pts_ncr = 0

        # 3. Reincidencia (0-20 pts)
        if rechazos_30d == 0:
            pts_reincidencia = 20
        elif rechazos_30d == 1:
            pts_reincidencia = 12
        elif rechazos_30d == 2:
            pts_reincidencia = 5
        else:
            pts_reincidencia = 0

        # 4. Volumen (0-10 pts — más inspecciones = dato más confiable)
        if total >= 10:
            pts_volumen = 10
        elif total >= 5:
            pts_volumen = 7
        elif total >= 2:
            pts_volumen = 4
        else:
            pts_volumen = 2

        score = pts_aprobacion + pts_ncr + pts_reincidencia + pts_volumen
        score = max(0, min(100, score))

        # Nivel
        if score >= 85:
            nivel, emoji = "EXCELENTE", "🟢"
        elif score >= 70:
            nivel, emoji = "BUENO", "🟡"
        elif score >= 50:
            nivel, emoji = "REGULAR", "🟠"
        else:
            nivel, emoji = "CRÍTICO", "🔴"

        ultima = datos["ultima_inspeccion"]
        ultima_str = ultima.strftime("%d/%m/%Y") if ultima else "—"

        return {
            "proveedor":            proveedor,
            "score":                score,
            "nivel":                nivel,
            "emoji":                emoji,
            "total_inspecciones":   total,
            "aprobados":            aprobados,
            "rechazados":           rechazados,
            "con_ncr":              con_ncr,
            "rechazos_30d":         rechazos_30d,
            "tasa_aprobacion_pct":  round(tasa_aprobacion * 100, 1),
            "dias_cierre_ncr_prom": dias_cierre,
            "ncr_abiertas":         ncr_abiertas,
            "confianza_gemini_prom":round((datos["confianza_promedio"] or 0) * 100, 1),
            "ultima_inspeccion":    ultima_str,
            "desglose_pts": {
                "aprobacion":   pts_aprobacion,
                "ncr":          pts_ncr,
                "reincidencia": pts_reincidencia,
                "volumen":      pts_volumen,
            },
            "dias_historial": dias_historial,
        }

    except Exception as e:
        log.error("Error calculando score de '%s': %s", proveedor, e)
        return {"proveedor": proveedor, "score": None, "nivel": "ERROR", "error": str(e)}


def ranking_proveedores(dias_historial: int = 90, limite: int = 20) -> list:
    """
    Retorna el ranking de todos los proveedores con inspecciones
    en los últimos `dias_historial` días, ordenado por score desc.
    """
    try:
        from psycopg2.extras import RealDictCursor
        conn = _db()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT DISTINCT proveedor
            FROM informes_inspeccion
            WHERE proveedor IS NOT NULL
              AND proveedor NOT IN ('Sin proveedor', '')
              AND fecha_procesado > NOW() - INTERVAL '%s days'
            ORDER BY proveedor
            LIMIT %s
        """, (dias_historial, limite))
        proveedores = [r["proveedor"] for r in cur.fetchall()]
        conn.close()
    except Exception as e:
        log.error("Error obteniendo proveedores: %s", e)
        return []

    ranking = []
    for prov in proveedores:
        score_data = calcular_score(prov, dias_historial)
        if score_data.get("score") is not None:
            ranking.append(score_data)

    ranking.sort(key=lambda x: x["score"], reverse=True)
    return ranking


# ─────────────────────────────────────────────────────────────────────────────
# Blueprint Flask
# ─────────────────────────────────────────────────────────────────────────────

from flask import Blueprint, jsonify, session, request
from functools import wraps

score_bp = Blueprint("score_proveedor", __name__)


def _login_req(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "usuario_id" not in session:
            return jsonify({"error": "No autenticado"}), 401
        return f(*args, **kwargs)
    return decorated


@score_bp.route("/api/proveedores/scores", methods=["GET"])
@_login_req
def api_scores_ranking():
    """
    GET /api/proveedores/scores?dias=90&limite=20
    Retorna el ranking completo de proveedores.
    """
    dias   = int(request.args.get("dias",   90))
    limite = int(request.args.get("limite", 20))
    ranking = ranking_proveedores(dias_historial=dias, limite=limite)
    return jsonify({
        "ranking":        ranking,
        "total":          len(ranking),
        "dias_historial": dias,
        "generado":       datetime.now().isoformat(),
    })


@score_bp.route("/api/proveedores/<path:proveedor>/score", methods=["GET"])
@_login_req
def api_score_individual(proveedor: str):
    """
    GET /api/proveedores/<nombre>/score?dias=90
    Score individual de un proveedor.
    """
    dias = int(request.args.get("dias", 90))
    data = calcular_score(proveedor, dias_historial=dias)
    return jsonify(data)


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s")

    if len(sys.argv) > 1:
        # Score individual
        prov = " ".join(sys.argv[1:])
        print(f"\nCalculando score de: {prov}")
        data = calcular_score(prov)
        if data.get("score") is None:
            print(f"  {data.get('mensaje', data.get('error', 'Sin datos'))}")
        else:
            print(f"\n  {data['emoji']} {data['proveedor']}")
            print(f"  Score: {data['score']}/100 — {data['nivel']}")
            print(f"  Inspecciones: {data['total_inspecciones']} | Aprobados: {data['aprobados']} | Rechazados: {data['rechazados']}")
            print(f"  Tasa aprobación: {data['tasa_aprobacion_pct']}%")
            print(f"  NCRs abiertas: {data['ncr_abiertas']} | Rechazos últimos 30d: {data['rechazos_30d']}")
            print(f"  Desglose pts: {data['desglose_pts']}")
            print(f"  Última inspección: {data['ultima_inspeccion']}")
    else:
        # Ranking completo
        print("\n── Ranking Proveedores SQA AI-Driven ──────────────────────────")
        ranking = ranking_proveedores()
        if not ranking:
            print("  Sin datos de proveedores en los últimos 90 días.")
        else:
            for i, p in enumerate(ranking, 1):
                print(f"  {i:2}. {p['emoji']} {p['score']:3}/100 — {p['proveedor']:<35} "
                      f"({p['total_inspecciones']} insp. | {p['tasa_aprobacion_pct']}% aprobados)")
        print("───────────────────────────────────────────────────────────────")
