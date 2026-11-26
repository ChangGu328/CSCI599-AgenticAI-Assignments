"""scripts/check_results.py: the checks of a milestone are read from the test plan, and a check's offline
part passes only when it has tagged tests and every one of them passed."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_results.py"
SPEC = importlib.util.spec_from_file_location("check_results", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
check_results = importlib.util.module_from_spec(SPEC)
sys.modules["check_results"] = check_results
SPEC.loader.exec_module(check_results)

PLAN = """
| ID | Check | Method | Pass condition | Milestone | Requirements | Source |
|---|---|---|---|---|---|---|
| T-GATE-12 | a | b | c | M3 | X-01 | s |
| T-GATE-13 | a | b | c | M3 | X-01 | s |
| T-RAG-02 | a | b | c | M5 | X-02 | s |
"""


class CheckResultsTest(unittest.TestCase):
    def test_the_milestone_rows_of_the_test_plan_are_its_checks(self) -> None:
        self.assertEqual(check_results.milestone_checks("M3", PLAN), ["T-GATE-12", "T-GATE-13"])
        self.assertEqual(check_results.milestone_checks("M5", PLAN), ["T-RAG-02"])
        self.assertEqual(check_results.milestone_checks("M9", PLAN), [])

    def test_a_check_passes_only_when_every_tagged_test_passed(self) -> None:
        by_check = {
            "T-GATE-12": ["tests::a.A.test_one", "tests::a.A.test_two"],
            "T-GATE-13": ["tests::b.B.test_one"],
            "T-GATE-14": ["tests::c.C.test_one"],
        }
        outcomes = {
            "a.A.test_one": {"outcome": "passed"},
            "a.A.test_two": {"outcome": "passed"},
            "b.B.test_one": {"outcome": "skipped", "detail": "no database"},
        }
        judged = check_results.judge(["T-GATE-12", "T-GATE-13", "T-GATE-14", "T-GATE-15"], by_check, outcomes)
        self.assertTrue(judged["T-GATE-12"]["passed"])
        self.assertEqual(judged["T-GATE-12"]["counts"], {"passed": 2})
        self.assertFalse(judged["T-GATE-13"]["passed"])
        self.assertFalse(judged["T-GATE-14"]["passed"])
        self.assertEqual(judged["T-GATE-14"]["tests"], {"c.C.test_one": {"outcome": "not run"}})
        self.assertFalse(judged["T-GATE-15"]["passed"])
        self.assertEqual(judged["T-GATE-15"]["tagged_tests"], 0)


if __name__ == "__main__":
    unittest.main()
