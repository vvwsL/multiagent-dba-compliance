"""Тесты конечного автомата координатора без внешних сервисов.

Coordinator строится через ``__new__`` с фейковыми kv/broker и заданной вручную
топологией — так проверяется чистая логика продвижения job'а (advance / skip
optional / fail), отбраковка устаревших и дублирующих ответов, и главное —
сериализация ответа и переотправки по таймауту под per-job локом (гонка).
"""
import asyncio

from artel.config import Topology, get_settings
from artel.coordinator import Coordinator, _RUNNING
from artel.envelope import Envelope, MessageType
from artel.observability import get_logger

# 3 шага; последний — optional (сбой не валит job)
TOPO = {
    "agents": {"a": {"handles": ["s1"]}, "b": {"handles": ["s2"]}, "c": {"handles": ["s3"]}},
    "flow": [
        {"task": "s1", "agent": "a"},
        {"task": "s2", "agent": "b"},
        {"task": "s3", "agent": "c", "optional": True},
    ],
}


class FakeKV:
    """Мини in-memory замена redis.asyncio (только используемые методы)."""

    def __init__(self):
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set] = {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None):
        self.kv[k] = v

    async def sadd(self, k, *vs):
        self.sets.setdefault(k, set()).update(vs)

    async def srem(self, k, *vs):
        self.sets.get(k, set()).difference_update(vs)

    async def smembers(self, k):
        return list(self.sets.get(k, set()))

    async def ping(self):
        return True


class FakeBroker:
    def __init__(self):
        self.published: list[tuple[str, Envelope]] = []

    async def publish(self, env, stream):
        self.published.append((stream, env))


def _coord() -> Coordinator:
    c = Coordinator.__new__(Coordinator)
    c.name = "coordinator"
    c.settings = get_settings()
    c.topology = Topology.model_validate(TOPO)
    c.log = get_logger(agent="test")
    c.kv = FakeKV()
    c.broker = FakeBroker()
    c._locks = {}
    return c


def _reply(job_id, task, payload=None):
    return Envelope(job_id=job_id, task=task, type=MessageType.RESULT, payload=payload or {})


def _error(job_id, task, error="boom"):
    return Envelope(job_id=job_id, task=task, type=MessageType.ERROR, error=error)


async def test_full_flow_advances_and_completes():
    c = _coord()
    jid = await c.submit({"in": 1})
    assert c.broker.published[-1][0] == "a"  # шаг s1 ушёл агенту a

    await c._on_reply(_reply(jid, "s1", {"r1": 1}))
    assert (await c._load(jid))["step"] == 1
    assert c.broker.published[-1][0] == "b"  # дальше шаг s2

    await c._on_reply(_reply(jid, "s2", {"r2": 2}))
    assert (await c._load(jid))["step"] == 2

    # optional s3 падает → skipped → job done (не failed)
    await c._on_reply(_error(jid, "s3"))
    st = await c._load(jid)
    assert st["status"] == "done"
    assert st["result"]["r1"] == 1 and st["result"]["r2"] == 2
    assert st["timeline"][2]["status"] == "skipped"
    assert jid not in await c.kv.smembers(_RUNNING)


async def test_non_optional_error_fails_job():
    c = _coord()
    jid = await c.submit({})
    await c._on_reply(_error(jid, "s1", "bad-input"))
    st = await c._load(jid)
    assert st["status"] == "failed" and st["error"] == "bad-input"
    assert st["timeline"][0]["status"] == "failed"


async def test_stale_reply_is_ignored():
    c = _coord()
    jid = await c.submit({})
    await c._on_reply(_reply(jid, "sX"))  # ответ на несуществующий/чужой шаг
    assert (await c._load(jid))["step"] == 0  # состояние не двигается


async def test_duplicate_reply_does_not_double_advance():
    c = _coord()
    jid = await c.submit({})
    e = _reply(jid, "s1")
    await c._on_reply(e)  # advance 0 -> 1
    await c._on_reply(e)  # дубль: текущий шаг уже s2, task s1 != s2 -> отбраковка
    assert (await c._load(jid))["step"] == 1


async def test_lock_serializes_reply_and_sweep():
    """Гонка: ответ и переотправка по таймауту не должны откатывать/двоить шаг."""
    c = _coord()
    jid = await c.submit({})
    st = await c._load(jid)
    st["dispatched_at"] = 0.0  # искусственно «просрочить» шаг → sweeper захочет переотправить
    await c._save(jid, st)

    await asyncio.gather(
        c._on_reply(_reply(jid, "s1")),
        c._sweep_once(),
    )
    st = await c._load(jid)
    # ровно один шаг вперёд — без отката к 0 и без перескока
    assert st["step"] == 1
    assert st["status"] == "running"


if __name__ == "__main__":
    # запуск без pytest (в образе есть рантайм-зависимости, pytest — нет)
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        asyncio.run(t())
        print(f"PASS {t.__name__}")
    print("ALL COORDINATOR TESTS PASS")
