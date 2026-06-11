"""
SQA MCP Server — Production
Implementa el Model Context Protocol (JSON-RPC 2.0) para:
  - /mcp/elastic  → buscar_normativa   (ASME / AWS / API / ISO)
  - /mcp/mongo    → registrar_decision (audit trail en PostgreSQL)
  - /mcp          → ambos tools en un solo endpoint (multi-tool)
"""

import os, json, logging, datetime
import psycopg2
from flask import Flask, request, jsonify
from psycopg2.pool import SimpleConnectionPool

# Elasticsearch opcional
try:
    from elasticsearch import Elasticsearch
    _ES_CLIENT = None
    def get_es():
        global _ES_CLIENT
        if _ES_CLIENT is None and os.getenv("ELASTIC_URL"):
            _ES_CLIENT = Elasticsearch(
                os.getenv("ELASTIC_URL"),
                api_key=os.getenv("ELASTIC_API_KEY"),
                verify_certs=True, request_timeout=5
            )
        return _ES_CLIENT
except ImportError:
    def get_es(): return None

# MongoDB opcional
try:
    from pymongo import MongoClient
    _MONGO_CLIENT = None
    def get_mongo():
        global _MONGO_CLIENT
        if _MONGO_CLIENT is None and os.getenv("MONGO_URI"):
            _MONGO_CLIENT = MongoClient(os.getenv("MONGO_URI"), serverSelectionTimeoutMS=4000)
        return _MONGO_CLIENT
except ImportError:
    def get_mongo(): return None

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("mcp_server")

app = Flask(__name__)

# ── DB Pool ────────────────────────────────────────────────────────────────────
_pool = None
def get_pool():
    global _pool
    if _pool is None:
        _pool = SimpleConnectionPool(
            1, 5,
            host=os.getenv("DB_HOST"),
            port=os.getenv("DB_PORT", "5432"),
            dbname=os.getenv("DB_NAME"),
            user=os.getenv("DB_USER"),
            password=os.getenv("DB_PASSWORD"),
            connect_timeout=10
        )
    return _pool

def get_conn():
    return get_pool().getconn()

def release_conn(conn):
    get_pool().putconn(conn)

# ══════════════════════════════════════════════════════════════════════════════
#  BASE DE CONOCIMIENTO — NORMATIVAS ASME / AWS / API / ISO
#  Repositorio estructurado para búsqueda semántica liviana
# ══════════════════════════════════════════════════════════════════════════════

NORMATIVAS_DB = [
    # ── AWS D1.1 — Structural Welding ─────────────────────────────────────────
    {
        "norma": "AWS D1.1:2020", "categoria": "soldadura",
        "clausula": "Clause 6.9", "titulo": "Visual Inspection Acceptance Criteria",
        "keywords": ["visual", "soldadura", "weld", "inspeccion", "porosity", "porosidad", "discontinuidad"],
        "criterio_aceptacion": "No cracks. Undercut ≤ 1/32\" (1mm). All craters filled. Weld size within +6mm/-0mm.",
        "criterio_rechazo": "Any crack. Undercut > 1mm. Incomplete fusion. Porosity clusters > 6mm diameter.",
        "formula": "N/A",
        "referencia_completa": "AWS D1.1/D1.1M:2020 Structural Welding Code — Steel, Section 6 Inspection"
    },
    {
        "norma": "AWS D1.1:2020", "categoria": "soldadura",
        "clausula": "Clause 6.12", "titulo": "Ultrasonic Testing Acceptance Criteria",
        "keywords": ["ultrasonido", "ut", "ultrasonic", "discontinuidad", "indicacion", "indicación"],
        "criterio_aceptacion": "Indications with amplitude below reference level Class D or better.",
        "criterio_rechazo": "Indications Class A, B, C exceeding allowable length per Table 6.3. Any planar defect.",
        "formula": "Rejection Level = Reference Level + 6dB (for T > 38mm)",
        "referencia_completa": "AWS D1.1/D1.1M:2020, Annex S — UT Procedures"
    },
    {
        "norma": "AWS D1.1:2020", "categoria": "soldadura",
        "clausula": "Clause 4.4", "titulo": "WPS / PQR Qualification Requirements",
        "keywords": ["wps", "pqr", "procedimiento soldadura", "calificacion", "qualification"],
        "criterio_aceptacion": "WPS qualified per essential variables. PQR test plates pass RT/UT and mechanical testing.",
        "criterio_rechazo": "WPS not qualified for base metal group, position, or heat input. PQR test results below minimums.",
        "formula": "N/A",
        "referencia_completa": "AWS D1.1/D1.1M:2020, Clause 4 — Qualification"
    },
    # ── ASME VIII Div.1 — Pressure Vessels ───────────────────────────────────
    {
        "norma": "ASME VIII Div.1:2023", "categoria": "recipientes_presion",
        "clausula": "UW-11", "titulo": "Radiographic and UT Examination of Welded Joints",
        "keywords": ["radiografia", "radiography", "rt", "presion", "pressure vessel", "recipiente"],
        "criterio_aceptacion": "Joint efficiency E=1.0 for full RT. Category A, B joints: no relevant indications per UW-51.",
        "criterio_rechazo": "Any crack, lack of fusion, incomplete penetration. Porosity aggregate > 1/4T in any 6T length.",
        "formula": "MAWP = SE / (R + 0.6t) — Cylindrical shells under internal pressure",
        "referencia_completa": "ASME BPVC Section VIII Division 1, UW-11 and UW-51"
    },
    {
        "norma": "ASME VIII Div.1:2023", "categoria": "recipientes_presion",
        "clausula": "UG-99", "titulo": "Hydrostatic Pressure Test Requirements",
        "keywords": ["hidrostatica", "hydrostatic", "prueba presion", "pressure test", "fuga", "leak"],
        "criterio_aceptacion": "Test pressure = 1.3× MAWP × (S_test/S_design). No leaks, no visible deformation after 30 min.",
        "criterio_rechazo": "Any leak at joints, nozzles, or shell. Permanent deformation. Pressure drop > 2% in 30 min.",
        "formula": "P_test = 1.3 × MAWP × (S_test / S_design)",
        "referencia_completa": "ASME BPVC VIII-1 UG-99, Standard Hydrostatic Test"
    },
    {
        "norma": "ASME VIII Div.1:2023", "categoria": "recipientes_presion",
        "clausula": "UG-45", "titulo": "Nozzle Neck Thickness Requirements",
        "keywords": ["boquilla", "nozzle", "espesor", "thickness", "refuerzo"],
        "criterio_aceptacion": "t_n ≥ t_r (required thickness per UG-27) + mill undertolerance. Area replacement per UG-37.",
        "criterio_rechazo": "Nozzle neck thinner than UG-45(a). Insufficient reinforcement area A_available < A_required.",
        "formula": "t_r = PR / (SE - 0.6P) for cylindrical nozzles",
        "referencia_completa": "ASME BPVC VIII-1 UG-45, Nozzle Neck Thickness"
    },
    # ── ASME IX — Welding Qualification ──────────────────────────────────────
    {
        "norma": "ASME IX:2023", "categoria": "soldadura",
        "clausula": "QW-200", "titulo": "Welding Procedure Specification (WPS) Requirements",
        "keywords": ["wps", "procedimiento", "asme ix", "calificacion soldador", "welder qualification"],
        "criterio_aceptacion": "All essential and supplementary essential variables documented. Supporting PQR referenced.",
        "criterio_rechazo": "Essential variable changed without re-qualification. PQR supporting data incomplete or expired.",
        "formula": "N/A",
        "referencia_completa": "ASME BPVC Section IX, QW-200 through QW-283"
    },
    # ── ASME B16.5 — Pipe Flanges ─────────────────────────────────────────────
    {
        "norma": "ASME B16.5:2017", "categoria": "tuberias_bridas",
        "clausula": "Table 2", "titulo": "Flange Facing Finish and Dimensional Requirements",
        "keywords": ["brida", "flange", "planitud", "alineacion", "desalineacion", "gasket", "empaque"],
        "criterio_aceptacion": "Raised face flatness ≤ 0.8mm over full diameter. Bolt hole alignment ≤ 1.5mm. Surface finish Ra 3.2-6.3μm for spiral wound gaskets.",
        "criterio_rechazo": "Flatness deviation > 1.5mm. Bolt holes misaligned > 3mm. Surface finish Ra < 1.6 or > 12.5μm.",
        "formula": "Bolt hole pitch tolerance = ±0.5mm on BC diameter",
        "referencia_completa": "ASME B16.5-2017 Pipe Flanges and Flanged Fittings, Tables 2 and E2"
    },
    # ── API 653 — Aboveground Storage Tanks ──────────────────────────────────
    {
        "norma": "API 653:2014", "categoria": "tanques",
        "clausula": "Section 4.4", "titulo": "Minimum Thickness for Tank Shell Courses",
        "keywords": ["tanque", "tank", "laminacion", "lamination", "espesor", "corrosion", "shell"],
        "criterio_aceptacion": "Actual thickness ≥ t_min = 2.6 H D G / S_E. Corrosion allowance must cover next inspection interval.",
        "criterio_rechazo": "Any location where actual thickness < t_minimum. Laminations larger than 50mm that affect structural integrity.",
        "formula": "t_min = 2.6 × H × D × G / (S × E) [inches]. Retirement thickness = 0.1 in (2.5mm) minimum.",
        "referencia_completa": "API Standard 653, 5th Edition, Section 4.4 — Shell Evaluation"
    },
    # ── ISO 10816-3 — Vibration ───────────────────────────────────────────────
    {
        "norma": "ISO 10816-3:2009", "categoria": "equipos_rotativos",
        "clausula": "Table 1", "titulo": "Vibration Severity Zones for Industrial Machinery",
        "keywords": ["vibracion", "vibration", "bomba", "pump", "motor", "compresor", "rms", "velocidad vibratoria"],
        "criterio_aceptacion": "Zone A (new): < 2.3 mm/s RMS. Zone B (acceptable): 2.3–4.5 mm/s RMS. Machinery >15 kW, rigid mounted.",
        "criterio_rechazo": "Zone C (alarm): 4.5–7.1 mm/s RMS — reduce load. Zone D (danger): > 7.1 mm/s RMS — shutdown required.",
        "formula": "V_rms = √(V₁² + V₂² + ... + Vₙ²) velocity [mm/s]",
        "referencia_completa": "ISO 10816-3:2009, Mechanical vibration — Part 3: Industrial machinery"
    },
    # ── SSPC-SP10 — Surface Preparation ──────────────────────────────────────
    {
        "norma": "SSPC-SP10 / NACE No.2", "categoria": "recubrimientos",
        "clausula": "Section 2", "titulo": "Near-White Metal Blast Cleaning",
        "keywords": ["pintura", "recubrimiento", "coating", "blast", "granallado", "dft", "espesor pintura", "adherencia"],
        "criterio_aceptacion": "Min 95% of each sq. inch free of all visible residues. Anchor profile 40-75μm per ASTM D4417. DFT per coating spec ±10%.",
        "criterio_rechazo": "Visible mill scale, rust, or contamination on >5% of surface. DFT < minimum specified. Holidays in holiday test.",
        "formula": "DFT_avg = Σ(readings) / n. No single reading < 80% of min spec.",
        "referencia_completa": "SSPC-SP 10/NACE No.2:2007 Near-White Metal Blast Cleaning"
    },
    # ── IEC 60947-4 — Low Voltage Switchgear ────────────────────────────────
    {
        "norma": "IEC 60947-4-1:2018", "categoria": "electrico",
        "clausula": "Clause 8.2", "titulo": "Dielectric Properties — Withstand Voltage Test",
        "keywords": ["electrico", "tablero", "switchgear", "dieléctrico", "dieléctico", "tension", "voltage", "mcc", "variador"],
        "criterio_aceptacion": "Withstand 2kV AC for 1 minute without flashover or breakdown. Leakage current < 10mA.",
        "criterio_rechazo": "Flashover, puncture, or disruptive discharge at test voltage. Leakage > 10mA. Insulation resistance < 1MΩ at 500VDC.",
        "formula": "U_test = 2 × U_n + 1000V (min 1500V) — IEC 60664-1",
        "referencia_completa": "IEC 60947-4-1:2018, Low-voltage switchgear, Part 4-1: Contactors and motor-starters"
    },
    # ── ASTM A106 / A516 — Material Certs ────────────────────────────────────
    {
        "norma": "ASTM A106 Gr.B / A516 Gr.70", "categoria": "materiales",
        "clausula": "Section 9", "titulo": "Certification and Material Test Reports (MTR)",
        "keywords": ["mtr", "certificado material", "material certificate", "trazabilidad", "traceability", "heat", "colada"],
        "criterio_aceptacion": "MTR heat number matches material marking. Chemical and mechanical properties meet Grade requirements. CMTR signed by mill.",
        "criterio_rechazo": "Missing or illegible heat number. Properties outside Grade limits. Third-party CMTR without original mill cert.",
        "formula": "UTS_min(A106 Gr.B) = 415 MPa. YS_min = 240 MPa. Elongation ≥ 22%",
        "referencia_completa": "ASTM A106/A106M Standard Spec for Seamless Carbon Steel Pipe"
    },
    # ── ISO 5817 — Welding Quality Levels ────────────────────────────────────
    {
        "norma": "ISO 5817:2014", "categoria": "soldadura",
        "clausula": "Table 1", "titulo": "Quality Levels for Imperfections in Steel Welds",
        "keywords": ["iso 5817", "nivel calidad", "quality level", "imperfeccion", "mordedura", "socavadura", "undercut"],
        "criterio_aceptacion": "Level B (strict): undercut h ≤ 0.5mm, no cracks, no lack of fusion. Level C: undercut h ≤ 1mm.",
        "criterio_rechazo": "Level D exceeded: undercut > 1.5mm, cracks of any size, incomplete fusion, burn-through.",
        "formula": "h_undercut ≤ 0.5mm (Level B) / ≤ 1mm (Level C) / ≤ 1.5mm (Level D)",
        "referencia_completa": "ISO 5817:2014 Welding — Arc-welded joints — Guidance on quality levels"
    },
]


def _search_normativas(query: str, categoria: str = None, limite: int = 3) -> list:
    """Búsqueda por keywords en la base de normativas."""
    q = query.lower()
    scored = []
    for n in NORMATIVAS_DB:
        if categoria and n["categoria"] != categoria:
            continue
        score = 0
        for kw in n["keywords"]:
            if kw in q:
                score += 3
        # Also check norma name and titulo
        if any(w in n["norma"].lower() for w in q.split()):
            score += 5
        if any(w in n["titulo"].lower() for w in q.split() if len(w) > 3):
            score += 2
        if score > 0:
            scored.append((score, n))
    scored.sort(key=lambda x: -x[0])
    return [n for _, n in scored[:limite]]


# ══════════════════════════════════════════════════════════════════════════════
#  MCP TOOLS HANDLERS
# ══════════════════════════════════════════════════════════════════════════════

def tool_buscar_normativa(args: dict) -> dict:
    query     = args.get("query", "")
    categoria = args.get("categoria")
    limite    = int(args.get("limite", 3))

    # Intentar Elasticsearch primero
    es = get_es()
    if es:
        try:
            resp = es.search(index="normativas_sqa", query={
                "multi_match": {"query": query, "fields": ["titulo^3","criterio_aceptacion","criterio_rechazo","keywords"]}
            }, size=limite)
            hits = [h["_source"] for h in resp["hits"]["hits"]]
            if hits:
                return {"success": True, "resultados": hits, "total": len(hits), "fuente": "Elasticsearch Cloud"}
        except Exception as e:
            log.warning("Elasticsearch no disponible: %s — usando DB local", e)

    # Fallback: DB local de normativas
    resultados = _search_normativas(query, categoria, limite)
    if not resultados:
        return {"success": True, "resultados": [], "mensaje": "No se encontraron normativas para la consulta."}
    return {"success": True, "resultados": resultados, "total": len(resultados), "fuente": "SQA Normativas DB v2.0 — ASME/AWS/API/ISO/IEC"}


def tool_registrar_decision(args: dict) -> dict:
    doc = {
        "agente":             args.get("agente", "SQS"),
        "accion":             args.get("accion"),
        "informe_id":         args.get("informe_id"),
        "confianza":          args.get("confianza"),
        "normas_consultadas": args.get("normas_consultadas", []),
        "duracion_ms":        args.get("duracion_ms"),
        "timestamp":          datetime.datetime.utcnow().isoformat(),
        "entrada_resumen":    str(args.get("entrada", {}))[:500],
        "salida_resumen":     str(args.get("salida", {}))[:500],
    }

    # Intentar MongoDB primero
    mongo = get_mongo()
    if mongo:
        try:
            db_name = os.getenv("MONGO_DB", "sqa_agents")
            mongo[db_name]["decisiones_agentes"].insert_one(doc)
            return {"success": True, "mensaje": "Decisión registrada en MongoDB", "backend": "mongodb"}
        except Exception as e:
            log.warning("MongoDB no disponible: %s — usando PostgreSQL", e)

    # Fallback: PostgreSQL audit_log
    conn = None
    try:
        conn = get_conn()
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO audit_log (usuario_id, accion, entidad, entidad_id, detalle, ip_address)
                VALUES (%s, 'MCP_DECISION', %s, %s, %s, 'mcp-server')
            """, (None, "agente_" + doc["agente"].lower(), doc["informe_id"],
                  json.dumps(doc, default=str)))
            conn.commit()
        return {"success": True, "mensaje": "Decisión registrada en PostgreSQL audit_log", "backend": "postgresql"}
    except Exception as e:
        if conn: conn.rollback()
        log.error("registrar_decision error: %s", e)
        return {"success": False, "error": str(e)}
    finally:
        if conn: release_conn(conn)


# ── Tool manifest (MCP protocol) ─────────────────────────────────────────────
TOOLS_MANIFEST = {
    "tools": [
        {
            "name": "buscar_normativa",
            "description": "Busca criterios técnicos en normativas ASME, AWS, API, ISO, IEC para inspecciones de calidad en proyectos mineros EPC.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query":     {"type": "string", "description": "Término de búsqueda (ej: 'soldadura porosidad', 'prueba hidrostática', 'vibraciones bomba')"},
                    "categoria": {"type": "string", "description": "Filtro opcional: soldadura, recipientes_presion, tuberias_bridas, tanques, equipos_rotativos, recubrimientos, electrico, materiales"},
                    "limite":    {"type": "integer", "description": "Máximo de resultados (default 3)"}
                },
                "required": ["query"]
            }
        },
        {
            "name": "registrar_decision",
            "description": "Registra la decisión del agente IA en el audit trail de PostgreSQL para trazabilidad completa.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "informe_id":         {"type": "integer"},
                    "agente":             {"type": "string"},
                    "accion":             {"type": "string"},
                    "entrada":            {"type": "object"},
                    "salida":             {"type": "object"},
                    "confianza":          {"type": "number"},
                    "normas_consultadas": {"type": "array", "items": {"type": "string"}},
                    "duracion_ms":        {"type": "integer"}
                },
                "required": ["agente", "accion"]
            }
        }
    ]
}


# ══════════════════════════════════════════════════════════════════════════════
#  FLASK ROUTES — JSON-RPC 2.0
# ══════════════════════════════════════════════════════════════════════════════

def handle_mcp_request(body: dict) -> dict:
    """Dispatcher JSON-RPC 2.0 para cualquier endpoint MCP."""
    req_id  = body.get("id", 1)
    method  = body.get("method", "")
    params  = body.get("params", {})

    # ── tools/list ────────────────────────────────────────────────────────────
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": TOOLS_MANIFEST}

    # ── initialize / ping ─────────────────────────────────────────────────────
    if method in ("initialize", "ping"):
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": "2024-11-05",
            "serverInfo": {"name": "sqa-mcp-server", "version": "2.0"},
            "capabilities": {"tools": {}}
        }}

    # ── tools/call ────────────────────────────────────────────────────────────
    if method == "tools/call":
        tool_name = params.get("name")
        args      = params.get("arguments", {})

        if tool_name == "buscar_normativa":
            result = tool_buscar_normativa(args)
        elif tool_name == "registrar_decision":
            result = tool_registrar_decision(args)
        else:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32601, "message": f"Tool not found: {tool_name}"}}

        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]
        }}

    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"}}


@app.route("/mcp", methods=["POST", "GET"])
@app.route("/mcp/elastic", methods=["POST", "GET"])
@app.route("/mcp/mongo", methods=["POST", "GET"])
def mcp_endpoint():
    if request.method == "GET":
        return jsonify({"status": "ok", "server": "sqa-mcp-server", "tools": [t["name"] for t in TOOLS_MANIFEST["tools"]]})
    body = request.get_json(force=True, silent=True) or {}
    return jsonify(handle_mcp_request(body))


@app.route("/health")
def health():
    return jsonify({"status": "healthy", "normativas": len(NORMATIVAS_DB), "tools": 2})


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
