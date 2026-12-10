"""Tests of scripts/weekly_cost_estimate.py: the weekly cost estimated from list prices and measured quantities.

ADR 0186 replaces the billing export of T-GATE-58 with an estimate: every line shows its unit price and quantity,
free tiers are their own lines, Cloud SQL must run throughout, the window holds at least seven days and the model API
spend is its own line. These tests cover the offline compute step on a synthetic quantities file: the line
arithmetic, the free tiers capped at what was used, the weekly scaling, the Cloud SQL and window checks, a job that is
no longer listed, an unmapped Cloud SQL tier, and the refusal to overwrite. The gather step reads the cloud and is
not run here. Every figure below is invented for these tests. Standard library only.

Checks: T-GATE-58
"""

from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
for entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import weekly_cost_estimate as estimate  # noqa: E402


def sku(description: str, unit: str, tiers: list[tuple[str, str]], service: str = "S") -> dict[str, Any]:
    return {
        "service": service,
        "description": description,
        "sku_id": "AAAA-BBBB-CCCC",
        "unit": unit,
        "effective_time": "2026-12-01T00:00:00Z",
        "tiers": [{"start": start, "usd": usd} for start, usd in tiers],
    }


def quantities() -> dict[str, Any]:
    prices = {
        "run_cpu": sku("Services CPU (Request-based billing)", "second", [("0", "0.00002")]),
        "run_memory": sku("Services Memory (Request-based billing)", "gibibyte second", [("0", "0.000002")]),
        "run_requests": sku("Requests", "count", [("0", "0"), ("2000000", "0.0000004")]),
        "job_cpu": sku("Jobs CPU in us-central1", "second", [("0", "0.00001")]),
        "job_memory": sku("Jobs Memory in us-central1", "gibibyte second", [("0", "0.000001")]),
        "sql_micro": sku("Micro", "hour", [("0", "0.01")]),
        "sql_ssd": sku("Standard storage", "gibibyte month", [("0", "0.2")]),
        "secret_versions": sku("Secret version replica storage", "month", [("0", "0"), ("6", "0.06")]),
        "scheduler_jobs": sku("Jobs", "count", [("0", "0"), ("93", "0.003")]),
        "registry_storage": sku("Artifact Registry Storage", "gibibyte month", [("0", "0"), ("0.5", "0.1")]),
        "log_storage": sku("Log Storage cost", "gibibyte", [("0", "0"), ("50", "0.5")]),
        "uptime_checks": sku("Monitoring Uptime Checks", "count", [("0", "0"), ("1000000", "0.0003")]),
    }
    return {
        "schema": estimate.QUANTITIES_SCHEMA,
        "gathered_utc": "2026-12-09T10:00:00Z",
        # 14 days exactly.
        "window": {"start_utc": "2026-11-25T00:00:00Z", "end_utc": "2026-12-09T00:00:00Z", "start_event": "E"},
        "measured": {
            "service_billable_seconds": {"svc-a": 1000.0, "svc-b": 500.0},
            "service_requests": {"svc-a": 300.0, "svc-b": 100.0},
            "job_billable_seconds": {"job-a": 200.0, "job-gone": 10.0},
            "log_bytes_ingested": float(1024**3),
            "sql_up_mean": 1.0,
            "metrics": {"service_billable_seconds": "m"},
        },
        "configuration": {
            "services": {"svc-a": {"cpu": "1", "memory": "1Gi"}, "svc-b": {"cpu": "2", "memory": "512Mi"}},
            "jobs": {"job-a": {"cpu": "1", "memory": "2Gi"}},
            "sql": [
                {
                    "tier": "db-f1-micro",
                    "edition": "ENTERPRISE",
                    "disk_gb": 10,
                    "disk_type": "PD_SSD",
                    "backups": False,
                    "availability": "ZONAL",
                    "activation": "ALWAYS",
                }
            ],
            "secret_versions_enabled": 12,
            "scheduler_jobs": 2,
            "registry_bytes": 2 * 1024**3,
            "uptime_checks": [{"period": "900s", "regions": 3}],
        },
        "prices": prices,
        "price_source": "synthetic",
    }


MODEL = {
    "claude_usd": "1.40",
    "gemini_usd": "0.00",
    "period_start_utc": "2026-12-08T00:00:00Z",
    "period_end_utc": "2026-12-09T00:00:00Z",
    "basis": "synthetic",
    "source": "synthetic",
}


def line(record: dict[str, Any], item: str) -> dict[str, Any]:
    return next(entry for entry in record["lines"] if entry["item"] == item)


class ComputeTests(unittest.TestCase):
    def test_service_lines_show_unit_price_and_quantity(self) -> None:
        record = estimate.compute(quantities(), MODEL)
        cpu_b = line(record, "Cloud Run service svc-b: CPU")
        self.assertEqual(Decimal(cpu_b["quantity"]), Decimal("1000.000"))  # 500 s x 2 vCPU
        self.assertEqual(cpu_b["unit_price_usd"], "0.00002")
        self.assertEqual(Decimal(cpu_b["gross_usd"]), Decimal("0.020000"))
        memory_b = line(record, "Cloud Run service svc-b: memory")
        self.assertEqual(Decimal(memory_b["quantity"]), Decimal("250.000"))  # 500 s x 0.5 GiB
        for entry in record["lines"]:
            self.assertIn("unit_price_usd", entry)
            self.assertIn("quantity", entry)
            self.assertNotIn("E", entry["unit_price_usd"])

    def test_free_tiers_are_capped_at_use_and_lines_sum_to_totals(self) -> None:
        record = estimate.compute(quantities(), MODEL)
        cpu_free = next(item for item in record["free_tiers"] if item["item"].endswith("CPU free tier"))
        self.assertEqual(Decimal(cpu_free["applied_quantity"]), Decimal("2000.000"))  # all 1000 + 1000 used
        gross = sum(Decimal(entry["gross_usd"]) for entry in record["lines"])
        credits = sum(Decimal(item["credit_usd"]) for item in record["free_tiers"])
        self.assertEqual(Decimal(record["totals"]["window_gross_usd"]), gross)
        self.assertEqual(Decimal(record["totals"]["window_net_usd"]), gross + credits)
        self.assertLessEqual(credits, 0)

    def test_weekly_figures_are_half_of_a_fourteen_day_window(self) -> None:
        record = estimate.compute(quantities(), MODEL)
        totals = record["totals"]
        # Each figure is rounded to six places on its own, so the halves may differ by one in the last place.
        difference = Decimal(totals["weekly_gross_usd"]) * 2 - Decimal(totals["window_gross_usd"])
        self.assertLessEqual(abs(difference), Decimal("0.000002"))
        self.assertEqual(record["model_api"]["weekly_at_campaign_load_usd"], "9.800000")  # 1.40 per day
        self.assertTrue(record["passed"])
        self.assertIn("not a bill", record["label"])

    def test_cloud_sql_hours_and_storage(self) -> None:
        record = estimate.compute(quantities(), MODEL)
        instance = line(record, "Cloud SQL instance (db-f1-micro, ENTERPRISE)")
        self.assertEqual(Decimal(instance["quantity"]), Decimal("336.000"))
        self.assertEqual(Decimal(instance["gross_usd"]), Decimal("3.360000"))

    def test_unlisted_job_is_priced_with_assumed_limits(self) -> None:
        record = estimate.compute(quantities(), MODEL)
        gone = line(record, "Cloud Run job job-gone: CPU")
        self.assertIn("no longer listed", gone["note"])
        self.assertEqual(Decimal(gone["quantity"]), Decimal("10.000"))

    def test_sql_down_or_short_window_fails(self) -> None:
        down = quantities()
        down["measured"]["sql_up_mean"] = 0.5
        self.assertFalse(estimate.compute(down, MODEL)["passed"])
        short = quantities()
        short["window"]["end_utc"] = "2026-11-30T00:00:00Z"
        record = estimate.compute(short, MODEL)
        self.assertFalse(record["passed"])
        self.assertTrue(any("fewer than seven" in problem for problem in record["problems"]))

    def test_unmapped_sql_tier_is_a_problem(self) -> None:
        other = copy.deepcopy(quantities())
        other["configuration"]["sql"][0]["tier"] = "db-custom-2-7680"
        record = estimate.compute(other, MODEL)
        self.assertFalse(record["passed"])

    def test_compute_refuses_an_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "q.json").write_text(json.dumps(quantities()), encoding="utf-8")
            (base / "m.json").write_text(json.dumps(MODEL), encoding="utf-8")
            out = base / "out.json"
            argv = ["compute", str(base / "q.json"), "--model-spend", str(base / "m.json"), "--out", str(out)]
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(estimate.main(argv), 0)
                self.assertEqual(estimate.main(argv), 2)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["schema"], estimate.SCHEMA)


if __name__ == "__main__":
    unittest.main()
