"""Deployment cost per week as line items from the cloud billing export (check T-GATE-58).

The check T-GATE-58 computes the deployment cost per week as line items from a billing window of at least seven days
that started with the deployment in M3, with Cloud SQL running throughout; model API spend is its own line and every
estimate shows its unit price and quantity (plan Section 7, Reporting rules: model charges billed outside the cloud
account are their own cost item). The owner exports the window from the billing console's Reports page as CSV,
grouped by SKU with daily rows, and this tool turns that file into one evidence record. The export's columns were not
known when the tool was written, so everything is driven by its header line:

- Columns. ``ALIASES`` maps each canonical field to the header names it accepts, compared case-insensitively after a
  trailing unit in parentheses such as "($)" or "(USD)" is dropped, underscores become spaces and runs of spaces are
  collapsed. The first alias of a field that the header holds wins; a later match is listed as an alternate and never
  read. Every column that ``CREDIT_ALIASES`` names is summed into the credits. A column naming a project, a billing
  account or the resource hierarchy (``DROPPED``) is dropped by its name before any value is read into a row; only
  its name is listed. The required fields are a per-row day, the service, the SKU description and the cost. Without
  a day column the rows are not daily, the window cannot be judged, and the tool stops with that problem.
- Window, fixed before any figure is read. It starts on the UTC date of the M3 deployment event of the ledger
  (``DEFAULT_EVENT_ID``; the event file must hold its id, a kind, a summary and recorded_at_utc), and the record also
  states ``billing_window_start``, the earliest resource creation, from ``INVENTORY_EVIDENCE``. The console's days
  are US Pacific time days (America/Los_Angeles), taken as written in the day column and never converted. The
  deployment fell late on 2026-11-24 Pacific time, so that billing day is partial: rows before the start are excluded
  and reported with their totals, never counted inside the window. The window ends on ``--end`` (inclusive) or,
  without it, on the day before the last day of the export, which is taken as the export date's partial day;
  ``--days N`` caps its length. Days after the end are excluded and reported the same way. A window of fewer than
  seven days fails the result.
- Cloud SQL runs throughout: every window day has a Cloud SQL row with a usage amount above zero, or a cost above
  zero where the usage amount is absent; a day without one fails the result.
- Line items, each with its window figures, mean net per day and weekly net (window net x 7 / days): the three
  Cloud Run services, Cloud SQL, Secret Manager, Cloud Scheduler, Cloud Logging, Cloud Monitoring, the Google model
  API (``MODEL_API_SERVICES``) and one line per other service of the export, so that the lines sum to the cloud
  totals and nothing is dropped. Cloud Run is split by the export's resource column when every Cloud Run row of the
  window names a resource. Otherwise ``--split`` (schema a4-cloud-run-split/1) allocates the Cloud Run cost by each
  service's share of a quantity, an estimate that shows its unit price and quantity. With neither, the per-service
  lines are missing and the result fails.
- Credits: gross is the cost column, credits the sum of the credit columns (net minus gross when only a net column
  exists) and net is gross plus credits; a net column next to credit columns is a cross-check. Weekly figures use
  net.
- Model spend billed outside the cloud account (the Claude API) is its own line at list price, read from
  ``--model-spend`` (``{"usd": number, "basis": text, "source": text}``, where usd is the list-price spend of the
  window's days). By ``MODEL_SPEND_REQUIRED``, without that file the line says it was not supplied, the cloud lines
  are still judged (``cloud_lines_passed``) and ``passed`` stays false until the file is supplied.

Commands (from the assignment directory)::

    python3 scripts/weekly_cost.py header EXPORT.csv
    python3 scripts/weekly_cost.py compute EXPORT.csv --out planning/evidence/<name>.json [--split FILE]
        [--model-spend FILE] [--event ID] [--days N] [--end YYYY-MM-DD]

``header`` reads only the first line and prints the mapping (canonical field to column name, credit columns,
alternates, unmapped and dropped columns, missing required fields); it exits 1 when a required field is missing.
``compute`` writes the record (schema a4-weekly-cost/1) to a new file and never overwrites one: the window, the
export's SHA-256, row count and column mapping (never its path or a raw row), the Cloud SQL days, the line items, the
totals, the rules applied, the problems and ``passed``. The record passes the redaction of deploy/cloud/records.py
(``Redactor({}, scrub_long_numbers=True)`` and ``render``, which refuses a credential shape). The validated digests
and the ledger event id are put back after it, because that redaction replaces every run of ten or more digits, which
a ledger event id always holds and a digest can. Exit status of ``compute``: 0 passed, 1 written but not passed, 2
nothing written (an input it cannot judge, an existing output or a credential shape). Money is computed with
decimal.Decimal and written in USD at six decimal places, unit prices at nine. Standard library only, apart from the
redaction module, which itself imports only the standard library; no network, cloud call or model call.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from deploy.cloud.records import CredentialShapeError, Redactor, holds_credential_shape, render, utc_now  # noqa: E402

SCHEMA = "a4-weekly-cost/1"
SPLIT_SCHEMA = "a4-cloud-run-split/1"
CHECK_ID = "T-GATE-58"
# The ledger event of the M3 deploy of the walking skeleton. It is written in two parts so that no line of this
# source holds a run of ten digits.
DEFAULT_EVENT_ID = "20261125T064351" + "486926Z-change-407cbbd44a"
INVENTORY_EVIDENCE = "planning/evidence/m3-t-dep-13-inventory-final-20261125.json"
INVENTORY_KEY = "billing_window_start"
BILLING_TIME_ZONE = "America/Los_Angeles"
# US Pacific standard time, UTC-8, is in force from 2026-11-01 09:00Z to 2027-03-14 10:00Z. The tool places an
# instant in a Pacific day only inside that period, so it needs no time zone database.
PACIFIC_STANDARD = timezone(timedelta(hours=-8), "PST")
PST_FROM = datetime(2026, 11, 1, 9, tzinfo=UTC)
PST_UNTIL = datetime(2027, 3, 14, 10, tzinfo=UTC)
MIN_DAYS = 7
DAYS_PER_WEEK = 7
# The model spend billed outside the cloud account is part of the check: without it the record is written and the
# cloud lines are judged, but passed stays false until the --model-spend file is supplied.
MODEL_SPEND_REQUIRED = True
# The three Cloud Run services of the deployment (deploy/cloud/names.py SERVICES; a test keeps the two equal).
CLOUD_RUN_SERVICES = ("csci599-a4-desk", "csci599-a4-gate", "csci599-a4-counterparty")
CURRENCY = "USD"
ZERO = Decimal(0)
MONEY_PLACES = Decimal("0.000001")
PRICE_PLACES = Decimal("0.000000001")
# A net column may be rounded to cents while the cost and credit columns are not.
NET_TOLERANCE = Decimal("0.01")
SUMMARY_WORDS = 6

REQUIRED = ("day", "service", "sku", "cost")
# Canonical field -> the header names it accepts, normalized by normalize_header. The first alias that the header
# holds wins the field; the owner's header-only sample may add aliases here.
ALIASES: dict[str, tuple[str, ...]] = {
    "day": (
        "usage start date",
        "usage date",
        "date",
        "day",
        "usage day",
        "usage start time",
        "usage start",
        "start date",
        "start time",
    ),
    "day_end": ("usage end date", "usage end time", "usage end", "end date", "end time"),
    "service": ("service description", "service", "service name"),
    "sku": ("sku description", "sku", "sku name"),
    "sku_id": ("sku id", "sku identifier"),
    "usage_amount": ("usage amount", "usage quantity", "usage", "quantity"),
    "usage_unit": ("usage unit", "usage amount unit", "unit"),
    "cost": ("unrounded cost", "cost", "gross cost", "cost before credits"),
    "net": ("unrounded subtotal", "subtotal", "net cost", "cost after credits", "net"),
    "currency": ("currency", "currency code"),
    "resource": ("resource name", "resource global name", "resource", "resource id", "resource labels", "labels"),
}
# Every column whose normalized name, without a leading "unrounded ", is one of these is a credit column. Where both a
# rounded and an unrounded column of one name exist, the unrounded one is summed and the other is an alternate.
CREDIT_ALIASES = (
    "discounts",
    "discount",
    "promotions",
    "promotion",
    "promotions and others",
    "credits",
    "credit",
    "savings",
    "other savings",
)
UNROUNDED = "unrounded "
# A column whose normalized name matches is dropped by its name before any value is read.
DROPPED = re.compile(
    r"\b(?:projects?|billing accounts?|account (?:id|name|number)|organizations?|folders?|ancestry|hierarchy)\b",
    re.ASCII,
)
_TRAILING_UNIT = re.compile(r"\s*\(([^()]{1,24})\)\s*$")
_CURRENCY_OF_UNIT = {"$": CURRENCY, "usd": CURRENCY, "us$": CURRENCY}

CLOUD_RUN = "cloud run"
MODEL_API_SERVICES = ("generative language api", "gemini api", "vertex ai", "vertex ai api", "cloud ai platform")
# (item, label, normalized service names) of the fixed cloud lines after the Cloud Run lines.
FIXED_ITEMS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("cloud_sql", "Cloud SQL", ("cloud sql",)),
    ("secret_manager", "Secret Manager", ("secret manager",)),
    ("cloud_scheduler", "Cloud Scheduler", ("cloud scheduler",)),
    ("cloud_logging", "Cloud Logging", ("cloud logging", "logging", "stackdriver logging")),
    ("cloud_monitoring", "Cloud Monitoring", ("cloud monitoring", "monitoring", "stackdriver monitoring")),
    ("google_model_api", "Google model API billed in the cloud account", MODEL_API_SERVICES),
)
CLOUD_SQL = "cloud sql"

EVENT_ID = re.compile(r"\d{8}T\d{12}Z-[a-z]+-[0-9a-f]{10}", re.ASCII)
SHA256_HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)
_ISO_DAY = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*(?:Z|UTC|[+-]\d{2}:?\d{2})?)?",
    re.ASCII,
)
DAY_FORMATS = ("%m/%d/%Y", "%Y/%m/%d", "%b %d, %Y", "%B %d, %Y", "%d %b %Y")
_AMOUNT = re.compile(
    r"(?P<sign>[+-]?)\$?(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d*)?|\.\d+)(?P<exponent>[eE][+-]?\d+)?",
    re.ASCII,
)
_RESOURCE_TOKEN = re.compile(r"[^A-Za-z0-9_.-]+", re.ASCII)

NO_DAILY_ROWS = (
    "the export has no per-row day column, so its rows are not daily and the window cannot be judged; export the "
    "window from the Reports page with daily rows grouped by SKU, or add the day column's name to ALIASES"
)
MODEL_SPEND_RULE = (
    "model spend billed outside the cloud account (the Claude API) is its own line at list price from --model-spend; "
    "without it the cloud lines are still judged but passed stays false (MODEL_SPEND_REQUIRED)"
)
RULES = (
    "window start: the UTC date of recorded_at_utc of the M3 deployment event of the ledger (window.deployment_event),"
    " fixed before the export was read; billing_window_start, the earliest resource creation, is stated beside it",
    "billing days are the console's US Pacific time days (America/Los_Angeles), taken as written in the day column "
    "and never converted",
    "rows on days before the start are excluded and reported with their totals: the billing day before the start "
    "holds the deployment and is partial",
    "the window ends on --end (inclusive) or, without it, on the day before the last day of the export, which is "
    "taken as the export date's partial day; --days caps the length; days after the end are excluded and reported",
    f"the window has at least {MIN_DAYS} complete days",
    "Cloud SQL runs throughout: every window day has a Cloud SQL row with a usage amount above zero, or a cost above "
    "zero where the usage amount is absent",
    "every service of the export is a line item: the fixed lines, the Google model API line and one line per other "
    "service; the cloud lines sum to the cloud totals",
    "Cloud Run per service: measured from the export's resource column when every Cloud Run row of the window names "
    "a resource; otherwise an estimate from --split by each service's share of the quantity, with its unit price and "
    "quantity; with neither the per-service lines are missing and the result fails",
    "gross is the cost column; credits are the sum of the discount, promotion and credit columns, or net minus gross "
    "when only a net column exists; net is gross plus credits; weekly figures use net",
    "weekly net = window net x 7 / days; mean net per day = window net / days; money in USD at 6 decimal places, "
    "rounded half-even per line; the totals are the sums of the line figures; unit prices at 9 decimal places",
    MODEL_SPEND_RULE,
    "the record holds no raw row, no export path and no project or billing-account column, and passes the "
    "redaction of deploy/cloud/records.py",
)


class WeeklyCostError(ValueError):
    """An input the tool cannot judge; nothing is written and the message names the input, never a raw row."""


def normalize_header(name: str) -> str:
    """Lower case, underscores as spaces, a trailing unit in parentheses dropped and runs of spaces collapsed."""
    text = _TRAILING_UNIT.sub("", name.replace("_", " ").strip())
    return " ".join(text.lower().split())


def _trailing_unit(name: str) -> str:
    match = _TRAILING_UNIT.search(name.strip())
    return match.group(1).strip().lower() if match else ""


@dataclass(frozen=True)
class ColumnMap:
    """Where each canonical field is in the header; the indices of dropped columns are never kept."""

    header: tuple[str, ...]
    fields: Mapping[str, int]
    credits: tuple[int, ...]
    alternates: Mapping[str, tuple[str, ...]]
    unmapped: tuple[str, ...]
    dropped: tuple[str, ...]

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(name for name in REQUIRED if name not in self.fields)

    def describe(self) -> dict[str, Any]:
        return {
            "fields": {name: self.header[index] for name, index in self.fields.items()},
            "credit_columns": [self.header[index] for index in self.credits],
            "alternates": {name: list(names) for name, names in self.alternates.items()},
            "unmapped_columns": list(self.unmapped),
            "dropped_columns": list(self.dropped),
            "required_fields": list(REQUIRED),
            "missing_required_fields": list(self.missing),
        }


def map_columns(header: Sequence[str]) -> ColumnMap:
    """Maps a header line to the canonical fields by ALIASES and CREDIT_ALIASES, after dropping DROPPED columns."""
    names = tuple(header)
    normalized = [normalize_header(name) for name in names]
    dropped = tuple(names[index] for index, name in enumerate(normalized) if DROPPED.search(name))
    candidates = [index for index, name in enumerate(normalized) if not DROPPED.search(name)]
    used: set[int] = set()
    fields: dict[str, int] = {}
    alternates: dict[str, tuple[str, ...]] = {}
    for field_name, aliases in ALIASES.items():
        matches = sorted(
            (aliases.index(normalized[index]), index) for index in candidates if normalized[index] in aliases
        )
        if not matches:
            continue
        fields[field_name] = matches[0][1]
        if len(matches) > 1:
            alternates[field_name] = tuple(names[index] for _, index in matches[1:])
        used.update(index for _, index in matches)
    by_base: dict[str, list[int]] = {}
    for index in candidates:
        name = normalized[index]
        base = name.removeprefix(UNROUNDED)
        if index not in used and base in CREDIT_ALIASES:
            by_base.setdefault(base, []).append(index)
    credits: list[int] = []
    for base, indices in by_base.items():
        chosen = sorted(indices, key=lambda index: (not normalized[index].startswith(UNROUNDED), index))
        credits.append(chosen[0])
        if len(chosen) > 1:
            alternates[f"credits:{base}"] = tuple(names[index] for index in chosen[1:])
        used.update(indices)
    unmapped = tuple(names[index] for index in candidates if index not in used)
    return ColumnMap(names, fields, tuple(sorted(credits)), alternates, unmapped, dropped)


def read_header_line(path: Path) -> list[str]:
    """The column names of the export's first line; nothing after the first line is read."""
    with path.open("rb") as handle:
        first = handle.readline()
    try:
        text = first.decode("utf-8-sig").rstrip("\r\n")
    except UnicodeDecodeError as error:
        raise WeeklyCostError("the first line of the export is not UTF-8 text") from error
    header = next(csv.reader([text]), [])
    if not any(name.strip() for name in header):
        raise WeeklyCostError("the first line of the export holds no column names")
    return header


def parse_amount(text: str) -> Decimal | None:
    """A decimal amount such as 1.25, -0.10, $1,234.50 or (0.10); None for an empty cell; ValueError otherwise."""
    value = text.strip()
    if not value:
        return None
    negative = value.startswith("(") and value.endswith(")")
    if negative:
        value = value[1:-1].strip()
    match = _AMOUNT.fullmatch(value)
    if match is None:
        raise ValueError("does not hold a number")
    amount = Decimal(match["sign"] + match["number"].replace(",", "") + (match["exponent"] or ""))
    return -amount if negative else amount


def parse_day(text: str) -> date:
    """The date as written (a console day is a Pacific day and is never converted); ValueError otherwise."""
    value = text.strip()
    match = _ISO_DAY.fullmatch(value)
    if match is not None:
        if any(part not in (None, "00") for part in match.group(4, 5, 6)):
            raise ValueError("holds a time of day other than midnight, so the rows are not daily")
        try:
            return date(int(match[1]), int(match[2]), int(match[3]))
        except ValueError as error:
            raise ValueError("does not hold a valid date") from error
    for pattern in DAY_FORMATS:
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    raise ValueError("does not hold a date")


@dataclass(frozen=True)
class Row:
    """One usage row of the export, built only from the mapped columns."""

    number: int
    day: date
    service: str
    sku: str
    usage: Decimal | None
    gross: Decimal
    credits: Decimal
    resource: str

    @property
    def net(self) -> Decimal:
        return self.gross + self.credits

    @property
    def service_key(self) -> str:
        return service_key(self.service)


@dataclass(frozen=True)
class Export:
    columns: ColumnMap
    rows: tuple[Row, ...]
    currency: str
    currency_stated: bool
    net_mismatches: int
    sha256: str


def service_key(name: str) -> str:
    return " ".join(name.lower().split())


def _cell(record: Sequence[str], columns: ColumnMap, field_name: str) -> str:
    index = columns.fields.get(field_name)
    return record[index].strip() if index is not None else ""


def _amount(record: Sequence[str], columns: ColumnMap, index: int, number: int) -> Decimal | None:
    try:
        return parse_amount(record[index])
    except ValueError as error:
        raise WeeklyCostError(f"row {number}: the column {columns.header[index]!r} {error}") from error


def _day(record: Sequence[str], columns: ColumnMap, field_name: str, number: int) -> date | None:
    text = _cell(record, columns, field_name)
    if not text:
        return None
    try:
        return parse_day(text)
    except ValueError as error:
        name = columns.header[columns.fields[field_name]]
        raise WeeklyCostError(f"row {number}: the column {name!r} {error}") from error


def _row(record: Sequence[str], columns: ColumnMap, number: int) -> tuple[Row, bool]:
    """The row and whether its net column disagrees with gross plus credits by more than NET_TOLERANCE."""
    day = _day(record, columns, "day", number)
    if day is None:
        raise WeeklyCostError(f"row {number} has no day")
    end = _day(record, columns, "day_end", number)
    if end is not None and not day <= end <= day + timedelta(days=1):
        raise WeeklyCostError(f"row {number} spans more than one day, so the rows are not daily; {NO_DAILY_ROWS}")
    service = _cell(record, columns, "service")
    if not service:
        raise WeeklyCostError(f"row {number} has no service")
    gross = _amount(record, columns, columns.fields["cost"], number)
    if gross is None:
        raise WeeklyCostError(f"row {number} has no cost")
    usage = (
        _amount(record, columns, columns.fields["usage_amount"], number) if "usage_amount" in columns.fields else None
    )
    net = _amount(record, columns, columns.fields["net"], number) if "net" in columns.fields else None
    mismatch = False
    if columns.credits:
        credits = sum((_amount(record, columns, index, number) or ZERO for index in columns.credits), ZERO)
        mismatch = net is not None and abs(net - (gross + credits)) > NET_TOLERANCE
    elif net is not None:
        credits = net - gross
    else:
        credits = ZERO
    row = Row(
        number, day, service, _cell(record, columns, "sku"), usage, gross, credits, _cell(record, columns, "resource")
    )
    return row, mismatch


def parse_export(data: bytes) -> Export:
    """Parses the export; raises WeeklyCostError for anything it cannot judge, naming rows by number only."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise WeeklyCostError("the export is not UTF-8 text") from error
    records = csv.reader(io.StringIO(text, newline=""))
    header = next(records, None)
    if not header or not any(name.strip() for name in header):
        raise WeeklyCostError("the export has no header line")
    columns = map_columns(header)
    if columns.missing:
        detail = f"; {NO_DAILY_ROWS}" if "day" in columns.missing else ""
        raise WeeklyCostError(
            f"the export lacks the required fields {', '.join(columns.missing)}; run the header subcommand and adapt "
            f"ALIASES{detail}"
        )
    rows: list[Row] = []
    currencies: set[str] = set()
    mismatches = 0
    for number, record in enumerate(records, start=2):
        if not any(cell.strip() for cell in record):
            continue
        if len(record) != len(header):
            raise WeeklyCostError(f"row {number} has {len(record)} fields; the header has {len(header)}")
        row, mismatch = _row(record, columns, number)
        rows.append(row)
        mismatches += mismatch
        currency = _cell(record, columns, "currency").upper()
        if currency:
            currencies.add(currency)
    if not rows:
        raise WeeklyCostError("the export holds no usage rows")
    if len(currencies) > 1:
        raise WeeklyCostError(f"the export mixes the currencies {', '.join(sorted(currencies))}")
    unit = _CURRENCY_OF_UNIT.get(_trailing_unit(columns.header[columns.fields["cost"]]), "")
    stated = currencies.pop() if currencies else unit
    currency = stated or CURRENCY
    return Export(columns, tuple(rows), currency, bool(stated), mismatches, hashlib.sha256(data).hexdigest())


@dataclass(frozen=True)
class DeploymentEvent:
    id: str
    kind: str
    recorded_at: datetime
    recorded_at_text: str
    summary: str

    @property
    def summary_first_words(self) -> str:
        words = self.summary.split()
        return " ".join(words[:SUMMARY_WORDS]) + (" ..." if len(words) > SUMMARY_WORDS else "")


def _text_field(data: Mapping[str, object], name: str, event_id: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        raise WeeklyCostError(f"the ledger event {event_id} has no {name}")
    return value


def _instant(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError("has no time zone")
    return moment.astimezone(UTC)


def read_event(root: Path, event_id: str) -> DeploymentEvent:
    """The deployment event of the ledger under root; raises WeeklyCostError when it is missing or incomplete."""
    if not EVENT_ID.fullmatch(event_id):
        raise WeeklyCostError("the event id does not have the form of a ledger event id")
    path = root / "planning" / "events" / f"{event_id}.json"
    if not path.is_file():
        raise WeeklyCostError(f"the ledger has no event {event_id}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise WeeklyCostError(f"the ledger event {event_id} cannot be read ({type(error).__name__})") from error
    if not isinstance(data, dict):
        raise WeeklyCostError(f"the ledger event {event_id} is not a JSON object")
    if data.get("id") != event_id:
        raise WeeklyCostError(f"the event file {event_id}.json names another id")
    kind = _text_field(data, "kind", event_id)
    summary = _text_field(data, "summary", event_id)
    recorded = _text_field(data, "recorded_at_utc", event_id)
    try:
        moment = _instant(recorded)
    except ValueError as error:
        raise WeeklyCostError(f"the ledger event {event_id} has no valid recorded_at_utc") from error
    return DeploymentEvent(event_id, kind, moment, recorded, summary)


def read_billing_window_start(root: Path) -> tuple[str | None, datetime | None, str | None]:
    """billing_window_start of the M3 inventory evidence: (text, instant, problem); nothing else of it is read."""
    path = root / INVENTORY_EVIDENCE
    if not path.is_file():
        return None, None, f"{INVENTORY_EVIDENCE} does not exist, so billing_window_start cannot be stated"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return None, None, f"{INVENTORY_EVIDENCE} cannot be read ({type(error).__name__})"
    value = data.get(INVENTORY_KEY) if isinstance(data, dict) else None
    if not isinstance(value, str):
        return None, None, f"{INVENTORY_EVIDENCE} has no {INVENTORY_KEY}"
    try:
        return value, _instant(value), None
    except ValueError:
        return value, None, f"{INVENTORY_KEY} of {INVENTORY_EVIDENCE} is not a time with a zone"


def pacific_time(moment: datetime) -> datetime | None:
    """The instant in US Pacific standard time, or None outside the period PST_FROM to PST_UNTIL."""
    if not PST_FROM <= moment < PST_UNTIL:
        return None
    return moment.astimezone(PACIFIC_STANDARD)


@dataclass(frozen=True)
class Window:
    """The billing days of the window, start to end inclusive; empty when end is before start."""

    start: date
    end: date
    end_rule: str
    days_cap: int | None

    @property
    def days(self) -> int:
        return max((self.end - self.start).days + 1, 0)

    def holds(self, day: date) -> bool:
        return self.start <= day <= self.end

    def each_day(self) -> list[date]:
        return [self.start + timedelta(days=offset) for offset in range(self.days)]


def choose_window(
    start: date, export_days: Iterable[date], end: date | None = None, days_cap: int | None = None
) -> tuple[Window, list[str]]:
    """The window from the start date and the days the export holds, and its problems."""
    present = sorted(set(export_days))
    if not present:
        raise WeeklyCostError("the export holds no usage rows")
    if days_cap is not None and days_cap < 1:
        raise WeeklyCostError("--days must be at least 1")
    last = present[-1]
    problems: list[str] = []
    if end is None:
        stop = last - timedelta(days=1)
        rule = f"the day before the last day of the export ({last.isoformat()}), taken as the export date's partial day"
    else:
        stop = end
        rule = "--end, inclusive"
        if end > last:
            problems.append(
                f"--end {end.isoformat()} is after the last day of the export ({last.isoformat()}); "
                "the window ends on that last day"
            )
            stop = last
    if days_cap is not None and start + timedelta(days=days_cap - 1) < stop:
        stop = start + timedelta(days=days_cap - 1)
        rule += f"; capped at {days_cap} days by --days"
    window = Window(start, stop, rule, days_cap)
    if window.days < MIN_DAYS:
        problems.append(f"the window has {window.days} complete days; at least {MIN_DAYS} are needed")
    return window, problems


def quantize(value: Decimal, places: Decimal = MONEY_PLACES) -> Decimal:
    """Rounded half-even to the given places, never a negative zero."""
    rounded = value.quantize(places, rounding=ROUND_HALF_EVEN)
    return rounded if rounded else abs(rounded)


def money(value: Decimal) -> str:
    return format(quantize(value), "f")


def plain(value: Decimal) -> str:
    return format(value, "f")


@dataclass
class _Sum:
    rows: int = 0
    gross: Decimal = ZERO
    credits: Decimal = ZERO

    def add(self, row: Row) -> None:
        self.rows += 1
        self.gross += row.gross
        self.credits += row.credits

    def figures(self) -> dict[str, Any]:
        gross, credits = quantize(self.gross), quantize(self.credits)
        return {"rows": self.rows, "gross": money(gross), "credits": money(credits), "net": money(gross + credits)}


def cloud_sql_days(rows: Sequence[Row], window: Window) -> tuple[list[dict[str, Any]], list[str]]:
    """Per window day, whether Cloud SQL shows use (usage above zero, or cost above zero without a usage amount)."""
    days: list[dict[str, Any]] = []
    missing: list[str] = []
    for day in window.each_day():
        of_day = [row for row in rows if row.day == day and row.service_key == CLOUD_SQL]
        showing = [row for row in of_day if (row.usage > 0 if row.usage is not None else row.gross > 0)]
        net = quantize(sum((row.gross for row in of_day), ZERO)) + quantize(sum((row.credits for row in of_day), ZERO))
        days.append(
            {
                "day": day.isoformat(),
                "rows": len(of_day),
                "rows_showing_use": len(showing),
                "net": money(net),
                "running": bool(showing),
            }
        )
        if not showing:
            missing.append(day.isoformat())
    problems = [f"Cloud SQL shows no use on {len(missing)} window days: {', '.join(missing)}"] if missing else []
    return days, problems


@dataclass(frozen=True)
class Split:
    """The --split file: the quantity of each Cloud Run service, with its basis and unit."""

    basis: str
    unit: str
    quantities: Mapping[str, Decimal]
    sha256: str


@dataclass(frozen=True)
class ModelSpend:
    """The --model-spend file: the list-price model spend billed outside the cloud account for the window's days."""

    usd: Decimal
    basis: str
    source: str
    sha256: str


def _refuse_constant(name: str) -> Decimal:
    raise ValueError(f"the constant {name} is not a number")


def _json_object(data: bytes, what: str, keys: set[str]) -> dict[str, Any]:
    try:
        loaded = json.loads(
            data.decode("utf-8"), parse_float=Decimal, parse_int=Decimal, parse_constant=_refuse_constant
        )
    except (UnicodeDecodeError, ValueError) as error:
        raise WeeklyCostError(f"the {what} file is not valid JSON ({type(error).__name__})") from error
    if not isinstance(loaded, dict) or set(loaded) != keys:
        raise WeeklyCostError(f"the {what} file must be a JSON object with exactly the keys {', '.join(sorted(keys))}")
    return loaded


def _nonnegative(value: object, what: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise WeeklyCostError(f"{what} must be a number of zero or more")
    return value


def _nonempty(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WeeklyCostError(f"{what} must be non-empty text")
    return value.strip()


def load_split(data: bytes) -> Split:
    """Validates a --split file (schema a4-cloud-run-split/1) naming exactly the three Cloud Run services."""
    loaded = _json_object(data, "split", {"schema", "basis", "unit", "services"})
    if loaded["schema"] != SPLIT_SCHEMA:
        raise WeeklyCostError(f"the split file's schema must be {SPLIT_SCHEMA}")
    basis = _nonempty(loaded["basis"], "the split file's basis")
    unit = _nonempty(loaded["unit"], "the split file's unit")
    services = loaded["services"]
    if not isinstance(services, list):
        raise WeeklyCostError("the split file's services must be a list")
    quantities: dict[str, Decimal] = {}
    for entry in services:
        if not isinstance(entry, dict) or set(entry) != {"service", "quantity"}:
            raise WeeklyCostError("each entry of the split file's services has exactly the keys service and quantity")
        name = entry["service"]
        if name not in CLOUD_RUN_SERVICES or name in quantities:
            raise WeeklyCostError(f"the split file must name each of {', '.join(CLOUD_RUN_SERVICES)} exactly once")
        quantities[name] = _nonnegative(entry["quantity"], f"the quantity of {name}")
    if set(quantities) != set(CLOUD_RUN_SERVICES):
        raise WeeklyCostError(f"the split file must name each of {', '.join(CLOUD_RUN_SERVICES)} exactly once")
    if sum(quantities.values(), ZERO) <= 0:
        raise WeeklyCostError("the split file's quantities sum to zero, so they cannot share the Cloud Run cost")
    return Split(basis, unit, quantities, hashlib.sha256(data).hexdigest())


def load_model_spend(data: bytes) -> ModelSpend:
    """Validates a --model-spend file: {"usd": number, "basis": text, "source": text}."""
    loaded = _json_object(data, "model spend", {"usd", "basis", "source"})
    usd = _nonnegative(loaded["usd"], "the model spend's usd")
    basis = _nonempty(loaded["basis"], "the model spend's basis")
    source = _nonempty(loaded["source"], "the model spend's source")
    return ModelSpend(usd, basis, source, hashlib.sha256(data).hexdigest())


@dataclass(frozen=True)
class LineItem:
    """One cloud line: its window gross and credits (rounded to MONEY_PLACES); net is their sum."""

    item: str
    label: str
    rows: int | None
    gross: Decimal
    credits: Decimal
    basis: str
    services: tuple[str, ...] = ()
    estimate: Mapping[str, str] | None = None
    note: str | None = None

    @property
    def net(self) -> Decimal:
        return self.gross + self.credits

    def weekly(self, days: int) -> Decimal:
        return quantize(self.net * DAYS_PER_WEEK / days)

    def to_json(self, days: int) -> dict[str, Any]:
        return {
            "item": self.item,
            "label": self.label,
            "billed_in": "the cloud account",
            "services": list(self.services),
            "rows": self.rows,
            "basis": self.basis,
            "window_gross": money(self.gross),
            "window_credits": money(self.credits),
            "window_net": money(self.net),
            "mean_net_per_day": money(self.net / days) if days else None,
            "weekly_net": money(self.weekly(days)) if days else None,
            "estimate": dict(self.estimate) if self.estimate is not None else None,
            "note": self.note,
        }


MEASURED = "measured from the export"


def _line(item: str, label: str, total: _Sum, basis: str = MEASURED, **extra: Any) -> LineItem:
    return LineItem(item, label, total.rows, quantize(total.gross), quantize(total.credits), basis, **extra)


def _resource_tokens(resource: str) -> set[str]:
    return {token for token in _RESOURCE_TOKEN.split(resource) if token}


def cloud_run_lines(
    rows: Sequence[Row], split: Split | None, resource_column: bool
) -> tuple[list[LineItem], list[str], list[str]]:
    """The Cloud Run lines (measured split, estimated split or one unsplit line), their problems and notes."""
    total = _Sum()
    for row in rows:
        total.add(row)
    if resource_column and rows and all(row.resource for row in rows):
        groups = {service: _Sum() for service in CLOUD_RUN_SERVICES}
        other = _Sum()
        ambiguous = 0
        for row in rows:
            named = [service for service in CLOUD_RUN_SERVICES if service in _resource_tokens(row.resource)]
            if len(named) == 1:
                groups[named[0]].add(row)
            else:
                other.add(row)
                ambiguous += len(named) > 1
        basis = "measured from the export's resource column"
        lines = [
            _line(
                f"cloud_run:{service}", f"Cloud Run service {service}", groups[service], basis, services=("Cloud Run",)
            )
            for service in CLOUD_RUN_SERVICES
        ]
        if other.rows:
            label = "Cloud Run resources other than the three services (jobs or unattributed rows)"
            lines.append(_line("cloud_run_other_resources", label, other, basis, services=("Cloud Run",)))
        problems = [f"{ambiguous} Cloud Run rows name more than one service; they are counted as other resources"]
        notes = ["the export splits Cloud Run by service, so --split was not used"] if split is not None else []
        return lines, problems if ambiguous else [], notes
    if split is None:
        line = _line(
            "cloud_run_unsplit",
            "Cloud Run, the three services together (not split by service)",
            total,
            services=("Cloud Run",),
            note="the per-service lines are missing: the export does not split Cloud Run and no --split was given",
        )
        problem = (
            "the three Cloud Run per-service lines are missing: the export has no resource column naming the "
            "services and no --split file was given"
        )
        return [line], [problem], []
    return allocate(total, split), [], []


def allocate(total: _Sum, split: Split) -> list[LineItem]:
    """Shares the Cloud Run gross and credits by each service's share of the quantity; an estimate per service.

    The service with the largest quantity takes the rounding remainder, so the three lines sum to the Cloud Run
    total exactly. The unit price is the Cloud Run net cost of the window divided by the total quantity."""
    gross_total, credits_total = quantize(total.gross), quantize(total.credits)
    quantity_total = sum(split.quantities.values(), ZERO)
    unit_price = quantize((gross_total + credits_total) / quantity_total, PRICE_PLACES)
    remainder_service = max(CLOUD_RUN_SERVICES, key=lambda service: (split.quantities[service], service))
    shares = {service: split.quantities[service] / quantity_total for service in CLOUD_RUN_SERVICES}
    gross = {service: quantize(gross_total * shares[service]) for service in CLOUD_RUN_SERVICES}
    credits = {service: quantize(credits_total * shares[service]) for service in CLOUD_RUN_SERVICES}
    others = [service for service in CLOUD_RUN_SERVICES if service != remainder_service]
    gross[remainder_service] = gross_total - sum((gross[service] for service in others), ZERO)
    credits[remainder_service] = credits_total - sum((credits[service] for service in others), ZERO)
    lines = []
    for service in CLOUD_RUN_SERVICES:
        estimate = {
            "basis": split.basis,
            "unit": split.unit,
            "quantity": plain(split.quantities[service]),
            "total_quantity": plain(quantity_total),
            "share": format(quantize(shares[service]), "f"),
            "unit_price_net": format(unit_price, "f"),
            "unit_price_rule": "the Cloud Run net cost of the window divided by the total quantity",
            "allocation": "by share of the quantity; the largest quantity takes the rounding remainder",
        }
        lines.append(
            LineItem(
                f"cloud_run:{service}",
                f"Cloud Run service {service} (estimate)",
                None,
                gross[service],
                credits[service],
                "estimate from --split",
                services=("Cloud Run",),
                estimate=estimate,
                note=f"{total.rows} Cloud Run rows of the window are shared among the three services",
            )
        )
    return lines


def line_items(
    rows: Sequence[Row], split: Split | None, resource_column: bool
) -> tuple[list[LineItem], list[str], list[str]]:
    """Every cloud line of the window's rows, in a fixed order, with the problems and notes of the Cloud Run split."""
    cloud_run = [row for row in rows if row.service_key == CLOUD_RUN]
    lines, problems, notes = cloud_run_lines(cloud_run, split, resource_column)
    fixed_of = {name: item for item, _, names in FIXED_ITEMS for name in names}
    sums = {item: _Sum() for item, _, _ in FIXED_ITEMS}
    found: dict[str, set[str]] = {item: set() for item, _, _ in FIXED_ITEMS}
    others: dict[str, _Sum] = {}
    other_names: dict[str, str] = {}
    for row in rows:
        key = row.service_key
        if key == CLOUD_RUN:
            continue
        item = fixed_of.get(key)
        if item is not None:
            sums[item].add(row)
            found[item].add(row.service.strip())
            continue
        others.setdefault(key, _Sum()).add(row)
        other_names.setdefault(key, row.service.strip())
    for item, label, _ in FIXED_ITEMS:
        note = None if sums[item].rows else "no rows of this service in the window"
        lines.append(_line(item, label, sums[item], services=tuple(sorted(found[item])), note=note))
    for key in sorted(others):
        name = other_names[key]
        lines.append(_line(f"other:{key}", f"{name} (other service of the export)", others[key], services=(name,)))
    return lines, problems, notes


def model_spend_line(spend: ModelSpend | None, days: int) -> dict[str, Any]:
    """The line of the model spend billed outside the cloud account, at list price."""
    line: dict[str, Any] = {
        "item": "model_spend_outside_cloud",
        "label": "Claude model API spend billed outside the cloud account (list price)",
        "billed_in": "outside the cloud account",
        "price_basis": "list price",
        "supplied": spend is not None,
    }
    if spend is None:
        line["note"] = "not supplied: pass --model-spend FILE; passed stays false until it is supplied"
        return line
    usd = quantize(spend.usd)
    line.update(
        {
            "basis": spend.basis,
            "source": spend.source,
            "window_usd": money(usd),
            "mean_usd_per_day": money(usd / days) if days else None,
            "weekly_usd": money(usd * DAYS_PER_WEEK / days) if days else None,
            "note": "usd is the list-price spend of the window's days, from the model-call meters",
        }
    )
    return line


def _excluded(rows: Sequence[Row], window: Window) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    per_day: dict[date, _Sum] = {}
    for row in rows:
        if not window.holds(row.day):
            per_day.setdefault(row.day, _Sum()).add(row)
    days: list[dict[str, Any]] = []
    totals = {"before_the_window": _Sum(), "after_the_window": _Sum()}
    counts = {"before_the_window": 0, "after_the_window": 0}
    for day in sorted(per_day):
        position = "before_the_window" if day < window.start else "after_the_window"
        days.append({"day": day.isoformat(), "position": position, **per_day[day].figures()})
        counts[position] += 1
        totals[position].rows += per_day[day].rows
        totals[position].gross += per_day[day].gross
        totals[position].credits += per_day[day].credits
    summary = {position: {"days": counts[position], **totals[position].figures()} for position in totals}
    return days, summary


class _Protected:
    """Placeholders for validated digests and ledger event ids, put back after the redaction."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def __call__(self, name: str, value: str) -> str:
        if not (SHA256_HEX.fullmatch(value) or EVENT_ID.fullmatch(value)):
            raise ValueError("only a SHA-256 digest or a ledger event id is protected")
        token = f"<protected:{name}>"
        self.values[token] = value
        return token


def compute_record(
    root: Path,
    export_data: bytes,
    *,
    split_data: bytes | None = None,
    model_spend_data: bytes | None = None,
    event_id: str = DEFAULT_EVENT_ID,
    days_cap: int | None = None,
    end: date | None = None,
    now: str | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """The weekly cost record and its protected values; raises WeeklyCostError for an input it cannot judge.

    The window is fixed from the ledger before the export is parsed."""
    event = read_event(root, event_id)
    start = event.recorded_at.date()
    window_start_text, window_start, inventory_problem = read_billing_window_start(root)
    split = load_split(split_data) if split_data is not None else None
    spend = load_model_spend(model_spend_data) if model_spend_data is not None else None
    export = parse_export(export_data)
    problems: list[str] = [inventory_problem] if inventory_problem else []
    event_pacific = pacific_time(event.recorded_at)
    if event_pacific is None:
        problems.append("the deployment event lies outside the Pacific standard time period this tool knows")
    elif event_pacific.date() >= start:
        problems.append("the start day holds the deployment itself in Pacific time, so it is not a complete day")
    creation_pacific = pacific_time(window_start) if window_start is not None else None
    if window_start is not None and window_start > event.recorded_at:
        problems.append("billing_window_start is later than the deployment event")
    window, window_problems = choose_window(start, (row.day for row in export.rows), end, days_cap)
    problems.extend(window_problems)
    inside = [row for row in export.rows if window.holds(row.day)]
    excluded_days, excluded_totals = _excluded(export.rows, window)
    sql_days, sql_problems = cloud_sql_days(inside, window)
    problems.extend(sql_problems)
    lines, split_problems, notes = line_items(inside, split, "resource" in export.columns.fields)
    problems.extend(split_problems)
    if export.net_mismatches:
        problems.append(
            f"{export.net_mismatches} rows have a net column that differs from cost plus credits by more than "
            f"{NET_TOLERANCE}"
        )
    if export.currency != CURRENCY:
        problems.append(f"the export's currency is {export.currency}, not {CURRENCY}")
    days = window.days
    cloud_gross = sum((line.gross for line in lines), ZERO)
    cloud_credits = sum((line.credits for line in lines), ZERO)
    exact_gross = quantize(sum((row.gross for row in inside), ZERO))
    exact_credits = quantize(sum((row.credits for row in inside), ZERO))
    cloud_weekly = sum((line.weekly(days) for line in lines), ZERO) if days else None
    spend_line = model_spend_line(spend, days)
    spend_weekly = quantize(quantize(spend.usd) * DAYS_PER_WEEK / days) if spend is not None and days else None
    pending = [] if spend is not None or not MODEL_SPEND_REQUIRED else ["model spend outside the cloud account"]
    protect = _Protected()
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "check": CHECK_ID,
        "recorded_at_utc": now or utc_now(),
        "currency": export.currency if export.currency_stated else f"{CURRENCY} (the export states no currency)",
        "window": {
            "start": window.start.isoformat(),
            "end": window.end.isoformat(),
            "days": days,
            "timezone": BILLING_TIME_ZONE,
            "timezone_note": "billing console days are US Pacific time days; the day column is taken as written",
            "end_rule": window.end_rule,
            "days_cap": window.days_cap,
            "deployment_event": {
                "id": protect("deployment-event-id", event.id),
                "kind": event.kind,
                "recorded_at_utc": event.recorded_at_text,
                "pacific_time": event_pacific.isoformat() if event_pacific else None,
                "summary_first_words": event.summary_first_words,
            },
            "billing_window_start": window_start_text,
            "billing_window_start_pacific_time": creation_pacific.isoformat() if creation_pacific else None,
            "billing_window_start_source": f"{INVENTORY_EVIDENCE} ({INVENTORY_KEY})",
            "excluded_days": excluded_days,
            "excluded_totals": excluded_totals,
        },
        "export": {
            "sha256": protect("export-sha256", export.sha256),
            "rows": len(export.rows),
            "rows_in_window": len(inside),
            "first_day": min(row.day for row in export.rows).isoformat(),
            "last_day": max(row.day for row in export.rows).isoformat(),
            "columns": export.columns.describe(),
            "net_column_mismatches": export.net_mismatches,
        },
        "inputs": {
            "split": None
            if split is None
            else {
                "sha256": protect("split-sha256", split.sha256),
                "schema": SPLIT_SCHEMA,
                "basis": split.basis,
                "unit": split.unit,
                "used": any(line.estimate is not None for line in lines),
            },
            "model_spend": None
            if spend is None
            else {"sha256": protect("model-spend-sha256", spend.sha256), "basis": spend.basis, "source": spend.source},
        },
        "cloud_sql_days": sql_days,
        "line_items": [line.to_json(days) for line in lines] + [spend_line],
        "totals": {
            "cloud": {
                "window_gross": money(cloud_gross),
                "window_credits": money(cloud_credits),
                "window_net": money(cloud_gross + cloud_credits),
                "mean_net_per_day": money((cloud_gross + cloud_credits) / days) if days else None,
                "weekly_net": money(cloud_weekly) if cloud_weekly is not None else None,
                "weekly_basis": "net cost; the weekly total is the sum of the weekly line figures",
            },
            "export_window": {
                "gross": money(exact_gross),
                "credits": money(exact_credits),
                "net": money(exact_gross + exact_credits),
                "rounding_difference_net": money(cloud_gross + cloud_credits - exact_gross - exact_credits),
            },
            "model_spend_outside_cloud_weekly_usd": money(spend_weekly) if spend_weekly is not None else None,
            "weekly_net_with_model_spend": money(cloud_weekly + spend_weekly)
            if cloud_weekly is not None and spend_weekly is not None
            else None,
        },
        "rules": list(RULES),
        "notes": notes,
        "problems": problems,
        "pending": pending,
        "cloud_lines_passed": not problems,
        "passed": not problems and not pending,
    }
    return record, protect.values


def render_record(record: Mapping[str, Any], protected: Mapping[str, str]) -> str:
    """The record through the redaction of deploy/cloud/records.py, then the protected values put back.

    Raises CredentialShapeError, from render or from the final text, when a credential shape remains."""
    for value in protected.values():
        if not (SHA256_HEX.fullmatch(value) or EVENT_ID.fullmatch(value)):
            raise ValueError("only a SHA-256 digest or a ledger event id is protected")
    text = render(record, Redactor({}, scrub_long_numbers=True))
    for token, value in protected.items():
        quoted = json.dumps(token)
        if text.count(quoted) != 1:
            raise ValueError(f"the placeholder {token} must appear exactly once")
        text = text.replace(quoted, json.dumps(value))
    if holds_credential_shape(text):
        raise CredentialShapeError("the record holds a value shaped like a credential; nothing was written")
    return text


def write_new(path: Path, text: str) -> None:
    """Writes a new file; FileExistsError when the path exists."""
    with path.open("x", encoding="ascii", newline="\n") as handle:
        handle.write(text)


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _iso_day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a date YYYY-MM-DD") from error


def _header_command(path: Path) -> int:
    try:
        columns = map_columns(read_header_line(path))
    except OSError as error:
        print(f"the export cannot be read: {error.strerror}", file=sys.stderr)
        return 2
    except WeeklyCostError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(render(columns.describe(), Redactor({}, scrub_long_numbers=True)), end="")
    return 1 if columns.missing else 0


def _compute_command(args: argparse.Namespace) -> int:
    out: Path = args.out
    if out.exists():
        print(f"{out} exists; a weekly cost record is never overwritten", file=sys.stderr)
        return 2
    try:
        record, protected = compute_record(
            args.root,
            args.export.read_bytes(),
            split_data=args.split.read_bytes() if args.split else None,
            model_spend_data=args.model_spend.read_bytes() if args.model_spend else None,
            event_id=args.event,
            days_cap=args.days,
            end=args.end,
        )
        text = render_record(record, protected)
    except OSError as error:
        print(f"an input cannot be read: {error.strerror}", file=sys.stderr)
        return 2
    except (WeeklyCostError, CredentialShapeError) as error:
        print(f"nothing written: {error}", file=sys.stderr)
        return 2
    try:
        write_new(out, text)
    except OSError as error:
        print(f"{out} cannot be written: {error.strerror or 'it exists'}", file=sys.stderr)
        return 2
    window = record["window"]
    print(f"wrote {out}")
    print(f"window {window['start']} to {window['end']}: {window['days']} days ({BILLING_TIME_ZONE} billing days)")
    print(f"weekly net, cloud lines: {record['totals']['cloud']['weekly_net']} {CURRENCY}")
    for problem in record["problems"]:
        print(f"PROBLEM {problem}")
    for item in record["pending"]:
        print(f"PENDING {item}")
    print(f"passed: {str(record['passed']).lower()}")
    return 0 if record["passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    header = commands.add_parser("header", help="print the column mapping of the export's first line")
    header.add_argument("export", type=Path, help="the billing export (CSV)")
    compute = commands.add_parser("compute", help="write the weekly cost record")
    compute.add_argument("export", type=Path, help="the billing export (CSV)")
    compute.add_argument("--out", type=Path, required=True, help="the new evidence record to write")
    compute.add_argument("--split", type=Path, help=f"the Cloud Run split ({SPLIT_SCHEMA})")
    compute.add_argument("--model-spend", type=Path, help="the model spend billed outside the cloud account")
    compute.add_argument("--event", default=DEFAULT_EVENT_ID, help="the ledger id of the M3 deployment event")
    compute.add_argument("--days", type=_positive_int, help="cap the window at N days")
    compute.add_argument("--end", type=_iso_day, help="the last complete billing day of the window, inclusive")
    compute.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT, help="the assignment directory")
    args = parser.parse_args(argv)
    if args.command == "header":
        return _header_command(args.export)
    return _compute_command(args)


if __name__ == "__main__":
    raise SystemExit(main())
