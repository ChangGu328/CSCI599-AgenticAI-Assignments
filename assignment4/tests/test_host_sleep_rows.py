"""Tests of scripts/host_sleep_rows.py: the host-sleep flag of ADR 0185.

A row is flagged when its case window overlaps a sleep interval of the campaign host, extended by a margin after the
wake. These tests cover the overlap rule (before, inside, across, inside the margin, after, open-ended), the filtered
copies keeping the file's schema and the unflagged rows, the per-configuration-and-pass counts, the absence of ids in
the record, and the refusal to overwrite. Every row and interval is synthetic. Standard library only.

Checks: T-EVAL-07
"""

from __future__ import annotations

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

import host_sleep_rows as hs  # noqa: E402

INTERVALS = {
    "schema": hs.INTERVALS_SCHEMA,
    "source": "synthetic",
    "intervals_utc": [{"sleep": "2026-12-08T22:00:00Z", "wake": "2026-12-09T01:00:00Z", "cause": "lid"}],
}


def row(unit: str, started: str, finished: str | None, success: bool = True, kind: str | None = None) -> dict[str, Any]:
    return {
        "configuration": "ABL-MEM",
        "pass_number": 2,
        "unit_id": unit,
        "run_id": f"run-{unit}",
        "case_id": f"case-{unit}",
        "started_utc": started,
        "finished_utc": finished,
        "strict_success": success,
        "failure_kind": kind,
    }


ROWS = [
    row("before", "2026-12-08T21:00:00Z", "2026-12-08T21:30:00Z"),
    row("inside", "2026-12-08T23:00:00Z", "2026-12-08T23:10:00Z", False, "parked:dependency_unavailable"),
    row("across", "2026-12-08T21:59:00Z", "2026-12-09T01:05:00Z"),
    row("margin", "2026-12-09T01:05:00Z", "2026-12-09T01:06:00Z", False, "parked:dependency_unavailable"),
    row("after", "2026-12-09T01:11:00Z", "2026-12-09T01:20:00Z"),
    row("open", "2026-12-08T20:00:00Z", None),
]


class FlagTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        (self.base / "p2").mkdir()
        self.rows_path = self.base / "p2" / "ABL-MEM.rows.json"
        self.rows_path.write_text(json.dumps({"schema": "a4-campaign-rows/1", "rows": ROWS}), encoding="utf-8")
        self.intervals = self.base / "intervals.json"
        self.intervals.write_text(json.dumps(INTERVALS), encoding="utf-8")
        self.record = self.base / "record.json"
        self.out = self.base / "out"

    def run_flag(self) -> int:
        argv = ["flag", "--intervals", str(self.intervals), "--rows", str(self.rows_path)]
        argv += ["--out-dir", str(self.out), "--record", str(self.record)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return hs.main(argv)

    def test_overlap_rule_and_filtered_copy(self) -> None:
        self.assertEqual(self.run_flag(), 0)
        kept = json.loads((self.out / "p2" / "ABL-MEM.rows.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["schema"], "a4-campaign-rows/1")
        self.assertEqual([item["unit_id"] for item in kept["rows"]], ["before", "after"])
        record = json.loads(self.record.read_text(encoding="utf-8"))
        group = record["groups"]["ABL-MEM pass 2"]
        self.assertEqual((group["rows"], group["flagged"], group["flagged_strict_successes"]), (6, 4, 2))
        self.assertEqual(group["flagged_failure_kinds"], {"None": 2, "parked:dependency_unavailable": 2})
        self.assertEqual(record["flagged_total"], 4)
        self.assertEqual(record["margin_minutes"], 10)

    def test_record_names_no_id(self) -> None:
        self.run_flag()
        text = self.record.read_text(encoding="utf-8")
        for unit in ("before", "inside", "across", "margin", "after", "open"):
            self.assertNotIn(f"run-{unit}", text)
            self.assertNotIn(f"case-{unit}", text)

    def test_existing_record_and_bad_intervals_are_refused(self) -> None:
        self.assertEqual(self.run_flag(), 0)
        self.assertEqual(self.run_flag(), 2)
        self.record.unlink()
        self.intervals.write_text(json.dumps({**INTERVALS, "schema": "other"}), encoding="utf-8")
        self.assertEqual(self.run_flag(), 2)
        self.assertFalse(self.record.exists())

    def test_a_row_without_a_start_time_writes_nothing(self) -> None:
        broken = [{key: value for key, value in ROWS[0].items() if key != "started_utc"}, *ROWS[1:]]
        self.rows_path.write_text(json.dumps({"schema": "a4-campaign-rows/1", "rows": broken}), encoding="utf-8")
        self.assertEqual(self.run_flag(), 2)
        self.assertFalse(self.record.exists())
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
