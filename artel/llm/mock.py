"""Детерминированный mock-LLM: демо запускается без ключей и без сети.

Он не «выдумывает» текст, а извлекает из промпта поданный контекст и структурно
его переформулирует. Для PoC (проверка настроек СУБД по стандартам) этого
достаточно, чтобы показать работу всего конвейера. Реальный провайдер
включается переменной ``LLM_PROVIDER`` без единой правки агентов.
"""
from __future__ import annotations

import re

from .base import Message


class MockLLM:
    name = "mock"

    async def complete(self, messages: list[Message], **kwargs) -> str:
        user = next((m.content for m in reversed(messages) if m.role == "user"), "")

        # Если промпт содержит блок CONTEXT (RAG) — соберём разбор по нему.
        ctx = self._extract(user, "CONTEXT")
        facts = self._extract(user, "FACTS")
        if ctx or facts:
            lines = ["[mock-LLM] Разбор на основе поданного контекста:"]
            if facts:
                lines.append(f"Проверяемые факты: {facts[:400]}")
            if ctx:
                lines.append(f"Опора на стандарты: {ctx[:400]}")
            lines.append(
                "Вывод: несоответствия отмечены там, где текущее значение "
                "расходится с рекомендацией стандарта (см. цитаты)."
            )
            return "\n".join(lines)

        return f"[mock-LLM] {user[:300]}"

    @staticmethod
    def _extract(text: str, header: str) -> str:
        m = re.search(rf"{header}:(.*?)(?:\n[A-Z]+:|\Z)", text, re.S)
        return m.group(1).strip() if m else ""
