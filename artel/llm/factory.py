"""Фабрика LLM-клиента поверх LiteLLM.

LiteLLM даёт единый интерфейс к 100+ провайдерам: модель задаётся строкой с
префиксом провайдера (``openrouter/…``, ``gemini/…``, ``mistral/…``,
``cerebras/…``, ``cohere/…``), ключи берутся из стандартных env-переменных
(``OPENROUTER_API_KEY`` и т.п.). Failover — встроенный параметр ``fallbacks``.

``LLM_PROVIDER=mock`` (по умолчанию) включает детерминированный оффлайн-клиент:
демо работает без ключей и без сети. Любой другой — реальный LiteLLM с падением
в mock как последний рубеж (graceful-деградация).
"""
from __future__ import annotations

import os

from ..observability import get_logger
from .base import LLMClient, Message
from .mock import MockLLM

log = get_logger(component="llm")


class LiteLLMClient:
    name = "litellm"

    def __init__(self, model: str, fallbacks: list[str]):
        self.model = model
        self.fallbacks = fallbacks
        self._mock = MockLLM()

    async def complete(self, messages: list[Message], **kwargs) -> str:
        import litellm  # ленивый импорт — тяжёлый

        payload = [{"role": m.role, "content": m.content} for m in messages]
        try:
            resp = await litellm.acompletion(
                model=self.model,
                messages=payload,
                fallbacks=self.fallbacks or None,
                temperature=kwargs.get("temperature", 0.1),
            )
            return resp.choices[0].message.content
        except Exception as exc:  # noqa: BLE001 — деградируем в mock, не роняем агента
            log.warning("llm_degraded_to_mock", model=self.model, error=str(exc))
            return await self._mock.complete(messages, **kwargs)


def make_llm(provider: str | None = None) -> LLMClient:
    provider = provider or os.environ.get("LLM_PROVIDER", "mock")
    if provider == "mock":
        return MockLLM()
    model = os.environ.get("LLM_MODEL", "openrouter/meta-llama/llama-3.3-70b-instruct")
    fallbacks = [m.strip() for m in os.environ.get("LLM_FALLBACKS", "").split(",") if m.strip()]
    return LiteLLMClient(model, fallbacks)
