"""The view that compares the plans of two cases (M8; plan Section 11.2; check T-PLAN-15), read as gate_rw.

It reads every stored plan version of the two cases (cases.plan_versions, written by desk's planner, M4) and
shows them side by side, version by version and step by step: each step's kind, its arguments and the memory
facts it names. A step is marked as differing when the other case has no step at that index in that version,
when the kinds differ, when an argument differs, or when the two steps name different memory facts. The arguments
that name the case's own rows (CASE_OWN: its invoice, purchase order and vendor) are shown and not compared, so
two cases with the same plan show no mark. Nothing is computed by a model; the cells are the stored values.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Final

_PLANS_SQL: Final = """
SELECT case_id, version, parent_version, revision_kind, caused_by, plan, written_by, created_at
FROM cases.plan_versions
WHERE case_id = %s
ORDER BY version
"""


def _loaded(value: Any) -> Mapping[str, Any]:
    data = json.loads(value) if isinstance(value, str) else value
    return data if isinstance(data, Mapping) else {}


def step_cells(step: Mapping[str, Any]) -> dict[str, Any]:
    """A stored step as the view shows it: index, kind, arguments as name=value pairs, memory refs."""
    action = step.get("action") if isinstance(step.get("action"), Mapping) else {}
    assert isinstance(action, Mapping)
    arguments = [
        f"{name}={json.dumps(action[name], sort_keys=True) if not isinstance(action[name], str) else action[name]}"
        for name in sorted(action)
        if name != "kind"
    ]
    refs = step.get("memory_refs") or []
    return {
        "index": step.get("index"),
        "kind": action.get("kind"),
        "arguments": ", ".join(arguments),
        "compared": json.dumps({k: v for k, v in action.items() if k not in CASE_OWN}, sort_keys=True, default=str),
        "memory_refs": [str(value) for value in refs],
    }


CASE_OWN: Final = frozenset({"invoice_id", "po_number", "vendor_id"})


def differs(left: Mapping[str, Any] | None, right: Mapping[str, Any] | None) -> bool:
    if left is None or right is None:
        return True
    return left["compared"] != right["compared"] or sorted(left["memory_refs"]) != sorted(right["memory_refs"])


def compare(first: Sequence[Mapping[str, Any]], second: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One section per version number present in either case, each with its aligned step rows."""
    by_version = [{int(row["version"]): row for row in rows} for rows in (first, second)]
    sections = []
    for version in sorted(set(by_version[0]) | set(by_version[1])):
        sides = [plans.get(version) for plans in by_version]
        steps = [
            {
                int(cells["index"]): cells
                for cells in (step_cells(step) for step in _loaded(side["plan"]).get("steps", []))
            }
            if side is not None
            else {}
            for side in sides
        ]
        rows = []
        for index in sorted(set(steps[0]) | set(steps[1])):
            left, right = steps[0].get(index), steps[1].get(index)
            rows.append({"index": index, "left": left, "right": right, "differs": differs(left, right)})
        sections.append(
            {
                "version": version,
                "meta": [
                    None
                    if side is None
                    else {
                        "parent_version": side["parent_version"],
                        "revision_kind": side["revision_kind"],
                        "written_by": side["written_by"],
                        "created_at": side["created_at"],
                    }
                    for side in sides
                ],
                "rows": rows,
                "marked": sum(1 for row in rows if row["differs"]),
            }
        )
    return sections


def plan_comparison(connection: Any, first: uuid.UUID, second: uuid.UUID) -> dict[str, Any]:
    plans = [list(connection.execute(_PLANS_SQL, [case_id]).fetchall()) for case_id in (first, second)]
    return {
        "cases": [str(first), str(second)],
        "versions": [[int(row["version"]) for row in rows] for rows in plans],
        "sections": compare(plans[0], plans[1]),
    }
