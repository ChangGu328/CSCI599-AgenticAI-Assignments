"""Tests of evals/thin_slice_classes.py, the class and label check of the A-5 thin-slice gate.

Standard library only. Every result file and gold file is a synthetic fixture written to a temporary directory;
no test reads the development set or a real harness result.

Checks: T-EVAL-11
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals import thin_slice_classes as classes  # noqa: E402
from evals.world import vocab  # noqa: E402

# Class codes of the generator (vocab.CLASS_CODES): the five language classes and one other.
VOLUME, AMENDMENT, DISCOUNT, UNIT, FREIGHT, CLEAN = "C04", "C05", "C07", "C10", "C12", "C01"
PASSING = {VOLUME: 5, AMENDMENT: 5, DISCOUNT: 5, UNIT: 5, FREIGHT: 4}


def plan_cases(counts: dict[str, int], start: int = 1) -> list[tuple[str, str]]:
    """(task id, class code) pairs, numbered from start."""
    cases = []
    number = start
    for code, count in counts.items():
        for _ in range(count):
            cases.append((f"fix-{number:03d}", code))
            number += 1
    return cases


class Fixture:
    """A temporary gold root with the given cases, and result files built on them."""

    def __init__(self, directory: Path, cases: Sequence[tuple[str, str]], flagged: set[str] | None = None) -> None:
        self.gold_root = directory / "gold"
        (self.gold_root / "fix").mkdir(parents=True)
        for task_id, code in cases:
            gold = {"task_id": task_id, "class": code, "a5_subset": flagged is None or task_id in flagged}
            (self.gold_root / "fix" / f"{task_id}.json").write_text(json.dumps(gold), encoding="ascii")
        self.cases = list(cases)

    def result(self, label: object = "single run", **extra: Any) -> dict[str, Any]:
        value: dict[str, Any] = {
            "schema": classes.RESULT_SCHEMA,
            "set": "fix",
            "run_id": "fixture-run",
            "tasks": [{"task_id": task_id} for task_id, _ in self.cases],
            "label": label,
        }
        value.update(extra)
        return value

    def check(self, result: dict[str, Any], subset: str = "file") -> dict[str, Any]:
        return classes.check(
            result, result_path="fixture.json", result_sha256="0" * 64, gold_root=self.gold_root, subset=subset
        )


def failed(report: dict[str, Any]) -> list[str]:
    return [entry["name"] for entry in report["checks"] if not entry["passed"]]


class ThinSliceClassesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def fixture(self, counts: dict[str, int], flagged: set[str] | None = None) -> Fixture:
        return Fixture(self.root, plan_cases(counts), flagged)

    def test_the_five_classes_with_enough_cases_and_the_label_pass(self) -> None:
        fixture = self.fixture(PASSING)
        report = fixture.check(fixture.result())
        self.assertTrue(report["passed"], failed(report))
        self.assertEqual(len(report["judged_cases"]), 24)
        self.assertEqual(report["checks"][1]["cases_per_class"]["freight_or_tax_not_billable"], 4)
        self.assertEqual(report["fields_the_harness_must_add"], [])

    def test_a_missing_class_fails_the_class_set_and_the_per_class_count(self) -> None:
        fixture = self.fixture({VOLUME: 6, DISCOUNT: 6, UNIT: 6, FREIGHT: 6})
        report = fixture.check(fixture.result())
        self.assertFalse(report["passed"])
        self.assertEqual(
            failed(report),
            [
                "the judged cases' classes are exactly the five classes that need contract language",
                "each of the five classes has at least 4 cases",
            ],
        )
        self.assertIn("class superseding_amendment has no judged case", report["checks"][0]["problems"])

    def test_three_cases_of_one_class_fail(self) -> None:
        fixture = self.fixture({VOLUME: 6, AMENDMENT: 6, DISCOUNT: 6, UNIT: 6, FREIGHT: 3})
        self.assertEqual(failed(fixture.check(fixture.result())), ["each of the five classes has at least 4 cases"])

    def test_twenty_three_cases_fail(self) -> None:
        fixture = self.fixture({VOLUME: 5, AMENDMENT: 5, DISCOUNT: 5, UNIT: 4, FREIGHT: 4})
        self.assertEqual(failed(fixture.check(fixture.result())), ["at least 24 cases in all"])

    def test_a_case_of_another_class_fails_in_file_mode_and_is_left_out_by_the_gold_flag(self) -> None:
        cases = [*plan_cases(PASSING), ("fix-900", CLEAN)]
        fixture = Fixture(self.root, cases, flagged={task_id for task_id, code in cases if code != CLEAN})
        whole = fixture.check(fixture.result())
        self.assertIn("0 cases of another class", failed(whole))
        self.assertIn("class C01 is not one of the five", whole["checks"][0]["problems"])
        flagged = fixture.check(fixture.result(), subset="gold-flag")
        self.assertTrue(flagged["passed"], failed(flagged))
        self.assertEqual(flagged["tasks_in_file"], 25)

    def test_the_label_must_be_single_run(self) -> None:
        fixture = self.fixture(PASSING)
        for label in ("three passes", None, ""):
            with self.subTest(label=label):
                self.assertEqual(
                    failed(fixture.check(fixture.result(label=label))),
                    ["the result file carries the label 'single run'"],
                )

    def test_missing_fields_are_named_as_what_the_harness_must_add(self) -> None:
        fixture = self.fixture(PASSING)
        result = fixture.result()
        del result["label"]
        report = fixture.check(result)
        self.assertIn("label: the string 'single run'", report["fields_the_harness_must_add"])
        result = fixture.result()
        del result["set"]
        report = fixture.check(result)
        self.assertFalse(report["passed"])
        self.assertTrue(any(item.startswith("set:") for item in report["fields_the_harness_must_add"]))
        result = fixture.result(tasks=[{"case_id": "x"}])
        self.assertEqual(fixture.check(result)["fields_the_harness_must_add"], ["tasks[0].task_id"])

    def test_a_case_without_gold_counts_as_another_class(self) -> None:
        fixture = self.fixture(PASSING)
        result = fixture.result()
        result["tasks"].append({"task_id": "fix-999"})
        report = fixture.check(result)
        self.assertIn("0 cases of another class", failed(report))
        self.assertIn("the result file and gold hold what the check reads", failed(report))
        self.assertEqual(report["checks"][3]["by_other_class"], {classes.UNKNOWN_CLASS: 1})

    def test_the_scorer_comparison_reports_a_count_or_class_that_disagrees_with_gold(self) -> None:
        fixture = self.fixture(PASSING)
        first = fixture.cases[0][0]
        scores = {"a5_subset": {"of": 23, "passed": 1}, "tasks": {first: {"class": FREIGHT}}}
        comparison = fixture.check(fixture.result(scores=scores))["scorer_comparison"]
        self.assertFalse(comparison["a5_count_agrees"])
        self.assertEqual(comparison["class_disagreements"], [{"task_id": first, "scores": FREIGHT, "gold": VOLUME}])

    def test_the_five_classes_are_the_generator_language_classes(self) -> None:
        names = [name for _, name in classes.EXPECTED_CLASSES]
        self.assertEqual(sorted(names), sorted(vocab.CLASS_CODES[code] for code in vocab.LANGUAGE_CLASSES))

    def test_an_unknown_subset_is_refused(self) -> None:
        fixture = self.fixture(PASSING)
        with self.assertRaises(classes.InputError):
            fixture.check(fixture.result(), subset="all")


class CommandLineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def run_main(self, *arguments: str) -> int:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return classes.main(list(arguments))

    def test_exit_status_report_and_refusal_to_overwrite(self) -> None:
        fixture = Fixture(self.root, plan_cases(PASSING))
        result_path = self.root / "result.json"
        result_path.write_text(json.dumps(fixture.result()), encoding="ascii")
        report_path = self.root / "report.json"
        common = ("--result", str(result_path), "--gold-root", str(fixture.gold_root))
        self.assertEqual(self.run_main(*common, "--report", str(report_path)), 0)
        report = json.loads(report_path.read_text(encoding="ascii"))
        self.assertTrue(report["passed"])
        self.assertEqual(report["inputs"]["result_file"], "result.json")
        self.assertEqual(self.run_main(*common, "--report", str(report_path)), 2)
        failing = self.root / "failing.json"
        failing.write_text(json.dumps(fixture.result(label="two runs")), encoding="ascii")
        failing_args = ("--result", str(failing), "--gold-root", str(fixture.gold_root))
        self.assertEqual(self.run_main(*failing_args, "--report", str(self.root / "r2.json")), 1)
        broken = self.root / "broken.json"
        broken.write_text("[1, 2", encoding="ascii")
        broken_args = ("--result", str(broken), "--gold-root", str(fixture.gold_root))
        self.assertEqual(self.run_main(*broken_args, "--report", str(self.root / "r3.json")), 2)
        self.assertFalse((self.root / "r3.json").exists())


if __name__ == "__main__":
    unittest.main()
