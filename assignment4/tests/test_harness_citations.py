"""Citation precision and recall (check T-GATE-15): the scorer on one good and one bad transcript, and the replay.

The transcripts are the synthetic clauses transcripts of M2 (evals/transcripts/clauses), built from a gold file
by evals.oracles.transcripts: TEST DOUBLES, never recorded runs. Standard library only.

Checks: T-GATE-15
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from evals.harness.citations import replay, score

ASSIGNMENT = Path(__file__).resolve().parent.parent
TRANSCRIPTS = ASSIGNMENT / "evals" / "transcripts" / "clauses"


def load(name: str) -> tuple[dict[str, object], dict[str, object]]:
    transcript = json.loads((TRANSCRIPTS / f"{name}.json").read_text(encoding="utf-8"))
    gold = json.loads((ASSIGNMENT / transcript["gold"]["path"]).read_text(encoding="utf-8"))
    return gold, transcript["snapshot"]


class CitationScorerTests(unittest.TestCase):
    """Targets: evals.harness.citations:score, evals.harness.citations:replay"""

    def test_the_good_transcript_scores_full_precision_and_recall(self) -> None:
        gold, snapshot = load("pass")
        result = score([("good", gold, snapshot)])
        self.assertEqual(result["precision"]["exact"], "1/1")
        self.assertEqual(result["recall"]["exact"], "1/1")
        self.assertEqual(result["precision"]["denominator"], len(gold["clauses"]))  # type: ignore[arg-type]

    def test_the_bad_transcript_scores_below_one(self) -> None:
        gold, snapshot = load("fail")
        result = score([("bad", gold, snapshot)])
        values = [result["precision"]["value"], result["recall"]["value"]]
        self.assertTrue(any(value is None or value < 1 for value in values), values)

    def test_the_replay_reproduces_both_figures_from_stored_snapshots(self) -> None:
        good_gold, good = load("pass")
        _, bad = load("fail")
        with tempfile.TemporaryDirectory() as folder:
            gold_dir = Path(folder)
            (gold_dir / "t-1.json").write_text(json.dumps(good_gold), encoding="utf-8")
            (gold_dir / "t-2.json").write_text(json.dumps(good_gold), encoding="utf-8")
            live = score([("t-1", good_gold, good), ("t-2", good_gold, bad)])
            again = replay({"snapshots": {"t-1": good, "t-2": bad}}, gold_dir)
        self.assertEqual(again["precision"], live["precision"])
        self.assertEqual(again["recall"], live["recall"])


if __name__ == "__main__":
    unittest.main()
