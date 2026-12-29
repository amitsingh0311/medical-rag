FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000 \
    LOG_LEVEL=INFO

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 appuser \
    && install -d -o appuser -g appuser /var/lib/medical-rag/private-objects

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:' + __import__('os').environ.get('APP_PORT', '8000') + '/api/v1/health/live', timeout=2)" || exit 1

CMD ["sh", "-c", "uvicorn app.main:app --host \"$APP_HOST\" --port \"$APP_PORT\" --log-level \"$(printf '%s' \"$LOG_LEVEL\" | tr '[:upper:]' '[:lower:]')\""]

FROM base AS rerank-api

USER root
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch==2.15.0" \
    && pip install --no-cache-dir ".[rerank]"
USER appuser

FROM base AS ingestion-worker

USER root
RUN pip install --no-cache-dir ".[ingestion]"
USER appuser
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-m", "app.documents.heartbeat"]
CMD ["python", "-m", "app.documents.worker"]

FROM base AS test

USER root
COPY tests ./tests
COPY scripts ./scripts
RUN pip install --no-cache-dir ".[dev,ingestion]"

USER appuser
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider", "tests", "-q"]
