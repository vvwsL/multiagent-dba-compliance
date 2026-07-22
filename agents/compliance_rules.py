"""Единая таблица проверок соответствия PostgreSQL.

Один источник правды для rag (какое значение ожидается, что искать в базе знаний)
и executor (severity, как чинить). Устраняет дублирование логики между агентами и
делает вердикт `compliant` детерминированным (LLM только поясняет, а не решает).
"""
from __future__ import annotations

# check → правило проверки
CHECKS: dict[str, dict] = {
    "ssl": {
        "expected": "on",
        "severity": "high",
        "fix": "ALTER SYSTEM SET ssl = 'on';",
        "doc_query": "ssl шифрование соединений PostgreSQL требование стандарт",
    },
    "password_encryption": {
        "expected": "scram-sha-256",
        "severity": "high",
        "fix": "ALTER SYSTEM SET password_encryption = 'scram-sha-256';",
        "doc_query": "password_encryption scram-sha-256 хранение паролей стандарт",
    },
    "log_connections": {
        "expected": "on",
        "severity": "medium",
        "fix": "ALTER SYSTEM SET log_connections = 'on';",
        "doc_query": "log_connections журналирование подключений аудит",
    },
    "log_disconnections": {
        "expected": "on",
        "severity": "medium",
        "fix": "ALTER SYSTEM SET log_disconnections = 'on';",
        "doc_query": "log_disconnections журналирование отключений аудит",
    },
    "row_security": {
        "expected": "on",
        "severity": "low",
        "fix": "-- включите RLS на чувствительных таблицах: ALTER TABLE <t> ENABLE ROW LEVEL SECURITY;",
        "doc_query": "row_security RLS разграничение доступа",
    },
    "scram_iterations": {
        "expected": "4096",
        "severity": "low",
        "fix": "ALTER SYSTEM SET scram_iterations = 4096;",
        "doc_query": "scram_iterations стойкость SCRAM",
    },
}

#: имена настроек, которые снимает parser
CHECK_NAMES = list(CHECKS)

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def is_compliant(check: str, current: str) -> bool:
    rule = CHECKS.get(check)
    if rule is None:
        return True
    return str(current).strip().lower() == str(rule["expected"]).strip().lower()
