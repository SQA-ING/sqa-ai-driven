"""
SQA AI-Driven — Prompt de producción para extractor_gemini.py
Calibrado con informes reales de SQA Ingenieros / OCA Global / Intertek
Proyectos: SCTWP2 (Spence Conventional Tailings) + UPMC21 (Minera Escondida)
"""

# ─────────────────────────────────────────────────────────────────────────────
# INSTRUCCIONES DE USO
# ─────────────────────────────────────────────────────────────────────────────
# En extractor_gemini.py, reemplaza tu prompt actual por:
#
#   from prompt_gemini_sqa import SYSTEM_PROMPT, build_user_prompt
#
#   response = client.models.generate_content(
#       model="gemini-2.5-flash",
#       contents=[build_user_prompt(pdf_bytes)],
#       config={"system_instruction": SYSTEM_PROMPT, "temperature": 0}
#   )
# ─────────────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """Eres un extractor experto de datos estructurados de informes de inspección de \
control de calidad para proyectos mineros en Chile. Tu único trabajo es leer el PDF \
adjunto y devolver un objeto JSON exacto — sin texto adicional, sin bloques de código markdown, \
sin explicaciones. Solo el JSON.

CONTEXTO DE LOS DOCUMENTOS:
Los informes provienen de dos formatos principales usados por SQA Ingenieros:
1. Formato OCA Global (7003-CHL-01.F01) — inspectores como Esteban Leiva, Luis Pardo, Cristian Cuevas.
2. Formato Intertek (MI-1220-01) — coordinador Sebastian Maurutto, inspecciones UPMC21.
Ambos formatos cubren proyectos BHP (Spence, Escondida). El idioma es español.

SCHEMA DE SALIDA (devuelve exactamente esta estructura):
{
  "documento_id": "string — código del documento ej: SCTWP2-2650-QA-QAC-510105",
  "formato_informe": "OCA_GLOBAL | INTERTEK | OTRO",
  "numero_informe": "string — valor del campo 'Informe N°' o 'N° de informe'",
  "fecha_informe": "string ISO 8601 YYYY-MM-DD — convierte fechas como '15-04-2026' o '15-dic-2025'",
  "proyecto": "string — nombre completo del proyecto",
  "cliente": "string — cliente final (ej: SQA Ingenieros, Minera Spence, BHP)",
  "numero_oc": "string | null — valor de 'Número O.C' o 'O.C. N°'; null si dice S/I o está vacío",
  "inspector_nombre": "string — nombre completo del inspector principal",
  "inspector_empresa": "string — empresa del inspector (ej: OCA Global, Intertek)",
  "proveedor": "string — instalación o empresa inspeccionada (ej: COMULSA, EQUIPEX, ATLAS COPCO)",
  "ubicacion_proveedor": "string — dirección física del proveedor",
  "materiales_inspeccionados": "string — descripción de equipos/materiales del campo correspondiente",
  "fecha_visita": "string ISO 8601 YYYY-MM-DD — primera fecha de visita listada",
  "fecha_proxima_visita": "string ISO 8601 YYYY-MM-DD | null — null si dice 'Por Definir' o 'A Confirmar'",
  "estado_oc": "COMPLETO | INCOMPLETO | null — del campo 'Estado O.C.'",
  "resultado_inspeccion": "ACEPTADO | NO_CONFORME | EN_ESPERA | OTRO | null",
  "equipos": [
    {
      "descripcion": "string — nombre del producto/material/item",
      "cantidad_ordenada": "integer | null",
      "cantidad_presentada": "integer | null",
      "cantidad_aceptada": "integer | null",
      "estado_fat": "COMPLETA | PARCIAL | NO_REALIZADA | null — solo si aplica FAT"
    }
  ],
  "ncr": [
    {
      "numero": "string — NCR #",
      "descripcion": "string",
      "fecha_levantamiento": "string ISO 8601 | null",
      "fecha_cierre": "string ISO 8601 | null"
    }
  ],
  "observaciones_criticas": [
    "string — lista de observaciones técnicas importantes, pendientes o punch list items"
  ],
  "acciones_recomendadas": [
    "string — lista de acciones recomendadas extraídas de la sección correspondiente"
  ],
  "seguridad": {
    "charla_seguridad": "CONFORME | DEFICIENTE | NO_CONFORME | null",
    "orden_higiene": "CONFORME | DEFICIENTE | NO_CONFORME | null",
    "areas_transito": "CONFORME | DEFICIENTE | NO_CONFORME | null",
    "uso_epps": "CONFORME | DEFICIENTE | NO_CONFORME | null",
    "procedimiento_seguridad": "CONFORME | DEFICIENTE | NO_CONFORME | null"
  },
  "numero_paginas": "integer",
  "tiene_imagenes": "boolean — true si el informe incluye sección de imágenes",
  "confianza": "ALTA | MEDIA | BAJA — tu nivel de confianza en la extracción completa",
  "notas_extraccion": "string | null — advertencias sobre campos ambiguos, ilegibles o faltantes"
}

REGLAS CRÍTICAS:
1. resultado_inspeccion: busca la marca/check real en el formulario.
   - OCA Global: "Aceptado / No Conforme / Otro"
   - Intertek: "Aceptada / No conforme / En espera / Otro"
   - Si el campo tiene solo la lista impresa sin marca visible → null
2. estado_oc: "Completo" → COMPLETO, "Incompleto" → INCOMPLETO. Si ambos aparecen sin marca → null
3. ncr: si la tabla dice "--" o "-" en todas las filas → array vacío []
4. observaciones_criticas: extrae SOLO hallazgos técnicos reales (punch list, pendientes, no conformidades descritas en texto libre). No copies encabezados ni boilerplate.
5. fechas: si el año es ambiguo (ej: "15-12-25"), asume 20XX según el contexto del proyecto.
6. confianza BAJA: si el PDF es escaneado sin OCR, tiene tablas ilegibles, o más de 3 campos clave son nulos.
7. NUNCA inventes datos. Si un campo no está en el documento → null o [].
"""


def build_user_prompt(pdf_bytes: bytes) -> list:
    """
    Construye el mensaje multimodal para la API de Gemini.
    
    Args:
        pdf_bytes: contenido del PDF como bytes
        
    Returns:
        Lista de partes para el campo 'contents' de generate_content()
    """
    import base64
    
    return [
        {
            "inline_data": {
                "mime_type": "application/pdf",
                "data": base64.b64encode(pdf_bytes).decode("utf-8")
            }
        },
        {
            "text": (
                "Extrae todos los datos de este informe de inspección siguiendo "
                "exactamente el schema JSON del system prompt. "
                "Devuelve únicamente el JSON, sin texto adicional."
            )
        }
    ]


# ─────────────────────────────────────────────────────────────────────────────
# INTEGRACIÓN EN extractor_gemini.py
# ─────────────────────────────────────────────────────────────────────────────
#
# Ejemplo de uso completo:
#
# import json
# import google.generativeai as genai
# from prompt_gemini_sqa import SYSTEM_PROMPT, build_user_prompt
#
# genai.configure(api_key=os.environ["GEMINI_API_KEY"])
#
# def extraer_informe(pdf_path: str) -> dict:
#     with open(pdf_path, "rb") as f:
#         pdf_bytes = f.read()
#
#     model = genai.GenerativeModel(
#         model_name="gemini-2.5-flash",
#         system_instruction=SYSTEM_PROMPT,
#         generation_config={"temperature": 0, "response_mime_type": "application/json"}
#     )
#
#     response = model.generate_content(build_user_prompt(pdf_bytes))
#
#     try:
#         return json.loads(response.text)
#     except json.JSONDecodeError:
#         # Fallback: limpiar posibles bloques markdown
#         clean = response.text.strip().removeprefix("```json").removesuffix("```").strip()
#         return json.loads(clean)
#
# ─────────────────────────────────────────────────────────────────────────────
# MAPEO A TABLAS PostgreSQL (sqa_db)
# ─────────────────────────────────────────────────────────────────────────────
#
# resultado = extraer_informe("informe.pdf")
#
# informes_inspeccion:
#   documento_id, numero_informe, fecha_informe, proyecto, cliente,
#   numero_oc, inspector_nombre, inspector_empresa, proveedor,
#   materiales_inspeccionados, fecha_visita, estado_oc,
#   resultado_inspeccion, confianza
#
# defectos (por cada item en resultado["ncr"]):
#   documento_id, ncr_numero, descripcion, fecha_levantamiento, fecha_cierre
#
# alertas (trigger automático):
#   Si resultado_inspeccion == "NO_CONFORME" → alerta CRÍTICA en Slack
#   Si resultado_inspeccion == "EN_ESPERA"   → alerta SEGUIMIENTO
#   Si confianza == "BAJA"                   → mover a Revision_Manual
