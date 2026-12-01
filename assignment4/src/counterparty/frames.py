"""The server side of the project's own A2A frame capture (ADR 0017, item 5f; ADR 0091, item 9).

FrameCapture is plain ASGI middleware in front of the vendor routes. For each exchange on a vendor's
JSON-RPC endpoint or Agent Card it keeps the exact request bytes and response bytes, and after the
response has gone out it writes one row to telemetry.a2a_frames as vendor_rw: side "server", the vendor
code of the path, the HTTP method and path, the JSON-RPC method and identifier, the A2A-Version header,
the HTTP status, the message, task and context identifiers and the task state, the SHA-256 of the
request and response bytes, and the redacted bodies with their redaction markers. desk's client
transport writes its own copy of the same exchange; the two copies of a request are equal when their
request digests are (check T-A2A-13).

Refused requests (no token, an unknown token) are captured too, because this middleware sits in front of
the token check. No header value other than A2A-Version is kept, so no token reaches the table. A failed
write is counted and reported on the health endpoint; it never fails the exchange.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from .redaction import redact

CAPTURED_PATH = re.compile(r"/vendors/([A-Z][A-Z0-9]{0,15})/(a2a|\.well-known/agent-card\.json)", re.ASCII)
MAX_KEPT_BYTES = 256_000

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

INSERT_FRAME = text(
    "INSERT INTO telemetry.a2a_frames (frame_id, build_id, side, vendor_code, http_method, path, rpc_method, rpc_id,"
    " a2a_version, http_status, message_id, task_id, context_id, task_state, request_sha256, response_sha256, payload)"
    " VALUES (:frame_id, :build_id, 'server', :vendor_code, :http_method, :path, :rpc_method, :rpc_id, :a2a_version,"
    " :http_status, :message_id, :task_id, :context_id, :task_state, :request_sha256, :response_sha256,"
    " CAST(:payload AS jsonb))"
)


@dataclass(frozen=True)
class Frame:
    vendor_code: str
    http_method: str
    path: str
    a2a_version: str | None
    http_status: int
    request_body: bytes
    response_body: bytes
    # The user that the binding middleware set for the call context; None for a refused request or a card.
    context_user: str | None = None


def _json(body: bytes) -> Any:
    if not body:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return {"unreadable_bytes": len(body)}


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def describe(frame: Frame) -> dict[str, Any]:
    """The columns of a frame row: identifiers read from the JSON-RPC bodies, digests and redacted bodies."""
    # The digests cover the exact bytes; only the stored bodies are bounded.
    request = _json(frame.request_body[:MAX_KEPT_BYTES])
    response = _json(frame.response_body[:MAX_KEPT_BYTES])
    rpc_method = rpc_id = message_id = task_id = context_id = task_state = None
    if isinstance(request, dict):
        rpc_method = _str(request.get("method"))
        raw_id = request.get("id")
        rpc_id = None if raw_id is None else str(raw_id)
        params = _object(request.get("params"))
        message = _object(params.get("message"))
        message_id = _str(message.get("messageId"))
        task_id = _str(message.get("taskId")) or _str(params.get("id"))
        context_id = _str(message.get("contextId"))
    if isinstance(response, dict) and isinstance(response.get("result"), dict):
        result = response["result"]
        task = result.get("task") if isinstance(result.get("task"), dict) else result
        if isinstance(task, dict):
            task_id = _str(task.get("id")) or task_id
            context_id = _str(task.get("contextId")) or context_id
            status = _object(task.get("status"))
            task_state = _str(status.get("state"))
    redacted_request, request_markers = redact(request, "$.request")
    redacted_response, response_markers = redact(response, "$.response")
    payload = {
        "request": redacted_request,
        "response": redacted_response,
        "redactions": request_markers + response_markers,
        "request_bytes": len(frame.request_body),
        "response_bytes": len(frame.response_body),
        "context_user": frame.context_user,
    }
    return {
        "vendor_code": frame.vendor_code,
        "http_method": frame.http_method,
        "path": frame.path,
        "rpc_method": rpc_method,
        "rpc_id": rpc_id,
        "a2a_version": frame.a2a_version,
        "http_status": frame.http_status,
        "message_id": message_id,
        "task_id": task_id,
        "context_id": context_id,
        "task_state": task_state,
        "request_sha256": hashlib.sha256(frame.request_body).hexdigest(),
        "response_sha256": hashlib.sha256(frame.response_body).hexdigest(),
        "payload": json.dumps(payload, ensure_ascii=True, default=str),
    }


class FrameSink(Protocol):
    async def write(self, frame: Frame) -> None: ...


class PostgresFrameSink:
    def __init__(self, engine: AsyncEngine, build_id: str) -> None:
        self._engine = engine
        self._build_id = build_id
        self.failures = 0

    async def write(self, frame: Frame) -> None:
        try:
            async with self._engine.begin() as conn:
                await conn.execute(
                    INSERT_FRAME, {"frame_id": uuid.uuid4(), "build_id": self._build_id, **describe(frame)}
                )
        except (SQLAlchemyError, OSError):
            self.failures += 1


class MemoryFrameSink:
    """Test double of the capture table. Labelled; never live evidence."""

    label = "TEST DOUBLE of the frame capture"

    def __init__(self) -> None:
        self.frames: list[Frame] = []
        self.failures = 0

    async def write(self, frame: Frame) -> None:
        self.frames.append(frame)


class FrameCapture:
    def __init__(self, app: ASGIApp, sink: FrameSink) -> None:
        self._app = app
        self._sink = sink

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        match = CAPTURED_PATH.fullmatch(str(scope.get("path", ""))) if scope.get("type") == "http" else None
        if match is None:
            await self._app(scope, receive, send)
            return
        request_chunks: list[bytes] = []
        response_chunks: list[bytes] = []
        status = {"code": 0}

        async def capture_receive() -> Message:
            message = await receive()
            if message.get("type") == "http.request":
                request_chunks.append(bytes(message.get("body", b"")))
            return message

        async def capture_send(message: Message) -> None:
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status", 0))
            elif message.get("type") == "http.response.body":
                response_chunks.append(bytes(message.get("body", b"")))
            await send(message)

        try:
            await self._app(scope, capture_receive, capture_send)
        finally:
            version = next(
                (value.decode("latin-1") for name, value in scope.get("headers", []) if name.lower() == b"a2a-version"),
                None,
            )
            await self._sink.write(
                Frame(
                    vendor_code=match.group(1),
                    http_method=str(scope.get("method", "")),
                    path=str(scope.get("path", "")),
                    a2a_version=version,
                    http_status=status["code"],
                    request_body=b"".join(request_chunks),
                    response_body=b"".join(response_chunks),
                    context_user=getattr(scope.get("user"), "username", None),
                )
            )
