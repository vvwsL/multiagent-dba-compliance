"""RAG-агент: сверяет факты по каждому серверу флота с базой знаний стандартов.

При старте индексирует markdown-стандарты в Qdrant. На запрос по каждому серверу
и каждой проверке: достаёт релевантные цитаты, **детерминированно** вычисляет
`compliant` (текущее == ожидаемое из compliance_rules), а LLM формирует лишь
краткое человекочитаемое пояснение для несоответствий (grounded в цитатах).
Так вердикт не зависит от «фантазии» модели, а отчёт остаётся чистым.
"""
from __future__ import annotations

import asyncio
import glob
import hashlib
import os
import re

from agents.compliance_rules import CHECKS, is_compliant
from artel.agent import BaseAgent
from artel.envelope import Envelope
from artel.llm import Message

KB_DIR = os.environ.get("KB_DIR", "/app/examples/kb")
TOP_K = int(os.environ.get("RAG_TOP_K", "3"))


def _chunk(text: str) -> list[str]:
    blocks = re.split(r"\n(?=#{1,6}\s)", text)
    chunks: list[str] = []
    for b in blocks:
        b = b.strip()
        if len(b) <= 800:
            if b:
                chunks.append(b)
        else:
            chunks.extend(p.strip() for p in b.split("\n\n") if p.strip())
    return chunks


class RagAgent(BaseAgent):
    handles = ["retrieve"]

    async def on_start(self) -> None:
        await self._index_kb()

    async def _index_kb(self) -> None:
        docs = []
        for path in sorted(glob.glob(os.path.join(KB_DIR, "*.md"))):
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            source = os.path.basename(path)
            for i, chunk in enumerate(_chunk(content)):
                uid = int(hashlib.sha256(f"{source}:{i}".encode()).hexdigest()[:12], 16)
                docs.append({"id": uid, "text": chunk, "source": source, "chunk": i})
        if docs:
            n = await self.qdrant.upsert(docs)
            self.log.info("kb_indexed", chunks=n)

    async def handle(self, env: Envelope) -> dict:
        per_server = env.payload.get("per_server", {})

        async def one(name: str, facts: dict) -> tuple[str, dict]:
            if facts.get("unreachable"):
                return name, {"unreachable": True, "error": facts.get("error")}
            return name, {"checks": await self._analyze(facts)}

        # серверы флота анализируем параллельно
        results = await asyncio.gather(*(one(n, f) for n, f in per_server.items()))
        analysis = dict(results)
        self.log.info("fleet_analyzed", servers=list(analysis))
        return {"analysis": analysis}

    async def _analyze(self, facts: dict) -> list[dict]:
        settings = facts.get("settings", {})
        # 1. детерминированный вердикт по всем проверкам
        rows = [(check, rule, settings.get(check, "<нет данных>"),
                 is_compliant(check, settings.get(check, "<нет данных>")))
                for check, rule in CHECKS.items()]

        # 2. цитаты для несоответствий — поиски по базе знаний параллельно
        bad = [(check, rule, current) for check, rule, current, ok in rows if not ok]
        hits_list = await asyncio.gather(
            *(self.qdrant.search(rule["doc_query"], TOP_K) for _, rule, _ in bad)
        ) if bad else []
        hits_by_check = {check: hits for (check, _, _), hits in zip(bad, hits_list)}

        # 3. ОДИН LLM-вызов на все несоответствия сервера (а не по одному на каждое)
        reasons = await self._reasons_batch(
            [(check, current, rule, hits_by_check[check]) for check, rule, current in bad]
        )

        items: list[dict] = []
        for check, rule, current, ok in rows:
            if ok:
                reason, citations = "Соответствует стандарту.", []
            else:
                hits = hits_by_check.get(check, [])
                citations = [{"source": h["source"], "score": round(h["score"], 3)} for h in hits]
                reason = reasons.get(check, "Не соответствует стандарту.")
            items.append({
                "check": check,
                "current": current,
                "expected": rule["expected"],
                "compliant": ok,
                "severity": rule["severity"],
                "reason": reason,
                "citations": citations,
            })

        # ролевая модель: минимум суперпользователей (вердикт детерминированный, без LLM)
        roles = facts.get("roles", [])
        supers = [r["name"] for r in roles if r.get("superuser")]
        items.append({
            "check": "role_model.superusers",
            "current": ", ".join(supers) or "нет",
            "expected": "<= 1 (только техническая роль)",
            "compliant": len(supers) <= 1,
            "severity": "high",
            "reason": ("Лишние суперпользователи — нарушение наименьших привилегий."
                       if len(supers) > 1 else "В норме."),
            "citations": [{"source": "role_model.md", "score": 1.0}],
        })
        return items

    async def _reasons_batch(self, findings: list[tuple]) -> dict[str, str]:
        """Одним запросом получить пояснения по всем несоответствиям сервера.

        Возвращает {имя_проверки: одно предложение}. Пояснение необязательно —
        при сбое/mock/непарсимом ответе вызывающий подставит дефолт. Вердикт уже
        посчитан детерминированно и от LLM не зависит.
        """
        if not findings:
            return {}
        blocks = []
        for check, current, rule, hits in findings:
            ctx = " ".join(h["text"] for h in hits)[:500]
            blocks.append(f"- {check}: текущее={current}, ожидается={rule['expected']}. "
                          f"Стандарт: {ctx}")
        prompt = (
            "Для каждой проверки СУБД ниже дай ОДНО предложение — чем грозит несоответствие, "
            "опираясь на «Стандарт». Формат строго: `имя_проверки: предложение`, "
            "по одной строке на проверку.\n\n" + "\n".join(blocks)
        )
        try:
            out = await self.llm.complete([
                Message("system", "Ты аудитор безопасности PostgreSQL. Кратко, по строке на проверку."),
                Message("user", prompt),
            ])
        except Exception:  # noqa: BLE001 — пояснение необязательно
            return {}

        known = {check for check, *_ in findings}
        reasons: dict[str, str] = {}
        for line in (out or "").splitlines():
            name, sep, text = line.partition(":")
            if not sep:
                continue
            name = name.strip().lstrip("-*`0123456789. ").strip()
            text = text.strip()
            if name in known and text:
                reasons[name] = text
        return reasons


if __name__ == "__main__":
    asyncio.run(RagAgent("rag").run())
