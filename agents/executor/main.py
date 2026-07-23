"""Executor-агент: сводка аудита по флоту + план ремедиации (структурные данные).

Принимает структурный анализ по каждому серверу и считает сводку (несоответствия,
severity, недоступные серверы), детерминированный вердикт `compliant` и план
ремедиации (SQL из compliance_rules). Презентацию не делает — текстовый отчёт
рендерит `agents/report.py` у стоков (terminal/notifier), веб-консоль — из тех же
данных. По умолчанию dry-run.
"""
from __future__ import annotations

import asyncio

from agents.compliance_rules import CHECKS, SEVERITY_ORDER
from artel.agent import BaseAgent
from artel.envelope import Envelope


class ExecutorAgent(BaseAgent):
    handles = ["execute"]

    async def handle(self, env: Envelope) -> dict:
        analysis = env.payload.get("analysis", {})
        remediation: dict[str, list] = {}
        summary = {
            "servers_checked": 0,
            "servers_unreachable": 0,
            "total_findings": 0,
            "by_severity": {"high": 0, "medium": 0, "low": 0},
        }

        for name, data in analysis.items():
            if data.get("unreachable"):
                summary["servers_unreachable"] += 1
                continue
            summary["servers_checked"] += 1
            steps = []
            for item in data.get("checks", []):
                if item["compliant"]:
                    continue
                summary["total_findings"] += 1
                sev = item.get("severity", "low")
                if sev in summary["by_severity"]:
                    summary["by_severity"][sev] += 1
                fix = CHECKS.get(item["check"], {}).get("fix", "-- см. стандарт")
                steps.append({
                    "check": item["check"],
                    "current": item["current"],
                    "expected": item["expected"],
                    "severity": sev,
                    "action": fix,
                })
            steps.sort(key=lambda s: SEVERITY_ORDER.get(s["severity"], 9))
            remediation[name] = steps

        self.log.info("audit_done", **summary)
        # «Соответствует» только если реально что-то проверили, без несоответствий
        # и без недоступных серверов (иначе зелёный вердикт вводил бы в заблуждение).
        compliant = (
            summary["servers_checked"] > 0
            and summary["total_findings"] == 0
            and summary["servers_unreachable"] == 0
        )
        return {
            "summary": summary,
            "remediation": remediation,
            "compliant": compliant,
        }


if __name__ == "__main__":
    asyncio.run(ExecutorAgent("executor").run())
