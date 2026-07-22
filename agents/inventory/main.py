"""Inventory-агент: перечисляет управляемый флот СУБД.

Первый шаг сценария. Читает список серверов из topology.yaml (`servers:`) и отдаёт
его дальше. Тривиальный агент — наглядно показывает, что новый тип агента = подкласс
`BaseAgent` + строка в YAML, без правок ядра.
"""
from __future__ import annotations

import asyncio

from artel.agent import BaseAgent
from artel.envelope import Envelope


class InventoryAgent(BaseAgent):
    handles = ["inventory"]

    async def handle(self, env: Envelope) -> dict:
        # Отдаём только имена — DSN (с паролем) не должен попадать в контекст job'а
        # и в API /jobs. Parser берёт DSN из топологии по имени.
        servers = [s.name for s in (self.topology.servers if self.topology else [])]
        self.log.info("inventory_listed", servers=servers)
        return {"servers": servers}


if __name__ == "__main__":
    asyncio.run(InventoryAgent("inventory").run())
