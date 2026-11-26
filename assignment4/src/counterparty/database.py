"""The asynchronous database engine of counterparty, as the role vendor_rw (ADR 0091).

One SQLAlchemy engine on asyncpg serves the SDK's database task store, the message-id store, the vendor
records, the frame capture and the vendor agents' trace. The engine is created lazily by SQLAlchemy: no
connection is opened at start, so a missing or refused database leaves the service running, and every
request that needs it degrades on its own (plan Section 5, failure handling). Each connection sets a
statement timeout and a lock timeout, so a hung database answers like a refused one.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

CONNECT_TIMEOUT_SECONDS = 5
STATEMENT_TIMEOUT_MS = 10_000
LOCK_TIMEOUT_MS = 15_000
POOL_SIZE = 8
APPLICATION_NAME = "csci599-a4-counterparty"
SEARCH_PATH = "vendor"


def engine_url(user: str, password: str, name: str, host: str, port: int) -> URL:
    """The asyncpg URL; a host that is a directory path (the Cloud SQL socket) goes into the query."""
    if host.startswith("/"):
        return URL.create("postgresql+asyncpg", username=user, password=password, database=name, query={"host": host})
    return URL.create("postgresql+asyncpg", username=user, password=password, host=host, port=port, database=name)


def make_engine(user: str, password: str, name: str, host: str, port: int) -> AsyncEngine:
    connect_args: dict[str, Any] = {
        "timeout": CONNECT_TIMEOUT_SECONDS,
        "server_settings": {
            "application_name": APPLICATION_NAME,
            "statement_timeout": str(STATEMENT_TIMEOUT_MS),
            "lock_timeout": str(LOCK_TIMEOUT_MS),
            # The SDK's task store names its table without a schema: vendor.a2a_tasks is found here.
            "search_path": SEARCH_PATH,
        },
    }
    return create_async_engine(
        engine_url(user, password, name, host, port),
        pool_size=POOL_SIZE,
        max_overflow=8,
        pool_pre_ping=True,
        pool_timeout=CONNECT_TIMEOUT_SECONDS,
        connect_args=connect_args,
    )
