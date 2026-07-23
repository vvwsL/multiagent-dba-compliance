"""Notifier-агент: финальный сток результата аудита.

Рендерит отчёт из структурных данных (единый рендерер `agents/report.py`),
сохраняет его в файл-артефакт и пишет сводку в таблицу `audit_reports`
идемпотентно (upsert по `job_id` — переотправка шага не плодит дубли). Шаг помечен
`optional` в flow — сбой нотификации не валит весь job (graceful-деградация).
"""
from __future__ import annotations

import asyncio
import json
import os
import time

from agents.report import render_markdown
from artel.agent import BaseAgent
from artel.envelope import Envelope

ARTIFACT_DIR = os.environ.get("ARTIFACT_DIR", "/app/artifacts")


class NotifierAgent(BaseAgent):
    handles = ["notify"]
    _schema_ready = False

    async def _ensure_schema(self) -> None:
        # Доводим схему лениво при первой записи (идемпотентно, работает и на старом
        # volume). Именно в handle БД гарантированно поднята — в отличие от старта
        # агента, — поэтому DDL не гонится с готовностью Postgres. Если запрос всё же
        # упадёт, ошибка поднимется наверх (ретрай → DLQ, notify optional), а флаг
        # останется сброшенным, и следующая попытка повторит DDL (самовосстановление).
        if self._schema_ready or self.postgres is None:
            return
        await self.postgres.execute(
            "ALTER TABLE audit_reports ADD COLUMN IF NOT EXISTS job_id text")
        await self.postgres.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS audit_reports_job_id_key "
            "ON audit_reports(job_id)")
        self._schema_ready = True

    async def handle(self, env: Envelope) -> dict:
        summary = env.payload.get("summary", {})
        analysis = env.payload.get("analysis", {})
        remediation = env.payload.get("remediation", {})
        report = render_markdown(summary, analysis, remediation)

        os.makedirs(ARTIFACT_DIR, exist_ok=True)
        artifact = os.path.join(ARTIFACT_DIR, f"audit-{env.job_id}.md")
        with open(artifact, "w", encoding="utf-8") as f:
            f.write(report)

        if self.postgres is not None:
            await self._ensure_schema()
            payload = json.dumps({
                "summary": summary,
                "compliant": env.payload.get("compliant"),
                "ts": time.time(),
            })
            # upsert по job_id — повторный notify (переотправка) обновляет ту же строку
            await self.postgres.execute(
                "INSERT INTO audit_reports (job_id, payload) VALUES ($1, $2::jsonb) "
                "ON CONFLICT (job_id) DO UPDATE SET payload = EXCLUDED.payload, created = now()",
                env.job_id, payload,
            )

        self.log.info("audit_notified", artifact=artifact, **summary)
        return {
            "notified": True,
            "artifact": artifact,
            "servers_checked": summary.get("servers_checked", 0),
            "total_findings": summary.get("total_findings", 0),
        }


if __name__ == "__main__":
    asyncio.run(NotifierAgent("notifier").run())
