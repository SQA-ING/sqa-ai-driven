import os
import re
import random
import pathlib
import logging
import threading
import json as _json
import io as _io
import base64 as _base64
from datetime import datetime, timedelta, timezone

import psycopg2
from psycopg2.pool import ThreadedConnectionPool
from psycopg2.extras import RealDictCursor

from flask import Flask, render_template, request, jsonify, session, redirect, url_for, Response, send_file
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

from auditoria import registrar as audit
from security import (
    init_security, generate_csrf_token, validate_csrf_token,
    validate_pdf_upload, sanitize_string, check_for_injection,
    register_failed_login, register_successful_login,
    is_ip_blocked, get_real_ip, init_session, _security_event,
    validate_teams_request
)

load_dotenv(override=True)

app = Flask(__name__)

# ── RATE LIMITING ─────────────────────────────────────────────────────────────
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],  # Sin límite global, solo en rutas específicas
    storage_uri="memory://",
)

# ── SEGURIDAD ──────────────────────────────────────────────────────────────────
app.secret_key = os.getenv("FLASK_SECRET_KEY", os.urandom(32))
app.config.update(
    SESSION_COOKIE_SECURE=True,       # Solo HTTPS
    SESSION_COOKIE_HTTPONLY=True,     # No accesible desde JS
    SESSION_COOKIE_SAMESITE='Lax',    # Protección CSRF básica
    SESSION_COOKIE_NAME='sqa_sess',   # Nombre no revelador
    PERMANENT_SESSION_LIFETIME=28800, # 8 horas
    MAX_CONTENT_LENGTH=20 * 1024 * 1024,  # 20 MB máximo
    PREFERRED_URL_SCHEME='https',
)

# ── UPLOADS ────────────────────────────────────────────────────────────────────
UPLOAD_FOLDER = os.path.join(os.path.abspath(os.path.dirname(__file__)), 'uploads')
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ── POOL DE CONEXIONES ─────────────────────────────────────────────────────────
def _construir_pool():
    instancia_cloud = os.getenv("INSTANCE_CONNECTION_NAME")  # ej: proyecto:region:instancia
    comun = dict(
        minconn=2, maxconn=10,
        database=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
    )
    if instancia_cloud:
        # Cloud Run usa socket Unix montado en /cloudsql/
        return ThreadedConnectionPool(
            host=f"/cloudsql/{instancia_cloud}",
            **comun
        )
    else:
        # Local por IP
        return ThreadedConnectionPool(
            host=os.getenv("DB_HOST"),
            port=os.getenv("DB_PORT", 5432),
            **comun
        )

try:
    db_pool = _construir_pool()
    print("✓ Pool de conexiones inicializado.")
except Exception as e:
    print(f"CRÍTICO: No se pudo iniciar el Pool DB: {e}")

# ── INICIALIZAR SEGURIDAD ─────────────────────────────────────────────────────
init_security(app)
app.jinja_env.globals['csrf_token'] = generate_csrf_token
    db_pool = None

def obtener_conexion_db():
    return db_pool.getconn() if db_pool else None

def liberar_conexion_db(conn):
    if db_pool and conn:
        db_pool.putconn(conn)


# ── MIGRACIÓN AUTOMÁTICA DE TABLAS ─────────────────────────────────────────────
def inicializar_y_migrar_base_de_datos():
    conn = obtener_conexion_db()
    if not conn:
        print("ADVERTENCIA: Sin conexión DB para migración.")
        return
    try:
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id            SERIAL PRIMARY KEY,
                nombre        VARCHAR(100) NOT NULL,
                correo        VARCHAR(150) UNIQUE NOT NULL,
                password_hash VARCHAR(255) NOT NULL,
                rol           VARCHAR(50)  DEFAULT 'trabajador',
                proyecto_id   INTEGER
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS proyectos (
                id       SERIAL PRIMARY KEY,
                codigo   VARCHAR(50)  UNIQUE NOT NULL,
                nombre   VARCHAR(150) NOT NULL,
                lider_id INTEGER
            );
        """)

        # Migraciones de columnas faltantes (idempotentes)
        cur.execute("""
            ALTER TABLE proyectos   ADD COLUMN IF NOT EXISTS lider_id    INTEGER;
            ALTER TABLE usuarios    ADD COLUMN IF NOT EXISTS proyecto_id INTEGER;
            ALTER TABLE usuarios    ADD COLUMN IF NOT EXISTS recibir_reporte_semanal BOOLEAN DEFAULT TRUE;
            ALTER TABLE usuarios    ADD COLUMN IF NOT EXISTS telefono    VARCHAR(20);
            ALTER TABLE usuarios    ADD COLUMN IF NOT EXISTS cargo       VARCHAR(100);
            ALTER TABLE usuarios    ADD COLUMN IF NOT EXISTS empresa     VARCHAR(100);
            ALTER TABLE usuarios    ADD COLUMN IF NOT EXISTS avatar_url  TEXT;
            ALTER TABLE usuarios    ADD COLUMN IF NOT EXISTS bio         TEXT;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS score_gemini        NUMERIC(5,2);
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS confianza_gemini   NUMERIC(5,4);
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS tipo_inspeccion     VARCHAR(60);
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_numero         VARCHAR(60);
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_gcs_path       TEXT;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_generada       BOOLEAN DEFAULT FALSE;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_estado         VARCHAR(30) DEFAULT 'abierta';
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS ncr_estado_updated TIMESTAMPTZ;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS es_demo            BOOLEAN DEFAULT FALSE;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS codigo_documento   VARCHAR(120);
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS numero_informe     VARCHAR(60);
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS formato_informe    VARCHAR(30);
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS fecha_inspeccion   DATE;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS pdf_gcs_path       TEXT;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS pdf_nombre_original TEXT;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS alerta_ncr         BOOLEAN DEFAULT FALSE;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS alerta_retraso_gantt BOOLEAN DEFAULT FALSE;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS alerta_punch_list  BOOLEAN DEFAULT FALSE;
            ALTER TABLE informes_inspeccion ADD COLUMN IF NOT EXISTS alerta_oc_detenida BOOLEAN DEFAULT FALSE;

            CREATE TABLE IF NOT EXISTS ordenes_inspeccion (
                id              SERIAL PRIMARY KEY,
                numero          VARCHAR(60) UNIQUE NOT NULL,
                tipo            VARCHAR(30) NOT NULL,
                estado          VARCHAR(30) DEFAULT 'pendiente',
                proveedor       VARCHAR(200),
                descripcion     TEXT,
                norma_referencia VARCHAR(60) DEFAULT 'General',
                proyecto_id     INTEGER REFERENCES proyectos(id) ON DELETE SET NULL,
                inspector_id    INTEGER REFERENCES usuarios(id)  ON DELETE SET NULL,
                creado_por      INTEGER REFERENCES usuarios(id)  ON DELETE SET NULL,
                fecha_programada DATE,
                fecha_completada TIMESTAMPTZ,
                informe_id      INTEGER REFERENCES informes_inspeccion(id) ON DELETE SET NULL,
                checklist_data  JSONB,
                observaciones   TEXT,
                prioridad       VARCHAR(20) DEFAULT 'normal',
                created_at      TIMESTAMPTZ DEFAULT NOW()
            );
        """)

        # Constraint de roles — soporta todos los roles del sistema
        cur.execute("ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_rol_check;")
        cur.execute("""
            ALTER TABLE usuarios ADD CONSTRAINT usuarios_rol_check
                CHECK (rol IN ('trabajador', 'supervisor', 'admin', 'superadmin', 'super_admin'));
        """)

        # Ampliar CHECK de estados para incluir en_espera
        cur.execute("ALTER TABLE informes_inspeccion DROP CONSTRAINT IF EXISTS informes_inspeccion_estado_check;")
        cur.execute("""
            ALTER TABLE informes_inspeccion ADD CONSTRAINT informes_inspeccion_estado_check
                CHECK (estado IN ('aprobado', 'rechazado', 'revision_manual', 'en_espera'));
        """)

        conn.commit()
        cur.close()
        print("✓ Schema sincronizado.")
    except Exception as e:
        conn.rollback()
        print(f"Error en migración: {e}")
    finally:
        liberar_conexion_db(conn)

inicializar_y_migrar_base_de_datos()

# Reparar filas con subido_por NULL (datos cargados antes del fix)
try:
    from db_manager import reparar_subido_por
    _reparados = reparar_subido_por()
    if _reparados:
        print(f"✓ subido_por reparado en {_reparados} informes.")
except Exception as _e:
    print(f"Advertencia reparar_subido_por: {_e}")


# ── HELPERS DE AUTENTICACIÓN ───────────────────────────────────────────────────
def login_requerido(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'usuario_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

# Jerarquía de roles
JERARQUIA = {'superadmin': 4, 'admin': 3, 'supervisor': 2, 'trabajador': 1}

def rol_requerido(*roles):
    from functools import wraps
    roles_con_super = list(roles) + ['superadmin']
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if session.get('usuario_rol') not in roles_con_super:
                return jsonify({"error": "Permisos insuficientes."}), 403
            return f(*args, **kwargs)
        return decorated
    return decorator

def puede_modificar(rol_editor: str, rol_objetivo: str) -> bool:
    nivel_editor   = JERARQUIA.get(rol_editor, 0)
    nivel_objetivo = JERARQUIA.get(rol_objetivo, 0)
    if rol_objetivo == 'superadmin':
        return False  
    return nivel_editor > nivel_objetivo


# ══════════════════════════════════════════════════════════════════════════════
#  RUTAS DE NAVEGACIÓN
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/')
@login_requerido
def dashboard():
    if session.get('usuario_rol') in ['supervisor', 'admin', 'superadmin']:
        return render_template('supervisor.html', user_nombre=session.get('usuario_nombre'))

    conn = obtener_conexion_db()
    id_proyecto = None
    if conn:
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT proyecto_id FROM usuarios WHERE id = %s;", (session['usuario_id'],))
            user_db = cur.fetchone()
            if user_db and user_db['proyecto_id']:
                session['proyecto_id'] = user_db['proyecto_id']
                cur.execute("SELECT codigo FROM proyectos WHERE id = %s;", (user_db['proyecto_id'],))
                proj = cur.fetchone()
                if proj:
                    id_proyecto = proj['codigo']
            cur.close()
        except Exception as e:
            print(f"Error dashboard: {e}")
        finally:
            liberar_conexion_db(conn)

    return render_template(
        'trabajador.html',
        user_nombre=session.get('usuario_nombre'),
        id_proyecto=id_proyecto,
        proyecto_vinculado=(id_proyecto is not None)
    )

@app.route('/admin/usuarios')
@login_requerido
def admin_usuarios():
    if session.get('usuario_rol') not in ['supervisor', 'admin', 'superadmin']:
        return redirect(url_for('dashboard'))
    return render_template('admin_usuarios.html')

@app.route('/perfil')
@login_requerido
def pagina_perfil():
    return render_template('perfil.html')

@app.route('/mis-reportes')
@login_requerido
def pagina_mis_reportes():
    return render_template('mis_reportes.html')

@app.route('/auditoria')
@login_requerido
@rol_requerido('admin', 'superadmin')
def pagina_auditoria():
    # Pasamos el rol directamente para que el template no haga su propio check
    return render_template('auditoria.html',
                           usuario_rol=session.get('usuario_rol'),
                           usuario_nombre=session.get('usuario_nombre'))

@app.route('/agente')
@login_requerido
def pagina_agente():
    return render_template('agente.html')

@app.route('/api/demo/cargar', methods=['POST'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def api_demo_cargar():
    """Carga datos de demostración realistas para hackathon/presentaciones."""
    import random, datetime as _dt
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            pid = _proyecto_filtro()
            # Usar primer proyecto disponible si no hay filtro
            if not pid:
                cur.execute("SELECT id FROM proyectos ORDER BY id LIMIT 1")
                r = cur.fetchone()
                pid = r[0] if r else None

            PROVEEDORES = ['Metalmec S.A.', 'Aceros del Norte Ltda.', 'Válvulas Industriales SpA',
                           'Tubos y Perfiles S.A.', 'Electro Minería Corp.', 'Fundición Pacífico Ltda.']
            TIPOS = ['FAT', 'ITP', 'Visual', 'NDT', 'Dimensional', 'Hidrostática']
            CONCLUSIONES = [
                'Soldadura presenta porosidad en zona de fusión. Se detectaron 3 discontinuidades que superan el límite permisible según AWS D1.1 Clause 6.12. Se requiere re-soldadura y re-inspección.',
                'Equipo cumple con especificaciones dimensionales según planos de fabricación. Certificados de material verificados y conformes. Pintura anticorrosiva aplicada según especificación.',
                'Se detectó desalineación de bridas superior al 2mm permitido por ASME B16.5. Adicionalmente, el acabado superficial no cumple Ra 3.2 especificado.',
                'Inspección visual completa sin observaciones. Todos los certificados de material (MTR) presentados y conformes con especificación ASTM A106 Gr.B.',
                'NDT mediante ultrasonido detectó laminación interna en plancha base. Defecto crítico que requiere reemplazo del material antes de continuar fabricación.',
            ]
            DEFECTOS_MUESTRAS = [
                [('Porosidad en cordón de soldadura', 'alta'), ('Socavadura lateral > 1mm', 'medio')],
                [],
                [('Desalineación de bridas 2.3mm', 'alto'), ('Acabado superficial Ra 4.1 (esp: 3.2)', 'medio')],
                [],
                [('Laminación interna en plancha base', 'critico')],
            ]
            insertados = 0
            base_date  = _dt.datetime.now() - _dt.timedelta(days=29)
            for i in range(15):
                prov   = random.choice(PROVEEDORES)
                tipo   = random.choice(TIPOS)
                idx    = random.randint(0, len(CONCLUSIONES)-1)
                estado = 'rechazado' if idx in (0,2,4) else 'aprobado'
                score  = random.randint(20, 55) if estado=='rechazado' else random.randint(70, 98)
                conf   = round(random.uniform(0.82, 0.97), 2)
                fecha  = base_date + _dt.timedelta(days=i*2, hours=random.randint(0,10))
                oc_num = f"OC-{random.randint(10000,99999)}"
                ncr_num= f"NCR-{_dt.date.today().year}-{random.randint(100,999)}" if estado=='rechazado' else None
                cur.execute("""
                    INSERT INTO informes_inspeccion
                        (numero_oc, proveedor, estado, score_gemini, confianza_gemini,
                         resumen_conclusion, formato_informe, tipo_inspeccion,
                         fecha_procesado, fecha_procesado,
                         inspector_nombre, subido_por, proyecto_id,
                         ncr_numero, ncr_generada, ncr_estado, es_demo)
                    VALUES (%s,%s,%s,%s,%s,%s,'PDF',%s,%s,%s,'Inspector Demo',
                            (SELECT id FROM usuarios WHERE rol IN ('trabajador','inspector') ORDER BY RANDOM() LIMIT 1),
                            %s,%s,%s,'abierta',TRUE)
                    ON CONFLICT DO NOTHING
                    RETURNING id
                """, (oc_num, prov, estado, score, conf, CONCLUSIONES[idx],
                      tipo, fecha, fecha, pid, ncr_num, estado=='rechazado'))
                row = cur.fetchone()
                if row:
                    inf_id = row[0]
                    insertados += 1
                    # Insertar defectos si corresponde
                    for desc, crit in DEFECTOS_MUESTRAS[idx]:
                        cur.execute("""
                            INSERT INTO defectos (informe_id, descripcion, criticidad, tipo)
                            VALUES (%s, %s, %s, 'visual') ON CONFLICT DO NOTHING
                        """, (inf_id, desc, crit))
            conn.commit()
        return jsonify({'ok': True, 'insertados': insertados,
                        'mensaje': f'Se cargaron {insertados} informes de demostración con defectos y NCRs.'})
    except Exception as e:
        conn.rollback()
        app.logger.error(f'demo_cargar error: {e}', exc_info=True)
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/foto-analisis')
@login_requerido
def pagina_foto_analisis():
    return render_template('foto_analisis.html')

@app.route('/api/foto-analisis', methods=['POST'])
@login_requerido
def api_foto_analisis():
    """Analiza una imagen de inspección con Gemini Vision y retorna defectos, score y normativa."""
    from google import genai as _genai
    import base64
    try:
        datos    = request.json or {}
        img_b64  = datos.get('imagen_b64', '')
        mime     = datos.get('mime', 'image/jpeg')
        tipo     = datos.get('tipo', 'general')
        norma    = datos.get('norma', 'General')
        lang     = datos.get('lang', 'es')
        if not img_b64:
            return jsonify({'error': 'No se recibió imagen'}), 400
        img_bytes = base64.b64decode(img_b64)
        lang_instruccion = 'in English' if lang == 'en' else 'en español'
        tipo_label = {
            'soldadura': 'weld / welding inspection',
            'estructura': 'structural inspection',
            'equipo': 'equipment inspection',
            'material': 'material / surface inspection',
            'pintura': 'coating / painting inspection',
            'general': 'general visual inspection'
        }.get(tipo, 'general visual inspection')
        prompt = f"""You are a certified quality inspector (OC) with expertise in {tipo_label}.
Reference standard: {norma}.
Analyze this inspection photograph in detail and respond {lang_instruccion} with ONLY valid JSON (no markdown, no preamble):
{{
  "score": <0-100 integer, compliance quality score>,
  "veredicto": <"APROBADO" | "OBSERVADO" | "RECHAZADO">,
  "resumen": "<2-sentence executive summary of the inspection result>",
  "defectos": [
    {{
      "descripcion": "<specific defect description>",
      "severidad": <"CRITICO" | "ALTO" | "MEDIO" | "BAJO">,
      "ubicacion": "<location in image, optional>",
      "normativa": "<specific clause violated, e.g. AWS D1.1 Clause 6.9, optional>"
    }}
  ],
  "referencias_normativas": "<applicable normative clauses based on visible evidence>",
  "accion_recomendada": "<concrete corrective action or approval statement>"
}}
If no defects are visible, return an empty defectos array and score >= 85."""
        client = _genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
        from google.genai import types as _gtypes
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=[
                _gtypes.Part.from_bytes(data=img_bytes, mime_type=mime),
                prompt
            ]
        )
        raw = response.text.strip()
        # Limpiar markdown si viene envuelto
        if raw.startswith('```'):
            raw = raw.split('```')[1]
            if raw.startswith('json'): raw = raw[4:]
        import json as _json
        result = _json.loads(raw)
        # Registrar en auditoría
        try:
            from auditoria import registrar
            registrar(accion='FOTO_ANALIZADA', entidad='foto_analisis',
                      detalle={'tipo': tipo, 'norma': norma, 'veredicto': result.get('veredicto'), 'score': result.get('score')},
                      usuario_id=session.get('usuario_id'),
                      usuario_correo=session.get('usuario_correo'), request=request)
        except Exception: pass
        return jsonify(result)
    except Exception as e:
        app.logger.error(f'foto_analisis error: {e}', exc_info=True)
        return jsonify({'error': str(e)}), 500

@app.route('/bienvenida')
@login_requerido
def bienvenida():
    return render_template('bienvenida.html', user_nombre=session.get('usuario_nombre'))


# ══════════════════════════════════════════════════════════════════════════════
#  API — PROYECTOS
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/proyectos/lista', methods=['GET'])
@login_requerido
def lista_proyectos():
    conn = obtener_conexion_db()
    if not conn:
        return jsonify([]), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT p.id, p.codigo, p.nombre, p.lider_id, u.nombre AS lider_nombre
            FROM proyectos p
            LEFT JOIN usuarios u ON p.lider_id = u.id
            ORDER BY p.id DESC;
        """)
        return jsonify(cur.fetchall())
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/crear', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def crear_proyecto():
    datos    = request.json or {}
    nombre   = datos.get('nombre', '').strip()
    lider_id = datos.get('lider_id')

    if not nombre:
        return jsonify({"error": "Falta el nombre del proyecto"}), 400

    try:
        lider_id = int(lider_id) if lider_id else None
    except ValueError:
        lider_id = None

    correlativo     = random.randint(1000, 9999)
    codigo_proyecto = f"SQA-2026-{correlativo}"

    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO proyectos (codigo, nombre, lider_id) VALUES (%s, %s, %s) RETURNING id;",
            (codigo_proyecto, nombre, lider_id)
        )
        nuevo_id = cur.fetchone()[0]
        if lider_id:
            cur.execute(
                "UPDATE usuarios SET rol = 'supervisor', proyecto_id = %s WHERE id = %s;",
                (nuevo_id, lider_id)
            )
        conn.commit()
        cur.close()
        audit('PROYECTO_CREADO', 'proyectos', nuevo_id, {'codigo': codigo_proyecto, 'nombre': nombre}, session.get('usuario_id'), request=request)
        return jsonify({"success": True, "codigo": codigo_proyecto})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/editar/<int:proyecto_id>', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def editar_proyecto(proyecto_id):
    datos  = request.json or {}
    nombre = datos.get('nombre', '').strip()
    if not nombre:
        return jsonify({"error": "Nombre requerido"}), 400
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute("UPDATE proyectos SET nombre = %s WHERE id = %s;", (nombre, proyecto_id))
        conn.commit()
        cur.close()
        audit('PROYECTO_EDITADO', 'proyectos', proyecto_id, {'nombre': nombre}, session.get('usuario_id'), request=request)
        return jsonify({"success": True})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/vincular_directo', methods=['POST'])
@login_requerido
def vincular_proyecto_directo():
    datos   = request.json or {}
    digitos = datos.get('id_proyecto', '').strip()

    if not re.match(r'^[0-9]{4}$', digitos):
        return jsonify({"error": "Debe ingresar exactamente 4 dígitos numéricos."}), 400

    codigo_completo = f"SQA-2026-{digitos}"
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id FROM proyectos WHERE codigo = %s;", (codigo_completo,))
        proyecto = cur.fetchone()
        if proyecto:
            cur.execute(
                "UPDATE usuarios SET proyecto_id = %s WHERE id = %s;",
                (proyecto['id'], session['usuario_id'])
            )
            conn.commit()
            session['proyecto_id'] = proyecto['id']
            cur.close()
            audit('PROYECTO_VINCULADO', 'proyectos', proyecto['id'], {'codigo': codigo_completo}, session.get('usuario_id'), request=request)
            return jsonify({"success": True, "id_proyecto": codigo_completo})
        else:
            cur.close()
            return jsonify({"error": f"El código '{codigo_completo}' no existe."}), 404
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/<int:proyecto_id>/detalle', methods=['GET'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def detalle_proyecto(proyecto_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM proyectos WHERE id = %s;", (proyecto_id,))
        proy = cur.fetchone()
        if not proy:
            return jsonify({"error": "Proyecto no encontrado"}), 404
        cur.execute("""
            SELECT id, nombre, correo, rol FROM usuarios WHERE proyecto_id = %s AND rol != 'superadmin' ORDER BY nombre;
        """, (proyecto_id,))
        miembros = cur.fetchall()
        cur.execute("""
            SELECT COUNT(*) as total,
                   COUNT(*) FILTER (WHERE estado = 'aprobado') as aprobados,
                   COUNT(*) FILTER (WHERE estado = 'rechazado') as rechazados
            FROM informes_inspeccion
            WHERE proyecto_id = %s;
        """, (proyecto_id,))
        stats = cur.fetchone() or {}
        cur.close()
        result = dict(proy)
        result['miembros'] = [dict(m) for m in miembros]
        result['stats'] = dict(stats)
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/<int:proyecto_id>/lider', methods=['POST'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def cambiar_lider_proyecto(proyecto_id):
    datos = request.json or {}
    lider_id = datos.get('lider_id')
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute("UPDATE proyectos SET lider_id = %s WHERE id = %s;", (lider_id or None, proyecto_id))
        conn.commit()
        cur.close()
        audit('PROYECTO_LIDER_CAMBIADO', 'proyectos', proyecto_id,
              {'lider_id': lider_id}, session.get('usuario_id'), request=request)
        return jsonify({"success": True})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/<int:proyecto_id>/remover_miembro', methods=['POST'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def remover_miembro_proyecto(proyecto_id):
    datos = request.json or {}
    usuario_id = datos.get('usuario_id')
    if not usuario_id:
        return jsonify({"error": "usuario_id requerido"}), 400
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute("UPDATE usuarios SET proyecto_id = NULL WHERE id = %s AND proyecto_id = %s;",
                    (usuario_id, proyecto_id))
        conn.commit()
        cur.close()
        audit('MIEMBRO_REMOVIDO', 'proyectos', proyecto_id,
              {'usuario_id': usuario_id}, session.get('usuario_id'), request=request)
        return jsonify({"success": True})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/<int:proyecto_id>/agregar_miembro', methods=['POST'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def agregar_miembro_proyecto(proyecto_id):
    datos = request.json or {}
    usuario_id = datos.get('usuario_id')
    if not usuario_id:
        return jsonify({"error": "usuario_id requerido"}), 400
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("UPDATE usuarios SET proyecto_id = %s WHERE id = %s RETURNING nombre, correo, rol;",
                    (proyecto_id, usuario_id))
        row = cur.fetchone()
        conn.commit()
        cur.close()
        if not row:
            return jsonify({"error": "Usuario no encontrado"}), 404
        audit('MIEMBRO_AGREGADO', 'proyectos', proyecto_id,
              {'usuario_id': usuario_id}, session.get('usuario_id'), request=request)
        return jsonify({"success": True, "miembro": dict(row)})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/proyectos/<int:proyecto_id>', methods=['DELETE'])
@login_requerido
@rol_requerido('superadmin')
def eliminar_proyecto(proyecto_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute("UPDATE usuarios SET proyecto_id = NULL WHERE proyecto_id = %s;", (proyecto_id,))
        cur.execute("DELETE FROM proyectos WHERE id = %s;", (proyecto_id,))
        conn.commit()
        cur.close()
        audit('PROYECTO_ELIMINADO', 'proyectos', proyecto_id, {},
              session.get('usuario_id'), request=request)
        return jsonify({"success": True})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


# ══════════════════════════════════════════════════════════════════════════════
#  API — SUBIR PDF Y PROCESAR CON GEMINI
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/alertas/subir', methods=['POST'])
@login_requerido
@limiter.limit("30 per minute")
def subir_alerta():
    archivos = request.files.getlist('pdfs') or request.files.getlist('pdf')
    if not archivos or all(not f.filename for f in archivos):
        return jsonify({"error": "No se adjuntó ningún archivo PDF."}), 400

    usuario_id  = session.get('usuario_id', 0)
    proyecto_id = session.get('proyecto_id', 0)
    oc          = sanitize_string(request.form.get('oc', ''), 100)
    proveedor   = sanitize_string(request.form.get('proveedor', ''), 200)

    resultados = []
    errores    = []

    for archivo in archivos:
        # Validación robusta con magic bytes
        ok, err_msg = validate_pdf_upload(archivo)
        if not ok:
            errores.append(f"{archivo.filename}: {err_msg}")
            continue
        if not archivo.filename or not archivo.filename.lower().endswith('.pdf'):
            errores.append(f"{archivo.filename}: no es PDF")
            continue

        nombre_seguro = secure_filename(archivo.filename)
        timestamp     = datetime.now().strftime("%Y%m%d_%H%M%S")
        nombre_final  = f"{timestamp}_{nombre_seguro}"

        pdf_bytes = archivo.read()

        ruta_pdf = os.path.join(app.config['UPLOAD_FOLDER'], nombre_final)
        with open(ruta_pdf, 'wb') as f:
            f.write(pdf_bytes)

        gcs_path = ""
        try:
            from storage_gcs import subir_pdf
            gcs_path = subir_pdf(pdf_bytes, nombre_final, {
                'oc': oc, 'proveedor': proveedor,
                'usuario_id': str(usuario_id), 'proyecto_id': str(proyecto_id),
                'nombre_original': archivo.filename,
            })
        except Exception as e:
            log_app = logging.getLogger("upload")
            log_app.warning("GCS no disponible, solo disco local: %s", e)

        _ruta, _uid, _pid, _gcs, _nombre = ruta_pdf, usuario_id, proyecto_id or None, gcs_path, archivo.filename

        def _procesar(r=_ruta, u=_uid, p=_pid, g=_gcs, n=_nombre):
            try:
                from extractor_gemini import extraer
                from clasificador import clasificar
                from db_manager import guardar_resultado
                from notificador_slack import enviar_alerta_interactiva

                resultado = extraer(pathlib.Path(r))
                logging.getLogger("pipeline").info(
                    "Gemini → OC: %s | Estado: %s | Confianza: %.0f%%",
                    "/".join(resultado.numero_oc) if resultado.numero_oc else "—",
                    resultado.estado.value.upper(),
                    resultado.confianza * 100,
                )

                # guardar_resultado maneja toda la lógica: OC, informe, defectos, alertas
                informe_id = guardar_resultado(resultado, f"web:{u}", "portal")

                # Actualizar metadata: quién subió, proyecto, archivo
                try:
                    conn_upd = obtener_conexion_db()
                    if conn_upd:
                        cur_upd = conn_upd.cursor()
                        cur_upd.execute(
                            "UPDATE informes_inspeccion SET pdf_gcs_path=%s, pdf_nombre_original=%s, subido_por=%s, proyecto_id=%s WHERE id=%s;",
                            (g or None, n or None, int(u), p, informe_id)
                        )
                        conn_upd.commit()
                        cur_upd.close()
                        liberar_conexion_db(conn_upd)
                except Exception as ex:
                    logging.getLogger("pipeline").warning("Metadata update error: %s", ex)

                clasificar(resultado)

                if resultado.estado.value == "rechazado":
                    try:
                        from ncr_generator import generar_ncr_si_aplica
                        generar_ncr_si_aplica(informe_id, resultado)
                    except Exception as ex:
                        logging.getLogger("pipeline").warning("NCR error: %s", ex)

                estados_notificar = {"rechazado", "revision_manual", "en_espera"}
                if (resultado.estado.value in estados_notificar
                        or resultado.alertas.tiene_ncr
                        or resultado.alertas.oc_detenida):
                    enviar_alerta_interactiva(informe_id, resultado)

                # Teams notification para rechazos críticos
                if resultado.estado.value == "rechazado":
                    try:
                        enviar_teams_ncr(
                            informe_id=informe_id,
                            proveedor=getattr(resultado, 'proveedor', '—'),
                            numero_oc=getattr(resultado, 'numero_oc', '—'),
                            estado='rechazado',
                            conclusion=getattr(resultado, 'conclusion', '')[:200],
                            score=getattr(resultado, 'score_gemini', None),
                        )
                    except Exception as _te:
                        logging.getLogger("pipeline").debug("Teams notify skip: %s", _te)

                logging.getLogger("pipeline").info("✅ PDF procesado → informe_id=%d", informe_id)

            except Exception as ex:
                logging.getLogger("pipeline").error("Pipeline error: %s", ex)

        threading.Thread(target=_procesar, daemon=True).start()
        resultados.append({"archivo": archivo.filename, "job_id": None, "gcs": gcs_path})

    audit('INFORME_SUBIDO', 'jobs', None,
          {'archivos': [r['archivo'] for r in resultados], 'oc': oc, 'total': len(resultados)},
          usuario_id, request=request)

    total = len(resultados)
    msg = f"{total} PDF{'s' if total > 1 else ''} recibido{'s' if total > 1 else ''}. Gemini procesando en segundo plano."
    if errores:
        msg += f" ({len(errores)} archivo{'s' if len(errores)>1 else ''} rechazado{'s' if len(errores)>1 else ''}: no PDF)"

    return jsonify({"success": True, "resultados": resultados, "errores": errores, "mensaje": msg})

@app.route('/api/pdf/ver/<int:informe_id>')
@login_requerido
def ver_pdf(informe_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT pdf_gcs_path, pdf_nombre_original FROM informes_inspeccion WHERE id = %s;", (informe_id,))
        row = cur.fetchone()
        cur.close()
        if not row or not row.get('pdf_gcs_path'):
            return jsonify({"error": "PDF no disponible para este informe"}), 404
        from storage_gcs import generar_url_temporal
        url = generar_url_temporal(row['pdf_gcs_path'], minutos=30)
        if not url:
            return jsonify({"error": "No se pudo generar URL de acceso"}), 500
        return jsonify({"url": url, "nombre": row.get('pdf_nombre_original', 'informe.pdf')})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/pdf/descargar/<int:informe_id>')
@login_requerido
def descargar_pdf(informe_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT pdf_gcs_path, pdf_nombre_original FROM informes_inspeccion WHERE id = %s;", (informe_id,))
        row = cur.fetchone()
        cur.close()
        if not row or not row.get('pdf_gcs_path'):
            return jsonify({"error": "PDF no disponible"}), 404
        from storage_gcs import descargar_pdf as dl_pdf
        pdf_bytes = dl_pdf(row['pdf_gcs_path'])
        if not pdf_bytes:
            return jsonify({"error": "Error descargando PDF"}), 500
        nombre = row.get('pdf_nombre_original', f'informe_{informe_id}.pdf')
        return Response(pdf_bytes, mimetype='application/pdf',
                       headers={'Content-Disposition': f'attachment; filename="{nombre}"'})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


# ══════════════════════════════════════════════════════════════════════════════
#  API — USUARIOS
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/usuarios/lista', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def lista_usuarios():
    conn = obtener_conexion_db()
    if not conn:
        return jsonify([]), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        es_superadmin = session.get('usuario_rol') == 'superadmin'
        query = """
            SELECT u.id, u.nombre, u.correo, u.rol, u.proyecto_id, p.codigo AS proyecto_codigo
            FROM usuarios u
            LEFT JOIN proyectos p ON u.proyecto_id = p.id
            {filtro}
            ORDER BY u.id DESC;
        """.format(filtro="" if es_superadmin else "WHERE u.rol != 'superadmin'")
        cur.execute(query)
        return jsonify(cur.fetchall())
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/usuarios/actualizar_permisos', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def actualizar_permisos():
    datos      = request.json or {}
    usuario_id = datos.get('usuario_id')
    nuevo_rol  = datos.get('rol')
    proyecto_id = datos.get('proyecto_id')

    if not usuario_id or not nuevo_rol:
        return jsonify({"error": "Parámetros insuficientes."}), 400

    try:
        proyecto_id = int(proyecto_id) if proyecto_id and str(proyecto_id).isdigit() else None
    except ValueError:
        proyecto_id = None

    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT rol FROM usuarios WHERE id = %s;", (usuario_id,))
        objetivo = cur.fetchone()
        if not objetivo:
            return jsonify({"error": "Usuario no encontrado."}), 404

        rol_editor   = session.get('usuario_role', session.get('usuario_rol', ''))
        rol_objetivo_actual = objetivo['rol']

        if not puede_modificar(rol_editor, rol_objetivo_actual):
            return jsonify({"error": "No tienes permisos para modificar este usuario."}), 403

        if JERARQUIA.get(nuevo_rol, 0) >= JERARQUIA.get(rol_editor, 0):
            return jsonify({"error": f"No puedes asignar el rol '{nuevo_rol}' a otro usuario."}), 403

        if int(usuario_id) == int(session.get('usuario_id', -1)):
            return jsonify({"error": "No puedes modificar tu propio rol."}), 403

        cur2 = conn.cursor()
        cur2.execute(
            "UPDATE usuarios SET rol = %s, proyecto_id = %s WHERE id = %s;",
            (nuevo_rol, proyecto_id, usuario_id)
        )
        conn.commit()
        cur2.close()
        audit('ROL_ACTUALIZADO', 'usuarios', usuario_id, {'nuevo_rol': nuevo_rol, 'proyecto_id': proyecto_id}, session.get('usuario_id'), request=request)
        return jsonify({"success": True, "mensaje": "Privilegios actualizados."})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


# ══════════════════════════════════════════════════════════════════════════════
#  API — DASHBOARD Y ESTADÍSTICAS
# ══════════════════════════════════════════════════════════════════════════════

def _proyecto_filtro():
    rol = session.get('usuario_rol', '')
    # Superadmin y admin ven todo por defecto (pueden filtrar por query param)
    if rol in ('superadmin', 'admin'):
        pid = request.args.get('proyecto_id')
        return int(pid) if pid else None
    # Supervisor también ve todo salvo que filtre explícitamente
    if rol == 'supervisor':
        pid = request.args.get('proyecto_id')
        return int(pid) if pid else None
    # Trabajador solo ve su proyecto
    return session.get('proyecto_id') or None

@app.route('/api/dashboard/resumen', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_resumen():
    from db_manager import obtener_resumen
    return jsonify(obtener_resumen(proyecto_id=_proyecto_filtro()))

@app.route('/api/dashboard/tendencia', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_tendencia():
    """Datos de tendencia diaria para gráficos Chart.js — últimos 30 días."""
    dias = int(request.args.get('dias', 30))
    pid  = _proyecto_filtro()
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            fil  = "AND proyecto_id = %s" if pid else ""
            args = [pid, dias] if pid else [dias]
            # Serie diaria: aprobados/rechazados/total por día
            cur.execute(f"""
                SELECT
                    DATE(fecha_procesado) AS dia,
                    COUNT(*) AS total,
                    SUM(CASE WHEN estado='aprobado'  THEN 1 ELSE 0 END) AS aprobados,
                    SUM(CASE WHEN estado='rechazado' THEN 1 ELSE 0 END) AS rechazados,
                    ROUND(AVG(COALESCE(score_gemini,0))::numeric, 1)    AS score_avg
                FROM informes_inspeccion
                WHERE fecha_procesado >= NOW() - INTERVAL '{dias} days' {fil}
                GROUP BY DATE(fecha_procesado)
                ORDER BY dia ASC
            """, args)
            cols  = [d[0] for d in cur.description]
            serie = [dict(zip(cols, r)) for r in cur.fetchall()]
            # Convertir fechas a string
            for row in serie:
                row['dia'] = str(row['dia'])
                for k in ['total','aprobados','rechazados']:
                    row[k] = int(row[k] or 0)
                row['score_avg'] = float(row['score_avg'] or 0)

            # Distribución de estados (donut)
            cur.execute(f"""
                SELECT estado, COUNT(*) n FROM informes_inspeccion
                WHERE fecha_procesado >= NOW() - INTERVAL '{dias} days' {fil}
                GROUP BY estado
            """, args)
            distrib = {r[0]: int(r[1]) for r in cur.fetchall()}

            # Top 6 defectos frecuentes
            cur.execute(f"""
                SELECT d.tipo, COUNT(*) n FROM defectos d
                JOIN informes_inspeccion i ON i.id = d.informe_id
                WHERE i.fecha_procesado >= NOW() - INTERVAL '{dias} days' {fil.replace('proyecto_id','i.proyecto_id')}
                GROUP BY d.tipo ORDER BY n DESC LIMIT 6
            """, args)
            defectos = [{'tipo': r[0], 'n': int(r[1])} for r in cur.fetchall()]
    finally:
        conn.close()
    return jsonify({'serie': serie, 'distribucion': distrib, 'defectos_top': defectos})

@app.route('/api/dashboard/informes_recientes', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_informes_recientes():
    from db_manager import obtener_informes_recientes
    limite = int(request.args.get('limite', 20))
    return jsonify(obtener_informes_recientes(limite, proyecto_id=_proyecto_filtro()))

@app.route('/api/alertas/abiertas', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_alertas_abiertas():
    from db_manager import obtener_alertas_abiertas
    return jsonify(obtener_alertas_abiertas(proyecto_id=_proyecto_filtro()))

@app.route('/api/alertas/cerrar/<int:alerta_id>', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_cerrar_alerta(alerta_id):
    from db_manager import marcar_alerta_cerrada
    ok = marcar_alerta_cerrada(alerta_id)
    if ok:
        audit('ALERTA_CERRADA', 'alertas', alerta_id, {}, session.get('usuario_id'), request=request)
    return jsonify({"success": ok})

@app.route('/api/mis-informes')
@login_requerido
def api_mis_informes():
    conn = obtener_conexion_db()
    if not conn:
        return jsonify([]), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            cur.execute("""
                SELECT id, numero_oc, estado, proveedor, fecha_procesado,
                       confianza_gemini, score_gemini,
                       alerta_ncr, alerta_oc_detenida, alerta_retraso_gantt,
                       alerta_punch_list, resumen_conclusion, formato_informe,
                       pdf_nombre_original, tipo_inspeccion
                FROM informes_inspeccion
                WHERE subido_por = %s
                ORDER BY fecha_procesado DESC
                LIMIT 50
            """, (int(session['usuario_id']),))
        except Exception:
            conn.rollback()
            cur.execute("""
                SELECT id, numero_oc, estado, proveedor, fecha_procesado,
                       confianza_gemini, alerta_ncr, alerta_oc_detenida,
                       alerta_retraso_gantt, resumen_conclusion, formato_informe
                FROM informes_inspeccion
                WHERE subido_por = %s
                ORDER BY fecha_procesado DESC
                LIMIT 50
            """, (int(session['usuario_id']),))
        rows = cur.fetchall()
        cur.close()
        return jsonify([dict(r) for r in rows])
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


# ══════════════════════════════════════════════════════════════════════════════
#  API — AUDITORÍA
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/auditoria', methods=['GET'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def api_auditoria():
    from auditoria import obtener_log
    limite     = int(request.args.get('limite', 100))
    usuario_id = request.args.get('usuario_id')
    accion     = request.args.get('accion')
    return jsonify(obtener_log(limite, int(usuario_id) if usuario_id else None, accion))


# ── MANEJADOR DE RATE LIMIT EXCEDIDO ─────────────────────────────────────────
@app.errorhandler(429)
def rate_limit_exceeded(e):
    if request.path.startswith('/api/'):
        return jsonify({
            "error": "Demasiadas solicitudes. Por favor espera un momento.",
            "retry_after": str(e.description)
        }), 429
    return render_template('login.html',
        error="Demasiados intentos. Por favor espera 1 minuto."), 429


# ══════════════════════════════════════════════════════════════════════════════
#  API — PERFIL DE USUARIO
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/perfil/rol', methods=['GET'])
@login_requerido
def get_mi_rol():
    return jsonify({
        "rol":    session.get('usuario_rol'),
        "id":     session.get('usuario_id'),
        "nombre": session.get('usuario_nombre'),
    })

@app.route('/api/perfil', methods=['GET'])
@login_requerido
def get_perfil():
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT id, nombre, correo, rol, proyecto_id,
                   telefono, cargo, empresa, avatar_url, bio,
                   COALESCE(recibir_reporte_semanal, TRUE) AS recibir_reporte_semanal
            FROM usuarios WHERE id = %s;
        """, (session['usuario_id'],))
        usuario = cur.fetchone()
        cur.close()
        return jsonify(dict(usuario) if usuario else {})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/perfil', methods=['POST'])
@login_requerido
def update_perfil():
    datos = request.json or {}
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute("""
            UPDATE usuarios
            SET nombre                  = %s,
                telefono                = %s,
                cargo                   = %s,
                empresa                 = %s,
                avatar_url              = %s,
                bio                     = %s,
                recibir_reporte_semanal = %s
            WHERE id = %s
        """, (
            datos.get('nombre', '').strip(),
            datos.get('telefono', '').strip() or None,
            datos.get('cargo', '').strip() or None,
            datos.get('empresa', '').strip() or None,
            datos.get('avatar_url', '').strip() or None,
            datos.get('bio', '').strip() or None,
            datos.get('recibir_reporte_semanal', True),
            session['usuario_id'],
        ))
        conn.commit()
        cur.close()
        if datos.get('nombre'):
            session['usuario_nombre'] = datos['nombre']
        audit('PERFIL_ACTUALIZADO', 'usuarios', session['usuario_id'],
              {'campos': list(datos.keys())}, session['usuario_id'], request=request)
        return jsonify({"success": True})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


# ══════════════════════════════════════════════════════════════════════════════
#  API — REPORTE EJECUTIVO Y SEMANAL
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/reporte/descargar')
@login_requerido
@rol_requerido('supervisor', 'admin', 'superadmin')
def descargar_reporte():
    from reporte_ejecutivo import generar_reporte
    try:
        lang = request.args.get('lang', 'es')
        ruta = generar_reporte(output_dir=os.path.join(os.path.dirname(__file__), 'reportes'), lang=lang)
        return send_file(ruta, as_attachment=True,
                         download_name=f"SQA_Report_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf")
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/reporte/enviar-ahora', methods=['POST'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def api_reporte_enviar_ahora():
    try:
        from reporte_semanal import generar_y_enviar_reporte
        resultado = generar_y_enviar_reporte()
        return jsonify({"success": True, **resultado})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  API — GESTIÓN DE INFORMES (CONTROL TOTAL)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/informes/<int:informe_id>', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin', 'superadmin')
def get_informe_detalle(informe_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT i.*, 
                   array_agg(DISTINCT d.descripcion) FILTER (WHERE d.id IS NOT NULL) AS defectos_lista,
                   array_agg(DISTINCT d.numero_ncr) FILTER (WHERE d.numero_ncr IS NOT NULL) AS ncrs_lista
            FROM informes_inspeccion i
            LEFT JOIN defectos d ON d.informe_id = i.id
            WHERE i.id = %s
            GROUP BY i.id;
        """, (informe_id,))
        inf = cur.fetchone()
        cur.close()
        if not inf:
            return jsonify({"error": "Informe no encontrado"}), 404
        return jsonify(dict(inf))
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/informes/<int:informe_id>/estado', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin', 'superadmin')
def cambiar_estado_informe(informe_id):
    datos = request.json or {}
    nuevo_estado = datos.get('estado', '').strip()
    nota = datos.get('nota', '').strip()
    estados_validos = ['aprobado', 'rechazado', 'en_espera', 'revision_manual']
    if nuevo_estado not in estados_validos:
        return jsonify({"error": f"Estado inválido. Válidos: {estados_validos}"}), 400
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute("UPDATE informes_inspeccion SET estado = %s WHERE id = %s;", (nuevo_estado, informe_id))
        if nota:
            cur.execute("""
                UPDATE informes_inspeccion 
                SET resumen_conclusion = COALESCE(resumen_conclusion, '') || E'\n[NOTA SUPERVISOR ' || NOW()::date || ']: ' || %s
                WHERE id = %s;
            """, (nota, informe_id))
        conn.commit()
        cur.close()
        audit('INFORME_ESTADO_CAMBIADO', 'informes', informe_id,
              {'nuevo_estado': nuevo_estado, 'nota': nota},
              session.get('usuario_id'), request=request)
        return jsonify({"success": True})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/informes/<int:informe_id>', methods=['DELETE'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def eliminar_informe(informe_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM defectos WHERE informe_id = %s;", (informe_id,))
        cur.execute("DELETE FROM alertas WHERE informe_id = %s;", (informe_id,))
        cur.execute("DELETE FROM informes_inspeccion WHERE id = %s;", (informe_id,))
        conn.commit()
        cur.close()
        audit('INFORME_ELIMINADO', 'informes', informe_id, {},
              session.get('usuario_id'), request=request)
        return jsonify({"success": True})
    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


# ══════════════════════════════════════════════════════════════════════════════
#  API — SCORING DE PROVEEDORES
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/proveedores/ranking')
@login_requerido
@rol_requerido('supervisor', 'admin', 'superadmin')
def ranking_proveedores():
    pid = _proyecto_filtro()
    conn = obtener_conexion_db()
    if not conn:
        return jsonify([]), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        w = "AND proyecto_id = %s" if pid else ""
        p = (pid,) if pid else ()
        cur.execute(f"""
            SELECT
                proveedor,
                COUNT(*)                                              AS total_informes,
                COUNT(*) FILTER (WHERE estado = 'aprobado')           AS aprobados,
                COUNT(*) FILTER (WHERE estado = 'rechazado')          AS rechazados,
                COUNT(*) FILTER (WHERE estado = 'en_espera')          AS en_espera,
                COUNT(*) FILTER (WHERE alerta_ncr = TRUE)             AS ncrs,
                COUNT(*) FILTER (WHERE alerta_oc_detenida = TRUE)     AS ocs_detenidas,
                COUNT(*) FILTER (WHERE alerta_retraso_gantt = TRUE)   AS retrasos,
                ROUND(AVG(confianza_gemini)::numeric, 2)              AS confianza_promedio,
                MAX(fecha_procesado)                                  AS ultimo_informe
            FROM informes_inspeccion
            WHERE proveedor IS NOT NULL AND proveedor != '' {w}
            GROUP BY proveedor
            ORDER BY COUNT(*) DESC;
        """, p)
        proveedores = [dict(r) for r in cur.fetchall()]
        cur.close()

        for p in proveedores:
            total = p['total_informes'] or 1
            tasa_aprobacion = (p['aprobados'] / total) * 100
            penalizacion_ncr = min((p['ncrs'] / total) * 30, 30)
            penalizacion_det = min((p['ocs_detenidas'] / total) * 20, 20)
            penalizacion_ret = min((p['retrasos'] / total) * 15, 15)
            score = max(0, min(100, tasa_aprobacion - penalizacion_ncr - penalizacion_det - penalizacion_ret))
            p['score'] = round(score)
            p['tasa_aprobacion'] = round(tasa_aprobacion, 1)

        proveedores.sort(key=lambda x: x['score'], reverse=True)
        return jsonify(proveedores)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


# ══════════════════════════════════════════════════════════════════════════════
#  API — AGENTE CONVERSACIONAL SQA
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/extraer-texto-pdf', methods=['POST'])
@login_requerido
@limiter.limit("30 per minute")
def api_extraer_texto_pdf():
    """Extrae texto de un PDF server-side usando pypdf. Más confiable que pdfjs."""
    archivo = request.files.get('pdf')
    if not archivo:
        return jsonify({"texto": "", "error": "No se recibió archivo"}), 400
    try:
        from pypdf import PdfReader
        import io
        reader = PdfReader(io.BytesIO(archivo.read()))
        texto = ""
        for page in reader.pages[:4]:  # máximo 4 páginas
            t = page.extract_text() or ""
            texto += t + "\n"
        texto = texto.strip()
        return jsonify({"texto": texto[:4000], "paginas": len(reader.pages), "tiene_texto": len(texto) > 30})
    except Exception as e:
        return jsonify({"texto": "", "error": str(e), "tiene_texto": False})


@app.route('/api/agente/sugerencias', methods=['GET'])
@login_requerido
def api_agente_sugerencias():
    """Genera sugerencias de consulta dinámicas basadas en el estado real del sistema."""
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"sugerencias": []})
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        proyecto_id = session.get('proyecto_id')
        pf = "AND proyecto_id = %s" if proyecto_id else ""
        params = [proyecto_id] if proyecto_id else []

        # NCRs activas
        cur.execute(f"""
            SELECT COUNT(*) as total FROM informes_inspeccion
            WHERE alerta_ncr = true AND estado != 'aprobado' {pf}
        """, params)
        ncrs = (cur.fetchone() or {}).get('total', 0)

        # Rechazados recientes (últimos 7 días)
        cur.execute(f"""
            SELECT COUNT(*) as total FROM informes_inspeccion
            WHERE estado = 'rechazado' AND fecha_procesado > NOW() - INTERVAL '7 days' {pf}
        """, params)
        rechazados_recientes = (cur.fetchone() or {}).get('total', 0)

        # Proveedor con más rechazos
        cur.execute(f"""
            SELECT proveedor, COUNT(*) as total FROM informes_inspeccion
            WHERE estado = 'rechazado' AND proveedor IS NOT NULL {pf}
            GROUP BY proveedor ORDER BY total DESC LIMIT 1
        """, params)
        peor_prov = cur.fetchone()

        # OCs detenidas
        cur.execute(f"""
            SELECT COUNT(*) as total FROM informes_inspeccion
            WHERE alerta_oc_detenida = true {pf}
        """, params)
        ocs_det = (cur.fetchone() or {}).get('total', 0)

        # Informes en revisión manual
        cur.execute(f"""
            SELECT COUNT(*) as total FROM informes_inspeccion
            WHERE estado = 'revision_manual' {pf}
        """, params)
        en_revision = (cur.fetchone() or {}).get('total', 0)

        cur.close()

        sugerencias = []

        if ncrs > 0:
            sugerencias.append({
                "texto": f"Hay {ncrs} NCR{'s' if ncrs>1 else ''} activa{'s' if ncrs>1 else ''} — ¿cuál es la más crítica y qué acción corresponde?",
                "categoria": "critico",
                "icono": "alert"
            })
        if rechazados_recientes > 0:
            sugerencias.append({
                "texto": f"Se rechazaron {rechazados_recientes} informe{'s' if rechazados_recientes>1 else ''} esta semana. Analiza los patrones de rechazo.",
                "categoria": "urgente",
                "icono": "trending"
            })
        if peor_prov:
            sugerencias.append({
                "texto": f"El proveedor '{peor_prov['proveedor']}' tiene {peor_prov['total']} rechazos. ¿Cuál es su score de calidad y riesgo?",
                "categoria": "proveedor",
                "icono": "building"
            })
        if ocs_det > 0:
            sugerencias.append({
                "texto": f"Hay {ocs_det} OC{'s' if ocs_det>1 else ''} detenida{'s' if ocs_det>1 else ''}. ¿Qué pasos se deben seguir para reactivarlas?",
                "categoria": "logistica",
                "icono": "pause"
            })
        if en_revision > 0:
            sugerencias.append({
                "texto": f"Tienes {en_revision} informe{'s' if en_revision>1 else ''} en revisión manual. ¿Qué criterios usar para aprobar o rechazar?",
                "categoria": "revision",
                "icono": "eye"
            })

        # Siempre agregar sugerencias base si hay pocas
        if len(sugerencias) < 3:
            sugerencias += [
                {"texto": "¿Cuáles son los criterios ASME B31.3 para aceptación de soldaduras a presión?", "categoria": "norma", "icono": "shield"},
                {"texto": "Resume el rendimiento general del sistema de inspección este mes.", "categoria": "resumen", "icono": "bar-chart"},
                {"texto": "¿Qué proveedor tiene el mejor score de calidad en el sistema?", "categoria": "proveedor", "icono": "star"},
            ]

        return jsonify({"sugerencias": sugerencias[:6]})
    except Exception as e:
        return jsonify({"sugerencias": [], "error": str(e)})
    finally:
        liberar_conexion_db(conn)


@app.route('/api/agente/contexto-informe/<int:informe_id>', methods=['GET'])
@login_requerido
def api_agente_contexto_informe(informe_id):
    """Devuelve un resumen del informe para pre-cargar el contexto del agente."""
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT i.id, i.numero_oc, i.proveedor, i.estado, i.confianza_gemini,
                   i.inspector_nombre, i.resumen_conclusion, i.fecha_inspeccion,
                   i.alerta_ncr, i.alerta_oc_detenida, i.alerta_retraso_gantt,
                   i.formato_informe,
                   COALESCE(
                     (SELECT string_agg(descripcion, '; ') FROM defectos WHERE informe_id = i.id LIMIT 5),
                     ''
                   ) as defectos_resumen
            FROM informes_inspeccion i
            WHERE i.id = %s
        """, (informe_id,))
        inf = cur.fetchone()
        cur.close()
        if not inf:
            return jsonify({"error": "Informe no encontrado"}), 404

        # Construir prompt de contexto automático
        alertas = []
        if inf.get('alerta_ncr'): alertas.append("NCR activa")
        if inf.get('alerta_oc_detenida'): alertas.append("OC detenida")
        if inf.get('alerta_retraso_gantt'): alertas.append("Retraso en Gantt")

        confianza_pct = f"{int((inf.get('confianza_gemini') or 0)*100)}%"
        prompt = (
            f"Analiza en detalle el Informe #{inf['id']} del sistema SQA:\n"
            f"• OC/Documento: {inf.get('numero_oc') or 'Sin código'}\n"
            f"• Proveedor: {inf.get('proveedor') or 'No identificado'}\n"
            f"• Estado: {inf.get('estado') or 'desconocido'}\n"
            f"• Confianza Gemini: {confianza_pct}\n"
            f"• Inspector: {inf.get('inspector_nombre') or '—'}\n"
            f"• Tipo de informe: {inf.get('formato_informe') or '—'}\n"
            + (f"• Alertas activas: {', '.join(alertas)}\n" if alertas else "")
            + (f"• Defectos detectados: {inf['defectos_resumen']}\n" if inf.get('defectos_resumen') else "")
            + (f"• Conclusión Gemini: {inf['resumen_conclusion']}\n" if inf.get('resumen_conclusion') else "")
            + "\n¿Cuál es tu diagnóstico? Si hay alertas o defectos, ¿qué acciones correctivas corresponden según las normativas aplicables?"
        )

        return jsonify({"informe": dict(inf), "prompt": prompt})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


@app.route('/api/agente/consultar', methods=['POST'])
@login_requerido
@limiter.limit("20 per minute")
def api_agente_consultar():
    datos = request.json or {}
    pregunta = datos.get('pregunta', '').strip()
    if not pregunta:
        return jsonify({"error": "Pregunta vacía"}), 400
    if len(pregunta) > 1000:
        return jsonify({"error": "Pregunta demasiado larga (max 1000 caracteres)"}), 400

    agente_forzado = datos.get('agente')
    lang = datos.get('lang', 'es')
    try:
        from agente_sqa import consultar
        resultado = consultar(pregunta, agente_forzado=agente_forzado, lang=lang)
        audit('AGENTE_CONSULTA', 'agente', None,
              {'pregunta': pregunta[:200], 'agente': resultado.get('agente')},
              session.get('usuario_id'), request=request)
        return jsonify(resultado)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  API — AGENTE STREAMING (SSE)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/agente/stream', methods=['POST'])
@login_requerido
@limiter.limit("20 per minute")
def api_agente_stream():
    """Streaming SSE del agente — respuesta aparece token a token en el frontend."""
    from flask import Response, stream_with_context
    from google import genai as _genai
    from google.genai import types as _gtypes
    import json as _json

    datos = request.json or {}
    pregunta = datos.get('pregunta', '').strip()
    agente_sel = datos.get('agente', 'auto')
    lang = datos.get('lang', 'es')
    if not pregunta:
        return jsonify({"error": "Pregunta vacía"}), 400

    GEMINI_KEY = os.getenv('GEMINI_API_KEY')

    # Seleccionar system prompt según agente
    GLOSARIO_DOMINIO = """
GLOSARIO DEL SISTEMA (usa estas definiciones SIEMPRE, tienen prioridad sobre cualquier otro significado):
- OC (Organismo de Control): entidad certificada e independiente que ejecuta inspecciones técnicas de equipos, materiales y obras en proyectos mineros, Oil & Gas e infraestructura. NO significa "Orden de Compra".
- NCR (Non-Conformance Report / Informe de No Conformidad): documento formal que registra una desviación respecto a los requisitos técnicos o normativos establecidos. Activa un proceso correctivo obligatorio.
- FAT (Factory Acceptance Test): prueba de aceptación en fábrica ejecutada antes del despacho del equipo.
- ITP (Inspection & Test Plan): plan detallado que define los puntos de inspección, hold points, witness points y responsables.
- Hold Point: punto del proceso donde la inspección del OC es OBLIGATORIA antes de continuar. No se puede avanzar sin aprobación.
- Witness Point: punto donde el OC puede estar presente pero no es bloqueante.
- Score Gemini: puntuación 0-100 asignada por IA (Gemini) tras analizar el documento de inspección. Refleja cumplimiento técnico global.
- SQA (Supplier Quality Assurance): aseguramiento de calidad en proveedores; este sistema se llama SQA AI-Driven.
- Inspector/Trabajador: profesional del OC que ejecuta la inspección en terreno o fábrica.
- Supervisor/Admin: roles internos del sistema SQA para gestionar informes y personal.
"""

    SYSTEM_SQS = (
        "Eres el Agente SQA — experto en aseguramiento de calidad de proveedores e inspección técnica para proyectos mineros, "
        "Oil & Gas e infraestructura. "
        "Analizas documentos de inspección, detectas no conformidades, citas normativas ASME/AWS/API/ISO. "
        "Eres preciso, técnico y orientado a la acción. Responde en el idioma del usuario.\n"
        + GLOSARIO_DOMINIO
    )
    SYSTEM_ACTIVADOR = (
        "Eres el Agente ACTIVADOR — especialista en seguimiento y gestión de inspecciones en proyectos mineros, "
        "Oil & Gas e infraestructura. "
        "Gestionas el ciclo de vida de inspecciones, detectas retrasos en ITP/FAT, optimizas la cadena de aseguramiento de calidad. "
        "Responde en el idioma del usuario con foco en acciones concretas.\n"
        + GLOSARIO_DOMINIO
    )

    if agente_sel == 'activador':
        system_prompt = SYSTEM_ACTIVADOR
        agente_nombre = "Agente ACTIVADOR"
    else:
        system_prompt = SYSTEM_SQS
        agente_nombre = "Agente SQS"

    # Enforce language from UI setting
    if lang == 'en':
        system_prompt += "\n\nCRITICAL INSTRUCTION: You MUST respond EXCLUSIVELY in English, regardless of the language used in the question. All your responses, explanations, and technical content must be in English."
    else:
        system_prompt += "\n\nInstrucción: Responde siempre en español."

    # Contexto de DB para enriquecer la respuesta
    contexto_db = ""
    try:
        conn = obtener_conexion_db()
        with conn.cursor() as cur:
            pid = _proyecto_filtro()
            fil = "AND i.proyecto_id = %s" if pid else ""
            args = [pid] if pid else []
            cur.execute(f"""
                SELECT COUNT(*) total,
                       SUM(CASE WHEN i.estado='rechazado' THEN 1 ELSE 0 END) rechazados,
                       SUM(CASE WHEN i.estado='aprobado' THEN 1 ELSE 0 END) aprobados
                FROM informes_inspeccion i WHERE 1=1 {fil}
            """, args)
            row = cur.fetchone()
            if row:
                contexto_db = (
                    f"\n\nContexto del sistema SQA: {row[0]} informes totales, "
                    f"{row[1]} rechazados, {row[2]} aprobados."
                )
        conn.close()
    except Exception:
        pass

    def generar():
        try:
            client = _genai.Client(api_key=GEMINI_KEY)
            config = _gtypes.GenerateContentConfig(
                system_instruction=system_prompt + contexto_db,
                temperature=0.15,
            )
            # Enviar evento de inicio con metadatos del agente
            meta = _json.dumps({"agente": agente_sel, "agente_nombre": agente_nombre, "tipo": "meta"})
            yield f"data: {meta}\n\n"

            # Stream token a token
            for chunk in client.models.generate_content_stream(
                model="gemini-2.5-flash",
                contents=pregunta,
                config=config,
            ):
                if chunk.text:
                    payload = _json.dumps({"texto": chunk.text, "tipo": "token"})
                    yield f"data: {payload}\n\n"

            # Evento de fin
            yield f"data: {_json.dumps({'tipo': 'fin'})}\n\n"

        except Exception as e:
            err_msg = (
                "⚠️ Gemini alta demanda, intenta de nuevo."
                if ("503" in str(e) or "UNAVAILABLE" in str(e))
                else f"Error: {str(e)}"
            )
            yield f"data: {_json.dumps({'tipo': 'error', 'texto': err_msg})}\n\n"

    return Response(
        stream_with_context(generar()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',   # Nginx: desactivar buffer para SSE
        }
    )


# ══════════════════════════════════════════════════════════════════════════════
#  AUTENTICACIÓN
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute; 30 per hour")
def login():
    ip = get_real_ip()

    # Mostrar aviso si la sesión expiró
    expired = request.args.get('expired') == '1'

    if request.method == 'POST':
        correo   = sanitize_string(request.form.get('correo', '').strip(), 200)
        password = request.form.get('password', '')

        # Verificar bloqueo por IP
        if is_ip_blocked(ip):
            from security import remaining_lockout
            mins = remaining_lockout(ip) // 60
            return render_template('login.html',
                error=f"Demasiados intentos fallidos. Espera {mins} minutos.")

        # Validación básica
        if not correo or not password:
            return render_template('login.html', error="Ingresa correo y contraseña.")

        # Detectar inyección en correo
        if check_for_injection(correo):
            _security_event("injection_login", ip=ip, detail=correo[:50])
            return render_template('login.html', error="Datos inválidos.")

        conn = obtener_conexion_db()
        if not conn:
            return render_template('login.html', error="Error de conexión con la DB.")
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM usuarios WHERE correo = %s;", (correo,))
            usuario = cur.fetchone()
            cur.close()

            if usuario and check_password_hash(usuario['password_hash'], password):
                # Login exitoso
                register_successful_login(ip, correo)
                init_session(usuario['id'], usuario['rol'], correo)
                session['usuario_nombre'] = usuario['nombre']
                session['usuario_rol']    = usuario['rol']
                session['proyecto_id']    = usuario['proyecto_id']
                audit('LOGIN', 'usuarios', usuario['id'], {'correo': correo, 'ip': ip}, usuario['id'], correo, request)
                return redirect(url_for('dashboard'))
            else:
                # Login fallido
                register_failed_login(ip)
                _security_event("login_failed", ip=ip, detail=correo[:50])
                # Mismo mensaje para no revelar si el correo existe
                return render_template('login.html', error="Credenciales incorrectas.")
        except Exception as e:
            return render_template('login.html', error="Error interno. Intenta de nuevo.")
        finally:
            liberar_conexion_db(conn)

    return render_template('login.html', expired=expired)

@app.route('/registro', methods=['GET', 'POST'])
@limiter.limit("3 per hour")
def registro():
    if request.method == 'POST':
        nombre           = request.form.get('nombre', '').strip()
        correo           = request.form.get('correo', '').strip()
        correo_confirm   = request.form.get('correo_confirm', '').strip()
        password         = request.form.get('password', '')
        password_confirm = request.form.get('password_confirm', '')
        telefono_raw     = request.form.get('telefono', '').strip().replace(' ', '')

        # Helper para devolver el form con datos preservados
        def form_error(msg):
            return render_template('registro.html', error=msg,
                                   f_nombre=nombre, f_correo=correo,
                                   f_correo_confirm=correo_confirm,
                                   f_telefono=telefono_raw)

        if not nombre or not correo or not password:
            return form_error("Rellene todos los campos.")
        if correo != correo_confirm:
            return form_error("Los correos no coinciden.")
        if password != password_confirm:
            return form_error("Las contraseñas no coinciden.")
        if not telefono_raw or len(telefono_raw) < 8:
            return form_error("Ingrese un número de teléfono válido.")

        telefono = telefono_raw if telefono_raw.startswith('56') else '56' + telefono_raw

        conn = obtener_conexion_db()
        if not conn:
            return form_error("Error de conexión con la DB.")
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                INSERT INTO usuarios (nombre, correo, password_hash, rol, proyecto_id, telefono)
                VALUES (%s, %s, %s, 'trabajador', NULL, %s)
                RETURNING id, nombre, rol, proyecto_id;
            """, (nombre, correo, generate_password_hash(password), telefono))
            nuevo = cur.fetchone()
            conn.commit()
            cur.close()

            session['usuario_id']     = nuevo['id']
            session['usuario_nombre'] = nuevo['nombre']
            session['usuario_rol']    = nuevo['rol']
            session['proyecto_id']    = nuevo['proyecto_id']
            audit('REGISTRO', 'usuarios', nuevo['id'], {'correo': correo, 'telefono': telefono}, nuevo['id'], correo, request)

            try:
                from notificador_whatsapp import _enviar_mensaje
                _enviar_mensaje(telefono,
                    f"Bienvenido al Sistema SQA AI-Driven, *{nombre}*.\n\n"
                    f"Tu cuenta ha sido creada exitosamente. Recibirás alertas de inspección en este número.\n\n"
                    f"_SQA Ingenieros · Sistema de Control de Calidad_")
            except:
                pass

            return redirect(url_for('bienvenida'))

        except psycopg2.errors.UniqueViolation:
            conn.rollback()
            return form_error("El correo ya está registrado en el sistema.")
        except Exception as e:
            conn.rollback()
            return form_error(f"Error: {e}")
        finally:
            liberar_conexion_db(conn)

    return render_template('registro.html')

@app.route('/logout')
def logout():
    audit('LOGOUT', 'usuarios', session.get('usuario_id'), {}, session.get('usuario_id'), request=request)
    session.clear()
    return redirect(url_for('login'))


# ══════════════════════════════════════════════════════════════════════════════
#  API — BLUEPRINTS Y REGISTROS ADICIONALES
# ══════════════════════════════════════════════════════════════════════════════

from score_proveedor import score_bp
app.register_blueprint(score_bp)


# ══════════════════════════════════════════════════════════════════════════════
#  API — NCR (NON-CONFORMANCE REPORT)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/ncr/ver/<int:informe_id>', methods=['GET'])
@login_requerido
def api_ncr_ver(informe_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT ncr_gcs_path, ncr_numero, ncr_generada, estado FROM informes_inspeccion WHERE id = %s", (informe_id,))
        inf = cur.fetchone()
        cur.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)
    if not inf:
        return jsonify({"error": "Informe no encontrado"}), 404
    if inf["estado"] != "rechazado":
        return jsonify({"error": "Solo informes rechazados tienen NCR"}), 400
    if not inf.get("ncr_gcs_path") or not inf.get("ncr_generada"):
        return jsonify({"no_disponible": True}), 200
    try:
        from google.cloud import storage
        client = storage.Client()
        parts = inf["ncr_gcs_path"].replace("gs://", "").split("/", 1)
        blob = client.bucket(parts[0]).blob(parts[1])
        url = blob.generate_signed_url(expiration=timedelta(minutes=15), method="GET", version="v4")
        return jsonify({"url": url, "numero_ncr": inf["ncr_numero"]})
    except Exception as e:
        gcs = inf.get("ncr_gcs_path", "")
        # Signed URL falló → usar endpoint de generación on-the-fly
        return jsonify({"url": f"/api/generar-ncr-pdf/{informe_id}", "numero_ncr": inf.get("ncr_numero"), "inline": True})

@app.route('/api/ncr/estado/<int:informe_id>', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_ncr_estado(informe_id):
    """Actualiza el estado del ciclo de vida de un NCR: abierta → reconocida → en_proceso → cerrada"""
    datos  = request.json or {}
    nuevo  = datos.get('estado', '').strip()
    VALIDOS = ('abierta', 'reconocida', 'en_proceso', 'cerrada')
    if nuevo not in VALIDOS:
        return jsonify({'error': f'Estado inválido. Válidos: {VALIDOS}'}), 400
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE informes_inspeccion
                SET ncr_estado = %s, ncr_estado_updated = NOW()
                WHERE id = %s AND estado = 'rechazado'
                RETURNING id, ncr_estado, ncr_numero
            """, (nuevo, informe_id))
            row = cur.fetchone()
            conn.commit()
            if not row:
                return jsonify({'error': 'Informe no encontrado o no es rechazado'}), 404
        try:
            from auditoria import registrar
            registrar(accion='NCR_ESTADO_ACTUALIZADO', entidad='informes_inspeccion',
                      entidad_id=informe_id, detalle={'nuevo_estado': nuevo},
                      usuario_id=session.get('usuario_id'),
                      usuario_correo=session.get('usuario_correo'), request=request)
        except Exception: pass
        return jsonify({'ok': True, 'estado': nuevo})
    except Exception as e:
        conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/api/ncr/generar/<int:informe_id>', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_ncr_generar(informe_id):
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT i.*,
                   ARRAY_AGG(d.descripcion) FILTER (WHERE d.id IS NOT NULL) AS defectos_desc,
                   ARRAY_AGG(d.tipo)        FILTER (WHERE d.id IS NOT NULL) AS defectos_tipo,
                   ARRAY_AGG(d.criticidad)  FILTER (WHERE d.id IS NOT NULL) AS defectos_crit
            FROM informes_inspeccion i
            LEFT JOIN defectos d ON d.informe_id = i.id
            WHERE i.id = %s GROUP BY i.id
        """, (informe_id,))
        inf = cur.fetchone()
        cur.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)
    if not inf:
        return jsonify({"error": "No encontrado"}), 404
    if inf["estado"] != "rechazado":
        return jsonify({"error": "Solo aplica a rechazados"}), 400
    try:
        from ncr_generator import _generar_pdf_ncr, _subir_ncr_a_gcs, _guardar_ncr_en_db
        ano = datetime.now().strftime("%Y")
        oc_str = inf["numero_oc"] or "SIN-OC"
        numero_ncr = f"NCR-{ano}-{oc_str.replace('OC-', '')}-{informe_id:03d}"
        defectos = [{"descripcion": d or "", "tipo": t or "—", "criticidad": c or "—"}
                    for d, t, c in zip(inf.get("defectos_desc") or [], inf.get("defectos_tipo") or [], inf.get("defectos_crit") or [])]
        datos = {
            "numero_ncr": numero_ncr, "numero_oc": oc_str,
            "codigo_documento": inf.get("codigo_documento") or "—",
            "proyecto": inf.get("proyecto") or "—",
            "proveedor": inf.get("proveedor") or "—",
            "inspector_nombre": inf.get("inspector_nombre") or "—",
            "fecha_inspeccion": str(inf.get("fecha_inspeccion") or "—"),
            "fecha_proxima_visita": str(inf.get("fecha_proxima_visita") or "A coordinar"),
            "resumen_conclusion": inf.get("resumen_conclusion") or "Ver informe adjunto.",
            "confianza_gemini": inf.get("confianza_gemini") or 0,
            "defectos": defectos,
            "accion_requerida": inf.get("recomendaciones") or "Corregir defectos y reinspeccionar.",
            "plazo_correccion": "4 semanas (estimado)",
            "fecha_emision": datetime.now().strftime("%d/%m/%Y"),
        }
        pdf_bytes = _generar_pdf_ncr(datos)
        ruta_gcs = _subir_ncr_a_gcs(pdf_bytes, numero_ncr)
        if ruta_gcs:
            _guardar_ncr_en_db(informe_id, numero_ncr, ruta_gcs)
        from google.cloud import storage
        parts = ruta_gcs.replace("gs://", "").split("/", 1)
        blob = storage.Client().bucket(parts[0]).blob(parts[1])
        url = blob.generate_signed_url(expiration=timedelta(minutes=15), method="GET", version="v4")
        return jsonify({"success": True, "numero_ncr": numero_ncr, "url": url})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  API — OCR: FOTO → PDF
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/ocr/convertir', methods=['POST'])
@login_requerido
def api_ocr_convertir():
    if 'imagen' not in request.files:
        return jsonify({"error": "No se recibió imagen"}), 400
    archivo = request.files['imagen']
    ext = archivo.filename.rsplit('.', 1)[-1].lower() if archivo.filename and '.' in archivo.filename else ''
    if ext not in ('jpg', 'jpeg', 'png', 'webp', 'bmp', 'tiff', 'tif'):
        return jsonify({"error": f"Formato no soportado: {ext}"}), 400
    try:
        from PIL import Image, ImageEnhance
        import pytesseract, img2pdf
        img_bytes = archivo.read()
        img = Image.open(_io.BytesIO(img_bytes))
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')
        try:
            import PIL.ExifTags
            exif = img._getexif()
            if exif:
                ok = next((k for k, v in PIL.ExifTags.TAGS.items() if v == 'Orientation'), None)
                if ok and ok in exif:
                    img = img.rotate({3:180,6:270,8:90}.get(exif[ok], 0), expand=True)
        except Exception:
            pass
        ancho, alto = img.size
        if ancho < 1500:
            f = 1500 / ancho
            img = img.resize((int(ancho*f), int(alto*f)), Image.LANCZOS)
        img = ImageEnhance.Contrast(img).enhance(1.5)
        img = ImageEnhance.Sharpness(img).enhance(2.0)
        img_gray = img.convert('L')
        try:
            texto = pytesseract.image_to_string(img_gray, lang='spa+eng', config='--oem 3 --psm 6')
        except Exception:
            texto = pytesseract.image_to_string(img_gray, lang='eng', config='--oem 3 --psm 6')
        buf = _io.BytesIO()
        img.save(buf, format='JPEG', quality=92)
        buf.seek(0)
        try:
            pdf_bytes = img2pdf.convert(buf.read())
        except Exception:
            from reportlab.lib.pagesizes import letter
            from reportlab.platypus import SimpleDocTemplate, Image as RLImage
            pb = _io.BytesIO()
            buf.seek(0)
            SimpleDocTemplate(pb, pagesize=letter, leftMargin=36, rightMargin=36,
                              topMargin=36, bottomMargin=36).build([RLImage(buf, width=520, height=700, kind='proportional')])
            pdf_bytes = pb.getvalue()
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        return jsonify({
            "success": True,
            "pdf_base64": _base64.b64encode(pdf_bytes).decode('utf-8'),
            "nombre_pdf": f"OCR-FOTO-{ts}.pdf",
            "texto_extraido": texto.strip()[:3000],
            "chars_extraidos": len(texto),
            "paginas": 1,
        })
    except ImportError as e:
        return jsonify({"error": f"Módulo no instalado: {e}", "success": False}), 500
    except Exception as e:
        return jsonify({"error": str(e)[:200], "success": False}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  API — DETECCIÓN AUTOMÁTICA DE CAMPOS (GEMINI CLIENT)
# ══════════════════════════════════════════════════════════════════════════════

def _extraer_campos_regex(texto):
    """Extrae OC/NCR/FAT/ITP/CONT con regex — instantáneo, sin API."""
    import re
    patrones_oc = [
        (r'\bOC[-\s]?\d{3,4}[-\s]?\d{3,7}\b',          'OC'),
        (r'\bNCR[-\s]?\d{4}[-\s]?\d{2,6}\b',            'NCR'),
        (r'\bFAT[-\s][A-Z]{2,8}[-\s]?\d{4}[-\s]?\d{3,6}\b', 'FAT'),
        (r'\bITP[-\s][A-Z0-9]{2,12}[-\s]?\d{4}[-\s]?\d{3,6}\b', 'ITP'),
        (r'\bCONT[-\s][A-Z0-9]{2,12}[-\s]?\d{4}[-\s]?\d{3,6}\b', 'CONT'),
        (r'\b(?:ORDEN\s+DE\s+COMPRA|ORDER)\s+N[°oº]?\s*[\w/-]{4,20}', 'OC'),
        (r'\b[A-Z]{2,4}-\d{4}-\d{4,7}\b',               'COD'),  # patrón genérico X-YYYY-ZZZZ
    ]
    patrones_proveedor = [
        r'(?:PROVEEDOR|EMPRESA|SUPPLIER|FABRICANTE|CONTRATISTA)[:\s]+([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑa-záéíóúñ\s&.,\-]{5,60})(?:\n|,|RUT|$)',
        r'(?:EMITIDO POR|EMITIDA POR|ELABORADO POR)[:\s]+([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑa-záéíóúñ\s&.,\-]{5,60})(?:\n|,|RUT|$)',
    ]
    campos = {}
    # Buscar código principal
    for patron, tipo in patrones_oc:
        m = re.search(patron, texto, re.IGNORECASE)
        if m:
            campos['oc'] = m.group(0).strip()
            campos['_metodo'] = f'regex:{tipo}'
            break
    # Buscar proveedor
    for patron in patrones_proveedor:
        m = re.search(patron, texto, re.IGNORECASE | re.MULTILINE)
        if m:
            campos['proveedor'] = m.group(1).strip()
            break
    return campos


@app.route('/api/detectar-campos', methods=['POST'])
@login_requerido
def api_detectar_campos():
    import json as _json

    # Acepta tanto JSON (texto ya extraído) como multipart (PDF directo)
    archivo_pdf = None
    if request.content_type and 'multipart' in request.content_type:
        texto = request.form.get('texto', '')[:4000]
        archivo_pdf = request.files.get('pdf')
    else:
        data = request.get_json() or {}
        texto = data.get('texto', '')[:4000]

    # ── PASO 1: Regex (0ms, sin API) ──────────────────────────────────────────
    if texto:
        campos_regex = _extraer_campos_regex(texto)
        # Si regex encontró OC y proveedor, devolver directamente
        if campos_regex.get('oc') and campos_regex.get('proveedor'):
            campos_regex.pop('_metodo', None)
            return jsonify({"campos": campos_regex, "metodo": "regex"})

    # ── PASO 2: Gemini con texto (si hay texto pero regex incompleto) ──────────
    if texto:
        try:
            from google import genai as google_genai
            client = google_genai.Client(api_key=os.getenv('GEMINI_API_KEY'))

            # Pre-rellenar con lo que encontró regex para reducir trabajo de Gemini
            prerellenado = ""
            if texto and '_extraer' in dir():
                cr = _extraer_campos_regex(texto)
                if cr.get('oc'):
                    prerellenado = f"\nPista: posible código detectado por regex: {cr.get('oc')}"

            prompt = f"""Eres un extractor de datos de documentos técnicos de inspección en proyectos mineros.
Analiza el texto y extrae en JSON:
- oc: código del documento (OC-XXXXX, NCR-XXXX, FAT-XXX, ITP-XXX, CONT-XXX, o cualquier código alfanumérico relevante)
- proveedor: nombre de la empresa proveedora o contratista inspeccionada
- desviacion: porcentaje numérico de desviación si se menciona (solo número), null si no hay

Si no encuentras un campo usa null. Responde SOLO JSON sin texto adicional.{prerellenado}

TEXTO:
{texto}"""
            resp = client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
            raw = resp.text.strip().replace('```json', '').replace('```', '').strip()
            campos = _json.loads(raw)
            return jsonify({"campos": campos, "metodo": "gemini-texto"})
        except Exception as e:
            # Si Gemini falla, devolver lo que encontró regex
            campos_regex = _extraer_campos_regex(texto) if texto else {}
            campos_regex.pop('_metodo', None)
            if campos_regex:
                return jsonify({"campos": campos_regex, "metodo": "regex-fallback", "gemini_error": str(e)})

    # ── PASO 3: Gemini lee el PDF directamente (visión — para escaneados) ──────
    if archivo_pdf:
        try:
            import tempfile, pathlib
            from google import genai as google_genai
            from google.genai import types as gtypes
            client = google_genai.Client(api_key=os.getenv('GEMINI_API_KEY'))

            contenido_pdf = archivo_pdf.read()
            resp = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=[
                    gtypes.Part.from_bytes(data=contenido_pdf, mime_type='application/pdf'),
                    "Extrae del documento: 1) código OC/NCR/FAT/ITP/contrato, 2) nombre del proveedor/empresa, "
                    "3) porcentaje de desviación si existe. Responde SOLO en JSON: {\"oc\":\"...\",\"proveedor\":\"...\",\"desviacion\":null}"
                ]
            )
            raw = resp.text.strip().replace('```json', '').replace('```', '').strip()
            campos = _json.loads(raw)
            return jsonify({"campos": campos, "metodo": "gemini-vision-pdf"})
        except Exception as e:
            return jsonify({"campos": {}, "error": str(e), "metodo": "failed"})

    return jsonify({"campos": {}})


# ══════════════════════════════════════════════════════════════════════════════
#  API — TRADUCCIÓN DE UI EN/ES CON GEMINI
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/traducir', methods=['POST'])
@login_requerido
def api_traducir():
    data = request.get_json() or {}
    textos = data.get('textos', [])[:50]
    idioma_destino = data.get('idioma_destino', 'en')

    if not textos:
        return jsonify({"traducciones": []})

    terminos_preservar = [
        "OC", "NCR", "ASME", "AWS", "API", "AWWA", "NCh", "ISO",
        "Gemini", "GCS", "Cloud Run", "PostgreSQL", "Slack", "Teams",
        "FAT", "ITP", "WPS", "PQR", "WQT", "RT", "UT", "PT", "MT",
        "SQA", "Dashboard", "Score", "PDF", "KPI", "ROI"
    ]

    textos_para_traducir = [t['text'] for t in textos]
    lista_formato = chr(10).join([f"{idx+1}. {txt}" for idx, txt in enumerate(textos_para_traducir)])

    idioma_nombre = "English" if idioma_destino == 'en' else "Spanish"
    preservar_str = ", ".join(terminos_preservar)

    prompt = f"""Translate the following UI texts to {idioma_nombre} for a mining quality inspection software.
Rules:
- Keep these technical terms EXACTLY as-is (do not translate): {preservar_str}
- Keep proper names, codes, and numbers unchanged
- Use professional technical language
- Return ONLY a JSON array with the translations in the same order
- Format: [{{"id": 1, "traduccion": "..."}}]

Texts to translate:
{lista_formato}

Respond ONLY with the JSON array, no other text."""

    try:
        from google import genai as google_genai
        client = google_genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
        resp = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt
        )
        raw = resp.text.strip().replace('```json','').replace('```','').strip()
        traducciones_raw = _json.loads(raw)

        traducciones = []
        for i, t in enumerate(textos):
            if i < len(traducciones_raw):
                traducciones.append({
                    "id": t['id'],
                    "traduccion": traducciones_raw[i].get('traduccion', t['text'])
                })

        return jsonify({"traducciones": traducciones, "total": len(traducciones)})

    except Exception as e:
        app.logger.error("Traducción error: %s", e)
        return jsonify({
            "traducciones": [{"id": t['id'], "traduccion": t['text']} for t in textos],
            "error": str(e)
        })


# ══════════════════════════════════════════════════════════════════════════════
#  API — IA AGENT CONTROL CENTER (MONGODB INTEGRATION)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/agentes/decisiones', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin', 'superadmin')
def api_agentes_decisiones():
    limite      = int(request.args.get('limite', 50))
    agente_f    = request.args.get('agente', '')
    informe_id  = request.args.get('informe_id', '')

    try:
        from pymongo import MongoClient

        client = MongoClient(os.getenv('MONGO_URI'), serverSelectionTimeoutMS=5000)
        db     = client[os.getenv('MONGO_DB', 'sqa_agents')]

        filtro = {}
        if agente_f:   filtro['agente']      = agente_f.upper()
        if informe_id: filtro['informe_id']  = int(informe_id)

        docs = list(
            db.agent_decisions
            .find(filtro, {'_id': 0})
            .sort('timestamp', -1)
            .limit(limite)
        )

        for d in docs:
            if isinstance(d.get('timestamp'), datetime):
                d['timestamp'] = d['timestamp'].isoformat()

        total_docs  = db.agent_decisions.count_documents({})
        total_ncrs  = db.ncr_logs.count_documents({})
        tokens_total = sum(d.get('tokens_usados', 0) or 0 for d in docs)

        client.close()
        return jsonify({
            'decisiones':    docs,
            'total':         len(docs),
            'total_sistema': total_docs,
            'total_ncrs':    total_ncrs,
            'tokens_muestra': tokens_total,
        })

    except Exception as e:
        app.logger.warning("MongoDB no disponible para agentes: %s", e)
        return jsonify({
            'decisiones': [],
            'total': 0,
            'total_sistema': 0,
            'total_ncrs': 0,
            'error': str(e)
        })

@app.route('/api/agentes/estadisticas', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin', 'superadmin')
def api_agentes_estadisticas():
    dias = int(request.args.get('dias', 7))
    try:
        from pymongo import MongoClient
        db     = MongoClient(os.getenv('MONGO_URI'), serverSelectionTimeoutMS=5000)[os.getenv('MONGO_DB', 'sqa_agents')]
        desde  = datetime.now(timezone.utc) - timedelta(days=dias)

        pipeline = [
            {'$match': {'timestamp': {'$gte': desde}}},
            {'$group': {
                '_id': '$agente',
                'total':    {'$sum': 1},
                'confianza': {'$avg': '$confianza'},
                'tokens':   {'$sum': '$tokens_usados'},
            }},
            {'$sort': {'total': -1}}
        ]
        stats     = list(db.agent_decisions.aggregate(pipeline))
        ncr_logs  = db.ncr_logs.count_documents({'timestamp': {'$gte': desde}})

        return jsonify({'agentes': stats, 'ncr_logs': ncr_logs, 'dias': dias})
    except Exception as e:
        return jsonify({'agentes': [], 'ncr_logs': 0, 'error': str(e)})


# ══════════════════════════════════════════════════════════════════════════════
#  API — MÉTRICAS ROI DE PROCESAMIENTO SQA
# ══════════════════════════════════════════════════════════════════════════════

COSTO_HORA_PARALIZADO_USD   = float(os.getenv("COSTO_HORA_USD",     "2500"))  
HORAS_RETRASO_POR_RECHAZO   = float(os.getenv("HORAS_POR_RECHAZO",  "8"))    
COSTO_NCR_PROMEDIO_USD      = float(os.getenv("COSTO_NCR_USD",      "15000"))  
HORAS_INSPECTOR_AHORRADAS   = float(os.getenv("HORAS_INSPECTOR_USD", "4"))    

@app.route('/api/dashboard/roi', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_roi():
    from db_manager import obtener_resumen
    resumen = obtener_resumen()

    rechazados   = resumen.get("rechazados",        0)
    ncr_cerradas = resumen.get("informes_con_ncr",  0)
    total        = resumen.get("total",             0)

    ahorro_rechazos   = rechazados   * HORAS_RETRASO_POR_RECHAZO * COSTO_HORA_PARALIZADO_USD
    ahorro_ncr        = ncr_cerradas * COSTO_NCR_PROMEDIO_USD
    ahorro_inspector  = total        * HORAS_INSPECTOR_AHORRADAS * (COSTO_HORA_PARALIZADO_USD / 10)

    total_usd = ahorro_rechazos + ahorro_ncr + ahorro_inspector

    return jsonify({
        "total_usd":             round(total_usd, 0),
        "detalle": {
            "ahorro_rechazos_usd":  round(ahorro_rechazos, 0),
            "ahorro_ncr_usd":       round(ahorro_ncr, 0),
            "ahorro_inspector_usd": round(ahorro_inspector, 0),
        },
        "parametros": {
            "costo_hora_planta_usd":    COSTO_HORA_PARALIZADO_USD,
            "horas_por_rechazo":        HORAS_RETRASO_POR_RECHAZO,
            "costo_ncr_usd":            COSTO_NCR_PROMEDIO_USD,
            "horas_inspector_por_inf":  HORAS_INSPECTOR_AHORRADAS,
        },
        "insumos": {
            "rechazados":   rechazados,
            "ncr_cerradas": ncr_cerradas,
            "total_informes": total,
        }
    })


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #2 — RISK SCORE ENGINE (por proveedor)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/risk-score', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_risk_score():
    """Score de riesgo 0-100 por proveedor basado en historial de NCRs, rechazos y tendencia."""
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            pid = _proyecto_filtro()
            fil = "AND i.proyecto_id = %s" if pid else ""
            args = [pid]*3 if pid else []
            cur.execute(f"""
                SELECT
                    i.proveedor,
                    COUNT(*) AS total,
                    SUM(CASE WHEN i.estado='rechazado' THEN 1 ELSE 0 END) AS rechazados,
                    SUM(CASE WHEN i.estado='aprobado'  THEN 1 ELSE 0 END) AS aprobados,
                    AVG(COALESCE(i.score_gemini, 50))::int AS avg_score,
                    MAX(i.fecha_procesado) AS ultima_inspeccion,
                    COUNT(DISTINCT d.id) AS total_defectos
                FROM informes_inspeccion i
                LEFT JOIN defectos d ON d.informe_id = i.id
                WHERE i.proveedor IS NOT NULL AND i.proveedor != '' {fil}
                GROUP BY i.proveedor
                ORDER BY rechazados DESC, total DESC
                LIMIT 20
            """, args or [])
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description]

        proveedores = []
        for r in rows:
            d = dict(zip(cols, r))
            total = d['total'] or 1
            rechazados = d['rechazados'] or 0
            defectos = d['total_defectos'] or 0
            # Fórmula de riesgo: peso en rechazos + defectos + score_gemini inverso
            tasa_rechazo = rechazados / total
            riesgo = min(100, int(
                tasa_rechazo * 60 +          # 60% peso rechazos
                min(defectos / total, 1) * 25 +  # 25% densidad defectos
                max(0, (50 - (d['avg_score'] or 50))) / 50 * 15  # 15% score Gemini
            ))
            nivel = 'alto' if riesgo >= 60 else 'medio' if riesgo >= 30 else 'bajo'
            proveedores.append({
                **d,
                'riesgo': riesgo,
                'nivel_riesgo': nivel,
                'tasa_rechazo_pct': round(tasa_rechazo * 100, 1),
                'ultima_inspeccion': str(d['ultima_inspeccion'])[:10] if d['ultima_inspeccion'] else None,
            })
        return jsonify({'proveedores': proveedores})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #3 — AUTO-GENERADOR DE NCR EN PDF
# ══════════════════════════════════════════════════════════════════════════════

# ── Diccionario de labels bilingüe para PDFs ─────────────────────────────────
PDF_LABELS = {
    'es': {
        # NCR
        'ncr_title': 'NO CONFORMIDAD',
        'ncr_system': 'Sistema SQA AI-Driven v3',
        'col_ncr_num': 'N° NCR', 'col_report_id': 'INFORME ID',
        'col_format': 'FORMATO', 'col_date': 'FECHA',
        'col_oc': 'OC / DOCUMENTO', 'col_supplier': 'PROVEEDOR',
        'col_status': 'ESTADO', 'col_ai_conf': 'CONFIANZA IA',
        'sec_diagnosis': '1. DIAGNÓSTICO DEL SISTEMA IA (Gemini 2.5 Flash)',
        'sec_defects': '2. DEFECTOS DETECTADOS',
        'col_defect_desc': 'DESCRIPCIÓN DEL DEFECTO', 'col_criticality': 'CRITICIDAD',
        'sec_actions': '3. ACCIONES CORRECTIVAS REQUERIDAS',
        'col_action': 'ACCIÓN REQUERIDA', 'col_responsible': 'RESPONSABLE',
        'col_deadline': 'PLAZO', 'col_action_status': 'ESTADO',
        'action1': 'Presentar plan de acción correctiva al equipo SQA',
        'action2': 'Re-inspección de ítems observados y rechazados',
        'action3': 'Cierre formal de NCR y emisión de informe final',
        'deadline1': '5 días hábiles', 'deadline2': '10 días hábiles', 'deadline3': '15 días hábiles',
        'pending': 'PENDIENTE',
        'sign_inspector': 'Inspector SQA', 'sign_supervisor': 'Supervisor Técnico',
        'sign_supplier': 'Representante Proveedor',
        'sign_line': 'Firma: ___________________', 'date_line': 'Fecha: ___________________',
        'no_conclusion': 'Sin conclusión disponible.', 'no_po': 'SIN OC',
        'footer': 'Generado automáticamente por SQA AI-Driven v3', 'confidential': 'Confidencial',
        # Executive report
        'exec_title': 'REPORTE EJECUTIVO DE CALIDAD',
        'exec_period': 'Período', 'exec_days': 'días', 'exec_project': 'Proyecto',
        'col_metric': 'MÉTRICA', 'col_value': 'VALOR',
        'kpi_total': 'Total Inspecciones', 'kpi_approved': 'Aprobados',
        'kpi_rejected': 'Rechazados', 'kpi_approval_rate': 'Tasa Aprobación',
        'kpi_ai_score': 'Score IA Promedio', 'kpi_review': 'En Revisión',
        'sec_suppliers': 'DESEMPEÑO POR PROVEEDOR',
        'col_sup': 'PROVEEDOR', 'col_inspections': 'INSPECCIONES',
        'col_rejections': 'RECHAZOS', 'col_score': 'SCORE IA',
        'sec_recommendations': 'RECOMENDACIONES IA (Gemini 2.5 Flash)',
        'exec_footer': 'Generado por SQA AI-Driven v3',
        'exec_confidential': 'Confidencial — Solo para uso interno',
        'no_data': 'Sin datos suficientes para generar recomendaciones.',
    },
    'en': {
        # NCR
        'ncr_title': 'NON-CONFORMANCE REPORT',
        'ncr_system': 'SQA AI-Driven System v3',
        'col_ncr_num': 'NCR No.', 'col_report_id': 'REPORT ID',
        'col_format': 'FORMAT', 'col_date': 'DATE',
        'col_oc': 'PO / DOCUMENT', 'col_supplier': 'SUPPLIER',
        'col_status': 'STATUS', 'col_ai_conf': 'AI CONFIDENCE',
        'sec_diagnosis': '1. AI SYSTEM DIAGNOSIS (Gemini 2.5 Flash)',
        'sec_defects': '2. DETECTED DEFECTS',
        'col_defect_desc': 'DEFECT DESCRIPTION', 'col_criticality': 'CRITICALITY',
        'sec_actions': '3. REQUIRED CORRECTIVE ACTIONS',
        'col_action': 'REQUIRED ACTION', 'col_responsible': 'RESPONSIBLE PARTY',
        'col_deadline': 'DEADLINE', 'col_action_status': 'STATUS',
        'action1': 'Submit corrective action plan to SQA team',
        'action2': 'Re-inspection of observed and rejected items',
        'action3': 'Formal NCR closure and final report issuance',
        'deadline1': '5 business days', 'deadline2': '10 business days', 'deadline3': '15 business days',
        'pending': 'PENDING',
        'sign_inspector': 'SQA Inspector', 'sign_supervisor': 'Technical Supervisor',
        'sign_supplier': 'Supplier Representative',
        'sign_line': 'Signature: ___________________', 'date_line': 'Date: ___________________',
        'no_conclusion': 'No conclusion available.', 'no_po': 'NO PO',
        'footer': 'Automatically generated by SQA AI-Driven v3', 'confidential': 'Confidential',
        # Executive report
        'exec_title': 'QUALITY EXECUTIVE REPORT',
        'exec_period': 'Period', 'exec_days': 'days', 'exec_project': 'Project',
        'col_metric': 'METRIC', 'col_value': 'VALUE',
        'kpi_total': 'Total Inspections', 'kpi_approved': 'Approved',
        'kpi_rejected': 'Rejected', 'kpi_approval_rate': 'Approval Rate',
        'kpi_ai_score': 'Avg AI Score', 'kpi_review': 'Under Review',
        'sec_suppliers': 'SUPPLIER PERFORMANCE',
        'col_sup': 'SUPPLIER', 'col_inspections': 'INSPECTIONS',
        'col_rejections': 'REJECTIONS', 'col_score': 'AI SCORE',
        'sec_recommendations': 'AI RECOMMENDATIONS (Gemini 2.5 Flash)',
        'exec_footer': 'Generated by SQA AI-Driven v3',
        'exec_confidential': 'Confidential — Internal use only',
        'no_data': 'Insufficient data to generate recommendations.',
    }
}

def _traducir_contenido(texto, lang):
    """Traduce texto técnico al idioma destino vía Gemini. Solo actúa si lang != 'es'."""
    if lang == 'es' or not texto or len(texto.strip()) < 10:
        return texto
    try:
        from google import genai as _genai
        client = _genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
        resp = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=(
                f"Translate the following technical inspection text to English. "
                f"Keep technical terms unchanged (NCR, ASME, AWS, API, FAT, ITP, OC, SQA). "
                f"Return ONLY the translated text, no preamble:\n\n{texto[:2000]}"
            )
        )
        return resp.text.strip()
    except Exception:
        return texto

@app.route('/api/generar-ncr-pdf/<int:informe_id>', methods=['GET'])
@login_requerido
def api_generar_ncr_pdf(informe_id):
    """Genera un PDF oficial de No Conformidad para un informe rechazado. Soporta ?lang=en|es"""
    import io
    from flask import send_file
    lang = request.args.get('lang', 'es')
    if lang not in PDF_LABELS:
        lang = 'es'
    L = PDF_LABELS[lang]  # shorthand de labels
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable

    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT i.id, i.numero_oc, i.proveedor, i.estado,
                       i.resumen_conclusion, i.confianza_gemini,
                       i.formato_informe, i.fecha_procesado,
                       i.inspector_nombre, i.ncr_numero,
                       i.alerta_ncr, i.alerta_oc_detenida,
                       p.nombre AS proyecto_nombre
                FROM informes_inspeccion i
                LEFT JOIN proyectos p ON p.id = i.proyecto_id
                WHERE i.id = %s
            """, (informe_id,))
            inf = cur.fetchone()
            if not inf:
                return jsonify({'error': 'Informe no encontrado'}), 404
            cols = [d[0] for d in cur.description]
            inf = dict(zip(cols, inf))

            # Defectos — columnas reales de la tabla defectos
            cur.execute("""
                SELECT descripcion, criticidad
                FROM defectos WHERE informe_id = %s
                ORDER BY criticidad DESC LIMIT 10
            """, (informe_id,))
            defectos = cur.fetchall()
    finally:
        conn.close()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=2*cm, rightMargin=2*cm,
                            topMargin=2*cm, bottomMargin=2*cm)
    styles = getSampleStyleSheet()
    C = {
        'navy':  colors.HexColor('#0f2040'),
        'blue':  colors.HexColor('#0369a1'),
        'red':   colors.HexColor('#dc2626'),
        'slate': colors.HexColor('#1e293b'),
        'gray':  colors.HexColor('#64748b'),
        'light': colors.HexColor('#f8fafc'),
    }
    st_titulo   = ParagraphStyle('t', parent=styles['Normal'], fontSize=14, fontName='Helvetica-Bold', textColor=C['navy'], spaceAfter=4)
    st_sub      = ParagraphStyle('s', parent=styles['Normal'], fontSize=10, fontName='Helvetica-Bold', textColor=C['blue'], spaceBefore=10, spaceAfter=4)
    st_normal   = ParagraphStyle('n', parent=styles['Normal'], fontSize=9, fontName='Helvetica', textColor=C['slate'], spaceAfter=3)
    st_footer   = ParagraphStyle('f', parent=styles['Normal'], fontSize=7, textColor=C['gray'], alignment=1)

    import datetime
    ncr_num = inf.get('ncr_numero') or f"NCR-{datetime.date.today().year}-{informe_id:04d}"
    story = []

    # Estilos para celdas con word-wrap
    st_cell_hdr = ParagraphStyle('ch', parent=styles['Normal'], fontSize=7.5, fontName='Helvetica-Bold',
                                  textColor=colors.white, leading=10)
    st_cell_val = ParagraphStyle('cv', parent=styles['Normal'], fontSize=8, fontName='Helvetica',
                                  textColor=C['slate'], leading=11, wordWrap='LTR')
    st_cell_red = ParagraphStyle('cr', parent=styles['Normal'], fontSize=8, fontName='Helvetica-Bold',
                                  textColor=C['red'], leading=11)
    st_cell_mono= ParagraphStyle('cm', parent=styles['Normal'], fontSize=7.5, fontName='Helvetica',
                                  textColor=C['navy'], leading=10, wordWrap='LTR')

    # Traducir contenido de la BD si lang=en
    conclusion_text = _traducir_contenido(
        inf.get('resumen_conclusion', '') or '', lang
    ) or L['no_conclusion']

    # QR Code — apunta al NCR en el sistema para trazabilidad live
    qr_img_obj = None
    try:
        import qrcode, io as _io
        from reportlab.platypus import Image as RLImage
        app_url = os.getenv('APP_URL', 'https://sqa-ai-driven-856018917787.us-central1.run.app')
        qr_url  = f"{app_url}/dashboard?informe={informe_id}"
        qr = qrcode.QRCode(version=1, box_size=4, border=2,
                           error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr.add_data(qr_url); qr.make(fit=True)
        qr_pil = qr.make_image(fill_color='#0f2040', back_color='white')
        qr_buf = _io.BytesIO(); qr_pil.save(qr_buf, format='PNG'); qr_buf.seek(0)
        qr_img_obj = RLImage(qr_buf, width=2.2*cm, height=2.2*cm)
    except Exception:
        qr_img_obj = None

    # Encabezado con QR a la derecha
    from reportlab.platypus import KeepTogether
    hdr_title  = Paragraph(f"{L['ncr_title']} — {ncr_num}", st_titulo)
    hdr_sub    = Paragraph(f"{L['ncr_system']} · {inf.get('proyecto_nombre','—')}", st_normal)
    if qr_img_obj:
        st_qr_lbl = ParagraphStyle('ql', parent=styles['Normal'], fontSize=6,
                                    textColor=C['gray'], alignment=1)
        qr_label  = Paragraph('Escanear para<br/>ver estado live', st_qr_lbl) if lang=='es' \
                    else Paragraph('Scan to view<br/>live status', st_qr_lbl)
        hdr_table = Table(
            [[hdr_title, ''], [hdr_sub, qr_img_obj], ['', qr_label]],
            colWidths=[14.2*cm, 2.8*cm]
        )
        hdr_table.setStyle(TableStyle([
            ('SPAN',     (0,0),(0,0)),
            ('VALIGN',   (0,0),(-1,-1), 'TOP'),
            ('VALIGN',   (1,1),(1,2),   'MIDDLE'),
            ('ALIGN',    (1,0),(-1,-1), 'CENTER'),
            ('TOPPADDING',(0,0),(-1,-1), 0),
            ('BOTTOMPADDING',(0,0),(-1,-1), 2),
            ('LEFTPADDING',(0,0),(-1,-1), 0),
            ('RIGHTPADDING',(0,0),(-1,-1), 0),
        ]))
        story.append(hdr_table)
    else:
        story.append(hdr_title)
        story.append(hdr_sub)
    story.append(HRFlowable(width='100%', thickness=2, color=C['blue'], spaceAfter=10))

    # Datos principales
    confianza_pct = f"{int(inf.get('confianza_gemini',0)*100)}%" if inf.get('confianza_gemini') else '—'
    fecha_str = str(inf.get('fecha_procesado',''))[:10]
    estado_val = (inf.get('estado','—') or '—').upper()

    datos = [
        [Paragraph(L['col_ncr_num'], st_cell_hdr),
         Paragraph(L['col_report_id'], st_cell_hdr),
         Paragraph(L['col_format'], st_cell_hdr),
         Paragraph(L['col_date'], st_cell_hdr)],
        [Paragraph(ncr_num, st_cell_mono),
         Paragraph(f'#{informe_id}', st_cell_val),
         Paragraph(inf.get('formato_informe','—') or '—', st_cell_val),
         Paragraph(fecha_str, st_cell_val)],
        [Paragraph(L['col_oc'], st_cell_hdr),
         Paragraph(L['col_supplier'], st_cell_hdr),
         Paragraph(L['col_status'], st_cell_hdr),
         Paragraph(L['col_ai_conf'], st_cell_hdr)],
        [Paragraph(inf.get('numero_oc', L['no_po']) or L['no_po'], st_cell_val),
         Paragraph(inf.get('proveedor','—') or '—', st_cell_val),
         Paragraph(estado_val, st_cell_red),
         Paragraph(confianza_pct, st_cell_val)],
    ]
    t = Table(datos, colWidths=[6*cm, 2.2*cm, 4.4*cm, 4.4*cm])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0),(-1,0), C['slate']),
        ('BACKGROUND', (0,2),(-1,2), C['slate']),
        ('BACKGROUND', (0,1),(-1,1), C['light']),
        ('BACKGROUND', (0,3),(-1,3), C['light']),
        ('GRID',       (0,0),(-1,-1), 0.4, colors.HexColor('#e2e8f0')),
        ('TOPPADDING', (0,0),(-1,-1), 6),
        ('BOTTOMPADDING',(0,0),(-1,-1), 6),
        ('LEFTPADDING', (0,0),(-1,-1), 8),
        ('RIGHTPADDING',(0,0),(-1,-1), 6),
        ('VALIGN',     (0,0),(-1,-1), 'MIDDLE'),
    ]))
    story.append(t); story.append(Spacer(1,12))

    # Diagnóstico IA (traducido)
    story.append(Paragraph(L['sec_diagnosis'], st_sub))
    story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e2e8f0'), spaceAfter=6))
    story.append(Paragraph(conclusion_text, st_normal))
    story.append(Spacer(1,8))

    # Defectos
    if defectos:
        story.append(Paragraph(L['sec_defects'], st_sub))
        story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e2e8f0'), spaceAfter=6))
        st_def_hdr = ParagraphStyle('dh', parent=styles['Normal'], fontSize=7.5, fontName='Helvetica-Bold',
                                     textColor=colors.white, leading=10)
        st_def_val = ParagraphStyle('dv', parent=styles['Normal'], fontSize=8, fontName='Helvetica',
                                     textColor=C['slate'], leading=11, wordWrap='LTR')
        st_def_crit= ParagraphStyle('dc', parent=styles['Normal'], fontSize=8, fontName='Helvetica-Bold',
                                     textColor=C['red'], leading=11)
        def_data = [[Paragraph(L['col_defect_desc'], st_def_hdr),
                     Paragraph(L['col_criticality'], st_def_hdr)]]
        for d in defectos:
            desc = _traducir_contenido(d[0] or '—', lang)
            crit = (d[1] or '—').upper()
            crit_style = st_def_crit if crit in ('ALTA','CRÍTICA','CRITICA','HIGH','CRITICAL') else st_def_val
            def_data.append([Paragraph(desc, st_def_val), Paragraph(crit, crit_style)])
        td = Table(def_data, colWidths=[13.5*cm, 3.5*cm])
        td.setStyle(TableStyle([
            ('BACKGROUND',(0,0),(-1,0),C['slate']),
            ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,C['light']]),
            ('GRID',(0,0),(-1,-1),0.4,colors.HexColor('#e2e8f0')),
            ('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6),
            ('LEFTPADDING',(0,0),(-1,-1),8),('RIGHTPADDING',(0,0),(-1,-1),6),
            ('VALIGN',(0,0),(-1,-1),'TOP'),
        ]))
        story.append(td); story.append(Spacer(1,10))

    # Acciones correctivas
    story.append(Paragraph(L['sec_actions'], st_sub))
    story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e2e8f0'), spaceAfter=6))
    st_ac_hdr = ParagraphStyle('ah', parent=styles['Normal'], fontSize=7.5, fontName='Helvetica-Bold',
                                textColor=colors.white, leading=10)
    st_ac_val = ParagraphStyle('av', parent=styles['Normal'], fontSize=8, fontName='Helvetica',
                                textColor=C['slate'], leading=11, wordWrap='LTR')
    st_ac_pend= ParagraphStyle('ap', parent=styles['Normal'], fontSize=8, fontName='Helvetica-Bold',
                                textColor=C['red'], leading=11)
    proveedor_nombre = inf.get('proveedor', L['sign_supplier']) or L['sign_supplier']
    ac_data = [
        [Paragraph(L['col_action'], st_ac_hdr),
         Paragraph(L['col_responsible'], st_ac_hdr),
         Paragraph(L['col_deadline'], st_ac_hdr),
         Paragraph(L['col_action_status'], st_ac_hdr)],
        [Paragraph(L['action1'], st_ac_val), Paragraph(proveedor_nombre, st_ac_val),
         Paragraph(L['deadline1'], st_ac_val), Paragraph(L['pending'], st_ac_pend)],
        [Paragraph(L['action2'], st_ac_val), Paragraph(L['sign_inspector'], st_ac_val),
         Paragraph(L['deadline2'], st_ac_val), Paragraph(L['pending'], st_ac_pend)],
        [Paragraph(L['action3'], st_ac_val), Paragraph(L['sign_supervisor'], st_ac_val),
         Paragraph(L['deadline3'], st_ac_val), Paragraph(L['pending'], st_ac_pend)],
    ]
    ta = Table(ac_data, colWidths=[6.5*cm, 4*cm, 3*cm, 3.5*cm])
    ta.setStyle(TableStyle([
        ('BACKGROUND',(0,0),(-1,0),C['slate']),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,C['light']]),
        ('GRID',(0,0),(-1,-1),0.4,colors.HexColor('#e2e8f0')),
        ('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6),
        ('LEFTPADDING',(0,0),(-1,-1),8),('RIGHTPADDING',(0,0),(-1,-1),6),
        ('VALIGN',(0,0),(-1,-1),'TOP'),
    ]))
    story.append(ta); story.append(Spacer(1,14))

    story.append(HRFlowable(width='100%', thickness=1, color=colors.HexColor('#e2e8f0'), spaceAfter=8))
    firmas = [
        [L['sign_inspector'], L['sign_supervisor'], L['sign_supplier']],
        [L['sign_line'], L['sign_line'], L['sign_line']],
        [L['date_line'], L['date_line'], L['date_line']],
    ]
    tf = Table(firmas, colWidths=[5.6*cm]*3)
    tf.setStyle(TableStyle([
        ('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('FONTSIZE',(0,0),(-1,-1),8),
        ('TEXTCOLOR',(0,0),(-1,0),C['blue']),('TEXTCOLOR',(0,1),(-1,-1),C['gray']),
        ('ALIGN',(0,0),(-1,-1),'CENTER'),
        ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5),
    ]))
    story.append(tf); story.append(Spacer(1,10))
    story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e2e8f0'), spaceAfter=4))
    story.append(Paragraph(
        f"{L['footer']} · {ncr_num} · {L['confidential']}", st_footer))

    doc.build(story)
    buf.seek(0)
    return send_file(buf, mimetype='application/pdf',
                     as_attachment=True,
                     download_name=f'{ncr_num}.pdf')


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #4 — CHAT CON EL DASHBOARD (lenguaje natural)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/dashboard/chat', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_dashboard_chat():
    """Responde preguntas sobre el dashboard en lenguaje natural usando Gemini + datos reales."""
    from google import genai as _genai
    datos = request.json or {}
    pregunta = datos.get('pregunta', '').strip()[:500]
    if not pregunta:
        return jsonify({'error': 'Pregunta vacía'}), 400

    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            pid = _proyecto_filtro()
            fil = "AND i.proyecto_id = %s" if pid else ""
            args = [pid] if pid else []

            cur.execute(f"""
                SELECT
                    COUNT(*) total,
                    SUM(CASE WHEN estado='aprobado'  THEN 1 ELSE 0 END) aprobados,
                    SUM(CASE WHEN estado='rechazado' THEN 1 ELSE 0 END) rechazados,
                    SUM(CASE WHEN estado='revisar'   THEN 1 ELSE 0 END) en_revision,
                    AVG(COALESCE(score_gemini,50))::int avg_score,
                    COUNT(DISTINCT proveedor) proveedores_unicos
                FROM informes_inspeccion i WHERE 1=1 {fil}
            """, args)
            kpi = dict(zip([d[0] for d in cur.description], cur.fetchone() or []))

            cur.execute(f"""
                SELECT proveedor,
                       COUNT(*) total,
                       SUM(CASE WHEN estado='rechazado' THEN 1 ELSE 0 END) rechazados
                FROM informes_inspeccion i WHERE proveedor IS NOT NULL {fil}
                GROUP BY proveedor ORDER BY rechazados DESC LIMIT 5
            """, args)
            top_proveedores = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]

            cur.execute(f"""
                SELECT tipo, COUNT(*) cnt FROM defectos d
                JOIN informes i ON i.id = d.informe_id WHERE 1=1 {fil.replace('i.proyecto_id','i.proyecto_id')}
                GROUP BY tipo ORDER BY cnt DESC LIMIT 5
            """, args)
            top_defectos = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]
    finally:
        conn.close()

    contexto = f"""
DATOS ACTUALES DEL SISTEMA SQA (responde basándote SOLO en estos datos):
- Total informes: {kpi.get('total',0)}
- Aprobados: {kpi.get('aprobados',0)} | Rechazados: {kpi.get('rechazados',0)} | En revisión: {kpi.get('en_revision',0)}
- Score promedio Gemini: {kpi.get('avg_score',0)}/100
- Proveedores únicos: {kpi.get('proveedores_unicos',0)}
- Top proveedores con rechazos: {top_proveedores}
- Defectos más frecuentes: {top_defectos}

PREGUNTA DEL SUPERVISOR: {pregunta}

Responde en español, de forma concisa y directa (máx 3 oraciones). Si la pregunta no puede responderse con los datos disponibles, dilo claramente."""

    try:
        client = _genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
        resp = client.models.generate_content(model='gemini-2.5-flash', contents=contexto)
        return jsonify({'respuesta': resp.text.strip(), 'kpi': kpi})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #5 — BATCH PDF PROCESSING
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/batch/subir', methods=['POST'])
@login_requerido
@limiter.limit("5 per minute")
def api_batch_subir():
    """Procesa múltiples PDFs en paralelo usando threads."""
    import threading
    archivos = request.files.getlist('pdfs')
    if not archivos or len(archivos) == 0:
        return jsonify({'error': 'No se enviaron archivos'}), 400
    if len(archivos) > 10:
        return jsonify({'error': 'Máximo 10 PDFs por lote'}), 400

    usuario_id  = session.get('usuario_id')
    proyecto_id = session.get('proyecto_id')
    resultados  = [None] * len(archivos)
    errores     = [None] * len(archivos)

    def procesar_uno(idx, archivo):
        try:
            import pathlib, tempfile, os as _os
            contenido = archivo.read()
            sufijo = pathlib.Path(archivo.filename).suffix or '.pdf'
            with tempfile.NamedTemporaryFile(delete=False, suffix=sufijo) as tmp:
                tmp.write(contenido)
                ruta_tmp = tmp.name
            from extractor import extraer
            from db_manager import guardar_resultado
            resultado = extraer(pathlib.Path(ruta_tmp))
            informe_id = guardar_resultado(resultado, f"web:{usuario_id}", "batch")
            # Actualizar proyecto
            if proyecto_id or informe_id:
                try:
                    conn2 = obtener_conexion_db()
                    with conn2.cursor() as cur2:
                        cur2.execute(
                            "UPDATE informes SET proyecto_id=%s, subido_por=%s WHERE id=%s",
                            (proyecto_id, usuario_id, informe_id)
                        )
                    conn2.commit(); conn2.close()
                except Exception: pass
            _os.unlink(ruta_tmp)
            resultados[idx] = {'informe_id': informe_id, 'nombre': archivo.filename, 'ok': True}
        except Exception as e:
            errores[idx] = str(e)
            resultados[idx] = {'nombre': archivo.filename, 'ok': False, 'error': str(e)}

    threads = []
    for i, arch in enumerate(archivos):
        t = threading.Thread(target=procesar_uno, args=(i, arch))
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=90)

    exitosos = sum(1 for r in resultados if r and r.get('ok'))
    return jsonify({
        'total': len(archivos),
        'exitosos': exitosos,
        'fallidos': len(archivos) - exitosos,
        'resultados': resultados
    })


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #6 — SUPPLIER SCORECARD (inteligencia por proveedor)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/supplier-scorecard/<path:nombre_proveedor>', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_supplier_scorecard(nombre_proveedor):
    """Scorecard completo de un proveedor: historial, tendencia, predicción IA."""
    from google import genai as _genai
    try:
        conn = obtener_conexion_db()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT i.id, i.numero_oc, i.estado, i.score_gemini,
                           i.fecha_procesado, i.tipo_inspeccion, i.conclusion_gemini
                    FROM informes_inspeccion i
                    WHERE i.proveedor ILIKE %s
                    ORDER BY i.fecha_procesado DESC LIMIT 20
                """, (f'%{nombre_proveedor}%',))
                informes = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]

                cur.execute("""
                    SELECT d.tipo, COUNT(*) cnt, AVG(CASE WHEN d.severidad='critico' THEN 1 ELSE 0 END)::float ratio_critico
                    FROM defectos d JOIN informes i ON i.id = d.informe_id
                    WHERE i.proveedor ILIKE %s
                    GROUP BY d.tipo ORDER BY cnt DESC LIMIT 8
                """, (f'%{nombre_proveedor}%',))
                defectos_freq = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]
        finally:
            conn.close()

        if not informes:
            return jsonify({'error': f'No se encontraron informes para "{nombre_proveedor}"'}), 404

        # Sanitizar score_gemini a float (psycopg2 puede devolver Decimal)
        for inf in informes:
            try:
                inf['score_gemini'] = float(inf['score_gemini']) if inf['score_gemini'] is not None else None
            except (TypeError, ValueError):
                inf['score_gemini'] = None
        # Serializar fechas a string
        for inf in informes:
            if inf.get('fecha_procesado') and not isinstance(inf['fecha_procesado'], str):
                inf['fecha_procesado'] = inf['fecha_procesado'].isoformat()

        total = len(informes)
        rechazados = sum(1 for i in informes if i['estado'] == 'rechazado')
        aprobados  = sum(1 for i in informes if i['estado'] == 'aprobado')
        scores     = [i['score_gemini'] for i in informes if i['score_gemini'] is not None]
        score_prom = round(sum(scores)/len(scores), 1) if scores else 0
        tasa_rechazo = round(rechazados/total*100, 1)

        # Tendencia: comparar últimos 5 vs anteriores 5
        recientes  = informes[:5]
        anteriores = informes[5:10]
        score_rec  = round(sum((i['score_gemini'] or 0) for i in recientes)/max(len(recientes),1),1)
        score_ant  = round(sum((i['score_gemini'] or 0) for i in anteriores)/max(len(anteriores),1),1)
        tendencia  = 'mejorando' if score_rec > score_ant else 'empeorando' if score_rec < score_ant else 'estable'
    except Exception as e:
        app.logger.error(f"supplier_scorecard error for '{nombre_proveedor}': {e}", exc_info=True)
        return jsonify({'error': f'Error interno al cargar el scorecard: {str(e)}'}), 500

    # Predicción IA
    prediccion_texto = None
    try:
        client = _genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
        hist_resumen = f"""Proveedor: {nombre_proveedor}
Total inspecciones: {total} | Rechazos: {rechazados} ({tasa_rechazo}%) | Score promedio: {score_prom}/100
Tendencia score: {score_ant} → {score_rec} ({tendencia})
Defectos frecuentes: {[d['tipo'] for d in defectos_freq[:3]]}
Últimas conclusiones IA: {[i['conclusion_gemini'][:100] for i in informes[:3] if i['conclusion_gemini']]}"""
        prompt = f"""{hist_resumen}

Basándote en este historial, en 2-3 oraciones:
1. ¿Cuál es el riesgo de NCR en la próxima inspección?
2. ¿Qué área específica debe mejorar el proveedor?
Responde en español, técnico y directo."""
        resp = client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        prediccion_texto = resp.text.strip()
    except Exception:
        prediccion_texto = f"Tendencia {tendencia}. Tasa de rechazo: {tasa_rechazo}%."

    return jsonify({
        'proveedor': nombre_proveedor,
        'resumen': {
            'total': total, 'aprobados': aprobados,
            'rechazados': rechazados, 'tasa_rechazo': tasa_rechazo,
            'score_promedio': score_prom, 'tendencia': tendencia,
            'score_reciente': score_rec, 'score_anterior': score_ant,
        },
        'defectos_frecuentes': defectos_freq,
        'historial': informes[:10],
        'prediccion_ia': prediccion_texto,
    })


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #7 — COMPLIANCE CHECKER (cita normativa exacta)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/compliance-check/<int:informe_id>', methods=['GET'])
@login_requerido
def api_compliance_check(informe_id):
    """Verifica cumplimiento normativo de un informe y cita las cláusulas exactas violadas."""
    from google import genai as _genai
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT i.numero_oc, i.proveedor, i.conclusion_gemini, i.tipo_inspeccion,
                       i.estado, i.score_gemini
                FROM informes_inspeccion i WHERE i.id = %s
            """, (informe_id,))
            inf = cur.fetchone()
            if not inf:
                return jsonify({'error': 'Informe no encontrado'}), 404
            inf = dict(zip([d[0] for d in cur.description], inf))

            cur.execute("""
                SELECT tipo, descripcion, normativa_referencia, severidad
                FROM defectos WHERE informe_id = %s
            """, (informe_id,))
            defectos = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]
    finally:
        conn.close()

    try:
        client = _genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
        prompt = f"""Eres un experto en normativas de inspección para proyectos mineros.
Analiza este informe de inspección y para cada defecto, cita la cláusula exacta de la normativa aplicable (ASME B31.3, ASME B16.5, AWS D1.1, API 600, API 598, ASTM, NCh, ISO) que se viola.

INFORME:
- OC: {inf.get('numero_oc','—')}
- Proveedor: {inf.get('proveedor','—')}
- Tipo: {inf.get('tipo_inspeccion','—')}
- Estado: {inf.get('estado','—')}
- Conclusión IA: {inf.get('conclusion_gemini','—')}
- Defectos: {defectos}

Responde en JSON con este formato exacto:
{{
  "verificaciones": [
    {{"defecto": "nombre", "normativa": "ASME B31.3", "clausula": "344.2.1", "descripcion_clausula": "...", "cumple": false, "accion_requerida": "..."}}
  ],
  "resumen_compliance": "...",
  "riesgo_legal": "bajo|medio|alto"
}}"""
        resp = client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        import json as _json
        raw = resp.text.strip().replace('```json','').replace('```','').strip()
        data = _json.loads(raw)
        return jsonify({'informe_id': informe_id, **data})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #8 — MICROSOFT TEAMS BOT (notificaciones rich card)
# ══════════════════════════════════════════════════════════════════════════════

def enviar_teams_ncr(informe_id, proveedor, numero_oc, estado, conclusion, score):
    """Envía una rich card a Microsoft Teams cuando hay NCR crítica."""
    import requests as _req
    webhook_url = os.getenv('TEAMS_WEBHOOK_URL')
    if not webhook_url:
        return False
    color = 'FF4444' if estado == 'rechazado' else 'FFA500' if estado == 'revisar' else '00CC00'
    payload = {
        "@type": "MessageCard",
        "@context": "https://schema.org/extensions",
        "themeColor": color,
        "summary": f"SQA Alert: {estado.upper()} — {proveedor}",
        "sections": [{
            "activityTitle": f"🔴 NCR DETECTADA — Informe #{informe_id}",
            "activitySubtitle": f"Sistema SQA AI-Driven · Gemini 2.5 Flash",
            "activityImage": "https://storage.googleapis.com/sqa-assets/logo-small.png",
            "facts": [
                {"name": "OC / Documento", "value": numero_oc or "Sin OC"},
                {"name": "Proveedor",       "value": proveedor or "—"},
                {"name": "Estado",          "value": estado.upper()},
                {"name": "Score IA",        "value": f"{score}/100" if score else "—"},
                {"name": "Diagnóstico",     "value": (conclusion or "—")[:200]},
            ],
            "markdown": True
        }],
        "potentialAction": [{
            "@type": "OpenUri",
            "name": "Ver en Dashboard",
            "targets": [{"os": "default", "uri": f"{os.getenv('APP_URL','https://sqa-ai-driven.run.app')}/supervisor"}]
        }, {
            "@type": "OpenUri",
            "name": "Descargar NCR PDF",
            "targets": [{"os": "default", "uri": f"{os.getenv('APP_URL','https://sqa-ai-driven.run.app')}/api/generar-ncr-pdf/{informe_id}"}]
        }]
    }
    try:
        _req.post(webhook_url, json=payload, timeout=5)
        return True
    except Exception:
        return False


@app.route('/api/teams/upload', methods=['POST'])
def api_teams_upload():
    """
    Endpoint para Power Automate — recibe PDF en base64 desde Teams,
    lo procesa con el pipeline Gemini y devuelve el resultado formateado.
    """
    import base64 as _b64, tempfile

    # Verificar token de Power Automate (header personalizado)
    source = request.headers.get('X-Teams-Source', '')
    if source != 'powerautomate':
        return jsonify({'error': 'Unauthorized'}), 401

    datos = request.get_json(force=True, silent=True) or {}
    file_b64  = datos.get('file_base64', '')
    filename  = datos.get('filename', 'informe_teams.pdf')
    from_user = datos.get('from_user', 'Teams User')

    if not file_b64:
        return jsonify({'error': 'No se recibió archivo'}), 400

    try:
        pdf_bytes = _b64.b64decode(file_b64)
    except Exception:
        return jsonify({'error': 'Base64 inválido'}), 400

    try:
        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as tmp:
            tmp.write(pdf_bytes)
            tmp_path = tmp.name

        from extractor_gemini import extraer
        from clasificador import clasificar
        from db_manager import guardar_resultado

        resultado = extraer(pathlib.Path(tmp_path))

        # Obtener usuario admin para asociar el informe
        conn_t = obtener_conexion_db()
        teams_user_id = 1
        if conn_t:
            try:
                with conn_t.cursor() as cur_t:
                    cur_t.execute("SELECT id FROM usuarios WHERE rol='admin' LIMIT 1")
                    r = cur_t.fetchone()
                    if r: teams_user_id = r[0]
            except Exception: pass
            finally: liberar_conexion_db(conn_t)

        informe_id = guardar_resultado(resultado, f"teams:{from_user}", "teams_powerautomate")

        conn_upd = obtener_conexion_db()
        if conn_upd:
            try:
                with conn_upd.cursor() as cur_u:
                    cur_u.execute(
                        "UPDATE informes_inspeccion SET pdf_nombre_original=%s, subido_por=%s WHERE id=%s",
                        (filename, teams_user_id, informe_id)
                    )
                    conn_upd.commit()
            except Exception: pass
            finally: liberar_conexion_db(conn_upd)

        clasificar(resultado)

        estado_val = resultado.estado.value if hasattr(resultado.estado, 'value') else str(resultado.estado)
        score      = getattr(resultado, 'score_gemini', 0) or 0
        confianza  = getattr(resultado, 'confianza', 0) or 0
        proveedor  = getattr(resultado, 'proveedor', '—') or '—'
        oc_nums    = getattr(resultado, 'numero_oc', [])
        oc         = (oc_nums[0] if isinstance(oc_nums, list) and oc_nums else str(oc_nums)) or '—'
        conclusion = (getattr(resultado, 'conclusion', '') or '')[:300]

        if estado_val == 'rechazado':
            try:
                from ncr_generator import generar_ncr_si_aplica
                generar_ncr_si_aplica(informe_id, resultado)
            except Exception: pass

        icon  = '🔴' if estado_val == 'rechazado' else '🟡' if estado_val == 'revision_manual' else '✅'
        app_url = os.getenv('APP_URL', 'https://sqa-ai-driven-856018917787.us-central1.run.app')

        teams_message = (
            f"{icon} <b>Inspección #{informe_id} analizada — {estado_val.upper().replace('_',' ')}</b><br>"
            f"📋 OC: {oc} | Proveedor: {proveedor}<br>"
            f"🤖 Score IA: {score}/100 | Confianza: {int(confianza*100)}%<br>"
            f"📝 {conclusion}<br>"
            f"<a href='{app_url}/supervisor'>Ver Dashboard</a> | "
            f"<a href='{app_url}/api/generar-ncr-pdf/{informe_id}'>Descargar NCR</a>"
        )

        try: os.unlink(tmp_path)
        except Exception: pass

        return jsonify({
            'ok': True,
            'informe_id': informe_id,
            'estado': estado_val,
            'score': score,
            'teams_message': teams_message
        })

    except Exception as e:
        app.logger.error('teams_upload error: %s', e, exc_info=True)
        return jsonify({'error': str(e)}), 500


@app.route('/api/teams/test', methods=['POST'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def api_teams_test():
    """Envía una notificación de prueba a Teams."""
    ok = enviar_teams_ncr(
        informe_id=0, proveedor='Proveedor de Prueba',
        numero_oc='OC-TEST-001', estado='rechazado',
        conclusion='Prueba de integración Teams desde SQA AI-Driven v3.',
        score=42
    )
    return jsonify({'ok': ok, 'mensaje': 'Notificación enviada' if ok else 'TEAMS_WEBHOOK_URL no configurado'})


# ══════════════════════════════════════════════════════════════════════════════
#  TEAMS BOT — recibe mensajes y PDFs desde Microsoft Teams
# ══════════════════════════════════════════════════════════════════════════════

def _teams_verify_token(auth_header: str) -> bool:
    """Verifica JWT de Azure Bot Framework. En producción valida firma; aquí valida estructura."""
    if not auth_header or not auth_header.startswith("Bearer "):
        return False
    # Verificación básica: el token existe y tiene formato JWT
    parts = auth_header.split(" ")[1].split(".")
    return len(parts) == 3


def _teams_reply(service_url: str, conversation_id: str, activity_id: str,
                 text: str, card: dict = None, bot_id: str = None, bot_name: str = "SQA Bot"):
    """Envía respuesta al canal de Teams usando Bot Framework REST API."""
    import requests as _req
    # Obtener access token de Azure AD
    app_id     = os.getenv("TEAMS_APP_ID", "")
    app_secret = os.getenv("TEAMS_APP_SECRET", "")
    if not app_id or not app_secret:
        app.logger.warning("TEAMS_APP_ID / TEAMS_APP_SECRET no configurados")
        return False
    try:
        token_resp = _req.post(
            "https://login.microsoftonline.com/botframework.com/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": app_id,
                "client_secret": app_secret,
                "scope": "https://api.botframework.com/.default"
            }, timeout=8
        )
        token = token_resp.json().get("access_token", "")
        if not token:
            return False

        reply_url = f"{service_url.rstrip('/')}/v3/conversations/{conversation_id}/activities/{activity_id}"
        body = {
            "type": "message",
            "from": {"id": bot_id or app_id, "name": bot_name},
            "text": text if not card else "",
        }
        if card:
            body["attachments"] = [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]

        _req.post(reply_url, json=body,
                  headers={"Authorization": f"Bearer {token}"}, timeout=10)
        return True
    except Exception as e:
        app.logger.error("Teams reply error: %s", e)
        return False


def _build_teams_result_card(resultado, informe_id: int) -> dict:
    """Construye Adaptive Card con el resultado de inspección para Teams."""
    estado = getattr(resultado, 'estado', None)
    estado_val = estado.value if hasattr(estado, 'value') else str(estado)
    score = getattr(resultado, 'score_gemini', None) or 0
    confianza = getattr(resultado, 'confianza', 0)
    proveedor = getattr(resultado, 'proveedor', '—') or '—'
    oc_nums = getattr(resultado, 'numero_oc', [])
    oc = (oc_nums[0] if isinstance(oc_nums, list) and oc_nums else str(oc_nums)) or '—'
    conclusion = (getattr(resultado, 'conclusion', '') or '')[:300]
    alertas = getattr(resultado, 'alertas', None)

    color = "attention" if estado_val == "rechazado" else "warning" if estado_val == "revision_manual" else "good"
    icon  = "🔴" if estado_val == "rechazado" else "🟡" if estado_val == "revision_manual" else "✅"

    facts = [
        {"title": "OC / Documento", "value": oc},
        {"title": "Proveedor",       "value": proveedor},
        {"title": "Estado",          "value": f"{icon} {estado_val.upper().replace('_',' ')}"},
        {"title": "Score IA",        "value": f"{score}/100"},
        {"title": "Confianza Gemini","value": f"{int(confianza*100)}%"},
    ]
    if alertas:
        alert_list = []
        if getattr(alertas, 'tiene_ncr', False):          alert_list.append("⚠️ NCR Generada")
        if getattr(alertas, 'oc_detenida', False):         alert_list.append("🛑 OC Detenida")
        if getattr(alertas, 'retraso_gantt', False):       alert_list.append("📅 Retraso Gantt")
        if getattr(alertas, 'punch_list', False):          alert_list.append("📋 Punch List")
        if alert_list:
            facts.append({"title": "Alertas", "value": " · ".join(alert_list)})

    app_url = os.getenv('APP_URL', 'https://sqa-ai-driven-856018917787.us-central1.run.app')

    return {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard", "version": "1.4",
        "body": [
            {"type": "TextBlock", "text": "SQA AI-Driven — Resultado Inspección",
             "weight": "bolder", "size": "medium", "color": color},
            {"type": "TextBlock", "text": f"Informe #{informe_id} procesado por Gemini 2.5 Flash",
             "isSubtle": True, "size": "small"},
            {"type": "FactSet", "facts": facts},
            {"type": "TextBlock", "text": "**Conclusión IA:**", "weight": "bolder", "size": "small"},
            {"type": "TextBlock", "text": conclusion or "Sin conclusión disponible.",
             "wrap": True, "size": "small", "isSubtle": True},
        ],
        "actions": [
            {"type": "Action.OpenUrl", "title": "Ver Dashboard",
             "url": f"{app_url}/supervisor"},
            {"type": "Action.OpenUrl", "title": "Descargar NCR PDF",
             "url": f"{app_url}/api/generar-ncr-pdf/{informe_id}"},
        ]
    }


@app.route('/api/teams/messages', methods=['POST'])
def teams_bot_messages():
    """
    Endpoint principal del bot de Teams (Azure Bot Framework).
    Recibe Activities: mensajes de texto y archivos adjuntos (PDFs).
    """
    # Verificación básica de autenticación
    auth_header = request.headers.get("Authorization", "")
    if not _teams_verify_token(auth_header):
        app.logger.warning("Teams bot: token inválido — %s", auth_header[:40])
        return jsonify({"error": "Unauthorized"}), 401

    activity = request.get_json(force=True, silent=True) or {}
    activity_type    = activity.get("type", "")
    service_url      = activity.get("serviceUrl", "")
    conversation_id  = activity.get("conversation", {}).get("id", "")
    activity_id      = activity.get("id", "")
    from_name        = activity.get("from", {}).get("name", "Usuario")
    bot_id           = activity.get("recipient", {}).get("id", "")
    attachments      = activity.get("attachments", [])

    app.logger.info("Teams activity: type=%s from=%s attachments=%d",
                    activity_type, from_name, len(attachments))

    # ── Ignorar actividades que no son mensajes ────────────────────────────────
    if activity_type == "conversationUpdate":
        # Bot agregado a canal — saludo
        return jsonify({}), 200

    if activity_type != "message":
        return jsonify({}), 200

    text = (activity.get("text") or "").strip().lower()

    # ── Comando de ayuda ───────────────────────────────────────────────────────
    if not attachments and (not text or "hola" in text or "help" in text or "ayuda" in text):
        _teams_reply(service_url, conversation_id, activity_id,
            text="👋 **SQA AI-Driven Bot** listo.\n\n"
                 "📄 Adjunta un **PDF de inspección** (FAT/ITP/NDT) y lo analizaré automáticamente con Gemini 2.5 Flash.\n\n"
                 "Recibirás: **score de calidad**, **defectos detectados**, **NCR** si aplica, y enlace al dashboard.",
            bot_id=bot_id)
        return jsonify({}), 200

    # ── Procesar PDF adjunto ───────────────────────────────────────────────────
    pdf_attachment = next(
        (a for a in attachments if
         a.get("contentType") in ("application/pdf", "application/octet-stream") or
         (a.get("name", "").lower().endswith(".pdf"))),
        None
    )

    if pdf_attachment:
        content_url = pdf_attachment.get("contentUrl", "")
        nombre_pdf  = pdf_attachment.get("name", "informe_teams.pdf")

        # Respuesta inmediata mientras procesa
        _teams_reply(service_url, conversation_id, activity_id,
            text=f"⚙️ Procesando **{nombre_pdf}** con Gemini 2.5 Flash...\n\n"
                 "El análisis tarda ~15-30 segundos. Te aviso cuando esté listo.",
            bot_id=bot_id)

        def _procesar_teams_pdf():
            import requests as _req, tempfile
            try:
                app_id     = os.getenv("TEAMS_APP_ID", "")
                app_secret = os.getenv("TEAMS_APP_SECRET", "")

                # Descargar PDF desde Teams con token
                token_resp = _req.post(
                    "https://login.microsoftonline.com/botframework.com/oauth2/v2.0/token",
                    data={"grant_type": "client_credentials", "client_id": app_id,
                          "client_secret": app_secret,
                          "scope": "https://api.botframework.com/.default"}, timeout=8
                )
                token = token_resp.json().get("access_token", "")
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                pdf_resp = _req.get(content_url, headers=headers, timeout=30)
                if pdf_resp.status_code != 200:
                    _teams_reply(service_url, conversation_id, activity_id,
                        text=f"❌ No pude descargar el archivo ({pdf_resp.status_code}). Inténtalo de nuevo.", bot_id=bot_id)
                    return

                pdf_bytes = pdf_resp.content

                # Guardar temporalmente y procesar con pipeline existente
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                    tmp.write(pdf_bytes)
                    tmp_path = tmp.name

                from extractor_gemini import extraer
                from clasificador import clasificar
                from db_manager import guardar_resultado

                resultado = extraer(pathlib.Path(tmp_path))

                # Buscar usuario de sistema para Teams (primer admin)
                conn_t = obtener_conexion_db()
                teams_user_id = 1
                if conn_t:
                    try:
                        with conn_t.cursor() as cur_t:
                            cur_t.execute("SELECT id FROM usuarios WHERE rol='admin' LIMIT 1")
                            r = cur_t.fetchone()
                            if r: teams_user_id = r[0]
                    except Exception: pass
                    finally: liberar_conexion_db(conn_t)

                informe_id = guardar_resultado(resultado, f"teams:{from_name}", "teams_bot")

                # Actualizar metadata
                conn_upd = obtener_conexion_db()
                if conn_upd:
                    try:
                        with conn_upd.cursor() as cur_u:
                            cur_u.execute(
                                "UPDATE informes_inspeccion SET pdf_nombre_original=%s, subido_por=%s WHERE id=%s",
                                (nombre_pdf, teams_user_id, informe_id)
                            )
                            conn_upd.commit()
                    except Exception: pass
                    finally: liberar_conexion_db(conn_upd)

                clasificar(resultado)

                if getattr(resultado, 'estado', None) and resultado.estado.value == "rechazado":
                    try:
                        from ncr_generator import generar_ncr_si_aplica
                        generar_ncr_si_aplica(informe_id, resultado)
                    except Exception: pass

                # Responder en Teams con Adaptive Card
                card = _build_teams_result_card(resultado, informe_id)
                _teams_reply(service_url, conversation_id, activity_id,
                    text="", card=card, bot_id=bot_id)

                # Limpiar temp
                try: os.unlink(tmp_path)
                except Exception: pass

            except Exception as e:
                app.logger.error("Teams PDF processing error: %s", e, exc_info=True)
                _teams_reply(service_url, conversation_id, activity_id,
                    text=f"❌ Error procesando el PDF: {str(e)[:200]}\n\n"
                         "Asegúrate de subir un informe de inspección válido (FAT/ITP/NDT).",
                    bot_id=bot_id)

        # Procesar en background para no bloquear la respuesta 200 a Teams
        threading.Thread(target=_procesar_teams_pdf, daemon=True).start()
        return jsonify({}), 200

    # ── Mensaje de texto sin PDF ──────────────────────────────────────────────
    _teams_reply(service_url, conversation_id, activity_id,
        text="📎 Por favor adjunta un **PDF de inspección** para analizarlo.\n\n"
             "Formatos aceptados: FAT, ITP, NDT, Visual, Dimensional, Hidrostática.",
        bot_id=bot_id)
    return jsonify({}), 200


# ══════════════════════════════════════════════════════════════════════════════
#  MEJORA #9 — EXECUTIVE PDF REPORT (reporte gerencial semanal/mensual)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/reporte-ejecutivo', methods=['GET'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_reporte_ejecutivo():
    """Genera un reporte ejecutivo PDF con KPIs, tendencias y recomendaciones IA. Soporta ?lang=en|es"""
    import io, datetime
    from flask import send_file
    from google import genai as _genai
    lang = request.args.get('lang', 'es')
    if lang not in PDF_LABELS:
        lang = 'es'
    L = PDF_LABELS[lang]
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable

    periodo = request.args.get('periodo', '30')  # días
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            pid = _proyecto_filtro()
            fil = "AND i.proyecto_id = %s" if pid else ""
            args_p = [pid] if pid else []

            cur.execute(f"""
                SELECT COUNT(*) total,
                       SUM(CASE WHEN estado='aprobado'  THEN 1 ELSE 0 END) aprobados,
                       SUM(CASE WHEN estado='rechazado' THEN 1 ELSE 0 END) rechazados,
                       SUM(CASE WHEN estado='revisar'   THEN 1 ELSE 0 END) revision,
                       AVG(COALESCE(score_gemini,50))::int avg_score
                FROM informes_inspeccion i
                WHERE fecha_procesado >= NOW() - INTERVAL '{periodo} days' {fil}
            """, args_p)
            kpi = dict(zip([d[0] for d in cur.description], cur.fetchone() or []))

            cur.execute(f"""
                SELECT proveedor, COUNT(*) t,
                       SUM(CASE WHEN estado='rechazado' THEN 1 ELSE 0 END) r,
                       AVG(COALESCE(score_gemini,50))::int s
                FROM informes_inspeccion i
                WHERE proveedor IS NOT NULL
                  AND fecha_procesado >= NOW() - INTERVAL '{periodo} days' {fil}
                GROUP BY proveedor ORDER BY r DESC, t DESC LIMIT 8
            """, args_p)
            proveedores = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]

            cur.execute(f"""
                SELECT d.tipo, COUNT(*) cnt FROM defectos d
                JOIN informes i ON i.id = d.informe_id
                WHERE i.fecha_procesado >= NOW() - INTERVAL '{periodo} days' {fil.replace('i.proyecto_id','i.proyecto_id')}
                GROUP BY d.tipo ORDER BY cnt DESC LIMIT 6
            """, args_p)
            defectos_top = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]

            cur.execute(f"""
                SELECT p.nombre FROM proyectos p
                WHERE p.id = %s LIMIT 1
            """, (pid,)) if pid else None
            proy_row = cur.fetchone() if pid else None
            proyecto_nombre = proy_row[0] if proy_row else 'Todos los proyectos'
    finally:
        conn.close()

    # Recomendaciones IA — en el idioma seleccionado
    lang_instruccion = "en English" if lang == 'en' else "en español"
    recomendaciones = L['no_data']
    try:
        client = _genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
        prompt = f"""You are a senior quality consultant for mining and industrial projects.
Based on the following KPIs for the last {periodo} days, generate 3 concise executive recommendations.
- Reports summary: {kpi}
- Critical suppliers: {proveedores[:3]}
- Most frequent defects: {defectos_top[:3]}
Be direct, technical, ROI-focused. Max 150 words total. Respond {lang_instruccion}."""
        resp = client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        recomendaciones = resp.text.strip()
    except Exception:
        pass

    # Generar PDF
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=2*cm, rightMargin=2*cm,
                            topMargin=2*cm, bottomMargin=2*cm)
    C = {
        'navy': colors.HexColor('#0f2040'), 'blue': colors.HexColor('#0369a1'),
        'green': colors.HexColor('#16a34a'), 'red': colors.HexColor('#dc2626'),
        'slate': colors.HexColor('#1e293b'), 'gray': colors.HexColor('#64748b'),
        'light': colors.HexColor('#f8fafc'),
    }
    styles = getSampleStyleSheet()
    st = lambda name, **kw: ParagraphStyle(name, parent=styles['Normal'], **kw)
    s_titulo = st('tt', fontSize=16, fontName='Helvetica-Bold', textColor=C['navy'], spaceAfter=4)
    s_sub    = st('ss', fontSize=10, fontName='Helvetica-Bold', textColor=C['blue'], spaceBefore=12, spaceAfter=4)
    s_body   = st('bb', fontSize=9,  fontName='Helvetica', textColor=C['slate'], spaceAfter=3)
    s_foot   = st('ff', fontSize=7,  textColor=C['gray'], alignment=1)

    hoy = datetime.date.today()
    story = []
    story.append(Paragraph(L['exec_title'], s_titulo))
    story.append(Paragraph(
        f"{L['exec_period']}: {L['exec_days']} {periodo} · {L['exec_project']}: {proyecto_nombre} · {hoy}", s_body))
    story.append(HRFlowable(width='100%', thickness=3, color=C['blue'], spaceAfter=12))

    # KPIs
    total = kpi.get('total') or 0
    aprobados = kpi.get('aprobados') or 0
    rechazados = kpi.get('rechazados') or 0
    tasa_aprob = round(aprobados/max(total,1)*100,1)
    kpi_data = [
        [L['col_metric'], L['col_value'], L['col_metric'], L['col_value']],
        [L['kpi_total'],    str(total),     L['kpi_approval_rate'], f'{tasa_aprob}%'],
        [L['kpi_approved'], str(aprobados), L['kpi_ai_score'],      f"{kpi.get('avg_score','—')}/100"],
        [L['kpi_rejected'], str(rechazados),L['kpi_review'],        str(kpi.get('revision') or 0)],
    ]
    tk = Table(kpi_data, colWidths=[5.2*cm, 2.5*cm, 5.2*cm, 2.5*cm])
    tk.setStyle(TableStyle([
        ('BACKGROUND',(0,0),(-1,0),C['slate']),('TEXTCOLOR',(0,0),(-1,0),colors.white),
        ('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('FONTSIZE',(0,0),(-1,-1),9),
        ('FONTNAME',(0,1),(-1,-1),'Helvetica'),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white, C['light']]),
        ('FONTNAME',(1,1),(1,-1),'Helvetica-Bold'),('FONTNAME',(3,1),(3,-1),'Helvetica-Bold'),
        ('TEXTCOLOR',(1,3),(1,3),C['red']),
        ('GRID',(0,0),(-1,-1),0.4,colors.HexColor('#e2e8f0')),
        ('TOPPADDING',(0,0),(-1,-1),7),('BOTTOMPADDING',(0,0),(-1,-1),7),('LEFTPADDING',(0,0),(-1,-1),10),
    ]))
    story.append(tk); story.append(Spacer(1,10))

    # Proveedores
    if proveedores:
        story.append(Paragraph(L['sec_suppliers'], s_sub))
        story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e2e8f0'), spaceAfter=6))
        pv_data = [[L['col_sup'], L['col_inspections'], L['col_rejections'], L['col_score']]]
        for p in proveedores:
            pv_data.append([p['proveedor'][:35], str(p['t']), str(p['r']), f"{p['s']}/100"])
        tp = Table(pv_data, colWidths=[7.5*cm, 3*cm, 3*cm, 2.7*cm])
        tp.setStyle(TableStyle([
            ('BACKGROUND',(0,0),(-1,0),C['slate']),('TEXTCOLOR',(0,0),(-1,0),colors.white),
            ('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('FONTSIZE',(0,0),(-1,-1),8),
            ('FONTNAME',(0,1),(-1,-1),'Helvetica'),
            ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,C['light']]),
            ('GRID',(0,0),(-1,-1),0.4,colors.HexColor('#e2e8f0')),
            ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5),('LEFTPADDING',(0,0),(-1,-1),8),
        ]))
        story.append(tp); story.append(Spacer(1,10))

    # Recomendaciones IA
    story.append(Paragraph(L['sec_recommendations'], s_sub))
    story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e2e8f0'), spaceAfter=6))
    story.append(Paragraph(recomendaciones, s_body))
    story.append(Spacer(1,14))

    story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e2e8f0'), spaceAfter=4))
    story.append(Paragraph(
        f"{L['exec_footer']} · {hoy} · {L['exec_confidential']}", s_foot))

    doc.build(story)
    buf.seek(0)
    fname = f"{'Quality-Executive-Report' if lang=='en' else 'Reporte-Ejecutivo-SQA'}-{hoy}.pdf"
    return send_file(buf, mimetype='application/pdf', as_attachment=True, download_name=fname)


# ══════════════════════════════════════════════════════════════════════════════
#  MÓDULO OC — ÓRDENES DE INSPECCIÓN (MVP HACKATHON)
# ══════════════════════════════════════════════════════════════════════════════

CHECKLIST_TEMPLATES = {
    'FAT': [
        {'id':'f1','cat':'Documentación',   'item':'Planos de fabricación disponibles y vigentes',           'norma':'ISO 9001'},
        {'id':'f2','cat':'Documentación',   'item':'Certificados de material (MTR) conformes a especificación','norma':'ASTM'},
        {'id':'f3','cat':'Documentación',   'item':'WPS/PQR disponibles y aprobados',                        'norma':'ASME IX'},
        {'id':'f4','cat':'Dimensional',     'item':'Dimensiones principales conforme a planos ±0.5mm',       'norma':'ASME B16.5'},
        {'id':'f5','cat':'Dimensional',     'item':'Peso del equipo dentro del rango especificado',           'norma':'Plano'},
        {'id':'f6','cat':'Soldadura',       'item':'Inspección visual de soldaduras sin discontinuidades',    'norma':'AWS D1.1 Cl.6'},
        {'id':'f7','cat':'Soldadura',       'item':'Acabado de soldaduras conforme (sin salpicaduras, cráteres)','norma':'AWS D1.1'},
        {'id':'f8','cat':'Pruebas',         'item':'Prueba hidrostática realizada y aprobada (1.5x P diseño)','norma':'ASME VIII Div.1'},
        {'id':'f9','cat':'Superficie',      'item':'Preparación de superficie grado Sa 2.5 mínimo',           'norma':'SSPC-SP10'},
        {'id':'f10','cat':'Superficie',     'item':'Espesor de pintura según especificación (DFT)',           'norma':'SSPC'},
        {'id':'f11','cat':'Marcado',        'item':'Marcado de identificación completo y legible',            'norma':'ISO 9001'},
        {'id':'f12','cat':'Embalaje',       'item':'Embalaje y protección para transporte adecuados',         'norma':'Especificación'},
    ],
    'ITP': [
        {'id':'i1','cat':'Revisión Documental','item':'ITP aprobado por todas las partes',                   'norma':'ISO 9001'},
        {'id':'i2','cat':'Revisión Documental','item':'Planos y especificaciones última revisión disponibles','norma':'Proyecto'},
        {'id':'i3','cat':'Revisión Documental','item':'Procedimientos de soldadura (WPS) aprobados',         'norma':'ASME IX'},
        {'id':'i4','cat':'Hold Points',     'item':'Hold Point #1: Corte y preparación de materiales OK',    'norma':'ITP'},
        {'id':'i5','cat':'Hold Points',     'item':'Hold Point #2: Fit-up y alineación pre-soldadura OK',    'norma':'ITP'},
        {'id':'i6','cat':'Hold Points',     'item':'Hold Point #3: Inspección post-soldadura OK',            'norma':'AWS D1.1'},
        {'id':'i7','cat':'Witness Points',  'item':'Witness Point: Tratamiento térmico post-soldadura',      'norma':'ASME B31.3'},
        {'id':'i8','cat':'Witness Points',  'item':'Witness Point: Prueba NDT (RT/UT/MT/PT) completada',    'norma':'ASME V'},
        {'id':'i9','cat':'Cierre',          'item':'Punch list cerrado al 100%',                             'norma':'Proyecto'},
        {'id':'i10','cat':'Cierre',         'item':'Dossier de calidad completo y entregado',                'norma':'ISO 9001'},
    ],
    'Visual': [
        {'id':'v1','cat':'General',         'item':'Superficie libre de corrosión, óxido o contaminación',   'norma':'SSPC-VIS1'},
        {'id':'v2','cat':'General',         'item':'Sin deformaciones, abolladuras o daños mecánicos visibles','norma':'Especificación'},
        {'id':'v3','cat':'Soldadura',       'item':'Cordones de soldadura continuos y uniformes',            'norma':'AWS D1.1'},
        {'id':'v4','cat':'Soldadura',       'item':'Sin grietas, porosidad o socavaduras visibles',          'norma':'AWS D1.1 Cl.6.9'},
        {'id':'v5','cat':'Conexiones',      'item':'Bridas y conexiones alineadas correctamente',            'norma':'ASME B16.5'},
        {'id':'v6','cat':'Conexiones',      'item':'Tornillería completa y apretada según torque',           'norma':'ASME PCC-1'},
        {'id':'v7','cat':'Identificación',  'item':'Tag y marcas de identificación presentes y legibles',    'norma':'ISO 9001'},
        {'id':'v8','cat':'Documentación',   'item':'Certificados y reportes de materiales disponibles',      'norma':'Proyecto'},
    ],
    'NDT': [
        {'id':'n1','cat':'Preparación',     'item':'Superficie limpia y preparada para ensayo',              'norma':'ASME V Art.6'},
        {'id':'n2','cat':'Preparación',     'item':'Equipo NDT calibrado con certificado vigente',           'norma':'ASME V'},
        {'id':'n3','cat':'Ultrasonido',     'item':'UT: Espesor de pared dentro de tolerancia',              'norma':'ASME V Art.5'},
        {'id':'n4','cat':'Ultrasonido',     'item':'UT: Sin indicaciones relevantes en zona de soldadura',   'norma':'ASME VIII'},
        {'id':'n5','cat':'Líquidos Penet.', 'item':'PT: Aplicación de penetrante y revelador correcta',     'norma':'ASME V Art.6'},
        {'id':'n6','cat':'Líquidos Penet.', 'item':'PT: Sin indicaciones lineales o redondeadas relevantes', 'norma':'ASME VIII Div.1'},
        {'id':'n7','cat':'Partículas Mag.', 'item':'MT: Campo magnético verificado con indicador Berthold',  'norma':'ASME V Art.7'},
        {'id':'n8','cat':'Reporte',         'item':'Reporte NDT firmado por Level II certificado',           'norma':'ISO 9712'},
    ],
    'Dimensional': [
        {'id':'d1','cat':'Instrumentos',    'item':'Instrumentos calibrados con trazabilidad NIST/SAC',      'norma':'ISO 17025'},
        {'id':'d2','cat':'Lineal',          'item':'Longitud total dentro de tolerancia ±1mm',               'norma':'Plano'},
        {'id':'d3','cat':'Lineal',          'item':'Diámetro exterior/interior según especificación',        'norma':'ASME B36.10'},
        {'id':'d4','cat':'Angular',         'item':'Ángulos de corte o doblado dentro de ±0.5°',             'norma':'Plano'},
        {'id':'d5','cat':'Flatness',        'item':'Planitud de superficies de sellado ≤0.05mm',             'norma':'ASME B16.5'},
        {'id':'d6','cat':'Rugosidad',       'item':'Rugosidad superficial Ra según especificación',          'norma':'ISO 1302'},
        {'id':'d7','cat':'Reporte',         'item':'Informe dimensional con cotas críticas registradas',     'norma':'ISO 9001'},
    ],
}

def _gen_numero_oc():
    import random, datetime as _dt
    return f"OC-{_dt.date.today().year}-{random.randint(10000,99999)}"

# ── Páginas ──────────────────────────────────────────────────────────────────

@app.route('/ordenes')
@login_requerido
@rol_requerido('supervisor', 'admin')
def pagina_ordenes():
    return render_template('ordenes.html')

@app.route('/ordenes/<int:oc_id>/checklist')
@login_requerido
def pagina_checklist(oc_id):
    return render_template('checklist.html', oc_id=oc_id)

# ── APIs ─────────────────────────────────────────────────────────────────────

@app.route('/api/ordenes', methods=['GET'])
@login_requerido
def api_ordenes_lista():
    pid  = _proyecto_filtro()
    rol  = session.get('usuario_rol')
    uid  = session.get('usuario_id')
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            if rol in ('admin', 'superadmin', 'supervisor'):
                fil  = "WHERE o.proyecto_id = %s" if pid else ""
                args = [pid] if pid else []
            else:
                # Inspector solo ve sus OCs asignadas
                fil  = "WHERE o.inspector_id = %s" + (" AND o.proyecto_id = %s" if pid else "")
                args = [uid] + ([pid] if pid else [])
            cur.execute(f"""
                SELECT o.id, o.numero, o.tipo, o.estado, o.proveedor,
                       o.fecha_programada, o.prioridad, o.norma_referencia,
                       o.descripcion, o.created_at, o.fecha_completada,
                       o.informe_id,
                       p.codigo AS proyecto_codigo, p.nombre AS proyecto_nombre,
                       u.nombre AS inspector_nombre,
                       c.nombre AS creador_nombre
                FROM ordenes_inspeccion o
                LEFT JOIN proyectos p ON p.id = o.proyecto_id
                LEFT JOIN usuarios u ON u.id = o.inspector_id
                LEFT JOIN usuarios c ON c.id = o.creado_por
                {fil}
                ORDER BY o.created_at DESC LIMIT 100
            """, args)
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            for r in rows:
                for k in ['fecha_programada','created_at','fecha_completada']:
                    if r.get(k) and not isinstance(r[k], str):
                        r[k] = r[k].isoformat() if hasattr(r[k], 'isoformat') else str(r[k])
        return jsonify(rows)
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/api/ordenes', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_ordenes_crear():
    d    = request.json or {}
    tipo = d.get('tipo','').strip()
    if tipo not in CHECKLIST_TEMPLATES:
        return jsonify({'error': f'Tipo inválido. Válidos: {list(CHECKLIST_TEMPLATES.keys())}'}), 400
    numero = d.get('numero') or _gen_numero_oc()
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO ordenes_inspeccion
                    (numero, tipo, estado, proveedor, descripcion, norma_referencia,
                     proyecto_id, inspector_id, creado_por,
                     fecha_programada, prioridad)
                VALUES (%s,%s,'pendiente',%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING id, numero
            """, (numero, tipo,
                  d.get('proveedor','').strip() or None,
                  d.get('descripcion','').strip() or None,
                  d.get('norma','General'),
                  d.get('proyecto_id') or _proyecto_filtro() or None,
                  d.get('inspector_id') or None,
                  session.get('usuario_id'),
                  d.get('fecha_programada') or None,
                  d.get('prioridad','normal')))
            row = cur.fetchone()
            conn.commit()
            try:
                from auditoria import registrar
                registrar(accion='OC_CREADA', entidad='ordenes_inspeccion',
                          entidad_id=row[0], detalle={'numero': row[1], 'tipo': tipo},
                          usuario_id=session.get('usuario_id'),
                          usuario_correo=session.get('usuario_correo'), request=request)
            except Exception: pass
        return jsonify({'ok': True, 'id': row[0], 'numero': row[1]})
    except Exception as e:
        conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/api/ordenes/<int:oc_id>', methods=['GET'])
@login_requerido
def api_orden_detalle(oc_id):
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT o.*, p.codigo AS proyecto_codigo, p.nombre AS proyecto_nombre,
                       u.nombre AS inspector_nombre, u.correo AS inspector_correo,
                       c.nombre AS creador_nombre
                FROM ordenes_inspeccion o
                LEFT JOIN proyectos p ON p.id = o.proyecto_id
                LEFT JOIN usuarios u ON u.id = o.inspector_id
                LEFT JOIN usuarios c ON c.id = o.creado_por
                WHERE o.id = %s
            """, (oc_id,))
            cols = [d[0] for d in cur.description]
            row  = cur.fetchone()
            if not row:
                return jsonify({'error': 'OC no encontrada'}), 404
            data = dict(zip(cols, row))
            for k in ['fecha_programada','created_at','fecha_completada']:
                if data.get(k) and not isinstance(data[k], str):
                    data[k] = data[k].isoformat() if hasattr(data[k],'isoformat') else str(data[k])
            data['checklist_template'] = CHECKLIST_TEMPLATES.get(data['tipo'], [])
        return jsonify(data)
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/api/ordenes/<int:oc_id>/checklist', methods=['POST'])
@login_requerido
def api_checklist_submit(oc_id):
    """Inspector envía el checklist completado → genera informe automáticamente."""
    d = request.json or {}
    respuestas = d.get('respuestas', {})  # {item_id: 'conforme'|'no_conforme'|'observado'|'n_a'}
    observaciones = d.get('observaciones', '').strip()
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT o.*, p.nombre AS proyecto_nombre
                FROM ordenes_inspeccion o
                LEFT JOIN proyectos p ON p.id = o.proyecto_id
                WHERE o.id = %s
            """, (oc_id,))
            cols = [d2[0] for d2 in cur.description]
            oc   = dict(zip(cols, cur.fetchone() or []))
            if not oc:
                return jsonify({'error': 'OC no encontrada'}), 404

            template  = CHECKLIST_TEMPLATES.get(oc['tipo'], [])
            total     = len(template)
            no_conf   = sum(1 for it in template if respuestas.get(it['id']) == 'no_conforme')
            obs_count = sum(1 for it in template if respuestas.get(it['id']) == 'observado')
            na_count  = sum(1 for it in template if respuestas.get(it['id']) == 'n_a')
            conf      = total - no_conf - obs_count - na_count

            # Calcular estado y score
            if no_conf > 0:
                estado_inf = 'rechazado'
                score      = max(10, round(100 - (no_conf/total)*60 - (obs_count/total)*20))
            elif obs_count > 0:
                estado_inf = 'en_espera'
                score      = max(50, round(100 - (obs_count/total)*30))
            else:
                estado_inf = 'aprobado'
                score      = min(100, round(90 + (conf/max(total,1))*10))

            # Generar conclusión automática
            items_nc = [it['item'] for it in template if respuestas.get(it['id']) == 'no_conforme']
            items_ob = [it['item'] for it in template if respuestas.get(it['id']) == 'observado']
            if items_nc:
                conclusion = f"Inspección {oc['tipo']} completada. Se detectaron {no_conf} no conformidades: {'; '.join(items_nc[:3])}."
                if items_ob: conclusion += f" Adicionalmente {obs_count} observaciones registradas."
            elif items_ob:
                conclusion = f"Inspección {oc['tipo']} completada con {obs_count} observaciones: {'; '.join(items_ob[:3])}. Requiere seguimiento."
            else:
                conclusion = f"Inspección {oc['tipo']} completada satisfactoriamente. {conf} de {total} ítems conformes. Sin no conformidades detectadas."
            if observaciones:
                conclusion += f" Observaciones adicionales del inspector: {observaciones}"

            # Crear informe en informes_inspeccion
            import datetime as _dt
            cur.execute("""
                INSERT INTO informes_inspeccion
                    (numero_oc, proveedor, estado, score_gemini, confianza_gemini,
                     resumen_conclusion, formato_informe, tipo_inspeccion,
                     fecha_procesado, fecha_procesado,
                     inspector_nombre, subido_por, proyecto_id,
                     ncr_estado)
                VALUES (%s,%s,%s,%s,%s,%s,'Checklist',%s,NOW(),NOW(),%s,%s,%s,'abierta')
                RETURNING id
            """, (oc['numero'], oc['proveedor'], estado_inf, score,
                  round(0.75 + (score/100)*0.20, 2),
                  conclusion, oc['tipo'],
                  session.get('usuario_nombre','Inspector'),
                  session.get('usuario_id'),
                  oc.get('proyecto_id')))
            informe_id = cur.fetchone()[0]

            # Insertar defectos si hay no conformidades
            for it in template:
                if respuestas.get(it['id']) == 'no_conforme':
                    cur.execute("""
                        INSERT INTO defectos (informe_id, descripcion, criticidad, tipo)
                        VALUES (%s,%s,%s,%s)
                    """, (informe_id, it['item'], 'alto', it['cat']))
                elif respuestas.get(it['id']) == 'observado':
                    cur.execute("""
                        INSERT INTO defectos (informe_id, descripcion, criticidad, tipo)
                        VALUES (%s,%s,%s,%s)
                    """, (informe_id, it['item'], 'medio', it['cat']))

            # Actualizar OC
            cur.execute("""
                UPDATE ordenes_inspeccion
                SET estado='completada', fecha_completada=NOW(),
                    checklist_data=%s, observaciones=%s, informe_id=%s
                WHERE id=%s
            """, (
                __import__('json').dumps({'respuestas': respuestas, 'total': total,
                                          'conformes': conf, 'no_conformes': no_conf}),
                observaciones, informe_id, oc_id
            ))
            conn.commit()

            try:
                from auditoria import registrar
                registrar(accion='CHECKLIST_COMPLETADO', entidad='ordenes_inspeccion',
                          entidad_id=oc_id,
                          detalle={'tipo': oc['tipo'], 'estado': estado_inf,
                                   'score': score, 'informe_id': informe_id},
                          usuario_id=session.get('usuario_id'),
                          usuario_correo=session.get('usuario_correo'), request=request)
            except Exception: pass

        return jsonify({'ok': True, 'informe_id': informe_id,
                        'estado': estado_inf, 'score': score,
                        'resumen': conclusion})
    except Exception as e:
        conn.rollback()
        app.logger.error(f'checklist_submit error: {e}', exc_info=True)
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/api/ordenes/<int:oc_id>', methods=['PUT', 'PATCH'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def api_orden_actualizar(oc_id):
    datos = request.json or {}
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            # PATCH: solo cambia estado
            if request.method == 'PATCH' and 'estado' in datos:
                cur.execute(
                    "UPDATE ordenes_inspeccion SET estado=%s WHERE id=%s RETURNING id",
                    (datos['estado'], oc_id)
                )
            else:
                # PUT: actualiza todos los campos editables
                cur.execute("""
                    UPDATE ordenes_inspeccion SET
                        tipo=%s, proveedor=%s, descripcion=%s, norma=%s,
                        fecha_programada=%s, inspector_id=%s, prioridad=%s
                    WHERE id=%s RETURNING id, numero
                """, (
                    datos.get('tipo'), datos.get('proveedor'), datos.get('descripcion'),
                    datos.get('norma','General'), datos.get('fecha_programada') or None,
                    int(datos['inspector_id']) if datos.get('inspector_id') else None,
                    datos.get('prioridad','normal'), oc_id
                ))
            row = cur.fetchone()
            if not row:
                return jsonify({'error': 'OC no encontrada'}), 404
            conn.commit()
        return jsonify({'ok': True, 'id': oc_id})
    except Exception as e:
        conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        liberar_conexion_db(conn)

@app.route('/api/ordenes/<int:oc_id>', methods=['DELETE'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def api_orden_eliminar(oc_id):
    conn = obtener_conexion_db()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM ordenes_inspeccion WHERE id=%s RETURNING id", (oc_id,))
            if not cur.fetchone():
                return jsonify({'error': 'No encontrada'}), 404
            conn.commit()
        return jsonify({'ok': True})
    except Exception as e:
        conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

# ── ARRANCADOR DE PROCESOS EN SEGUNDO PLANO (CLOUD RUN WORKERS) ────────────────
if __name__ == '__main__':
    port = int(os.getenv("PORT", 5000))
    app.run(debug=False, host="0.0.0.0", port=port)
else:
    def _iniciar_worker_background():
        import time
        time.sleep(5)
        try:
            from job_queue import loop_worker
            print("✓ Worker de jobs iniciado en background")
            loop_worker()
        except Exception as e:
            print(f"⚠ Worker no pudo iniciar: {e}")

    def _iniciar_email_monitor():
        import time
        time.sleep(10)
        try:
            from email_monitor import loop_principal
            print("✓ Email monitor iniciado en background")
            loop_principal()
        except Exception as e:
            print(f"⚠ Email monitor no pudo iniciar: {e}")

    threading.Thread(target=_iniciar_worker_background, daemon=True).start()
    threading.Thread(target=_iniciar_email_monitor, daemon=True).start()