"""Holds one instance's connection pools at their ceiling and counts the sessions meanwhile (spike A-4).

Each holder checks out one connection and reads its backend process id. Once every holder has its
connection, the first holder runs the census on its own connection, so the count is taken while all
of them are held, by construction; then every holder returns its connection. A pool that cannot
reach its ceiling at once, for example when a holder waits for a connection that another holder
has, ends in a timeout or in the pool's own error, never in a pass. Nothing here knows a database
driver: the service passes how to connect, how to read a process id and how to count.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

from .checks import QueryError

HOLD_TIMEOUT_SECONDS = 45.0  # above the 30-second checkout timeout of both pools


@dataclass(frozen=True)
class Holder:
    source: str  # "pool" (the psycopg pool) or "task_store" (the SQLAlchemy engine of the A2A task store)
    connect: Callable[[], AbstractAsyncContextManager[Any]]
    backend_pid: Callable[[Any], Awaitable[int]]


class HoldError(Exception):
    """The pools did not reach their ceiling at once, or a holder or the census failed."""

    def __init__(self, message: str, held: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.held = held


def _cause(error: BaseException) -> str:
    if isinstance(error, QueryError):
        return f"the census failed with SQLSTATE {error.sqlstate}"
    return type(error).__name__


async def hold_and_count(
    holders: Sequence[Holder],
    census: Callable[[Any], Awaitable[list[dict[str, Any]]]],
    *,
    timeout: float = HOLD_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Holds every holder's connection at once and runs `census` on the first one meanwhile."""
    if not holders:
        raise HoldError("there is no connection to hold", [])
    held: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    all_held = asyncio.Event()
    counted = asyncio.Event()
    started = time.monotonic()

    async def hold(first: bool, holder: Holder) -> None:
        async with holder.connect() as conn:
            pid = await holder.backend_pid(conn)
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            held.append({"source": holder.source, "backend_pid": pid, "acquired_after_ms": elapsed_ms})
            if len(held) == len(holders):
                all_held.set()
            await all_held.wait()
            if first:
                rows.extend(await census(conn))
                counted.set()
            await counted.wait()

    try:
        async with asyncio.timeout(timeout), asyncio.TaskGroup() as group:
            for index, holder in enumerate(holders):
                group.create_task(hold(index == 0, holder))
    except TimeoutError:
        message = f"the pools did not reach their ceiling at once within {timeout:g} s"
        raise HoldError(message, list(held)) from None
    except ExceptionGroup as failures:
        causes = ", ".join(sorted({_cause(error) for error in failures.exceptions}))
        raise HoldError(f"a holder failed: {causes}", list(held)) from None
    return {
        "held": held,
        "distinct_backend_pids": len({entry["backend_pid"] for entry in held}),
        "census_taken_while_all_held": True,
        "census": rows,
        "seconds": round(time.monotonic() - started, 3),
    }
