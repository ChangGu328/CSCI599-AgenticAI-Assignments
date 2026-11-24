"""The desk-like and gate-like services of the spikes: one image, the role set by SPIKE_ROLE.

Both roles serve the health endpoint names.HEALTH_PATH, /health (revision, process, uptime, pool
ceiling; Cloud Run's front end answers /healthz itself), the tick endpoint of the scheduler edges
and the A-4 database checks as their own database role, including the hold of their pools at the
ceiling with the connection census taken on a held connection. desk's database checks also try a
connection as desk_rw to every database on which it holds CONNECT. desk also serves the resume
endpoint of the gate-to-desk edge and runs the A2A client of spike A-1. gate serves the A2A server
of spike A-1, makes the gate-to-desk calls of spike A-8 and reads an A2A task row. Every response
names the serving role, revision and process in headers, so that a probe can tell a container's
answer from the platform's and one revision from another. A service starts without its database
and reports what is missing (degrade and report).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any

import httpx
import psycopg
import uvicorn
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore, TaskStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import names
from .a2a_link.capture import WireCapture
from .a2a_link.client import SCENARIOS, run_scenario
from .a2a_link.server import REQUEST_BASE, TASK_ROW_SQL, TASK_TABLE, a2a_routes, database_task_store
from .database import Database, task_store_engine
from .db_roles.checks import (
    ConnectionAttempt,
    PsycopgSession,
    QueryError,
    attempt_connection,
    checkpointer_report,
    connection_census,
    database_report,
)
from .db_roles.hold import HOLD_TIMEOUT_SECONDS, Holder, HoldError, hold_and_count
from .edge_identity.calls import GATE_TO_DESK, Minter, exercise, metadata_minter
from .evidence import utc_now
from .settings import ServiceSettings, is_service_url

PROCESS_ID = uuid.uuid4().hex[:12]
PROCESS_STARTED = time.monotonic()
PROCESS_STARTED_UTC = utc_now()
ORDINAL_KEY = "spike.request_ordinal"
MAX_EDGE_CALLS = 50

HttpFactory = Callable[[Mapping[str, str], Mapping[str, list[Callable[..., Any]]]], httpx.AsyncClient]


def default_http_client(
    headers: Mapping[str, str], event_hooks: Mapping[str, list[Callable[..., Any]]]
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers=dict(headers), event_hooks={key: list(hooks) for key, hooks in event_hooks.items()}, timeout=60.0
    )


@dataclass
class Dependencies:
    """What the endpoints use; tests pass fakes, Cloud Run builds the real ones from the settings."""

    database: Database | None = None
    task_store_engine: AsyncEngine | None = None
    task_store: TaskStore | None = None
    minter: Minter = metadata_minter
    http_factory: HttpFactory = default_http_client
    handlers: list[DefaultRequestHandler] = field(default_factory=list)
    hold_timeout: float = HOLD_TIMEOUT_SECONDS
    # desk only: tries a connection as its role to a named database (spike A-4's rights check).
    attempt: ConnectionAttempt | None = None

    @classmethod
    def from_settings(cls, settings: ServiceSettings) -> Dependencies:
        if settings.database is None:
            return cls()  # create_app gives gate an in-memory task store, which the health endpoint names
        dependencies = cls(database=Database(settings.database))
        if settings.role == "desk":
            dependencies.attempt = functools.partial(attempt_connection, settings.database)
        if settings.role == "gate":
            engine = task_store_engine(settings.database, pool_size=max(1, settings.database.task_store_pool))
            dependencies.task_store_engine = engine
            dependencies.task_store = database_task_store(engine)
        return dependencies

    async def close(self) -> None:
        for handler in self.handlers:
            await handler.aclose()
        if self.database is not None:
            await self.database.close()
        if self.task_store_engine is not None:
            await self.task_store_engine.dispose()


class SpikeHeaders:
    """Pure ASGI middleware: names the role, revision and process on every response, numbers the
    requests of this process and keeps the request's public base URL for the agent card."""

    def __init__(self, app: ASGIApp, settings: ServiceSettings) -> None:
        self.app = app
        self.settings = settings
        self.requests = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        scope[ORDINAL_KEY] = self.requests
        self.requests += 1
        base = REQUEST_BASE.set(base_url(scope))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.append("x-spike-service", self.settings.role or "unknown")
                headers.append("x-spike-revision", self.settings.revision)
                headers.append("x-spike-process", PROCESS_ID)
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            REQUEST_BASE.reset(base)


def base_url(scope: Scope) -> str:
    """The URL the caller reached, from the Host and X-Forwarded-Proto headers (Cloud Run sets both)."""
    headers = {key.decode("latin-1").lower(): value.decode("latin-1") for key, value in scope.get("headers", [])}
    host = headers.get("host", "")
    scheme = headers.get("x-forwarded-proto", scope.get("scheme", "http"))
    return f"{scheme}://{host}" if host else ""


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def _psycopg_backend_pid(conn: Any) -> int:
    cursor = await conn.execute("SELECT pg_backend_pid() AS pid")
    row = await cursor.fetchone()
    return int(row["pid"]) if row else 0


async def _sqlalchemy_backend_pid(conn: Any) -> int:
    result = await conn.execute(text("SELECT pg_backend_pid()"))
    return int(result.scalar_one())


async def _census_on(conn: Any) -> list[dict[str, Any]]:
    return await connection_census(PsycopgSession(conn))


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class Endpoints:
    def __init__(self, settings: ServiceSettings, dependencies: Dependencies) -> None:
        self.settings = settings
        self.deps = dependencies

    async def health(self, request: Request) -> JSONResponse:
        database = self.settings.database
        store = self.deps.task_store
        return JSONResponse(
            {
                "service": self.settings.service,
                "role": self.settings.role or "unknown",
                "revision": self.settings.revision,
                "process": PROCESS_ID,
                "process_started_at_utc": PROCESS_STARTED_UTC,
                "uptime_seconds": round(time.monotonic() - PROCESS_STARTED, 3),
                "requests_before": request.scope.get(ORDINAL_KEY),
                "database": "configured" if database else "not configured",
                "pool_ceiling": database.per_instance_ceiling if database else 0,
                "task_store": type(store).__name__ if store is not None else None,
                "a2a_sdk_version": metadata.version("a2a-sdk"),
                "problems": list(self.settings.problems),
            }
        )

    async def edge_target(self, request: Request) -> JSONResponse:
        """The target of a service edge: reached only with an accepted identity token."""
        return JSONResponse({"edge_target": self.settings.role, "path": request.url.path, "accepted": True})

    async def database_checks(self, request: Request) -> JSONResponse:
        database = self.deps.database
        if database is None:
            return _error(503, "the database is not configured")
        started = time.perf_counter()
        try:
            async with database.connection() as conn:
                connection_ms = round((time.perf_counter() - started) * 1000, 1)
                # On desk, also one connection attempt as desk_rw per database on which it holds CONNECT.
                report = await database_report(PsycopgSession(conn), attempt=self.deps.attempt)
                if self.settings.role == "desk":
                    report["checkpointer"] = await checkpointer_report(conn)
        except (psycopg.Error, OSError) as error:
            return _error(503, f"database unavailable: {type(error).__name__}")
        # On the first request of a fresh process this includes opening the pool (the cold path).
        report["connection_ms"] = connection_ms
        report["pool_ceiling"] = database.settings.per_instance_ceiling
        return JSONResponse(report)

    async def hold_connections(self, request: Request) -> JSONResponse:
        """Holds this instance's pools at their ceiling, each connection reporting its backend process
        id, and runs the connection census on one of the held connections while all are held
        (spike A-4). A pool that cannot reach its ceiling at once answers 503."""
        database = self.deps.database
        if database is None:
            return _error(503, "the database is not configured")
        holders = [Holder("pool", database.connection, _psycopg_backend_pid) for _ in range(database.settings.pool_max)]
        engine = self.deps.task_store_engine
        if engine is not None:
            holders += [
                Holder("task_store", engine.connect, _sqlalchemy_backend_pid)
                for _ in range(database.settings.task_store_pool)
            ]
        configured = {
            "pooled": database.settings.pool_max,
            "task_store": database.settings.task_store_pool,
            "ceiling": database.settings.per_instance_ceiling,
        }
        try:
            result = await hold_and_count(holders, _census_on, timeout=self.deps.hold_timeout)
        except HoldError as error:
            body = {"role": self.settings.role, "error": str(error), "held": error.held, "configured": configured}
            return JSONResponse(body, status_code=503)
        return JSONResponse({"role": self.settings.role, "at_utc": utc_now(), "configured": configured, **result})

    async def connections(self, request: Request) -> JSONResponse:
        """The connection census alone, through the census function."""
        database = self.deps.database
        if database is None:
            return _error(503, "the database is not configured")
        try:
            async with database.connection() as conn:
                census = await connection_census(PsycopgSession(conn))
        except QueryError as error:
            return _error(503, f"the query failed with SQLSTATE {error.sqlstate}")
        except (psycopg.Error, OSError) as error:
            return _error(503, f"database unavailable: {type(error).__name__}")
        return JSONResponse({"observed_by": self.settings.role, "at_utc": utc_now(), "census": census})

    async def a2a_scenario(self, request: Request) -> JSONResponse:
        """desk: one A2A scenario of spike A-1 against gate, with desk's identity token."""
        body = await _json_body(request)
        scenario = str(body.get("scenario", ""))
        gate_url = str(body.get("gate_url", "")).rstrip("/")
        if scenario not in SCENARIOS:
            return _error(400, f"scenario must be one of: {', '.join(SCENARIOS)}")
        if not is_service_url(gate_url, names.GATE):
            return _error(400, "gate_url is not a URL of the gate service")
        try:
            token = await asyncio.to_thread(self.deps.minter, gate_url)
        except Exception as error:  # reported to the probe instead of a stack trace
            return _error(503, f"no identity token: {type(error).__name__}")
        capture = WireCapture()
        async with self.deps.http_factory({"Authorization": f"Bearer {token}"}, capture.hooks()) as http:
            result = await run_scenario(
                scenario,
                gate_url,
                http,
                capture,
                task_id=str(body.get("task_id", "")),
                context_id=str(body.get("context_id", "")),
            )
        return JSONResponse(result.as_dict())

    async def edge_calls(self, request: Request) -> JSONResponse:
        """gate: the gate-to-desk edge of spike A-8, called with and without gate's identity token."""
        body = await _json_body(request)
        target = str(body.get("target_url", "")).rstrip("/")
        calls = body.get("calls", 10)
        if not is_service_url(target, names.DESK):
            return _error(400, "target_url is not a URL of the desk service")
        if not isinstance(calls, int) or not 1 <= calls <= MAX_EDGE_CALLS:
            return _error(400, f"calls must be an integer from 1 to {MAX_EDGE_CALLS}")
        async with self.deps.http_factory({}, {}) as http:
            summary = await exercise(http, GATE_TO_DESK, target, calls, self.deps.minter)
        return JSONResponse(summary)

    async def task_row(self, request: Request) -> JSONResponse:
        """gate: the database row of an A2A task, read as gate_rw (spike A-1)."""
        database = self.deps.database
        task_id = request.query_params.get("task_id", "")
        if not task_id or len(task_id) > 64:
            return _error(400, "task_id is required")
        if database is None:
            return _error(503, "the database is not configured")
        try:
            async with database.connection() as conn:
                rows = await PsycopgSession(conn).rows(TASK_ROW_SQL, (task_id,))
        except QueryError as error:
            return _error(503, f"the query failed with SQLSTATE {error.sqlstate}")
        except (psycopg.Error, OSError) as error:
            return _error(503, f"database unavailable: {type(error).__name__}")
        store = self.deps.task_store
        return JSONResponse(
            {
                "found": bool(rows),
                **(rows[0] if rows else {}),
                "table": f"vendor.{TASK_TABLE}",
                "store": type(store).__name__ if store is not None else None,
            }
        )


def create_app(settings: ServiceSettings | None = None, dependencies: Dependencies | None = None) -> Starlette:
    config = settings or ServiceSettings.from_env()
    deps = dependencies or Dependencies.from_settings(config)
    endpoints = Endpoints(config, deps)
    routes: list[BaseRoute] = [
        Route(names.HEALTH_PATH, endpoints.health, methods=["GET"]),
        Route("/edge/tick", endpoints.edge_target, methods=["POST"]),
        Route("/probe/database", endpoints.database_checks, methods=["POST"]),
        Route("/probe/db-hold", endpoints.hold_connections, methods=["POST"]),
        Route("/probe/db-connections", endpoints.connections, methods=["GET"]),
    ]
    if config.role == "desk":
        routes += [
            Route("/edge/resume", endpoints.edge_target, methods=["POST"]),
            Route("/probe/a2a", endpoints.a2a_scenario, methods=["POST"]),
        ]
    elif config.role == "gate":
        if deps.task_store is None:
            deps.task_store = InMemoryTaskStore()  # named by the health endpoint; the A-1 gate fails on it
        a2a, handler = a2a_routes(deps.task_store)
        deps.handlers.append(handler)
        routes += [
            Route("/probe/edge-calls", endpoints.edge_calls, methods=["POST"]),
            Route("/probe/task-row", endpoints.task_row, methods=["GET"]),
            *a2a,
        ]

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await deps.close()

    return Starlette(routes=routes, middleware=[Middleware(SpikeHeaders, settings=config)], lifespan=lifespan)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    raw_port = os.environ.get("PORT", "8080")
    uvicorn.run(
        create_app(),
        host="0.0.0.0",
        port=int(raw_port) if raw_port.isdigit() else 8080,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_level="info",
    )


if __name__ == "__main__":
    main()
