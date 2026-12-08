"""The raw A2A frame panel of a case and the tick's advance of open vendor rounds (plan 11.2; ADR 0091, item 9).

- GET /cases/{case_id}/a2a (signed in): every frame that desk's client transport captured for the case, in
  order: the card fetch, each SendMessage with the task state its reply carried, GetTask and CancelTask, the
  A2A-Version header, the HTTP status, the identifiers, each credential header of the request by its name
  with its value redacted, the redacted request and response bodies with a marker at each redacted value, and
  a link to the trace event of the frame. Beside the frames, the
  model-call count of each desk-side step, from desk's own model-call rows. The panel reads only desk's
  capture rows (telemetry.a2a_frames, side client), never the vendor side.
- GET /cases/{case_id}/trace/{event_id} (signed in): one event of the case trace, the target of a frame's
  link.
- advance_open_rounds: the scheduler tick advances open rounds by GetTask on their stored task identifiers,
  and sends nothing (ADR 0017, item 5c).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from servicekit.pg import Database
from servicekit.redaction import SECRET_MARK
from servicekit.trace import TraceWriter

from .capture import CREDENTIAL_HEADERS, FrameRecorder
from .peer import PeerRefusedError, PeerUnavailableError, VendorDirectory, VendorPeer
from .rounds import PostgresRoundStore

FRAMES_SQL = (
    "SELECT frame_id, occurred_at, trace_event_id, vendor_code, http_method, path, rpc_method, a2a_version,"
    " http_status, message_id, task_id, context_id, task_state, request_sha256, response_sha256, payload"
    " FROM telemetry.a2a_frames WHERE case_id = %s AND side = 'client' ORDER BY occurred_at, frame_id"
)
MODEL_CALLS_SQL = (
    "SELECT payload->>'node' AS node, payload->>'step_index' AS step_index, count(*) AS calls"
    " FROM telemetry.model_calls WHERE case_id = %s GROUP BY 1, 2 ORDER BY 2 NULLS FIRST, 1"
)
EVENT_TABLES = ("telemetry.trace_events", "telemetry.model_calls", "telemetry.tool_calls", "telemetry.guardrail_events")
TICK_ROUNDS = 10
# The tick's advance of open rounds: its whole time and the time of one call (the tick's own budget is 20 s).
TICK_ADVANCE_SECONDS = 5.0
TICK_CALL_SECONDS = 3.0
# The run id of the frames the tick's advance writes, so a drill can tell them from a case's own frames.
TICK_RUN_ID = "tick-vendor-rounds"


def header_view(payload: dict[str, Any]) -> list[dict[str, str]]:
    """The credential headers a frame stored, each shown by its name with the fixed marker: whatever a row holds
    as a value, the panel never shows it, and a header name outside the credential headers is not listed."""
    names = {str(item.get("name", "")).lower() for item in payload.get("headers") or [] if isinstance(item, dict)}
    return [{"name": name, "value": SECRET_MARK} for name in CREDENTIAL_HEADERS if name in names]


def frame_view(row: dict[str, Any]) -> dict[str, Any]:
    payload = row["payload"] or {}
    label = row["rpc_method"] or ("card fetch" if row["http_method"] == "GET" else row["http_method"])
    return {
        "frame_id": str(row["frame_id"]),
        "occurred_at": row["occurred_at"].isoformat() if row["occurred_at"] is not None else "",
        "trace_event_id": str(row["trace_event_id"]) if row["trace_event_id"] is not None else None,
        "vendor_code": row["vendor_code"],
        "label": label,
        "path": row["path"],
        "a2a_version": row["a2a_version"],
        "http_status": row["http_status"],
        "message_id": row["message_id"],
        "task_id": row["task_id"],
        "task_state": row["task_state"],
        "request_sha256": row["request_sha256"],
        "response_sha256": row["response_sha256"],
        "redactions": payload.get("redactions") or [],
        "headers": header_view(payload),
        "request": json.dumps(payload.get("request"), indent=2, sort_keys=True),
        "response": json.dumps(payload.get("response"), indent=2, sort_keys=True),
    }


def read_frames(database: Database, case_id: uuid.UUID) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    with database.connect() as conn:
        frames = [frame_view(row) for row in conn.execute(FRAMES_SQL, (case_id,)).fetchall()]
        calls = [
            {"node": row["node"], "step_index": row["step_index"], "calls": int(row["calls"])}
            for row in conn.execute(MODEL_CALLS_SQL, (case_id,)).fetchall()
        ]
    return frames, calls


def read_event(database: Database, case_id: uuid.UUID, event_id: uuid.UUID) -> dict[str, Any] | None:
    with database.connect() as conn:
        for table in EVENT_TABLES:
            column = "event_id" if table in ("telemetry.trace_events", "telemetry.guardrail_events") else "call_id"
            row = conn.execute(
                f"SELECT payload FROM {table} WHERE case_id = %s AND {column} = %s", (case_id, event_id)
            ).fetchone()
            if row is not None:
                return dict(row["payload"])
    return None


def vendor_routes(
    database: Database | None,
    render: Callable[..., HTMLResponse],
    require_user: Callable[[Callable[[Request], Any]], Callable[[Request], Any]],
) -> list[Route]:
    async def frames_page(request: Request) -> HTMLResponse | JSONResponse:
        try:
            case_id = uuid.UUID(str(request.path_params["case_id"]))
        except ValueError:
            return JSONResponse({"error": "not found"}, status_code=404)
        if database is None:
            return render(
                request,
                "a2a_frames.html",
                503,
                case_id=case_id,
                frames=[],
                model_calls=[],
                reason="The database is not configured.",
            )
        try:
            frames, calls = await asyncio.to_thread(read_frames, database, case_id)
        except Exception:
            return render(
                request,
                "a2a_frames.html",
                503,
                case_id=case_id,
                frames=[],
                model_calls=[],
                reason="The frame capture cannot be read now.",
            )
        return render(request, "a2a_frames.html", case_id=case_id, frames=frames, model_calls=calls, reason=None)

    async def trace_event(request: Request) -> JSONResponse:
        try:
            case_id = uuid.UUID(str(request.path_params["case_id"]))
            event_id = uuid.UUID(str(request.path_params["event_id"]))
        except ValueError:
            return JSONResponse({"error": "not found"}, status_code=404)
        if database is None:
            return JSONResponse({"error": "unavailable", "reason": "the database is not configured"}, status_code=503)
        try:
            event = await asyncio.to_thread(read_event, database, case_id, event_id)
        except Exception:
            return JSONResponse({"error": "unavailable", "reason": "the trace cannot be read now"}, status_code=503)
        if event is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        return JSONResponse(event)

    return [
        Route("/cases/{case_id}/a2a", require_user(frames_page), methods=["GET"]),
        Route("/cases/{case_id}/trace/{event_id}", require_user(trace_event), methods=["GET"]),
    ]


async def _get_task(request: Any, client: Any) -> Any:
    return await client.get_task(request)


def advance_open_rounds(
    database: Database,
    directory: VendorDirectory,
    recorder: FrameRecorder,
    trace: TraceWriter,
    *,
    transport: Any = None,
    limit: int = TICK_ROUNDS,
    budget_seconds: float = TICK_ADVANCE_SECONDS,
) -> list[dict[str, Any]]:
    """GetTask on each open round's stored task identifier, its state stored; nothing is sent. The whole advance
    has a time budget and each call a short timeout, so that a vendor agent that hangs takes no more than the
    budget from the tick's case pickups; a round left out or without an answer is asked first by a later tick."""
    from a2a.types.a2a_pb2 import GetTaskRequest, TaskState

    del trace
    store = PostgresRoundStore(database)
    items: list[dict[str, Any]] = []
    ends = time.monotonic() + budget_seconds
    for round_ in store.open_rounds(limit):
        left = ends - time.monotonic()
        if left <= 0:
            break
        with database.connect() as conn:
            row = conn.execute(
                "SELECT vendor_code FROM erp.vendors WHERE vendor_id = %s", (round_.vendor_id,)
            ).fetchone()
        vendor = str(row["vendor_code"]) if row else ""
        entry: dict[str, Any] = {"item": "vendor_round", "case_id": str(round_.case_id), "round": round_.round}
        try:
            peer = VendorPeer(directory, vendor, transport=transport, timeout=min(left, TICK_CALL_SECONDS))
            task_id = round_.task_id or ""
            try:
                _, task = asyncio.run(peer.call(functools.partial(_get_task, GetTaskRequest(id=task_id))))
            finally:
                recorder.record(
                    case_id=round_.case_id,
                    run_id=TICK_RUN_ID,
                    step_index=None,
                    vendor_code=vendor,
                    exchanges=peer.log.exchanges,
                )
            state = str(TaskState.Name(task.status.state))
            store.store_reply(round_.round_id, None, task.id, state)
            items.append({**entry, "outcome": "advanced", "state": state})
        except (PeerRefusedError, PeerUnavailableError) as error:
            _touch(store, round_.round_id)
            items.append({**entry, "outcome": "pending", "reason": str(error)[:200]})
        except Exception as error:
            _touch(store, round_.round_id)
            items.append({**entry, "outcome": "pending", "reason": type(error).__name__})
    return items


def _touch(store: PostgresRoundStore, round_id: uuid.UUID) -> None:
    with contextlib.suppress(Exception):  # the database is what failed
        store.touch(round_id)


def frame_rows(frames: Sequence[dict[str, Any]]) -> list[str]:
    """The labels of the frames, in order, for a quick reading of a panel in a test."""
    return [f"{frame['label']}:{frame['task_state'] or ''}" for frame in frames]
