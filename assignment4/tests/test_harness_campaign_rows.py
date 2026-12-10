"""Tests of the campaign row contract (evals/harness/campaign_rows.py).

One row per run of the campaign (test-set specification 13.6, with its not-delivered rule), infrastructure failures
counted and named (ADR 0181 item 13) and no run repeated (R-2). Every row below is synthetic, with development ids.

Checks: T-EVAL-02, T-FAIL-01
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.harness import campaign_rows as rows
from evals.report import metrics


def delivered(**overrides: object) -> rows.CampaignRow:
    values: dict[str, object] = {
        "configuration": "FULL-T",
        "pass_number": 1,
        "batch": 1,
        "unit_id": "dev-001",
        "set_label": "dev",
        "topology": "deployed",
        "concurrency": 1,
        "run_id": "m11-full-t-p1-dev-001",
        "delivered": True,
        "task_class": "C01",
        "case_id": "case-1",
        "final_status": "finalized",
        "oracle_verdict": {"decision": True},
        "strict_success": True,
        "usage": rows.Usage(3, 1, 1000, 200, "0.0002"),
    }
    values.update(overrides)
    return rows.CampaignRow(**values)  # type: ignore[arg-type]


class FailureKindTest(unittest.TestCase):
    def test_an_infrastructure_park_is_named_and_counted_as_a_failure(self) -> None:
        kind = rows.failure_kind(strict_success=False, final_status="parked", park_reason="trace_unavailable")
        self.assertEqual(kind, "infrastructure:trace_sink")
        self.assertEqual(
            rows.failure_kind(strict_success=False, final_status=None, park_reason=None, harness_end="timeout"),
            "infrastructure:timeout",
        )

    def test_other_failures_are_parks_or_oracle_mismatches_and_successes_have_no_kind(self) -> None:
        self.assertEqual(
            rows.failure_kind(strict_success=False, final_status="parked", park_reason="evidence_gap"),
            "parked:evidence_gap",
        )
        self.assertEqual(
            rows.failure_kind(strict_success=False, final_status="finalized", park_reason=None), "oracle_mismatch"
        )
        self.assertIsNone(rows.failure_kind(strict_success=True, final_status="finalized", park_reason=None))
        self.assertIsNone(rows.failure_kind(strict_success=None, final_status=None, park_reason=None))


class RowTest(unittest.TestCase):
    def test_a_sound_row_round_trips_through_its_json(self) -> None:
        row = delivered(images={"desk": "sha256:" + "a" * 64}, trace_ids=("t1", "t2"))
        self.assertEqual(rows.problems(row), [])
        self.assertEqual(rows.from_json(rows.to_json(row)), row)

    def test_an_undelivered_task_holds_no_case_or_score(self) -> None:
        undelivered = rows.CampaignRow("FULL-T", 1, 1, "dev-002", "dev", "deployed", 1, "r2", delivered=False)
        self.assertEqual(rows.problems(undelivered), [])
        broken = rows.CampaignRow(
            "FULL-T", 1, 1, "dev-002", "dev", "deployed", 1, "r2", delivered=False, strict_success=False
        )
        self.assertIn("an undelivered task holds no case, score or failure kind", rows.problems(broken))

    def test_a_failed_run_must_name_its_kind_and_a_success_must_not(self) -> None:
        self.assertIn(
            "a failed run names its failure kind", rows.problems(delivered(strict_success=False, failure_kind=None))
        )
        self.assertIn("a strict success names no failure kind", rows.problems(delivered(failure_kind="x")))

    def test_unknown_configuration_topology_and_bad_cost_are_problems(self) -> None:
        found = rows.problems(
            delivered(configuration="FULL-X", topology="laptop", usage=rows.Usage(1, 0, 1, 1, "cheap"))
        )
        self.assertEqual(len(found), 3)

    def test_a_repeated_delivered_run_is_refused(self) -> None:
        with self.assertRaises(rows.RowError):
            rows.check_rows([delivered(), delivered(run_id="again")])

    def test_rows_file_round_trip_and_task_runs(self) -> None:
        listed = [
            delivered(),
            delivered(unit_id="dev-003", run_id="r3", strict_success=False, failure_kind="oracle_mismatch"),
            delivered(configuration="FULL-S", unit_id="seq-01", session=2, run_id="r4"),
        ]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "rows.json"
            rows.dump_rows(path, listed)
            self.assertEqual(rows.load_rows(path), listed)
        runs = rows.task_runs(listed, "FULL-T")
        self.assertEqual([run.task_id for run in runs], ["dev-001", "dev-003"])
        self.assertEqual(metrics.failure_kinds(runs), {"1": {"oracle_mismatch": 1}})
        self.assertEqual(rows.task_runs(listed, "FULL-S")[0].task_id, "seq-01#s2")


if __name__ == "__main__":
    unittest.main()
