"""Negative controls for the local T-PLAN-10 evidence reader; these fabricated records are not a Compose run."""

from __future__ import annotations

import unittest
from copy import deepcopy
from typing import Any

from m4_budget_contract import BudgetEvidenceError, check_chain, checkpoint_pair


class BudgetEvidenceTest(unittest.TestCase):
    """Checks: T-PLAN-10"""

    def checkpoint(self) -> dict[str, Any]:
        return {
            "case_id": "case-fixture",
            "run_id": "budget-fixture",
            "checkpoint_id": "saved-at-second-mismatch",
            "next_nodes": ["replan"],
            "status": "open",
            "versions": [1, 2],
            "mismatch_ids": ["m1", "m2"],
            "budget_use": {"revisions": 1, "steps": 5},
        }

    def chain(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        predicate = "receipts_cover_invoiced_quantity"
        steps = [{"index": 0, "kind": "load_receipts", "expects": [{"predicate": predicate, "expected": True}]}]
        versions = [
            {"version": n, "parent": n - 1 or None, "trigger": f"m{n - 1}" if n > 1 else None, "steps": steps}
            for n in range(1, 4)
        ]
        misses = [
            {
                "id": f"m{n}",
                "plan_version": n,
                "step_index": 0,
                "predicate": predicate,
                "source": "ledger_state",
                "detected_by": "check",
                "expected": True,
                "observed": False,
                "evidence_ids": [f"receipt-{n}"],
            }
            for n in range(1, 4)
        ]
        return versions, misses

    def test_equal_mid_run_checkpoints_and_complete_version_chain(self) -> None:
        before = self.checkpoint()
        checkpoint_pair(before, deepcopy(before), 2)
        check_chain(2, *self.chain())  # Bound of two: the checker does not assume the production default of three.

    def test_reset_counter_wrong_checkpoint_or_lost_history_is_not_continuity(self) -> None:
        before = self.checkpoint()
        changes: list[dict[str, Any]] = [
            {"budget_use": {"revisions": 0, "steps": 5}},
            {"checkpoint_id": "other"},
            {"case_id": "other"},
            {"run_id": "other"},
            {"next_nodes": []},
            {"mismatch_ids": ["m2"]},
        ]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(BudgetEvidenceError):
                checkpoint_pair(before, {**before, **change}, 2)

    def test_restart_at_zero_or_at_the_limit_does_not_exercise_a_live_budget(self) -> None:
        for used in (0, 2):
            snap = self.checkpoint()
            snap["budget_use"]["revisions"] = used
            with self.subTest(used=used), self.assertRaises(BudgetEvidenceError):
                checkpoint_pair(snap, deepcopy(snap), 2)

    def test_empty_excess_or_unlinked_history_is_refused(self) -> None:
        versions, misses = self.chain()
        for v, m in (
            ([], []),
            (versions[:-1], misses),
            (versions, misses[:-1]),
            ([*versions, versions[-1]], misses),
            (versions, [misses[0], misses[0], misses[2]]),
            ([versions[0], {**versions[1], "trigger": "unrelated"}, versions[2]], misses),
        ):
            with self.subTest(versions=len(v), misses=len(m)), self.assertRaises(BudgetEvidenceError):
                check_chain(2, v, m)

    def test_an_actual_observation_not_a_missing_value_or_unrelated_failure_is_required(self) -> None:
        versions, misses = self.chain()
        changes: list[dict[str, Any]] = [
            {"observed": None},
            {"observed": True},
            {"source": "evidence_gap"},
            {"step_index": -1},
            {"evidence_ids": []},
        ]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(BudgetEvidenceError):
                check_chain(2, versions, [{**misses[0], **change}, *misses[1:]])
