"""The ingress limits of counterparty's vendor endpoints (plan Section 6, layer "Ingress"; check T-SAFE-07).

The bearer token of each vendor (counterparty.tokens.VendorBinding) is the identity of this edge. VendorIngress
sits right behind it and adds the two limits of the layer:

- a request size limit: a body over the limit is refused with HTTP 413 before the SDK reads it; a declared
  Content-Length over the limit is refused unread, and a body without one (chunked) is read only up to it;
- a per-vendor rate limit on the JSON-RPC endpoint `/vendors/<code>/a2a`, keyed by the vendor that the token
  bound the request to: admission takes a transaction-level advisory lock on the vendor's key, counts the
  admitted rows of the vendor in the window that ends now in telemetry.vendor_ingress_requests and inserts
  the request's row, admitted or rate_limited, in the same transaction; so a concurrent burst is admitted up
  to the limit exactly and the row of a refused request is kept. Over the limit: HTTP 429 with Retry-After.

Fail closed: without a database, or when the counter fails, a request to a vendor endpoint is refused with
HTTP 503 and a reason, never admitted; the health and status routes keep answering. counterparty has no
guardrail trace of desk's schema, so every refusal of a vendor's request is a row of the counter table
(too_large or rate_limited); a refused body whose row cannot be written is refused all the same.

This module is counterparty's own (check T-A2A-02): it imports nothing from desk, gate or servicekit, so the
bounded reading of its limit values is written here. A value out of its range fixed in code is clamped and
listed among the link's problems, which the health endpoint shows. Nothing here calls a model.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import math
import uuid
from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .tokens import path_vendor

WINDOW_SECONDS: Final = 60
LOCK_CLASS: Final = 59_908
ROUTE_LENGTH: Final = 200
TOO_LARGE_CODE: Final = -32013
RATE_LIMITED_CODE: Final = -32029
UNAVAILABLE_CODE: Final = -32003

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


@dataclass(frozen=True)
class Bound:
    """An integer limit with a default and a range fixed in code."""

    name: str
    default: int
    low: int
    high: int

    def read(self, env: Mapping[str, str], problems: list[str]) -> int:
        raw = env.get(self.name, "").strip()
        if not raw:
            return self.default
        if not (raw.isascii() and raw.lstrip("-").isdigit()):
            problems.append(f"{self.name} is not an integer; using {self.default:,}")
            return self.default
        value = int(raw)
        if value < self.low:
            problems.append(f"{self.name} is below {self.low:,}; clamped to {self.low:,}")
            return self.low
        if value > self.high:
            problems.append(f"{self.name} is above {self.high:,}; clamped to {self.high:,}")
            return self.high
        return value


# A JSON-RPC request of desk to a vendor agent is a short message with a few structured parts.
BODY_LIMIT: Final = Bound("A4_INGRESS_MAX_BODY_BYTES", 65_536, 4_096, 1_048_576)
# Sized like the per-user limit of desk and gate (servicekit.ingress), above any legitimate run of desk. The low
# bound is 10, 2.5 times the most requests one vendor contact made in a minute (4, ADR 0127): a lower start
# would park every vendor contact on its second message.
VENDOR_RATE_LIMIT: Final = Bound("A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE", 600, 10, 6_000)


@dataclass(frozen=True)
class Admission:
    admitted: bool
    used: int
    limit: int
    retry_after: int


class CounterUnavailableError(RuntimeError):
    """The counter store is not configured or failed; the request is refused."""


class VendorCounter(Protocol):
    async def admit(self, vendor: str, limit: int, window_seconds: int, route: str) -> Admission: ...

    async def record_too_large(self, vendor: str, limit: int, route: str) -> None: ...


LOCK_SQL: Final = text("SELECT pg_advisory_xact_lock(CAST(:lock_class AS integer), hashtext(:vendor))")
ADMIT_SQL: Final = text(
    """
WITH clock AS (SELECT clock_timestamp() AS now),
used AS (
    SELECT count(r.request_id) AS n, min(r.occurred_at) AS oldest
    FROM clock LEFT JOIN telemetry.vendor_ingress_requests r
        ON r.vendor_code = :vendor AND r.outcome = 'admitted' AND r.writer_role = current_user
        AND r.occurred_at > clock.now - CAST(:window AS integer) * interval '1 second'
),
written AS (
    INSERT INTO telemetry.vendor_ingress_requests
        (request_id, occurred_at, build_id, vendor_code, route, window_seconds, request_limit, outcome)
    SELECT CAST(:request_id AS uuid), clock.now, :build_id, :vendor, :route, CAST(:window AS integer),
        CAST(:limit AS integer),
        CASE WHEN used.n < CAST(:limit AS integer) THEN 'admitted' ELSE 'rate_limited' END
    FROM clock, used
    RETURNING outcome, occurred_at
)
SELECT written.outcome, written.occurred_at AS now, used.n, used.oldest FROM written, used
"""
)
TOO_LARGE_SQL: Final = text(
    "INSERT INTO telemetry.vendor_ingress_requests"
    " (request_id, build_id, vendor_code, route, window_seconds, request_limit, outcome)"
    " VALUES (CAST(:request_id AS uuid), :build_id, :vendor, :route, CAST(:window AS integer),"
    " CAST(:limit AS integer), 'too_large')"
)


def retry_after(oldest: datetime.datetime | None, now: datetime.datetime, window_seconds: int) -> int:
    if oldest is None:
        return 1
    remaining = (oldest + datetime.timedelta(seconds=window_seconds) - now).total_seconds()
    return max(1, math.ceil(remaining))


class PostgresVendorCounter:
    """The counter of telemetry.vendor_ingress_requests, as vendor_rw; append only."""

    def __init__(self, engine: AsyncEngine, build_id: str) -> None:
        self._engine = engine
        self._build_id = build_id

    async def admit(self, vendor: str, limit: int, window_seconds: int, route: str) -> Admission:
        async with self._engine.begin() as conn:
            await conn.execute(LOCK_SQL, {"lock_class": LOCK_CLASS, "vendor": vendor})
            row = (
                (
                    await conn.execute(
                        ADMIT_SQL,
                        {
                            "vendor": vendor,
                            "window": window_seconds,
                            "limit": limit,
                            "request_id": str(uuid.uuid4()),
                            "build_id": self._build_id,
                            "route": route[:ROUTE_LENGTH] or "/",
                        },
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise CounterUnavailableError("the counter wrote no row")
        used = int(row["n"])
        if row["outcome"] == "admitted":
            return Admission(True, used + 1, limit, 0)
        return Admission(False, used, limit, retry_after(row["oldest"], row["now"], window_seconds))

    async def record_too_large(self, vendor: str, limit: int, route: str) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                TOO_LARGE_SQL,
                {
                    "request_id": str(uuid.uuid4()),
                    "build_id": self._build_id,
                    "vendor": vendor,
                    "route": route[:ROUTE_LENGTH] or "/",
                    "window": WINDOW_SECONDS,
                    "limit": limit,
                },
            )


def rpc_error(code: int, reason: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": None, "error": {"code": code, "message": reason}}


async def _answer(send: Send, status: int, body: dict[str, Any], headers: Mapping[str, str] | None = None) -> None:
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    pairs = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode("ascii"))]
    pairs.extend((name.encode("ascii"), value.encode("ascii")) for name, value in (headers or {}).items())
    await send({"type": "http.response.start", "status": status, "headers": pairs})
    await send({"type": "http.response.body", "body": raw})


def _declared_length(scope: Scope) -> str:
    for name, value in scope.get("headers", []):
        if name.lower() == b"content-length":
            return bytes(value).decode("latin-1").strip()
    return ""


class VendorIngress:
    """ASGI middleware behind VendorBinding: the size limit on every request and the per-vendor rate limit on
    the vendor endpoints."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        counter: VendorCounter | None,
        body_limit: int,
        rate_limit: int,
        window_seconds: int = WINDOW_SECONDS,
    ) -> None:
        self._app = app
        self._counter = counter
        self._body_limit = body_limit
        self._rate_limit = rate_limit
        self._window = window_seconds

    @staticmethod
    def bound_vendor(scope: Scope) -> str | None:
        """The vendor that VendorBinding bound a request of a vendor endpoint to; None elsewhere."""
        if path_vendor(str(scope.get("path", ""))) is None:
            return None
        username = getattr(scope.get("user"), "username", None)
        return username if isinstance(username, str) and username else None

    async def _too_large(self, scope: Scope, send: Send, vendor: str | None, route: str) -> None:
        if vendor is not None and self._counter is not None:
            # The row is the record of the refusal; the request is refused without it too.
            with contextlib.suppress(Exception):
                await self._counter.record_too_large(vendor, self._body_limit, route)
        reason = f"the request body is larger than {self._body_limit} bytes"
        await _answer(send, 413, rpc_error(TOO_LARGE_CODE, reason), {"connection": "close"})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return
        vendor = self.bound_vendor(scope)
        route = f"{scope.get('method', '')} {scope.get('path', '')}"[:ROUTE_LENGTH]
        declared = _declared_length(scope)
        if declared.isdigit() and int(declared) > self._body_limit:
            await self._too_large(scope, send, vendor, route)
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
            if size > self._body_limit:
                await self._too_large(scope, send, vendor, route)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        if vendor is not None:
            try:
                if self._counter is None:
                    raise CounterUnavailableError("no database")
                admission = await self._counter.admit(vendor, self._rate_limit, self._window, route)
            except Exception as error:
                cause = str(error) if isinstance(error, CounterUnavailableError) else type(error).__name__
                reason = f"the rate-limit counter store is unavailable ({cause}); nothing was done"
                await _answer(send, 503, rpc_error(UNAVAILABLE_CODE, reason))
                return
            if not admission.admitted:
                reason = f"more than {admission.limit} requests in {self._window} s for this vendor; try again later"
                await _answer(
                    send, 429, rpc_error(RATE_LIMITED_CODE, reason), {"retry-after": str(admission.retry_after)}
                )
                return
        body = b"".join(chunks)
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self._app(scope, replay, send)


def ingress_limits(env: Mapping[str, str], problems: list[str]) -> tuple[int, int]:
    """The body limit and the per-vendor rate limit, each clamped to its range; problems name each clamp."""
    return BODY_LIMIT.read(env, problems), VENDOR_RATE_LIMIT.read(env, problems)
