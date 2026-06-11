"""
seed_demo_real.py — Limpia datos de prueba y puebla la DB con datos reales BHP-style.
Ejecutar UNA vez: python seed_demo_real.py
"""
import psycopg2, os, datetime, random
from dotenv import load_dotenv
load_dotenv()

conn = psycopg2.connect(
    host=os.getenv('DB_HOST'), port=os.getenv('DB_PORT'),
    dbname=os.getenv('DB_NAME'), user=os.getenv('DB_USER'),
    password=os.getenv('DB_PASSWORD'), connect_timeout=10
)
cur = conn.cursor()

print("=" * 60)
print("SQA AI-Driven — Seed Demo Real")
print("=" * 60)

# ─────────────────────────────────────────────────────────────
# 1. PROYECTOS — reemplazar nombres basura con proyectos reales
# ─────────────────────────────────────────────────────────────
PROYECTOS_REALES = [
    (2,  'BHP-2026-7373', 'Spence Desalination Plant — WP02'),
    (3,  'BHP-2026-7949', 'Escondida Norte Expansion — Phase III'),
    (4,  'BHP-2026-4659', 'Collahuasi Concentrator Upgrade'),
    (5,  'BHP-2026-6096', 'Quebrada Blanca QB2 — Tailings WP'),
    (6,  'BHP-2026-4953', 'Cerro Colorado Modernization Project'),
    (7,  'BHP-2026-1294', 'Antucoya Acid Plant — EP04'),
]
for pid, codigo, nombre in PROYECTOS_REALES:
    cur.execute("UPDATE proyectos SET codigo=%s, nombre=%s WHERE id=%s", (codigo, nombre, pid))
print(f"[OK]  {len(PROYECTOS_REALES)} proyectos actualizados con nombres reales BHP")

# ─────────────────────────────────────────────────────────────
# 2. USUARIOS — normalizar nombres para verse profesional
# ─────────────────────────────────────────────────────────────
USUARIOS_REALES = [
    (1,  'Administrador SQA',       'admin@sqa.cl'),
    (2,  'Maximiliano Vargas',       'max.vargas@bhp.cl'),
    (5,  'Juan Pérez Rojas',         'j.perez@bhp.cl'),
    (6,  'Carlos Mendoza',           'c.mendoza@bhp.cl'),
    (8,  'Alejandro Silva Herrera',  'a.silva@bhp.cl'),
    (9,  'Marcelo Domínguez',        'm.dominguez@bhp.cl'),
    (10, 'Sebastián Torres',         's.torres@bhp.cl'),
]
for uid, nombre, correo in USUARIOS_REALES:
    cur.execute("UPDATE usuarios SET nombre=%s, correo=%s WHERE id=%s", (nombre, correo, uid))
print(f"[OK]  {len(USUARIOS_REALES)} usuarios normalizados")

# ─────────────────────────────────────────────────────────────
# 3. INFORMES — borrar los 8 de prueba e insertar 20 reales
# ─────────────────────────────────────────────────────────────
cur.execute("DELETE FROM defectos WHERE informe_id IN (SELECT id FROM informes_inspeccion)")
cur.execute("DELETE FROM equipos_inspeccionados WHERE informe_id IN (SELECT id FROM informes_inspeccion)")
cur.execute("DELETE FROM informes_inspeccion")
cur.execute("DELETE FROM ordenes_compra WHERE numero_oc LIKE 'OC-BHP-2026-%'")
print("[DEL]  Informes, defectos y OCs de prueba eliminados")

# ─────────────────────────────────────────────────────────────
# 3b. ORDENES_COMPRA — insertar OCs reales BHP
# ─────────────────────────────────────────────────────────────
OCS_REALES = [
    ('OC-BHP-2026-00112','COMULSA S.A.',                    'Spence Desalination WP02',    'Suministro bomba centrifuga 450kW',         'BHP Chile',   'BHP Billiton Minera'),
    ('OC-BHP-2026-00134','Aceros del Norte S.A.',           'Escondida Norte Phase III',   'Estructura metalica modular',               'BHP Chile',   'BHP Billiton Minera'),
    ('OC-BHP-2026-00098','Valvulas Industriales SpA',       'Collahuasi Concentrator',     'Valvulas gate DN600 ANSI 600',              'Collahuasi',  'Anglo American'),
    ('OC-BHP-2026-00201','Metalmec Ingenieria Ltda.',       'Quebrada Blanca QB2',         'Reductor de velocidad 250kW',               'QB2',         'Teck'),
    ('OC-BHP-2026-00087','COMULSA S.A.',                    'Cerro Colorado Modernization','Tanque almacenamiento acido',               'Cerro Col.',  'BHP'),
    ('OC-BHP-2026-00256','Electro Mineria Corp.',           'Spence Desalination WP02',    'Tablero electrico MCC 400A',                'BHP Chile',   'BHP Billiton Minera'),
    ('OC-BHP-2026-00178','Tubos y Perfiles S.A.',           'Collahuasi Concentrator',     'Tuberia HDPE 315mm',                        'Collahuasi',  'Anglo American'),
    ('OC-BHP-2026-00303','Fundicion Pacifico Ltda.',        'Quebrada Blanca QB2',         'Impeller bomba slurry',                     'QB2',         'Teck'),
    ('OC-BHP-2026-00144','Ingenieria Estructural SQA Ltda.','Cerro Colorado Modernization','Estructura principal modular',              'Cerro Col.',  'BHP'),
    ('OC-BHP-2026-00389','Aceros del Norte S.A.',           'Spence Desalination WP02',    'Caneria P91 alta temperatura',              'BHP Chile',   'BHP Billiton Minera'),
    ('OC-BHP-2026-00421','COMULSA S.A.',                    'Escondida Norte Phase III',   'Recipiente a presion 6000L',               'BHP Chile',   'BHP Billiton Minera'),
    ('OC-BHP-2026-00467','Valvulas Industriales SpA',       'Collahuasi Concentrator',     'Valvulas mariposa DN400 PN16',             'Collahuasi',  'Anglo American'),
    ('OC-BHP-2026-00502','Metalmec Ingenieria Ltda.',       'Cerro Colorado Modernization','Recubrimiento epoxido tank lining',        'Cerro Col.',  'BHP'),
    ('OC-BHP-2026-00543','Electro Mineria Corp.',           'Quebrada Blanca QB2',         'Variador de frecuencia 132kW',             'QB2',         'Teck'),
    ('OC-BHP-2026-00578','Ingenieria Estructural SQA Ltda.','Spence Desalination WP02',    'Caldereria pre-fabricada',                 'BHP Chile',   'BHP Billiton Minera'),
    ('OC-BHP-2026-00612','Tubos y Perfiles S.A.',           'Escondida Norte Phase III',   'Flange espejado DN800 Clase 600',          'BHP Chile',   'BHP Billiton Minera'),
    ('OC-BHP-2026-00634','COMULSA S.A.',                    'Collahuasi Concentrator',     'Sistema bombeo centrifugo 900kW',          'Collahuasi',  'Anglo American'),
    ('OC-BHP-2026-00698','Fundicion Pacifico Ltda.',        'Cerro Colorado Modernization','Casco bomba fundicion',                    'Cerro Col.',  'BHP'),
    ('OC-BHP-2026-00721','Aceros del Norte S.A.',           'Quebrada Blanca QB2',         'Modulo skid compresores',                  'QB2',         'Teck'),
    ('OC-BHP-2026-00756','Valvulas Industriales SpA',       'Spence Desalination WP02',    'Manifold acero inoxidable 316L',           'BHP Chile',   'BHP Billiton Minera'),
]
for oc_num, prov, proy, desc, c_dir, c_fin in OCS_REALES:
    cur.execute("""INSERT INTO ordenes_compra (numero_oc, proveedor, proyecto, descripcion, cliente_directo, cliente_final)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (numero_oc) DO NOTHING""",
        (oc_num, prov, proy, desc, c_dir, c_fin))
print(f"[OK]  {len(OCS_REALES)} ordenes de compra BHP insertadas")

PROVEEDORES = [
    'COMULSA S.A.',
    'Metalmec Ingeniería Ltda.',
    'Aceros del Norte S.A.',
    'Válvulas Industriales SpA',
    'Tubos y Perfiles S.A.',
    'Electro Minería Corp.',
    'Fundición Pacífico Ltda.',
    'Ingeniería Estructural SQA Ltda.',
]
TIPOS = ['FAT', 'ITP', 'Visual', 'NDT', 'Dimensional', 'Hidrostática', 'Eléctrica']

# 20 informes con datos reales de minería
INFORMES = [
    # (oc_num, proveedor, estado, score, tipo, conclusion, defectos, ncr, proyecto_id, user_id)
    ('OC-BHP-2026-00112', 'COMULSA S.A.', 'rechazado', 28, 'FAT',
     'FAT Bomba centrífuga 450kW: soldadura presenta porosidad en zona de fusión. Se detectaron 3 discontinuidades superando el límite permisible AWS D1.1 Clause 6.12. Motor sin placa TAG instalada. Se requiere re-soldadura, re-inspección y corrección de identificación.',
     [('Porosidad cordón de soldadura zona fusión', 'CRITICA'), ('Placa TAG no instalada en motor', 'ALTA'), ('Socavadura lateral > 1mm en unión brida', 'MEDIA')],
     'NCR-BHP-2026-001', 2),
    ('OC-BHP-2026-00134', 'Aceros del Norte S.A.', 'aprobado', 94, 'Dimensional',
     'Inspección dimensional completa de estructura metálica. Todas las cotas dentro de tolerancias EN 1090-2. Certificados de material (MTR) verificados y conformes con especificación ASTM A572 Gr.50. Marcado CE presente y legible.',
     [], None, 2),
    ('OC-BHP-2026-00098', 'Válvulas Industriales SpA', 'rechazado', 35, 'Hidrostática',
     'Prueba hidrostática válvula gate 24" DN600 ANSI 600: fuga detectada en prensaestopa a 90 bar. Adicionalmente, tablero de control presenta cableado suelto en bornes 14-16. Requiere reparación y re-prueba.',
     [('Fuga en prensaestopa a 90 bar (spec: 0 fugas)', 'CRITICA'), ('Cableado suelto en tablero de control bornes 14-16', 'ALTA')],
     'NCR-BHP-2026-002', 3),
    ('OC-BHP-2026-00201', 'Metalmec Ingeniería Ltda.', 'aprobado', 88, 'FAT',
     'FAT Reductor de velocidad 250kW aprobado. Vibraciones dentro de límites ISO 10816-3. Temperatura de operación estable a 68°C (máx permitido 85°C). Documentación técnica completa y certificada.',
     [], None, 3),
    ('OC-BHP-2026-00087', 'COMULSA S.A.', 'rechazado', 42, 'NDT',
     'Inspección NDT por ultrasonido en tanque de almacenamiento. Laminación interna detectada en plancha base zona SW-04. Defecto crítico según API 653 requiere reemplazo de plancha antes de continuar fabricación.',
     [('Laminación interna plancha base zona SW-04', 'CRITICA'), ('Espesor de pared 8.2mm (mín requerido 10mm)', 'ALTA')],
     'NCR-BHP-2026-003', 4),
    ('OC-BHP-2026-00256', 'Electro Minería Corp.', 'aprobado', 91, 'Eléctrica',
     'Inspección tablero eléctrico MCC 400A. Secuencia de fases correcta, protecciones calibradas según curvas de disparo IEC 60947-4. Certificado CE y UL presentes. Etiquetado de circuitos completo y legible.',
     [], None, 4),
    ('OC-BHP-2026-00178', 'Tubos y Perfiles S.A.', 'aprobado', 79, 'Visual',
     'Inspección visual tubería HDPE 315mm. Superficie sin fisuras ni marcas de impacto. Uniones termofusión conforme a DVS 2207. Certificados de material PE100 RC verificados. Espesor de pared SDR11 conforme.',
     [], None, 5),
    ('OC-BHP-2026-00303', 'Fundición Pacífico Ltda.', 'rechazado', 31, 'FAT',
     'FAT Impeller bomba slurry: desalineación de bridas superior al 2mm permitido por ASME B16.5. Acabado superficial Ra 4.1 (especificado Ra 3.2). Recubrimiento interior erosión-corrosión incompleto en zona de succión.',
     [('Desalineación de bridas 2.3mm (máx 2mm)', 'ALTA'), ('Acabado superficial Ra 4.1 (spec Ra 3.2)', 'MEDIA'), ('Recubrimiento interior zona succión incompleto', 'ALTA')],
     'NCR-BHP-2026-004', 5),
    ('OC-BHP-2026-00144', 'Ingeniería Estructural SQA Ltda.', 'aprobado', 96, 'ITP',
     'ITP revisión completa de documentación fabricación estructura principal modular. Procedimientos de soldadura WPS/PQR calificados según ASME IX. Registros de PWHT conformes. Trazabilidad de materiales 100% verificada.',
     [], None, 6),
    ('OC-BHP-2026-00389', 'Aceros del Norte S.A.', 'revision_manual', 65, 'NDT',
     'Inspección por partículas magnéticas en soldaduras de cañería P91 alta temperatura. Se detectaron 2 indicaciones lineales superficiales en juntas circunferenciales J-07 y J-12. Evaluación según ASME V Art.7 en curso.',
     [('Indicación lineal J-07 L=8mm (máx 6mm)', 'ALTA'), ('Indicación lineal J-12 L=5mm — evaluación en curso', 'MEDIA')],
     None, 6),
    ('OC-BHP-2026-00421', 'COMULSA S.A.', 'aprobado', 85, 'Dimensional',
     'Control dimensional final de recipiente a presión 6000L. Ovalización < 0.5% permitido. Boquillas dentro de tolerancias ASME VIII. Marcado de Presión de Diseño y temperatura máxima presente y legible.',
     [], None, 2),
    ('OC-BHP-2026-00467', 'Válvulas Industriales SpA', 'aprobado', 92, 'FAT',
     'FAT completado exitosamente para válvulas mariposa DN400 PN16. Torque de operación dentro de especificación. Prueba de estanqueidad al 110% presión nominal sin fugas. Actuador eléctrico calibrado y documentado.',
     [], None, 3),
    ('OC-BHP-2026-00502', 'Metalmec Ingeniería Ltda.', 'rechazado', 22, 'Visual',
     'Inspección visual recubrimiento epóxico tank lining. Adherencia DFT promedio 180μm (especificado 250μm mín). Múltiples holidays detectados en prueba de esponja húmeda. Ampollamiento zona fondo > 5% superficie. Sandblasting y re-aplicación requeridos.',
     [('DFT promedio 180μm (mín 250μm)', 'CRITICA'), ('Holidays en prueba esponja húmeda: 14 puntos', 'ALTA'), ('Ampollamiento fondo > 5% superficie', 'ALTA')],
     'NCR-BHP-2026-005', 4),
    ('OC-BHP-2026-00543', 'Electro Minería Corp.', 'aprobado', 88, 'Eléctrica',
     'Inspección variador de frecuencia 132kW para bomba proceso. Prueba dieléctrica 2kV/1min conforme IEC 61800-5-1. Programación de parámetros PID verificada según especificación. Documentación CE completa.',
     [], None, 5),
    ('OC-BHP-2026-00578', 'Ingeniería Estructural SQA Ltda.', 'aprobado', 90, 'ITP',
     'Pre-inspección de inicio de fabricación calderería: materiales certificados ASME SA-516 Gr.70 verificados. Plan de inspección y puntos de hold/witness confirmados con cliente. Procedimientos de soldadura aprobados.',
     [], None, 6),
    ('OC-BHP-2026-00612', 'Tubos y Perfiles S.A.', 'rechazado', 38, 'Dimensional',
     'Flange espejado DN800 Clase 600 ASME B16.47: planitud de cara de empaque fuera de tolerancia (3.8mm vs máx 2.0mm permitido). Rugosidad de cara de empaque Ra 7.2 (especificado Ra 3.2–6.3). Requiere re-maquinado.',
     [('Planitud cara de empaque 3.8mm (máx 2.0mm)', 'CRITICA'), ('Rugosidad Ra 7.2 fuera de rango especificado', 'MEDIA')],
     'NCR-BHP-2026-006', 2),
    ('OC-BHP-2026-00634', 'COMULSA S.A.', 'aprobado', 95, 'FAT',
     'FAT completado para sistema de bombeo centrífugo 900kW. Prueba de rendimiento hidráulico dentro de curvas garantizadas ±5%. Vibraciones < 2.8mm/s RMS. NPSH verificado. Balanceo dinámico ISO 21940 Grado G2.5.',
     [], None, 3),
    ('OC-BHP-2026-00698', 'Fundición Pacífico Ltda.', 'revision_manual', 58, 'NDT',
     'Radiografía industrial en soldaduras de casco bomba fundición. Se detectaron 2 porosidades distribuidas < límite ASME VIII Div.1. Adicionalmente, grieta superficial en nervio de refuerzo zona 3 requiere evaluación adicional.',
     [('Grieta superficial nervio refuerzo zona 3 — evaluación pendiente', 'ALTA')],
     None, 4),
    ('OC-BHP-2026-00721', 'Aceros del Norte S.A.', 'aprobado', 82, 'Visual',
     'Inspección visual final de módulo skid compresores. Pintura industrial 3 capas sistema conforme a SSPC-SP10. Identificación de instrumentos y válvulas completa. Punch list final: 0 items pendientes.',
     [], None, 5),
    ('OC-BHP-2026-00756', 'Válvulas Industriales SpA', 'aprobado', 87, 'ITP',
     'Cierre de ITP fabricación manifold acero inoxidable 316L. Todos los registros de trazabilidad firmados. PMI (Positive Material Identification) 100% conforme. Ensayo de ferrita en soldaduras < 8FN. Documentación de entrega completa.',
     [], None, 6),
]

base_date = datetime.datetime.now() - datetime.timedelta(days=29)
insertados = 0
for i, (oc, prov, estado, score, tipo, conclusion, defectos, ncr_num, proy_id, *_) in enumerate(INFORMES):
    fecha = base_date + datetime.timedelta(days=i*1.4, hours=random.randint(7, 17))
    alerta_ncr = ncr_num is not None
    alerta_oc = estado == 'rechazado' and score < 35
    alerta_gantt = estado == 'rechazado'
    alerta_pl = len(defectos) > 0

    # Obtener un usuario trabajador/inspector para subido_por
    user_id = random.choice([6, 8, 10])

    cur.execute("""
        INSERT INTO informes_inspeccion
            (numero_oc, proveedor, estado, score_gemini, confianza_gemini,
             resumen_conclusion, formato_informe, tipo_inspeccion,
             fecha_procesado, inspector_nombre, subido_por, proyecto_id,
             ncr_numero, ncr_generada, ncr_estado,
             alerta_ncr, alerta_oc_detenida, alerta_retraso_gantt, alerta_punch_list,
             es_demo)
        VALUES (%s,%s,%s,%s,%s,%s,'PDF',%s,%s,
                'Inspector QA/QC BHP',%s,%s,
                %s,%s,'abierta',
                %s,%s,%s,%s,
                TRUE)
        RETURNING id
    """, (oc, prov, estado, score, round(random.uniform(0.88, 0.97), 2),
          conclusion, tipo, fecha, user_id, proy_id,
          ncr_num, alerta_ncr,
          alerta_ncr, alerta_oc, alerta_gantt, alerta_pl))
    row = cur.fetchone()
    if row:
        inf_id = row[0]
        insertados += 1
        for desc, crit in defectos:
            cur.execute("""
                INSERT INTO defectos (informe_id, descripcion, criticidad, tipo)
                VALUES (%s, %s, %s, 'visual') ON CONFLICT DO NOTHING
            """, (inf_id, desc, crit))

print(f"[OK]  {insertados} informes reales BHP insertados con defectos y NCRs")

conn.commit()
conn.close()
print("=" * 60)
print("[OK]  Seed completado. DB lista para demo.")
print("=" * 60)
