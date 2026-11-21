"""Test doubles for the spike's unit tests. They are labelled as doubles and never stand for live evidence.

Nothing here runs gcloud, opens a database connection or reaches the network: commands go to a
recording runner, HTTP goes to in-process transports, identity tokens come from a fake minter, and
database connections come from a pool double whose census counts the connections in use.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import psycopg
from cloudspike.runner import NOT_FOUND, Outcome, not_run
from cloudspike.settings import DatabaseSettings

PROJECT = "spike-test-project"  # synthetic
PROJECT_NUMBER = "123456789012"  # synthetic
DESK_URL = "https://csci599-a4-spike-desk-abc123-uc.a.run.app"  # synthetic, in Cloud Run's URL form
GATE_URL = "https://csci599-a4-spike-gate-def456-uc.a.run.app"  # synthetic

Predicate = Callable[[tuple[str, ...]], bool]


def local_path(*parts: str) -> str:
    """A synthetic absolute local path, assembled at run time so that no file holds one."""
    return "/" + "/".join(parts)


def ok(stdout: str = "") -> Outcome:
    return Outcome(0, stdout, "")


def failed(returncode: int = 1, stderr: str = "ERROR: fake failure") -> Outcome:
    return Outcome(returncode, "", stderr)


def gcloud_missing() -> Outcome:
    """What the live runner answers for every command when gcloud is not on the PATH."""
    return not_run(NOT_FOUND, "command not found: gcloud")


def left_in_part(text: str, literal: str, at_least: int = 3) -> bool:
    """Whether the text ends with a leading part of the literal, at least `at_least` characters of
    it but not all of it: what a cut through the literal leaves behind."""
    return any(text.endswith(literal[:size]) for size in range(at_least, len(literal)))


def has(*parts: str) -> Predicate:
    """Matches a command that holds every given argument."""
    return lambda command: all(part in command for part in parts)


def starts(*prefix: str) -> Predicate:
    """Matches a command that starts with the given arguments."""
    return lambda command: command[: len(prefix)] == prefix


def exactly(expected: tuple[str, ...]) -> Predicate:
    """Matches one command exactly."""
    return lambda command: command == expected


@dataclass
class FakeRunner:
    """Records every command with its standard input; answers with the first matching rule, or an
    empty success."""

    rules: list[tuple[Predicate, Outcome]] = field(default_factory=list)
    # What the tests inspect, standard input included; kept out of repr like the live runner keeps it out of view.
    calls: list[tuple[tuple[str, ...], str | None]] = field(default_factory=list, repr=False)

    def when(self, predicate: Predicate, outcome: Outcome) -> FakeRunner:
        self.rules.append((predicate, outcome))
        return self

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        command = tuple(argv)
        self.calls.append((command, stdin))
        for predicate, outcome in self.rules:
            if predicate(command):
                return outcome
        return ok()

    def commands(self) -> list[tuple[str, ...]]:
        return [command for command, _ in self.calls]


class RaisingRunner(FakeRunner):
    """A runner double that raises the given error on one command, as a defect in the script would."""

    def __init__(self, fragment: str, error: BaseException) -> None:
        super().__init__()
        self.fragment = fragment
        self.error = error

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        if self.fragment in argv:
            raise self.error
        return super().run(argv, stdin=stdin)


def fake_minter(audience: str) -> str:
    """A fake identity token minter: the 'token' names its audience, so a fake platform can check it."""
    return f"good:{audience}"


def platform_handler(request: httpx.Request) -> httpx.Response:
    """A fake Cloud Run front end that denies unauthenticated calls: without the token minted for the
    service's URL it answers 403 itself; with it, the container answers and names its role."""
    host = request.url.host
    role = "desk" if host.startswith("csci599-a4-spike-desk-") else "gate"
    if request.headers.get("Authorization") != f"Bearer good:https://{host}":
        return httpx.Response(403, text="Forbidden")
    return httpx.Response(200, json={"edge_target": role}, headers={"x-spike-service": role})


@dataclass
class SessionTracker:
    """Counts the connections the pool doubles have checked out; the census double reports that count
    as the client sessions of `role` in the spike database, plus one server process without a role."""

    role: str
    in_use: int = 0
    census_sqlstate: str | None = None  # when set, the census fails with this SQLSTATE

    def census(self) -> list[dict[str, Any]]:
        observer = {"observer": "migrate", "observer_reads_all_stats": True}
        return [
            {**observer, "database_name": "spike", "role_name": self.role, "session_type": "client backend"}
            | {"sessions": self.in_use},
            {**observer, "database_name": "", "role_name": "", "session_type": "checkpointer", "sessions": 1},
        ]


class FakeCursor:
    """The answer of a connection double, for psycopg (fetchone, fetchall) and SQLAlchemy (scalar_one)."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    async def fetchone(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None

    async def fetchall(self) -> list[dict[str, Any]]:
        return list(self.rows)

    def scalar_one(self) -> Any:
        return next(iter(self.rows[0].values()))


class FakeConnection:
    """A connection double that answers the two queries of the hold: its backend process id and the census."""

    def __init__(self, pid: int, tracker: SessionTracker) -> None:
        self.pid = pid
        self.tracker = tracker

    async def execute(self, query: Any, params: Any = None) -> FakeCursor:
        text = str(query)
        if "pg_backend_pid" in text:
            return FakeCursor([{"pid": self.pid}])
        if "client_sessions" in text:
            if self.tracker.census_sqlstate is not None:
                raise psycopg.errors.lookup(self.tracker.census_sqlstate)("refused by the double")
            return FakeCursor(self.tracker.census())
        raise AssertionError(f"the double does not answer: {text}")


class FakePool:
    """A pool double with a fixed set of connections (distinct process ids); a checkout waits while
    every connection is in use, as a real pool at its maximum size does."""

    def __init__(self, pids: Sequence[int], tracker: SessionTracker) -> None:
        self._free = [FakeConnection(pid, tracker) for pid in pids]
        self._tracker = tracker
        self._condition: asyncio.Condition | None = None

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[FakeConnection]:
        if self._condition is None:  # created in the loop that uses it
            self._condition = asyncio.Condition()
        condition = self._condition
        async with condition:
            await condition.wait_for(lambda: bool(self._free))
            conn = self._free.pop()
        self._tracker.in_use += 1
        try:
            yield conn
        finally:
            self._tracker.in_use -= 1
            async with condition:
                self._free.append(conn)
                condition.notify()


class FakeDatabase:
    """Stands for cloudspike.database.Database: settings, a pooled connection and close()."""

    def __init__(self, settings: DatabaseSettings, pool: FakePool) -> None:
        self.settings = settings
        self.connection = pool.connection

    async def close(self) -> None:
        return None


class FakeEngine:
    """Stands for the SQLAlchemy engine of the A2A task store: connect() and dispose()."""

    def __init__(self, pool: FakePool) -> None:
        self.connect = pool.connection

    async def dispose(self) -> None:
        return None
