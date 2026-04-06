FROM python:3.11-slim

# Instalar Chromium para geração de PDF
RUN apt-get update && \
    apt-get install -y --no-install-recommends chromium && \
    rm -rf /var/lib/apt/lists/*

ENV CHROME_PATH=/usr/bin/chromium

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV DATA_DIR=/data

CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-8002}
