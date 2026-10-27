"""Server-Sent Events framing for `POST /api/chat` (UI-01, UI-05, REL-02).

Frames follow the instructor's frontend prompt: `token`, `trace`, `citation`,
`error`, and `done`. Each frame is one `event:` line and one `data:` line holding a
JSON object, then a blank line. JSON is ASCII-escaped, so a frame is always one
line of data and any text (including a lone surrogate from a model) encodes
safely. Comment lines (`: keep-alive`) are sent while nothing else is, so idle
proxies keep the connection open; SSE parsers ignore them.

Every payload passes through the `Redactor` before it is encoded (T-SEC-03), even
though the graph already redacts its trace events and stream items: errors and the
`done` summary are composed here.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any, Final, Literal

from src.telemetry.redaction import Redactor

FrameEvent = Literal["token", "trace", "citation", "error", "done"]
FRAME_EVENTS: Final[tuple[str, ...]] = FrameEvent.__args__  # type: ignore[attr-defined]

KEEPALIVE: Final = b": keep-alive\n\n"

# Response headers for the event stream: no caching, no transformation, and no
# proxy buffering (nginx-style proxies honor X-Accel-Buffering).
STREAM_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-cache, no-store, no-transform",
    "X-Accel-Buffering": "no",
    "X-Content-Type-Options": "nosniff",
}
MEDIA_TYPE: Final = "text/event-stream"


def finite(value: Any) -> Any:
    """`value` with every NaN or infinite float replaced by None, so it is valid JSON
    for any client (`JSON.parse` rejects NaN and Infinity)."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Mapping):
        return {key: finite(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [finite(item) for item in value]
    return value


def encode(event: FrameEvent, data: Mapping[str, Any], redactor: Redactor) -> bytes:
    """One SSE frame with a redacted JSON payload."""
    if event not in FRAME_EVENTS:
        raise ValueError(f"Unknown SSE frame event: {event}")
    payload = finite(redactor.value(dict(data)))
    text = json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), default=str, allow_nan=False
    )
    return f"event: {event}\ndata: {text}\n\n".encode("ascii")


def parse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse an event stream into (event, data) pairs; comments are skipped.

    Used by tests and the local verifier. It follows the SSE field rules this
    server uses: `event:` and `data:` lines, frames separated by a blank line.
    """
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        event, data_lines = "message", []
        for line in block.split("\n"):
            if not line or line.startswith(":"):
                continue
            name, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if name == "event":
                event = value
            elif name == "data":
                data_lines.append(value)
        if data_lines:
            frames.append((event, json.loads("\n".join(data_lines))))
    return frames
