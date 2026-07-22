"""Наблюдаемость (требование 4): логи + трейсы + метрики.

После перехода на FastStream трейсинг и метрики сообщений собираются его
middleware (`RedisTelemetryMiddleware`, `RedisPrometheusMiddleware`) —
здесь остаётся только настройка structlog (JSON-логи со сквозным `trace_id`),
провайдер трейсера для middleware и общий Prometheus-реестр.

Всё уезжает по OTLP в один контейнер `grafana/otel-lgtm`. Если OTLP-эндпоинт не
задан (например, в тестах), трейсинг — no-op.
"""
from __future__ import annotations

import logging
import sys

import structlog
from prometheus_client import CollectorRegistry

from .config import get_settings

#: общий реестр Prometheus (в него пишет middleware FastStream, из него — /metrics)
REGISTRY = CollectorRegistry()

_tracer_provider = None


def setup_logging(service_name: str | None = None) -> None:
    settings = get_settings()
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=settings.log_level)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(settings.log_level)
        ),
    )


def get_tracer_provider(service_name: str):
    """Провайдер OTel для middleware FastStream. None — если трейсинг выключен."""
    global _tracer_provider
    if _tracer_provider is not None:
        return _tracer_provider

    settings = get_settings()
    if not settings.otlp_endpoint:
        return None
    try:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint)))
        _tracer_provider = provider
        return provider
    except Exception as exc:  # noqa: BLE001
        structlog.get_logger().warning("otel_disabled", error=str(exc))
        return None


def get_logger(**bound):
    return structlog.get_logger().bind(**bound)
