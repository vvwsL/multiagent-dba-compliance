"""Executor-агент: сводный отчёт аудита по флоту + план ремедиации.

Принимает структурный анализ по каждому серверу, считает сводку (несоответствия,
severity, недоступные серверы) и рендерит чистый markdown-отчёт с бейджами ✅/❌.
Remediation-SQL берётся из единой таблицы compliance_rules. По умолчанию dry-run.
"""
from __future__ import annotations

import asyncio

from agents.compliance_rules import CHECKS, SEVERITY_ORDER
from artel.agent import BaseAgent
from artel.envelope import Envelope

_BADGE = {True: "✅", False: "❌"}
_SEV = {"high": "🔴 HIGH", "medium": "🟠 MED", "low": "🟡 LOW"}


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

        report = self._render(analysis, remediation, summary)
        self.log.info("audit_done", **summary)
        # «Соответствует» только если реально что-то проверили, без несоответствий
        # и без недоступных серверов (иначе зелёный вердикт вводил бы в заблуждение).
        compliant = (
            summary["servers_checked"] > 0
            and summary["total_findings"] == 0
            and summary["servers_unreachable"] == 0
        )
        return {
            "report_md": report,
            "summary": summary,
            "remediation": remediation,
            "compliant": compliant,
        }

    @staticmethod
    def _render(analysis: dict, remediation: dict, summary: dict) -> str:
        s = summary
        L = ["# Отчёт аудита соответствия PostgreSQL по флоту", ""]
        L.append(
            f"Серверов проверено: **{s['servers_checked']}**, "
            f"недоступно: **{s['servers_unreachable']}**, "
            f"несоответствий: **{s['total_findings']}** "
            f"(🔴 {s['by_severity']['high']} / 🟠 {s['by_severity']['medium']} / 🟡 {s['by_severity']['low']}).\n"
        )
        for name, data in analysis.items():
            if data.get("unreachable"):
                L.append(f"## Сервер `{name}` — ⚠️ недоступен")
                L.append(f"> {data.get('error', 'нет соединения')}\n")
                continue
            checks = data.get("checks", [])
            bad = sum(1 for c in checks if not c["compliant"])
            head = "✅ соответствует" if bad == 0 else f"❌ несоответствий: {bad}"
            L.append(f"## Сервер `{name}` — {head}\n")
            L.append("| Проверка | Текущее | Ожидается | Итог | Severity | Комментарий |")
            L.append("|---|---|---|:---:|---|---|")
            for c in checks:
                L.append(
                    f"| `{c['check']}` | `{c['current']}` | `{c['expected']}` | "
                    f"{_BADGE[c['compliant']]} | {_SEV.get(c['severity'], c['severity'])} | "
                    f"{c.get('reason', '')} |"
                )
            L.append("")
            if remediation.get(name):
                L.append("**План ремедиации:**\n")
                for r in remediation[name]:
                    L.append(f"- {_SEV.get(r['severity'], '')} `{r['check']}`: "
                             f"`{r['current']}` → `{r['expected']}`")
                    L.append(f"  ```sql\n  {r['action']}\n  ```")
                L.append("")
        if s["total_findings"] == 0 and s["servers_checked"]:
            L.append("Несоответствий не выявлено ✅")
        return "\n".join(L)


if __name__ == "__main__":
    asyncio.run(ExecutorAgent("executor").run())
