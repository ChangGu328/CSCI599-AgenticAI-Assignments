"""Synthetic Responses replies for the case where no backend can answer.

Hermes retries a failed model endpoint for about five minutes, so the proxy
answers at once with a normal, well-formed assistant message instead of an
HTTP error. The event sequence mirrors a real streamed text reply.
"""

from __future__ import annotations

import json
import time
import uuid

UNAVAILABLE_MESSAGE = "The model backends are unavailable right now. Please try again shortly."
SYNTHETIC_MODEL = "a3-router-unavailable"


def _message_item(item_id: str, text: str, status: str) -> dict[str, object]:
    content: list[dict[str, object]] = []
    if status == "completed":
        content.append({"type": "output_text", "text": text, "annotations": [], "logprobs": []})
    return {
        "id": item_id,
        "type": "message",
        "role": "assistant",
        "status": status,
        "content": content,
    }


def build_response(text: str = UNAVAILABLE_MESSAGE, completed: bool = True) -> dict[str, object]:
    """A Responses API object carrying one assistant text message."""
    token = uuid.uuid4().hex[:24]
    output = [_message_item("msg_" + token, text, "completed")] if completed else []
    usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    return {
        "id": "resp_" + token,
        "object": "response",
        "created_at": int(time.time()),
        "status": "completed" if completed else "in_progress",
        "error": None,
        "incomplete_details": None,
        "model": SYNTHETIC_MODEL,
        "output": output,
        "parallel_tool_calls": True,
        "store": False,
        "tool_choice": "auto",
        "tools": [],
        "usage": usage if completed else None,
    }


def build_json(text: str = UNAVAILABLE_MESSAGE) -> bytes:
    """Body for a non-streaming request."""
    return json.dumps(build_response(text), separators=(",", ":")).encode("ascii")


def build_sse(text: str = UNAVAILABLE_MESSAGE) -> bytes:
    """Body for a streaming request: created ... output_text delta/done ... completed."""
    final = build_response(text)
    started = dict(final, status="in_progress", output=[], usage=None)
    output = final["output"]
    assert isinstance(output, list)
    item_done = output[0]
    item_id = item_done["id"]
    part_done = item_done["content"][0]
    part_added = dict(part_done, text="")
    position = {"item_id": item_id, "output_index": 0, "content_index": 0}
    events: list[tuple[str, dict[str, object]]] = [
        ("response.created", {"response": started}),
        ("response.in_progress", {"response": started}),
        (
            "response.output_item.added",
            {"output_index": 0, "item": _message_item(item_id, text, "in_progress")},
        ),
        ("response.content_part.added", dict(position, part=part_added)),
        ("response.output_text.delta", dict(position, delta=text, logprobs=[])),
        ("response.output_text.done", dict(position, text=text, logprobs=[])),
        ("response.content_part.done", dict(position, part=part_done)),
        ("response.output_item.done", {"output_index": 0, "item": item_done}),
        ("response.completed", {"response": final}),
    ]
    blocks: list[str] = []
    for sequence, (name, fields) in enumerate(events):
        payload = dict(fields, type=name, sequence_number=sequence)
        blocks.append(f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n")
    return "".join(blocks).encode("ascii")
