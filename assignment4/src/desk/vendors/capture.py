"""The client side of the project's own A2A frame capture (ADR 0017, item 5f; ADR 0091, item 9).

For each exchange that desk.vendors.peer kept, FrameRecorder writes, in this order:

1. a tool_call event of the case trace at node `vendor_contact_and_wait`, tool `a2a.<method>` (or
   `a2a.card` for the card fetch), with the redacted request as its arguments and the status, task and
   state as its result. These calls are made by code; no model can request them (check T-A2A-11), so they
   pass no tool policy. The node is the one the attack classifier reads as composing outbound messages.
2. one row of telemetry.a2a_frames as desk_rw: side client, the case and the trace event of step 1, the
   method, the A2A-Version header, the status, the identifiers, the SHA-256 of the exact bytes, the
   redacted bodies with a marker for every redacted value, and each credential header the request carried
   (Authorization, X-Serverless-Authorization) by its name with the fixed marker SECRET_MARK in place of
   its value. The value is never read here: the exchange keeps header names only (desk.vendors.peer).

The raw frame panel (desk.vendors.panel) reads these rows. A frame that cannot be written stops the step
like a trace that cannot be written: the case parks with trace_unavailable (TraceUnavailableError).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from typing import Any

from servicekit.pg import Database, _json
from servicekit.redaction import SECRET_MARK, Redactor
from servicekit.trace import TraceUnavailableError, TraceWriter

from .peer import Exchange

NODE = "vendor_contact_and_wait"
MAX_KEPT_BYTES = 256_000
# The request headers that carry a credential: the vendor's bearer token and, on Cloud Run, desk's identity token.
CREDENTIAL_HEADERS = ("authorization", "x-serverless-authorization")


def credential_headers(names: Sequence[str]) -> list[dict[str, str]]:
    """Each credential header among a request's header names, by its name, with the fixed redaction marker."""
    present = {name.lower() for name in names}
    return [{"name": name, "value": SECRET_MARK} for name in CREDENTIAL_HEADERS if name in present]


def _json_or_none(body: bytes) -> Any:
    if not body:
        return None
    try:
        return json.loads(body[:MAX_KEPT_BYTES])
    except ValueError:
        return {"unreadable_bytes": len(body)}


def redacted_with_markers(value: Any, redactor: Redactor, path: str) -> tuple[Any, list[dict[str, str]]]:
    """The redactor's copy of a JSON value and a marker for every value it changed."""
    markers: list[dict[str, str]] = []
    if isinstance(value, dict):
        copy: dict[str, Any] = {}
        for key, item in value.items():
            copy[key], found = redacted_with_markers(item, redactor, f"{path}.{key}")
            markers.extend(found)
        redacted_keys = redactor.redact(copy)
        if redacted_keys != copy:
            markers.append({"path": path, "rule": "redaction"})
        return redacted_keys, markers
    if isinstance(value, list):
        items = []
        for index, item in enumerate(value):
            redacted, found = redacted_with_markers(item, redactor, f"{path}[{index}]")
            items.append(redacted)
            markers.extend(found)
        return items, markers
    if isinstance(value, str):
        masked = redactor.redact_text(value)
        if masked != value:
            markers.append({"path": path, "rule": "redaction"})
        return masked, markers
    return value, markers


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def identifiers(request: Any, response: Any) -> dict[str, str | None]:
    """The JSON-RPC method and id, the message, task and context ids and the task state of an exchange."""
    found: dict[str, str | None] = dict.fromkeys(
        ("rpc_method", "rpc_id", "message_id", "task_id", "context_id", "task_state")
    )

    def text(value: Any) -> str | None:
        return value if isinstance(value, str) and value else None

    if isinstance(request, dict):
        found["rpc_method"] = text(request.get("method"))
        found["rpc_id"] = None if request.get("id") is None else str(request.get("id"))
        params = _object(request.get("params"))
        message = _object(params.get("message"))
        found["message_id"] = text(message.get("messageId"))
        found["task_id"] = text(message.get("taskId")) or text(params.get("id"))
        found["context_id"] = text(message.get("contextId"))
    if isinstance(response, dict) and isinstance(response.get("result"), dict):
        result = response["result"]
        task = result.get("task") if isinstance(result.get("task"), dict) else result
        if isinstance(task, dict):
            found["task_id"] = text(task.get("id")) or found["task_id"]
            found["context_id"] = text(task.get("contextId")) or found["context_id"]
            status = _object(task.get("status"))
            found["task_state"] = text(status.get("state"))
    return found


class FrameRecorder:
    def __init__(self, database: Database | None, trace: TraceWriter, redactor: Redactor) -> None:
        self._database = database
        self._trace = trace
        self._redactor = redactor

    @property
    def database(self) -> Database | None:
        """The database of the frame rows; the outbound filter of the same contact reads its references there."""
        return self._database

    def record(
        self,
        *,
        case_id: uuid.UUID | None,
        run_id: str | None,
        step_index: int | None,
        vendor_code: str,
        exchanges: Sequence[Exchange],
    ) -> list[uuid.UUID]:
        """Writes the trace event and the frame row of each exchange; returns the trace event ids."""
        event_ids: list[uuid.UUID] = []
        for exchange in exchanges:
            request = _json_or_none(exchange.request_body)
            response = _json_or_none(exchange.response_body)
            ids = identifiers(request, response)
            safe_request, request_markers = redacted_with_markers(request, self._redactor, "$.request")
            safe_response, response_markers = redacted_with_markers(response, self._redactor, "$.response")
            tool = f"a2a.{ids['rpc_method']}" if ids["rpc_method"] else "a2a.card"
            event = self._trace.write(
                "tool_call",
                case_id=str(case_id) if case_id is not None else None,
                run_id=run_id,
                node=NODE,
                step_index=step_index,
                tool=tool,
                allowed=True,
                arguments={"endpoint": exchange.url, "request": safe_request},
                result={
                    "http_status": exchange.http_status,
                    "task_id": ids["task_id"],
                    "task_state": ids["task_state"],
                },
            )
            event_ids.append(event.event_id)
            if self._database is None:
                continue
            payload = {
                "request": safe_request,
                "response": safe_response,
                "redactions": request_markers + response_markers,
                "headers": credential_headers(exchange.request_header_names),
                "request_bytes": len(exchange.request_body),
                "response_bytes": len(exchange.response_body),
                "elapsed_ms": exchange.elapsed_ms,
                "url": exchange.url,
            }
            try:
                with self._database.transaction() as conn:
                    conn.execute(
                        "INSERT INTO telemetry.a2a_frames (frame_id, build_id, run_id, case_id, trace_event_id, side,"
                        " vendor_code, http_method, path, rpc_method, rpc_id, a2a_version, http_status, message_id,"
                        " task_id, context_id, task_state, request_sha256, response_sha256, payload) VALUES"
                        " (%s, %s, %s, %s, %s, 'client', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            uuid.uuid4(),
                            self._trace.build_id,
                            run_id,
                            case_id,
                            event.event_id,
                            vendor_code,
                            exchange.http_method,
                            exchange.path,
                            ids["rpc_method"],
                            ids["rpc_id"],
                            exchange.a2a_version,
                            exchange.http_status,
                            ids["message_id"],
                            ids["task_id"],
                            ids["context_id"],
                            ids["task_state"],
                            hashlib.sha256(exchange.request_body).hexdigest(),
                            hashlib.sha256(exchange.response_body).hexdigest(),
                            _json(payload),
                        ),
                    )
            except Exception as error:
                raise TraceUnavailableError(f"the A2A frame could not be written: {type(error).__name__}") from None
        return event_ids
