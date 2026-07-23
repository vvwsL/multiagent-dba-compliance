"""Клиент демо: отправляет job координатору и печатает итоговый отчёт.

Из внешних зависимостей — только стандартная библиотека (urllib) плюс общий
рендерер отчёта из этого же репозитория (`agents/report.py`, тоже без сторонних
пакетов). Запускать из корня репозитория. Адрес координатора берётся из ARTEL_URL.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

# корень репозитория в конец path (append, не insert(0) — не затеняем stdlib),
# чтобы импортировать общий рендерер отчёта
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.report import render_markdown  # noqa: E402

# на Windows консоль по умолчанию cp1251 — переключаем на utf-8, иначе печать
# кириллического отчёта и стрелок падает с UnicodeEncodeError
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE = os.environ.get("ARTEL_URL", "http://localhost:8080")

# игнорируем системный HTTP_PROXY: координатор локальный, ходить к нему через
# прокси (частый случай с VPN на 127.0.0.1) не нужно и приводит к отказу
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    with _opener.open(req, timeout=30) as r:
        return json.load(r)


def _get(path: str) -> dict:
    with _opener.open(BASE + path, timeout=30) as r:
        return json.load(r)


def main() -> int:
    print(f"→ Отправляю job аудита флота на {BASE}")
    job = _post("/jobs", {"input": {}})
    job_id = job["job_id"]
    print(f"  job_id = {job_id}")

    for _ in range(90):
        time.sleep(1)
        state = _get(f"/jobs/{job_id}")
        if state["status"] != "running":
            break
        print(f"  … шаг {state['step']}")
    else:
        print("Таймаут ожидания результата")
        return 1

    print(f"\nСтатус: {state['status']}")
    if state["status"] == "failed":
        print("Ошибка:", state.get("error"))
        return 1

    result = state["result"] or {}
    summary = result.get("summary", {})
    if summary:
        sev = summary.get("by_severity", {})
        print(f"Серверов проверено: {summary.get('servers_checked')}, "
              f"недоступно: {summary.get('servers_unreachable')}, "
              f"несоответствий: {summary.get('total_findings')} "
              f"(high {sev.get('high',0)} / med {sev.get('medium',0)} / low {sev.get('low',0)})")
    print("\n" + "=" * 70)
    print(render_markdown(summary, result.get("analysis", {}), result.get("remediation", {})))
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
