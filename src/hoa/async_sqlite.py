"""Awaitable SQLite operations for the agent, SSE and API startup."""

from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite


class AsyncSQLite:
    def __init__(self, path: Path):
        self.path = path

    @asynccontextmanager
    async def connection(self):
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA foreign_keys=ON")
            yield db

    async def all(self, sql, args=()):
        async with self.connection() as db:
            return [dict(row) for row in await db.execute_fetchall(sql, args)]

    async def one(self, sql, args=()):
        async with self.connection() as db, db.execute(sql, args) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row is not None else None

    async def write(self, sql, args=()):
        async with self.connection() as db:
            await db.execute(sql, args)
            await db.commit()
