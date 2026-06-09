"""
mcp_mongo.py — SQA AI-Driven v3
Servidor MCP que expone MongoDB como almacén de auditoría
para los agentes IA (logs de decisiones, tokens, trazabilidad).

Uso local:
    python mcp_mongo.py    # arranca servidor en puerto 8081

Dependencias:
    pip install pymongo flask
"""

import os
import json
import logging
from datetime import datetime, timezone
from flask import Flask, request, jsonify
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv(override=True)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

MONGO_URI = os.getenv("MONGO_URI", "mongodb+srv://admin_sqa:Sqa2026.@sqa-ing.ubyx1ef.mongodb.net/?appName=SQA-ING")
MONGO_DB  = os.getenv("MONGO_DB",  "sqa_agents")

app_mongo = Flask(__name__)


def get_db():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    return client[MONGO_DB]


# ── Herramientas MCP ──────────────────────────────────────────────────────────

def tool_registrar_decision(
    informe_id: int,
    agente: str,
    accion: str,
    entrada: dict,
    salida: dict,
    confianza: float = None,
    tokens_usados: int = None,
    normas_consultadas: list = None,
    duracion_ms: int = None,
) -> dict:
    """
    Registra una decisión del agente IA en MongoDB.
    Crea trazabilidad completa del razonamiento del agente.
    """
    try:
        db = get_db()
        doc = {
            "informe_id":        informe_id,
            "agente":            agente,
            "accion":            accion,
            "timestamp":         datetime.now(timezone.utc),
            "entrada":           entrada,
            "salida":            salida,
            "confianza":         confianza,
            "tokens_usados":     tokens_usados,
            "normas_consultadas": normas_consultadas or [],
            "duracion_ms":       duracion_ms,
            "version_sistema":   "SQA-AI-Driven-v3",
        }
        result = db.agent_decisions.insert_one(doc)
        return {
            "success":    True,
            "id":         str(result.inserted_id),
            "informe_id": informe_id,
            "agente":     agente,
            "accion":     accion,
        }
    except Exception as e:
        log.error("MongoDB error registrar_decision: %s", e)
        return {"success": False, "error": str(e)}


def tool_obtener_historial_agente(informe_id: int, limite: int = 10) -> dict:
    """
    Obtiene el historial completo de decisiones del agente para un informe.
    """
    try:
        db = get_db()
        docs = list(
            db.agent_decisions
            .find({"informe_id": informe_id}, {"_id": 0})
            .sort("timestamp", -1)
            .limit(limite)
        )
        # Serializar datetimes
        for d in docs:
            if isinstance(d.get("timestamp"), datetime):
                d["timestamp"] = d["timestamp"].isoformat()
        return {"success": True, "decisiones": docs, "total": len(docs)}
    except Exception as e:
        return {"success": False, "error": str(e), "decisiones": []}


def tool_registrar_ncr_log(
    informe_id: int,
    numero_ncr: str,
    defectos: list,
    normas_violadas: list,
    accion_generada: str,
) -> dict:
    """
    Registra en MongoDB el log completo de una NCR generada automáticamente.
    """
    try:
        db = get_db()
        doc = {
            "informe_id":      informe_id,
            "numero_ncr":      numero_ncr,
            "defectos":        defectos,
            "normas_violadas": normas_violadas,
            "accion_generada": accion_generada,
            "timestamp":       datetime.now(timezone.utc),
            "tipo":            "NCR_AUTOMATICA",
            "sistema":         "SQA-AI-Driven-v3",
        }
        result = db.ncr_logs.insert_one(doc)
        return {
            "success":    True,
            "id":         str(result.inserted_id),
            "numero_ncr": numero_ncr,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def tool_estadisticas_agentes(dias: int = 7) -> dict:
    """
    Retorna estadísticas de uso de los agentes IA en los últimos N días.
    Útil para el dashboard y para la demo del hackathon.
    """
    try:
        db = get_db()
        desde = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        from datetime import timedelta
        desde = desde - timedelta(days=dias)

        pipeline = [
            {"$match": {"timestamp": {"$gte": desde}}},
            {"$group": {
                "_id": "$agente",
                "total_decisiones":  {"$sum": 1},
                "confianza_promedio": {"$avg": "$confianza"},
                "tokens_totales":    {"$sum": "$tokens_usados"},
            }},
            {"$sort": {"total_decisiones": -1}}
        ]
        stats = list(db.agent_decisions.aggregate(pipeline))

        # Total NCRs generadas
        total_ncrs = db.ncr_logs.count_documents({"timestamp": {"$gte": desde}})

        return {
            "success":          True,
            "periodo_dias":     dias,
            "agentes":          stats,
            "total_ncrs_auto":  total_ncrs,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


# ── Servidor MCP HTTP ─────────────────────────────────────────────────────────

MCP_TOOLS = [
    {
        "name": "registrar_decision",
        "description": "Registra una decisión del agente IA en MongoDB para trazabilidad completa. Guarda entrada, salida, confianza y normas consultadas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "informe_id":         {"type": "integer", "description": "ID del informe procesado"},
                "agente":             {"type": "string",  "description": "Nombre del agente: 'SQS', 'ACTIVADOR', 'ORQUESTADOR'"},
                "accion":             {"type": "string",  "description": "Acción realizada: 'clasificar', 'buscar_norma', 'generar_ncr'"},
                "entrada":            {"type": "object",  "description": "Datos de entrada al agente"},
                "salida":             {"type": "object",  "description": "Resultado generado por el agente"},
                "confianza":          {"type": "number",  "description": "Confianza del modelo (0-1)"},
                "tokens_usados":      {"type": "integer", "description": "Tokens consumidos en la llamada"},
                "normas_consultadas": {"type": "array",   "description": "Lista de normas consultadas vía MCP Elastic"},
                "duracion_ms":        {"type": "integer", "description": "Duración de la operación en milisegundos"}
            },
            "required": ["informe_id", "agente", "accion", "entrada", "salida"]
        }
    },
    {
        "name": "obtener_historial_agente",
        "description": "Obtiene el historial completo de decisiones del agente para un informe específico.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "informe_id": {"type": "integer", "description": "ID del informe"},
                "limite":     {"type": "integer", "description": "Número máximo de registros (default: 10)"}
            },
            "required": ["informe_id"]
        }
    },
    {
        "name": "registrar_ncr_log",
        "description": "Registra en MongoDB el log completo de una NCR generada automáticamente por el sistema.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "informe_id":      {"type": "integer", "description": "ID del informe rechazado"},
                "numero_ncr":      {"type": "string",  "description": "Número de la NCR generada"},
                "defectos":        {"type": "array",   "description": "Lista de defectos detectados"},
                "normas_violadas": {"type": "array",   "description": "Normas incumplidas"},
                "accion_generada": {"type": "string",  "description": "Acción correctiva recomendada"}
            },
            "required": ["informe_id", "numero_ncr", "defectos", "normas_violadas", "accion_generada"]
        }
    },
    {
        "name": "estadisticas_agentes",
        "description": "Retorna estadísticas de uso de los agentes IA (decisiones, tokens, NCRs generadas) para el período especificado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dias": {"type": "integer", "description": "Período en días (default: 7)"}
            }
        }
    }
]


@app_mongo.route("/mcp", methods=["POST"])
def mcp_endpoint():
    try:
        data    = request.get_json()
        method  = data.get("method")
        params  = data.get("params", {})
        req_id  = data.get("id", 1)

        if method == "initialize":
            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "result": {
                    "protocolVersion": "2025-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "sqa-auditoria-mcp",
                        "version": "1.0.0",
                        "description": "Servidor MCP de auditoría de agentes IA — SQA AI-Driven"
                    }
                }
            })

        elif method == "tools/list":
            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "result": {"tools": MCP_TOOLS}
            })

        elif method == "tools/call":
            tool_name = params.get("name")
            args      = params.get("arguments", {})

            if tool_name == "registrar_decision":
                result = tool_registrar_decision(**args)
            elif tool_name == "obtener_historial_agente":
                result = tool_obtener_historial_agente(**args)
            elif tool_name == "registrar_ncr_log":
                result = tool_registrar_ncr_log(**args)
            elif tool_name == "estadisticas_agentes":
                result = tool_estadisticas_agentes(**args)
            else:
                return jsonify({
                    "jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32601, "message": f"Herramienta '{tool_name}' no encontrada"}
                }), 404

            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str, indent=2)}]
                }
            })

        else:
            return jsonify({
                "jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": f"Método '{method}' no soportado"}
            }), 404

    except Exception as e:
        log.error("MCP Mongo error: %s", e)
        return jsonify({
            "jsonrpc": "2.0", "id": 0,
            "error": {"code": -32603, "message": str(e)}
        }), 500


@app_mongo.route("/health", methods=["GET"])
def health():
    try:
        db = get_db()
        db.command("ping")
        return jsonify({
            "status":     "ok",
            "decisiones": db.agent_decisions.count_documents({}),
            "ncr_logs":   db.ncr_logs.count_documents({})
        })
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.getenv("PORT_MONGO_MCP", 8081))
    log.info("MCP MongoDB arrancando en puerto %d", port)
    app_mongo.run(host="0.0.0.0", port=port, debug=False)
