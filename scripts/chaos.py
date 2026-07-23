"""Демо отказоустойчивости: инъекция разных ошибок в работающий стек.

Пересоздаёт один агент с включённой инъекцией сбоев (FAIL_RATE/FAIL_MODE),
запускает job и показывает исход, затем возвращает агента в норму.

Использование:
    python scripts/chaos.py transient   # rag временно сбоит → ретраи побеждают → done
    python scripts/chaos.py permanent   # executor всегда сбоит → DLQ → job failed
    python scripts/chaos.py reset        # вернуть всех агентов в норму

Сценарий с падением агента (redispatch) — отдельно: `make kill-parser`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE = os.environ.get("ARTEL_URL", "http://localhost:8080")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSE = ["docker", "compose", "-f", "deploy/docker-compose.yml", "--env-file", "deploy/.env"]
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _recreate(agent: str, fail_rate: str, fail_mode: str = "transient") -> None:
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
    env["FAIL_RATE"] = fail_rate
    env["FAIL_MODE"] = fail_mode
    print(f"  пересоздаю {agent} с FAIL_RATE={fail_rate} FAIL_MODE={fail_mode}")
    subprocess.run(COMPOSE + ["up", "-d", "--no-deps", "--force-recreate", agent],
                   cwd=ROOT, env=env, check=True)
    time.sleep(6)  # дать агенту переподключиться к шине


def _run_job() -> dict:
    req = urllib.request.Request(BASE + "/jobs", data=b"{}",
                                 headers={"Content-Type": "application/json"})
    job_id = json.load(_opener.open(req, timeout=30))["job_id"]
    print(f"  job_id = {job_id}")
    for _ in range(90):
        time.sleep(1)
        st = json.load(_opener.open(BASE + f"/jobs/{job_id}", timeout=30))
        if st["status"] != "running":
            return st
    return {"status": "timeout"}


def scenario(kind: str) -> int:
    if kind == "reset":
        print("Возвращаю агентов в норму…")
        _recreate("rag", "0")
        _recreate("executor", "0")
        print("Готово.")
        return 0

    if kind == "transient":
        print("СЦЕНАРИЙ: транзиентные ошибки в rag → ретраи с бэкоффом должны победить")
        _recreate("rag", "0.6", "transient")
        st = _run_job()
        ok = st.get("status") == "done"
        print(f"\nИтог: {st.get('status')} — {'OK, пережили сбои (ретраи)' if ok else 'неожиданно'}")
        _recreate("rag", "0")
        return 0 if ok else 1

    if kind == "permanent":
        print("СЦЕНАРИЙ: постоянные ошибки в executor → DLQ → job должен упасть (graceful)")
        _recreate("executor", "1.0", "permanent")
        st = _run_job()
        failed = st.get("status") == "failed"
        print(f"\nИтог: {st.get('status')} — "
              f"{'OK, система не зависла, job помечен failed' if failed else 'неожиданно'}")
        print(f"  причина: {st.get('error')}")
        _recreate("executor", "0")
        return 0 if failed else 1

    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(scenario(sys.argv[1] if len(sys.argv) > 1 else ""))
