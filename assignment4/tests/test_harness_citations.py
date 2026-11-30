"""Citation precision and recall (check T-GATE-15): the scorer on one good and one bad transcript, and the replay.

The transcripts are the synthetic clauses transcripts of M2 (evals/transcripts/clauses), built from a gold file
by evals.oracles.transcripts: TEST DOUBLES, never recorded runs. The replay tests run on a side file rendered by
evals.oracles.export, the shape that the M5 development-run check writes. Standard library only.

Checks: T-GATE-15
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from evals.harness.citations import ReplayError, main, read_gold, replay, score, score_run
from evals.oracles.export import render

ASSIGNMENT = Path(__file__).resolve().parent.parent
TRANSCRIPTS = ASSIGNMENT / "evals" / "transcripts" / "clauses"


def load(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    transcript = json.loads((TRANSCRIPTS / f"{name}.json").read_text(encoding="utf-8"))
    gold = json.loads((ASSIGNMENT / transcript["gold"]["path"]).read_text(encoding="utf-8"))
    return gold, transcript["snapshot"]


class CitationScorerTests(unittest.TestCase):
    """Targets: evals.harness.citations:score, evals.harness.citations:replay"""

    def test_the_good_transcript_scores_full_precision_and_recall(self) -> None:
        gold, snapshot = load("pass")
        result = score([("good", gold, snapshot)], run_id="r-1", build_id="b-1")
        self.assertEqual(result["precision"]["exact"], "1/1")
        self.assertEqual(result["recall"]["exact"], "1/1")
        self.assertEqual(result["precision"]["denominator"], len(gold["clauses"]))
        self.assertEqual(
            (result["run_id"], result["build_id"], result["tasks"], result["tasks_scored"], result["missing_tasks"]),
            ("r-1", "b-1", 1, 1, []),
        )

    def test_the_bad_transcript_scores_one_half_on_both_figures(self) -> None:
        gold, snapshot = load("fail")
        result = score([("bad", gold, snapshot)])
        self.assertEqual((result["precision"]["exact"], result["recall"]["exact"]), ("1/2", "1/2"))
        for figure in ("precision", "recall"):
            self.assertEqual((result[figure]["numerator"], result[figure]["denominator"]), (1, 2))

    def test_a_citation_outside_the_final_decision_is_not_counted(self) -> None:
        gold, snapshot = load("pass")
        snapshot["citations"][0]["in_final_decision"] = False
        result = score([("one", gold, snapshot)])
        self.assertEqual((result["precision"]["exact"], result["recall"]["exact"]), ("1/1", "1/2"))

    def test_a_task_without_a_snapshot_or_a_case_is_missing_and_counts_in_recall(self) -> None:
        gold, snapshot = load("pass")
        for absent in (None, {**snapshot, "case": None, "citations": []}):
            result = score([("good", gold, snapshot), ("gone", gold, absent)])
            self.assertEqual(result["missing_tasks"], ["gone"])
            self.assertEqual((result["tasks"], result["tasks_scored"]), (2, 1))
            self.assertEqual((result["precision"]["exact"], result["recall"]["exact"]), ("1/1", "1/2"))

    def test_figures_without_a_denominator_have_no_value(self) -> None:
        gold, snapshot = load("pass")
        result = score([("parked", gold, {**snapshot, "citations": []})])
        self.assertIsNone(result["precision"]["exact"])
        self.assertEqual(result["recall"]["exact"], "0/1")

    def test_a_task_given_twice_is_refused(self) -> None:
        gold, snapshot = load("pass")
        with self.assertRaises(ValueError):
            score([("one", gold, snapshot), ("one", gold, snapshot)])


class ReplayTests(unittest.TestCase):
    """The replay on a side file of the exporter's own shape, in this process and in a process of its own.

    Targets: evals.harness.citations:replay, evals.harness.citations:main
    """

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.gold_dir = Path(folder.name) / "gold"
        self.gold_dir.mkdir()
        gold, good = load("pass")
        _, bad = load("fail")
        for task_id in ("t-1", "t-2"):
            (self.gold_dir / f"{task_id}.json").write_text(json.dumps({**gold, "schema": "a4-gold/1"}), "utf-8")
        self.snapshots: dict[str, Any] = {"t-1": good, "t-2": bad}
        self.side = Path(folder.name) / "snapshots.json"
        self.write(self.snapshots)

    def write(self, snapshots: dict[str, Any]) -> None:
        self.side.write_bytes(render(snapshots))
        self.digest = hashlib.sha256(self.side.read_bytes()).hexdigest()

    def arguments(self, digest: str | None = None) -> list[str]:
        return [
            *("--snapshots", str(self.side), "--sha256", digest or self.digest, "--gold-dir", str(self.gold_dir)),
            *("--run-id", "r-1", "--build-id", "b-1"),
        ]

    def test_the_replay_reproduces_both_figures_exactly_in_a_process_of_its_own(self) -> None:
        live = score_run(self.snapshots, read_gold(self.gold_dir), run_id="r-1", build_id="b-1")
        self.assertEqual((live["precision"]["exact"], live["recall"]["exact"]), ("3/4", "3/4"))
        done = subprocess.run(
            [sys.executable, "-m", "evals.harness.citations", *self.arguments()],
            cwd=ASSIGNMENT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        again = json.loads(done.stdout)
        for name in ("precision", "recall", "tasks", "run_id", "build_id", "per_task"):
            self.assertEqual(again[name], live[name], name)
        self.assertEqual(again["snapshots_sha256"], self.digest)

    def test_a_side_file_with_another_digest_is_refused(self) -> None:
        self.side.write_bytes(self.side.read_bytes() + b"\n")
        with self.assertRaises(ReplayError):
            replay(self.side, self.gold_dir, sha256=self.digest)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(main(self.arguments()), 1)
        self.assertIn("SHA-256", json.loads(printed.getvalue())["error"])

    def test_a_file_that_is_not_an_export_or_names_an_unknown_task_is_refused(self) -> None:
        for data in (
            b"{}",
            b"not json",
            b'{"schema": "a4-snapshot-export/1", "snapshots": {}}',
            b'{"schema": "a4-snapshot-export/1", "snapshots": {"t-1": null}}',
        ):
            self.side.write_bytes(data)
            with self.assertRaises(ReplayError):
                replay(self.side, self.gold_dir, sha256=hashlib.sha256(data).hexdigest())
        self.write({**self.snapshots, "t-9": self.snapshots["t-1"]})
        with self.assertRaises(ReplayError):
            replay(self.side, self.gold_dir, sha256=self.digest)

    def test_a_gold_file_that_is_none_is_refused_and_never_left_out(self) -> None:
        self.assertEqual(sorted(read_gold(self.gold_dir)), ["t-1", "t-2"])
        (self.gold_dir / "t-2.json").write_text(json.dumps({"schema": "another"}), "utf-8")
        with self.assertRaises(ReplayError):
            read_gold(self.gold_dir)
        for path in self.gold_dir.iterdir():
            path.unlink()
        with self.assertRaises(ReplayError):
            read_gold(self.gold_dir)

    def test_a_missing_task_is_listed_and_the_command_exits_one(self) -> None:
        self.write({"t-1": self.snapshots["t-1"]})
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(main(self.arguments()), 1)
        self.assertEqual(json.loads(printed.getvalue())["missing_tasks"], ["t-2"])


if __name__ == "__main__":
    unittest.main()
