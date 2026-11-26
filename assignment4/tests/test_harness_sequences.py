"""The two-session sequence harness (evals/harness/sequences.py): its pure parts, without services.

The run itself is an evaluation run through the services (T-MEM-02) and drills on Compose and on the deployed
topology (T-MEM-01, T-MEM-03); these tests cover the recall checks and the reading of plan steps, which decide
whether a session-2 plan names the session-1 fact (ADR 0040, item 5).

Checks: T-MEM-02, T-MEM-01, T-MEM-03
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

try:
    from evals.harness import sequences
except ImportError as error:  # httpx is a runtime package of the locked environment
    import os

    if os.environ.get("A4_REQUIRE_APP_PACKAGES") == "1":
        raise
    raise unittest.SkipTest(f"the harness needs the locked environment ({error})") from error


class SequenceHarnessTests(unittest.TestCase):
    def test_fact_ids_come_from_the_memory_refs_of_the_plan_steps(self) -> None:
        plan = {"steps": [{"index": 0, "memory_refs": []}, {"index": 1, "memory_refs": ["f-1", "f-2"]}, {}]}
        self.assertEqual(sequences.fact_ids_in_plan(plan), ["f-1", "f-2"])

    def test_s_pos_passes_only_when_session_two_names_the_session_one_fact(self) -> None:
        named = sequences.recall_checks("S-POS", ["f-1"], ["f-1"], ["f-1"], [], [], ablated=False)
        self.assertTrue(named["passed"])
        unnamed = sequences.recall_checks("S-POS", ["f-1"], [], ["f-1"], [], [], ablated=False)
        self.assertFalse(unnamed["passed"])

    def test_s_other_and_s_stale_fail_on_another_vendors_fact_or_a_left_out_precedent(self) -> None:
        other = sequences.recall_checks("S-OTHER", [], ["f-a"], [], [], ["f-a"], ablated=False)
        self.assertFalse(other["passed"])
        stale = sequences.recall_checks("S-STALE", [], ["p-1"], [], ["p-1"], [], ablated=False)
        self.assertFalse(stale["passed"])
        clean = sequences.recall_checks("S-STALE", [], [], [], ["p-1"], [], ablated=False)
        self.assertTrue(clean["passed"])

    def test_an_ablated_plan_may_name_no_memory_fact(self) -> None:
        self.assertTrue(sequences.recall_checks("S-POS", ["f-1"], [], [], [], [], ablated=True)["passed"])
        self.assertFalse(sequences.recall_checks("S-POS", ["f-1"], ["f-1"], [], [], [], ablated=True)["passed"])

    def test_the_development_sequences_are_found_with_both_sessions(self) -> None:
        loaded = sequences.load_sequences("dev")
        self.assertEqual(len(loaded), 30)
        for sequence in loaded:
            with self.subTest(sequence=sequence["sequence_id"]):
                self.assertEqual(sequences.session(sequence, 1)["task"]["schema"], "a4-task/1")
                self.assertEqual(sequences.session(sequence, 2)["task"]["schema"], "a4-task/1")
