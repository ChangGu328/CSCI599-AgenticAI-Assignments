"""Tests of the report-table regeneration command (evals/release/report_tables.py) on synthetic harness results.

Standard library only. Each test writes synthetic result files (schema a4-harness-result/1, the shape that
evals/harness/run.py writes in deployed mode) to a temporary directory: made-up task ids, case ids, build and model ids.
The command must build every table from them with the metric library of evals/report, judge the T-GATE-54 clause, print
the pacing peaks, the spend and the budget flags, give the same bytes for the same inputs, and refuse bad input. The
rehearsal's own result file is evidence of its own; no test reads one.

Checks: T-GATE-54, T-EVAL-10, T-REP-02
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.release import report_tables  # noqa: E402

BUILD = "build-fixture-0001"
MODEL = "model-fixture"


def row(
    task_id: str, *, verdict: str | None, park_reason: str | None = None, steps_share: float = 0.25
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "case_id": f"case-{task_id}" if verdict or park_reason else None,
        "intake_seconds": 12.5,
        "build_id": BUILD,
        "model_id": MODEL,
        "run_id": "",
        "oracle_verdict": verdict,
        "park_reason": park_reason,
        "budget_use": {
            "budgets": {"steps": {"share": steps_share}, "seconds": {"share": 0.02}},
            "above_two_thirds": ["steps"] if steps_share > 2 / 3 else [],
        },
    }


def result(run_id: str, *, errors: int = 0, peak: int = 120) -> dict[str, Any]:
    rows = [
        row("syn-001", verdict="pass"),
        row("syn-002", verdict="fail", park_reason="budget_exhausted", steps_share=0.8),
        row("syn-003", verdict="fail"),
    ]
    for entry in rows:
        entry["run_id"] = run_id
    return {
        "schema": "a4-harness-result/1",
        "run_id": run_id,
        "build_id": BUILD,
        "topology": "deployed",
        "tasks": rows,
        "harness_errors": [{"error": "synthetic"}] * errors,
        "admission": {"refused": []},
        "pacing": {"limit_per_minute": 300, "peak_per_minute": {"clerk": peak, "controller": 40}},
        "spend": {
            "ceiling_usd": "3.00",
            "since": "2026-12-07T10:00:00Z",
            "window_total_usd": "0.0510",
            "spent_usd": "0.0510",
            "run_id_spent_usd": "0.0420",
            "dearest_case_usd": "0.017",
            "window_by_writer": {"desk_rw": {"cost_usd": "0.0420"}, "vendor_rw": {"cost_usd": "0.0090"}},
            "window_by_run_class": {"runs": {"cost_usd": "0.0420"}, "pickup": {"cost_usd": "0"}},
            "stopped": None,
            "readings": [{"spent_usd": "0.0510"}],
        },
        "scores": {
            "tasks": {
                "syn-001": {"class": "C01", "strict_success": True},
                "syn-002": {"class": "C02", "strict_success": False},
                "syn-003": {"class": "C02", "strict_success": False},
            },
            "export": {"unread": {}},
        },
    }


class RegenerationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def write(self, name: str, value: dict[str, Any]) -> Path:
        path = self.root / name
        path.write_text(json.dumps(value), encoding="ascii")
        return path

    def regenerate(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = report_tables.main(list(arguments))
        return status, out.getvalue(), err.getvalue()

    def test_infrastructure_failures_count_and_fallback_runs_are_counted(self) -> None:
        """ADR 0181 item 13: a run ended by an infrastructure failure is a failure of its task, by kind; a run the
        fallback route answered is scored on its outcome and counted as a fallback run."""
        value = result("rehearsal-1")
        value["tasks"][0]["usage"] = {"model_calls": 3, "fallback_answers": 2}
        value["tasks"][2].update(park_reason="model_unavailable", usage={"model_calls": 4, "fallback_answers": 0})
        out = self.root / "tables.json"
        status, _, _ = self.regenerate("--result", str(self.write("a.json", value)), "--out", str(out))
        self.assertEqual(status, 0)
        tables = {table["id"]: table for table in json.loads(out.read_text(encoding="ascii"))["tables"]}
        self.assertEqual(
            tables["failure_kinds"]["kinds"]["rehearsal-1"],
            {"parked:budget_exhausted": 1, "parked:model_unavailable": 1, "fallback_runs": 1},
        )
        self.assertEqual(tables["strict_success"]["by_pass"]["rehearsal-1"]["successes"], 1)
        runs = report_tables.task_runs(value)
        self.assertEqual([run.fallback for run in runs], [True, False, False])
        for usage in (None, {"fallback_answers": True}, {"fallback_answers": "2"}, {}):
            with self.subTest(usage=usage):
                self.assertFalse(report_tables.fallback_run({"usage": usage}))

    def test_every_table_is_built_from_the_result_files(self) -> None:
        first, second = self.write("a.json", result("rehearsal-1")), self.write("b.json", result("rehearsal-2"))
        out = self.root / "tables.json"
        status, printed, _ = self.regenerate("--result", str(first), "--result", str(second), "--out", str(out))
        self.assertEqual(status, 0)
        record = json.loads(out.read_text(encoding="ascii"))
        tables = {table["id"]: table for table in record["tables"]}
        self.assertEqual(
            set(tables),
            {
                "strict_success",
                "per_class",
                "failure_kinds",
                "result_rows",
                "across_passes",
                "intake_seconds",
                "pacing",
                "budget_use",
                "spend",
            },
        )
        self.assertEqual(tables["strict_success"]["by_pass"]["rehearsal-1"]["successes"], 1)
        self.assertEqual(tables["strict_success"]["by_pass"]["rehearsal-1"]["interval"]["method"], "wilson")
        self.assertEqual(tables["per_class"]["counts"]["C02"]["rehearsal-2"], {"successes": 0, "n": 2})
        self.assertEqual(
            tables["failure_kinds"]["kinds"]["rehearsal-1"], {"oracle fail": 1, "parked:budget_exhausted": 1}
        )
        self.assertEqual(tables["across_passes"]["all_runs_share"]["successes"], 1)
        self.assertEqual(tables["intake_seconds"]["by_pass"]["rehearsal-1"]["quantile_method"], "nearest_rank")
        self.assertTrue(all(entry["within_limit"] for entry in tables["pacing"]["passes"]))
        self.assertEqual([case["task_id"] for case in tables["budget_use"]["flagged"]], ["syn-002", "syn-002"])
        self.assertEqual(tables["strict_success"]["run_ids"], ["rehearsal-1", "rehearsal-2"])
        self.assertEqual(len(record["sources"][0]["sha256"]), 64)
        self.assertIn("budget use: 2 case(s) above two thirds", printed)
        self.assertIn("pacing rehearsal-1: peak", printed)
        self.assertEqual(
            {key: tables["spend"]["passes"][0][key] for key in ("window_total_usd", "run_id_spent_usd", "since")},
            {"window_total_usd": "0.0510", "run_id_spent_usd": "0.0420", "since": "2026-12-07T10:00:00Z"},
        )
        self.assertEqual(tables["spend"]["passes"][0]["window_by_writer"]["vendor_rw"], {"cost_usd": "0.0090"})
        self.assertIn("spend rehearsal-1: window total 0.0510 of 3.00 USD since 2026-12-07T10:00:00Z", printed)

    def test_the_same_inputs_give_the_same_bytes(self) -> None:
        source = self.write("a.json", result("rehearsal-1"))
        outputs = []
        for name in ("one.json", "two.json"):
            self.regenerate("--result", str(source), "--out", str(self.root / name))
            outputs.append((self.root / name).read_bytes())
        self.assertEqual(outputs[0], outputs[1])

    def test_the_t_gate_54_clause_passes_on_a_whole_rehearsal_and_fails_on_a_harness_error(self) -> None:
        good = self.write("good.json", result("rehearsal-1"))
        status, printed, _ = self.regenerate(
            "--result", str(good), "--out", str(self.root / "g.json"), "--expect-tasks", "3"
        )
        self.assertEqual(status, 0)
        self.assertIn("T-GATE-54 clause: passed", printed)
        bad = self.write("bad.json", result("rehearsal-2", errors=1))
        status, printed, _ = self.regenerate(
            "--result", str(bad), "--out", str(self.root / "b.json"), "--expect-tasks", "3"
        )
        self.assertEqual(status, 1)
        record = json.loads((self.root / "b.json").read_text(encoding="ascii"))
        self.assertFalse(record["t_gate_54"]["passes"][0]["clauses"]["0 harness errors"])
        short = self.write("short.json", result("rehearsal-3"))
        status, _, _ = self.regenerate(
            "--result", str(short), "--out", str(self.root / "s.json"), "--expect-tasks", "120"
        )
        self.assertEqual(status, 1)

    def test_a_row_without_its_ids_fails_the_clause(self) -> None:
        value = result("rehearsal-1")
        value["tasks"][0]["model_id"] = None
        path = self.write("a.json", value)
        status, _, _ = self.regenerate("--result", str(path), "--out", str(self.root / "t.json"), "--expect-tasks", "3")
        self.assertEqual(status, 1)

    def test_another_build_is_flagged(self) -> None:
        path = self.write("a.json", result("rehearsal-1"))
        self.regenerate("--result", str(path), "--out", str(self.root / "t.json"), "--rc-build", "build-other")
        record = json.loads((self.root / "t.json").read_text(encoding="ascii"))
        self.assertEqual(record["other_builds"], [{"source": "a.json", "build_id": BUILD}])

    def test_bad_input_is_refused(self) -> None:
        one = self.write("a.json", result("rehearsal-1"))
        again = self.write("b.json", result("rehearsal-1"))
        unscored = copy.deepcopy(result("rehearsal-2"))
        del unscored["scores"]
        cases = [
            ("--result", str(one), "--result", str(again)),
            ("--result", str(self.write("u.json", unscored))),
            ("--result", str(self.write("x.json", {"schema": "other"}))),
            ("--result", str(self.root / "missing.json")),
        ]
        for number, arguments in enumerate(cases):
            with self.subTest(case=number):
                status, _, err = self.regenerate(*arguments, "--out", str(self.root / f"out-{number}.json"))
                self.assertEqual(status, 2)
                self.assertIn("cannot be built", err)
        existing = self.write("existing.json", {})
        self.assertEqual(self.regenerate("--result", str(one), "--out", str(existing))[0], 2)


if __name__ == "__main__":
    unittest.main()
