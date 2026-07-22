"""Загрузка конфигурации платформы: topology.yaml + переменные окружения.

Состав агентов, их зависимости от хранилищ и порядок шагов (flow) описаны
декларативно (требование к acceptance: конфиг через YAML/env, не хардкод).
Значения вида ``${VAR}`` подставляются из окружения на этапе загрузки.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import Any

import yaml
from pydantic import BaseModel, Field

_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)(?::-(.*?))?\}")


def _expand(value: Any) -> Any:
    """Рекурсивно подставить ${VAR} и ${VAR:-default} из окружения."""
    if isinstance(value, str):
        def repl(m: re.Match[str]) -> str:
            return os.environ.get(m.group(1), m.group(2) or "")
        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


class FlowStep(BaseModel):
    task: str            # логическое имя шага
    agent: str           # какой агент его выполняет (имя из agents)
    optional: bool = False  # если True — ошибка шага не валит job (graceful)


class AgentSpec(BaseModel):
    name: str = ""
    handles: list[str] = Field(default_factory=list)  # какие task обрабатывает
    uses: list[str] = Field(default_factory=list)      # нужные хранилища

    @property
    def topic(self) -> str:
        return self.name


class ServerSpec(BaseModel):
    name: str
    dsn: str


class Topology(BaseModel):
    name: str = "artel"
    agents: dict[str, AgentSpec] = Field(default_factory=dict)
    servers: list[ServerSpec] = Field(default_factory=list)  # управляемый флот СУБД
    flow: list[FlowStep] = Field(default_factory=list)

    def agent(self, name: str) -> AgentSpec:
        spec = self.agents[name]
        spec.name = name
        return spec

    def topic_for_task(self, task: str) -> str:
        """По логическому имени шага найти топик агента-исполнителя."""
        for step in self.flow:
            if step.task == task:
                return step.agent or step.task
        # fallback: агент, который декларирует handles этот task
        for name, spec in self.agents.items():
            if task in spec.handles:
                return name
        raise KeyError(f"Нет агента для задачи '{task}'")


DEFAULT_PATH = os.environ.get("ARTEL_TOPOLOGY", "/config/topology.yaml")


@lru_cache(maxsize=8)
def load_topology(path: str | None = None) -> Topology:
    path = path or DEFAULT_PATH
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    raw = _expand(raw)
    topo = Topology.model_validate(raw)
    for name, spec in topo.agents.items():
        spec.name = name
    return topo


class Settings(BaseModel):
    """Общие настройки процесса, берутся из окружения."""

    redis_url: str = Field(default_factory=lambda: os.environ.get("REDIS_URL", "redis://redis:6379/0"))
    otlp_endpoint: str = Field(default_factory=lambda: os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", ""))
    service_name: str = Field(default_factory=lambda: os.environ.get("AGENT_NAME", "artel"))
    log_level: str = Field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO"))
    http_port: int = Field(default_factory=lambda: int(os.environ.get("HTTP_PORT", "8000")))

    # Отказоустойчивость (требование 6)
    max_attempts: int = Field(default_factory=lambda: int(os.environ.get("MAX_ATTEMPTS", "3")))
    retry_backoff: float = Field(default_factory=lambda: float(os.environ.get("RETRY_BACKOFF", "0.5")))
    # Координатор переотправляет шаг, если агент не ответил за step_timeout —
    # это и переживает падение агента (transport-agnostic reliability).
    step_timeout: float = Field(default_factory=lambda: float(os.environ.get("STEP_TIMEOUT", "30")))
    max_redispatch: int = Field(default_factory=lambda: int(os.environ.get("MAX_REDISPATCH", "3")))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
