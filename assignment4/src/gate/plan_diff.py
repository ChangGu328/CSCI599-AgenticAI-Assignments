"""The diff of a stored plan version as gate's plan page lists it (check T-HITL-14; ADR 0090).

desk stores one shape of diff (desk.planning.revision.plan_diff): the indexes of the steps kept unchanged, the steps
removed and added with their arguments, the steps whose expectations changed and, when a plan cites trusted facts,
the changed and the retained citations. gate shares no case code with desk and reads that JSON from the row; every
entry becomes one line, so nothing stored is left out. The values are closed ones that code wrote; the template
escapes them like any other text.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

ARGUMENTS = ("po_number", "needs", "topic")


def _value(value: Any) -> str:
    return ", ".join(str(part) for part in value) if isinstance(value, list) else str(value)


def _arguments(step: Mapping[str, Any]) -> str:
    shown = [f"{name} {_value(step[name])}" for name in ARGUMENTS if step.get(name) is not None]
    if step.get("memory_refs"):
        shown.append(f"trusted facts {_value(step['memory_refs'])}")
    return "; ".join(shown)


def _expects(conditions: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(f"{item.get('predicate')} = {item.get('expected')}" for item in conditions) or "none"


def _lines(diff: Mapping[str, Any], kinds: Mapping[Any, Any]) -> Iterator[tuple[str, Any, Any, str]]:
    for index in diff.get("kept") or []:
        yield "kept", index, kinds.get(index), ""
    for change in ("removed", "added"):
        for step in diff.get(change) or []:
            yield change, step.get("index"), step.get("kind"), _arguments(step)
    for change, key in (("expectation", "expectations"), ("facts", "memory_refs")):
        for item in diff.get(key) or []:
            text = _expects if change == "expectation" else lambda refs: _value(refs) or "none"
            detail = f"{text(item.get('from') or [])} -> {text(item.get('to') or [])}"
            yield change, item.get("index"), item.get("kind"), detail
    for step in diff.get("retained_memory_refs") or []:
        yield "facts_kept", step.get("index"), step.get("kind"), _arguments(step)


def diff_items(diff: Mapping[str, Any] | None, plan: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """One line per entry of a stored diff; the kind of a kept step is read from the version's own steps."""
    kinds = {step.get("index"): (step.get("action") or {}).get("kind") for step in (plan or {}).get("steps") or []}
    return [
        {"change": change, "index": index, "kind": kind, "detail": detail}
        for change, index, kind, detail in _lines(diff or {}, kinds)
    ]
