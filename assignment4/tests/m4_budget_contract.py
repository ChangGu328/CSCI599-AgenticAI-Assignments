"""Independent, offline verdict for the T-PLAN-10 evidence. It never trusts a report's own 'passed' flag.

Replay a saved trace with: python3 tests/m4_budget_contract.py PATH. Only the standard library is needed.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


class BudgetEvidenceError(ValueError):
    """An observation required by the restart/budget contract is absent or inconsistent."""


def require(value: object, detail: str) -> None:
    if not value:
        raise BudgetEvidenceError(detail)


def checkpoint_pair(before: Mapping[str, Any], after: Mapping[str, Any], bound: int) -> None:
    used = before["budget_use"]["revisions"]
    require(type(used) is int and 0 < used < bound, "restart must lie strictly between two revisions")
    require(before["checkpoint_id"] and before["case_id"] and before["run_id"], "checkpoint lacks identity")
    require(before["next_nodes"] == ["replan"] and before["status"] == "open", "case was not waiting at replan")
    require(before["versions"] == list(range(1, used + 2)), "counter and pre-restart versions disagree")
    require(len(before["mismatch_ids"]) == used + 1, "the next failed postcondition was not checkpointed")
    require(dict(before) == dict(after), "new desk did not read the identical checkpoint and budget before tick")


def check_chain(bound: int, versions: Sequence[Mapping[str, Any]], misses: Sequence[Mapping[str, Any]]) -> None:
    numbers = list(range(1, bound + 2))
    require([v["version"] for v in versions] == numbers, "missing, duplicated or excess plan version")
    require([m["plan_version"] for m in misses] == numbers, "not exactly one mismatch for each plan version")
    require(len({m["id"] for m in misses}) == len(numbers), "mismatch id reused")
    for i, (version, m) in enumerate(zip(versions, misses, strict=True)):
        require(
            version["parent"] == (i or None) and version["trigger"] == (misses[i - 1]["id"] if i else None),
            "revision is not a child of the previous plan triggered by its recorded mismatch",
        )
        require(
            type(m["step_index"]) is int and 0 <= m["step_index"] < len(version["steps"]), "invalid failed step index"
        )
        step = version["steps"][m["step_index"]]
        require(step["index"] == m["step_index"] and step["kind"] == "load_receipts", "wrong failed step")
        require(
            {"predicate": m["predicate"], "expected": m["expected"]} in step["expects"],
            "mismatch not a step expectation",
        )
        require(
            m["predicate"] == "receipts_cover_invoiced_quantity" and m["expected"] is True and m["observed"] is False,
            "the fixture did not repeatedly fail its genuine receipt postcondition",
        )
        require(
            m["source"] == "ledger_state" and m["detected_by"] == "check" and m["evidence_ids"],
            "missing ledger observation",
        )


def verify(r: Mapping[str, Any]) -> None:
    bound = r["limits"]["revisions"]
    require(type(bound) is int and bound >= 2, "no usable recorded revision budget")
    boots, containers = r["boots"], r["containers"]
    require(len(boots) == len(containers) == 2, "need two actual desk starts")
    old, new = containers
    require(
        old["id"] == new["id"]
        and old["image"] == new["image"] == r["image_id"]
        and old["started_at"] < new["started_at"],
        "not a physical restart of this Compose service container",
    )
    require(
        boots[0]["process"] != boots[1]["process"]
        and all(old["id"].startswith(b["process"].split(":")[0]) for b in boots),
        "missing independent in-container process change",
    )
    require(
        boots[0]["checkpoint"] is None and boots[0]["desk_sha256"] == boots[1]["desk_sha256"] == r["desk_sha256"],
        "unexpected initial checkpoint or changed service source",
    )
    before, final = r["before"], r["final"]
    checkpoint_pair(before, boots[1]["checkpoint"], bound)
    require(before == r["after_restart_before_tick"], "host checkpoint inspection disagrees with new process")
    require(
        before["case_id"] == final["case_id"] == r["case_id"] and before["run_id"] == final["run_id"] == r["run_id"],
        "case/run mismatch",
    )
    require(
        r["tick"]["resumed"] == "from its last checkpoint"
        and r["tick"]["outcome"] == "parked"
        and r["tick"]["reason"] == "budget_exhausted",
        "tick did not resume and park the same case",
    )
    require(
        final["status"] == "parked" and final["park_reason"] == "budget_exhausted" and final["next_nodes"] == [],
        "not terminally parked",
    )
    require(
        r["case_row"] == {"status": "parked", "park_reason": "budget_exhausted", "final_outcome": None},
        "wrong database case outcome",
    )
    require(
        final["budget_use"]["revisions"] == bound and final["budget_use"]["steps"] < r["limits"]["steps"],
        "did not exhaust exactly the revision budget independently of the step limit",
    )
    require(
        not any(final[k] for k in ("has_proposal", "has_approval_request", "has_decision")),
        "case produced a decision/proposal",
    )
    require(
        r["effects"] == {"decisions": 0, "approval_requests": 0, "payments": 0},
        "decision, approval request or payment exists",
    )
    versions, misses = r["versions"], r["mismatches"]
    check_chain(bound, versions, misses)
    ids = [m["id"] for m in misses]
    require(
        final["mismatch_ids"] == ids and before["mismatch_ids"] == ids[: len(before["mismatch_ids"])],
        "checkpoint lost mismatch history",
    )
    require(final["versions"] == [v["version"] for v in versions], "checkpoint and immutable version rows disagree")
    used = before["budget_use"]["revisions"]
    expected = [(boots[0]["process"], "repeat", i) for i in range(used)]
    expected.append((boots[0]["process"], "pause", used))
    expected.extend((boots[1]["process"], "repeat", i) for i in range(used, bound))
    entries = r["reviser_entries"]
    require(
        [(e["process"], e["action"], e["used"]) for e in entries] == expected,
        "reviser reset, skipped or ran past its budget",
    )
    for e in entries:
        require(
            e["limit_revisions"] == bound
            and e["limit_steps"] == r["limits"]["steps"]
            and e["steps"] < e["limit_steps"],
            "effective limits drifted or the step budget was exhausted",
        )
        require(
            e["plan_version"] == e["used"] + 1 and e["mismatch_id"] == ids[e["used"]],
            "reviser saw the wrong failed version",
        )
    receipts = r["receipt_observations"]
    require(
        len(receipts) == len(misses)
        and all(
            type(t["compared"]) is int and type(t["covered"]) is int and 0 <= t["covered"] < t["compared"]
            for t in receipts
        ),
        "receipt results do not establish a failed postcondition on every version",
    )
    require(
        len({t["id"] for t in receipts}) == len(receipts)
        and all(t["id"] in m["evidence_ids"] for t, m in zip(receipts, misses, strict=True)),
        "mismatch is not linked to its own observed failed ledger operation",
    )
    phases: list[tuple[str, int | None]] = []
    for n in range(1, bound + 2):
        phases.extend([("plan_created" if n == 1 else "plan_revised", n), ("mismatch_recorded", n)])
    phases.append(("case_parked", None))
    trace = r["trace"]
    require(
        [(e["phase"], e["version"]) for e in trace] == phases, "case trace does not show every failed version in order"
    )
    parking = f"revision budget exhausted after {bound} revision(s); {bound + 1} mismatch(es) for a person"
    require(
        trace[-1]["node"] == "replan" and trace[-1]["summary"] == parking,
        "not a revision-budget park from the real node",
    )
    require(
        r["case_view"]["mismatch_summaries"] == [e["summary"] for e in trace if e["phase"] == "mismatch_recorded"]
        and r["case_view"]["mismatches_in_html"] == len(ids)
        and r["case_view"]["park_summary"] == parking,
        "human case page does not expose the complete mismatch history and escalation",
    )
    require(
        r["second_tick_case_items"] == [] and final == r["after_idle_tick"],
        "the parked case resumed or changed on another tick",
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("supply one T-PLAN-10 trace JSON file")
    data = json.loads(Path(sys.argv[1]).read_bytes())
    verify(data["observations"])
    print("PASS T-PLAN-10 evidence replay")
