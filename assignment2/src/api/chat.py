"""One chat turn as an SSE stream (UI-01, UI-05, REL-02).

Two layers:

1. `turn_frames()` maps the M4 turn stream (`src.graph.runner.stream_turn`) to
   frames as the items arrive: trace events become `trace` frames, answer tokens
   `token` frames (a provider fallback's `token_reset` becomes a `token` frame
   with `reset: true`), citations `citation` frames, a graph failure an `error`
   frame, and the turn's final state a closing `done` frame with the summary. The
   final state itself (sources, messages) is never sent.
2. `event_stream()` runs that source in one producer task and encodes its frames.
   It sends a keep-alive comment while the producer is quiet, and it guarantees the
   contract whatever happens inside: `done` is the last frame, and any failure, a
   source that ends without `done`, or the outer time limit yields `error` then
   `done`. Only a cancelled request (the client left) ends without them, because
   nobody is reading. When the client leaves, the producer is cancelled once,
   inside a shielded scope: anyio's level-triggered cancel would otherwise keep
   re-cancelling it and stop LangGraph from cancelling its running node tasks
   (coordinator audit of 92fb7f5, findings 2, 5, 6). The stream then waits up to
   `CANCEL_WAIT_SECONDS` for the producer to stop (usually milliseconds) and
   releases the session; if a call has not stopped by then, the session is released
   anyway (ADR 0039). When the server begins to shut down (SIGTERM; see
   `src.api.shutdown`), an open stream cancels its turn the same way, within the
   `SHUTDOWN_CANCEL_SECONDS` setting, and ends with `error` (`server_shutting_down`)
   then `done` with no second wait, instead of being dropped (K8, ADRs 0046, 0047).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, Final, cast

import anyio

from src.api.runtime import Runtime
from src.api.shutdown import SHUTDOWN_CODE, SHUTDOWN_MESSAGE, ShutdownNotice
from src.api.sse import KEEPALIVE, FrameEvent, encode
from src.graph import stream_turn
from src.llm.executor import spend_meter
from src.telemetry.redaction import Redactor

logger = logging.getLogger("a2.api")

Frame = tuple[FrameEvent, dict[str, Any]]

KEEPALIVE_SECONDS: Final = 10.0
# The outer limit is the turn deadline plus this grace; the graph ends its own turn
# at the deadline, so this only stops a stream that something kept from ending.
STREAM_GRACE_SECONDS: Final = 20.0
# Longest wait for a cancelled turn to stop before its session is released anyway.
CANCEL_WAIT_SECONDS: Final = 5.0
_END: Final = object()

SUMMARY_FIELDS: Final = (
    "hops",
    "agents",
    "llm_calls_routed",
    "providers",
    "companies",
    "answer_status",
    "agent_errors",
    "citations",
    "turn_ms",
)


def _summary(event: dict[str, Any]) -> dict[str, Any]:
    return {name: event.get(name) for name in SUMMARY_FIELDS if name in event}


def unavailable_frames(turn_id: str, session_id: str, reason: str) -> list[Frame]:
    """The frames of a turn that cannot run because the runtime is unavailable."""
    return [
        (
            "error",
            {
                "turn_id": turn_id,
                "code": "service_unavailable",
                "message": "The assistant could not start its components "
                f"({reason}). /health shows which dependency is affected.",
            },
        ),
        ("done", {"turn_id": turn_id, "session_id": session_id, "status": "error"}),
    ]


async def turn_frames(
    runtime: Runtime,
    query: str,
    session_id: str,
    turn_id: str,
    on_cost: Callable[[float], None] | None = None,
) -> AsyncIterator[Frame]:
    """Frames of one graph turn, in order, as they are produced. Never raises an
    `Exception`; ends with `done`. `on_cost` gets the estimated cost of every model
    attempt of the turn as the attempt ends, including one cut short because the
    client left or the server stopped (the daily spend ceiling, ADR 0044; review
    finding B10)."""
    started = time.monotonic()
    status = "completed"
    summary: dict[str, Any] = {}
    answer_status: str | None = None
    answer_chars = 0
    agent_answered = False
    try:
        with spend_meter(on_cost):
            async for item in stream_turn(
                runtime.graph, runtime.deps, query, session_id, turn_id=turn_id
            ):
                kind = item.get("kind")
                if kind == "trace":
                    if item.get("type") == "turn_end":
                        summary = _summary(item)
                        if item.get("status") == "error":
                            status = "error"
                    yield "trace", item
                elif kind == "token":
                    yield (
                        "token",
                        {
                            "turn_id": turn_id,
                            "text": item.get("text", ""),
                            "provider": item.get("provider"),
                        },
                    )
                elif kind == "token_reset":
                    yield (
                        "token",
                        {
                            "turn_id": turn_id,
                            "text": "",
                            "reset": True,
                            "provider": item.get("provider"),
                            "reason": item.get("failure"),
                        },
                    )
                elif kind == "citation":
                    yield "citation", {key: value for key, value in item.items() if key != "kind"}
                elif kind == "error":
                    status = "error"
                    logger.warning("chat turn %s ended with a graph error", turn_id)
                    yield (
                        "error",
                        {
                            "turn_id": turn_id,
                            "code": "turn_failed",
                            "message": str(item.get("message") or "The turn failed."),
                        },
                    )
                elif kind == "result":
                    state = item.get("state") or {}
                    answer_status = state.get("answer_status") or None
                    answer_chars = len(str(state.get("final_answer") or ""))
                    agent_answered = any(
                        str(result.get("answer") or "").strip()
                        for result in state.get("agent_results") or []
                    )
        if status == "completed" and answer_status == "fallback" and not agent_answered:
            # The final-answer model failed and no agent produced a result, so the
            # streamed text is only the fallback notice: the turn is reported as
            # failed, not as answered (ADR 0036 H, ADR 0039).
            status = "error"
            no_provider = not summary.get("providers")
            yield (
                "error",
                {
                    "turn_id": turn_id,
                    "code": "providers_unavailable" if no_provider else "no_agent_result",
                    "message": (
                        "No language model provider answered in this turn"
                        if no_provider
                        else "No agent produced a result and the final answer step failed"
                    )
                    + ", so only a fallback notice could be shown. /health shows which "
                    "providers are degraded; please try again shortly.",
                },
            )
    except Exception as error:  # noqa: BLE001 - the stream must end with error then done
        status = "error"
        logger.warning("chat turn %s failed: %s", turn_id, type(error).__name__)
        yield (
            "error",
            {
                "turn_id": turn_id,
                "code": "stream_failed",
                "message": f"The turn stopped unexpectedly ({type(error).__name__}). "
                "Please try again.",
            },
        )
    yield (
        "done",
        {
            "turn_id": turn_id,
            "session_id": session_id,
            "status": status,
            "answer_status": answer_status,
            "answer_chars": answer_chars,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            "summary": summary,
        },
    )


def _encode(event: FrameEvent, data: dict[str, Any], redactor: Redactor) -> bytes:
    try:
        return encode(event, data, redactor)
    except Exception as error:  # noqa: BLE001 - one bad payload must not drop the stream
        logger.warning("frame %s could not be encoded: %s", event, type(error).__name__)
        if event == "done":
            safe = {key: data.get(key) for key in ("turn_id", "session_id")}
            return encode("done", {**safe, "status": "error"}, redactor)
        return encode(
            "error",
            {
                "turn_id": data.get("turn_id"),
                "code": "frame_failed",
                "message": f"A {event} frame could not be sent ({type(error).__name__}).",
            },
            redactor,
        )


async def event_stream(
    source: AsyncIterator[Frame],
    redactor: Redactor,
    *,
    turn_id: str,
    session_id: str,
    keepalive_seconds: float = KEEPALIVE_SECONDS,
    limit_seconds: float | None = None,
    on_close: Callable[[], None] | None = None,
    shutdown: ShutdownNotice | None = None,
) -> AsyncIterator[bytes]:
    """Encoded frames of `source` with keep-alives; `done` always comes last."""
    queue: asyncio.Queue[object] = asyncio.Queue()
    failure: list[str] = []
    stopper = asyncio.ensure_future(shutdown.wait()) if shutdown is not None else None

    async def produce() -> None:
        try:
            async for frame in source:
                queue.put_nowait(frame)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - reported as an error frame below
            failure.append(type(error).__name__)
        finally:
            queue.put_nowait(_END)

    producer = asyncio.create_task(produce())
    loop = asyncio.get_running_loop()
    limit_at = loop.time() + limit_seconds if limit_seconds else None
    error_sent = done_sent = stopping = False
    try:
        while True:
            if stopper is not None and stopper.done():
                stopping = True
                break
            wait = keepalive_seconds
            if limit_at is not None:
                wait = min(wait, limit_at - loop.time())
                if wait <= 0:
                    failure.append("time_limit")
                    break
            getter = asyncio.ensure_future(queue.get())
            waiters = {getter} if stopper is None else {getter, stopper}
            await asyncio.wait(waiters, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
            if not getter.done():
                getter.cancel()  # no item is lost: the get had not completed
                if stopper is not None and stopper.done():
                    continue
                if limit_at is None or loop.time() < limit_at:
                    yield KEEPALIVE
                continue
            item = getter.result()
            if item is _END:
                break
            event, data = cast(Frame, item)
            yield _encode(event, data, redactor)
            if event == "error":
                error_sent = True
            elif event == "done":
                done_sent = True
                break
        while stopping and not done_sent:
            # Frames the turn already produced go out first, so a turn that finished
            # just before the notice is not reported as stopped (review finding B12).
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is _END:
                break
            event, data = cast(Frame, item)
            yield _encode(event, data, redactor)
            if event == "error":
                error_sent = True
            elif event == "done":
                done_sent = True
        if stopping and shutdown is not None and not done_sent:
            # The server is shutting down: stop the turn first (bounded, shielded from
            # the request's own cancellation), then end the stream with error and done.
            with anyio.CancelScope(shield=True):
                if not producer.done():
                    producer.cancel()
                await asyncio.wait({producer}, timeout=shutdown.cancel_seconds)
            yield _encode(
                "error",
                {"turn_id": turn_id, "code": SHUTDOWN_CODE, "message": SHUTDOWN_MESSAGE},
                redactor,
            )
            yield _encode(
                "done", {"turn_id": turn_id, "session_id": session_id, "status": "error"}, redactor
            )
            done_sent = True
        if not done_sent:
            if failure or not error_sent:
                timed_out = "time_limit" in failure
                yield _encode(
                    "error",
                    {
                        "turn_id": turn_id,
                        "code": "turn_timeout" if timed_out else "stream_failed",
                        "message": "The turn took longer than its time limit and was stopped."
                        if timed_out
                        else "The turn ended without a final answer. Please try again.",
                    },
                    redactor,
                )
            yield _encode(
                "done", {"turn_id": turn_id, "session_id": session_id, "status": "error"}, redactor
            )
    finally:
        if stopper is not None and not stopper.done():
            stopper.cancel()
        # One cancellation, shielded from the request's own (level-triggered) cancel
        # scope, so LangGraph can cancel its node tasks; bounded, so a stuck turn
        # cannot hold the response open.
        with anyio.CancelScope(shield=True):
            if not producer.done():
                producer.cancel()
            # asyncio.wait neither forwards nor repeats a cancellation, and its timeout
            # is a hard bound. A stream that ended for shutdown has already waited its
            # bound, so it does not wait again (the graceful timeout is short).
            if not stopping:
                await asyncio.wait({producer}, timeout=CANCEL_WAIT_SECONDS)
            if producer.done() and not producer.cancelled():
                with contextlib.suppress(BaseException):
                    producer.result()
        if on_close is not None:
            on_close()
