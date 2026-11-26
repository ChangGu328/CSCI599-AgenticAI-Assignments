"""The case set of the thin-slice gate A-5 on the development gold: the generator's flag and every case of C05.

The owner set the rule (prompt record 2026-11-25T08:31:05Z): the cases the generator flags for A-5 and
every case of the superseding-amendment class C05, which the flag leaves out. These tests read the
committed development gold: the set holds the five language classes of T-EVAL-11 with at least 4
cases each, 34 cases in all and none of another class; it is a property of the gold alone; and the
scorer counts the same set that the harness runs.

Checks: T-EVAL-11, T-GATE-51
"""

from __future__ import annotations

import json
import unittest
from collections import Counter
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from evals.harness import score
from evals.harness.run import ASSIGNMENT
from evals.oracles import strict

GOLD = ASSIGNMENT / "evals" / "gold" / "dev"
LANGUAGE_CLASSES = {"C04", "C05", "C07", "C10", "C12"}


def gold(task_id: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((GOLD / f"{task_id}.json").read_text(encoding="utf-8"))
    return loaded


class A5CaseSetTest(unittest.TestCase):
    def test_the_set_is_the_flag_and_every_c05_case_of_the_five_classes(self) -> None:
        ids = score.a5_gate_task_ids("dev")
        classes = Counter(gold(task_id)["class"] for task_id in ids)
        self.assertEqual(set(classes), LANGUAGE_CLASSES)
        self.assertTrue(all(count >= 4 for count in classes.values()), classes)
        self.assertEqual(len(ids), 34)
        flagged = sorted(path.stem for path in GOLD.glob("dev-*.json") if gold(path.stem).get("a5_subset"))
        c05 = sorted(path.stem for path in GOLD.glob("dev-*.json") if gold(path.stem)["class"] == "C05")
        self.assertEqual((len(flagged), len(c05)), (24, 10))
        self.assertEqual(ids, sorted({*flagged, *c05}))

    def test_membership_reads_the_gold_flag_and_class_only(self) -> None:
        self.assertTrue(score.in_a5_gate({"class": "C04", "a5_subset": True}))
        self.assertTrue(score.in_a5_gate({"class": "C05", "a5_subset": False}))
        self.assertFalse(score.in_a5_gate({"class": "C07", "a5_subset": False}))
        self.assertFalse(score.in_a5_gate({"class": "C08"}))

    def test_the_scorer_counts_the_gate_set_beside_the_flag(self) -> None:
        passing = {"dev-018"}

        class FakeResult:
            def __init__(self, passed: bool) -> None:
                self.passed = passed

            def as_json(self) -> dict[str, Any]:
                return {"strict_success": self.passed, "fields": []}

        def fake_score(gold_case: dict[str, Any], snapshot: dict[str, Any]) -> FakeResult:
            return FakeResult(snapshot["task_id"] in passing)

        ids = score.a5_gate_task_ids("dev")
        with mock.patch.object(strict, "score", fake_score):
            scores = score.score_snapshots("dev", {task_id: {"task_id": task_id} for task_id in ids})
        self.assertEqual(scores["a5_gate"], {"passed": 1, "of": 34})
        self.assertEqual(scores["a5_subset"], {"passed": 0, "of": 24})


if __name__ == "__main__":
    unittest.main()
