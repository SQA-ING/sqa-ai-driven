"""
Módulo de almacenamiento de PDFs en Google Cloud Storage.
Sube, descarga y genera URLs de visualización para los PDFs de inspección.
"""

import os
import logging
from datetime import timedelta
from google.cloud import storage

log = logging.getLogger(__name__)

BUCKET_NAME = os.getenv("GCS_BUCKET", "sqa-ai-driven-pdfs")
_client = None


def _get_client():
    global _client
    if not _client:
        _client = storage.Client()
    return _client


def subir_pdf(archivo_bytes: bytes, nombre_archivo: str, metadata: dict = None) -> str:
    """
    Sube un PDF al bucket y retorna la ruta GCS.
    metadata: dict opcional con info adicional (oc, proveedor, usuario_id, etc.)
    """
    try:
        client = _get_client()
        bucket = client.bucket(BUCKET_NAME)
        blob_path = f"pdfs/{nombre_archivo}"
        blob = bucket.blob(blob_path)
        blob.upload_from_string(archivo_bytes, content_type="application/pdf")

        if metadata:
            blob.metadata = {k: str(v) for k, v in metadata.items()}
            blob.patch()

        log.info("PDF subido a GCS: %s (%d bytes)", blob_path, len(archivo_bytes))
        return blob_path
    except Exception as e:
        log.error("Error subiendo PDF a GCS: %s", e)
        return ""


def descargar_pdf(blob_path: str) -> bytes:
    """Descarga un PDF del bucket y retorna los bytes."""
    try:
        client = _get_client()
        bucket = client.bucket(BUCKET_NAME)
        blob = bucket.blob(blob_path)
        return blob.download_as_bytes()
    except Exception as e:
        log.error("Error descargando PDF de GCS: %s", e)
        return None


def generar_url_temporal(blob_path: str, minutos: int = 30) -> str:
    """Genera una URL firmada temporal para ver/descargar el PDF."""
    try:
        client = _get_client()
        bucket = client.bucket(BUCKET_NAME)
        blob = bucket.blob(blob_path)
        url = blob.generate_signed_url(
            version="v4",
            expiration=timedelta(minutes=minutos),
            method="GET",
        )
        return url
    except Exception as e:
        log.error("Error generando URL firmada: %s", e)
        return ""


def listar_pdfs(prefijo: str = "pdfs/") -> list:
    """Lista todos los PDFs en el bucket."""
    try:
        client = _get_client()
        bucket = client.bucket(BUCKET_NAME)
        blobs = bucket.list_blobs(prefix=prefijo)
        return [{"nombre": b.name, "size": b.size, "fecha": str(b.updated)} for b in blobs]
    except Exception as e:
        log.error("Error listando PDFs: %s", e)
        return []
