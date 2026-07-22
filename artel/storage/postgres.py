"""Доступ к PostgreSQL (asyncpg).

В PoC это одновременно и «управляемая» СУБД (её настройки/роли инспектирует
parser-агент), и реляционное хранилище платформы. Пул создаётся лениво.
"""
from __future__ import annotations

import os

import asyncpg

from ..observability import get_logger

log = get_logger(component="postgres")


class Postgres:
    def __init__(self, dsn: str | None = None):
        self.dsn = dsn or os.environ.get(
            "POSTGRES_DSN", "postgresql://artel:artel@postgres:5432/artel"
        )
        self._pool: asyncpg.Pool | None = None

    async def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=4)
        return self._pool

    async def execute(self, sql: str, *args) -> str:
        pool = await self.pool()
        return await pool.execute(sql, *args)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
