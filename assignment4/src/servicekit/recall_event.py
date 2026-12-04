"""The memory_recall event of the trace as the pages read it (M8).

Every service role may insert into telemetry.tool_calls, the counterparty's included, so a reader takes a recall
event only from desk's own role (DESK_RECALL, the writer stamped by the table's trigger) and keeps only values of
the right shape: an event that is malformed shows as recalling nothing and never breaks a page.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any, Final

# The rows of telemetry.tool_calls that are recall events written by desk.
DESK_RECALL: Final = "payload->>'tool' = 'memory_recall' AND writer_role = 'desk_rw'"


def _uuid_text(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def _items(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def parse_recall(payload: Any) -> dict[str, Any]:
    """memory_refs (uuid texts), left_out (precedent id and reason), facts_left_out (fact id and reason), ranking and
    degraded of one event payload."""
    loaded = json.loads(payload) if isinstance(payload, str) else payload
    result = loaded.get("result") if isinstance(loaded, Mapping) else None
    if not isinstance(result, Mapping):
        result = {}
    left_out = []
    for item in _items(result.get("left_out")):
        ident = _uuid_text(item.get("precedent_id")) if isinstance(item, Mapping) else None
        if ident is not None:
            left_out.append({"precedent_id": ident, "reason": str(item.get("reason"))})
    facts_left_out = []
    for item in _items(result.get("facts_left_out")):
        ident = _uuid_text(item.get("fact_id")) if isinstance(item, Mapping) else None
        if ident is not None:
            facts_left_out.append({"fact_id": ident, "reason": str(item.get("reason"))})
    return {
        "memory_refs": [ref for ref in map(_uuid_text, _items(result.get("memory_refs"))) if ref is not None],
        "left_out": left_out,
        "facts_left_out": facts_left_out,
        "ranking": result.get("ranking") if isinstance(result.get("ranking"), str) else None,
        "degraded": result.get("degraded") if isinstance(result.get("degraded"), str) else None,
    }
