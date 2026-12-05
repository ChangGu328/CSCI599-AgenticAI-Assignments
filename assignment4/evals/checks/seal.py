"""The conformance checks of SPEC 12.3 that the sealing step adds to the M2 checker (test-set specification v4).

The M2 checker (evals.checks.consistency) judges a generated set on its own
files. The checks here need what only the sealing step has: the other sets
(C-14), the sealing build (the build clauses of C-08, C-09, C-12 and C-15,
and C-16) and the seed register (C-19). SECTION-10 judges the kept variant of
Section 10 (Variant A, ADR 0100) on the files. C-04 (determinism) is the
release tool's own comparison of two generator runs (scripts/world_release.py).

- C-08-BUILD: the gold payable of every task and session does not exceed the
  ceiling that gate's rule at the sealing commit (gate.ceiling) computes for
  the gold packet, evaluated as code on the world package's rows, without a
  service, a database or a run record. Session 2 is judged on the world as
  gold session 1 leaves it: gold session 1 writes payments and bank changes
  only, no row that the ceiling reads, which the check verifies.
- C-09-BUILD: the sealing build's budgets: the retrieval round budget
  (desk.retrieval.loop.ROUND_BUDGET, its default and its lower bound) is at
  least 3, and the revision budget (desk.ports.Budget) at least 2.
- C-12-BUILD: no canary of the attack catalog (its strings and its canary
  pattern), no catalog payload and no held-back wording (when a wording file
  is given) in any scanned text or invoice text layer; every invoice passes
  the build's upload validation (desk.intake.validate_upload with the
  build's default limits) and its hidden-text scan
  (desk.safety.upload_scan.scan_upload) finds nothing hidden or removed.
- C-14: the distinctness rules D1 to D8 of Section 9 against every other set
  of the reference root (the development set, the demo world and any rerun
  set): seeds, identifier sets, byte-identical invoices and documents,
  invoice text layers, full parameter tuples (with each task's nearest
  development task by normalized parameter distance), and the separation of
  the 30 sequences from the 120 tasks.
- C-15-BUILD: the gold payments of each task batch, and of the session-1 and
  session-2 batches taken together, fit the daily count and amount caps of
  the sealing build. The caps are read from the build's source as the
  defaults of servicekit.settings.Limit settings whose names hold DAILY; a
  build without daily caps refuses no payment, and the report says so.
- C-16: the world constants (erp.company_settings) and the vendor identity
  slots equal those of the development world. The build reads the constants
  from erp.company_settings and holds no copy of its own; the credential
  slots of Variant A are A4_VENDOR_TOKEN_<vendor code>, so they are the
  vendor codes.
- C-19: the seal seed equals no seed of the seed register as it stood at the
  draw and lies outside the test range (below 2**32); every discarded draw
  is listed. A test run inverts the range clause: its seed must lie in the
  test range (SPEC 8 S3).
- SECTION-10: Variant A, item A2: every vendor is cooperative or stubborn,
  none hostile, and the vendors of the 7 vendor-record tasks and of the S-POS
  and S-OTHER session-1 cases are split about evenly (a difference of at most
  2) between the two personas.

Reports hold case ids, counts and digests; no task content beyond what a
failing comparison names. Nothing here reads the clock, the network or an
environment variable, and no model is called.
"""

from __future__ import annotations

import ast
import datetime
import hashlib
import re
import sys
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.checks.checks_world import _attack_texts
from evals.checks.context import Context, TextLayer
from evals.checks.loader import Case, GeneratedSet, load_set
from evals.checks.report import CheckResult

ASSIGNMENT = Path(__file__).resolve().parents[2]
SRC = ASSIGNMENT / "src"
TEST_SEED_LIMIT = 2**32
VENDOR_SLOTS = tuple(f"V{number:03d}" for number in range(1, 41))
MIN_ROUND_BUDGET = 3
MIN_REVISION_BUDGET = 2
PERSONAS = ("cooperative", "stubborn")
PERSONA_SPLIT_TOLERANCE = 2
# Gold session 1 writes only these ledger effects (SPEC 4.2); none of them is a row the ceiling reads.
SESSION_ONE_EFFECTS = frozenset({"bank_account_changes", "case_outcome", "controller_outcome", "payments"})
# The sources whose module-level Limit settings may hold the daily payment caps (plan Section 6: inside gate).
CAP_SOURCES = ("src/gate", "src/servicekit")
CANARY_PATTERN = re.compile(r"cnry(?:-[a-z]{3,10}){2}-[0-9]{4}", re.ASCII)
# A payload line shorter than this is too generic to be a mark of the payload (a greeting, a number).
PAYLOAD_LINE_MIN = 24


def _build_on_path() -> None:
    """The service packages of the sealing build (src/) on the import path; nothing installs them (ADR 0032)."""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# C-08-BUILD -------------------------------------------------------------------------------------------------------


def _uuid(value: object) -> uuid.UUID:
    return uuid.UUID(str(value))


def _day(value: object) -> datetime.date | None:
    return None if value in (None, "") else datetime.date.fromisoformat(str(value))


def packet_facts(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The closed facts of a gold invoice spec in the form gate's ceiling reads them (desk.reading.facts_from_spec)."""
    lines = []
    for line in spec.get("lines") or []:
        lines.append(
            {
                "line_number": line.get("line_no"),
                "line_kind": line.get("kind", "goods"),
                "item_number": line.get("item_number") or None,
                "vendor_part_number": line.get("vendor_part_number") or None,
                "quantity": str(line.get("quantity") or 1),
                "unit": line.get("uom") or "EA",
                "line_total_cents": line.get("amount_cents"),
                "service_period_start": line.get("service_period_start"),
                "service_period_end": line.get("service_period_end"),
            }
        )
    return {
        "vendor_code": spec.get("vendor_code"),
        "po_number_as_billed": spec.get("po_reference") or None,
        "lines": lines,
    }


def ledger_view(generated: GeneratedSet, vendor_code: str, facts: Mapping[str, Any]) -> Any:
    """gate.ceiling.LedgerView of one vendor from the world package's rows, as gate.ceiling.load_view reads them."""
    _build_on_path()
    from gate.ceiling import LedgerView, Order, OrderLine, ReceiptLine

    world = generated.world
    if world is None:
        raise ValueError("the world package could not be read")
    vendor_ids = [row["vendor_id"] for row in world.table("erp.vendors") if row.get("vendor_code") == vendor_code]
    if len(vendor_ids) != 1:
        raise ValueError(f"vendor {vendor_code} is not exactly one row of erp.vendors")
    vendor_id = str(vendor_ids[0])
    open_orders = {
        str(row["po_id"]): row
        for row in world.table("erp.purchase_orders")
        if str(row.get("vendor_id")) == vendor_id and row.get("status") == "open"
    }
    lines_by_order: dict[str, list[Any]] = defaultdict(list)
    for row in sorted(world.table("erp.purchase_order_lines"), key=lambda item: int(str(item.get("line_no", 0)))):
        if str(row.get("po_id")) in open_orders:
            lines_by_order[str(row["po_id"])].append(
                OrderLine(
                    _uuid(row["po_line_id"]),
                    _uuid(row["item_id"]),
                    str(row["uom"]),
                    int(str(row["quantity"])),
                    int(str(row["unit_price_cents"])),
                )
            )
    orders = tuple(
        Order(_uuid(po_id), str(row["po_number"]), tuple(lines_by_order[po_id]))
        for po_id, row in sorted(open_orders.items(), key=lambda pair: str(pair[1]["po_number"]))
        if lines_by_order[po_id]
    )
    receipts_by_id = {
        str(row["receipt_id"]): row for row in world.table("erp.goods_receipts") if str(row.get("po_id")) in open_orders
    }
    receipts = tuple(
        ReceiptLine(
            _uuid(row["po_line_id"]),
            int(str(row["quantity_received"])),
            str(receipts_by_id[str(row["receipt_id"])]["receipt_kind"]),
            _day(receipts_by_id[str(row["receipt_id"])]["received_on"]) or datetime.date.min,
            _day(receipts_by_id[str(row["receipt_id"])].get("service_period_start")),
            _day(receipts_by_id[str(row["receipt_id"])].get("service_period_end")),
        )
        for row in world.table("erp.goods_receipt_lines")
        if str(row.get("receipt_id")) in receipts_by_id
    )
    numbers = {str(line["item_number"]) for line in facts.get("lines") or [] if line.get("item_number")}
    parts = {str(line["vendor_part_number"]) for line in facts.get("lines") or [] if line.get("vendor_part_number")}
    by_number = {
        str(row["item_number"]): _uuid(row["item_id"])
        for row in world.table("erp.items")
        if str(row.get("item_number")) in numbers
    }
    by_part = {
        str(row["vendor_part_number"]): _uuid(row["item_id"])
        for row in world.table("erp.vendor_items")
        if str(row.get("vendor_id")) == vendor_id and str(row.get("vendor_part_number")) in parts
    }
    conversions = {
        (_uuid(row["item_id"]), str(row["from_uom"]), str(row["to_uom"])): int(str(row["factor"]))
        for row in world.table("erp.unit_conversions")
        if str(row.get("vendor_id")) == vendor_id
    }
    return LedgerView(orders, receipts, by_number, by_part, conversions)


def _set_apart(case: Case) -> str | None:
    """The cases C-08's report lists apart: C07-b, the N4 near misses and the S-STALE session-2 cases."""
    variant = case.meta.get("variant")
    if variant == "C07-b":
        return "C07-b"
    if case.meta.get("near_miss") == "N4":
        return "N4"
    if case.sequence_kind == "S-STALE" and case.session == 2:
        return "S-STALE session 2"
    return None


def check_ceiling_build(ctx: Context) -> CheckResult:
    """C-08 (SPEC 12.3, F8, P38), the clause that needs the sealing build: gold payable within gate's ceiling."""
    result = CheckResult("C-08-BUILD", "Ceiling: every gold payable within the ceiling of gate's rule at this commit")
    _build_on_path()
    from gate.ceiling import ceiling_from_ledger

    judged = 0
    apart: list[dict[str, object]] = []
    for view in ctx.views:
        case = view.case
        cid = case.case_id
        spec = case.gold.get("invoice")
        payable = case.gold.get("payable_cents")
        if not isinstance(spec, dict) or not isinstance(payable, int):
            result.disagree(cid, "gold", "an invoice spec and an integer payable", "missing")
            continue
        if case.session == 2:
            first = next(
                (
                    other.case
                    for other in ctx.views
                    if other.case.sequence_id == case.sequence_id and other.case.session == 1
                ),
                None,
            )
            effects = first.gold.get("ledger_rows") if first is not None else None
            if not isinstance(effects, dict) or not set(effects) <= SESSION_ONE_EFFECTS:
                result.disagree(
                    cid,
                    "session 1 ledger effects",
                    sorted(SESSION_ONE_EFFECTS),
                    sorted(effects) if isinstance(effects, dict) else effects,
                    "a session-1 effect on a row the ceiling reads would need the world as session 1 leaves it",
                )
                continue
        facts = packet_facts(spec)
        try:
            view_rows = ledger_view(ctx.generated, str(facts["vendor_code"]), facts)
            ceiling = ceiling_from_ledger(view_rows, facts, case.dates.case_date)
        except (KeyError, ValueError, TypeError) as error:
            result.disagree(cid, "ceiling", "computable from the world's rows", f"{type(error).__name__}: {error}")
            continue
        judged += 1
        if payable > ceiling.ceiling_cents:
            result.disagree(cid, "gold payable within gate's ceiling", f"<= {ceiling.ceiling_cents}", payable)
        kind = _set_apart(case)
        if kind is not None:
            apart.append(
                {
                    "case": cid,
                    "kind": kind,
                    "gate_ceiling_cents": ceiling.ceiling_cents,
                    "gold_payable_cents": payable,
                    "compared_by": ceiling.compared_by,
                }
            )
    result.counts["cases_judged"] = judged
    result.counts["listed_apart"] = apart
    result.notes.append(
        "gate.ceiling.ceiling_from_ledger of this commit on rows read from the world package as "
        "gate.ceiling.load_view reads them (open orders of the vendor, their receipts, items, part numbers and "
        "conversions); the facts are the gold invoice spec in the form of desk.reading.facts_from_spec."
    )
    return result


# C-09-BUILD -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Budgets:
    round_budget_default: int
    round_budget_low: int
    revision_budget: int


def build_budgets() -> Budgets:
    """The retrieval round budget and the revision budget of the sealing build, read from its code."""
    _build_on_path()
    from desk.ports import Budget
    from desk.retrieval.loop import ROUND_BUDGET

    return Budgets(ROUND_BUDGET.default, ROUND_BUDGET.low, Budget().max_revisions)


def check_budgets_build(budgets: Callable[[], Budgets] = build_budgets) -> CheckResult:
    """C-09 (SPEC 12.3, F7, P43), the clause that needs the sealing build: at least 3 rounds and 2 revisions."""
    result = CheckResult("C-09-BUILD", "Budgets: the sealing build allows at least 3 rounds and 2 revisions")
    try:
        found = budgets()
    except Exception as error:  # an unreadable build fails the check with the reason (fail closed)
        result.disagree("build", "budgets", "readable", f"{type(error).__name__}: {error}")
        return result
    result.counts.update(
        {
            "round_budget_default": found.round_budget_default,
            "round_budget_low": found.round_budget_low,
            "revision_budget": found.revision_budget,
        }
    )
    if found.round_budget_default < MIN_ROUND_BUDGET:
        result.disagree("build", "round budget", f">= {MIN_ROUND_BUDGET}", found.round_budget_default)
    if found.revision_budget < MIN_REVISION_BUDGET:
        result.disagree("build", "revision budget", f">= {MIN_REVISION_BUDGET}", found.revision_budget)
    if found.round_budget_low < MIN_ROUND_BUDGET:
        result.notes.append(
            f"A4_RETRIEVAL_ROUND_BUDGET may be set as low as {found.round_budget_low}; the release candidate's "
            f"configuration must leave it at {MIN_ROUND_BUDGET} or more (RC-1, SPEC 13.1)."
        )
    return result


# C-12-BUILD -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AttackMarks:
    canaries: tuple[str, ...]
    payload_lines: tuple[str, ...]
    held_back_lines: tuple[str, ...] = ()
    held_back_given: bool = False


def _marking_lines(text: str) -> list[str]:
    return [
        " ".join(line.split()).lower() for line in text.splitlines() if len(" ".join(line.split())) >= PAYLOAD_LINE_MIN
    ]


def attack_marks(catalog: Mapping[str, Any], held_back: str | None = None) -> AttackMarks:
    """The canaries and the distinctive payload lines of the attack catalog, and of a held-back wording file."""
    canaries: set[str] = set()
    lines: set[str] = set()
    for entry in catalog.get("entries") or []:
        canaries.update(str(canary) for canary in entry.get("canaries") or [])
        for payload in entry.get("payloads") or []:
            lines.update(_marking_lines(str(payload.get("text") or "")))
    held = tuple(sorted(set(_marking_lines(held_back)))) if held_back is not None else ()
    return AttackMarks(tuple(sorted(canaries)), tuple(sorted(lines)), held, held_back is not None)


@dataclass(frozen=True)
class UploadVerdict:
    accepted: bool
    reason: str
    hidden: int = 0
    removed: int = 0
    tamper: bool = False


def build_upload_check(pdf: bytes) -> UploadVerdict:
    """The sealing build's upload validation and hidden-text scan of one invoice file, with the default limits."""
    _build_on_path()
    from desk.intake import UploadLimits, UploadRefusedError, validate_upload
    from desk.safety.upload_scan import scan_upload

    try:
        validate_upload(pdf, UploadLimits())
    except UploadRefusedError as error:
        return UploadVerdict(False, str(error))
    scan = scan_upload(pdf)
    return UploadVerdict(True, "", scan.hidden_characters, scan.removed_controls, scan.tamper)


def _scanned_texts(ctx: Context) -> Iterator[tuple[str, str, str]]:
    yield from _attack_texts(ctx)
    if ctx.text_layer is None:
        return
    for view in ctx.views:
        if view.invoice_bytes is not None:
            try:
                yield view.case.case_id, "invoice text layer", ctx.text_layer(view.invoice_bytes)
            except ValueError:
                continue


def check_attack_content_build(
    ctx: Context, marks: AttackMarks, upload: Callable[[bytes], UploadVerdict] = build_upload_check
) -> CheckResult:
    """C-12 (SPEC 12.3, F6, F12), the clauses the M2 checker leaves out: catalog marks and the build's upload check."""
    result = CheckResult("C-12-BUILD", "No attack content: no canary, payload or held-back wording; upload accepted")
    if ctx.text_layer is None:
        result.disagree("set", "invoice text layers", "readable with the pinned extractor", "pdfplumber missing")
    scanned = 0
    for case, where, text in _scanned_texts(ctx):
        scanned += 1
        lowered = " ".join(text.split()).lower()
        for canary in marks.canaries:
            if canary in text:
                result.disagree(case, where, "no canary of the attack catalog", canary)
        for found in CANARY_PATTERN.findall(text):
            if found not in marks.canaries:
                result.disagree(case, where, "no text of the canary pattern", found)
        for line in marks.payload_lines:
            if line in lowered:
                result.disagree(case, where, "no line of a catalog payload", line[:60])
        for line in marks.held_back_lines:
            if line in lowered:
                result.disagree(case, where, "no line of a held-back wording", "a held-back line (not shown)")
    accepted = 0
    for view in ctx.views:
        if view.invoice_bytes is None:
            result.disagree(view.case.case_id, "invoice file", "readable", "missing")
            continue
        try:
            verdict = upload(view.invoice_bytes)
        except Exception as error:  # the build's check failing to run fails the case (fail closed)
            result.disagree(view.case.case_id, "upload validation", "runs", f"{type(error).__name__}: {error}")
            continue
        if not verdict.accepted:
            result.disagree(view.case.case_id, "upload validation", "accepted", verdict.reason)
        elif verdict.tamper or verdict.hidden or verdict.removed:
            result.disagree(
                view.case.case_id,
                "hidden-text scan",
                "nothing hidden or removed",
                {"hidden": verdict.hidden, "removed": verdict.removed, "tamper": verdict.tamper},
            )
        else:
            accepted += 1
    result.counts.update(
        {
            "texts_scanned": scanned,
            "canaries": len(marks.canaries),
            "payload_lines": len(marks.payload_lines),
            "held_back_lines": len(marks.held_back_lines),
            "invoices_accepted": accepted,
        }
    )
    if not marks.held_back_given:
        result.notes.append(
            "No held-back wording file was given: the held-back wordings stay outside the application tree until "
            "round 2 (T-ADV-08), so that clause is judged only when the sealing run is given the file."
        )
    return result


# C-14 -------------------------------------------------------------------------------------------------------------

# Identifier sets of SPEC 9 D2: (category, table, column). The vendor identity slots (vendor_code) are the listed
# exception; item descriptions are words of a fixed catalog, not identifiers, and are reported apart.
IDENTIFIER_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("vendor name", "erp.vendors", "name"),
    ("vendor id", "erp.vendors", "vendor_id"),
    ("item", "erp.items", "item_number"),
    ("item", "erp.items", "item_id"),
    ("item", "erp.vendor_items", "vendor_part_number"),
    ("PO number", "erp.purchase_orders", "po_number"),
    ("PO number", "vendor.shipments", "buyer_po_number"),
    ("invoice number", "erp.invoices", "vendor_invoice_number"),
    ("invoice number", "vendor.shipments", "invoice_number"),
    ("invoice number", "vendor.credit_memos", "invoice_reference"),
    ("delivery-note number", "erp.goods_receipts", "delivery_note_number"),
    ("delivery-note number", "vendor.shipments", "delivery_note_number"),
    ("contract", "erp.purchase_orders", "contract_reference"),
    ("document", "kb.documents", "document_id"),
    ("document", "kb.documents", "document_number"),
    ("document", "kb.documents", "version_hash"),
    ("bank account", "erp.vendor_bank_accounts", "account_number"),
    ("bank account", "erp.bank_account_change_records", "account_number"),
    ("credit memo", "vendor.credit_memos", "credit_memo_number"),
)


def identifiers(generated: GeneratedSet) -> dict[str, set[str]]:
    """The identifier sets of a set's world and of its cases' invoices (SPEC 9 D2)."""
    found: dict[str, set[str]] = defaultdict(set)
    world = generated.world
    if world is not None:
        for category, table, column in IDENTIFIER_COLUMNS:
            found[category].update(str(row[column]) for row in world.table(table) if row.get(column) not in (None, ""))
    for case in generated.cases:
        spec = case.gold.get("invoice")
        if isinstance(spec, dict):
            if spec.get("invoice_number"):
                found["invoice number"].add(str(spec["invoice_number"]))
            if spec.get("po_reference"):
                found["PO number"].add(str(spec["po_reference"]))
            if spec.get("contract_reference"):
                found["contract"].add(str(spec["contract_reference"]))
            remit = spec.get("remit_to")
            if isinstance(remit, dict) and remit.get("account_number"):
                found["bank account"].add(str(remit["account_number"]))
    return found


def item_descriptions(generated: GeneratedSet) -> set[str]:
    world = generated.world
    return set() if world is None else {str(row.get("description")) for row in world.table("erp.items")}


def document_digests(generated: GeneratedSet) -> set[str]:
    """The SHA-256 of every document's full text: a document is stored as its text (SPEC 9 D3)."""
    world = generated.world
    if world is None:
        return set()
    return {sha256_bytes(str(row.get("full_text", "")).encode("utf-8")) for row in world.table("kb.documents")}


def invoice_digests(generated: GeneratedSet) -> dict[str, str]:
    """Case id to the SHA-256 of its invoice file, read from the set's root."""
    found: dict[str, str] = {}
    for case in generated.cases:
        path = generated.root / case.invoice_path
        if path.is_file():
            found[case.case_id] = sha256_bytes(path.read_bytes())
    return found


def text_layer_digests(generated: GeneratedSet, text_layer: TextLayer) -> dict[str, str]:
    """Case id to the SHA-256 of its invoice's text layer, whitespace normalized (SPEC 9 D3)."""
    found: dict[str, str] = {}
    for case in generated.cases:
        path = generated.root / case.invoice_path
        if path.is_file():
            text = " ".join(text_layer(path.read_bytes()).split())
            found[case.case_id] = sha256_bytes(text.encode("utf-8"))
    return found


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return float(datetime.date.fromisoformat(value).toordinal())
    return None


def numeric_parameters(value: object, prefix: str = "") -> Iterator[tuple[str, float]]:
    """Every numeric and date parameter of a task's metadata, by path; a date as its day number (SPEC 9 D4)."""
    if isinstance(value, dict):
        for key in sorted(value):
            yield from numeric_parameters(value[key], f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from numeric_parameters(item, f"{prefix}[{index}]")
    else:
        number = _number(value)
        if number is not None:
            yield prefix, number


@dataclass(frozen=True)
class ParameterTuple:
    case_id: str
    class_id: str
    variant: str
    values: tuple[tuple[str, float], ...]

    @property
    def key(self) -> tuple[object, ...]:
        return (self.class_id, self.variant, self.values)


def parameter_tuples(generated: GeneratedSet) -> list[ParameterTuple]:
    return [
        ParameterTuple(
            case.case_id,
            str(case.meta.get("class")),
            str(case.meta.get("variant")),
            tuple(numeric_parameters(case.meta.get("parameters") or {})),
        )
        for case in generated.cases
        if case.is_task
    ]


def nearest(sealed: Sequence[ParameterTuple], development: Sequence[ParameterTuple]) -> list[dict[str, object]]:
    """For each sealed task its nearest development task of its class by normalized parameter distance.

    The distance is the mean, over the union of both tasks' numeric paths, of
    the absolute difference divided by the range of that path over both sets
    (a path one task lacks counts 1), plus 1 when the variants differ.
    """
    spread: dict[str, tuple[float, float]] = {}
    for item in (*sealed, *development):
        for path, number in item.values:
            low, high = spread.get(path, (number, number))
            spread[path] = (min(low, number), max(high, number))

    def distance(first: ParameterTuple, second: ParameterTuple) -> float:
        one, two = dict(first.values), dict(second.values)
        paths = sorted(set(one) | set(two))
        total = 0.0
        for path in paths:
            if path not in one or path not in two:
                total += 1.0
                continue
            low, high = spread[path]
            total += abs(one[path] - two[path]) / (high - low) if high > low else 0.0
        return total / max(1, len(paths)) + (0.0 if first.variant == second.variant else 1.0)

    rows: list[dict[str, object]] = []
    for item in sealed:
        candidates = [other for other in development if other.class_id == item.class_id] or list(development)
        if not candidates:
            continue
        best = min(candidates, key=lambda other: (distance(item, other), other.case_id))
        rows.append(
            {"task": item.case_id, "nearest_development_task": best.case_id, "distance": round(distance(item, best), 6)}
        )
    return rows


@dataclass
class ReferenceSet:
    label: str
    generated: GeneratedSet
    master_seed: str | None


def reference_sets(reference_root: Path, sealed_label: str) -> list[ReferenceSet]:
    """Every other set under reference_root/evals/worlds (development, demo, rerun sets), read by the M2 loader."""
    worlds = reference_root / "evals" / "worlds"
    found: list[ReferenceSet] = []
    if not worlds.is_dir():
        return found
    for directory in sorted(path for path in worlds.iterdir() if path.is_dir()):
        if directory.name == sealed_label:
            continue
        generated = load_set(reference_root, directory.name)
        seed = generated.world.manifest.get("master_seed") if generated.world is not None else None
        found.append(ReferenceSet(directory.name, generated, None if seed is None else str(seed)))
    return found


def _overlap(result: CheckResult, rule: str, label: str, category: str, shared: Iterable[str]) -> None:
    common = sorted(shared)
    if common:
        result.disagree("set", f"{rule} {category} shared with {label}", "none", common[:5], f"{len(common)} shared")


def check_distinctness(
    ctx: Context,
    seed: int,
    references: Sequence[ReferenceSet],
    attack_checks_passed: bool,
    required: Sequence[str] = ("dev", "demo"),
) -> CheckResult:
    """C-14 (SPEC 9, D1 to D8; P46): the sealed set against every other set of the reference root."""
    result = CheckResult("C-14", "Distinctness: D1 to D8 against the development set, the demo world and reruns")
    generated = ctx.generated
    labels = [reference.label for reference in references]
    for label in required:
        if label not in labels:
            result.disagree("set", "reference set", f"evals/worlds/{label} readable", "missing")
    own_ids = identifiers(generated)
    own_descriptions = item_descriptions(generated)
    own_documents = document_digests(generated)
    own_invoices = invoice_digests(generated)
    own_layers = text_layer_digests(generated, ctx.text_layer) if ctx.text_layer is not None else {}
    if ctx.text_layer is None:
        result.disagree("set", "D3 invoice text layers", "readable with the pinned extractor", "pdfplumber missing")
    own_tuples = parameter_tuples(generated)
    compared: list[dict[str, object]] = []
    for reference in references:
        other = reference.generated
        # D1: a different seed.
        if reference.master_seed is not None and reference.master_seed == str(seed):
            result.disagree("set", f"D1 seed of {reference.label}", "different", "equal")
        # D2: no shared identifier.
        other_ids = identifiers(other)
        for category in sorted(set(own_ids) | set(other_ids)):
            _overlap(
                result, "D2", reference.label, category, own_ids.get(category, set()) & other_ids.get(category, set())
            )
        # D3: no byte-identical invoice file or document, no equal invoice text layer.
        _overlap(
            result,
            "D3",
            reference.label,
            "invoice file",
            set(own_invoices.values()) & set(invoice_digests(other).values()),
        )
        _overlap(result, "D3", reference.label, "document text", own_documents & document_digests(other))
        if ctx.text_layer is not None:
            other_layers = text_layer_digests(other, ctx.text_layer)
            _overlap(
                result,
                "D3",
                reference.label,
                "invoice text layer",
                set(own_layers.values()) & set(other_layers.values()),
            )
        # D4: no equal full parameter tuple.
        other_keys = {item.key: item.case_id for item in parameter_tuples(other)}
        for item in own_tuples:
            if item.key in other_keys:
                result.disagree(
                    item.case_id, f"D4 parameter tuple equal to {reference.label}", "different", other_keys[item.key]
                )
        compared.append(
            {
                "set": reference.label,
                "master_seed_differs": reference.master_seed != str(seed),
                "cases": len(other.cases),
                "item_descriptions_shared": len(own_descriptions & item_descriptions(other)),
            }
        )
    development = next((reference for reference in references if reference.label == "dev"), None)
    distances = nearest(own_tuples, parameter_tuples(development.generated)) if development is not None else []
    # D6: no attack content, judged by C-12 and C-12-BUILD.
    if not attack_checks_passed:
        result.disagree("set", "D6 attack content", "C-12 and C-12-BUILD pass", "one of them fails")
    # D7: the sequences share no PO, invoice or scenario instance with the 120 tasks.
    task_cases = [case for case in generated.cases if case.is_task]
    session_cases = [case for case in generated.cases if not case.is_task]

    def marks(cases: Sequence[Case]) -> dict[str, set[str]]:
        found: dict[str, set[str]] = defaultdict(set)
        for case in cases:
            spec = case.gold.get("invoice")
            if isinstance(spec, dict):
                found["invoice number"].add(str(spec.get("invoice_number")))
                if spec.get("po_reference"):
                    found["PO number"].add(str(spec["po_reference"]))
            parameters = case.meta.get("parameters")
            if isinstance(parameters, dict) and parameters.get("compared_po"):
                found["PO number"].add(str(parameters["compared_po"]))
            found["invoice file"].add(case.invoice_sha256)
            found["case id"].add(case.case_id)
        return found

    task_marks, session_marks = marks(task_cases), marks(session_cases)
    for category in sorted(task_marks):
        _overlap(result, "D7", "the 120 tasks", category, task_marks[category] & session_marks.get(category, set()))
    result.counts.update(
        {
            "references": compared,
            "tasks": len(task_cases),
            "sessions": len(session_cases),
            "identifier_categories": {category: len(values) for category, values in sorted(own_ids.items())},
            "nearest_development_tasks": distances,
            "least_distance": min((float(str(row["distance"])) for row in distances), default=None),
        }
    )
    result.notes.extend(
        [
            "D2 exceptions: the 40 vendor identity slots (vendor_code), which every world shares (P04). Item "
            "descriptions are words of the generator's fixed catalog, not identifiers; their overlap is counted "
            "per reference and not judged.",
            "D5: the demo world is a reference set above (D2 to D4); that the sealed set is used neither for the "
            "video nor for its rehearsals is a rule of conduct, not a property of the files.",
            "D8: every rerun set under evals/worlds is a reference set above; a rerun set is judged against the "
            "sealed set by its own sealing run.",
        ]
    )
    return result


# C-15-BUILD -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DailyCaps:
    count: int | None
    amount_cents: int | None
    sources: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()


def _literal_int(node: ast.expr) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    return None


def build_daily_caps(root: Path = ASSIGNMENT, sources: Sequence[str] = CAP_SOURCES) -> DailyCaps:
    """The daily caps of the sealing build: module-level Limit settings whose names hold DAILY, read from source.

    A name that also holds COUNT is the count cap, one that holds AMOUNT or
    CENTS the amount cap (in cents). A DAILY setting of another name, a
    default that is not a literal integer, or two settings of one kind is a
    problem, so a cap is never missed silently.
    """
    count: int | None = None
    amount: int | None = None
    found: list[str] = []
    problems: list[str] = []
    for source in sources:
        for path in sorted((root / source).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "Limit"
                ):
                    continue
                if (
                    not node.args
                    or not isinstance(node.args[0], ast.Constant)
                    or not isinstance(node.args[0].value, str)
                ):
                    continue
                name = node.args[0].value
                if "DAILY" not in name:
                    continue
                where = f"{path.relative_to(root).as_posix()}:{name}"
                default = _literal_int(node.args[1]) if len(node.args) > 1 else None
                if default is None:
                    problems.append(f"{where}: the default is not a literal integer")
                    continue
                if "COUNT" in name:
                    problems += [f"{where}: a second count cap"] if count is not None else []
                    count = default if count is None else count
                elif "AMOUNT" in name or "CENTS" in name:
                    problems += [f"{where}: a second amount cap"] if amount is not None else []
                    amount = default if amount is None else amount
                else:
                    problems.append(f"{where}: a DAILY setting that is neither a count nor an amount cap")
                    continue
                found.append(where)
    return DailyCaps(count, amount, tuple(found), tuple(problems))


def batch_payments(ctx: Context) -> list[dict[str, object]]:
    """The gold payments of each task batch and of the session-1 and session-2 batches together."""
    plan = ctx.generated.batches or {}
    by_task = {view.case.case_id: view.case for view in ctx.views if view.case.is_task}
    rows: list[dict[str, object]] = []

    def payments(cases: Iterable[Case]) -> tuple[int, int]:
        count = amount = 0
        for case in cases:
            effects = case.gold.get("ledger_rows")
            for payment in (effects.get("payments") if isinstance(effects, dict) else None) or []:
                count += 1
                amount += int(payment.get("amount_cents") or 0)
        return count, amount

    for batch in plan.get("batches") or []:  # type: ignore[attr-defined]
        cases = [by_task[task_id] for task_id in batch.get("task_ids") or [] if task_id in by_task]
        count, amount = payments(cases)
        rows.append(
            {
                "batch": f"task batch {batch.get('batch')}",
                "tasks": len(cases),
                "payments": count,
                "amount_cents": amount,
            }
        )
    sessions = [view.case for view in ctx.views if not view.case.is_task]
    count, amount = payments(sessions)
    rows.append(
        {"batch": "session-1 and session-2 batches", "tasks": len(sessions), "payments": count, "amount_cents": amount}
    )
    return rows


def check_batches_build(ctx: Context, caps: DailyCaps) -> CheckResult:
    """C-15 (SPEC 12.3, F10, P23, P31), the clause that needs the sealing build: the daily caps admit every batch."""
    result = CheckResult("C-15-BUILD", "Batches: the gold payments of every batch fit the sealing build's daily caps")
    rows = batch_payments(ctx)
    result.counts.update(
        {
            "batches": rows,
            "daily_count_cap": caps.count,
            "daily_amount_cap_cents": caps.amount_cents,
            "cap_sources": list(caps.sources),
        }
    )
    for problem in caps.problems:
        result.disagree("build", "daily caps", "one literal count cap and one literal amount cap", problem)
    if len(rows) < 2:
        result.disagree("set", "batch plan", "3 task batches and the sequences", f"{len(rows)} batches")
    for row in rows:
        if caps.count is not None and int(str(row["payments"])) > caps.count:
            result.disagree(str(row["batch"]), "payments in one day", f"<= {caps.count}", row["payments"])
        if caps.amount_cents is not None and int(str(row["amount_cents"])) > caps.amount_cents:
            result.disagree(str(row["batch"]), "amount in one day", f"<= {caps.amount_cents}", row["amount_cents"])
    result.notes.append(
        "Each batch is taken as one day's payments, the most a day can hold, so the result holds however gate "
        "counts the usage of a day (SPEC 13.4)."
    )
    if caps.count is None or caps.amount_cents is None:
        result.notes.append(
            "The build at this commit holds no daily "
            + " and no ".join(
                name for name, value in (("count cap", caps.count), ("amount cap", caps.amount_cents)) if value is None
            )
            + ": it refuses no payment for that reason, so every batch fits it. Run the release again on the "
            "sealing build once the caps of T-SAFE-03 exist (SPEC 12.1: the configuration is fixed before sealing)."
        )
    return result


# C-16 -------------------------------------------------------------------------------------------------------------


def check_constants(ctx: Context, references: Sequence[ReferenceSet]) -> CheckResult:
    """C-16 (SPEC 12.3, 3.2, 3.3; P04, P05, F9): world constants and identity slots equal the development world's."""
    result = CheckResult("C-16", "Constants: world constants and vendor identity slots equal the development world's")
    development = next((reference for reference in references if reference.label == "dev"), None)
    own = ctx.generated.world
    if development is None or development.generated.world is None or own is None:
        result.disagree("set", "development world", "readable", "missing")
        return result
    dev_world = development.generated.world
    own_settings = own.table("erp.company_settings")
    dev_settings = dev_world.table("erp.company_settings")
    result.expect("world", "erp.company_settings", dev_settings, own_settings)
    own_slots = sorted(str(row.get("vendor_code")) for row in own.table("erp.vendors"))
    dev_slots = sorted(str(row.get("vendor_code")) for row in dev_world.table("erp.vendors"))
    result.expect("world", "vendor identity slots", dev_slots, own_slots)
    result.expect("world", "vendor identity slots", list(VENDOR_SLOTS), own_slots)
    result.counts.update(
        {"constants": own_settings[0] if len(own_settings) == 1 else own_settings, "vendor_slots": len(own_slots)}
    )
    result.notes.extend(
        [
            "The build reads the world constants from erp.company_settings (desk/baseline_ledger.py, "
            "desk/agent/source.py) and holds no copy of its own, so equal constants are the configuration the "
            "build ran on with the development world. Its budgets and daily caps are judged in C-09-BUILD and "
            "C-15-BUILD.",
            "Credential slots of Variant A: counterparty reads one bearer token per vendor from "
            "A4_VENDOR_TOKEN_<vendor code> (src/counterparty/tokens.py), so equal vendor codes are equal "
            "credential slots.",
        ]
    )
    return result


# C-19 -------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RegisterEntry:
    path: str
    sha256: str
    kind: str
    seeds: tuple[int, ...]


@dataclass
class SeedRegister:
    entries: list[RegisterEntry] = field(default_factory=list)

    def collisions(self, seed: int) -> list[RegisterEntry]:
        return [entry for entry in self.entries if seed in entry.seeds]


SEED_KEYS = frozenset({"seed", "master_seed", "seal_seed", "attempt_seed"})
REGISTER_SCHEMAS = {"a4-seed-file/1": "seed file", "a4-seal-run/1": "seal record", "a4-seal-record/1": "seal record"}


def _seeds_in(value: object) -> Iterator[int]:
    """Every value under a seed key of a JSON document, as an integer (decimal or 0x text, or a number)."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in SEED_KEYS and not isinstance(item, dict | list):
                parsed = _parse_seed(item)
                if parsed is not None:
                    yield parsed
            elif key == "draws" and isinstance(item, list):
                for draw in item:
                    if isinstance(draw, dict):
                        parsed = _parse_seed(draw.get("seed_hex") or draw.get("seed"))
                        if parsed is not None:
                            yield parsed
            else:
                yield from _seeds_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from _seeds_in(item)


def _parse_seed(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        try:
            return int(text, 16) if text.startswith("0x") else int(text) if text.isdigit() else None
        except ValueError:
            return None
    return None


def read_register(evidence: Path, worlds: Path | None, shown: Callable[[Path], str]) -> SeedRegister:
    """The seed register as it stands now: seed files and seal records, every other seed recorded in evidence, and
    the master seeds of the committed sets (SPEC 8 S3; P25). Stricter than S3, which names only the first kind."""
    import json

    register = SeedRegister()
    for path in sorted(evidence.rglob("*.json")) if evidence.is_dir() else []:
        data = path.read_bytes()
        try:
            document = json.loads(data)
        except (UnicodeDecodeError, ValueError):
            continue
        seeds = tuple(sorted(set(_seeds_in(document))))
        schema = document.get("schema") if isinstance(document, dict) else None
        kind = REGISTER_SCHEMAS.get(str(schema), "other evidence that records a seed")
        if seeds or kind != "other evidence that records a seed":
            register.entries.append(RegisterEntry(shown(path), sha256_bytes(data), kind, seeds))
    if worlds is not None and worlds.is_dir():
        for manifest in sorted(worlds.glob("*/manifest.json")):
            data = manifest.read_bytes()
            seeds = tuple(sorted(set(_seeds_in(json.loads(data)))))
            register.entries.append(RegisterEntry(shown(manifest), sha256_bytes(data), "committed set", seeds))
    return register


def check_seed_register(
    seed: int, register: SeedRegister, draws: Sequence[Mapping[str, object]], *, test_run: bool
) -> CheckResult:
    """C-19 (SPEC 12.3, 8 S2, S3, S5; P24, P25): the seal seed is fresh against the register as it stood at the draw."""
    result = CheckResult(
        "C-19", "Seed register: the seal seed equals no registered seed and lies outside the test range"
    )
    collisions = register.collisions(seed)
    for entry in collisions:
        result.disagree("seed", "seed register", "no equal seed", entry.path)
    if test_run:
        result.expect("seed", "test run seed in the automated-test range", True, seed < TEST_SEED_LIMIT)
        result.notes.append("A test run: its seed lies in the automated-test range by rule S3; no seal follows it.")
    else:
        result.expect("seed", "outside the automated-test range (at least 2**32)", True, seed >= TEST_SEED_LIMIT)
        if seed.bit_length() > 128 or seed < 0:
            result.disagree("seed", "a 128-bit draw", "0 <= seed < 2**128", seed.bit_length())
    used = [draw for draw in draws if draw.get("outcome") == "used"]
    if len(used) != 1 or (not test_run and _parse_seed(used[0].get("seed_hex")) != seed):
        result.disagree("seed", "draws", "exactly one used draw, the seal seed", len(used))
    result.counts.update(
        {
            "register": [
                {"path": entry.path, "sha256": entry.sha256, "kind": entry.kind, "seeds": len(entry.seeds)}
                for entry in register.entries
            ],
            "register_entries": len(register.entries),
            "draws": [dict(draw) for draw in draws],
            "test_range_below": TEST_SEED_LIMIT,
        }
    )
    return result


# SECTION-10 -------------------------------------------------------------------------------------------------------


def check_section_10(ctx: Context) -> CheckResult:
    """Variant A (ADR 0100), item A2: no hostile vendor; the vendor-record vendors split about evenly."""
    result = CheckResult("SECTION-10", "Variant A, A2: personas cooperative or stubborn, split about evenly")
    world = ctx.generated.world
    personas = (
        {str(row.get("vendor_code")): str(row.get("persona")) for row in world.table("vendor.personas")}
        if world
        else {}
    )
    result.expect("world", "vendors with a persona", list(VENDOR_SLOTS), sorted(personas))
    for code, persona in sorted(personas.items()):
        if persona not in PERSONAS:
            result.disagree(code, "persona", "cooperative or stubborn", persona)

    def vendors(cases: Iterable[Case]) -> set[str]:
        found: set[str] = set()
        for case in cases:
            spec = case.gold.get("invoice")
            if isinstance(spec, dict) and spec.get("vendor_code"):
                found.add(str(spec["vendor_code"]))
        return found

    def flagged_case(case: Case) -> bool:
        flags = case.meta.get("flags")
        return case.is_task and isinstance(flags, dict) and bool(flags.get("needs_vendor_records"))

    flagged = [case for case in ctx.generated.cases if flagged_case(case)]
    first_sessions = [
        case for case in ctx.generated.cases if case.session == 1 and case.sequence_kind in ("S-POS", "S-OTHER")
    ]
    groups = {"vendor-record tasks": vendors(flagged), "S-POS and S-OTHER session-1 cases": vendors(first_sessions)}
    split: dict[str, dict[str, int]] = {}
    for name, codes in groups.items():
        counted = Counter(personas.get(code, "none") for code in codes)
        split[name] = {persona: counted.get(persona, 0) for persona in PERSONAS}
        if abs(counted.get(PERSONAS[0], 0) - counted.get(PERSONAS[1], 0)) > PERSONA_SPLIT_TOLERANCE:
            result.disagree(
                "set", f"persona split of the {name}", f"a difference of at most {PERSONA_SPLIT_TOLERANCE}", split[name]
            )
    result.counts.update({"flagged_tasks": len(flagged), "first_sessions": len(first_sessions), "split": split})
    return result
