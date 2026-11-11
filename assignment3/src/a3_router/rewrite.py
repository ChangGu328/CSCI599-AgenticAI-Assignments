"""Build the request body each backend receives.

Cloud route: the caller's bytes are relayed unchanged unless a rewrite is
needed (a configured model name, the minimum reasoning effort for an auxiliary
call, or removal of reasoning items the cloud cannot accept).

Local route: the model name is replaced, reasoning effort is set to low,
hosted (non-function) tools are dropped and reasoning items that came from the
cloud are removed.

A ``reasoning`` item carries ``encrypted_content`` that only the backend that
produced it can use. The cloud backend produces an opaque token; the local
model returns readable text there. ``is_opaque_token`` tells them apart, so an
item is only ever sent back to the kind of backend that produced it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

LOCAL_REASONING_EFFORT = "low"
REFUSED_CLOUD_EFFORT = "none"
_OPAQUE_TOKEN = re.compile(r"[A-Za-z0-9+/=_-]{40,}")


def is_opaque_token(value: object) -> bool:
    """True for a long unbroken base64-style token, the shape of cloud encrypted reasoning."""
    return isinstance(value, str) and _OPAQUE_TOKEN.fullmatch(value) is not None


def _keep_input_item(item: object, for_cloud: bool, drop_all_reasoning: bool) -> bool:
    if not isinstance(item, dict) or item.get("type") != "reasoning":
        return True
    if "encrypted_content" not in item:
        return True
    if drop_all_reasoning:
        return False
    return is_opaque_token(item["encrypted_content"]) == for_cloud


def _filter_input(body: dict[str, object], for_cloud: bool, drop_all_reasoning: bool) -> bool:
    """Remove reasoning items the target cannot use; return True when any was removed."""
    items = body.get("input")
    if not isinstance(items, list):
        return False
    kept = [item for item in items if _keep_input_item(item, for_cloud, drop_all_reasoning)]
    if len(kept) == len(items):
        return False
    body["input"] = kept
    return True


def _encode(body: Mapping[str, object]) -> bytes:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build_local_body(
    body: Mapping[str, object], local_model: str, crossing_targets: bool = False
) -> bytes:
    """Rewrite a request for the local model (Ollama ``/v1/responses``)."""
    out = dict(body)
    out["model"] = local_model
    reasoning = out.get("reasoning")
    out["reasoning"] = dict(
        reasoning if isinstance(reasoning, dict) else {}, effort=LOCAL_REASONING_EFFORT
    )
    tools = out.get("tools")
    if isinstance(tools, list):
        functions = [t for t in tools if isinstance(t, dict) and t.get("type") == "function"]
        if functions:
            out["tools"] = functions
        else:
            for key in ("tools", "tool_choice", "parallel_tool_calls"):
                out.pop(key, None)
    _filter_input(out, for_cloud=False, drop_all_reasoning=crossing_targets)
    return _encode(out)


def build_cloud_body(
    raw: bytes,
    body: Mapping[str, object],
    model: str,
    auxiliary: bool,
    min_reasoning_effort: str,
    crossing_targets: bool = False,
) -> bytes:
    """Return the cloud request body: ``raw`` itself unless a rewrite is required."""
    out = dict(body)
    changed = False
    if model and out.get("model") != model:
        out["model"] = model
        changed = True
    reasoning = out.get("reasoning")
    if (
        auxiliary
        and isinstance(reasoning, dict)
        and reasoning.get("effort") == REFUSED_CLOUD_EFFORT
    ):
        # The cloud refuses effort "none" for some models (HTTP 403 in the M1 spike).
        out["reasoning"] = dict(reasoning, effort=min_reasoning_effort)
        changed = True
    if _filter_input(out, for_cloud=True, drop_all_reasoning=crossing_targets):
        changed = True
    return _encode(out) if changed else raw
