"""Coordinator — оркестратор мультиагентного сценария (ядро платформы).

Ведёт job по шагам ``flow`` из topology.yaml: шлёт шаг агенту-исполнителю
(``reply_to = coordinator``), получает результат, вливает его в контекст и
передаёт дальше. Порядок и состав шагов декларативны — чтобы изменить сценарий,
правят YAML, а не код.

Отказоустойчивость реализована на уровне оркестрации, а не транспорта: если
агент не ответил за ``STEP_TIMEOUT`` (например, упал), sweeper переотправляет
шаг. Это переживает падение агента без привязки к внутренностям брокера.
Состояние job хранится в Redis — перезапуск координатора не теряет задачи.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager, suppress
from typing import Any

import redis.asyncio as aioredis
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from faststream.redis import RedisBroker, StreamSub
from prometheus_client import make_asgi_app
from pydantic import BaseModel

from .config import get_settings, load_topology
from .envelope import Envelope, MessageType
from .observability import REGISTRY, get_logger, get_tracer_provider, setup_logging

_JOB_KEY = "artel:job:{id}"
_RUNNING = "artel:jobs:running"
_CONSOLE_PATH = os.environ.get("CONSOLE_PATH", "/app/web/console.html")


class JobRequest(BaseModel):
    input: dict[str, Any] = {}


class Coordinator:
    name = "coordinator"

    def __init__(self) -> None:
        self.settings = get_settings()
        self.topology = load_topology()
        self.log = get_logger(agent=self.name)
        self.kv = aioredis.from_url(self.settings.redis_url, decode_responses=True)

        self.broker = self._make_broker()
        self.broker.subscriber(
            stream=StreamSub(self.name, group=self.name, consumer=self.name),
        )(self._on_reply)

        # Per-job лок: сериализует обработку ответа (_on_reply) и переотправку
        # по таймауту (sweeper), которые оба делают load→modify→save состояния.
        # Координатор — единственный инстанс, поэтому in-process лока достаточно;
        # для нескольких координаторов понадобился бы распределённый лок (Redis SET NX).
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, job_id: str) -> asyncio.Lock:
        lock = self._locks.get(job_id)
        if lock is None:
            lock = self._locks[job_id] = asyncio.Lock()
        return lock

    def _make_broker(self) -> RedisBroker:
        middlewares = []
        provider = get_tracer_provider(self.name)
        if provider is not None:
            with suppress(Exception):
                from faststream.redis.opentelemetry import RedisTelemetryMiddleware

                middlewares.append(RedisTelemetryMiddleware(tracer_provider=provider))
        with suppress(Exception):
            from faststream.redis.prometheus import RedisPrometheusMiddleware

            middlewares.append(RedisPrometheusMiddleware(registry=REGISTRY))
        return RedisBroker(self.settings.redis_url, middlewares=middlewares)

    # ── job lifecycle ────────────────────────────────────────────────────────
    async def submit(self, input_payload: dict) -> str:
        job_id = uuid.uuid4().hex
        state = {
            "status": "running",
            "step": 0,
            "trace_id": uuid.uuid4().hex,
            "context": input_payload,
            "result": None,
            "error": None,
            "redispatches": 0,
            "timeline": [],  # тайминги шагов для waterfall в консоли
        }
        await self.kv.sadd(_RUNNING, job_id)
        await self._save(job_id, state)
        await self._send_step(job_id, state)
        self.log.info("job_submitted", job_id=job_id, steps=len(self.topology.flow))
        return job_id

    async def _send_step(self, job_id: str, state: dict) -> None:
        step = self.topology.flow[state["step"]]
        topic = self.topology.topic_for_task(step.task)
        env = Envelope(
            trace_id=state["trace_id"],
            job_id=job_id,
            type=MessageType.TASK,
            task=step.task,
            sender=self.name,
            reply_to=self.name,
            payload=state["context"],
        )
        now = time.time()
        tl = state.setdefault("timeline", [])
        if len(tl) <= state["step"]:  # новый шаг (не переотправка)
            tl.append({"task": step.task, "agent": step.agent, "start": now,
                       "end": None, "ms": None, "status": "running"})
        state["dispatched_at"] = now
        await self._save(job_id, state)
        await self.broker.publish(env, stream=topic)
        self.log.info("step_dispatched", job_id=job_id, step=step.task, to=topic)

    async def _on_reply(self, env: Envelope) -> None:
        job_id = env.job_id or ""
        # Лок сериализует ответ и переотправку по таймауту (гонка load→modify→save).
        async with self._lock_for(job_id):
            state = await self._load(job_id)
            if not state or state["status"] != "running":
                return

            step = self.topology.flow[state["step"]]
            # защита от дублей/устаревших ответов (at-least-once + переотправка):
            # после advance текущий step.task меняется — дубликат со старым task отсекается
            if env.task and env.task != step.task:
                self.log.info("stale_reply_ignored", job_id=job_id,
                              expected=step.task, got=env.task)
                return

            if env.type == MessageType.ERROR:
                if not step.optional:
                    self._close_step(state, "failed")
                    await self._finish(job_id, state, status="failed", error=env.error)
                    self.log.warning("job_failed", job_id=job_id, step=step.task, error=env.error)
                    return
                self._close_step(state, "skipped")
                self.log.info("optional_step_failed", job_id=job_id, step=step.task)
            else:
                self._close_step(state, "done")
                state["context"] = {**state["context"], **env.payload}

            state["step"] += 1
            state["redispatches"] = 0
            if state["step"] >= len(self.topology.flow):
                await self._finish(job_id, state, status="done", result=state["context"])
                self.log.info("job_done", job_id=job_id)
            else:
                await self._send_step(job_id, state)

    @staticmethod
    def _close_step(state: dict, status: str) -> None:
        """Закрыть тайминг текущего шага в timeline (для waterfall)."""
        tl = state.get("timeline", [])
        idx = state["step"]
        if idx < len(tl) and tl[idx].get("end") is None:
            end = time.time()
            tl[idx]["end"] = end
            start = tl[idx].get("start")
            tl[idx]["ms"] = int((end - start) * 1000) if start else None
            tl[idx]["status"] = status

    async def _finish(self, job_id, state, status, result=None, error=None) -> None:
        state.update(status=status, result=result, error=error)
        await self._save(job_id, state)
        await self.kv.srem(_RUNNING, job_id)
        self._locks.pop(job_id, None)  # job завершён — лок больше не нужен

    # ── sweeper: переотправка «зависших» шагов (отказоустойчивость) ───────────
    async def _sweeper_loop(self, stopping: asyncio.Event) -> None:
        while not stopping.is_set():
            with suppress(Exception):
                await self._sweep_once()
            await asyncio.sleep(max(2.0, self.settings.step_timeout / 3))

    async def _sweep_once(self) -> None:
        now = time.time()
        for job_id in await self.kv.smembers(_RUNNING):
            # тот же лок, что и в _on_reply — переотправка и ответ не пересекаются
            async with self._lock_for(job_id):
                state = await self._load(job_id)
                if not state or state["status"] != "running":
                    await self.kv.srem(_RUNNING, job_id)
                    continue
                if now - state.get("dispatched_at", now) < self.settings.step_timeout:
                    continue
                if state["redispatches"] >= self.settings.max_redispatch:
                    await self._finish(job_id, state, status="failed",
                                       error="шаг не отвечает, исчерпаны переотправки")
                    self.log.warning("job_timeout_failed", job_id=job_id, step=state["step"])
                    continue
                state["redispatches"] += 1
                self.log.warning("step_redispatch", job_id=job_id, step=state["step"],
                                 attempt=state["redispatches"])
                await self._send_step(job_id, state)

    async def _save(self, job_id: str, state: dict) -> None:
        await self.kv.set(_JOB_KEY.format(id=job_id), json.dumps(state), ex=86400)

    async def _load(self, job_id: str) -> dict | None:
        raw = await self.kv.get(_JOB_KEY.format(id=job_id))
        return json.loads(raw) if raw else None

    # ── HTTP API ─────────────────────────────────────────────────────────────
    def build_app(self) -> FastAPI:
        stopping = asyncio.Event()

        @asynccontextmanager
        async def lifespan(app: FastAPI):
            await self.broker.start()
            sweeper = asyncio.create_task(self._sweeper_loop(stopping))
            self.log.info("coordinator_started", flow=[s.task for s in self.topology.flow])
            yield
            stopping.set()
            sweeper.cancel()
            with suppress(asyncio.CancelledError):
                await sweeper
            await self.broker.stop()

        app = FastAPI(title="artel-coordinator", lifespan=lifespan)
        app.mount("/metrics", make_asgi_app(registry=REGISTRY))

        @app.get("/", response_class=HTMLResponse)
        @app.get("/console", response_class=HTMLResponse)
        async def console() -> HTMLResponse:
            try:
                with open(_CONSOLE_PATH, encoding="utf-8") as f:
                    return HTMLResponse(f.read())
            except FileNotFoundError:
                return HTMLResponse("<h1>console.html not found</h1>", status_code=404)

        @app.get("/health")
        async def health() -> dict:
            try:
                await self.kv.ping()
                return {"status": "ok", "flow": [s.task for s in self.topology.flow]}
            except Exception as exc:  # noqa: BLE001
                return {"status": "degraded", "error": str(exc)}

        @app.get("/topology")
        async def topology() -> dict:
            return {
                "agents": list(self.topology.agents.keys()),
                "servers": [s.name for s in self.topology.servers],
                "flow": [{"task": s.task, "agent": s.agent} for s in self.topology.flow],
            }

        @app.post("/jobs")
        async def create_job(req: JobRequest) -> dict:
            return {"job_id": await self.submit(req.input)}

        @app.get("/jobs/{job_id}")
        async def get_job(job_id: str) -> dict:
            state = await self._load(job_id)
            if not state:
                raise HTTPException(404, "job not found")
            return state

        return app

    async def run(self) -> None:
        setup_logging(self.name)
        config = uvicorn.Config(
            self.build_app(), host="0.0.0.0", port=self.settings.http_port, log_level="warning"
        )
        await uvicorn.Server(config).serve()


def main() -> None:
    asyncio.run(Coordinator().run())


if __name__ == "__main__":
    main()
