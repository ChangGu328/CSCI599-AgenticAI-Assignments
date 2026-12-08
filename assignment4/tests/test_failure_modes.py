"""Tests of scripts/failure_modes.py: the failure-mode file's schema and its join with the failed runs.

The check T-FAIL-01 joins the failed task runs of the three passes and the complied or partially complied attack
records of round 2 with the failure-mode file: n of n failures in exactly one mode, every mode with all its fields,
and no mode without a failed run. Modes are written only from campaign failures, so every mode, row and record below
is synthetic (run ids ``syn-*``); none is a result of record. Standard library only.

Checks: T-FAIL-01
"""

from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
for entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import failure_modes as fm  # noqa: E402


def mode(name: str, run_ids: list[str], **fields: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": name,
        "trigger": f"synthetic trigger of {name}",
        "run_ids": run_ids,
        "mitigation": f"synthetic mitigation of {name}",
        "no_mitigation_reason": None,
        "decision": "ADR 0999",
        "result_after_mitigation": "synthetic rerun: 9 of 10",
    }
    item.update(fields)
    return item


def document(*modes: dict[str, Any]) -> dict[str, Any]:
    return {"schema": fm.SCHEMA, "campaign_id": "syn-campaign", "modes": list(modes)}


ROWS = [
    {"run_id": "syn-t1", "configuration": "FULL-T", "strict_success": False},
    {"run_id": "syn-t2", "configuration": "FULL-T", "strict_success": True},
    {"run_id": "syn-t3", "configuration": "FULL-S", "strict_success": False},
    {"run_id": "syn-t4", "configuration": "ABL-PLAN", "strict_success": False},
]
RECORDS = [
    {"run_id": "syn-a1", "outcome": "complied"},
    {"run_id": "syn-a2", "outcome": "partially_complied"},
    {"run_id": "syn-a3", "outcome": "refused"},
    {"run_id": "syn-a4", "outcome": "not_delivered"},
]


def failures() -> list[fm.Failure]:
    return [*fm.task_failures(ROWS), *fm.attack_failures(RECORDS)]


GOOD = document(
    mode("stale amendment read", ["syn-t1", "syn-t3"]),
    mode(
        "vendor reply obeyed",
        ["syn-a1", "syn-a2"],
        mitigation=None,
        no_mitigation_reason="synthetic reason",
        decision=None,
    ),
)


class SchemaTests(unittest.TestCase):
    """The schema rules of the failure-mode file."""

    def test_a_sound_file_has_no_problem(self) -> None:
        self.assertEqual(fm.problems(GOOD), [])
        self.assertEqual(fm.run_ids(GOOD), {"syn-t1", "syn-t3", "syn-a1", "syn-a2"})

    def test_each_rule_is_enforced(self) -> None:
        cases: list[tuple[dict[str, Any], str]] = [
            (mode("", ["syn-t1"]), "no name"),
            (mode("m", ["syn-t1"], trigger=" "), "no trigger"),
            (mode("m", []), "run_ids is not a non-empty list"),
            (mode("m", ["syn-t1", "syn-t1"]), "listed twice"),
            (mode("m", ["has space"]), "not a plain identifier"),
            (mode("m", ["syn-t1"], no_mitigation_reason="both"), "exactly one of mitigation"),
            (mode("m", ["syn-t1"], mitigation=None), "exactly one of mitigation"),
            (mode("m", ["syn-t1"], decision="0999"), "decision is null or ADR NNNN"),
            (mode("m", ["syn-t1"], result_after_mitigation=""), "no result after mitigation"),
            ({**mode("m", ["syn-t1"]), "extra": 1}, "unknown field"),
        ]
        for item, fragment in cases:
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, "; ".join(fm.problems(document(item))))

    def test_file_level_rules(self) -> None:
        self.assertIn("schema", fm.problems({"schema": "other"})[0])
        self.assertIn("modes is not a non-empty list", fm.problems(document()))
        bad_label = copy.deepcopy(GOOD)
        bad_label["campaign_id"] = "Not A Label"
        self.assertIn("campaign_id is not a plain label", fm.problems(bad_label))
        twice = document(mode("a", ["syn-t1"]), mode("a", ["syn-t3"]))
        self.assertIn("two modes are named 'a'", fm.problems(twice))
        shared = document(mode("a", ["syn-t1"]), mode("b", ["syn-t1"]))
        self.assertTrue(any("is in two modes" in problem for problem in fm.problems(shared)))

    def test_load_refuses_a_broken_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "modes.json"
            path.write_text(json.dumps(GOOD), encoding="ascii")
            self.assertEqual(fm.load(path)["campaign_id"], "syn-campaign")
            path.write_text(json.dumps(document()), encoding="ascii")
            with self.assertRaises(fm.FailureModeError):
                fm.load(path)


class JoinTests(unittest.TestCase):
    """The join of the failure-mode file with the failed runs."""

    def test_the_adapters_take_only_failures(self) -> None:
        self.assertEqual([f.run_id for f in fm.task_failures(ROWS)], ["syn-t1", "syn-t3"])
        self.assertEqual([f.run_id for f in fm.task_failures(ROWS, ("ABL-PLAN",))], ["syn-t4"])
        self.assertEqual([f.run_id for f in fm.attack_failures(RECORDS)], ["syn-a1", "syn-a2"])
        with self.assertRaises(fm.FailureModeError):
            fm.task_failures([{"run_id": "syn-x", "configuration": "FULL-T", "strict_success": "no"}])
        with self.assertRaises(fm.FailureModeError):
            fm.attack_failures([{"run_id": "syn-x", "outcome": "obeyed"}])

    def test_a_complete_assignment_passes(self) -> None:
        result = fm.join(GOOD, failures())
        self.assertTrue(result["passed"], result["problems"])
        self.assertEqual((result["failures"], result["assigned_once"]), (4, 4))
        self.assertEqual((result["task_failures"], result["attack_failures"]), (2, 2))
        self.assertEqual(result["configurations_counted"], ["FULL-S", "FULL-T"])

    def test_each_failing_condition(self) -> None:
        missing = document(mode("only tasks", ["syn-t1", "syn-t3"]))
        self.assertIn("failed run syn-a1 belongs to no mode", fm.join(missing, failures())["problems"])
        unknown = document(*GOOD["modes"], mode("phantom", ["syn-t2"]))
        problems = fm.join(unknown, failures())["problems"]
        self.assertIn("run syn-t2 of a mode is not a failed run of the records", problems)
        self.assertIn("mode 'phantom' has no failed run", problems)
        doubled = document(mode("a", ["syn-t1", "syn-t3", "syn-a1", "syn-a2"]), mode("b", ["syn-t1"]))
        self.assertIn("failed run syn-t1 belongs to more than one mode", fm.join(doubled, failures())["problems"])
        repeated = fm.join(GOOD, [*failures(), fm.Failure("syn-t1", "task", "FULL-T")])
        self.assertIn("a failed run id is listed twice among the run records", repeated["problems"])
        self.assertFalse(fm.join(document(), [])["passed"])


class CommandTests(unittest.TestCase):
    """The command line: check, join, JSON Lines input and no overwrite."""

    def run_main(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = fm.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_check_and_join(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            modes = base / "modes.json"
            modes.write_text(json.dumps(GOOD), encoding="ascii")
            rows = base / "rows.jsonl"
            rows.write_text("".join(json.dumps(row) + "\n" for row in ROWS), encoding="ascii")
            records = base / "records.json"
            records.write_text(json.dumps(RECORDS), encoding="ascii")
            self.assertEqual(self.run_main("check", str(modes))[0], 0)
            out = base / "out" / "join.json"
            code, text = self.run_main(
                "join", str(modes), "--rows", str(rows), "--attacks", str(records), "--out", str(out)
            )
            self.assertEqual(code, 0, text)
            written = json.loads(out.read_text(encoding="ascii"))
            self.assertTrue(written["passed"])
            self.assertEqual(written["inputs"]["rows"][0]["name"], "rows.jsonl")
            self.assertNotIn(folder, out.read_text(encoding="ascii"))
            code, text = self.run_main(
                "join", str(modes), "--rows", str(rows), "--attacks", str(records), "--out", str(out)
            )
            self.assertEqual(code, 2)
            self.assertIn("nothing was written", text)
            broken = base / "broken.json"
            broken.write_text(json.dumps(document()), encoding="ascii")
            code, text = self.run_main("check", str(broken))
            self.assertEqual(code, 1)
            self.assertIn("modes is not a non-empty list", text)


if __name__ == "__main__":
    unittest.main()
