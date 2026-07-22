"""Юнит-тесты ядра, не требующие внешних сервисов (Redis/Qdrant/Postgres/сети).

Проверяют протокол, разбор конфигурации, оффлайн-эмбеддинги и mock-LLM.
"""
import pytest

from artel.config import Topology, _expand
from artel.envelope import Envelope, MessageType
from artel.llm import Message, make_llm
from artel.storage.embeddings import HashingEmbedder


def test_envelope_reply_preserves_trace_and_job():
    task = Envelope(task="parse", trace_id="T1", job_id="J1", reply_to="coordinator")
    result = task.reply(sender="parser", payload={"ok": True})
    assert result.trace_id == "T1"
    assert result.job_id == "J1"
    assert result.type == MessageType.RESULT
    assert result.payload == {"ok": True}


def test_envelope_roundtrip_json():
    env = Envelope(task="x", payload={"a": [1, 2, 3]})
    assert Envelope.model_validate_json(env.model_dump_json()) == env


def test_config_env_expansion(monkeypatch):
    monkeypatch.setenv("FOO", "bar")
    assert _expand("${FOO}") == "bar"
    assert _expand("${MISSING:-def}") == "def"
    assert _expand({"k": ["${FOO}"]}) == {"k": ["bar"]}


def test_topology_topic_for_task():
    topo = Topology.model_validate({
        "agents": {"parser": {"handles": ["parse"]}, "rag": {"handles": ["retrieve"]}},
        "flow": [{"task": "parse", "agent": "parser"}, {"task": "retrieve", "agent": "rag"}],
    })
    assert topo.topic_for_task("parse") == "parser"
    assert topo.topic_for_task("retrieve") == "rag"
    with pytest.raises(KeyError):
        topo.topic_for_task("nope")


def test_hashing_embedder_is_deterministic_and_normalized():
    emb = HashingEmbedder(dim=64)
    a1 = emb.embed(["ssl требование стандарт"])[0]
    a2 = emb.embed(["ssl требование стандарт"])[0]
    assert a1 == a2
    norm = sum(x * x for x in a1) ** 0.5
    assert abs(norm - 1.0) < 1e-6


async def test_mock_llm_is_offline_default_and_uses_context():
    llm = make_llm()  # LLM_PROVIDER не задан → mock, работает без ключей/сети
    assert llm.name == "mock"
    out = await llm.complete([Message("user", "FACTS: ssl=off\nCONTEXT: ssl must be on")])
    assert "mock-LLM" in out


def test_topology_parses_server_fleet():
    from artel.config import Topology

    topo = Topology.model_validate({
        "servers": [{"name": "main", "dsn": "postgresql://x@a:5432/d"},
                    {"name": "ghost", "dsn": "postgresql://x@z:5432/d"}],
        "agents": {"parser": {"handles": ["parse"]}},
        "flow": [{"task": "parse", "agent": "parser"}],
    })
    assert [s.name for s in topo.servers] == ["main", "ghost"]


def test_compliance_rules_verdict_is_deterministic():
    from agents.compliance_rules import CHECK_NAMES, is_compliant

    assert "ssl" in CHECK_NAMES
    assert is_compliant("ssl", "on") is True
    assert is_compliant("ssl", "off") is False
    assert is_compliant("password_encryption", "scram-sha-256") is True
    assert is_compliant("password_encryption", "md5") is False
    assert is_compliant("unknown_check", "whatever") is True  # неизвестное не блокирует
