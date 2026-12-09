"""Tests of the three scripts/m11_judges.py fixes that the rehearsal on partial campaign data found (2026-12-09).

1. T-GATE-57: an expected FULL-T session with no row, and no not-delivered resumption, is a problem; listing it is
   not enough.
2. The vendor agents' line: when no row holds a vendor call (the deployed usage read gives none per case) and the
   runner summaries are given, the line sums their vendor_window figures.
3. T-MEM-16: session-2 strict success is pooled over the passes that both FULL-S and ABL-MEM ran.

Every manifest and row here is a TEST DOUBLE from tests/m11_fixtures.py with development-style ids; no test reads
the sealed set or a result of record. Standard library only.

Checks: T-GATE-57, T-MEM-16
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
for _entry in (ASSIGNMENT_ROOT, ASSIGNMENT_ROOT / "scripts", ASSIGNMENT_ROOT / "tests"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import m11_fixtures as fx  # noqa: E402
import m11_judges as judges  # noqa: E402

from evals.harness import campaign  # noqa: E402
from evals.harness.campaign_rows import CampaignRow  # noqa: E402


def parsed() -> tuple[campaign.Manifest, dict[str, Any]]:
    data = json.dumps(fx.manifest_document(), sort_keys=True).encode("ascii")
    return campaign.parse_manifest(data), json.loads(data)


def sequence_result(rows: list[CampaignRow]) -> dict[str, Any]:
    sequences = [
        {"session_2": {"case_id": str(row.case_id)}, "recall_checks": {"session_2_plan_names_a_memory_fact": False}}
        for row in rows
        if row.configuration == "ABL-MEM" and row.session == 2
    ]
    return {"schema": "a4-sequence-result/1", "scores": {"sequences": sequences}}


class MissingSessionTests(unittest.TestCase):
    """Checks: T-GATE-57"""

    def test_a_session_with_no_row_fails(self) -> None:
        manifest, _ = parsed()
        gone = fx.run_id("FULL-T", 2, "dev-002")
        rows = [row for row in fx.campaign_rows_of() if row.run_id != gone]
        result = judges.tokens_check(manifest, rows, None, expect_sessions=12)
        self.assertFalse(result["passed"])
        self.assertIn("1 expected FULL-T sessions have no row", result["problems"])
        self.assertEqual(result["not_sessions"], [{"task_id": "dev-002", "pass_id": "2", "reason": "no row"}])


class VendorLineTests(unittest.TestCase):
    """Checks: T-GATE-57"""

    def test_summaries_carry_the_vendor_line_when_rows_hold_none(self) -> None:
        manifest, _ = parsed()
        rows = [
            replace(
                row,
                usage=replace(
                    row.usage, vendor_model_calls=0, vendor_input_tokens=0, vendor_output_tokens=0, vendor_cost_usd="0"
                ),
            )
            if row.usage is not None
            else row
            for row in fx.campaign_rows_of()
        ]
        summaries = [
            {"vendor_window": {"model_calls": 47, "input_tokens": 100, "output_tokens": 20, "cost_usd": "0.004"}},
            {"vendor_window": {"model_calls": 3, "input_tokens": 10, "output_tokens": 2, "cost_usd": "0.001"}},
        ]
        result = judges.tokens_check(manifest, rows, None, expect_sessions=12, summaries=summaries)
        vendor = result["vendor_agents"]
        self.assertEqual((vendor["calls"], vendor["input_tokens"], vendor["output_tokens"]), (50, 110, 22))
        self.assertEqual(vendor["total_cost_usd"], "0.005")
        self.assertIn("vendor_window", vendor["source"])
        # Rows that hold vendor calls keep the per-row line even when summaries are given.
        kept = judges.tokens_check(manifest, fx.campaign_rows_of(), None, expect_sessions=12, summaries=summaries)
        self.assertEqual(kept["vendor_agents"]["calls"], 12)


class PoolingTests(unittest.TestCase):
    """Checks: T-MEM-16"""

    def test_both_sides_are_pooled_over_the_common_passes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fx.write_event(root, fx.SEAL_EVENT, fx.SEALED_AT)
            manifest, document = parsed()
            rows = [
                row for row in fx.campaign_rows_of() if not (row.configuration == "ABL-MEM" and row.pass_number == 3)
            ]
            result = judges.mem_16(manifest, document, rows, [sequence_result(rows)], root=root, minimum=2)
        compared = next(item for item in result["criteria"] if item["name"].startswith("session-2"))["observed"]
        self.assertEqual(sorted(compared["with_memory"]["by_pass"]), ["1", "2"])
        self.assertEqual(sorted(compared["without_memory"]["by_pass"]), ["1", "2"])
        self.assertFalse(result["passed"])  # ABL-MEM pass 3 is missing, so the passes are not complete


if __name__ == "__main__":
    unittest.main()
