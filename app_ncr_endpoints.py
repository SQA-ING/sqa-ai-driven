# ══════════════════════════════════════════════════════════════════════════════
#  API — NCR (agregar al final de app.py, antes del bloque if __name__)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/api/ncr/ver/<int:informe_id>', methods=['GET'])
@login_requerido
def api_ncr_ver(informe_id):
    """
    Retorna URL firmada (15 min) del PDF de NCR en GCS.
    Si no existe aún → {no_disponible: true}
    """
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT ncr_gcs_path, ncr_numero, ncr_generada, estado
            FROM informes_inspeccion
            WHERE id = %s
        """, (informe_id,))
        inf = cur.fetchone()
        cur.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

    if not inf:
        return jsonify({"error": "Informe no encontrado"}), 404

    if inf["estado"] != "rechazado":
        return jsonify({"error": "Solo los informes rechazados tienen NCR"}), 400

    if not inf.get("ncr_gcs_path") or not inf.get("ncr_generada"):
        return jsonify({"no_disponible": True}), 200

    # Generar URL firmada de GCS (válida 15 minutos)
    try:
        from google.cloud import storage
        from datetime import timedelta
        client = storage.Client()
        gcs_path = inf["ncr_gcs_path"]  # gs://bucket/ncrs/NCR-xxx.pdf
        parts = gcs_path.replace("gs://", "").split("/", 1)
        bucket_name, blob_name = parts[0], parts[1]
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_name)
        url = blob.generate_signed_url(
            expiration=timedelta(minutes=15),
            method="GET",
            version="v4"
        )
        return jsonify({"url": url, "numero_ncr": inf["ncr_numero"]})
    except Exception as e:
        # Si falla la URL firmada, intentar URL pública directa
        gcs_path = inf.get("ncr_gcs_path", "")
        if gcs_path:
            public_url = gcs_path.replace(
                "gs://", "https://storage.googleapis.com/"
            )
            return jsonify({"url": public_url, "numero_ncr": inf["ncr_numero"]})
        return jsonify({"error": f"Error generando URL: {e}"}), 500


@app.route('/api/ncr/generar/<int:informe_id>', methods=['POST'])
@login_requerido
@rol_requerido('supervisor', 'admin')
def api_ncr_generar(informe_id):
    """
    Genera la NCR PDF on-demand para un informe rechazado que no la tiene aún.
    Útil para informes procesados antes de instalar ncr_generator.
    """
    conn = obtener_conexion_db()
    if not conn:
        return jsonify({"error": "Sin conexión DB"}), 500
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT
                i.*,
                ARRAY_AGG(d.descripcion) FILTER (WHERE d.id IS NOT NULL) AS defectos_desc,
                ARRAY_AGG(d.tipo)        FILTER (WHERE d.id IS NOT NULL) AS defectos_tipo,
                ARRAY_AGG(d.criticidad)  FILTER (WHERE d.id IS NOT NULL) AS defectos_crit
            FROM informes_inspeccion i
            LEFT JOIN defectos d ON d.informe_id = i.id
            WHERE i.id = %s
            GROUP BY i.id
        """, (informe_id,))
        inf = cur.fetchone()
        cur.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        liberar_conexion_db(conn)

    if not inf:
        return jsonify({"error": "Informe no encontrado"}), 404
    if inf["estado"] != "rechazado":
        return jsonify({"error": "Solo aplica a informes rechazados"}), 400

    # Construir objeto compatible con ncr_generator
    try:
        from ncr_generator import _generar_pdf_ncr, _subir_ncr_a_gcs, _guardar_ncr_en_db
        from datetime import datetime

        ano = datetime.now().strftime("%Y")
        oc_str = inf["numero_oc"] or "SIN-OC"
        numero_ncr = f"NCR-{ano}-{oc_str.replace('OC-', '')}-{informe_id:03d}"

        # Armar lista de defectos desde DB
        defectos = []
        desc_list = inf.get("defectos_desc") or []
        tipo_list = inf.get("defectos_tipo") or []
        crit_list = inf.get("defectos_crit") or []
        for desc, tipo, crit in zip(desc_list, tipo_list, crit_list):
            defectos.append({"descripcion": desc or "", "tipo": tipo or "—", "criticidad": crit or "—"})

        datos = {
            "numero_ncr":          numero_ncr,
            "numero_oc":           oc_str,
            "codigo_documento":    inf.get("codigo_documento") or "—",
            "proyecto":            inf.get("proyecto") or "—",
            "proveedor":           inf.get("proveedor") or "—",
            "inspector_nombre":    inf.get("inspector_nombre") or "—",
            "fecha_inspeccion":    str(inf.get("fecha_inspeccion") or "—"),
            "fecha_proxima_visita":str(inf.get("fecha_proxima_visita") or "A coordinar"),
            "resumen_conclusion":  inf.get("resumen_conclusion") or "Ver informe adjunto.",
            "confianza_gemini":    inf.get("confianza_gemini") or 0,
            "defectos":            defectos,
            "accion_requerida":    inf.get("recomendaciones") or "Corregir defectos y reinspeccionar.",
            "plazo_correccion":    "4 semanas (estimado)",
            "fecha_emision":       datetime.now().strftime("%d/%m/%Y"),
        }

        pdf_bytes = _generar_pdf_ncr(datos)
        ruta_gcs = _subir_ncr_a_gcs(pdf_bytes, numero_ncr)
        if ruta_gcs:
            _guardar_ncr_en_db(informe_id, numero_ncr, ruta_gcs)

        # Generar URL de descarga
        from google.cloud import storage
        from datetime import timedelta
        client = storage.Client()
        parts = ruta_gcs.replace("gs://", "").split("/", 1)
        blob = client.bucket(parts[0]).blob(parts[1])
        url = blob.generate_signed_url(expiration=timedelta(minutes=15), method="GET", version="v4")

        return jsonify({"success": True, "numero_ncr": numero_ncr, "url": url})

    except Exception as e:
        return jsonify({"error": str(e)}), 500
