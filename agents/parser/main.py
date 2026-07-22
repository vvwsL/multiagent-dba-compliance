"""Parser-агент: снимает слепок конфигурации и ролей по всему флоту СУБД.

Для каждого сервера из inventory подключается по его DSN и собирает значения
ключевых настроек (`pg_settings`) и список ролей. Недоступный сервер не роняет
шаг — он попадает в результат как `{unreachable: true, error}` (graceful
dependency-down). Ничего не оценивает сам — только структурирует факты.
"""
from __future__ import annotations

import asyncio

import asyncpg

from agents.compliance_rules import CHECK_NAMES
from artel.agent import BaseAgent
from artel.envelope import Envelope

CONNECT_TIMEOUT = 5


class ParserAgent(BaseAgent):
    handles = ["parse"]

    async def handle(self, env: Envelope) -> dict:
        names = env.payload.get("servers") or []
        # DSN берём из топологии по имени — он не приходит по шине (не светим пароль).
        fleet = {s.name: s.dsn for s in (self.topology.servers if self.topology else [])}
        targets = [(n, fleet[n]) for n in names if n in fleet]

        # Серверы опрашиваем параллельно — медленный/недоступный не тормозит остальные.
        results = await asyncio.gather(*(self._snapshot_safe(n, d) for n, d in targets))
        per_server = {name: res for (name, _), res in zip(targets, results)}

        ok = [n for n, v in per_server.items() if not v.get("unreachable")]
        self.log.info("fleet_parsed", ok=ok, total=len(per_server))
        return {"per_server": per_server}

    async def _snapshot_safe(self, name: str, dsn: str) -> dict:
        try:
            return await self._snapshot(dsn)
        except Exception as exc:  # noqa: BLE001 — недоступный сервер не валит шаг
            self.log.warning("server_unreachable", server=name, error=str(exc))
            return {"unreachable": True, "error": str(exc)}

    async def _snapshot(self, dsn: str) -> dict:
        conn = await asyncpg.connect(dsn, timeout=CONNECT_TIMEOUT)
        try:
            rows = await conn.fetch(
                "SELECT name, setting FROM pg_settings WHERE name = ANY($1::text[])",
                CHECK_NAMES,
            )
            settings = {r["name"]: r["setting"] for r in rows}
            roles = await conn.fetch(
                "SELECT rolname AS name, rolsuper AS superuser, rolcanlogin AS can_login "
                "FROM pg_roles ORDER BY rolname"
            )
            return {
                "settings": settings,
                "roles": [dict(r) for r in roles],
            }
        finally:
            await conn.close()


if __name__ == "__main__":
    asyncio.run(ParserAgent("parser").run())
