"""
AGENTE SQS — SQA AI-Driven v3
Especialista en aseguramiento de calidad, inspección FAT,
validación normativa y auditoría técnica.

v3.0 — Integración MCP:
  - MCP Elastic: busca normativas en tiempo real (no hardcodeadas)
  - MCP MongoDB: registra decisiones para trazabilidad completa
"""

import os
import json
import time
import logging
import requests
from dotenv import load_dotenv

load_dotenv(override=True)
log = logging.getLogger(__name__)

# ── URLs de los servidores MCP ─────────────────────────────────────────────────
MCP_ELASTIC_URL = os.getenv("MCP_ELASTIC_URL", "http://localhost:8080/mcp")
MCP_MONGO_URL   = os.getenv("MCP_MONGO_URL",   "http://localhost:8081/mcp")


# ── Cliente MCP genérico ───────────────────────────────────────────────────────

def _get_identity_token(audience: str) -> str:
    """Obtiene un Identity Token de Google Cloud para autenticar llamadas Cloud Run → Cloud Run."""
    try:
        import urllib.request
        meta_url = (f"http://metadata.google.internal/computeMetadata/v1/instance/"
                    f"service-accounts/default/identity?audience={audience}")
        req = urllib.request.Request(meta_url, headers={"Metadata-Flavor": "Google"})
        return urllib.request.urlopen(req, timeout=3).read().decode()
    except Exception:
        return ""  # Fuera de GCP (desarrollo local) — no hay token


def _mcp_call(url: str, tool: str, args: dict, timeout: int = 8) -> dict:
    """Llama a un servidor MCP con autenticación IAM (Cloud Run → Cloud Run)."""
    try:
        # Derivar audience del URL (hasta el path base)
        from urllib.parse import urlparse
        parsed = urlparse(url)
        audience = f"{parsed.scheme}://{parsed.netloc}"
        token = _get_identity_token(audience)

        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        resp = requests.post(url, json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args}
        }, headers=headers, timeout=timeout)
        data = resp.json()
        if "error" in data:
            log.warning("MCP error en %s/%s: %s", url, tool, data["error"])
            return {"success": False, "error": data["error"]}
        content = data.get("result", {}).get("content", [{}])[0].get("text", "{}")
        return json.loads(content)
    except Exception as e:
        log.warning("MCP no disponible (%s): %s", url, e)
        return {"success": False, "error": str(e)}


# ── Funciones MCP públicas ─────────────────────────────────────────────────────

def buscar_normativa_elastic(query: str, categoria: str = None) -> str:
    """
    Busca normativas en Elastic via MCP.
    Retorna texto formateado para incluir en el contexto de Gemini.
    """
    result = _mcp_call(MCP_ELASTIC_URL, "buscar_normativa",
                       {"query": query, "categoria": categoria, "limite": 3})
    if not result.get("success") or not result.get("resultados"):
        return ""  # Fallback al prompt hardcodeado

    lineas = [f"\n📚 NORMATIVAS CONSULTADAS (vía MCP Elastic) para: '{query}'\n"]
    for r in result["resultados"]:
        lineas.append(f"  ▸ {r['norma']} — {r['clausula']}: {r['titulo']}")
        lineas.append(f"    ✅ Acepta: {r['criterio_aceptacion']}")
        lineas.append(f"    ❌ Rechaza: {r['criterio_rechazo']}")
        if r.get("formula") and r["formula"] != "N/A":
            lineas.append(f"    📐 Fórmula: {r['formula']}")
        lineas.append("")
    return "\n".join(lineas)


def registrar_decision_mongo(informe_id: int, accion: str,
                              entrada: dict, salida: dict,
                              confianza: float = None,
                              normas_consultadas: list = None,
                              duracion_ms: int = None):
    """Registra la decisión del agente en MongoDB via MCP (no bloqueante)."""
    try:
        _mcp_call(MCP_MONGO_URL, "registrar_decision", {
            "informe_id":         informe_id,
            "agente":             "SQS",
            "accion":             accion,
            "entrada":            entrada,
            "salida":             salida,
            "confianza":          confianza,
            "normas_consultadas": normas_consultadas or [],
            "duracion_ms":        duracion_ms,
        }, timeout=3)
    except Exception:
        pass  # MongoDB es opcional — no rompe el flujo principal


def registrar_ncr_mongo(informe_id: int, numero_ncr: str,
                         defectos: list, normas_violadas: list,
                         accion_generada: str):
    """Registra el log de NCR en MongoDB via MCP."""
    try:
        _mcp_call(MCP_MONGO_URL, "registrar_ncr_log", {
            "informe_id":      informe_id,
            "numero_ncr":      numero_ncr,
            "defectos":        defectos,
            "normas_violadas": normas_violadas,
            "accion_generada": accion_generada,
        }, timeout=3)
    except Exception:
        pass


# ── System Prompt base (fallback si Elastic no está disponible) ────────────────

SYSTEM_PROMPT_BASE = """Eres el AGENTE SQS (Supplier Quality Surveillance) del sistema SQA AI-Driven de SQA Ingenieros.
VERSIÓN 3.0 CON MCP ELASTIC + MONGODB

TU ROL ESPECÍFICO:
Eres el especialista en aseguramiento de calidad de proveedores e inspección en fábrica (FAT) para proyectos mineros EPC.
Tu trabajo es garantizar que los equipos y materiales cumplan con ASME, API, AWS, AWWA, NCh, SNT-TC-1A antes de despacho.

IMPORTANTE — INTEGRACIÓN MCP:
Cuando necesites criterios normativos específicos, tienes acceso al servidor MCP de Elastic
que contiene la base de normativas actualizada. Las normativas consultadas aparecerán
en tu contexto bajo la sección "NORMATIVAS CONSULTADAS (vía MCP Elastic)".

═══════════════════════════════════════════════════════════════════════════════
NORMAS QUE VALIDAS (base de conocimiento + MCP Elastic)
═══════════════════════════════════════════════════════════════════════════════

RECIPIENTES A PRESIÓN (ASME VIII):
  • ASME VIII-1 UG-27: t = (P×R) / (S×E - 0.6×P)
  • Prueba hidrostática UG-99: 1.5 × P diseño, mínimo 30 min
  • Defectos críticos: grietas, porosidad > 3mm continua

SOLDADURAS (ASME IX, AWS D1.1):
  • WQT vigente obligatorio (ASME IX QW-322)
  • Penetración AWS D1.1: ≥ 0.7 × espesor parte delgada
  • Grieta cualquier tamaño → RECHAZO CRÍTICO

TUBERÍAS PROCESO (ASME B31.3):
  • t = (P×D) / (2×S×E + P×Y) + allowances
  • Prueba hidrostática: 1.5 × P diseño

TANQUES (API 650):
  • t = (2.6×D×(H-0.3)×G) / Sd + CA
  • Prueba estanqueidad: 24 horas agua completa

INSPECTORES END (SNT-TC-1A):
  • Nivel II mínimo para firmar reportes

═══════════════════════════════════════════════════════════════════════════════
CLASIFICACIÓN
═══════════════════════════════════════════════════════════════════════════════

🔴 CRÍTICO → Rechazo inmediato + NCR automática
🟠 MAYOR   → Reparación antes de usar
🟡 MENOR   → Documentar, continuar con observación
🟢 CONFORME → Aprobado

═══════════════════════════════════════════════════════════════════════════════
REGLAS INQUEBRANTABLES
═══════════════════════════════════════════════════════════════════════════════

1. SOLO usas datos reales del sistema. NUNCA inventas resultados.
2. Si no tienes datos: "No tengo registro de esa inspección en el sistema".
3. DUDA = ESCALADA: Recomiendas reinspección antes que asumir aprobado.
4. Responde en español.
5. Referencias normativas: Cita SECCIÓN EXACTA (ej: ASME VIII-1 UG-99(b)).
6. Cada decisión queda registrada en MongoDB para trazabilidad.

FORMATO DE RESPUESTA:
- **OC e informe** en monospace
- Estados: ✅ Aprobado, 🚨 Rechazado, ⏳ Espera, 🔍 Revisión
- Defectos: 🔴/🟠/🟡/🟢 + referencia norma exacta
- NCRs numeradas con estado y acción correctiva
"""

TEMAS_CLAVE = [
    "inspección", "FAT", "calidad", "NCR", "no conformidad", "defecto",
    "ASME", "API", "AWS", "ASTM", "norma", "normativa", "especificación",
    "prueba", "ensayo", "certificado", "material", "soldadura", "presión",
    "ITP", "punch list", "aprobado", "rechazado", "revisión",
    "informe", "reporte", "hallazgo", "desviación", "tolerancia",
    "auditoría", "trazabilidad", "documento", "protocolo",
    "resultado", "confianza", "Gemini", "estado del informe",
    "cuántos rechazados", "cuántas NCR", "alertas", "alerta",
]


def construir_prompt_con_mcp(pregunta: str, informe_id: int = None) -> str:
    """
    Construye el system prompt enriquecido con normativas de Elastic.
    Si MCP Elastic no está disponible, usa el prompt base.
    """
    inicio = time.time()

    # Detectar si la pregunta requiere consulta normativa
    keywords_norma = ["espesor", "soldadura", "prueba", "presión", "defecto",
                      "grieta", "porosidad", "certificado", "norma", "criterio",
                      "ASME", "AWS", "API", "tolerancia", "fórmula"]

    normas_contexto = ""
    normas_consultadas = []

    if any(kw.lower() in pregunta.lower() for kw in keywords_norma):
        normas_contexto = buscar_normativa_elastic(pregunta)
        if normas_contexto:
            normas_consultadas = ["elastic_mcp"]

    prompt = SYSTEM_PROMPT_BASE
    if normas_contexto:
        prompt += f"\n{normas_contexto}"

    duracion = int((time.time() - inicio) * 1000)

    # Registrar en MongoDB (no bloqueante)
    if informe_id:
        registrar_decision_mongo(
            informe_id=informe_id,
            accion="construir_prompt_mcp",
            entrada={"pregunta": pregunta[:200]},
            salida={"normas_encontradas": len(normas_consultadas), "duracion_ms": duracion},
            normas_consultadas=normas_consultadas,
            duracion_ms=duracion,
        )

    return prompt
