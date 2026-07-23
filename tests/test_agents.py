"""Тесты логики агентов без внешних сервисов.

Executor и rag конструируются через ``__new__`` с подставленными log/llm — так
проверяется чистая логика: сводка/вердикт/ремедиация executor'а, батч-парсинг
пояснений rag и единый рендерер отчёта.
"""
import asyncio

from agents.executor.main import ExecutorAgent
from agents.rag.main import RagAgent
from agents.report import render_markdown
from artel.envelope import Envelope
from artel.observability import get_logger


def _executor():
    ex = ExecutorAgent.__new__(ExecutorAgent)
    ex.log = get_logger(agent="test")
    return ex


def _env(analysis):
    return Envelope(job_id="j", task="execute", payload={"analysis": analysis})


async def test_executor_summary_counts_and_compliant_false():
    analysis = {
        "main": {"checks": [
            {"check": "ssl", "current": "off", "expected": "on", "compliant": False, "severity": "high"},
            {"check": "row_security", "current": "on", "expected": "on", "compliant": True, "severity": "low"},
        ]},
        "legacy": {"checks": [
            {"check": "log_connections", "current": "off", "expected": "on", "compliant": False, "severity": "medium"},
        ]},
        "ghost": {"unreachable": True, "error": "down"},
    }
    res = await _executor().handle(_env(analysis))
    s = res["summary"]
    assert s["servers_checked"] == 2
    assert s["servers_unreachable"] == 1
    assert s["total_findings"] == 2
    assert s["by_severity"] == {"high": 1, "medium": 1, "low": 0}
    assert res["compliant"] is False
    # ремедиация: только по несоответствиям, с SQL-фиксом
    assert [r["check"] for r in res["remediation"]["main"]] == ["ssl"]
    assert res["remediation"]["main"][0]["action"].startswith("ALTER SYSTEM")


async def test_executor_all_compliant_true():
    analysis = {"main": {"checks": [
        {"check": "ssl", "current": "on", "expected": "on", "compliant": True, "severity": "high"},
    ]}}
    res = await _executor().handle(_env(analysis))
    assert res["compliant"] is True
    assert res["summary"]["total_findings"] == 0


async def test_executor_unreachable_only_is_not_compliant():
    analysis = {"ghost": {"unreachable": True, "error": "x"}}
    res = await _executor().handle(_env(analysis))
    # ничего не проверили → «соответствует» выдавать нельзя
    assert res["summary"]["servers_checked"] == 0
    assert res["compliant"] is False


async def test_executor_remediation_sorted_by_severity():
    analysis = {"s": {"checks": [
        {"check": "row_security", "current": "off", "expected": "on", "compliant": False, "severity": "low"},
        {"check": "ssl", "current": "off", "expected": "on", "compliant": False, "severity": "high"},
    ]}}
    res = await _executor().handle(_env(analysis))
    assert [r["severity"] for r in res["remediation"]["s"]] == ["high", "low"]


# ── rag: батч-парсинг пояснений ──────────────────────────────────────────────
class FakeLLM:
    def __init__(self, out="", raises=False):
        self.out, self.raises, self.calls = out, raises, 0

    async def complete(self, messages, **kwargs):
        self.calls += 1
        if self.raises:
            raise RuntimeError("llm down")
        return self.out


def _rag(llm):
    r = RagAgent.__new__(RagAgent)
    r.llm = llm
    return r


def _findings():
    rule = {"expected": "on"}
    hits = [{"text": "стандарт требует"}]
    return [("ssl", "off", rule, hits), ("log_connections", "off", rule, hits)]


async def test_rag_reasons_batch_parses_known_lines():
    llm = FakeLLM("ssl: Трафик в открытом виде.\nlog_connections: Нет аудита.\nother: игнор")
    reasons = await _rag(llm)._reasons_batch(_findings())
    assert reasons["ssl"] == "Трафик в открытом виде."
    assert reasons["log_connections"] == "Нет аудита."
    assert "other" not in reasons  # неизвестная проверка отбрасывается
    assert llm.calls == 1          # один вызов на весь батч


async def test_rag_reasons_batch_empty_makes_no_llm_call():
    llm = FakeLLM("nope")
    reasons = await _rag(llm)._reasons_batch([])
    assert reasons == {}
    assert llm.calls == 0


async def test_rag_reasons_batch_llm_failure_is_graceful():
    llm = FakeLLM(raises=True)
    reasons = await _rag(llm)._reasons_batch(_findings())
    assert reasons == {}  # вердикт от LLM не зависит, шаг не падает


# ── единый рендерер отчёта ───────────────────────────────────────────────────
def test_report_render_markdown_smoke():
    summary = {"servers_checked": 1, "servers_unreachable": 1, "total_findings": 1,
               "by_severity": {"high": 1, "medium": 0, "low": 0}}
    analysis = {
        "main": {"checks": [
            {"check": "ssl", "current": "off", "expected": "on", "compliant": False,
             "severity": "high", "reason": "риск"},
        ]},
        "ghost": {"unreachable": True, "error": "down"},
    }
    remediation = {"main": [{"check": "ssl", "current": "off", "expected": "on",
                             "severity": "high", "action": "ALTER SYSTEM SET ssl='on';"}]}
    md = render_markdown(summary, analysis, remediation)
    assert "Сервер `main`" in md and "ssl" in md
    assert "недоступен" in md              # ghost отражён отдельно
    assert "ALTER SYSTEM SET ssl='on';" in md
    assert "FAIL" in md                    # статус несоответствия


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        asyncio.run(t()) if asyncio.iscoroutinefunction(t) else t()
        print(f"PASS {t.__name__}")
    print("ALL AGENT TESTS PASS")
