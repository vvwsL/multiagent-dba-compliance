"""Единый протокол взаимодействия между агентами (требование 1).

Всё общение в системе — это обмен :class:`Envelope`. Агенты не знают адресов
друг друга: они читают свой топик и отвечают в ``reply_to``. Конверт несёт
сквозной ``trace_id`` (требование 4 — наблюдаемость) и метаданные для
идемпотентности и ретраев (требование 6 — отказоустойчивость).
"""
from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def _ulid() -> str:
    # Достаточно монотонно-уникально для дедупликации; без внешних зависимостей.
    return f"{int(time.time() * 1000):013d}-{uuid.uuid4().hex[:12]}"


class MessageType(str, Enum):
    TASK = "task"        # запрос на выполнение шага
    RESULT = "result"    # успешный результат шага
    ERROR = "error"      # шаг завершился ошибкой (для graceful-деградации)


class Envelope(BaseModel):
    """Сообщение, которое ходит по шине между агентами.

    ``task`` — логическое имя шага (``parse``/``retrieve``/``execute``…), по
    которому Coordinator маршрутизирует работу, а не по типу конкретного агента.
    """

    id: str = Field(default_factory=_ulid)
    trace_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    job_id: str | None = None

    type: MessageType = MessageType.TASK
    task: str = ""
    sender: str = ""
    reply_to: str | None = None

    payload: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None

    ts: float = Field(default_factory=time.time)

    def reply(self, sender: str, payload: dict[str, Any]) -> "Envelope":
        """Собрать RESULT-конверт в ответ на текущий (сохраняя trace/job)."""
        return Envelope(
            trace_id=self.trace_id,
            job_id=self.job_id,
            type=MessageType.RESULT,
            task=self.task,
            sender=sender,
            payload=payload,
        )

    def fail(self, sender: str, error: str) -> "Envelope":
        """Собрать ERROR-конверт в ответ на текущий."""
        return Envelope(
            trace_id=self.trace_id,
            job_id=self.job_id,
            type=MessageType.ERROR,
            task=self.task,
            sender=sender,
            error=error,
            payload=self.payload,
        )
