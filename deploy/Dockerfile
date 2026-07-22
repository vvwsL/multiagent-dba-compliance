# Единый образ платформы: содержит ядро artel и всех агентов.
# Каждый сервис в docker-compose запускает свой процесс своей командой —
# то есть каждый агент выполняется в отдельном контейнере (своей среде).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Сначала зависимости — для кэширования слоёв.
COPY pyproject.toml /app/
# --retries/--timeout: локальный прокси иногда рвёт TLS (EOF), ретраи это переживают
RUN pip install --no-cache-dir --retries 15 --timeout 180 --upgrade pip && \
    pip install --no-cache-dir --retries 15 --timeout 180 \
        "pydantic>=2.6" "redis>=5.0" "pyyaml>=6.0" "structlog>=24.1" \
        "prometheus-client>=0.20" "fastapi>=0.110" "uvicorn[standard]>=0.29" \
        "faststream[redis]>=0.5,<0.6" "litellm>=1.40" \
        "asyncpg>=0.29" "qdrant-client>=1.9" \
        "opentelemetry-sdk>=1.25" "opentelemetry-exporter-otlp-proto-grpc>=1.25"

# Затем исходники.
COPY artel /app/artel
COPY agents /app/agents
COPY examples /app/examples
COPY web /app/web
RUN mkdir -p /app/artifacts

# health-порт агентов/координатора
EXPOSE 8000

# команду задаёт docker-compose (per-service)
CMD ["python", "-m", "artel.coordinator"]
