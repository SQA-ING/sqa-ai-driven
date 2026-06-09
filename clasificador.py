"""
Clasificador automático de PDFs de inspección OC.
Mueve cada PDF a la carpeta correcta según el resultado de Gemini.

Estructura de carpetas resultante:
    pdfs_descargados/
    ├── Aprobados/
    │   └── OC-45001_20260513_reporte.pdf
    ├── Rechazados/
    │   └── OC-45002_20260513_reporte.pdf
    ├── En_Espera/
    │   └── OC-45003_20260513_reporte.pdf
    └── Revision_Manual/
        └── sin_oc_20260513_reporte.pdf
"""

import shutil
import logging
import pathlib
from datetime import datetime

log = logging.getLogger(__name__)

# Carpeta raíz donde viven los PDFs descargados
BASE_DIR = pathlib.Path("./pdfs_descargados")

# Carpetas de destino — alineadas con EstadoInspeccion del extractor
CARPETAS = {
    "aprobado":        BASE_DIR / "Aprobados",
    "rechazado":       BASE_DIR / "Rechazados",
    "en_espera":       BASE_DIR / "En_Espera",
    "revision_manual": BASE_DIR / "Revision_Manual",
}


def asegurar_carpetas():
    """Crea las carpetas de destino si no existen."""
    for carpeta in CARPETAS.values():
        carpeta.mkdir(parents=True, exist_ok=True)


def construir_nombre(resultado) -> str:
    """
    Genera un nombre descriptivo para el archivo clasificado.
    Formato: OC-45001_20260513_nombre_original.pdf

    numero_oc ahora es list[str] — se unen con guión si hay OC doble.
    """
    hoy = datetime.now().strftime("%Y%m%d")

    if resultado.numero_oc:
        oc_limpio = "-".join(
            str(oc).replace("/", "-").replace(" ", "_")
            for oc in resultado.numero_oc
        )
    else:
        oc_limpio = "sin_oc"

    nombre_original = pathlib.Path(resultado.ruta_pdf).name
    return f"{oc_limpio}_{hoy}_{nombre_original}"


def _resumen_alertas(resultado) -> str:
    """Genera string de alertas activas para el log."""
    alertas = resultado.alertas
    activas = []
    if alertas.tiene_ncr:                  activas.append("NCR")
    if alertas.tiene_retraso_gantt:        activas.append("RETRASO_GANTT")
    if alertas.tiene_punch_list:           activas.append("PUNCH_LIST")
    if alertas.equipos_no_aceptados:       activas.append("EQUIPOS_NO_ACEPTADOS")
    if alertas.oc_detenida:                activas.append("OC_DETENIDA")
    if alertas.problema_embalaje_despacho: activas.append("EMBALAJE")
    if alertas.requiere_reinspeccion:      activas.append("REINSPECCION")
    return ", ".join(activas) if activas else "ninguna"


def clasificar(resultado) -> pathlib.Path:
    """
    Mueve el PDF al directorio correspondiente según el estado.
    Devuelve la ruta final donde quedó el archivo.

    Uso:
        from clasificador import clasificar
        ruta_final = clasificar(resultado)
    """
    asegurar_carpetas()

    origen = pathlib.Path(resultado.ruta_pdf)
    if not origen.exists():
        log.error("Archivo no encontrado para clasificar: %s", origen)
        return origen

    estado = resultado.estado.value   # "aprobado" | "rechazado" | "en_espera" | "revision_manual"
    carpeta_destino = CARPETAS.get(estado, CARPETAS["revision_manual"])

    nombre_nuevo = construir_nombre(resultado)
    destino = carpeta_destino / nombre_nuevo

    # Si ya existe un archivo con ese nombre, agregar sufijo
    contador = 1
    while destino.exists():
        destino = carpeta_destino / f"{nombre_nuevo.replace('.pdf', '')}_{contador}.pdf"
        contador += 1

    shutil.move(str(origen), str(destino))

    log.info(
        "Clasificado → [%s] %s | Alertas: %s",
        estado.upper(),
        destino.name,
        _resumen_alertas(resultado),
    )

    return destino


def resumen_carpetas() -> dict:
    """Devuelve cuántos archivos hay en cada carpeta."""
    asegurar_carpetas()
    return {
        estado: len(list(carpeta.glob("*.pdf")))
        for estado, carpeta in CARPETAS.items()
    }
