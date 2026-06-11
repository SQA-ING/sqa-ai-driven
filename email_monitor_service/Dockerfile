FROM python:3.11-slim

RUN apt-get update && apt-get install -y libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copiar requirements
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copiar todos los módulos necesarios
COPY email_monitor.py .
COPY extractor_gemini.py .
COPY db_manager.py .
COPY clasificador.py .
COPY notificador_slack.py .
COPY notificador_email.py .
COPY notificador_whatsapp.py .
COPY storage_gcs.py .
COPY ncr_generator.py .
COPY prompt_gemini_sqa.py .
COPY prompt_gemini_sqa_v2_normativas.py .

RUN mkdir -p /app/pdfs_descargados

ENV PYTHONUNBUFFERED=1

CMD ["python", "-u", "email_monitor.py"]
