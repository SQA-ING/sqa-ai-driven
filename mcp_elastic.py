"""
mcp_elastic.py — SQA AI-Driven v3
Servidor MCP que expone las normativas técnicas (ASME, AWS, API, AWWA, NCh)
como herramientas consultables por Gemini en tiempo real.

Funciona como servidor HTTP MCP compatible con el protocolo MCP 2025-11-05.
Se despliega en Cloud Run junto al sistema principal.

Uso local:
    python mcp_elastic.py          # arranca servidor en puerto 8080
    python mcp_elastic.py --seed   # indexa normativas en Elastic y arranca

Dependencias:
    pip install elasticsearch flask
"""

import os
import json
import logging
from datetime import datetime
from flask import Flask, request, jsonify
from elasticsearch import Elasticsearch
from dotenv import load_dotenv

load_dotenv(override=True)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ── Config Elastic ─────────────────────────────────────────────────────────────
ELASTIC_URL     = os.getenv("ELASTIC_URL",     "https://9ced8cabf38a49529dd538643e43148c.us-central1.gcp.cloud.es.io:443")
ELASTIC_API_KEY = os.getenv("ELASTIC_API_KEY", "WUZXQ3BKNEJUWFJKaVdCczl6WEo6dFRZbnlnSmtkZG1kbW1feW5nSzVwUQ==")
INDEX_NORMAS    = "sqa_normativas"

app_mcp = Flask(__name__)


# ── Cliente Elastic ────────────────────────────────────────────────────────────

def get_es():
    return Elasticsearch(
        ELASTIC_URL,
        api_key=ELASTIC_API_KEY,
        verify_certs=True,
    )


# ── Base de normativas (datos para indexar) ────────────────────────────────────

NORMATIVAS = [
    # ── ASME VIII ──
    {
        "id": "asme-viii-1-espesor-cilindrico",
        "norma": "ASME VIII División 1",
        "codigo": "ASME VIII-1",
        "clausula": "UG-27",
        "categoria": "recipientes_presion",
        "titulo": "Espesor mínimo pared cilíndrica",
        "descripcion": "Fórmula para calcular espesor mínimo de recipientes cilíndricos a presión interna.",
        "formula": "t = (P × R) / (S × E - 0.6 × P)",
        "variables": "P=presión diseño(psi), R=radio interior(in), S=tensión admisible(psi), E=eficiencia junta",
        "criterio_aceptacion": "Espesor medido debe ser ≥ espesor calculado + mill tolerance (12.5%)",
        "criterio_rechazo": "Espesor medido < espesor mínimo requerido → RECHAZO CRÍTICO",
        "aplica_a": ["recipientes a presión", "separadores", "intercambiadores", "drums"],
        "tags": ["espesor", "pared", "cilíndrico", "presión", "ASME", "VIII", "UG-27"]
    },
    {
        "id": "asme-viii-1-prueba-hidrostatica",
        "norma": "ASME VIII División 1",
        "codigo": "ASME VIII-1",
        "clausula": "UG-99",
        "categoria": "pruebas",
        "titulo": "Prueba hidrostática",
        "descripcion": "Requisitos para prueba hidrostática de recipientes a presión.",
        "formula": "P_prueba = 1.5 × P_diseño × (S_test / S_diseño)",
        "variables": "P_diseño=presión diseño(psi), S_test=tensión a temperatura prueba, S_diseño=tensión a temperatura diseño",
        "criterio_aceptacion": "Sin fugas, sin deformación permanente visible, presión mantenida mínimo 30 minutos",
        "criterio_rechazo": "Cualquier fuga o deformación permanente → RECHAZO CRÍTICO",
        "aplica_a": ["recipientes a presión", "tuberías", "intercambiadores"],
        "tags": ["hidrostática", "prueba", "presión", "1.5x", "UG-99", "ASME"]
    },
    {
        "id": "asme-viii-1-radiografia",
        "norma": "ASME VIII División 1",
        "codigo": "ASME VIII-1",
        "clausula": "UW-51",
        "categoria": "ensayos_no_destructivos",
        "titulo": "Radiografía de soldaduras - criterios aceptación",
        "descripcion": "Criterios de aceptación/rechazo para ensayo radiográfico de soldaduras en recipientes a presión.",
        "formula": "N/A",
        "variables": "Densidad película: 1.8-4.0, IQI sensibilidad mínima 2%",
        "criterio_aceptacion": "Sin grietas, sin falta de fusión, porosidad ≤ límites tabla UW-51, densidad 1.8-4.0",
        "criterio_rechazo": "Grietas → RECHAZO CRÍTICO. Falta penetración → RECHAZO CRÍTICO. Porosidad > límites → RECHAZO",
        "aplica_a": ["soldaduras a tope", "juntas longitudinales", "juntas circunferenciales"],
        "tags": ["radiografía", "RT", "soldadura", "UW-51", "grieta", "porosidad", "ASME", "END"]
    },
    # ── ASME IX ──
    {
        "id": "asme-ix-calificacion-soldador",
        "norma": "ASME Sección IX",
        "codigo": "ASME IX",
        "clausula": "QW-322",
        "categoria": "soldadura",
        "titulo": "Calificación y vigencia de soldadores",
        "descripcion": "Requisitos de calificación y vigencia del WQT (Welder Qualification Test) para soldadores.",
        "formula": "N/A",
        "variables": "Período vigencia: 6 meses sin soldar = recalificación requerida",
        "criterio_aceptacion": "WQT vigente, proceso y posición dentro del rango calificado, registro documentado",
        "criterio_rechazo": "WQT vencido → RECHAZO CRÍTICO. Soldador sin certificación → RECHAZO CRÍTICO",
        "aplica_a": ["soldaduras de producción", "reparaciones", "fabricación en taller"],
        "tags": ["soldador", "WQT", "calificación", "certificación", "ASME", "IX", "QW-322", "vencido"]
    },
    {
        "id": "asme-ix-wps-pqr",
        "norma": "ASME Sección IX",
        "codigo": "ASME IX",
        "clausula": "QW-200",
        "categoria": "soldadura",
        "titulo": "WPS y PQR - Procedimientos de soldadura",
        "descripcion": "Requisitos para Welding Procedure Specification (WPS) y Procedure Qualification Record (PQR).",
        "formula": "N/A",
        "variables": "WPS debe referenciar PQR aprobado. Variables esenciales no pueden cambiar sin recalificar.",
        "criterio_aceptacion": "WPS vigente y aprobado, PQR con resultados conformes, variables dentro de rango calificado",
        "criterio_rechazo": "Sin WPS aplicable → RECHAZO. Variables esenciales fuera de rango → RECHAZO CRÍTICO",
        "aplica_a": ["toda soldadura de producción ASME"],
        "tags": ["WPS", "PQR", "procedimiento", "soldadura", "calificación", "ASME", "IX"]
    },
    # ── AWS D1.1 ──
    {
        "id": "aws-d11-inspeccion-visual",
        "norma": "AWS D1.1 Structural Welding Code",
        "codigo": "AWS D1.1",
        "clausula": "Cláusula 6 - Tabla 6.1",
        "categoria": "soldadura",
        "titulo": "Criterios inspección visual soldaduras estructurales",
        "descripcion": "Criterios de aceptación y rechazo para inspección visual de soldaduras en estructuras de acero.",
        "formula": "N/A",
        "variables": "Socavado máx: 0.8mm (1/32\"). Porosidad superficial máx: 9.5mm diámetro individual.",
        "criterio_aceptacion": "Sin grietas, socavado ≤ 0.8mm, porosidad superficial ≤ 9.5mm individual, perfil correcto",
        "criterio_rechazo": "Grieta cualquier tamaño → RECHAZO CRÍTICO. Falta fusión → RECHAZO CRÍTICO. Socavado > 0.8mm → RECHAZO",
        "aplica_a": ["estructuras acero", "soportes", "vigas", "columnas", "conexiones"],
        "tags": ["AWS", "D1.1", "visual", "soldadura", "grieta", "socavado", "porosidad", "estructural"]
    },
    {
        "id": "aws-d11-radiografia",
        "norma": "AWS D1.1 Structural Welding Code",
        "codigo": "AWS D1.1",
        "clausula": "Cláusula 6 - Tabla 6.2",
        "categoria": "ensayos_no_destructivos",
        "titulo": "Criterios radiográficos soldaduras estructurales",
        "descripcion": "Criterios de aceptación RT para soldaduras de carga estática y dinámica.",
        "formula": "N/A",
        "variables": "Inclusión escoria individual máx: 2/3 espesor, ≤ 19mm longitud",
        "criterio_aceptacion": "Sin porosidad tubular, inclusiones dentro de límites tabla 6.2, sin falta de fusión",
        "criterio_rechazo": "Porosidad tubular → RECHAZO. Falta fusión → RECHAZO CRÍTICO. Grieta → RECHAZO CRÍTICO",
        "aplica_a": ["soldaduras a tope estructurales", "uniones críticas"],
        "tags": ["AWS", "D1.1", "radiografía", "RT", "inclusión", "escoria", "porosidad tubular"]
    },
    # ── ASME B31.3 ──
    {
        "id": "asme-b313-espesor-tuberia",
        "norma": "ASME B31.3 Process Piping",
        "codigo": "ASME B31.3",
        "clausula": "304.1.2",
        "categoria": "tuberias",
        "titulo": "Espesor mínimo tuberías de proceso",
        "descripcion": "Cálculo del espesor mínimo requerido para tuberías de proceso bajo presión interna.",
        "formula": "t = (P × D) / (2 × (S × E + P × Y)) + tolerancias",
        "variables": "P=presión diseño(psi), D=diámetro exterior(in), S=tensión admisible(psi), E=calidad junta, Y=coeficiente material",
        "criterio_aceptacion": "t_medido ≥ t_calculado + mill tolerance (12.5%) + corrosión allowance",
        "criterio_rechazo": "t_medido < t_mínimo → RECHAZO CRÍTICO",
        "aplica_a": ["tuberías de proceso", "líneas de pulpa", "líneas de reactivos", "vapor"],
        "tags": ["tubería", "proceso", "espesor", "B31.3", "ASME", "presión", "304.1.2"]
    },
    {
        "id": "asme-b313-prueba-presion",
        "norma": "ASME B31.3 Process Piping",
        "codigo": "ASME B31.3",
        "clausula": "345",
        "categoria": "pruebas",
        "titulo": "Prueba de presión tuberías de proceso",
        "descripcion": "Requisitos de prueba de presión para sistemas de tuberías de proceso.",
        "formula": "P_prueba = 1.5 × P_diseño (hidrostática) / 1.1 × P_diseño (neumática)",
        "variables": "Duración mínima: 10 minutos presión de prueba, inspección visual completa",
        "criterio_aceptacion": "Sin fugas, sin deformación permanente en duración especificada",
        "criterio_rechazo": "Cualquier fuga → RECHAZO CRÍTICO. No se realizó prueba → NO CONFORME",
        "aplica_a": ["sistemas de tuberías de proceso completos"],
        "tags": ["prueba", "presión", "hidrostática", "neumática", "B31.3", "ASME", "tubería", "345"]
    },
    # ── API 650 ──
    {
        "id": "api-650-espesor-virola",
        "norma": "API 650 - Welded Tanks for Oil Storage",
        "codigo": "API 650",
        "clausula": "5.6",
        "categoria": "tanques",
        "titulo": "Espesor de virola tanques atmosféricos",
        "descripcion": "Cálculo del espesor mínimo de virola para tanques de almacenamiento atmosférico.",
        "formula": "t = (2.6 × D × (H - 0.3) × G) / Sd + CA",
        "variables": "D=diámetro(m), H=altura lámina desde fondo(m), G=densidad relativa fluido, Sd=tensión diseño(MPa), CA=corrosión allowance(mm)",
        "criterio_aceptacion": "t_medido ≥ t_calculado para cada virola, mínimo absoluto 5mm",
        "criterio_rechazo": "t_medido < t_calculado → RECHAZO CRÍTICO",
        "aplica_a": ["tanques almacenamiento", "estanques reactivos", "tanques agua industrial"],
        "tags": ["API", "650", "tanque", "virola", "espesor", "almacenamiento", "atmosférico"]
    },
    {
        "id": "api-650-prueba-estanqueidad",
        "norma": "API 650 - Welded Tanks for Oil Storage",
        "codigo": "API 650",
        "clausula": "7.3",
        "categoria": "pruebas",
        "titulo": "Prueba de estanqueidad tanques",
        "descripcion": "Procedimiento de prueba de estanqueidad para tanques de almacenamiento.",
        "formula": "N/A",
        "variables": "Llenado con agua hasta capacidad máxima, duración mínima 24 horas",
        "criterio_aceptacion": "Sin fugas en fondo, virola, uniones fondo-virola ni boquillas durante 24 horas",
        "criterio_rechazo": "Cualquier fuga detectada → RECHAZO CRÍTICO. No se realizó prueba → NO CONFORME",
        "aplica_a": ["tanques de almacenamiento nuevos", "tanques reparados"],
        "tags": ["API", "650", "estanqueidad", "prueba", "fuga", "tanque", "7.3"]
    },
    # ── SNT-TC-1A ──
    {
        "id": "snt-tc1a-certificacion-inspector",
        "norma": "SNT-TC-1A - Personnel Qualification and Certification in NDT",
        "codigo": "SNT-TC-1A",
        "clausula": "Sección 8",
        "categoria": "personal",
        "titulo": "Niveles de certificación inspectores END",
        "descripcion": "Requisitos de certificación para inspectores de ensayos no destructivos.",
        "formula": "N/A",
        "variables": "Nivel I: 40h entrenamiento mínimo. Nivel II: 80h + examen. Nivel III: experiencia + examen ASNT.",
        "criterio_aceptacion": "Inspector Nivel II o III para firmar reportes END. Nivel I solo bajo supervisión.",
        "criterio_rechazo": "Reporte END firmado por Nivel I sin supervisión → RECHAZO CRÍTICO. Certificado vencido → RECHAZO",
        "aplica_a": ["RT", "UT", "PT", "MT", "VT", "todos los END"],
        "tags": ["SNT-TC-1A", "certificación", "inspector", "END", "Nivel II", "Nivel III", "NDT"]
    },
    # ── NCh ──
    {
        "id": "nch-427-aceros-estructurales",
        "norma": "NCh 427 - Aceros para uso estructural",
        "codigo": "NCh 427",
        "clausula": "4.1",
        "categoria": "materiales",
        "titulo": "Clasificación aceros estructurales chilenos",
        "descripcion": "Clasificación y propiedades mecánicas mínimas de aceros para uso estructural según norma chilena.",
        "formula": "N/A",
        "variables": "A250: fy≥250MPa, fu≥400MPa. A36: fy≥250MPa. A42: fy≥290MPa. A50: fy≥345MPa",
        "criterio_aceptacion": "Propiedades certificadas en MTR conformes con grado especificado en diseño",
        "criterio_rechazo": "MTR sin propiedades o propiedades fuera de rango → RECHAZO MAYOR. Sin trazabilidad colada → RECHAZO",
        "aplica_a": ["estructuras acero", "soportes", "vigas", "columnas"],
        "tags": ["NCh", "427", "acero", "estructural", "chileno", "fy", "fu", "MTR"]
    },
    {
        "id": "iso-10005-plan-calidad",
        "norma": "ISO 10005 - Quality Management Plans",
        "codigo": "ISO 10005",
        "clausula": "4.3",
        "categoria": "calidad",
        "titulo": "Plan de calidad e ITP",
        "descripcion": "Requisitos para planes de calidad e Inspection and Test Plans (ITP) en proyectos.",
        "formula": "N/A",
        "variables": "Hold Points: requieren aprobación inspector antes de continuar. Witness Points: inspector notificado pero puede continuar.",
        "criterio_aceptacion": "ITP firmado por inspector autorizado en todos los Hold Points. Trazabilidad documental completa.",
        "criterio_rechazo": "Hold Point no firmado → NO CONFORME MAYOR. ITP inexistente → NO CONFORME",
        "aplica_a": ["todos los proyectos EPC", "fabricación en taller", "inspección FAT"],
        "tags": ["ISO", "10005", "ITP", "plan", "calidad", "Hold Point", "Witness", "trazabilidad"]
    },
]


# ── Indexar normativas en Elastic ─────────────────────────────────────────────

def seed_normativas():
    """Indexa todas las normativas en Elasticsearch. Idempotente."""
    es = get_es()

    # Recrear índice limpio
    if es.indices.exists(index=INDEX_NORMAS):
        es.indices.delete(index=INDEX_NORMAS)
        log.info("Índice '%s' eliminado para recrear", INDEX_NORMAS)
    if not es.indices.exists(index=INDEX_NORMAS):
        es.indices.create(index=INDEX_NORMAS, body={
            "mappings": {
                "properties": {
                    "id":                  {"type": "keyword"},
                    "norma":               {"type": "text", "analyzer": "standard"},
                    "codigo":              {"type": "keyword"},
                    "clausula":            {"type": "keyword"},
                    "categoria":           {"type": "keyword"},
                    "titulo":              {"type": "text", "analyzer": "standard"},
                    "descripcion":         {"type": "text", "analyzer": "standard"},
                    "formula":             {"type": "text"},
                    "variables":           {"type": "text"},
                    "criterio_aceptacion": {"type": "text", "analyzer": "standard"},
                    "criterio_rechazo":    {"type": "text", "analyzer": "standard"},
                    "aplica_a":            {"type": "keyword"},
                    "tags":                {"type": "keyword"},
                }
            }
        })
        log.info("Índice '%s' creado", INDEX_NORMAS)

    # Indexar documentos
    for norma in NORMATIVAS:
        es.index(index=INDEX_NORMAS, id=norma["id"], document=norma)
        log.info("Indexada: %s", norma["id"])

    # Forzar refresh para que las búsquedas funcionen inmediatamente
    es.indices.refresh(index=INDEX_NORMAS)
    log.info("✅ %d normativas indexadas en Elastic", len(NORMATIVAS))
    return len(NORMATIVAS)


# ── Herramientas MCP ──────────────────────────────────────────────────────────

def tool_buscar_normativa(query: str, categoria: str = None, limite: int = 3) -> dict:
    """
    Busca normativas técnicas relevantes para una consulta.
    Usado por el agente SQS para obtener criterios de validación en tiempo real.
    """
    es = get_es()

    # Query combinada: full-text + filtro por categoría
    must = [{"multi_match": {
        "query": query,
        "fields": ["titulo^3", "descripcion^2", "criterio_aceptacion",
                   "criterio_rechazo", "tags^2", "norma^2"],
        "type": "best_fields",
        "fuzziness": "AUTO"
    }}]

    filtros = []
    if categoria:
        filtros.append({"term": {"categoria": categoria}})

    body = {
        "query": {"bool": {"must": must, "filter": filtros}},
        "size": limite
    }

    try:
        es.indices.refresh(index=INDEX_NORMAS)
        res = es.search(index=INDEX_NORMAS, body=body)
        hits = res["hits"]["hits"]
        resultados = []
        for h in hits:
            src = h["_source"]
            resultados.append({
                "norma":               src["norma"],
                "codigo":              src["codigo"],
                "clausula":            src["clausula"],
                "titulo":              src["titulo"],
                "formula":             src.get("formula", "N/A"),
                "criterio_aceptacion": src["criterio_aceptacion"],
                "criterio_rechazo":    src["criterio_rechazo"],
                "score":               round(h["_score"], 2),
            })
        return {"success": True, "resultados": resultados, "total": len(resultados)}
    except Exception as e:
        return {"success": False, "error": str(e), "resultados": []}


def tool_obtener_norma_exacta(codigo: str, clausula: str = None) -> dict:
    """
    Obtiene una norma específica por código (ej: 'ASME VIII-1') y cláusula opcional.
    """
    es = get_es()
    must = [{"term": {"codigo": codigo}}]
    if clausula:
        must.append({"term": {"clausula": clausula}})

    try:
        res = es.search(index=INDEX_NORMAS, body={"query": {"bool": {"must": must}}, "size": 5})
        hits = res["hits"]["hits"]
        if not hits:
            return {"success": False, "error": f"Norma '{codigo}' no encontrada", "resultados": []}
        return {
            "success": True,
            "resultados": [h["_source"] for h in hits],
            "total": len(hits)
        }
    except Exception as e:
        return {"success": False, "error": str(e), "resultados": []}


def tool_validar_defecto(tipo_defecto: str, norma_codigo: str) -> dict:
    """
    Dado un tipo de defecto y una norma, retorna si es CRÍTICO, MAYOR o MENOR.
    """
    query = f"{tipo_defecto} {norma_codigo} criterio rechazo defecto"
    resultado = tool_buscar_normativa(query, limite=2)

    if not resultado["success"] or not resultado["resultados"]:
        return {"success": False, "error": "No se encontró criterio aplicable"}

    norma = resultado["resultados"][0]
    rechazo = norma["criterio_rechazo"].upper()

    if "CRÍTICO" in rechazo or "CRITICO" in rechazo:
        criticidad = "CRÍTICO"
    elif "MAYOR" in rechazo:
        criticidad = "MAYOR"
    else:
        criticidad = "MENOR"

    return {
        "success":    True,
        "defecto":    tipo_defecto,
        "norma":      norma["norma"],
        "clausula":   norma["clausula"],
        "criticidad": criticidad,
        "criterio":   norma["criterio_rechazo"],
    }


# ── Servidor MCP HTTP ─────────────────────────────────────────────────────────

MCP_TOOLS = [
    {
        "name": "buscar_normativa",
        "description": "Busca normativas técnicas (ASME, AWS, API, NCh) relevantes para una consulta de inspección. Retorna criterios de aceptación y rechazo aplicables.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query":     {"type": "string",  "description": "Consulta de búsqueda, ej: 'espesor soldadura ASME VIII'"},
                "categoria": {"type": "string",  "description": "Filtro opcional: recipientes_presion, soldadura, tuberias, tanques, pruebas, personal, materiales"},
                "limite":    {"type": "integer", "description": "Número máximo de resultados (default: 3)"}
            },
            "required": ["query"]
        }
    },
    {
        "name": "obtener_norma_exacta",
        "description": "Obtiene una norma técnica específica por código. Ej: 'ASME VIII-1', 'AWS D1.1', 'API 650', 'ASME IX'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "codigo":   {"type": "string", "description": "Código de la norma, ej: 'ASME VIII-1', 'AWS D1.1'"},
                "clausula": {"type": "string", "description": "Cláusula específica opcional, ej: 'UG-99'"}
            },
            "required": ["codigo"]
        }
    },
    {
        "name": "validar_defecto",
        "description": "Dado un tipo de defecto y una norma, determina si es CRÍTICO, MAYOR o MENOR según los criterios normativos.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tipo_defecto":  {"type": "string", "description": "Tipo de defecto, ej: 'grieta transversal', 'porosidad agrupada', 'falta penetración'"},
                "norma_codigo":  {"type": "string", "description": "Código de la norma aplicable, ej: 'AWS D1.1'"}
            },
            "required": ["tipo_defecto", "norma_codigo"]
        }
    }
]


@app_mcp.route("/mcp", methods=["POST"])
def mcp_endpoint():
    """Endpoint principal del servidor MCP."""
    try:
        data = request.get_json()
        method  = data.get("method")
        params  = data.get("params", {})
        req_id  = data.get("id", 1)

        # ── Inicialización ──
        if method == "initialize":
            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "result": {
                    "protocolVersion": "2025-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "sqa-normativas-mcp",
                        "version": "1.0.0",
                        "description": "Servidor MCP de normativas técnicas SQA (ASME, AWS, API, NCh)"
                    }
                }
            })

        # ── Listar herramientas ──
        elif method == "tools/list":
            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "result": {"tools": MCP_TOOLS}
            })

        # ── Llamar herramienta ──
        elif method == "tools/call":
            tool_name = params.get("name")
            args      = params.get("arguments", {})

            if tool_name == "buscar_normativa":
                result = tool_buscar_normativa(
                    query=args["query"],
                    categoria=args.get("categoria"),
                    limite=args.get("limite", 3)
                )
            elif tool_name == "obtener_norma_exacta":
                result = tool_obtener_norma_exacta(
                    codigo=args["codigo"],
                    clausula=args.get("clausula")
                )
            elif tool_name == "validar_defecto":
                result = tool_validar_defecto(
                    tipo_defecto=args["tipo_defecto"],
                    norma_codigo=args["norma_codigo"]
                )
            else:
                return jsonify({
                    "jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32601, "message": f"Herramienta '{tool_name}' no encontrada"}
                }), 404

            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}]
                }
            })

        else:
            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": f"Método '{method}' no soportado"}
            }), 404

    except Exception as e:
        log.error("MCP error: %s", e)
        return jsonify({
            "jsonrpc": "2.0", "id": 0,
            "error": {"code": -32603, "message": str(e)}
        }), 500


@app_mcp.route("/health", methods=["GET"])
def health():
    try:
        es = get_es()
        es.info()
        count = es.count(index=INDEX_NORMAS)["count"]
        return jsonify({"status": "ok", "normativas_indexadas": count})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)

    if "--seed" in sys.argv:
        print("Indexando normativas en Elastic...")
        n = seed_normativas()
        print(f"✅ {n} normativas indexadas")

    port = int(os.getenv("PORT_MCP", 8080))
    print(f"MCP Elastic arrancando en puerto {port}")
    app_mcp.run(host="0.0.0.0", port=port, debug=False)
