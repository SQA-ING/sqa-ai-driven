"""
Orquestador Multi-Agente — SQA AI-Driven v4
Implementa tool calling real con Gemini: el modelo decide qué herramientas
usar, cuándo y con qué parámetros. Cada tool call queda auditado en MongoDB.

Herramientas disponibles para Gemini:
  - buscar_normativa        → MCP Elastic (ASME/AWS/API en tiempo real)
  - consultar_informes      → PostgreSQL informes de inspección
  - consultar_defectos      → PostgreSQL defectos y NCRs
  - consultar_alertas       → PostgreSQL alertas activas
  - consultar_proveedor     → PostgreSQL score y resumen por proveedor
  - buscar_orden_compra     → PostgreSQL detalle de OC específica
"""

import os
import json
import time
import logging
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)

DB_HOST     = os.getenv("DB_HOST")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "sqa_db")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")
GEMINI_KEY  = os.getenv("GEMINI_API_KEY")


def _conectar():
    instancia = os.getenv("INSTANCE_CONNECTION_NAME")
    if instancia:
        return psycopg2.connect(
            host=f"/cloudsql/{instancia}",
            dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
        )
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT,
        dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
    )


# ── System prompts ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT_SQS = """Eres el AGENTE SQS del sistema SQA AI-Driven de SQA Ingenieros Consultores.

IDENTIDAD:
Especialista en aseguramiento de calidad, inspección FAT, validación normativa y auditoría técnica para proyectos mineros (BHP Spence, CODELCO). Cuando necesitas información, SIEMPRE usas las herramientas disponibles — nunca inventas datos.

PROCESO DE RESPUESTA:
1. Analiza la pregunta del usuario
2. Llama a las herramientas necesarias para obtener datos reales del sistema
3. Si la pregunta involucra normas técnicas (ASME, AWS, API, ISO), SIEMPRE llama buscar_normativa
4. Formula una respuesta basada EXCLUSIVAMENTE en los datos obtenidos
5. Si no encuentras datos relevantes, lo dices claramente

FORMATO:
- Tono técnico y profesional
- Datos concretos: números de OC, fechas, porcentajes
- Clasificación de riesgo: 🔴 CRÍTICO / 🟡 MODERADO / 🟢 BAJO
- Cita las normativas consultadas cuando aplique
- Responde en español
"""

SYSTEM_PROMPT_ACTIVADOR = """Eres el AGENTE ACTIVADOR del sistema SQA AI-Driven de SQA Ingenieros Consultores.

IDENTIDAD:
Especialista en gestión de adquisiciones, tracking de entregas y coordinación de plazos para proyectos EPC mineros. Cuando necesitas información, SIEMPRE usas las herramientas disponibles — nunca inventas datos.

PROCESO DE RESPUESTA:
1. Analiza la pregunta del usuario
2. Llama a las herramientas necesarias para obtener datos reales
3. Para preguntas sobre proveedores, consulta su score y alertas activas
4. Formula una respuesta basada EXCLUSIVAMENTE en los datos obtenidos
5. Si no encuentras datos relevantes, lo dices claramente

FORMATO:
- Tono directo y orientado a la acción
- OCs en monospace, fechas DD/MM/YYYY
- Clasificación de riesgo: 🔴 CRÍTICO / 🟡 MODERADO / 🟢 BAJO
- Acciones correctivas concretas
- Responde en español
"""


# ── Definición de herramientas (tools) para Gemini ────────────────────────────
# Estas funciones son llamadas DIRECTAMENTE por Gemini según necesite.
# Las docstrings son leídas por el SDK para describir el tool al modelo.

def buscar_normativa(query: str, categoria: str = "") -> str:
    """Busca criterios técnicos en normativas ASME, AWS, API, ISO almacenadas en Elastic.
    Usar cuando la pregunta involucre: soldadura, ensayos no destructivos, grietas,
    porosidad, tolerancias dimensionales, tratamiento térmico, certificación de materiales,
    WQT, PQR, o cualquier criterio de aceptación/rechazo técnico.

    Args:
        query: Término técnico a buscar (ej: "grietas soldadura ASME B31.3", "porosidad API 1104")
        categoria: Filtro opcional de normativa: "ASME", "AWS", "API", "ISO", o "" para todas
    """
    from agente_sqs import buscar_normativa_elastic
    result = buscar_normativa_elastic(query, categoria or None)
    return result if result else "No se encontraron normativas específicas para esta consulta en Elastic."


def consultar_informes(
    numero_oc: str = "",
    proveedor: str = "",
    estado: str = "",
    limite: int = 10
) -> str:
    """Consulta los informes de inspección registrados en el sistema.
    Usar para: ver estado de inspecciones, historial de un proveedor,
    buscar una OC específica, ver últimas inspecciones.

    Args:
        numero_oc: Número de orden de compra a filtrar (ej: "OC-001847"). Vacío = todos.
        proveedor: Nombre o parte del nombre del proveedor. Vacío = todos.
        estado: Estado a filtrar: "aprobado", "rechazado", "en_espera", "revision_manual". Vacío = todos.
        limite: Máximo de registros a retornar (1-50).
    """
    try:
        conn = _conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        conditions = []
        params = []
        if numero_oc:
            conditions.append("numero_oc ILIKE %s")
            params.append(f"%{numero_oc}%")
        if proveedor:
            conditions.append("proveedor ILIKE %s")
            params.append(f"%{proveedor}%")
        if estado:
            conditions.append("estado = %s")
            params.append(estado)
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        params.append(min(int(limite), 50))
        cur.execute(f"""
            SELECT id, numero_oc, estado, proveedor, inspector_nombre,
                   confianza_gemini, alerta_ncr, alerta_oc_detenida,
                   alerta_retraso_gantt, resumen_conclusion,
                   fecha_procesado::text, fecha_inspeccion::text,
                   ncr_numero
            FROM informes_inspeccion
            {where}
            ORDER BY fecha_procesado DESC
            LIMIT %s;
        """, params)
        rows = [dict(r) for r in cur.fetchall()]
        cur.close(); conn.close()
        if not rows:
            return "No se encontraron informes con los filtros especificados."
        return json.dumps(rows, ensure_ascii=False, default=str)
    except Exception as e:
        return f"Error consultando informes: {e}"


def consultar_defectos(
    numero_oc: str = "",
    proveedor: str = "",
    criticidad: str = ""
) -> str:
    """Consulta defectos y NCRs registrados en inspecciones.
    Usar para: ver qué defectos tiene un proveedor, buscar NCRs activas,
    analizar tipos de falla, auditoría de calidad técnica.

    Args:
        numero_oc: Filtrar por número de OC. Vacío = todos.
        proveedor: Filtrar por nombre de proveedor. Vacío = todos.
        criticidad: "CRÍTICO", "MAYOR", "MENOR". Vacío = todos.
    """
    try:
        conn = _conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        conditions = []
        params = []
        if numero_oc:
            conditions.append("i.numero_oc ILIKE %s")
            params.append(f"%{numero_oc}%")
        if proveedor:
            conditions.append("i.proveedor ILIKE %s")
            params.append(f"%{proveedor}%")
        if criticidad:
            conditions.append("d.criticidad ILIKE %s")
            params.append(f"%{criticidad}%")
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        cur.execute(f"""
            SELECT d.tipo, d.descripcion, d.criticidad, d.numero_ncr,
                   d.estado, i.numero_oc, i.proveedor, i.fecha_procesado::text
            FROM defectos d
            JOIN informes_inspeccion i ON d.informe_id = i.id
            {where}
            ORDER BY d.id DESC
            LIMIT 30;
        """, params)
        rows = [dict(r) for r in cur.fetchall()]
        cur.close(); conn.close()
        if not rows:
            return "No se encontraron defectos con los filtros especificados."
        return json.dumps(rows, ensure_ascii=False, default=str)
    except Exception as e:
        return f"Error consultando defectos: {e}"


def consultar_alertas(
    tipo: str = "",
    prioridad: str = "",
    solo_abiertas: bool = True
) -> str:
    """Consulta alertas activas del sistema: OCs detenidas, retrasos Gantt, NCRs vencidas.
    Usar para: ver alertas críticas pendientes, estado de OCs problemáticas,
    resumen de situaciones de riesgo.

    Args:
        tipo: Filtrar por tipo de alerta: "NCR", "RETRASO", "DETENIDA", "REINCIDENTE". Vacío = todas.
        prioridad: "CRÍTICA", "ALTA", "MEDIA", "BAJA". Vacío = todas.
        solo_abiertas: True para ver solo alertas abiertas (sin cerrar).
    """
    try:
        conn = _conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        conditions = ["estado = 'abierta'"] if solo_abiertas else []
        params = []
        if tipo:
            conditions.append("tipo ILIKE %s")
            params.append(f"%{tipo}%")
        if prioridad:
            conditions.append("prioridad ILIKE %s")
            params.append(f"%{prioridad}%")
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        cur.execute(f"""
            SELECT numero_oc, tipo, mensaje, prioridad, estado,
                   fecha_creacion::text, proveedor
            FROM alertas
            {where}
            ORDER BY fecha_creacion DESC
            LIMIT 25;
        """, params)
        rows = [dict(r) for r in cur.fetchall()]
        cur.close(); conn.close()
        if not rows:
            return "No se encontraron alertas con los filtros especificados."
        return json.dumps(rows, ensure_ascii=False, default=str)
    except Exception as e:
        return f"Error consultando alertas: {e}"


def consultar_proveedor(nombre_proveedor: str) -> str:
    """Obtiene el resumen completo de un proveedor: score, historial, NCRs, alertas.
    Usar para: evaluar rendimiento de un proveedor, ver su tasa de aprobación,
    contar NCRs históricas, identificar patrones de falla.

    Args:
        nombre_proveedor: Nombre del proveedor (puede ser parcial).
    """
    try:
        conn = _conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT
                proveedor,
                COUNT(*) AS total_inspecciones,
                COUNT(*) FILTER (WHERE estado = 'aprobado') AS aprobados,
                COUNT(*) FILTER (WHERE estado = 'rechazado') AS rechazados,
                COUNT(*) FILTER (WHERE estado = 'en_espera') AS en_espera,
                COUNT(*) FILTER (WHERE alerta_ncr = TRUE) AS con_ncr,
                COUNT(*) FILTER (WHERE alerta_oc_detenida = TRUE) AS ocs_detenidas,
                COUNT(*) FILTER (WHERE alerta_retraso_gantt = TRUE) AS retrasos_gantt,
                ROUND(AVG(confianza_gemini)::numeric * 100, 1) AS confianza_promedio_pct,
                MAX(fecha_procesado)::text AS ultima_inspeccion,
                MIN(fecha_procesado)::text AS primera_inspeccion
            FROM informes_inspeccion
            WHERE proveedor ILIKE %s
            GROUP BY proveedor;
        """, (f"%{nombre_proveedor}%",))
        rows = [dict(r) for r in cur.fetchall()]
        cur.close(); conn.close()
        if not rows:
            return f"No se encontró el proveedor '{nombre_proveedor}' en el sistema."
        return json.dumps(rows, ensure_ascii=False, default=str)
    except Exception as e:
        return f"Error consultando proveedor: {e}"


def buscar_orden_compra(numero_oc: str) -> str:
    """Busca todos los detalles de una Orden de Compra específica: informes, defectos,
    equipos inspeccionados, alertas asociadas.
    Usar cuando el usuario pregunta por una OC específica por su número.

    Args:
        numero_oc: Número de OC a buscar (ej: "OC-001847" o "1847").
    """
    try:
        conn = _conectar()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT i.id, i.numero_oc, i.estado, i.proveedor, i.inspector_nombre,
                   i.confianza_gemini, i.alerta_ncr, i.alerta_oc_detenida,
                   i.alerta_retraso_gantt, i.resumen_conclusion,
                   i.fecha_procesado::text, i.fecha_inspeccion::text,
                   i.ncr_numero, i.formato_informe,
                   array_agg(DISTINCT d.descripcion) FILTER (WHERE d.id IS NOT NULL) AS defectos,
                   array_agg(DISTINCT d.numero_ncr)  FILTER (WHERE d.numero_ncr IS NOT NULL) AS ncrs,
                   array_agg(DISTINCT d.criticidad)  FILTER (WHERE d.criticidad IS NOT NULL) AS criticidades
            FROM informes_inspeccion i
            LEFT JOIN defectos d ON d.informe_id = i.id
            WHERE i.numero_oc ILIKE %s
            GROUP BY i.id
            ORDER BY i.fecha_procesado DESC;
        """, (f"%{numero_oc}%",))
        rows = [dict(r) for r in cur.fetchall()]
        cur.close(); conn.close()
        if not rows:
            return f"No se encontraron registros para la OC '{numero_oc}'."
        return json.dumps(rows, ensure_ascii=False, default=str)
    except Exception as e:
        return f"Error buscando OC: {e}"


# ── Router ─────────────────────────────────────────────────────────────────────

TEMAS_SQS = [
    "calidad", "norma", "asme", "aws", "api", "iso", "defecto", "ncr",
    "soldadura", "ensayo", "inspección", "fat", "punch", "rechazo",
    "grieta", "porosidad", "certificado", "wqt", "pqr", "tolerancia",
    "auditoria", "hallazgo", "confianza", "gemini",
]

TEMAS_ACTIVADOR = [
    "entrega", "plazo", "retraso", "detenida", "proveedor", "oc", "orden de compra",
    "tracking", "gantt", "despacho", "logística", "transporte", "rendimiento",
    "score", "cuándo llega", "demorado", "expediting", "ranking",
]


def _detectar_agente(pregunta: str) -> str:
    lower = pregunta.lower()
    score_sqs = sum(1 for t in TEMAS_SQS if t in lower)
    score_act = sum(1 for t in TEMAS_ACTIVADOR if t in lower)
    if abs(score_sqs - score_act) <= 1 and score_sqs + score_act < 3:
        return _routing_gemini(pregunta)
    return "sqs" if score_sqs >= score_act else "activador"


def _routing_gemini(pregunta: str) -> str:
    try:
        from google import genai as _genai
        client = _genai.Client(api_key=GEMINI_KEY)
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=f"""Clasifica en UNA palabra: SQS o ACTIVADOR.

SQS → calidad técnica, normativas, defectos, NCRs, resultados de inspección, ASME/AWS/API
ACTIVADOR → plazos, entregas, seguimiento OC, proveedores como empresa, logística, retrasos

Pregunta: "{pregunta}"
Responde solo: SQS o ACTIVADOR"""
        )
        return "sqs" if "SQS" in resp.text.upper() else "activador"
    except Exception:
        return "sqs"


# ── Consulta principal con tool calling real ───────────────────────────────────

def consultar(pregunta: str, agente_forzado: str = None, lang: str = 'es') -> dict:
    """
    Procesa una consulta usando tool calling real de Gemini.
    Gemini decide qué herramientas usar, cuándo y con qué parámetros.
    Cada tool call queda registrado para auditoría en MongoDB.
    """
    from google import genai as _genai
    from google.genai import types

    agente = agente_forzado or _detectar_agente(pregunta)
    lang_instruction = (
        "\n\nCRITICAL: Respond EXCLUSIVELY in English. All answers must be in English."
        if lang == 'en' else
        "\n\nResponde siempre en español."
    )

    if agente == "activador":
        system_prompt = SYSTEM_PROMPT_ACTIVADOR + lang_instruction
        nombre = "Agente ACTIVADOR"
        icono  = "📦"
        tools_disponibles = [
            consultar_informes,
            consultar_alertas,
            consultar_proveedor,
            buscar_orden_compra,
        ]
    else:
        system_prompt = SYSTEM_PROMPT_SQS + lang_instruction
        nombre = "Agente SQS"
        icono  = "🔬"
        tools_disponibles = [
            buscar_normativa,
            consultar_informes,
            consultar_defectos,
            consultar_alertas,
            consultar_proveedor,
            buscar_orden_compra,
        ]

    # Tracking de tools llamadas (thread-safe: closure local)
    _calls_log = []
    _tools_wrapped = []

    for fn in tools_disponibles:
        def _make_wrapper(original_fn):
            def wrapper(*args, **kwargs):
                t0 = time.time()
                result = original_fn(*args, **kwargs)
                _calls_log.append({
                    "tool": original_fn.__name__,
                    "ms": int((time.time() - t0) * 1000),
                })
                log.info("Tool call: %s (%dms)", original_fn.__name__, _calls_log[-1]["ms"])
                return result
            wrapper.__name__ = original_fn.__name__
            wrapper.__doc__  = original_fn.__doc__
            return wrapper
        _tools_wrapped.append(_make_wrapper(fn))

    t_inicio = time.time()
    try:
        client = _genai.Client(api_key=GEMINI_KEY)

        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=_tools_wrapped,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=False,
                maximum_remote_calls=8,
            ),
            temperature=0.1,
        )

        # Retry con backoff para manejar 503 UNAVAILABLE (alta demanda de Gemini)
        response = None
        _max_intentos = 3
        for _intento in range(_max_intentos):
            try:
                response = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=pregunta,
                    config=config,
                )
                break  # éxito
            except Exception as _e:
                _msg = str(_e)
                _es_503 = "503" in _msg or "UNAVAILABLE" in _msg or "high demand" in _msg
                if _es_503 and _intento < _max_intentos - 1:
                    _espera = 2 ** _intento  # 1s, 2s
                    log.warning("Gemini 503 intento %d/%d, reintentando en %ds…", _intento+1, _max_intentos, _espera)
                    time.sleep(_espera)
                    continue
                raise  # si no es 503 o agotamos intentos, propagar

        duracion_ms = int((time.time() - t_inicio) * 1000)
        normas_consultadas = [c["tool"] for c in _calls_log if c["tool"] == "buscar_normativa"]

        # Auditoría en MongoDB
        try:
            from agente_sqs import registrar_decision_mongo
            registrar_decision_mongo(
                informe_id=0,
                accion=f"consulta_{agente}",
                entrada={"pregunta": pregunta, "agente": agente},
                salida={"respuesta": response.text[:500], "tools_usadas": [c["tool"] for c in _calls_log]},
                normas_consultadas=normas_consultadas,
                duracion_ms=duracion_ms,
            )
        except Exception as mongo_err:
            log.warning("MongoDB audit falló: %s", mongo_err)

        return {
            "agente":        agente,
            "agente_nombre": nombre,
            "agente_icono":  icono,
            "respuesta":     response.text,
            "tools_usadas":  _calls_log,
            "duracion_ms":   duracion_ms,
        }

    except Exception as e:
        log.error("Error en agente %s: %s", agente, e)
        return {
            "agente":        agente,
            "agente_nombre": nombre,
            "agente_icono":  icono,
            "respuesta":     (
                "⚠️ Gemini está experimentando alta demanda en este momento. "
                "Por favor intenta de nuevo en unos segundos."
                if ("503" in str(e) or "UNAVAILABLE" in str(e) or "high demand" in str(e))
                else f"Error procesando la consulta: {str(e)}"
            ),
            "tools_usadas":  _calls_log,
            "duracion_ms":   int((time.time() - t_inicio) * 1000),
        }


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "¿Qué proveedores tienen NCRs activas?"
    print(f"\nPregunta: {q}\n")
    r = consultar(q)
    print(f"{r['agente_icono']} [{r['agente_nombre']}] — {r['duracion_ms']}ms")
    if r["tools_usadas"]:
        print(f"Tools usadas: {[t['tool'] for t in r['tools_usadas']]}")
    print(f"\n{r['respuesta']}")
