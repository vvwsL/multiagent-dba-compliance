"""Notifier-агент: финальный сток результата аудита.

Сохраняет итоговый отчёт в таблицу `audit_reports` (реляционное хранилище
платформы) и в файл-артефакт на общий volume, логирует сводку. Демонстрирует ещё
один тип агента и побочный эффект-сток. Шаг помечен `optional` в flow — сбой
нотификации не валит весь job (graceful-деградация).
"""
from __future__ import annotations

import asyncio
import json
import os
import time

from artel.agent import BaseAgent
from artel.envelope import Envelope

ARTIFACT_DIR = os.environ.get("ARTIFACT_DIR", "/app/artifacts")


class NotifierAgent(BaseAgent):
    handles = ["notify"]

    async def handle(self, env: Envelope) -> dict:
        report = env.payload.get("report_md", "")
        summary = env.payload.get("summary", {})

        os.makedirs(ARTIFACT_DIR, exist_ok=True)
        artifact = os.path.join(ARTIFACT_DIR, f"audit-{env.job_id}.md")
        with open(artifact, "w", encoding="utf-8") as f:
            f.write(report)

        if self.postgres is not None:
            payload = json.dumps({"job_id": env.job_id, "summary": summary, "ts": time.time()})
            await self.postgres.execute(
                "INSERT INTO audit_reports (payload) VALUES ($1::jsonb)", payload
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
