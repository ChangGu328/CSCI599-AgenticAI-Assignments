"""`GET /api/sessions/{session_id}/messages`: a session's stored conversation (G60).

The page keeps its session ID per tab and calls this route after a reload, so the
conversation continues and the durable memory is visible (rubric audit G60, owner
decision of 2026-10-27T23:45:48Z, ADR 0044). The route reads the checkpointer once,
within the guarded store's own bounds (its connect on first use plus its read; or
`HISTORY_READ_SECONDS` for a store without them), and never starts a turn.

Contract (sent to the page session; `docs/sections/api-and-frontend.md`):

- 200 with `status` `"ok"` (the user and assistant messages, oldest first) or
  `"empty"` (no stored conversation for this ID: never used, expired, dropped from
  in-process memory, or held by another instance with in-process memory);
- assistant messages carry the turn's `citations` (the fields of the live `citation`
  frames), so restored markers render as before;
- at most `HISTORY_MESSAGES_RETURNED` messages and 20,000 characters per text (a cut
  text ends with " [...]"), with `truncated` when either bound cut something; every
  value is redacted;
- 422 `invalid_request` for a malformed ID, 503 `memory_unavailable` when the store
  cannot be read, and 503 `service_unavailable` when the runtime cannot start.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

from langchain_core.messages import AIMessage, HumanMessage

from src.api.runtime import Runtime
from src.state.guard import GuardedSaver, StateStoreError
from src.telemetry.redaction import MAX_STRING_CHARS, Redactor

# The bound on a history read through a store without its own bound. A guarded store
# bounds its calls itself (src/state/guard.py READ_SECONDS): on first use it builds
# its client within one read bound and then reads within another, so the route waits
# twice that bound plus GUARD_MARGIN_SECONDS, and the guard's own timeout always fires
# first and is recorded (review findings B4 and F4).
HISTORY_READ_SECONDS: Final = 5.0
GUARD_MARGIN_SECONDS: Final = 1.0
HISTORY_MESSAGES_RETURNED: Final = 40
TRUNCATION_MARK: Final = " [...]"
# A cut text with its mark stays within the redactor's string bound, which would
# otherwise cut it again.
HISTORY_TEXT_CHARS: Final = MAX_STRING_CHARS - len(TRUNCATION_MARK)
MEMORY_UNAVAILABLE: Final = (
    "Conversation memory could not be read ({kind}), so earlier turns cannot be shown. "
    "You can keep asking; each answer says whether it used earlier turns."
)


class MemoryUnavailable(Exception):
    """The store could not be read; `kind` is the error class name only."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _turn_id(message_id: str | None, suffix: str) -> str | None:
    if not message_id:
        return None
    return message_id.removesuffix(suffix) if message_id.endswith(suffix) else message_id


def _text(message: Any) -> str:
    content = message.content
    return content if isinstance(content, str) else str(message.text)


def _entry(message: Any) -> tuple[dict[str, Any], bool] | None:
    if isinstance(message, HumanMessage):
        role, suffix = "user", "-user"
    elif isinstance(message, AIMessage):
        role, suffix = "assistant", "-assistant"
    else:
        return None
    text = _text(message)
    cut = len(text) > HISTORY_TEXT_CHARS
    if cut:
        text = text[:HISTORY_TEXT_CHARS] + TRUNCATION_MARK
    entry: dict[str, Any] = {"role": role, "turn_id": _turn_id(message.id, suffix), "text": text}
    if role == "assistant":
        citations = message.additional_kwargs.get("citations") or []
        entry["citations"] = [dict(c) for c in citations if isinstance(c, dict)]
    return entry, cut


async def session_history(
    runtime: Runtime, session_id: str, *, busy: bool, redactor: Redactor
) -> dict[str, Any]:
    """The stored conversation of `session_id`. Raises MemoryUnavailable."""
    memory = {
        "backend": runtime.memory.get("backend"),
        "durable": bool(runtime.memory.get("durable")),
    }
    stored: list[Any] = []
    checkpointer = getattr(runtime.graph, "checkpointer", None)
    if checkpointer:
        config: Any = {"configurable": {"thread_id": session_id}}
        bound = HISTORY_READ_SECONDS
        if isinstance(checkpointer, GuardedSaver):
            # The guard bounds the connect and the read itself and records a timeout,
            # so a 503 here matches what /health says; this bound only backs it up,
            # cold store included (review findings B4 and F4).
            bound = 2 * checkpointer.read_seconds + GUARD_MARGIN_SECONDS
        try:
            snapshot = await asyncio.wait_for(runtime.graph.aget_state(config), bound)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - reported as memory_unavailable
            kind = error.kind if isinstance(error, StateStoreError) else type(error).__name__
            raise MemoryUnavailable(kind) from None
        values = snapshot.values if isinstance(snapshot.values, dict) else {}
        stored = list(values.get("messages") or [])
    entries = [entry for entry in (_entry(m) for m in stored) if entry is not None]
    returned = entries[-HISTORY_MESSAGES_RETURNED:]
    payload = {
        "session_id": session_id,
        "status": "ok" if returned else "empty",
        "memory": memory,
        "busy": busy,
        "stored_messages": len(entries),
        "truncated": len(returned) < len(entries) or any(cut for _, cut in returned),
        "messages": [entry for entry, _ in returned],
    }
    value: dict[str, Any] = redactor.value(payload)
    return value
