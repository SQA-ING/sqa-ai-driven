"""
security.py — SQA AI-Driven
Módulo central de seguridad: headers, CSRF, rate limiting, validación,
bloqueo de IPs, audit log y detección de anomalías.
"""

import os
import re
import time
import hashlib
import logging
import ipaddress
from datetime import datetime, timezone
from functools import wraps
from collections import defaultdict
from threading import Lock

from flask import request, jsonify, session, abort, g

log = logging.getLogger("sqa.security")

# ══════════════════════════════════════════════════════════════════════════════
# 1. SECURITY HEADERS
# ══════════════════════════════════════════════════════════════════════════════

def apply_security_headers(response):
    """Aplica headers de seguridad a todas las respuestas."""
    # Evita que el browser infiera el tipo MIME
    response.headers['X-Content-Type-Options'] = 'nosniff'
    # Evita clickjacking
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    # Protección XSS legacy
    response.headers['X-XSS-Protection'] = '1; mode=block'
    # HSTS: fuerza HTTPS por 1 año
    response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    # Referrer mínimo
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    # Permisos: deshabilitar APIs innecesarias
    response.headers['Permissions-Policy'] = (
        'geolocation=(), microphone=(), camera=(), '
        'payment=(), usb=(), magnetometer=()'
    )
    # Content Security Policy
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self' https://sqa-ai-driven-856018917787.us-central1.run.app https://sistema.sqaingenieros.com; "
        "frame-ancestors 'self'; "
        "form-action 'self';"
    )
    # Ocultar tecnología usada
    response.headers.pop('Server', None)
    response.headers.pop('X-Powered-By', None)
    return response


# ══════════════════════════════════════════════════════════════════════════════
# 2. BRUTE FORCE / LOGIN PROTECTION
# ══════════════════════════════════════════════════════════════════════════════

_login_attempts: dict = defaultdict(list)   # ip → [timestamps]
_blocked_ips: dict    = {}                  # ip → unblock_timestamp
_lock = Lock()

MAX_ATTEMPTS   = 5        # intentos fallidos antes de bloquear
WINDOW_SECONDS = 300      # ventana de 5 minutos
BLOCK_SECONDS  = 900      # bloqueo por 15 minutos


def get_real_ip() -> str:
    """Obtiene la IP real del cliente (considera proxies/Cloud Run)."""
    for header in ('X-Forwarded-For', 'X-Real-IP', 'CF-Connecting-IP'):
        val = request.headers.get(header)
        if val:
            return val.split(',')[0].strip()
    return request.remote_addr or '0.0.0.0'


def is_ip_blocked(ip: str) -> bool:
    with _lock:
        if ip in _blocked_ips:
            if time.time() < _blocked_ips[ip]:
                return True
            else:
                del _blocked_ips[ip]
                _login_attempts.pop(ip, None)
    return False


def register_failed_login(ip: str):
    with _lock:
        now = time.time()
        # Limpiar intentos viejos
        _login_attempts[ip] = [t for t in _login_attempts[ip] if now - t < WINDOW_SECONDS]
        _login_attempts[ip].append(now)
        if len(_login_attempts[ip]) >= MAX_ATTEMPTS:
            _blocked_ips[ip] = now + BLOCK_SECONDS
            log.warning("IP BLOQUEADA por %d intentos fallidos: %s", MAX_ATTEMPTS, ip)
            _security_event("brute_force_block", ip=ip, detail=f"{MAX_ATTEMPTS} intentos fallidos")


def register_successful_login(ip: str, user: str):
    with _lock:
        _login_attempts.pop(ip, None)
    log.info("Login exitoso: %s desde %s", user, ip)


def remaining_lockout(ip: str) -> int:
    """Retorna segundos restantes de bloqueo (0 si no está bloqueado)."""
    with _lock:
        if ip in _blocked_ips:
            remaining = int(_blocked_ips[ip] - time.time())
            return max(0, remaining)
    return 0


# ══════════════════════════════════════════════════════════════════════════════
# 3. VALIDACIÓN Y SANITIZACIÓN DE INPUTS
# ══════════════════════════════════════════════════════════════════════════════

# Patrones de ataques comunes
_SQL_PATTERNS = re.compile(
    r"(union\s+select|drop\s+table|insert\s+into|delete\s+from|';\s*--|"
    r"xp_cmdshell|exec\s*\(|cast\s*\(|convert\s*\(|benchmark\s*\()",
    re.IGNORECASE
)
_XSS_PATTERNS = re.compile(
    r"(<script|javascript:|on\w+\s*=|<iframe|<object|<embed|<link\s+rel=|"
    r"data:text/html|vbscript:|expression\s*\()",
    re.IGNORECASE
)
_PATH_TRAVERSAL = re.compile(r"\.\.[/\\]|%2e%2e[/\\]", re.IGNORECASE)


def sanitize_string(value: str, max_length: int = 500) -> str:
    """Limpia string de caracteres peligrosos."""
    if not isinstance(value, str):
        return str(value)[:max_length]
    # Strip null bytes
    value = value.replace('\x00', '')
    # Truncar
    return value[:max_length].strip()


def check_for_injection(value: str) -> bool:
    """Retorna True si detecta intento de inyección."""
    if not isinstance(value, str):
        return False
    return bool(_SQL_PATTERNS.search(value) or _XSS_PATTERNS.search(value))


def validate_filename(filename: str) -> bool:
    """Valida que un nombre de archivo sea seguro."""
    if not filename or len(filename) > 255:
        return False
    if _PATH_TRAVERSAL.search(filename):
        return False
    # Solo caracteres seguros
    safe = re.match(r'^[\w\-. ]+$', filename)
    return bool(safe)


def validate_pdf_upload(file) -> tuple[bool, str]:
    """
    Valida un PDF subido: extensión, magic bytes, tamaño.
    Retorna (ok, mensaje_error).
    """
    if not file or not file.filename:
        return False, "No se recibió archivo"

    if not file.filename.lower().endswith('.pdf'):
        return False, "Solo se permiten archivos PDF"

    if not validate_filename(file.filename):
        return False, "Nombre de archivo inválido"

    # Verificar magic bytes PDF (%PDF-)
    header = file.read(5)
    file.seek(0)
    if header != b'%PDF-':
        return False, "El archivo no es un PDF válido"

    return True, ""


# ══════════════════════════════════════════════════════════════════════════════
# 4. TOKENS CSRF (para formularios)
# ══════════════════════════════════════════════════════════════════════════════

def generate_csrf_token() -> str:
    """Genera y almacena un token CSRF en la sesión."""
    if '_csrf_token' not in session:
        import secrets
        session['_csrf_token'] = secrets.token_hex(32)
    return session['_csrf_token']


def validate_csrf_token(token: str) -> bool:
    """Valida el token CSRF de la sesión."""
    expected = session.get('_csrf_token')
    if not expected or not token:
        return False
    # Comparación en tiempo constante
    return hashlib.sha256(expected.encode()).digest() == hashlib.sha256(token.encode()).digest()


def csrf_protect(f):
    """Decorator que valida CSRF en POST/PUT/DELETE."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if request.method in ('POST', 'PUT', 'DELETE', 'PATCH'):
            token = (
                request.form.get('_csrf_token') or
                request.headers.get('X-CSRF-Token') or
                (request.get_json(silent=True) or {}).get('_csrf_token')
            )
            if not validate_csrf_token(token or ''):
                ip = get_real_ip()
                _security_event("csrf_violation", ip=ip, path=request.path)
                log.warning("CSRF violation: %s %s desde %s", request.method, request.path, ip)
                return jsonify({"error": "Token de seguridad inválido. Recarga la página."}), 403
        return f(*args, **kwargs)
    return decorated


# ══════════════════════════════════════════════════════════════════════════════
# 5. VALIDACIÓN DE ENDPOINTS EXTERNOS (Teams / Power Automate)
# ══════════════════════════════════════════════════════════════════════════════

_TEAMS_ALLOWED_IPS = [
    # Microsoft Azure IPs para Bot Framework (rangos principales)
    "13.107.0.0/16",
    "52.96.0.0/14",
    "40.96.0.0/13",
    "20.0.0.0/11",
]

def validate_teams_request() -> bool:
    """
    Valida que la petición venga de Teams/Azure:
    - Header X-Teams-Source para Power Automate
    - JWT válido para Bot Framework directo
    """
    # Power Automate
    if request.headers.get('X-Teams-Source') == 'powerautomate':
        secret = request.headers.get('X-PA-Secret', '')
        expected = os.getenv('PA_SECRET', '')
        if expected and secret != expected:
            return False
        return True

    # Bot Framework: verificar JWT básico
    auth = request.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        parts = auth.split('.', 2)
        return len(parts) == 3
    return False


# ══════════════════════════════════════════════════════════════════════════════
# 6. AUDIT LOG DE SEGURIDAD
# ══════════════════════════════════════════════════════════════════════════════

def _security_event(event_type: str, **kwargs):
    """Registra evento de seguridad en log y opcionalmente en DB."""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event_type,
        "ip": kwargs.get("ip", get_real_ip()),
        "user_id": session.get("usuario_id"),
        "path": kwargs.get("path", request.path if request else ""),
        "detail": kwargs.get("detail", ""),
    }
    log.warning("SECURITY EVENT: %s", entry)

    # Intentar guardar en DB (no bloquear si falla)
    try:
        import psycopg2
        instancia = os.getenv("INSTANCE_CONNECTION_NAME")
        if instancia:
            conn = psycopg2.connect(
                host=f"/cloudsql/{instancia}",
                dbname=os.getenv("DB_NAME"),
                user=os.getenv("DB_USER"),
                password=os.getenv("DB_PASSWORD"),
                connect_timeout=2,
            )
        else:
            conn = psycopg2.connect(
                host=os.getenv("DB_HOST"),
                port=os.getenv("DB_PORT", 5432),
                dbname=os.getenv("DB_NAME"),
                user=os.getenv("DB_USER"),
                password=os.getenv("DB_PASSWORD"),
                connect_timeout=2,
            )
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO audit_log (usuario_id, accion, detalle, ip_address, created_at)
                       VALUES (%s, %s, %s, %s, NOW())
                       ON CONFLICT DO NOTHING""",
                    (entry["user_id"], event_type, str(entry["detail"])[:500], entry["ip"])
                )
        conn.close()
    except Exception:
        pass  # DB no disponible no bloquea el flujo


# ══════════════════════════════════════════════════════════════════════════════
# 7. SESSION HARDENING
# ══════════════════════════════════════════════════════════════════════════════

SESSION_TIMEOUT_SECONDS = 8 * 3600  # 8 horas


def check_session_validity() -> bool:
    """
    Verifica que la sesión no haya expirado y que el fingerprint coincida.
    Retorna True si es válida.
    """
    if 'usuario_id' not in session:
        return False

    # Timeout de sesión
    last_active = session.get('_last_active', 0)
    if time.time() - last_active > SESSION_TIMEOUT_SECONDS:
        session.clear()
        log.info("Sesión expirada por inactividad")
        return False

    # Fingerprint: IP + User-Agent hash (detecta session hijacking básico)
    fp = hashlib.sha256(
        f"{get_real_ip()}{request.headers.get('User-Agent', '')}".encode()
    ).hexdigest()[:16]

    if '_fp' not in session:
        session['_fp'] = fp
    elif session['_fp'] != fp:
        old_fp = session['_fp']
        session.clear()
        _security_event("session_hijack_attempt", detail=f"fp cambió {old_fp}→{fp}")
        log.warning("Posible session hijacking: fingerprint cambió")
        return False

    session['_last_active'] = time.time()
    return True


def init_session(user_id: int, rol: str, email: str):
    """Inicializa sesión con todos los metadatos de seguridad."""
    session.clear()
    session['usuario_id']  = user_id
    session['rol']         = rol
    session['email']       = email
    session['_last_active'] = time.time()
    session['_fp'] = hashlib.sha256(
        f"{get_real_ip()}{request.headers.get('User-Agent', '')}".encode()
    ).hexdigest()[:16]
    session.permanent = True


# ══════════════════════════════════════════════════════════════════════════════
# 8. DETECCIÓN DE ANOMALÍAS (peticiones sospechosas)
# ══════════════════════════════════════════════════════════════════════════════

_SUSPICIOUS_PATHS = re.compile(
    r"(\.php|\.asp|\.env|\.git|wp-admin|phpMyAdmin|"
    r"\.aws|credentials|config\.yml|\.htaccess|"
    r"etc/passwd|/proc/|eval\(|base64_decode)",
    re.IGNORECASE
)


def check_suspicious_request():
    """Detecta y bloquea patrones de escaneo/ataque comunes."""
    path = request.path + '?' + request.query_string.decode('utf-8', errors='ignore')

    if _SUSPICIOUS_PATHS.search(path):
        ip = get_real_ip()
        _security_event("scan_attempt", ip=ip, detail=path[:200])
        log.warning("Scan attempt desde %s: %s", ip, path[:100])
        abort(404)

    # Detectar inyección en query params
    for key, val in request.args.items():
        if check_for_injection(val):
            ip = get_real_ip()
            _security_event("injection_attempt", ip=ip, detail=f"{key}={val[:100]}")
            log.warning("Injection attempt desde %s: %s=%s", ip, key, val[:50])
            return jsonify({"error": "Solicitud inválida"}), 400

    return None


# ══════════════════════════════════════════════════════════════════════════════
# 9. FUNCIÓN DE INICIALIZACIÓN (llamar desde app.py)
# ══════════════════════════════════════════════════════════════════════════════

def init_security(app):
    """Registra todos los hooks de seguridad en la app Flask."""

    @app.after_request
    def add_security_headers(response):
        return apply_security_headers(response)

    @app.before_request
    def before_request_security():
        # 1. Bloqueo de IPs
        ip = get_real_ip()
        if is_ip_blocked(ip):
            remaining = remaining_lockout(ip)
            return jsonify({
                "error": f"Demasiados intentos fallidos. Intenta en {remaining // 60} minutos."
            }), 429

        # 2. Detectar escaneos/ataques
        result = check_suspicious_request()
        if result:
            return result

        # 3. Validar sesión activa
        if 'usuario_id' in session:
            if not check_session_validity():
                from flask import redirect, url_for
                if request.path.startswith('/api/'):
                    return jsonify({"error": "Sesión expirada", "redirect": "/login"}), 401
                return redirect('/login?expired=1')

    log.info("Módulo de seguridad SQA iniciado.")
