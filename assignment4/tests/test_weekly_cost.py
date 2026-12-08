"""Tests of scripts/weekly_cost.py: deployment cost per week as line items from the cloud billing export.

The check T-GATE-58 needs weekly line items from a billing window of at least seven days that started with the M3
deployment, with Cloud SQL running throughout, model API spend as its own line and every estimate showing its unit
price and quantity. These tests cover the offline tool: the header-driven column mapping (aliases, dropped project
and billing-account columns whose values never reach the output), the window rule (from a synthetic ledger event in a
temporary directory and from the real M3 event file of the repository, read only), the exclusion of partial days,
the seven-day floor, the Cloud SQL days, the Cloud Run split estimate, the line items summing to the totals, credits
and net, the model spend line, the refusal to overwrite, the header subcommand and the redaction. The billing export
of the real window is the check's evidence; no test here is.

Every export below is synthetic, built inline: the service names are product names, and the SKU ids, sentinels and
figures are invented for these tests. Standard library only.

Checks: T-GATE-58
"""

from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
for entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import weekly_cost as wc  # noqa: E402

from deploy.cloud import names  # noqa: E402
from deploy.cloud.records import CredentialShapeError, Redactor, render  # noqa: E402

FIRST_DAY = date(2026, 11, 24)
DAY_COUNT = 10  # 2026-11-24 (partial, before the window) to 2026-12-03 (the export date's partial day)
NOW = "2026-12-05T00:00:00Z"
# Values of the columns that must be dropped by name; none may reach a row, the record or the output.
PROJECT_NAME = "synthetic-project-name-sentinel"
PROJECT_ID = "synthetic-project-id-sentinel"
PROJECT_NUMBER = "SYN-PROJECT-NUMBER-SENTINEL"
PROJECT_HIERARCHY = "synthetic/hierarchy/sentinel"
BILLING_ACCOUNT = "SYN-BILLING-ACCOUNT-SENTINEL"
SENTINELS = (PROJECT_NAME, PROJECT_ID, PROJECT_NUMBER, PROJECT_HIERARCHY, BILLING_ACCOUNT)
DROPPED_COLUMNS = ("Project name", "Project ID", "Project number", "Project hierarchy", "Billing account ID")
HEADER = (
    *DROPPED_COLUMNS,
    "Service description",
    "Service ID",
    "SKU description",
    "SKU ID",
    "Usage start date",
    "Usage end date",
    "Usage amount",
    "Usage unit",
    "Cost ($)",
    "Discounts ($)",
    "Promotions and others ($)",
    "Subtotal ($)",
    "Currency",
)
# (service, SKU description, SKU id, usage amount, usage unit, cost, discount, promotion) of every synthetic day.
# Per day: gross 1.64, credits -0.16, net 1.48; Cloud SQL net 1.16 and Cloud Run net 0.25.
DAILY = (
    ("Cloud SQL", "Synthetic SQL vCPU", "SYN-SQL-0001", "24", "hour", "1.200000", "-0.100000", "0"),
    ("Cloud SQL", "Synthetic SQL storage", "SYN-SQL-0002", "0.33", "gibibyte month", "0.060000", "0", "0"),
    ("Cloud Run", "Synthetic Run CPU", "SYN-RUN-0001", "3600", "vCPU-second", "0.300000", "0", "-0.050000"),
    ("Secret Manager", "Synthetic secret versions", "SYN-SEC-0001", "40", "count", "0.010000", "0", "0"),
    ("Cloud Scheduler", "Synthetic scheduler jobs", "SYN-SCH-0001", "2", "count", "0", "0", "0"),
    ("Cloud Logging", "Synthetic log storage", "SYN-LOG-0001", "0.01", "gibibyte", "0", "0", "0"),
    ("Cloud Monitoring", "Synthetic metric volume", "SYN-MON-0001", "1", "mebibyte", "0", "0", "0"),
    ("Artifact Registry", "Synthetic image storage", "SYN-ART-0001", "1.5", "gibibyte month", "0.020000", "0", "0"),
    ("Generative Language API", "Synthetic tokens", "SYN-GEN-0001", "1000", "count", "0.050000", "0", "-0.010000"),
)
SYNTHETIC_EVENT_ID = f"20261125T064000{'0' * 6}Z-change-abcdef0123"
SYNTHETIC_RECORDED = "2026-11-25T06:40:00.000000Z"
SPLIT = {
    "schema": "a4-cloud-run-split/1",
    "basis": "synthetic billable instance seconds for the tests",
    "unit": "billable instance seconds",
    "services": [
        {"service": "csci599-a4-desk", "quantity": 50},
        {"service": "csci599-a4-gate", "quantity": 30},
        {"service": "csci599-a4-counterparty", "quantity": 20},
    ],
}
SPEND = {"usd": 4.0, "basis": "list price from the model-call meters", "source": "synthetic-meter-summary"}

Row = dict[str, str]


def day_rows(
    first: date = FIRST_DAY,
    count: int = DAY_COUNT,
    omit: Callable[[date, str], bool] | None = None,
    extra: Callable[[date], list[Row]] | None = None,
) -> list[Row]:
    """The synthetic rows of every day, keyed by column name."""
    rows: list[Row] = []
    for offset in range(count):
        day = first + timedelta(days=offset)
        for service, sku, sku_id, usage, unit, cost, discount, promotion in DAILY:
            if omit is not None and omit(day, service):
                continue
            rows.append(row(day, service, sku, sku_id, usage, unit, cost, discount, promotion))
        rows.extend(extra(day) if extra is not None else [])
    return rows


def row(
    day: date,
    service: str,
    sku: str,
    sku_id: str,
    usage: str,
    unit: str,
    cost: str,
    discount: str = "0",
    promotion: str = "0",
    **more: str,
) -> Row:
    subtotal = Decimal(cost) + Decimal(discount) + Decimal(promotion)
    values = {
        "Project name": PROJECT_NAME,
        "Project ID": PROJECT_ID,
        "Project number": PROJECT_NUMBER,
        "Project hierarchy": PROJECT_HIERARCHY,
        "Billing account ID": BILLING_ACCOUNT,
        "Service description": service,
        "Service ID": "SYN-SVC-ID",
        "SKU description": sku,
        "SKU ID": sku_id,
        "Usage start date": day.isoformat(),
        "Usage end date": day.isoformat(),
        "Usage amount": usage,
        "Usage unit": unit,
        "Cost ($)": cost,
        "Discounts ($)": discount,
        "Promotions and others ($)": promotion,
        "Subtotal ($)": format(subtotal, "f"),
        "Currency": "USD",
    }
    values.update(more)
    return values


def to_csv(rows: Sequence[Row], header: Sequence[str] = HEADER) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for values in rows:
        writer.writerow([values.get(name, "") for name in header])
    return buffer.getvalue().encode("utf-8")


def as_json(data: Mapping[str, Any]) -> bytes:
    return json.dumps(data).encode("ascii")


def write_event(root: Path, event_id: str, recorded: str, **overrides: Any) -> None:
    event: dict[str, Any] = {
        "id": event_id,
        "kind": "change",
        "summary": "Synthetic deploy of the walking skeleton for the weekly cost tests",
        "recorded_at_utc": recorded,
    }
    event.update(overrides)
    event = {name: value for name, value in event.items() if value is not None}
    path = root / "planning" / "events" / f"{event_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(event), encoding="ascii")


def write_inventory(root: Path, value: str | None = "2026-11-25T05:50:00Z") -> None:
    path = root / wc.INVENTORY_EVIDENCE
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"project": PROJECT_ID}  # never read: only billing_window_start is
    if value is not None:
        data[wc.INVENTORY_KEY] = value
    path.write_text(json.dumps(data), encoding="ascii")


def item(record: Mapping[str, Any], name: str) -> dict[str, Any]:
    found = [line for line in record["line_items"] if line["item"] == name]
    if len(found) != 1:
        raise AssertionError(f"expected one line item {name}, found {len(found)}")
    line: dict[str, Any] = found[0]
    return line


def cloud_lines(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [line for line in record["line_items"] if line["billed_in"] == "the cloud account"]


class WeeklyCostCase(unittest.TestCase):
    """A temporary assignment root with a synthetic ledger event and inventory record."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "root"
        write_event(self.root, SYNTHETIC_EVENT_ID, SYNTHETIC_RECORDED)
        write_inventory(self.root)
        self.work = Path(directory.name) / "work"
        self.work.mkdir()

    def record(
        self,
        data: bytes | None = None,
        *,
        split: Mapping[str, Any] | None = SPLIT,
        spend: Mapping[str, Any] | None = SPEND,
        root: Path | None = None,
        event_id: str = SYNTHETIC_EVENT_ID,
        days_cap: int | None = None,
        end: date | None = None,
    ) -> dict[str, Any]:
        record, protected = wc.compute_record(
            root or self.root,
            data if data is not None else to_csv(day_rows()),
            split_data=as_json(split) if split is not None else None,
            model_spend_data=as_json(spend) if spend is not None else None,
            event_id=event_id,
            days_cap=days_cap,
            end=end,
            now=NOW,
        )
        rendered: dict[str, Any] = json.loads(wc.render_record(record, protected))
        return rendered

    def cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = wc.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def export_file(self, data: bytes, name: str = "billing-export.csv") -> Path:
        path = self.work / name
        path.write_bytes(data)
        return path

    def json_file(self, data: Mapping[str, Any], name: str) -> Path:
        path = self.work / name
        path.write_bytes(as_json(data))
        return path


class HeaderMappingTests(WeeklyCostCase):
    def test_aliases_match_without_case_unit_or_spacing_and_the_first_alias_wins(self) -> None:
        header = [
            "  USAGE   start_date (Pacific time) ",
            "service description",
            "Sku Description",
            "Cost (USD)",
            "Unrounded Cost ($)",
            "Discounts ($)",
            "Unrounded discounts ($)",
            "Promotions and others ($)",
            "Subtotal ($)",
            "Usage amount",
            "usage_unit",
            "Currency",
            "Service ID",
        ]
        mapping = wc.map_columns(header).describe()
        self.assertEqual(mapping["fields"]["day"], header[0])
        self.assertEqual(mapping["fields"]["service"], "service description")
        self.assertEqual(mapping["fields"]["sku"], "Sku Description")
        self.assertEqual(mapping["fields"]["cost"], "Unrounded Cost ($)")
        self.assertEqual(mapping["fields"]["usage_unit"], "usage_unit")
        self.assertEqual(mapping["alternates"]["cost"], ["Cost (USD)"])
        self.assertEqual(mapping["credit_columns"], ["Unrounded discounts ($)", "Promotions and others ($)"])
        self.assertEqual(mapping["alternates"]["credits:discounts"], ["Discounts ($)"])
        self.assertEqual(mapping["unmapped_columns"], ["Service ID"])
        self.assertEqual(mapping["missing_required_fields"], [])
        self.assertEqual(wc.normalize_header("  Cost  (USD) "), "cost")

    def test_project_and_billing_account_columns_are_dropped_by_name(self) -> None:
        columns = wc.map_columns(HEADER)
        self.assertEqual(columns.dropped, DROPPED_COLUMNS)
        kept = {columns.header[index] for index in columns.fields.values()} | set(columns.unmapped)
        self.assertFalse(kept & set(DROPPED_COLUMNS))
        export = wc.parse_export(to_csv(day_rows()))
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, repr(export.rows))

    def test_dropped_values_never_reach_the_record_or_the_output(self) -> None:
        export = self.export_file(to_csv(day_rows()))
        out = self.work / "record.json"
        code, stdout, stderr = self.cli(
            "compute",
            str(export),
            "--out",
            str(out),
            "--root",
            str(self.root),
            "--event",
            SYNTHETIC_EVENT_ID,
            "--split",
            str(self.json_file(SPLIT, "split.json")),
            "--model-spend",
            str(self.json_file(SPEND, "spend.json")),
        )
        self.assertEqual(code, 0, stderr)
        text = out.read_text(encoding="ascii")
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, text)
            self.assertNotIn(sentinel, stdout + stderr)
        record = json.loads(text)
        self.assertEqual(record["export"]["columns"]["dropped_columns"], list(DROPPED_COLUMNS))

    def test_the_header_subcommand_reads_only_the_first_line(self) -> None:
        data = to_csv([], HEADER) + b"\xff\xfe this line is not UTF-8 and is never read\n"
        code, stdout, stderr = self.cli("header", str(self.export_file(data)))
        self.assertEqual(code, 0, stderr)
        mapping = json.loads(stdout)
        self.assertEqual(mapping["fields"]["day"], "Usage start date")
        self.assertEqual(mapping["fields"]["day_end"], "Usage end date")
        self.assertEqual(mapping["fields"]["cost"], "Cost ($)")
        self.assertEqual(mapping["fields"]["net"], "Subtotal ($)")
        self.assertEqual(mapping["credit_columns"], ["Discounts ($)", "Promotions and others ($)"])
        self.assertEqual(mapping["dropped_columns"], list(DROPPED_COLUMNS))
        self.assertEqual(mapping["unmapped_columns"], ["Service ID"])
        self.assertEqual(mapping["missing_required_fields"], [])
        without_sku = [name for name in HEADER if name != "SKU description"]
        code, stdout, _ = self.cli("header", str(self.export_file(to_csv([], without_sku), "no-sku.csv")))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(stdout)["missing_required_fields"], ["sku"])

    def test_a_missing_required_field_writes_nothing(self) -> None:
        header = [name for name in HEADER if name != "SKU description"]
        out = self.work / "record.json"
        export = self.export_file(to_csv(day_rows(), header))
        args = ("compute", str(export), "--out", str(out), "--root", str(self.root), "--event", SYNTHETIC_EVENT_ID)
        code, _, stderr = self.cli(*args)
        self.assertEqual(code, 2)
        self.assertIn("lacks the required fields sku", stderr)
        self.assertFalse(out.exists())

    def test_rows_that_are_not_daily_cannot_be_judged(self) -> None:
        header = [name for name in HEADER if name not in ("Usage start date", "Usage end date")]
        with self.assertRaisesRegex(wc.WeeklyCostError, "not daily"):
            wc.parse_export(to_csv(day_rows(), header))
        rows = day_rows()
        rows[0]["Usage end date"] = (FIRST_DAY + timedelta(days=7)).isoformat()
        with self.assertRaisesRegex(wc.WeeklyCostError, "spans more than one day"):
            wc.parse_export(to_csv(rows))
        rows = day_rows()
        rows[0]["Usage start date"] = f"{FIRST_DAY.isoformat()}T13:00:00"
        with self.assertRaisesRegex(wc.WeeklyCostError, "not daily"):
            wc.parse_export(to_csv(rows))

    def test_amounts_and_days_parse_strictly(self) -> None:
        self.assertEqual(wc.parse_amount("$1,234.50"), Decimal("1234.50"))
        self.assertEqual(wc.parse_amount("(0.10)"), Decimal("-0.10"))
        self.assertEqual(wc.parse_amount("-0.000001"), Decimal("-0.000001"))
        self.assertIsNone(wc.parse_amount("  "))
        for bad in ("1,23", "abc", "NaN", "1.2.3"):
            with self.assertRaises(ValueError, msg=bad):
                wc.parse_amount(bad)
        expected = date(2026, 11, 25)
        for text in (
            "2026-11-25",
            "2026-11-25T00:00:00-08:00",
            "2026-11-25 00:00:00 UTC",
            "Nov 25, 2026",
            "11/25/2026",
        ):
            self.assertEqual(wc.parse_day(text), expected, text)
        with self.assertRaises(ValueError):
            wc.parse_day("the week of 2026-11-25")
        rows = day_rows()
        rows[3]["Cost ($)"] = "twelve"
        with self.assertRaisesRegex(wc.WeeklyCostError, "row 5: the column 'Cost \\(\\$\\)'"):
            wc.parse_export(to_csv(rows))


class WindowTests(WeeklyCostCase):
    def test_the_window_starts_on_the_event_date_and_excludes_partial_days(self) -> None:
        record = self.record()
        window = record["window"]
        self.assertEqual((window["start"], window["end"], window["days"]), ("2026-11-25", "2026-12-02", 8))
        self.assertEqual(window["timezone"], "America/Los_Angeles")
        event = window["deployment_event"]
        self.assertEqual(event["id"], SYNTHETIC_EVENT_ID)
        self.assertEqual(event["recorded_at_utc"], SYNTHETIC_RECORDED)
        self.assertEqual(event["pacific_time"], "2026-11-24T22:40:00-08:00")
        self.assertEqual(event["summary_first_words"], "Synthetic deploy of the walking skeleton ...")
        self.assertEqual(window["billing_window_start"], "2026-11-25T05:50:00Z")
        excluded = [(day["day"], day["position"]) for day in window["excluded_days"]]
        self.assertEqual(excluded, [("2026-11-24", "before_the_window"), ("2026-12-03", "after_the_window")])
        before = window["excluded_totals"]["before_the_window"]
        self.assertEqual((before["days"], before["rows"], before["net"]), (1, len(DAILY), "1.480000"))
        self.assertEqual(window["excluded_totals"]["after_the_window"]["gross"], "1.640000")
        self.assertEqual(record["export"]["rows"], DAY_COUNT * len(DAILY))
        self.assertEqual(record["export"]["rows_in_window"], 8 * len(DAILY))
        self.assertEqual(record["totals"]["cloud"]["window_net"], "11.840000")
        self.assertEqual(record["problems"], [])
        self.assertTrue(record["passed"])

    def test_the_real_m3_event_and_inventory_fix_the_start_and_are_only_read(self) -> None:
        event_path = ASSIGNMENT_ROOT / "planning" / "events" / f"{wc.DEFAULT_EVENT_ID}.json"
        inventory_path = ASSIGNMENT_ROOT / wc.INVENTORY_EVIDENCE
        before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (event_path, inventory_path)]
        event = wc.read_event(ASSIGNMENT_ROOT, wc.DEFAULT_EVENT_ID)
        self.assertEqual(event.recorded_at.date(), date(2026, 11, 25))
        self.assertEqual(event.kind, "change")
        self.assertTrue(event.summary_first_words.startswith("M3 deploy of the walking skeleton"))
        text, instant, problem = wc.read_billing_window_start(ASSIGNMENT_ROOT)
        self.assertIsNone(problem)
        self.assertTrue(text is not None and text.startswith("2026-11-25T05:50:23"))
        self.assertTrue(instant is not None and instant < event.recorded_at)
        record = self.record(root=ASSIGNMENT_ROOT, event_id=wc.DEFAULT_EVENT_ID)
        window = record["window"]
        self.assertEqual(window["start"], "2026-11-25")
        self.assertEqual(window["deployment_event"]["id"], wc.DEFAULT_EVENT_ID)
        self.assertEqual(window["deployment_event"]["pacific_time"][:10], "2026-11-24")
        self.assertEqual(window["billing_window_start_pacific_time"][:10], "2026-11-24")
        self.assertEqual(record["problems"], [])
        self.assertTrue(record["passed"])
        after = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (event_path, inventory_path)]
        self.assertEqual(before, after)

    def test_an_explicit_end_is_inclusive_and_may_not_pass_the_export(self) -> None:
        record = self.record(end=date(2026, 12, 3))
        self.assertEqual((record["window"]["end"], record["window"]["days"]), ("2026-12-03", 9))
        self.assertEqual([day["day"] for day in record["window"]["excluded_days"]], ["2026-11-24"])
        record = self.record(end=date(2026, 12, 9))
        self.assertEqual(record["window"]["end"], "2026-12-03")
        self.assertTrue(any("after the last day of the export" in problem for problem in record["problems"]))
        self.assertFalse(record["passed"])

    def test_fewer_than_seven_days_fail(self) -> None:
        record = self.record(days_cap=6)
        self.assertEqual(record["window"]["days"], 6)
        self.assertIn("the window has 6 complete days; at least 7 are needed", record["problems"])
        self.assertFalse(record["passed"])
        self.assertEqual(self.record(days_cap=7)["window"]["days"], 7)
        record = self.record(to_csv(day_rows(count=7)))
        self.assertEqual((record["window"]["end"], record["window"]["days"]), ("2026-11-29", 5))
        self.assertFalse(record["passed"])

    def test_the_ledger_event_must_exist_and_be_complete(self) -> None:
        with self.assertRaisesRegex(wc.WeeklyCostError, "form of a ledger event id"):
            self.record(event_id="../../outside")
        missing = f"20261125T064000{'0' * 6}Z-change-abcdef9999"
        with self.assertRaisesRegex(wc.WeeklyCostError, "the ledger has no event"):
            self.record(event_id=missing)
        incomplete = f"20261125T065000{'0' * 6}Z-change-abcdef0124"
        write_event(self.root, incomplete, "2026-11-25T06:50:00Z", summary=None)
        with self.assertRaisesRegex(wc.WeeklyCostError, "has no summary"):
            self.record(event_id=incomplete)

    def test_a_start_day_that_holds_the_deployment_in_pacific_time_fails(self) -> None:
        late = f"20261125T100000{'0' * 6}Z-change-abcdef0125"
        write_event(self.root, late, "2026-11-25T10:00:00Z")
        record = self.record(event_id=late)
        self.assertEqual(record["window"]["start"], "2026-11-25")
        self.assertIn("not a complete day", " ".join(record["problems"]))
        self.assertFalse(record["passed"])

    def test_a_missing_billing_window_start_is_a_problem(self) -> None:
        write_inventory(self.root, None)
        record = self.record()
        self.assertIsNone(record["window"]["billing_window_start"])
        self.assertIn("has no billing_window_start", " ".join(record["problems"]))
        self.assertFalse(record["passed"])


class CloudSqlTests(WeeklyCostCase):
    def test_every_window_day_shows_cloud_sql(self) -> None:
        days = self.record()["cloud_sql_days"]
        self.assertEqual(len(days), 8)
        self.assertTrue(all(day["running"] and day["rows_showing_use"] == 2 for day in days))
        self.assertEqual(days[0]["net"], "1.160000")

    def test_a_window_day_without_cloud_sql_fails(self) -> None:
        gap = date(2026, 11, 28)
        rows = day_rows(omit=lambda day, service: day == gap and service == "Cloud SQL")
        record = self.record(to_csv(rows))
        running = {day["day"]: day["running"] for day in record["cloud_sql_days"]}
        self.assertFalse(running["2026-11-28"])
        self.assertIn("Cloud SQL shows no use on 1 window days: 2026-11-28", record["problems"])
        self.assertFalse(record["passed"])

    def test_cost_stands_in_for_an_absent_usage_amount(self) -> None:
        header = [name for name in HEADER if name != "Usage amount"]
        record = self.record(to_csv(day_rows(), header))
        self.assertTrue(all(day["running"] for day in record["cloud_sql_days"]))
        gap = date(2026, 11, 30)
        rows = day_rows()
        for values in rows:
            if values["Usage start date"] == gap.isoformat() and values["Service description"] == "Cloud SQL":
                values.update({"Cost ($)": "0", "Discounts ($)": "0", "Subtotal ($)": "0"})
        record = self.record(to_csv(rows, header))
        self.assertIn("Cloud SQL shows no use on 1 window days: 2026-11-30", record["problems"])
        rows = day_rows()
        for values in rows:
            if values["Usage start date"] == gap.isoformat() and values["Service description"] == "Cloud SQL":
                values["Usage amount"] = "0"
        self.assertFalse(self.record(to_csv(rows))["passed"])


class LineItemTests(WeeklyCostCase):
    def test_the_lines_sum_to_the_cloud_totals_and_every_service_has_a_line(self) -> None:
        record = self.record()
        lines = cloud_lines(record)
        names_found = [line["item"] for line in lines]
        expected = [
            "cloud_run:csci599-a4-desk",
            "cloud_run:csci599-a4-gate",
            "cloud_run:csci599-a4-counterparty",
            "cloud_sql",
            "secret_manager",
            "cloud_scheduler",
            "cloud_logging",
            "cloud_monitoring",
            "google_model_api",
            "other:artifact registry",
        ]
        self.assertEqual(names_found, expected)
        totals = record["totals"]["cloud"]
        for figure, total in (
            ("window_gross", "window_gross"),
            ("window_net", "window_net"),
            ("weekly_net", "weekly_net"),
        ):
            self.assertEqual(sum(Decimal(line[figure]) for line in lines), Decimal(totals[total]), figure)
        self.assertEqual(totals["window_gross"], "13.120000")
        self.assertEqual(totals["weekly_net"], "10.360000")
        self.assertEqual(record["totals"]["export_window"]["rounding_difference_net"], "0.000000")
        sql = item(record, "cloud_sql")
        self.assertEqual(
            (sql["window_net"], sql["mean_net_per_day"], sql["weekly_net"]), ("9.280000", "1.160000", "8.120000")
        )
        model_api = item(record, "google_model_api")
        self.assertEqual((model_api["services"], model_api["weekly_net"]), (["Generative Language API"], "0.280000"))
        self.assertEqual(item(record, "cloud_logging")["window_net"], "0.000000")
        self.assertIn("weekly figures use net", " ".join(record["rules"]))

    def test_the_cloud_run_split_estimate_shows_its_unit_price_and_quantity(self) -> None:
        record = self.record()
        desk = item(record, "cloud_run:csci599-a4-desk")
        self.assertIn("(estimate)", desk["label"])
        self.assertEqual(desk["basis"], "estimate from --split")
        estimate = desk["estimate"]
        self.assertEqual(estimate["quantity"], "50")
        self.assertEqual(estimate["total_quantity"], "100")
        self.assertEqual(estimate["unit"], "billable instance seconds")
        self.assertEqual(estimate["basis"], SPLIT["basis"])
        self.assertEqual(estimate["unit_price_net"], "0.020000000")
        self.assertEqual(
            (desk["window_gross"], desk["window_credits"], desk["window_net"]), ("1.200000", "-0.200000", "1.000000")
        )
        nets = [item(record, f"cloud_run:{service}")["window_net"] for service in wc.CLOUD_RUN_SERVICES]
        self.assertEqual(nets, ["1.000000", "0.600000", "0.400000"])
        self.assertTrue(record["inputs"]["split"]["used"])

    def test_the_split_puts_the_rounding_remainder_on_one_service(self) -> None:
        split = dict(SPLIT, services=[{"service": service, "quantity": 1} for service in wc.CLOUD_RUN_SERVICES])
        record = self.record(split=split)
        nets = [Decimal(item(record, f"cloud_run:{service}")["window_net"]) for service in wc.CLOUD_RUN_SERVICES]
        self.assertEqual(sum(nets), Decimal("2.000000"))
        self.assertEqual(sorted(nets), [Decimal("0.666666"), Decimal("0.666667"), Decimal("0.666667")])

    def test_an_export_split_by_resource_is_measured_not_estimated(self) -> None:
        def per_service(day: date) -> list[Row]:
            cost = {"csci599-a4-desk": "0.100000", "csci599-a4-gate": "0.100000", "csci599-a4-counterparty": "0.050000"}
            rows = [
                row(
                    day,
                    "Cloud Run",
                    "Synthetic Run CPU",
                    "SYN-RUN-0001",
                    "1",
                    "vCPU-second",
                    value,
                    **{"Resource name": f"locations/us-central1/services/{service}"},
                )
                for service, value in cost.items()
            ]
            job = "locations/us-central1/jobs/csci599-a4-migrate"
            rows.append(
                row(
                    day,
                    "Cloud Run",
                    "Synthetic Job CPU",
                    "SYN-RUN-0002",
                    "1",
                    "vCPU-second",
                    "0.010000",
                    **{"Resource name": job},
                )
            )
            return rows

        rows = day_rows(omit=lambda _day, service: service == "Cloud Run", extra=per_service)
        record = self.record(to_csv(rows, (*HEADER, "Resource name")))
        desk = item(record, "cloud_run:csci599-a4-desk")
        self.assertEqual(desk["basis"], "measured from the export's resource column")
        self.assertIsNone(desk["estimate"])
        self.assertEqual((desk["rows"], desk["window_net"]), (8, "0.800000"))
        self.assertEqual(item(record, "cloud_run_other_resources")["window_net"], "0.080000")
        self.assertFalse(record["inputs"]["split"]["used"])
        self.assertIn("the export splits Cloud Run by service, so --split was not used", record["notes"])
        self.assertEqual(record["problems"], [])

    def test_without_a_split_the_service_lines_are_missing_and_the_result_fails(self) -> None:
        record = self.record(split=None)
        names_found = {line["item"] for line in record["line_items"]}
        self.assertIn("cloud_run_unsplit", names_found)
        self.assertFalse({f"cloud_run:{service}" for service in wc.CLOUD_RUN_SERVICES} & names_found)
        self.assertEqual(item(record, "cloud_run_unsplit")["window_net"], "2.000000")
        self.assertIn("per-service lines are missing", " ".join(record["problems"]))
        self.assertFalse(record["cloud_lines_passed"])
        self.assertFalse(record["passed"])
        lines = cloud_lines(record)
        self.assertEqual(sum(Decimal(line["window_net"]) for line in lines), Decimal("11.840000"))

    def test_a_split_file_must_name_the_three_services_with_quantities(self) -> None:
        services = SPLIT["services"]
        assert isinstance(services, list)
        bad: list[dict[str, Any]] = [
            dict(SPLIT, schema="a4-cloud-run-split/0"),
            dict(SPLIT, services=services[:2]),
            dict(SPLIT, services=[*services, {"service": "csci599-a4-migrate", "quantity": 1}]),
            dict(SPLIT, services=[dict(services[0], quantity=-1), *services[1:]]),
            dict(SPLIT, services=[dict(services[0], quantity=True), *services[1:]]),
            dict(SPLIT, services=[dict(service, quantity=0) for service in services]),
            dict(SPLIT, basis=" "),
            dict(SPLIT, extra="field"),
        ]
        for split in bad:
            with self.assertRaises(wc.WeeklyCostError, msg=json.dumps(split)):
                wc.load_split(as_json(split))
        with self.assertRaises(wc.WeeklyCostError):
            wc.load_split(b'{"schema": "a4-cloud-run-split/1", "basis": "b", "unit": "u", "services": NaN}')

    def test_gross_credits_and_net_and_weekly_figures_use_net(self) -> None:
        record = self.record()
        cloud = record["totals"]["cloud"]
        self.assertEqual(
            (cloud["window_gross"], cloud["window_credits"], cloud["window_net"]),
            ("13.120000", "-1.280000", "11.840000"),
        )
        self.assertEqual(cloud["weekly_net"], format(Decimal("11.84") * 7 / 8, ".6f"))
        self.assertIn("net cost", cloud["weekly_basis"])
        header = [name for name in HEADER if name not in ("Discounts ($)", "Promotions and others ($)")]
        record = self.record(to_csv(day_rows(), header))
        self.assertEqual(record["totals"]["cloud"]["window_credits"], "-1.280000")
        self.assertEqual(record["export"]["columns"]["credit_columns"], [])

    def test_a_net_column_that_disagrees_with_cost_plus_credits_is_a_problem(self) -> None:
        rows = day_rows()
        rows[12]["Subtotal ($)"] = "9.990000"
        record = self.record(to_csv(rows))
        self.assertEqual(record["export"]["net_column_mismatches"], 1)
        self.assertIn("differs from cost plus credits", " ".join(record["problems"]))
        self.assertFalse(record["passed"])

    def test_the_model_spend_line_present_and_absent(self) -> None:
        record = self.record()
        line = item(record, "model_spend_outside_cloud")
        self.assertTrue(line["supplied"])
        self.assertEqual(line["billed_in"], "outside the cloud account")
        self.assertIn("list price", line["label"])
        self.assertEqual((line["window_usd"], line["weekly_usd"]), ("4.000000", "3.500000"))
        self.assertEqual((line["basis"], line["source"]), (SPEND["basis"], SPEND["source"]))
        self.assertEqual(record["totals"]["weekly_net_with_model_spend"], "13.860000")
        self.assertTrue(record["passed"])
        self.assertTrue(wc.MODEL_SPEND_REQUIRED)
        record = self.record(spend=None)
        line = item(record, "model_spend_outside_cloud")
        self.assertFalse(line["supplied"])
        self.assertIn("not supplied", line["note"])
        self.assertNotIn("weekly_usd", line)
        self.assertEqual(record["problems"], [])
        self.assertEqual(record["pending"], ["model spend outside the cloud account"])
        self.assertTrue(record["cloud_lines_passed"])
        self.assertFalse(record["passed"])
        self.assertIsNone(record["totals"]["weekly_net_with_model_spend"])
        for spend in (dict(SPEND, usd=-1), dict(SPEND, usd="4"), dict(SPEND, source=""), {"usd": 1, "basis": "b"}):
            with self.assertRaises(wc.WeeklyCostError, msg=json.dumps(spend)):
                wc.load_model_spend(as_json(spend))


class OutputTests(WeeklyCostCase):
    def compute(self, data: bytes, out: Path) -> tuple[int, str, str]:
        return self.cli(
            "compute",
            str(self.export_file(data)),
            "--out",
            str(out),
            "--root",
            str(self.root),
            "--event",
            SYNTHETIC_EVENT_ID,
            "--split",
            str(self.json_file(SPLIT, "split.json")),
        )

    def test_the_record_is_written_once_and_never_overwritten(self) -> None:
        data = to_csv(day_rows())
        out = self.work / "record.json"
        code, stdout, stderr = self.compute(data, out)
        self.assertEqual(code, 1, stderr)  # the model spend was not supplied, so passed is false
        self.assertIn("PENDING model spend outside the cloud account", stdout)
        self.assertIn("passed: false", stdout)
        first = out.read_bytes()
        record = json.loads(first)
        self.assertEqual(record["schema"], "a4-weekly-cost/1")
        self.assertEqual(record["check"], "T-GATE-58")
        self.assertEqual(record["export"]["sha256"], hashlib.sha256(data).hexdigest())
        self.assertTrue(first.isascii())
        code, _, stderr = self.compute(data, out)
        self.assertEqual(code, 2)
        self.assertIn("never overwritten", stderr)
        self.assertEqual(out.read_bytes(), first)

    def test_the_record_holds_no_export_path_and_no_raw_row(self) -> None:
        data = to_csv(day_rows())
        out = self.work / "record.json"
        self.compute(data, out)
        text = out.read_text(encoding="ascii")
        self.assertNotIn("billing-export", text)
        self.assertNotIn(str(self.work), text)
        for line in data.decode("utf-8").splitlines()[1:4]:
            self.assertNotIn(line, text)
        self.assertNotIn("SYN-SQL-0001", text)
        self.assertNotIn("Synthetic SQL vCPU", text)

    def test_a_credential_shape_is_refused_and_nothing_is_written(self) -> None:
        shaped = "ya29." + "synthetic-access-value"
        rows = day_rows(extra=lambda day: [row(day, shaped, "Synthetic odd SKU", "SYN-ODD-0001", "1", "count", "0.01")])
        out = self.work / "record.json"
        code, _, stderr = self.compute(to_csv(rows), out)
        self.assertEqual(code, 2)
        self.assertIn("credential", stderr)
        self.assertFalse(out.exists())
        with self.assertRaises(CredentialShapeError):
            wc.render_record({"label": shaped}, {})

    def test_protected_values_survive_the_redaction_and_other_long_numbers_do_not(self) -> None:
        digits = "".join(str(digit) for digit in range(10))
        digest = digits + "a" * 54
        self.assertIn("<number>", render({"sha256": digest}, Redactor({}, scrub_long_numbers=True)))
        text = wc.render_record({"sha256": "<protected:digest>"}, {"<protected:digest>": digest})
        self.assertEqual(json.loads(text)["sha256"], digest)
        with self.assertRaises(ValueError):
            wc.render_record({"value": "<protected:x>"}, {"<protected:x>": "not a digest"})
        service = f"Synthetic Service {digits}"
        rows = day_rows(extra=lambda day: [row(day, service, "Synthetic SKU", "SYN-NUM-0001", "1", "count", "0.01")])
        record = self.record(to_csv(rows))
        self.assertNotIn(digits, json.dumps(record))
        self.assertTrue(any("<number>" in line["label"] for line in record["line_items"]))

    def test_a_value_outside_ascii_keeps_the_record_ascii(self) -> None:
        service = "Caf" + chr(0xE9) + " Synthetic Service"
        rows = day_rows(extra=lambda day: [row(day, service, "Synthetic SKU", "SYN-ASC-0001", "1", "count", "0.01")])
        record, protected = wc.compute_record(
            self.root, to_csv(rows), split_data=as_json(SPLIT), event_id=SYNTHETIC_EVENT_ID, now=NOW
        )
        text = wc.render_record(record, protected)
        self.assertTrue(text.isascii())
        self.assertIn(service, [line.get("services", [None])[0] for line in json.loads(text)["line_items"]])

    def test_the_cloud_run_services_are_the_deployment_services(self) -> None:
        self.assertEqual(wc.CLOUD_RUN_SERVICES, names.SERVICES)

    def test_the_redaction_module_imports_only_the_standard_library(self) -> None:
        tree = ast.parse((ASSIGNMENT_ROOT / "deploy" / "cloud" / "records.py").read_text(encoding="utf-8"))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        outside = {name for name in modules if name.split(".")[0] not in sys.stdlib_module_names | {"__future__"}}
        self.assertEqual(outside, set())


if __name__ == "__main__":
    unittest.main()
