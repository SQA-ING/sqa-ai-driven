FROM python:3.11-slim

RUN pip install --no-cache-dir psycopg2-binary google-cloud-storage

# Instalar gsutil via pip (más confiable que apt en slim)
RUN pip install --no-cache-dir google-cloud-storage

WORKDIR /app
COPY backup_diario.py .

CMD ["python3", "backup_diario.py"]
