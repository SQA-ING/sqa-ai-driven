"""
procesar_email_manual.py
Fuerza conexion por IP (no socket Cloud SQL) para correr localmente.
"""
import os

# DEBE ir ANTES de cualquier import del proyecto
os.environ['INSTANCE_CONNECTION_NAME'] = ''  # forzar IP mode

from dotenv import load_dotenv
load_dotenv()

import sys
import pathlib
sys.path.insert(0, '.')

from extractor_gemini import extraer
from db_manager import guardar_resultado

PDF_PATH = pathlib.Path('./pdfs_descargados/SCTWP2-2817-QA-QAC-510504_0.pdf')

print('Extrayendo con Gemini 2.5 Flash...')
resultado = extraer(PDF_PATH)
print(f'OC:       {resultado.numero_oc}')
print(f'Proyecto: {resultado.proyecto}')
print(f'Cliente:  {resultado.cliente_final}')
print(f'Estado:   {resultado.estado}')
print(f'Defectos: {len(resultado.defectos)}')
print()
print('Guardando en DB...')
informe_id = guardar_resultado(resultado, str(PDF_PATH), 'admin@sqaingenieros.com')
print(f'INFORME GUARDADO — ID: {informe_id}')
