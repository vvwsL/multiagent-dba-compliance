"""Базовый runtime агента (ядро платформы) на FastStream.

Разработчик нового агента наследует :class:`BaseAgent` и реализует единственный
метод :meth:`handle`. Транспорт (подписка на Redis Stream, consumer-group, ack,
трейсинг, метрики) обеспечивает FastStream; ретраи, DLQ, идемпотентность и
инъекцию хранилищ/LLM — этот runtime. Ядро `artel` не меняется при добавлении
агента любого типа (требование 3).
"""
from __future__ import annotations

import asyncio
import os
import random
import socket
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis
import structlog
import uvicorn
from fastapi import FastAPI
from faststream.redis import RedisBroker, StreamSub
from prometheus_client import make_asgi_app

from .config import AgentSpec, Settings, get_settings, load_topology
from .envelope import Envelope
from .llm import make_llm
from .observability import REGISTRY, get_logger, get_tracer_provider, setup_logging

_DEDUP = "artel:dedup:{id}"


class InjectedFault(RuntimeError):
    """Искусственный сбой для демонстрации отказоустойчивости (FAIL_RATE)."""


class BaseAgent:
    #: логические шаги, которые агент обрабатывает (можно задать и в topology.yaml)
    handles: list[str] = []

    def __init__(self, name: str | None = None):
        self.settings: Settings = get_settings()
        self.name = name or self.settings.service_name
        self.consumer = f"{self.name}@{socket.gethostname()}"
        self.log = get_logger(agent=self.name)

        try:
            self.topology = load_topology()
            self.spec: AgentSpec = self.topology.agent(self.name)
        except (FileNotFoundError, KeyError):
            self.topology = None
            self.spec = AgentSpec(name=self.name, handles=self.handles)

        self.broker = self._make_broker()
        self.broker.subscriber(
            stream=StreamSub(self.name, group=self.name, consumer=self.consumer),
        )(self._on_message)

        self.kv = aioredis.from_url(self.settings.redis_url, decode_responses=True)
        self.qdrant: Any = None
        self.postgres: Any = None
        self.llm = make_llm()

        # инъекция сбоев для демо отказоустойчивости (по умолчанию выключена)
        self._fail_rate = float(os.environ.get("FAIL_RATE", "0"))
        self._fail_mode = os.environ.get("FAIL_MODE", "transient")  # transient|permanent

    # ── переопределяется агентом ─────────────────────────────────────────────
    async def handle(self, env: Envelope) -> dict:
        raise NotImplementedError

    async def on_start(self) -> None:
        """Хук инициализации (индексация KB и т.п.)."""

    # ── транспорт ────────────────────────────────────────────────────────────
    def _make_broker(self) -> RedisBroker:
        middlewares = []
        provider = get_tracer_provider(self.name)
        if provider is not None:
            try:
                from faststream.redis.opentelemetry import RedisTelemetryMiddleware

                middlewares.append(RedisTelemetryMiddleware(tracer_provider=provider))
            except Exception as exc:  # noqa: BLE001
                self.log.warning("otel_mw_disabled", error=str(exc))
        try:
            from faststream.redis.prometheus import RedisPrometheusMiddleware

            middlewares.append(RedisPrometheusMiddleware(registry=REGISTRY))
        except Exception as exc:  # noqa: BLE001
            self.log.warning("prometheus_mw_disabled", error=str(exc))
        return RedisBroker(self.settings.redis_url, middlewares=middlewares)

    def _handled_tasks(self) -> list[str]:
        return self.spec.handles or self.handles

    # ── обработка сообщения ──────────────────────────────────────────────────
    async def _on_message(self, env: Envelope) -> None:
        structlog.contextvars.bind_contextvars(trace_id=env.trace_id, job_id=env.job_id)
        task = env.task or (self._handled_tasks() or ["?"])[0]
        reply_to = env.reply_to or "coordinator"
        try:
            if await self.kv.exists(_DEDUP.format(id=env.id)):
                self.log.info("skip_duplicate", task=task)
                return

            result = await self._handle_with_retries(env, task)
            if result is None:  # исчерпаны попытки → DLQ + ошибка вверх (graceful)
                await self.broker.publish(env.fail(self.name, "исчерпаны попытки обработки"),
                                          stream=reply_to)
                await self.broker.publish(env, stream=f"{self.name}:dlq")
                self.log.warning("dead_letter", task=task)
            else:
                await self.broker.publish(env.reply(self.name, result), stream=reply_to)
                await self.kv.set(_DEDUP.format(id=env.id), "1", ex=3600)
        finally:
            structlog.contextvars.clear_contextvars()

    def _inject_fault(self, attempt: int) -> None:
        """Опционально бросить искусственный сбой (демо ретраев/DLQ)."""
        if self._fail_rate <= 0 or random.random() >= self._fail_rate:
            return
        if self._fail_mode == "permanent":
            raise InjectedFault("injected permanent fault")
        # transient: валим только до последней попытки — тогда ретрай побеждает
        if attempt < self.settings.max_attempts:
            raise InjectedFault("injected transient fault")

    async def _handle_with_retries(self, env: Envelope, task: str) -> dict | None:
        for attempt in range(1, self.settings.max_attempts + 1):
            try:
                self._inject_fault(attempt)
                return await self.handle(env)
            except Exception as exc:  # noqa: BLE001
                self.log.warning("handle_failed", attempt=attempt, task=task, error=str(exc))
                if attempt < self.settings.max_attempts:
                    await asyncio.sleep(self.settings.retry_backoff * attempt)
        return None

    # ── хранилища по потребности (требование 5) ──────────────────────────────
    async def _init_stores(self) -> None:
        uses = set(self.spec.uses)
        if "qdrant" in uses:
            from .storage.qdrant_store import QdrantStore

            self.qdrant = QdrantStore()
            await self.qdrant.ensure_collection()
        if "postgres" in uses:
            from .storage.postgres import Postgres

            self.postgres = Postgres()

    # ── HTTP: health + metrics + запуск ──────────────────────────────────────
    def build_app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            await self._init_stores()
            await self.on_start()
            await self.broker.start()  # подключение + начало потребления
            self.log.info("agent_started", topic=self.name, handles=self._handled_tasks())
            yield
            await self.broker.stop()

        app = FastAPI(title=f"artel-agent:{self.name}", lifespan=lifespan)
        app.mount("/metrics", make_asgi_app(registry=REGISTRY))

        @app.get("/health")
        async def health() -> dict:
            try:
                await self.kv.ping()
                return {"status": "ok", "agent": self.name}
            except Exception as exc:  # noqa: BLE001
                return {"status": "degraded", "agent": self.name, "error": str(exc)}

        return app

    async def run(self) -> None:
        setup_logging(self.name)
        config = uvicorn.Config(
            self.build_app(), host="0.0.0.0", port=self.settings.http_port, log_level="warning"
        )
        await uvicorn.Server(config).serve()
