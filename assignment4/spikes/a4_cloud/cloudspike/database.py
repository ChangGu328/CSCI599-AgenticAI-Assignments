"""Database access of the services: a psycopg pool and, on gate, the engine of the A2A task store.

Both open lazily, on first use, so that a service starts and answers its health endpoint without its
database. Their ceilings come from the settings; spike A-4 budgets them against max_connections.
No connection string is built: the password travels as a keyword argument only.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from . import names
from .settings import TASK_STORE_SEARCH_PATH, DatabaseSettings

CONNECT_TIMEOUT_SECONDS = 10


def connect_kwargs(
    db: DatabaseSettings, *, dbname: str | None = None, search_path: str | None = None
) -> dict[str, Any]:
    """Keyword arguments for psycopg.connect."""
    return {
        "host": db.host,
        "port": db.port,
        "dbname": dbname or db.name,
        "user": db.user,
        "password": db.password,
        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
        "application_name": f"{names.PREFIX}-{db.user}",
        "options": f"-c search_path={search_path or db.search_path}",
    }


class Database:
    """A psycopg connection pool opened on first use."""

    def __init__(self, settings: DatabaseSettings) -> None:
        self.settings = settings
        self._pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
            connection_class=AsyncConnection[DictRow],
            kwargs={**connect_kwargs(settings), "autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
            min_size=1,
            max_size=settings.pool_max,
            open=False,
            timeout=30,
            max_lifetime=1800,
            max_idle=300,
            # Request-based billing throttles the CPU between requests, so an idle connection can
            # be dead when a request arrives; the check replaces it at checkout.
            check=AsyncConnectionPool.check_connection,
            name=f"{settings.user}-pool",
        )
        self._opened = False
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConnection[DictRow]]:
        """A pooled connection; waits up to the pool timeout (30 s), then raises PoolTimeout."""
        if not self._opened:
            async with self._lock:
                if not self._opened:
                    await self._pool.open()  # starts the pool's workers; connecting happens in the background
                    self._opened = True
        async with self._pool.connection() as conn:
            yield conn

    async def close(self) -> None:
        if self._opened:
            await self._pool.close()
            self._opened = False


def task_store_engine(db: DatabaseSettings, *, pool_size: int) -> AsyncEngine:
    """The SQLAlchemy engine (asyncpg) of the A2A task store, with the vendor schema on its path."""
    location: dict[str, Any] = {"query": {"host": db.host}} if db.uses_socket else {"host": db.host, "port": db.port}
    url = URL.create("postgresql+asyncpg", username=db.user, password=db.password, database=db.name, **location)
    return create_async_engine(
        url,
        pool_size=pool_size,
        max_overflow=0,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args={
            "timeout": CONNECT_TIMEOUT_SECONDS,
            "server_settings": {
                "search_path": TASK_STORE_SEARCH_PATH,
                "application_name": f"{names.PREFIX}-{db.user}-tasks",
            },
        },
    )
