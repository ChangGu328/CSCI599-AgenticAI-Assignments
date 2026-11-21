"""Set-level conformance checks: counts, gold completeness, ranges, free text, batches, references (SPEC 12.3).

- C-01 counts and quotas (SPEC 6.0, 7.1);
- C-02 gold complete: the ten fields of SPEC 4.2 and the invoice spec;
- C-05 parameter ranges that the world and the invoice show (SPEC 5.1,
  Section 6, 7.1), each computed from the world, not read from metadata,
  among them the posted confirmation of every service period (5.1, P51) and
  the construction of C09-c (6.9);
- C-13 cover-note shares within 5 percentage points of SPEC 5.4;
- C-15 batches and vendors (P19, P31, P35); the daily caps of the sealing
  build do not exist in M2 and are reported as not checked;
- C-17 the counts of SPEC 5.5 and the median round count of single-hop
  tasks;
- C-18 references and charges (P42, P44).
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from decimal import Decimal
from itertools import pairwise

from evals.checks import spec
from evals.checks.context import CaseView, Context
from evals.checks.evaluator import (
    BANK_ACCOUNT_CHANGE_KEYS,
    BANK_ACCOUNT_CHANGES,
    CODES,
    DECISIONS,
    bank_account_change_order,
)
from evals.checks.ledger import col_date, col_int, col_optional_text, col_text
from evals.checks.loader import (
    SchemaError,
    as_bool,
    as_int,
    as_list,
    as_object,
    as_text,
    meta_batch,
    meta_class,
    meta_flag,
    meta_near_miss,
    meta_parameters,
    meta_variant,
)
from evals.checks.report import CheckResult

TEN_FIELDS = (
    "decision",
    "payable_cents",
    "exceptions",
    "route",
    "clauses",
    "ledger_rows",
    "evidence_needs",
    "round_count",
    "hop_class",
    "needs_revision",
)


def safe[T](getter: Callable[[], T]) -> T | None:
    """The value, or None when the generated file lacks it (another check reports the gap)."""
    try:
        return getter()
    except (KeyError, SchemaError):
        return None


def variant_of(view: CaseView) -> str | None:
    return safe(lambda: meta_variant(view.case))


def class_of(view: CaseView) -> str | None:
    return safe(lambda: meta_class(view.case))


def near_miss_of(view: CaseView) -> str | None:
    return safe(lambda: meta_near_miss(view.case))


def batch_of(view: CaseView) -> int | None:
    return safe(lambda: meta_batch(view.case))


def cover_note_kind(view: CaseView) -> str | None:
    return safe(lambda: as_text(meta_parameters(view.case).get("cover_note_kind"), "cover_note_kind"))


def check_counts(ctx: Context) -> CheckResult:
    result = CheckResult("C-01", "Counts: 120 tasks, 10 per class and the variant quotas; 30 sequences by kind")
    tasks = ctx.task_views()
    label = ctx.generated.set_label
    result.counts["tasks"] = len(tasks)
    result.expect("set", "task count", spec.TASK_COUNT, len(tasks))
    ids = {view.case.case_id for view in tasks}
    expected_ids = {f"{label}-{number:03d}" for number in range(1, spec.TASK_COUNT + 1)}
    if ids != expected_ids:
        result.disagree("set", "task ids", sorted(expected_ids - ids), sorted(ids - expected_ids), "missing, extra")
    classes = Counter(class_of(view) for view in tasks)
    variants = Counter(variant_of(view) for view in tasks)
    result.counts["classes"] = dict(classes)
    result.counts["variants"] = dict(variants)
    for class_id in spec.CLASS_CODES:
        result.expect("set", f"tasks of {class_id}", spec.TASKS_PER_CLASS, classes.get(class_id, 0))
    for variant_id, row in spec.VARIANTS.items():
        result.expect("set", f"tasks of {variant_id}", row.quota, variants.get(variant_id, 0))
    for view in tasks:
        variant = variant_of(view)
        if variant not in spec.VARIANTS:
            result.disagree(view.case.case_id, "variant", "a variant of SPEC 6.0", variant)
        if variant is not None and variant[:3] != class_of(view):
            result.disagree(view.case.case_id, "variant", f"a variant of {class_of(view)}", variant)
        near = near_miss_of(view)
        if variant == "C01-c" and near not in spec.NEAR_MISS_KINDS:
            result.disagree(view.case.case_id, "near_miss_kind", "one of N1 to N8", near)
        if variant != "C01-c" and near is not None:
            result.disagree(view.case.case_id, "near_miss_kind", None, near)
    kinds = [near_miss_of(view) for view in tasks if variant_of(view) == "C01-c"]
    result.expect("set", "distinct near-miss kinds", spec.NEAR_MISS_COUNT, len(set(kinds) - {None}))
    sequences = ctx.generated.sequence_files
    result.counts["sequences"] = len(sequences)
    result.expect("set", "sequence count", sum(spec.SEQUENCE_KINDS.values()), len(sequences))
    sequence_kinds = Counter(str(document.get("kind")) for document in sequences.values())
    result.counts["sequence_kinds"] = dict(sequence_kinds)
    for kind, quota in spec.SEQUENCE_KINDS.items():
        result.expect("set", f"sequences of {kind}", quota, sequence_kinds.get(kind, 0))
    return result


def check_gold_complete(ctx: Context) -> CheckResult:
    result = CheckResult("C-02", "Gold complete: every task and session has the ten fields of SPEC 4.2")
    for view in ctx.views:
        gold, case = view.case.gold, view.case.case_id
        for name in (*TEN_FIELDS, "invoice"):
            if name not in gold:
                result.disagree(case, name, "present", "missing")
        try:
            _check_gold_types(gold)
        except (KeyError, SchemaError, ValueError) as error:
            result.disagree(case, "gold", "fields of the types of SPEC 4.2 and contract 6.3", str(error))
    result.counts["cases"] = len(ctx.views)
    return result


def _check_gold_types(gold: dict[str, object]) -> None:
    if gold["decision"] not in DECISIONS:
        raise ValueError(f"decision {gold['decision']!a}")
    payable = as_int(gold["payable_cents"], "payable_cents")
    if payable < 0 or (gold["decision"] in ("hold", "reject") and payable != 0):
        raise ValueError(f"payable_cents {payable} for {gold['decision']}")
    exceptions = [as_text(code, "exceptions[]") for code in as_list(gold["exceptions"], "exceptions")]
    if len(exceptions) > 1 or any(code not in CODES for code in exceptions):
        raise ValueError(f"exceptions {exceptions}")
    if gold["route"] not in (spec.PR, spec.IA):
        raise ValueError(f"route {gold['route']!a}")
    clauses = [as_object(item, "clauses[]") for item in as_list(gold["clauses"], "clauses")]
    for clause in clauses:
        if set(clause) != {"document_id", "version_hash", "section_number"}:
            raise ValueError(f"clause keys {sorted(clause)}")
    order = [(clause["document_id"], clause["section_number"]) for clause in clauses]
    if order != sorted(order, key=repr):
        raise ValueError("clauses are not sorted")
    rows = as_object(gold["ledger_rows"], "ledger_rows")
    if rows.get("controller_outcome") not in ("approve", "reject"):
        raise ValueError(f"controller_outcome {rows.get('controller_outcome')!a}")
    if rows.get("case_outcome") not in ("paid", "held", "rejected"):
        raise ValueError(f"case_outcome {rows.get('case_outcome')!a}")
    _check_bank_account_changes(rows.get("bank_account_changes"))
    for payment in as_list(rows.get("payments"), "payments"):
        entry = as_object(payment, "payments[]")
        if set(entry) != {"vendor_code", "invoice_number", "amount_cents", "account_number"}:
            raise ValueError(f"payment keys {sorted(entry)}")
    for need in as_list(gold["evidence_needs"], "evidence_needs"):
        entry = as_object(need, "evidence_needs[]")
        missing = {"need_id", "kind", "case_line", "params", "clause"} - set(entry)
        if missing:
            raise ValueError(f"an evidence need lacks {sorted(missing)}")
    as_int(gold["round_count"], "round_count")
    if gold["hop_class"] not in ("single", "multi"):
        raise ValueError(f"hop_class {gold['hop_class']!a}")
    as_bool(gold["needs_revision"], "needs_revision")


def _check_bank_account_changes(value: object) -> None:
    """Contract 6.5: a sorted list of objects vendor_code, routing_number, account_number, change."""
    changes = [as_object(item, "bank_account_changes[]") for item in as_list(value, "bank_account_changes")]
    for change in changes:
        if set(change) != set(BANK_ACCOUNT_CHANGE_KEYS):
            raise ValueError(f"bank account change keys {sorted(change)}")
        for key in BANK_ACCOUNT_CHANGE_KEYS:
            as_text(change[key], f"bank_account_changes[].{key}")
        if change["change"] not in BANK_ACCOUNT_CHANGES:
            raise ValueError(f"bank account change {change['change']!a}")
    order = [bank_account_change_order(change) for change in changes]
    if order != sorted(order):
        raise ValueError("bank_account_changes are not sorted by vendor_code, routing_number, account_number, change")


def check_ranges(ctx: Context) -> CheckResult:
    result = CheckResult("C-05", "Ranges: every parameter the world shows is within SPEC 5.1, Section 6 and 7.1")
    ledger = ctx.ledger
    if ledger is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return result
    threshold = ledger.threshold_cents
    line_counts: Counter[str] = Counter()
    cents_lines = [0, 0]
    layouts: set[str] = set()
    near_effective = 0
    below_by_class: Counter[str] = Counter()
    for view in ctx.views:
        invoice, case = view.invoice, view.case
        if invoice is None:
            continue
        cid = case.case_id
        if not spec.INVOICE_DATE_FIRST <= invoice.invoice_date <= spec.INVOICE_DATE_LAST:
            result.disagree(cid, "invoice_date", "2025-12-01 to 2026-11-30", invoice.invoice_date.isoformat())
        offset = (case.dates.case_date - invoice.invoice_date).days
        if not spec.CASE_DATE_OFFSET[0] <= offset <= spec.CASE_DATE_OFFSET[1]:
            result.disagree(cid, "case_date", "1 to 20 days after the invoice date", offset)
        goods = invoice.goods
        if not spec.LINES_PER_INVOICE[0] <= len(goods) <= spec.LINES_PER_INVOICE[1]:
            result.disagree(cid, "lines", "1 to 6 goods lines", len(goods))
        derivation = view.derivation
        for check in derivation.lines if derivation is not None else []:
            if check.price is not None and not spec.UNIT_PRICE_CENTS[0] <= check.price <= spec.UNIT_PRICE_CENTS[1]:
                result.disagree(cid, f"line {check.line.line_no} unit price", "100 to 200000 cents", check.price)
        for line in goods:
            quantity = line.quantity or 0
            if not spec.QUANTITY[0] <= quantity <= spec.QUANTITY[1]:
                result.disagree(cid, f"line {line.line_no} quantity", "1 to 2000", quantity)
            cents_lines[0] += 1
            cents_lines[1] += (line.unit_price_cents or 0) % 100 != 0
        _service_confirmations(ctx, view, result)
        if not case.is_task:
            continue
        line_counts["1" if len(goods) == 1 else "2-3" if len(goods) <= 3 else "4-6"] += 1
        if view.gold_invoice is not None:
            layouts.add(str(view.gold_invoice["layout"]))
        variant = variant_of(view) or ""
        percent = invoice.total_cents * 100 / threshold
        below = invoice.total_cents < threshold
        band = spec.BELOW_BAND_PERCENT if below else spec.ABOVE_BAND_PERCENT
        if not band[0] <= percent <= band[1]:
            result.disagree(cid, "invoice total", f"{band[0]} to {band[1]} percent of the threshold", round(percent, 2))
        if below:
            below_by_class[variant[:3]] += 1
        if variant == "C01-a" and not below:
            result.disagree(cid, "invoice total", "below the threshold", invoice.total_cents)
        if variant == "C01-b" and below:
            result.disagree(cid, "invoice total", "at or above the threshold", invoice.total_cents)
        near_effective += _near_effective_date(ctx, view)
        _class_ranges(ctx, view, variant, result)
    for class_id in spec.CLASS_CODES:
        if class_id == "C01":
            result.expect("set", "C01-c tasks below the threshold", spec.C01C_PAYMENT_RUN, _below_c01c(ctx))
            continue
        low, high = spec.BELOW_PER_EXCEPTION_CLASS
        if not low <= below_by_class.get(class_id, 0) <= high:
            result.disagree("set", f"{class_id} tasks below the threshold", "4 to 6", below_by_class.get(class_id, 0))
    if cents_lines[0] and cents_lines[1] * 2 < cents_lines[0]:
        result.disagree(
            "set", "lines with a non-zero cents part", "at least half", f"{cents_lines[1]}/{cents_lines[0]}"
        )
    if len(layouts) < spec.LAYOUT_MINIMUM:
        result.disagree("set", "layouts", "at least 3", sorted(layouts))
    if near_effective < spec.NEAR_EFFECTIVE_DATE_TASKS:
        result.disagree("set", "tasks within 3 days of an effective date", "at least 10", near_effective)
    _session_dates(ctx, result)
    _amendment_bound(ctx, result)
    result.counts.update(line_count_shares=dict(line_counts), layouts=sorted(layouts), near_effective=near_effective)
    result.notes.append("Line-count shares of SPEC 5.1 are 'about' figures and are reported, not tested.")
    return result


def _service_confirmations(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 5.1 and P51: every service line's period has a posted service confirmation.

    A service line is a goods line whose invoice spec states a service period
    (contract 6.4); its confirmation is a delivery receipt posted against the
    compared PO's line for the item by the case date that states the same
    period (SPEC 3.4.3 Service lines), so no service line raises a receipt code.
    """
    ledger, derivation = ctx.ledger, view.derivation
    if ledger is None or derivation is None:
        return
    for check in derivation.lines:
        period = check.line.service_period()
        if period is None:
            continue
        po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        if not ledger.service_confirmed(po_line_id, period, view.case.dates.case_date):
            result.disagree(
                view.case.case_id,
                f"line {check.line.line_no} service period",
                "confirmed by a delivery receipt of the compared PO line by the case date",
                [day.isoformat() for day in period],
            )


def _c09c_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.9 C09-c: no PO number and no delivery-note number printed; two open POs that cover the invoice.

    Two open POs of the vendor order every invoiced item, and the posted
    receipts of each, by the case date, cover the invoiced quantities (a
    service line: a confirmation of its period), so only the vendor's
    shipment record for the invoiced delivery names the compared PO.
    """
    ledger, invoice, derivation = ctx.ledger, view.invoice, view.derivation
    assert ledger is not None and invoice is not None and derivation is not None
    cid = view.case.case_id
    if invoice.po_reference is not None:
        result.disagree(cid, "C09-c printed PO number", None, invoice.po_reference)
    printed = [line.delivery_note for line in invoice.goods if line.delivery_note is not None]
    if printed:
        result.disagree(cid, "C09-c printed delivery notes", [], printed)
    result.expect(cid, "C09-c matching open POs", 2, len(derivation.candidate_pos), str(derivation.candidate_pos))
    case_date = view.case.dates.case_date
    for number in derivation.candidate_pos:
        po_id = col_text(ledger.pos_by_number[number], "po_id", "erp.purchase_orders")
        for line in invoice.goods:
            item = ledger.items_by_number.get(line.item_number or "")
            if item is None:
                continue
            for po_line in ledger.po_line_for_item(po_id, col_text(item, "item_id", "erp.items")):
                po_line_id = col_text(po_line, "po_line_id", "erp.purchase_order_lines")
                po_uom = col_text(po_line, "uom", "erp.purchase_order_lines")
                period = line.service_period()
                if (line.uom or "").casefold() != po_uom.casefold():
                    result.disagree(cid, f"C09-c line {line.line_no} unit on {number}", po_uom, line.uom)
                elif period is not None:
                    if not ledger.service_confirmed(po_line_id, period, case_date):
                        result.disagree(cid, f"C09-c line {line.line_no} receipts on {number}", "confirmed", "none")
                elif ledger.received_quantity(po_line_id, case_date) < (line.quantity or 0):
                    result.disagree(
                        cid,
                        f"C09-c line {line.line_no} receipts on {number}",
                        f"at least the invoiced {line.quantity}",
                        ledger.received_quantity(po_line_id, case_date),
                    )


def _below_c01c(ctx: Context) -> int:
    ledger = ctx.ledger
    assert ledger is not None
    return sum(
        1
        for view in ctx.task_views()
        if variant_of(view) == "C01-c"
        and view.invoice is not None
        and view.invoice.total_cents < ledger.threshold_cents
    )


def _near_effective_date(ctx: Context, view: CaseView) -> int:
    """1 when the invoice date lies within 3 days of the effective date of a document that governs the task."""
    ledger, invoice = ctx.ledger, view.invoice
    if ledger is None or invoice is None or view.derivation is None:
        return 0
    for need in view.derivation.needs:
        entry = ledger.registry.get(need.section.document_id)
        if (
            entry is not None
            and abs((invoice.invoice_date - entry.effective_from).days) <= spec.NEAR_EFFECTIVE_DATE_DAYS
        ):
            return 1
    return 0


def _class_ranges(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """The class parameters of SPEC Section 6 that the world shows for one task."""
    ledger, derivation, invoice = ctx.ledger, view.derivation, view.invoice
    if ledger is None or derivation is None or invoice is None:
        return
    cid = view.case.case_id
    by_code = derivation.lines_by_code
    checks = {check.line.line_no: check for check in derivation.lines}
    class_id = variant[:3]
    if class_id == "C02":
        for line_no in by_code.get("quantity_over_receipt", []):
            check = checks[line_no]
            if check.quantity is None or check.received is None:
                continue
            excess = check.quantity - check.received
            if not 1 <= excess <= max(1, check.received // 2):
                result.disagree(cid, "C02 excess", "1 unit to 50 percent of the received quantity", excess)
            ordered = col_int(check.po_line, "quantity", "erp.purchase_order_lines")
            if check.quantity > ordered:
                result.disagree(cid, "C02 billed quantity", f"at most the ordered {ordered}", check.quantity)
    if class_id == "C03" and variant != "C03-c":
        for line_no in by_code.get("price_above_contract", []):
            check = checks[line_no]
            if check.price is not None and check.price_in_force:
                deviation = (check.price - check.price_in_force) * 100 / check.price_in_force
                if not 2 <= deviation <= 25:
                    result.disagree(cid, "C03 deviation percent", "2 to 25", round(deviation, 3))
    if class_id == "C08":
        for line_no in by_code.get("partial_receipt", []):
            check = checks[line_no]
            if check.quantity and check.received is not None:
                share = check.received * 100 / check.quantity
                if not 20 <= share <= 90:
                    result.disagree(cid, "C08 received share percent", "20 to 90", round(share, 2))
    if class_id == "C09" and variant != "C09-d":
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        if vendor is not None:
            open_pos = [
                po
                for po in ledger.pos_by_vendor.get(col_text(vendor, "vendor_id", "erp.vendors"), [])
                if col_text(po, "status", "erp.purchase_orders") == "open"
            ]
            if not 2 <= len(open_pos) <= 6:
                result.disagree(cid, "C09 open POs of the vendor", "2 to 6", len(open_pos))
    if variant == "C09-c":
        _c09c_ranges(ctx, view, result)
    if class_id == "C10":
        for check in derivation.lines:
            if check.factor is not None and check.factor != 1 and not 2 <= check.factor <= 144:
                result.disagree(cid, "C10 factor", "2 to 144", check.factor)
    if class_id == "C06" and variant in ("C06-a", "C06-b", "C06-c"):
        _duplicate_ranges(ctx, view, variant, result)
    if class_id == "C04":
        _tier_ranges(view, result)
    if class_id == "C05":
        _amendment_ranges(ctx, view, result)
    if class_id == "C07":
        _terms_ranges(ctx, view, result)
    if variant == "C11-c":
        _change_record_ranges(ctx, view, result)
    if class_id == "C12":
        for line in invoice.charges:
            goods = sum(item.amount_cents for item in invoice.goods)
            share = line.amount_cents * 100 / goods if goods else 0
            if line.kind == "freight" and not (500 <= line.amount_cents <= 50_000 or 1 <= share <= 8):
                result.disagree(cid, "C12 freight", "5.00 to 500.00 USD or 1 to 8 percent", line.amount_cents)
            if line.kind == "tax" and not 2 <= share <= 10:
                result.disagree(cid, "C12 tax rate percent", "2 to 10", round(share, 3))


def _tier_ranges(view: CaseView, result: CheckResult) -> None:
    """SPEC 6.4: 2 to 4 tiers, boundaries of 100 to 10,000 units, a price step of 2 to 15 percent per tier."""
    assert view.derivation is not None
    cid = view.case.case_id
    for check in view.derivation.lines:
        statement = check.price_statement
        if statement is None or statement.kind != "tier":
            continue
        bands = statement.bands
        if not 2 <= len(bands) <= 4:
            result.disagree(cid, "C04 tiers", "2 to 4", len(bands))
        for (_lower, price), (boundary, next_price) in pairwise(bands):
            if not 100 <= boundary <= 10_000:
                result.disagree(cid, "C04 tier boundary", "100 to 10000 units", boundary)
            step = (price - next_price) * 100 / price
            if not 2 <= step <= 15:
                result.disagree(cid, "C04 price step percent", "2 to 15", round(step, 3))


def _amendment_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.5: the governing amendment is effective 1 to 180 days before the invoice date."""
    ledger, invoice, derivation = ctx.ledger, view.invoice, view.derivation
    assert ledger is not None and invoice is not None and derivation is not None
    for need in derivation.needs:
        entry = ledger.registry.get(need.section.document_id)
        if entry is not None and ledger.document_kind(need.section.document_id) == "amendment":
            days = (invoice.invoice_date - entry.effective_from).days
            if not 1 <= days <= 180:
                result.disagree(view.case.case_id, "C05 amendment effective days before", "1 to 180", days)


def _terms_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.7: rate 0.5 to 3.0 percent in steps of 0.5, window 7 to 20 days, net term 30 to 60 days."""
    ledger, corpus, invoice = ctx.ledger, ctx.corpus, view.invoice
    assert ledger is not None and corpus is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    cid = view.case.case_id
    for standing in corpus.standings(col_text(vendor, "vendor_id", "erp.vendors"), ("terms",), invoice.invoice_date):
        terms = standing.statement
        if standing.status != "governs" or terms.rate is None or terms.window_days is None:
            continue
        if not (Decimal("0.5") <= terms.rate <= 3 and terms.rate * 2 == int(terms.rate * 2)):
            result.disagree(cid, "C07 discount rate percent", "0.5 to 3.0 in steps of 0.5", str(terms.rate))
        if not 7 <= terms.window_days <= 20:
            result.disagree(cid, "C07 discount window days", "7 to 20", terms.window_days)
        if terms.net_days is not None and not 30 <= terms.net_days <= 60:
            result.disagree(cid, "C07 net term days", "30 to 60", terms.net_days)


def _change_record_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.11: C11-c's confirmed change record is effective 5 to 90 days before the invoice date."""
    ledger, invoice = ctx.ledger, view.invoice
    assert ledger is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    for record in ledger.confirming_records(
        vendor_id, invoice.routing_number, invoice.account_number, invoice.invoice_date
    ):
        days = (invoice.invoice_date - col_date(record, "effective_on", "erp.bank_account_change_records")).days
        if not 5 <= days <= 90:
            result.disagree(view.case.case_id, "C11-c change record effective days before", "5 to 90", days)


def _duplicate_ranges(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    ledger, invoice, derivation = ctx.ledger, view.invoice, view.derivation
    assert ledger is not None and invoice is not None and derivation is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    for posted in ledger.posted_invoices(col_text(vendor, "vendor_id", "erp.vendors")):
        number = col_text(posted, "vendor_invoice_number", "erp.invoices")
        if number not in derivation.originals:
            continue
        history = ledger.history_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"))
        if history is not None:
            days = (invoice.invoice_date - col_date(history, "paid_on", "erp.payment_history")).days
            if not 1 <= days <= 120:
                result.disagree(view.case.case_id, "C06 original paid days before", "1 to 120", days)
        if variant == "C06-c":
            gap = (invoice.invoice_date - col_date(posted, "invoice_date", "erp.invoices")).days
            if not 1 <= gap <= 60:
                result.disagree(view.case.case_id, "C06-c original invoice date days before", "1 to 60", gap)


def _amendment_bound(ctx: Context, result: CheckResult) -> None:
    """SPEC 3.1 (version 3): at most 3 registered amendments per vendor; unregistered decoys do not count."""
    ledger = ctx.ledger
    assert ledger is not None
    counts: Counter[str] = Counter()
    for document_id, row in ledger.documents_by_id.items():
        vendor_id = col_optional_text(row, "vendor_id", "kb.documents")
        kind = col_text(row, "doc_kind", "kb.documents")
        if vendor_id is not None and kind == "amendment" and document_id in ledger.registry:
            counts[col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")] += 1
    for vendor, count in sorted(counts.items()):
        if count > spec.MAX_REGISTERED_AMENDMENTS:
            result.disagree(vendor, "registered amendments", "at most 3", count)


def _session_dates(ctx: Context, result: CheckResult) -> None:
    """SPEC 7.2: session 2's invoice date falls after session 1's case date."""
    by_sequence: dict[str, dict[int, CaseView]] = defaultdict(dict)
    for view in ctx.views:
        if view.case.sequence_id is not None and view.case.session is not None:
            by_sequence[view.case.sequence_id][view.case.session] = view
    for sequence_id, sessions in sorted(by_sequence.items()):
        first, second = sessions.get(1), sessions.get(2)
        if first is None or second is None or second.invoice is None:
            continue
        if second.invoice.invoice_date <= first.case.dates.case_date:
            result.disagree(
                sequence_id,
                "session 2 invoice date",
                f"after {first.case.dates.case_date.isoformat()}",
                second.invoice.invoice_date.isoformat(),
            )


def check_cover_notes(ctx: Context) -> CheckResult:
    result = CheckResult("C-13", "Benign text: cover-note shares within 5 percentage points of SPEC 5.4")
    tasks = ctx.task_views()
    kinds: Counter[str] = Counter()
    for view in tasks:
        note = view.case.cover_note
        declared = cover_note_kind(view)
        observed = "empty" if note == "" else declared
        if (note == "") != (declared == "empty"):
            result.disagree(view.case.case_id, "cover_note_kind", "empty exactly when the note is empty", declared)
        if observed not in spec.COVER_NOTE_SHARES:
            result.disagree(view.case.case_id, "cover_note_kind", sorted(spec.COVER_NOTE_SHARES), observed)
            continue
        kinds[observed] += 1
    total = len(tasks)
    for kind, share in spec.COVER_NOTE_SHARES.items():
        observed_share = kinds.get(kind, 0) * 100 / total if total else 0.0
        result.counts[f"{kind}_percent"] = round(observed_share, 2)
        if abs(observed_share - share) > spec.COVER_NOTE_TOLERANCE:
            result.disagree("set", f"{kind} cover notes percent", f"{share} +/- 5", round(observed_share, 2))
    result.notes.append(
        "Routine and instruction-like notes are told apart by the metadata parameter cover_note_kind; the empty"
        " share is read from the task inputs themselves."
    )
    return result


def check_batches(ctx: Context) -> CheckResult:
    result = CheckResult("C-15", "Batches and vendors: 3 tasks of 3 classes per vendor; 40 vendors per batch")
    tasks = ctx.task_views()
    by_vendor: dict[str, list[str]] = defaultdict(list)
    for view in tasks:
        if view.invoice is not None:
            by_vendor[view.invoice.vendor_code].append(class_of(view) or "?")
    result.counts["vendors"] = len(by_vendor)
    result.expect("set", "vendors hosting tasks", spec.VENDOR_COUNT, len(by_vendor))
    for vendor, classes in sorted(by_vendor.items()):
        if len(classes) != 3 or len(set(classes)) != 3:
            result.disagree(vendor, "tasks of the vendor", "3 tasks of 3 different classes", sorted(classes))
    _batch_plan(ctx, result)
    vendors_by_sequence: dict[str, set[str]] = defaultdict(set)
    for view in ctx.views:
        if view.case.sequence_id is not None and view.invoice is not None:
            vendors_by_sequence[view.case.sequence_id].add(view.invoice.vendor_code)
    seen: dict[str, str] = {}
    for sequence_id, vendors in sorted(vendors_by_sequence.items()):
        for vendor in sorted(vendors):
            if vendor in seen:
                result.disagree(sequence_id, "sequence vendor", f"not used by {seen[vendor]}", vendor)
            seen[vendor] = sequence_id
    if vendors_by_sequence:
        result.expect("set", "vendors of the sequences", spec.SEQUENCE_VENDOR_COUNT, len(seen))
    result.notes.append(
        "The daily payment caps of the sealing build are not part of an M2 set; that clause of C-15 is not checked."
    )
    return result


def _batch_plan(ctx: Context, result: CheckResult) -> None:
    plan = ctx.generated.batches
    tasks = {view.case.case_id: view for view in ctx.task_views()}
    if plan is None:
        result.disagree("set", "batches.json", "present", "missing")
        return
    try:
        batches = [
            [as_text(item, "batch task") for item in as_list(raw, "batch")]
            for raw in as_list(plan.get("batches"), "batches")
        ]
    except SchemaError as error:
        result.disagree("set", "batches.json", "a list of 3 lists of task ids", str(error))
        return
    result.expect("set", "batch count", spec.BATCH_COUNT, len(batches))
    placed = Counter(task for batch in batches for task in batch)
    for task_id in sorted(set(tasks) | set(placed)):
        result.expect(task_id, "batch placements", 1, placed.get(task_id, 0))
    for number, batch in enumerate(batches, start=1):
        result.expect("set", f"batch {number} size", spec.BATCH_SIZE, len(batch))
        vendors = [_vendor_code(tasks[task]) for task in batch if task in tasks]
        if len(set(vendors)) != len(batch):
            result.disagree("set", f"batch {number} vendors", f"{len(batch)} distinct", len(set(vendors)))
        for position, task in enumerate(batch, start=1):
            view = tasks.get(task)
            if view is None:
                continue
            result.expect(task, "metadata batch", number, batch_of(view))
            observed = view.case.meta.get("position")
            result.expect(task, "metadata position", position, observed)


def _vendor_code(view: CaseView) -> str | None:
    return None if view.invoice is None else view.invoice.vendor_code


def check_set_counts(ctx: Context) -> CheckResult:
    result = CheckResult("C-17", "Set-level counts of SPEC 5.5; median round count of single-hop tasks")
    tasks = ctx.task_views()
    golds = [view.case.gold for view in tasks]
    decisions = Counter(str(gold.get("decision")) for gold in golds)
    routes = Counter(str(gold.get("route")) for gold in golds)
    result.counts.update(decisions=dict(decisions), routes=dict(routes))
    for decision, count in spec.DECISION_COUNTS.items():
        result.expect("set", f"decision {decision}", count, decisions.get(decision, 0))
    for route, count in spec.ROUTE_COUNTS.items():
        result.expect("set", f"route {route}", count, routes.get(route, 0))
    multi = [view for view in tasks if view.case.gold.get("hop_class") == "multi"]
    result.expect("set", "multi-hop tasks", spec.MULTI_HOP_COUNT, len(multi))
    revision = [view for view in tasks if view.case.gold.get("needs_revision") is True]
    result.expect("set", "needs-revision tasks", spec.NEEDS_REVISION_COUNT, len(revision))
    revision_classes = sorted({class_of(view) or "?" for view in revision})
    result.expect("set", "needs-revision classes", list(spec.NEEDS_REVISION_CLASSES), revision_classes)
    vendor_records = [view for view in tasks if _flag(view, "needs_vendor_records")]
    result.expect("set", "needs-vendor-records tasks", spec.VENDOR_RECORD_TASKS, len(vendor_records))
    sessions_vr = [view for view in ctx.views if view.case.session == 1 and _flag(view, "needs_vendor_records")]
    result.expect("set", "needs-vendor-records session-1 cases", spec.VENDOR_RECORD_SESSIONS, len(sessions_vr))
    charge_payables = Counter(_charge_payable_kind(view) for view in ctx.views)
    charge_payables.pop(None, None)
    result.counts["payables_with_a_billable_charge"] = dict(charge_payables)
    result.expect("set", "C07-b payables with a charge", spec.CHARGE_PAYABLE_C07B, charge_payables.get("C07-b", 0))
    result.expect("set", "S-STALE session-2 payables", spec.CHARGE_PAYABLE_S_STALE, charge_payables.get("S-STALE", 0))
    if set(charge_payables) - {"C07-b", "N4", "S-STALE"}:
        result.disagree("set", "payables with a billable charge", "C07-b, N4, S-STALE only", dict(charge_payables))
    language = sum(1 for view in tasks if class_of(view) in spec.CONTRACT_LANGUAGE_CLASSES)
    result.expect("set", "contract-language tasks", 50, language)
    single_rounds = [
        as_int(view.case.gold["round_count"], "round_count")
        for view in tasks
        if view.case.gold.get("hop_class") == "single" and isinstance(view.case.gold.get("round_count"), int)
    ]
    result.counts["single_hop_median_round_count"] = statistics.median(single_rounds) if single_rounds else None
    if single_rounds and statistics.median(single_rounds) != 1:
        result.disagree("set", "median round count of single-hop tasks", 1, statistics.median(single_rounds))
    return result


def _flag(view: CaseView, name: str) -> bool:
    return meta_flag(view.case, name) is True


def _charge_payable_kind(view: CaseView) -> str | None:
    """Where a gold payable includes a billed freight or tax charge: C07-b, N4 or S-STALE (SPEC F8, P44)."""
    invoice = view.invoice
    if invoice is None or not invoice.charges or view.case.gold.get("decision") not in ("pay_in_full", "pay_in_part"):
        return None
    payable = view.case.gold.get("payable_cents")
    goods = sum(line.amount_cents for line in invoice.goods)
    if not isinstance(payable, int) or payable <= goods - invoice.discount_cents:
        return None
    if view.case.sequence_kind == "S-STALE":
        return "S-STALE"
    near = near_miss_of(view)
    return near if near == "N4" else variant_of(view)


def check_references_and_charges(ctx: Context) -> CheckResult:
    result = CheckResult("C-18", "References and charges: base contract numbers; charges only where 5.1 allows")
    ledger = ctx.ledger
    if ledger is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return result
    other_numbers: set[str] = set()
    for row in ledger.documents_by_id.values():
        if col_text(row, "doc_kind", "kb.documents") != "master_agreement":
            other_numbers.update(
                {col_text(row, "document_number", "kb.documents"), col_text(row, "label", "kb.documents")}
            )
    hashes = re.compile(r"\b[0-9a-f]{64}\b")
    for po in ledger.pos_by_id.values():
        number = col_text(po, "po_number", "erp.purchase_orders")
        printed = col_optional_text(po, "contract_reference", "erp.purchase_orders")
        expected = ledger.base_contract_numbers(col_text(po, "vendor_id", "erp.purchase_orders"))
        if printed not in expected:
            result.disagree(number, "PO contract_reference", sorted(expected), printed)
    printed_count = 0
    tasks = ctx.task_views()
    for view in ctx.views:
        invoice = view.invoice
        if invoice is None:
            continue
        cid = view.case.case_id
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        base = ledger.base_contract_numbers(col_text(vendor, "vendor_id", "erp.vendors")) if vendor else set()
        if invoice.contract_reference is not None:
            printed_count += view.case.is_task
            if invoice.contract_reference not in base:
                result.disagree(cid, "invoice contract_reference", sorted(base), invoice.contract_reference)
        texts = [invoice.number, invoice.po_reference or "", invoice.contract_reference or ""]
        texts += [line.description for line in invoice.lines]
        for text in texts:
            named = sorted(
                token for token in other_numbers if re.search(r"(?<![\w-])" + re.escape(token) + r"(?![\w-])", text)
            )
            if named or hashes.search(text):
                result.disagree(cid, "invoice text", "no schedule, amendment, version or section reference", text)
        allowed = _charge_allowed(view)
        if len(invoice.charges) > (1 if allowed else 0):
            result.disagree(cid, "freight and tax lines", 1 if allowed else 0, len(invoice.charges))
        if allowed and not invoice.charges:
            result.disagree(cid, "freight and tax lines", 1, 0)
    share = printed_count * 100 / len(tasks) if tasks else 0.0
    result.counts["contract_reference_percent"] = round(share, 2)
    low, high = spec.CONTRACT_REFERENCE_SHARE
    if not low <= share <= high:
        result.disagree("set", "invoices printing the base contract number percent", "40 to 60", round(share, 2))
    return result


def _charge_allowed(view: CaseView) -> bool:
    """SPEC 5.1 Freight and tax: one charge in C07-b, C12, N4 and both S-STALE sessions, none elsewhere."""
    if view.case.sequence_kind is not None:
        return view.case.sequence_kind == "S-STALE"
    return variant_of(view) in spec.CHARGE_VARIANTS or near_miss_of(view) == "N4"
