FROM python:3.12-slim

LABEL org.opencontainers.image.title="field-manual-vault-explorer" \
      org.opencontainers.image.description="Browse, search, read and download the T.REX ARMS Field Manual Vault (unofficial)" \
      org.opencontainers.image.source="https://github.com/Rangermike96/field-manual-vault-explorer" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY static ./static

ENV VAULT_DIR=/vault DATA_DIR=/data
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "30", "--no-access-log"]
