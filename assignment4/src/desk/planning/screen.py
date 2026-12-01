"""The planning partial of the case page: every stored plan version with its trigger and its diff (M4).

The case page's trace panel shows the four labels Plan, Expectation, Verification and Revision as they happen;
this partial shows the stored record behind them, read as desk_rw from cases.plan_versions and
cases.mismatches: for each version its writer (the planner model, the reviser model or code), its steps with
their expectations, the steps a revision kept frozen, the mismatch that caused it (step, predicate, expected,
observed, source) and its diff from the parent (steps added, removed and changed expectations). Every text is
written here by code from closed values; nothing a model or a user wrote is shown.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol
from uuid import UUID

from servicekit.pg import Database

_PLANS = (
    "SELECT p.version, p.parent_version, p.frozen_through, p.revision_kind, p.written_by, p.plan, p.diff,"
    " p.created_at, m.step_index, m.predicate, m.expected, m.observed, m.source, m.detected_by"
    " FROM cases.plan_versions AS p LEFT JOIN cases.mismatches AS m ON m.mismatch_id = p.caused_by"
    " WHERE p.case_id = %s ORDER BY p.version"
)
ARGUMENT_NAMES = ("po_number", "vendor_id", "invoice_id", "needs", "topic")


class PlanDetailReader(Protocol):
    def plans_for(self, case_id: UUID) -> list[dict[str, Any]]: ...


def _argument_text(action: Mapping[str, Any]) -> str:
    parts = []
    for name in ARGUMENT_NAMES:
        value = action.get(name)
        if value is None or name == "vendor_id":
            continue
        parts.append(f"{name} {', '.join(value) if isinstance(value, list) else value}")
    return "; ".join(parts)


def _expects_text(expects: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(f"{item.get('predicate')} = {item.get('expected')}" for item in expects)


def step_rows(plan: Mapping[str, Any], frozen_through: int) -> list[dict[str, Any]]:
    """The steps of a stored plan as the partial lists them."""
    rows = []
    for step in plan.get("steps", []):
        action = step.get("action", {})
        index = int(step.get("index", 0))
        rows.append(
            {
                "index": index,
                "kind": action.get("kind", ""),
                "arguments": _argument_text(action),
                "expects": _expects_text(step.get("expects", [])),
                "memory_refs": step.get("memory_refs", []),
                "frozen": index < frozen_through,
            }
        )
    return rows


def diff_lines(diff: Mapping[str, Any] | None) -> list[str]:
    """The diff of a version from its parent as lines of text."""
    if not diff:
        return []

    def provenance(item: Mapping[str, Any]) -> str:
        return "; trusted facts: " + ", ".join(item["memory_refs"]) if item.get("memory_refs") else ""

    lines = [
        f"removed step {item.get('index')}: {item.get('kind')}" + provenance(item) for item in diff.get("removed", [])
    ]
    lines += [
        f"added step {item.get('index')}: {item.get('kind')}"
        + (f" ({_argument_text(item)})" if _argument_text(item) else "")
        + provenance(item)
        for item in diff.get("added", [])
    ]
    for item in diff.get("retained_memory_refs", []):
        lines.append(f"kept references of step {item['index']} ({item['kind']})" + provenance(item))
    for change in diff.get("memory_refs", []):
        before = ", ".join(change["from"]) or "none"
        after = ", ".join(change["to"]) or "none"
        lines.append(f"trusted facts of step {change['index']} ({change['kind']}): {before} -> {after}")
    lines += [
        f"changed expectation of step {item.get('index')} ({item.get('kind')}): {_expects_text(item.get('from', []))}"
        f" -> {_expects_text(item.get('to', []))}"
        for item in diff.get("expectations", [])
    ]
    return lines


def plan_view(row: Mapping[str, Any]) -> dict[str, Any]:
    plan = row.get("plan") or {}
    trigger = None
    if row.get("predicate") is not None:
        trigger = (
            f"step {row['step_index']}: {row['predicate']} expected {row['expected']}, observed {row['observed']}"
            f" ({row['source']}, found by {row['detected_by']})"
        )
    return {
        "version": row["version"],
        "parent_version": row.get("parent_version"),
        "written_by": row.get("written_by") or "unknown",
        "revision_kind": row.get("revision_kind"),
        "trigger": trigger,
        "steps": step_rows(plan, int(row.get("frozen_through") or 0)),
        "diff": diff_lines(row.get("diff")) if row.get("parent_version") is not None else [],
    }


class PostgresPlanDetailReader:
    """Reads a case's stored plan versions and their triggers as desk_rw."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def plans_for(self, case_id: UUID) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(_PLANS, [case_id]).fetchall()
        return [plan_view(dict(row)) for row in rows]
