"""
Módulo de extracción con Gemini 2.5 Flash — Informes PDF de Inspección de Organismos de Control (OC).
Fusión completa con el validador híbrido matemático y base de datos de producción.
"""

import os
import json
import logging
import pathlib
import time
from dataclasses import dataclass, asdict, field
from enum import Enum
from typing import Optional

from google import genai
from dotenv import load_dotenv

import db_manager

load_dotenv()

GEMINI_API_KEY  = os.getenv("GEMINI_API_KEY", "")
MODELO          = "gemini-2.5-flash"
MAX_REINTENTOS  = 3
PAUSA_REINTENTO = 5

log = logging.getLogger(__name__)


class EstadoInspeccion(str, Enum):
    APROBADO        = "aprobado"
    RECHAZADO       = "rechazado"
    EN_ESPERA       = "en_espera"
    REVISION_MANUAL = "revision_manual"


class FormatoInforme(str, Enum):
    OCA_FAT         = "OCA_FAT"
    OCA_FABRICACION = "OCA_FABRICACION"
    OCA_DESPACHO    = "OCA_DESPACHO"
    INTERTEK        = "INTERTEK"
    OCA_GLOBAL      = "OCA_GLOBAL"
    OTRO            = "OTRO"


@dataclass
class Defecto:
    tipo:          str
    descripcion:   str
    numero_ncr:    Optional[str] = None
    criticidad:    Optional[str] = None
    fecha_emision: Optional[str] = None
    fecha_cierre:  Optional[str] = None
    estado:        str = "ABIERTO"


@dataclass
class Equipo:
    descripcion:         Optional[str]   = None
    tag:                 Optional[str]   = None
    numero_serie:        Optional[str]   = None
    cantidad_ordenada:   Optional[int]   = None
    cantidad_presentada: Optional[int]   = None
    cantidad_aceptada:   Optional[int]   = None
    avance_real_pct:     Optional[float] = None
    avance_gantt_pct:    Optional[float] = None
    estado_fat:          Optional[str]   = None
    comentario:          Optional[str]   = None


@dataclass
class Alertas:
    tiene_ncr:                  bool = False
    tiene_retraso_gantt:        bool = False
    tiene_punch_list:           bool = False
    equipos_no_aceptados:       bool = False
    oc_detenida:                bool = False
    problema_embalaje_despacho: bool = False
    requiere_reinspeccion:      bool = False


@dataclass
class ResultadoExtraccion:
    numero_oc:             list       = field(default_factory=list)  # Mantiene nombre por compatibilidad DB (Contiene el nombre/código del Organismo de Control)
    formato:               FormatoInforme = FormatoInforme.OTRO
    codigo_documento:      Optional[str]  = None
    numero_informe:        Optional[str]  = None
    proyecto:              Optional[str]  = None
    cliente_directo:       Optional[str]  = None
    cliente_final:         Optional[str]  = None
    inspector_nombre:      Optional[str]  = None
    inspector_empresa:     Optional[str]  = None
    proveedor:             Optional[str]  = None
    fecha_inspeccion:      Optional[str]  = None
    fecha_proxima_visita:  Optional[str]  = None
    numero_visita:         Optional[int]  = None
    estado:                EstadoInspeccion = EstadoInspeccion.REVISION_MANUAL
    estado_oc:             Optional[str]  = None
    resumen_conclusion:    Optional[str]  = None
    recomendaciones:       Optional[str]  = None
    equipos:               list = field(default_factory=list)
    defectos:              list = field(default_factory=list)
    alertas:               Alertas = field(default_factory=Alertas)
    avance_programado_pct: Optional[float] = None
    avance_real_pct:       Optional[float] = None
    packing_list_conforme: Optional[bool]  = None
    guias_despacho:        list = field(default_factory=list)
    seguridad_conforme:    Optional[bool]  = None
    tiene_fotos:           bool  = False
    confianza:             float = 0.0
    ruta_pdf:              str   = ""
    raw_json:              dict  = field(default_factory=dict)


PROMPT_EXTRACCION = """
Eres un sistema experto en análisis de informes técnicos regulatorios emitidos por Organismos de Control (OC / OCA) para proyectos mineros en Chile (BHP, SQA Ingenieros, Intertek, OCA Global).
Analiza el informe adjunto y extrae todos los campos estructurados relativos a la entidad de control, normativas y resultados de inspección.

Busca en el documento el nombre o identificación del Organismo de Control (OC) encargado de la validación y certificación (ej. "INTERTEK", "OCA GLOBAL", "SQA", etc.) junto con sus códigos o registros autorizados asociados.

Devuelve ÚNICAMENTE un JSON válido, sin bloques de código ni markdown:
{
  "documento": {
    "numero_informe": "string",
    "codigo_documento_cliente": "string",
    "formato": "OCA_FAT | OCA_FABRICACION | OCA_DESPACHO | INTERTEK | OCA_GLOBAL | OTRO",
    "tiene_fotos": true
  },
  "proyecto": { "nombre": "string", "cliente_directo": "string", "cliente_final": "string" },
  "organismo_control": { 
    "identificacion_oc": ["string"], 
    "estado_validacion": "string" 
  },
  "inspeccion": {
    "fecha_visita": "YYYY-MM-DD",
    "fecha_proxima_visita": "YYYY-MM-DD",
    "numero_visita": 1,
    "inspector_nombre": "string",
    "inspector_empresa": "string",
    "proveedor_instalacion": "string"
  },
  "resultado": {
    "resultado_inspeccion": "APROBADO | RECHAZADO | EN_ESPERA | REVISION_MANUAL",
    "resumen_conclusion": "string",
    "recomendaciones": "string",
    "avance_programado_pct": 80.0,
    "avance_real_pct": 60.0
  },
  "equipos": [
    {
      "descripcion": "string", "tag": "string", "numero_serie": "string",
      "cantidad_ordenada": 1, "cantidad_presentada": 1, "cantidad_aceptada": 1,
      "estado_fat": "ACEPTADO | RECHAZADO | PARCIAL", "comentario": "string"
    }
  ],
  "defectos": [
    {
      "tipo": "NCR | OBSERVACION | PUNCH_LIST",
      "numero_ncr": "string",
      "descripcion": "string",
      "criticidad": "CRITICA | ALTA | MEDIA | BAJA",
      "fecha_emision": "YYYY-MM-DD",
      "estado": "ABIERTO | CERRADO"
    }
  ],
  "alertas": {
    "tiene_ncr": false,
    "tiene_retraso_gantt": false,
    "tiene_punch_list": false,
    "equipos_no_aceptados": false,
    "oc_detenida": false,
    "problema_embalaje_despacho": false,
    "requiere_reinspeccion": false
  },
  "seguridad_conforme": true,
  "confianza": 0.95
}
"""


# ── Cliente Gemini ─────────────────────────────────────────────────────────────

def _inicializar_cliente():
    if not GEMINI_API_KEY:
        raise SystemExit("ERROR: Define GEMINI_API_KEY en el archivo .env")
    return genai.Client(api_key=GEMINI_API_KEY)

_cliente = None
def obtener_modelo():
    global _cliente
    if _cliente is None:
        _cliente = _inicializar_cliente()
    return _cliente


def _llamar_gemini(pdf_bytes: bytes, nombre_archivo: str) -> dict:
    cliente = obtener_modelo()
    for intento in range(1, MAX_REINTENTOS + 1):
        try:
            from google.genai import types
            respuesta = cliente.models.generate_content(
                model=MODELO,
                contents=[
                    types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                    PROMPT_EXTRACCION,
                ]
            )
            texto = respuesta.text.strip()
            
            if texto.startswith("```"):
                if "```json" in texto:
                    texto = texto.split("```json")[1].split("```")[0]
                else:
                    texto = texto.split("```")[1].split("```")[0]
            
            return json.loads(texto.strip())
        except Exception as e:
            log.warning("Gemini intento %d/%d fallido: %s", intento, MAX_REINTENTOS, e)
            if intento == MAX_REINTENTOS:
                raise
            time.sleep(PAUSA_REINTENTO)


# ── Normalización ──────────────────────────────────────────────────────────────

def _validar_y_normalizar(raw: dict, ruta_pdf: str) -> ResultadoExtraccion:
    doc  = raw.get("documento", {}) or {}
    proj = raw.get("proyecto", {}) or {}
    oc_data = raw.get("organismo_control", {}) or raw.get("oc", {}) or {}
    insp = raw.get("inspeccion", {}) or {}
    res  = raw.get("resultado", {}) or {}

    # Mapeo robusto hacia 'numero_oc' manteniendo compatibilidad con las columnas de tu DB
    oc_lista = []
    
    if isinstance(oc_data, dict):
        if "identificacion_oc" in oc_data and oc_data["identificacion_oc"]:
            if isinstance(oc_data["identificacion_oc"], list):
                oc_lista = [str(n).strip() for n in oc_data["identificacion_oc"] if n]
            else:
                oc_lista = [str(oc_data["identificacion_oc"]).strip()]
        elif "numeros" in oc_data and oc_data["numeros"]:
            if isinstance(oc_data["numeros"], list):
                oc_lista = [str(n).strip() for n in oc_data["numeros"] if n]
    elif isinstance(raw.get("numero_oc"), str):
        oc_lista = [raw.get("numero_oc").strip()]
            
    oc_lista = [x for x in oc_lista if x and x.upper() not in ["NULL", "NONE", "SIN_OC", "S/I", "N/A"]]
        
    if not oc_lista:
        # Si el documento explícitamente calza con formatos conocidos, lo usamos como fallback de OC
        formato_detectado = doc.get("formato") or raw.get("formato_informe")
        if formato_detectado in ["INTERTEK", "OCA_GLOBAL"]:
            oc_lista = [formato_detectado]
        else:
            oc_lista = ["SIN_OC"]

    # Resolución del resultado de inspección técnico
    estado_str = "revision_manual"
    if res.get("resultado_inspeccion"):
        estado_str = str(res.get("resultado_inspeccion")).lower()
    elif raw.get("resultado_inspeccion"):
        estado_str = str(raw.get("resultado_inspeccion")).lower()

    estado_map = {
        "aprobado":        EstadoInspeccion.APROBADO,
        "aceptado":        EstadoInspeccion.APROBADO,
        "rechazado":       EstadoInspeccion.RECHAZADO,
        "no_conforme":     EstadoInspeccion.RECHAZADO,
        "en_espera":       EstadoInspeccion.EN_ESPERA,
        "revision_manual": EstadoInspeccion.REVISION_MANUAL,
    }
    estado = estado_map.get(estado_str, EstadoInspeccion.REVISION_MANUAL)

    formato_str = doc.get("formato") or raw.get("formato_informe") or "OTRO"
    try:
        formato_enum = FormatoInforme(formato_str)
    except ValueError:
        formato_enum = FormatoInforme.OTRO

    # Procesar Hallazgos / Defectos / NCRs
    defectos_list = []
    for d in raw.get("defectos", []):
        if isinstance(d, dict):
            defectos_list.append(Defecto(
                tipo          = d.get("tipo", "OBSERVACION"),
                descripcion   = d.get("descripcion", ""),
                numero_ncr    = d.get("numero_ncr") or d.get("numero"),
                criticidad    = d.get("criticidad"),
                fecha_emision = d.get("fecha_emision"),
                fecha_cierre  = d.get("fecha_cierre"),
                estado        = d.get("estado", "ABIERTO"),
            ))

    equipos_list = []
    for e in raw.get("equipos", []):
        if isinstance(e, dict):
            equipos_list.append(Equipo(
                descripcion         = e.get("descripcion"),
                tag                 = e.get("tag"),
                numero_serie        = e.get("numero_serie"),
                cantidad_ordenada   = e.get("cantidad_ordenada"),
                cantidad_presentada = e.get("cantidad_presentada"),
                cantidad_aceptada   = e.get("cantidad_aceptada"),
                avance_real_pct     = e.get("avance_real_pct"),
                avance_gantt_pct    = e.get("avance_gantt_pct"),
                estado_fat          = e.get("estado_fat"),
                comentario          = e.get("comentario"),
            ))

    alertas_raw = raw.get("alertas", {})

    def normalizar_fecha(f):
        if not f:
            return None
        if isinstance(f, str) and "." in f:
            partes = f.split(".")
            if len(partes) == 3:
                try:
                    return f"{partes[2]}-{partes[1].zfill(2)}-{partes[0].zfill(2)}"
                except Exception:
                    pass
        return f

    confianza_raw = raw.get("confianza", 0.9)
    confianza_val = float(confianza_map.get(confianza_raw, 0.8)) if isinstance(confianza_raw, str) else float(confianza_raw)

    def _str(v):
        """Garantiza que el valor sea string o None — nunca dict/list que rompa psycopg2."""
        if v is None:
            return None
        if isinstance(v, (dict, list)):
            return None
        return str(v)

    return ResultadoExtraccion(
        numero_oc            = oc_lista,
        formato              = formato_enum,
        codigo_documento     = _str(raw.get("documento_id") or doc.get("codigo_documento_cliente")),
        numero_informe       = _str(raw.get("numero_informe") or doc.get("numero_informe")),
        proyecto             = _str(proj.get("nombre") or proj.get("proyecto")),
        cliente_directo      = _str(proj.get("cliente_directo") or proj.get("cliente") or raw.get("cliente")),
        cliente_final        = _str(proj.get("cliente_final")),
        inspector_nombre     = _str(raw.get("inspector_nombre") or insp.get("inspector_nombre")),
        inspector_empresa    = _str(raw.get("inspector_empresa") or insp.get("inspector_empresa")),
        proveedor            = _str(raw.get("proveedor") or insp.get("proveedor_instalacion")),
        fecha_inspeccion     = normalizar_fecha(_str(raw.get("fecha_informe") or raw.get("fecha_visita") or insp.get("fecha_visita"))),
        fecha_proxima_visita = normalizar_fecha(_str(raw.get("fecha_proxima_visita") or insp.get("fecha_proxima_visita"))),
        numero_visita        = insp.get("numero_visita") if isinstance(insp.get("numero_visita"), int) else None,
        estado               = estado,
        estado_oc            = _str(raw.get("estado_oc") or oc_data.get("estado_validacion") or oc_data.get("estado")),
        resumen_conclusion   = _str(res.get("resumen_conclusion")),
        recomendaciones      = _str(res.get("recomendaciones")),
        avance_programado_pct= res.get("avance_programado_pct"),
        avance_real_pct      = res.get("avance_real_pct"),
        equipos              = equipos_list,
        defectos             = defectos_list,
        alertas              = Alertas(
            tiene_ncr                  = bool(alertas_raw.get("tiene_ncr", False)) or len(defectos_list) > 0,
            tiene_retraso_gantt        = bool(alertas_raw.get("tiene_retraso_gantt", False)),
            tiene_punch_list           = bool(alertas_raw.get("tiene_punch_list", False)),
            equipos_no_aceptados       = bool(alertas_raw.get("equipos_no_aceptados", False)),
            oc_detenida                = bool(alertas_raw.get("oc_detenida", False)),
            problema_embalaje_despacho = bool(alertas_raw.get("problema_embalaje_despacho", False)),
            requiere_reinspeccion      = bool(alertas_raw.get("requiere_reinspeccion", False)),
        ),
        seguridad_conforme   = raw.get("seguridad_conforme"),
        tiene_fotos          = bool(raw.get("tiene_imagenes", False)) or bool(doc.get("tiene_fotos", False)),
        confianza            = confianza_val,
        ruta_pdf             = ruta_pdf,
        raw_json             = raw,
    )


def ejecutar_validacion_determinista(resultado: ResultadoExtraccion):
    if not resultado.numero_oc or resultado.numero_oc[0] == "SIN_OC":
        return
    try:
        tolerancias = db_manager.obtener_itp_por_oc(resultado.numero_oc[0])
        if not tolerancias:
            return
        if "avance_real_minimo_tolerado" in tolerancias and resultado.avance_real_pct is not None:
            if resultado.avance_real_pct < float(tolerancias["avance_real_minimo_tolerado"]):
                resultado.estado = EstadoInspeccion.RECHAZADO
                resultado.alertas.tiene_ncr = True
    except Exception as e:
        log.warning("Validación ITP omitida: %s", e)


def extraer(ruta_pdf: pathlib.Path) -> ResultadoExtraccion:
    pdf_bytes = ruta_pdf.read_bytes()
    raw       = _llamar_gemini(pdf_bytes, ruta_pdf.name)
    resultado = _validar_y_normalizar(raw, str(ruta_pdf))
    ejecutar_validacion_determinista(resultado)
    return resultado


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) < 2:
        sys.exit("Uso: python extractor_gemini.py archivo.pdf")
    ruta = pathlib.Path(sys.argv[1])
    if not ruta.is_file():
        sys.exit(f"Archivo no encontrado: {ruta}")
    r = extraer(ruta)
    print(json.dumps(asdict(r), ensure_ascii=False, indent=2, default=str))