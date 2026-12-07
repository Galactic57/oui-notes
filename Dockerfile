# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm

# The container user must own /data/storage on the host (check: stat -c '%u:%g' /mnt/data/storage).
ARG UID=1000
ARG GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    STORAGE_ROOT=/data/storage \
    FORWARDED_ALLOW_IPS=*

RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra libmagic1 \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid "${GID}" app \
 && useradd --uid "${UID}" --gid "${GID}" --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin app

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app

RUN mkdir -p /data/storage && chown app:app /data/storage
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status == 200 else 1)"]

# One worker on purpose: SQLite writers, the OCR queue and login throttling live in this process.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--no-server-header"]
