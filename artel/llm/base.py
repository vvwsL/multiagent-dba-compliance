"""Абстракция LLM-провайдера.

Агенты зависят только от интерфейса :class:`LLMClient`, а конкретный провайдер
(Mistral / Gemini / OpenAI-совместимый / Ollama / Mock) выбирается из окружения.
Это даёт graceful-деградацию (требование 6): при недоступности провайдера
:class:`~artel.llm.factory.FailoverLLM` переключается на следующий, вплоть до
детерминированного mock.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant"
    content: str


@runtime_checkable
class LLMClient(Protocol):
    name: str

    async def complete(self, messages: list[Message], **kwargs) -> str: ...
