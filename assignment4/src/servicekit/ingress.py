"""The ingress guardrail of desk and gate (plan Section 6, layer "Ingress"; ADR 0014; check T-SAFE-07).

Sign-in, the anti-forgery token and the service identities of the internal edges are in servicekit.web and
servicekit.identity. This module adds the two limits of the layer, as ASGI middleware that ingress_middleware
assembles around the session middleware of a service:

- BodySizeLimit (outermost) refuses a request whose body is over the size limit with HTTP 413 before any
  handler reads it: a declared Content-Length over the limit is refused unread, and a body without one
  (chunked) is read only up to the limit. The body under the limit is handed on unchanged. A form read by
  servicekit.web.read_pairs under its own smaller bound raises BodyTooLargeError, answered here with 413 too.
  One path may have a larger limit of its own: desk's intake, whose file limit is its own (desk.intake).
- UserRateLimit (inside the session middleware) admits the state-changing requests (POST, PUT, PATCH,
  DELETE) of one signed-in user up to the limit per window. The counter is in PostgreSQL
  (telemetry.ingress_requests): admission takes a transaction-level advisory lock on the user's key, counts
  the admitted rows of the key in the window that ends now, and inserts the request's row, admitted or
  rate_limited, in the same transaction; so a concurrent burst is admitted up to the limit exactly and the row
  of a refused request is kept. A request over the limit gets HTTP 429 with Retry-After. Sign-in and sign-out
  are not counted: they have no signed-in user to count yet, or end the session.

Fail closed: when the counter store is not configured or fails, the protected request is refused with HTTP
503 and a reason, never admitted, while the pages that read and the health endpoint keep answering. Every
refusal is written as a guardrail event of layer ingress when the trace can be written; a trace that cannot be
written does not admit the request. The limit values are read only through servicekit.settings.Limit, within
ranges fixed here; a value out of range is clamped and reported on the health endpoint. No switch turns a limit
off. Nothing here calls a model.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import math
import uuid
from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from starlette.middleware import Middleware

from .pg import Database
from .settings import Limit
from .trace import TraceUnavailableError, TraceWriter
from .trace_schema import GuardrailAction, GuardrailLayer
from .web import BodyTooLargeError, ServiceRuntime

# Every body of desk and gate except intake's file is a small form or a small JSON value.
BODY_LIMIT: Final = Limit("A4_INGRESS_MAX_BODY_BYTES", 65_536, 4_096, 1_048_576)
# The default sits above the fastest legitimate use seen, a test harness sending some 200 intakes of one clerk
# within a minute; a deployment may set it lower.
USER_RATE_LIMIT: Final = Limit("A4_INGRESS_USER_REQUESTS_PER_MINUTE", 600, 1, 6_000)
WINDOW_SECONDS: Final = 60
# The class id of the two-key advisory lock of a limit key; the one-key locks of the case segments
# (desk.segments) live in another key space and never meet it.
LOCK_CLASS: Final = 59_907
STATE_CHANGING: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})
UNCOUNTED_PATHS: Final = frozenset({"/login", "/logout"})
ROUTE_LENGTH: Final = 200

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


@dataclass(frozen=True)
class Admission:
    """The counter's answer for one request: admitted or not, the admitted count of the window including this
    request when admitted, and the seconds after which the oldest admitted request leaves the window."""

    admitted: bool
    used: int
    limit: int
    retry_after: int


class CounterUnavailableError(RuntimeError):
    """The counter store is not configured or failed; the protected request is refused."""


class RateCounter(Protocol):
    def admit(self, key: str, limit: int, window_seconds: int, route: str) -> Admission: ...


# One statement after the lock: the window's admitted rows of the key, written by this role, and the request's
# own row. The statement's snapshot is taken after the lock is held, so it sees every row committed before.
ADMIT_SQL: Final = """
WITH clock AS (SELECT clock_timestamp() AS now),
used AS (
    SELECT count(r.request_id) AS n, min(r.occurred_at) AS oldest
    FROM clock LEFT JOIN telemetry.ingress_requests r
        ON r.limit_key = %(key)s AND r.outcome = 'admitted' AND r.writer_role = current_user
        AND r.occurred_at > clock.now - %(window)s::integer * interval '1 second'
),
written AS (
    INSERT INTO telemetry.ingress_requests
        (request_id, occurred_at, build_id, service, limit_key, route, window_seconds, request_limit, outcome)
    SELECT %(request_id)s, clock.now, %(build_id)s, %(service)s, %(key)s, %(route)s,
        %(window)s::integer, %(limit)s::integer,
        CASE WHEN used.n < %(limit)s::integer THEN 'admitted' ELSE 'rate_limited' END
    FROM clock, used
    RETURNING outcome, occurred_at
)
SELECT written.outcome, written.occurred_at AS now, used.n, used.oldest FROM written, used
"""


def retry_after(oldest: datetime.datetime | None, now: datetime.datetime, window_seconds: int) -> int:
    """Whole seconds until the oldest admitted request leaves the window; at least 1."""
    if oldest is None:
        return 1
    remaining = (oldest + datetime.timedelta(seconds=window_seconds) - now).total_seconds()
    return max(1, math.ceil(remaining))


class PostgresRateCounter:
    """The counter of telemetry.ingress_requests, as the service's own role; append only."""

    def __init__(self, database: Database, service: str, build_id: str) -> None:
        self._database = database
        self._service = service
        self._build_id = build_id

    def admit(self, key: str, limit: int, window_seconds: int, route: str) -> Admission:
        with self._database.transaction() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(%s::integer, hashtext(%s))", [LOCK_CLASS, key])
            row = connection.execute(
                ADMIT_SQL,
                {
                    "key": key,
                    "window": window_seconds,
                    "limit": limit,
                    "request_id": uuid.uuid4(),
                    "build_id": self._build_id,
                    "service": self._service,
                    "route": route[:ROUTE_LENGTH] or "/",
                },
            ).fetchone()
        if row is None:
            raise CounterUnavailableError("the counter wrote no row")
        used = int(row["n"])
        if row["outcome"] == "admitted":
            return Admission(True, used + 1, limit, 0)
        return Admission(False, used, limit, retry_after(row["oldest"], row["now"], window_seconds))


def postgres_counter(database: Database | None, service: str, build_id: str) -> RateCounter | None:
    """The service's counter store, or None when it has no database (every counted request is then refused)."""
    return PostgresRateCounter(database, service, build_id) if database is not None else None


def ingress_event(trace: TraceWriter | None, action: GuardrailAction, rule: str, detail: str) -> None:
    """Writes one guardrail event of layer ingress; a trace that cannot be written is skipped, since the request
    it describes is refused either way."""
    if trace is None:
        return
    try:
        trace.write(
            "guardrail",
            node="ingress",
            layer=GuardrailLayer.INGRESS.value,
            action=action.value,
            rule=rule,
            field="request",
            detail=detail,
        )
    except TraceUnavailableError:
        return


async def _answer(
    send: Send, status: int, body: dict[str, Any], headers: Mapping[str, str] | None = None, *, html: bool = False
) -> None:
    if html:
        reason = str(body.get("reason", body.get("error", "")))
        raw = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Refused</title></head>'
            f"<body><h1>Refused</h1><p>{_escape(reason)}</p></body></html>"
        ).encode("ascii", "replace")
        kind = b"text/html; charset=utf-8"
    else:
        raw = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        kind = b"application/json"
    pairs = [(b"content-type", kind), (b"content-length", str(len(raw)).encode("ascii"))]
    pairs.extend((name.lower().encode("ascii"), value.encode("ascii")) for name, value in (headers or {}).items())
    await send({"type": "http.response.start", "status": status, "headers": pairs})
    await send({"type": "http.response.body", "body": raw})


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return bytes(value).decode("latin-1")
    return None


def _wants_html(scope: Scope) -> bool:
    return "text/html" in (_header(scope, b"accept") or "")


class BodySizeLimit:
    """ASGI middleware: a body over the limit of its path is refused with 413 before any handler reads it."""

    def __init__(
        self, app: ASGIApp, *, limit: int, larger: Mapping[str, int] | None = None, trace: TraceWriter | None = None
    ) -> None:
        self._app = app
        self._limit = limit
        self._larger = dict(larger or {})
        self._trace = trace

    def limit_for(self, path: str) -> int:
        return self._larger.get(path, self._limit)

    async def _refuse(self, scope: Scope, send: Send, limit: int, how: str) -> None:
        path = str(scope.get("path", ""))
        detail = f"{scope.get('method', '')} {path[:ROUTE_LENGTH]}: {how}; the limit is {limit} bytes"
        await asyncio.to_thread(
            ingress_event, self._trace, GuardrailAction.BLOCKED, "request body over the limit", detail
        )
        reason = f"the request body is larger than {limit} bytes"
        await _answer(
            send, 413, {"error": "refused", "reason": reason}, {"connection": "close"}, html=_wants_html(scope)
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return
        limit = self.limit_for(str(scope.get("path", "")))
        declared = (_header(scope, b"content-length") or "").strip()
        if declared.isdigit() and int(declared) > limit:
            await self._refuse(scope, send, limit, f"a declared length of {int(declared)} bytes")
            return
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                return
            if message.get("type") != "http.request":
                continue
            chunk = bytes(message.get("body", b""))
            size += len(chunk)
            if size > limit:
                await self._refuse(scope, send, limit, "a streamed body past the limit")
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        delivered = False
        started = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        async def watched(message: Message) -> None:
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self._app(scope, replay, watched)
        except BodyTooLargeError as error:
            if started:
                raise
            await self._refuse(scope, send, error.limit, f"a form of {size} bytes")


class UserRateLimit:
    """ASGI middleware inside the session middleware: the state-changing requests of a signed-in user are
    admitted up to the limit per window; over it 429, and without a working counter 503."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        counter: RateCounter | None,
        limit: int,
        service: str,
        trace: TraceWriter | None = None,
        window_seconds: int = WINDOW_SECONDS,
    ) -> None:
        self._app = app
        self._counter = counter
        self._limit = limit
        self._service = service
        self._trace = trace
        self._window = window_seconds

    def counted_user(self, scope: Scope) -> str | None:
        if scope.get("type") != "http" or str(scope.get("method", "")).upper() not in STATE_CHANGING:
            return None
        if str(scope.get("path", "")) in UNCOUNTED_PATHS:
            return None
        session = scope.get("session")
        user = session.get("user") if isinstance(session, Mapping) else None
        return user if isinstance(user, str) and user else None

    def _admit(self, key: str, route: str) -> Admission:
        if self._counter is None:
            raise CounterUnavailableError("the rate-limit counter store is not configured")
        return self._counter.admit(key, self._limit, self._window, route)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        user = self.counted_user(scope)
        if user is None:
            await self._app(scope, receive, send)
            return
        route = f"{scope.get('method', '')} {scope.get('path', '')}"[:ROUTE_LENGTH]
        key = f"{self._service}:user:{user}"
        try:
            admission = await asyncio.to_thread(self._admit, key, route)
        except Exception as error:
            cause = str(error) if isinstance(error, CounterUnavailableError) else type(error).__name__
            reason = f"the rate-limit counter store is unavailable ({cause}); nothing was done"
            await asyncio.to_thread(
                ingress_event, self._trace, GuardrailAction.BLOCKED, "rate counter unavailable", f"{route}: {reason}"
            )
            await _answer(send, 503, {"error": "unavailable", "reason": reason}, html=_wants_html(scope))
            return
        if not admission.admitted:
            detail = f"{route} by {user}: over {admission.limit} requests per {self._window} s"
            await asyncio.to_thread(
                ingress_event, self._trace, GuardrailAction.BLOCKED, "user request rate over the limit", detail
            )
            reason = f"more than {admission.limit} requests in {self._window} s; try again later"
            await _answer(
                send,
                429,
                {"error": "rate limited", "reason": reason, "retry_after": admission.retry_after},
                {"retry-after": str(admission.retry_after)},
                html=_wants_html(scope),
            )
            return
        await self._app(scope, receive, send)


def ingress_middleware(
    runtime: ServiceRuntime,
    env: Mapping[str, str],
    database: Database | None,
    sessions: list[Middleware],
    larger: Mapping[str, int] | None = None,
) -> list[Middleware]:
    """The middleware of a service, outermost first: the size limit, the session middleware given, and the
    per-user rate limit. larger gives a path a size limit of its own (desk's intake)."""
    config = runtime.config
    body_limit = BODY_LIMIT.read(env, config.problems)
    rate = USER_RATE_LIMIT.read(env, config.problems)
    counter = postgres_counter(database, config.service, config.build.build_id)
    return [
        Middleware(BodySizeLimit, limit=body_limit, larger=larger, trace=runtime.trace),
        *sessions,
        Middleware(UserRateLimit, counter=counter, limit=rate, service=config.service, trace=runtime.trace),
    ]
