"""Tests of scripts/analysis_plan_gate.py: the judge of the analysis plan recorded before unsealing.

The check T-GATE-55 passes when the analysis-plan decision record has a ledger event earlier than the first run record
holding a sealed task id, no run record before the campaign's start holds one, the harness refusal test passes, and
the record states the infrastructure-failure rule of plan Section 7 with the other choices the check names. The judge
is tested on synthetic ledgers, records and run records in a temporary folder; the sealed task ids here are synthetic
(``syn-0001``), and nothing reads the sealed set. One test runs the real refusal test of the harness. Standard library
only.

Checks: T-GATE-55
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
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
for entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import analysis_plan_gate as gate  # noqa: E402

SEALED = frozenset({"syn-0001", "syn-0002", "syn-seq-01"})
RECORD_TEXT = """# ADR 0999: Synthetic Analysis Plan

The primary metric is strict success. Class groups follow the specification. Each pass gives a Wilson interval; the
pooled rate has a task-clustered interval; the 3-of-3 share is given; per-class figures are counts with n. The
latency quantile method is named. The not-delivered rule applies. A task run ended by an infrastructure failure (a
rate limit after the bounded retries, a timeout, a provider error) counts as a failure of that task in its pass and is
reported by failure kind; a run that completes on the fallback route is scored on its outcome.
"""


def event_id(second: int, kind: str) -> str:
    return f"20261210T0000{second:02d}000000Z-{kind}-{second:010x}"


class Ledger:
    """A synthetic assignment folder with a ledger, one decision record and run records."""

    def __init__(self, base: Path, text: str = RECORD_TEXT) -> None:
        self.root = base / "app"
        for folder in ("planning/events", "planning/decisions", "evals/results"):
            (self.root / folder).mkdir(parents=True)
        self.record = self.root / "planning" / "decisions" / "0999-syn-analysis-plan.md"
        self.record.write_text(text, encoding="ascii")

    def event(self, second: int, kind: str, evidence: Sequence[Path] = (), **fields: Any) -> str:
        identifier = event_id(second, kind)
        document = {
            "id": identifier,
            "kind": kind,
            "evidence": [{"path": p.relative_to(self.root).as_posix(), "sha256": "ab" * 32} for p in evidence],
            "recorded_at_utc": f"2026-12-10T00:00:{second:02d}Z",
            "summary": fields.pop("summary", "synthetic"),
            **fields,
        }
        (self.root / "planning" / "events" / f"{identifier}.json").write_text(json.dumps(document), encoding="ascii")
        return identifier

    def result(self, name: str, document: dict[str, Any]) -> None:
        (self.root / "evals" / "results" / name).write_text(json.dumps(document), encoding="ascii")

    def records(self, *schemas: str) -> list[gate.RunRecord]:
        matcher = gate.sealed_matcher(SEALED)
        scanned, _exempt = gate.scan_results(
            [self.root / "evals" / "results"], matcher, (*gate.RUN_RECORD_SCHEMAS, *schemas), self.root
        )
        return [*gate.ledger_runs(self.root, matcher), *scanned]


PASSED = {"passed": True}


def standard(base: Path) -> tuple[Ledger, str]:
    ledger = Ledger(base)
    ledger.event(1, "run", run={"label": "development run on syn-dev-0001"})
    ledger.event(2, "decision", [ledger.record])
    campaign = ledger.event(3, "change", summary="campaign manifest " + "cd" * 32)
    ledger.result(
        "pass-1.json", {"schema": "a4-harness-result/1", "started_at": "2026-12-10T00:00:04Z", "task": "syn-0001"}
    )
    return ledger, campaign


class JudgeTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)

    def test_a_record_before_the_campaign_passes(self) -> None:
        ledger, campaign = standard(self.base)
        result = gate.judge(ledger.root, "ADR 0999", ledger.records(), campaign_event=campaign, refusal=PASSED)
        self.assertEqual(result["problems"], [])
        self.assertTrue(result["passed"])
        self.assertEqual(result["first_sealed_run"]["source"], "evals/results/pass-1.json#0")
        self.assertEqual(
            (result["run_records"], result["sealed_run_records"], result["sealed_before_start"]), (2, 1, 0)
        )
        self.assertTrue(all(result["statements"].values()))

    def test_a_sealed_id_before_the_start_fails(self) -> None:
        ledger, campaign = standard(self.base)
        ledger.result(
            "early.jsonl",
            {"schema": "a4-attack-run/1", "created_at": "2026-12-10T00:00:01Z", "state": {"task": "syn-0002"}},
        )
        problems = gate.judge(ledger.root, "ADR 0999", ledger.records(), campaign_event=campaign, refusal=PASSED)[
            "problems"
        ]
        self.assertTrue(any("before the campaign's start" in problem for problem in problems), problems)
        self.assertTrue(
            any("does not precede the first sealed run record" in problem for problem in problems), problems
        )

    def test_a_ledger_run_event_counts_and_a_longer_id_does_not(self) -> None:
        ledger, campaign = standard(self.base)
        ledger.event(0, "run", run={"label": "touched syn-0001 early"})
        problems = gate.judge(ledger.root, "ADR 0999", ledger.records(), campaign_event=campaign, refusal=PASSED)[
            "problems"
        ]
        self.assertTrue(any(event_id(0, "run") in problem for problem in problems), problems)
        matcher = gate.sealed_matcher(SEALED)
        self.assertEqual(gate.held_ids({"id": "syn-00011", "k": ["xsyn-0001"]}, matcher), frozenset())
        self.assertEqual(gate.held_ids({"syn-0001": "a run of syn-seq-01."}, matcher), {"syn-0001", "syn-seq-01"})

    def test_a_record_after_the_start_and_an_untimed_record(self) -> None:
        ledger, campaign = standard(self.base)
        late = Ledger(self.base / "late")
        late.event(1, "change", summary="campaign manifest")
        late.event(2, "decision", [late.record])
        problems = gate.judge(late.root, "ADR 0999", [], campaign_event=event_id(1, "change"), refusal=PASSED)[
            "problems"
        ]
        self.assertIn("the analysis-plan event does not precede the campaign's start", problems)
        self.assertIn("no run record holds a sealed task id yet", problems)
        ledger.result("untimed.json", {"schema": "a4-sequence-result/1", "sequence": "syn-seq-01"})
        problems = gate.judge(ledger.root, "ADR 0999", ledger.records(), campaign_event=campaign, refusal=PASSED)[
            "problems"
        ]
        self.assertIn("run record evals/results/untimed.json#0 holds a sealed task id and no time", problems)

    def test_a_sequence_result_takes_the_earliest_time_of_its_rows_file(self) -> None:
        ledger, campaign = standard(self.base)
        rows = {
            "schema": "a4-campaign-rows/1",
            "rows": [
                {"run_id": "r-2", "started_utc": "2026-12-10T00:00:07Z", "unit": "syn-0002"},
                {"run_id": "r-1", "started_utc": "2026-12-10T00:00:05Z", "unit": "syn-0001"},
                {"run_id": "r-0", "delivered": False},
            ],
        }
        ledger.result("FULL-S.rows.json", rows)
        sequence = {"schema": "a4-sequence-result/1", "rows_file": "FULL-S.rows.json", "set": "syn-seq-01"}
        ledger.result("FULL-S.rows.sequences.json", sequence)
        records = {record.source: record for record in ledger.records()}
        timed = records["evals/results/FULL-S.rows.sequences.json#0"]
        self.assertEqual(timed.at, gate.parse_time("2026-12-10T00:00:05Z"))
        self.assertEqual(timed.sealed_ids, {"syn-seq-01"})
        result = gate.judge(ledger.root, "ADR 0999", ledger.records(), campaign_event=campaign, refusal=PASSED)
        self.assertEqual(result["problems"], [])

    def test_a_sequence_result_without_a_readable_rows_file_stays_untimed(self) -> None:
        ledger, campaign = standard(self.base)
        ledger.result("other.json", {"schema": "a4-harness-result/1", "started_at": "2026-12-10T00:00:05Z"})
        for name, rows_file in (
            ("a.json", "missing.rows.json"),
            ("b.json", "../results/other.json"),
            ("c.json", "other.json"),
            ("d.json", 7),
        ):
            ledger.result(name, {"schema": "a4-sequence-result/1", "rows_file": rows_file, "set": "syn-seq-01"})
        problems = gate.judge(ledger.root, "ADR 0999", ledger.records(), campaign_event=campaign, refusal=PASSED)[
            "problems"
        ]
        for name in ("a.json", "b.json", "c.json", "d.json"):
            self.assertIn(f"run record evals/results/{name}#0 holds a sealed task id and no time", problems)

    def test_schema_defines_a_run_record_and_seal_evidence_is_exempt(self) -> None:
        ledger, campaign = standard(self.base)
        ledger.result("notes.json", {"schema": "a4-other/1", "created_at": "2026-12-10T00:00:01Z", "t": "syn-0001"})
        ledger.result("m9-seal-record-syn.json", {"schema": "a4-harness-result/1", "t": "syn-0001"})
        matcher = gate.sealed_matcher(SEALED)
        records, exempt = gate.scan_results(
            [ledger.root / "evals" / "results"], matcher, gate.RUN_RECORD_SCHEMAS, ledger.root
        )
        self.assertEqual([record.source for record in records], ["evals/results/pass-1.json#0"])
        self.assertEqual(exempt, ["evals/results/m9-seal-record-syn.json"])
        extra = ledger.records("a4-other/1")
        self.assertEqual(len(extra), 3)
        result = gate.judge(ledger.root, "ADR 0999", extra, campaign_event=campaign, refusal=PASSED)
        self.assertFalse(result["passed"])

    def test_the_statements_the_refusal_test_and_the_manifest(self) -> None:
        ledger, campaign = standard(self.base)
        ledger.record.write_text("# ADR 0999\n\nThe primary metric is strict success.\n", encoding="ascii")
        result = gate.judge(
            ledger.root, "ADR 0999", ledger.records(), campaign_event=campaign, refusal={"passed": False}
        )
        self.assertFalse(result["statements"]["infrastructure-failure rule"])
        self.assertTrue(result["statements"]["primary metric"])
        self.assertIn("the refusal test tests.test_harness_campaign does not pass", result["problems"])
        self.assertTrue(any("infrastructure-failure rule" in problem for problem in result["problems"]))
        ledger.record.write_text(RECORD_TEXT, encoding="ascii")
        manifest = {"analysis_plan": {"decision": "ADR 0999", "event": event_id(2, "decision")}}
        good = gate.judge(
            ledger.root,
            "ADR 0999",
            ledger.records(),
            campaign_event=campaign,
            refusal=PASSED,
            manifest=manifest,
            manifest_sha256="cd" * 32,
        )
        self.assertTrue(good["passed"], good["problems"])
        other = gate.judge(
            ledger.root,
            "ADR 0999",
            ledger.records(),
            campaign_event=campaign,
            refusal=PASSED,
            manifest={"analysis_plan": {"decision": "ADR 0998", "event": event_id(2, "decision")}},
            manifest_sha256="ef" * 32,
        )
        self.assertIn("the campaign manifest names another analysis-plan record or event", other["problems"])
        self.assertIn("the campaign's start event does not state the manifest's SHA-256", other["problems"])

    def test_missing_record_and_event(self) -> None:
        ledger = Ledger(self.base)
        problems = gate.judge(ledger.root, "ADR 0998", [], campaign_event=None, refusal=PASSED)["problems"]
        self.assertIn("ADR 0998 has no decision record file", problems)
        self.assertIn("the campaign's start event is not in the ledger", problems)
        problems = gate.judge(ledger.root, "ADR 0999", [], campaign_event=None, refusal=PASSED)["problems"]
        self.assertIn("ADR 0999 has no decision event with a time", problems)
        self.assertIn(
            "the analysis-plan record is not named as ADR NNNN",
            gate.judge(ledger.root, "0999", [], campaign_event=None, refusal=PASSED)["problems"],
        )


class RefusalTestTests(unittest.TestCase):
    def test_the_real_refusal_test_passes(self) -> None:
        outcome = gate.refusal_test(ASSIGNMENT_ROOT)
        self.assertTrue(outcome["passed"], outcome)
        self.assertTrue(any(line.startswith("Ran ") for line in outcome["summary"]))


class CommandTests(unittest.TestCase):
    def test_the_command_writes_once(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            ledger, campaign = standard(Path(folder))
            ids = Path(folder) / "ids.json"
            ids.write_text(json.dumps(sorted(SEALED)), encoding="ascii")
            out = Path(folder) / "gate.json"
            argv = ["--root", str(ledger.root), "--decision", "ADR 0999", "--campaign-event", campaign]
            argv += ["--sealed-ids", str(ids), "--results", str(ledger.root / "evals" / "results"), "--out", str(out)]
            sink = io.StringIO()
            with redirect_stdout(sink), redirect_stderr(sink):
                code = gate.main(argv)
            written = json.loads(out.read_text(encoding="ascii"))
            self.assertEqual(code, 0 if written["refusal_test"]["passed"] else 1, written["problems"])
            self.assertEqual(written["sealed_run_records"], 1)
            with redirect_stdout(sink), redirect_stderr(sink):
                self.assertEqual(gate.main(argv), 2)
            ids.write_text("[]", encoding="ascii")
            with redirect_stdout(sink), redirect_stderr(sink):
                self.assertEqual(gate.main([*argv[:-2], "--out", str(Path(folder) / "other.json")]), 2)


if __name__ == "__main__":
    unittest.main()
