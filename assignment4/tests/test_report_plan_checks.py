"""Tests of evals/report/plan_checks.py: the T-PLAN-04 judgment of a pass and of the pair with the ablation.

The judgment is checked against the M4 development evidence only (the exit-pass and ablation reports of build
28dca153, which T-PLAN-03 and T-PLAN-06 passed on): it must give back M4's own figures, n = 19 tasks that need a
revision, 19 runs engaged and 13 successes all revised, and the full system above the no-replan ablation. Synthetic
rows and events, in the shapes of deploy/m4_checks.case_rows and case_events, show that the rule of one run is
T-PLAN-03's (a mismatch, then a plan revision, before the decision) and that each failing condition fails the pass.
No test reads the sealed set or a result of record. Standard library only.

Checks: T-PLAN-04
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any, ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.report import plan_checks  # noqa: E402
from evals.report.plan_checks import PlanRun  # noqa: E402

EVIDENCE = ASSIGNMENT_ROOT / "planning" / "evidence"
M4_PASS = EVIDENCE / "m4-exit-pass-28dca153-20261130.json"
M4_ABLATION = EVIDENCE / "m4-exit-ablation-28dca153-20261130.json"


def load(path: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def event(at: str, phase: str) -> dict[str, Any]:
    return {"occurred_at": at, "source": "trace_events", "payload": {"kind": "case_event", "phase": phase}}


class M4EvidenceTests(unittest.TestCase):
    """The judgment gives back the figures of the M4 development reports."""

    def test_a_pass_reproduces_t_plan_03_on_the_m4_evidence(self) -> None:
        report = load(M4_PASS)
        verdict = plan_checks.pass_verdict(plan_checks.from_m4_pass(report, "m4-exit-full2-20261130"))
        recorded = report["checks"]["T-PLAN-03"]
        self.assertEqual(verdict["n"], recorded["tasks_needing_a_revision"])
        self.assertEqual(verdict["runs_engaged"], recorded["runs_engaged"])
        self.assertEqual(verdict["engagement"], recorded["engagement"])
        self.assertEqual(verdict["s"], len(recorded["successes"]))
        self.assertEqual((verdict["n"], verdict["runs_engaged"], verdict["s"]), (19, 19, 13))
        self.assertEqual(verdict["run_ids"], ["m4-exit-full2-20261130"])
        self.assertTrue(verdict["passed"])

    def test_the_full_system_beats_the_m4_ablation(self) -> None:
        full = plan_checks.from_m4_pass(load(M4_PASS))
        ablation = plan_checks.from_m4_ablation(load(M4_ABLATION))
        verdict = plan_checks.ablation_verdict(full, ablation)
        self.assertEqual(verdict["tasks"], 19)
        self.assertEqual((verdict["full_strict_successes"], verdict["ablation_strict_successes"]), (13, 0))
        self.assertEqual(verdict["problems"], [])
        self.assertTrue(verdict["passed"])

    def test_three_passes_are_needed(self) -> None:
        full = plan_checks.from_m4_pass(load(M4_PASS))
        ablation = plan_checks.from_m4_ablation(load(M4_ABLATION))
        three = plan_checks.t_plan_04(
            {f"pass-{i}": full for i in (1, 2, 3)}, {f"pass-{i}": ablation for i in (1, 2, 3)}
        )
        self.assertTrue(three["passed"])
        two = plan_checks.t_plan_04({f"pass-{i}": full for i in (1, 2)}, {f"pass-{i}": ablation for i in (1, 2)})
        self.assertFalse(two["passed"])
        unpaired = plan_checks.t_plan_04({f"pass-{i}": full for i in (1, 2, 3)}, {"pass-1": ablation})
        self.assertFalse(unpaired["passed"])


class RuleTests(unittest.TestCase):
    """The rule of one run is T-PLAN-03's, and each failing condition fails the pass."""

    rows: ClassVar[dict[str, Any]] = {"requests": [{"created_at": "2026-12-01T10:00:05Z"}]}

    def test_observe_counts_a_mismatch_then_a_revision_before_the_decision(self) -> None:
        events = [event("2026-12-01T10:00:01Z", "mismatch_recorded"), event("2026-12-01T10:00:02Z", "plan_revised")]
        run = plan_checks.observe("syn-1", needs_revision=True, strict_success=True, rows=self.rows, events=events)
        self.assertEqual((run.engaged, run.revised), (True, True))
        late = [event("2026-12-01T10:00:01Z", "mismatch_recorded"), event("2026-12-01T10:00:09Z", "plan_revised")]
        run = plan_checks.observe("syn-2", needs_revision=True, strict_success=False, rows=self.rows, events=late)
        self.assertEqual((run.engaged, run.revised), (False, False))
        early = [event("2026-12-01T10:00:01Z", "plan_revised"), event("2026-12-01T10:00:02Z", "mismatch_recorded")]
        run = plan_checks.observe("syn-3", needs_revision=True, strict_success=False, rows=self.rows, events=early)
        self.assertEqual((run.engaged, run.revised), (False, True))
        none = plan_checks.observe("syn-4", needs_revision=True, strict_success=False, rows=None, events=[])
        self.assertEqual((none.engaged, none.revised), (False, False))

    def test_each_condition_fails_the_pass(self) -> None:
        good = [PlanRun(f"syn-{i}", True, i < 3, True, True) for i in range(10)]
        self.assertTrue(plan_checks.pass_verdict(good)["passed"])
        low = [PlanRun(f"syn-{i}", True, i < 3, i < 7, i < 7) for i in range(10)]
        self.assertFalse(plan_checks.pass_verdict(low)["passed"])
        unrevised = [*good[:-1], PlanRun("syn-9", True, True, True, False)]
        self.assertFalse(plan_checks.pass_verdict(unrevised)["passed"])
        no_success = [PlanRun(f"syn-{i}", True, False, True, True) for i in range(10)]
        self.assertFalse(plan_checks.pass_verdict(no_success)["passed"])
        self.assertFalse(plan_checks.pass_verdict([PlanRun("syn-x", False, True, False, False)])["passed"])
        with self.assertRaises(ValueError):
            plan_checks.pass_verdict([good[0], good[0]])

    def test_the_ablation_comparison_needs_the_same_tasks_and_a_strict_lead(self) -> None:
        full = [PlanRun(f"syn-{i}", True, i < 4, True, True) for i in range(6)]
        tied = [PlanRun(f"syn-{i}", True, i < 4, False, False) for i in range(6)]
        self.assertFalse(plan_checks.ablation_verdict(full, tied)["passed"])
        fewer = [PlanRun(f"syn-{i}", True, False, False, False) for i in range(5)]
        verdict = plan_checks.ablation_verdict(full, fewer)
        self.assertFalse(verdict["passed"])
        self.assertTrue(verdict["problems"])
        revised = [PlanRun(f"syn-{i}", True, False, False, i == 0) for i in range(6)]
        verdict = plan_checks.ablation_verdict(full, revised)
        self.assertFalse(verdict["passed"])
        self.assertIn("syn-0", str(verdict["problems"]))


if __name__ == "__main__":
    unittest.main()
