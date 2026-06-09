# ══════════════════════════════════════════════════════════════════════════════
#  MIGRACIÓN — agregar al bloque inicializar_y_migrar_base_de_datos() en app.py
#  Agrega las columnas nuevas a la tabla usuarios
# ══════════════════════════════════════════════════════════════════════════════
#
#  Dentro de inicializar_y_migrar_base_de_datos(), después de las migraciones
#  existentes, agregar:
#
#     cur.execute("""
#         ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS recibir_reporte_semanal BOOLEAN DEFAULT TRUE;
#         ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS telefono VARCHAR(20);
#         ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS cargo    VARCHAR(100);
#         ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS empresa  VARCHAR(100);
#         ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS avatar_url TEXT;
#         ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS bio      TEXT;
#     """)
#
# ══════════════════════════════════════════════════════════════════════════════
#  API — Perfil actualizado + Reporte Semanal
#  Agregar al final de app.py junto a los endpoints NCR y OCR
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/perfil', methods=['GET', 'POST'])
@login_requerido
def api_perfil():
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        if request.method == 'GET':
            cur.execute("""
                SELECT id, nombre, correo, rol, proyecto_id,
                       telefono, cargo, empresa, avatar_url, bio,
                       COALESCE(recibir_reporte_semanal, TRUE) AS recibir_reporte_semanal
                FROM usuarios WHERE id = %s
            """, (session['usuario_id'],))
            u = cur.fetchone()
            cur.close()
            return jsonify(dict(u) if u else {})

        # POST — guardar cambios
        data = request.get_json() or {}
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
            data.get("nombre", "").strip(),
            data.get("telefono", "").strip() or None,
            data.get("cargo", "").strip() or None,
            data.get("empresa", "").strip() or None,
            data.get("avatar_url", "").strip() or None,
            data.get("bio", "").strip() or None,
            data.get("recibir_reporte_semanal", True),
            session['usuario_id'],
        ))
        conn.commit()
        cur.close()
        if data.get("nombre"):
            session['usuario_nombre'] = data["nombre"]
        return jsonify({"success": True})

    except Exception as e:
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)


@app.route('/api/reporte/enviar-ahora', methods=['POST'])
@login_requerido
@rol_requerido('admin', 'superadmin')
def api_reporte_enviar_ahora():
    """
    Dispara el reporte semanal manualmente desde el dashboard.
    Solo admin/superadmin.
    """
    try:
        from reporte_semanal import generar_y_enviar_reporte
        resultado = generar_y_enviar_reporte()
        return jsonify({"success": True, **resultado})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
