"""Единый текстовый (markdown) рендер отчёта аудита.

Один источник для терминала (`scripts/run_job.py`) и файлового артефакта
(`agents/notifier`). Веб-консоль рендерит те же структурные данные в HTML
независимо — это другой формат вывода. Чистый модуль без внешних зависимостей.
"""
from __future__ import annotations

_BADGE = {True: "OK", False: "FAIL"}
_SEV = {"high": "HIGH", "medium": "MED", "low": "LOW"}


def render_markdown(summary: dict, analysis: dict, remediation: dict | None = None) -> str:
    remediation = remediation or {}
    s = summary or {}
    by = s.get("by_severity", {"high": 0, "medium": 0, "low": 0})
    L = ["# Отчёт аудита соответствия PostgreSQL по флоту", ""]
    L.append(
        f"Серверов проверено: **{s.get('servers_checked', 0)}**, "
        f"недоступно: **{s.get('servers_unreachable', 0)}**, "
        f"несоответствий: **{s.get('total_findings', 0)}** "
        f"(HIGH {by.get('high', 0)} / MED {by.get('medium', 0)} / LOW {by.get('low', 0)}).\n"
    )
    for name, data in analysis.items():
        if data.get("unreachable"):
            L.append(f"## Сервер `{name}` — недоступен")
            L.append(f"> {data.get('error', 'нет соединения')}\n")
            continue
        checks = data.get("checks", [])
        bad = sum(1 for c in checks if not c.get("compliant"))
        head = "соответствует" if bad == 0 else f"несоответствий: {bad}"
        L.append(f"## Сервер `{name}` — {head}\n")
        L.append("| Проверка | Текущее | Ожидается | Итог | Severity | Комментарий |")
        L.append("|---|---|---|:---:|---|---|")
        for c in checks:
            sev = c.get("severity", "")
            L.append(
                f"| `{c.get('check', '?')}` | `{c.get('current', '')}` | `{c.get('expected', '')}` | "
                f"{_BADGE.get(bool(c.get('compliant')), 'FAIL')} | {_SEV.get(sev, sev)} | "
                f"{c.get('reason', '')} |"
            )
        L.append("")
        if remediation.get(name):
            L.append("**План ремедиации:**\n")
            for r in remediation[name]:
                L.append(f"- {_SEV.get(r.get('severity', ''), '')} `{r.get('check', '?')}`: "
                         f"`{r.get('current', '')}` -> `{r.get('expected', '')}`")
                L.append(f"  ```sql\n  {r.get('action', '-- см. стандарт')}\n  ```")
            L.append("")
    if s.get("total_findings", 0) == 0 and s.get("servers_checked"):
        L.append("Несоответствий не выявлено.")
    return "\n".join(L)
