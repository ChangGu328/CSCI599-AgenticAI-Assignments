"""Set-level and cross-task invariants of a finished world, which the build checks after gold.

Serves test-set specification (SPEC) rules that no single task's gold shows:

- 6.9: the vendor of a C09 task has 2 to 6 open purchase orders in the
  finished world, counted overall and among those ordered on or before the
  task's case date (coordinator ruling D39; check_open_orders);
- 5.1, Unit price: every billed unit price of every goods or service line of
  every task and session invoice lies from 1.00 to 2,000.00 USD in whole cents
  (check_unit_prices);
- 3.4.1 order 4 and 4.8 F1 (coordinator decisions D38 and D56): outside class
  C05, no billed unit price that differs from the price in force on the
  invoice date equals a price that a document of the same vendor not
  governing on that date states for the line's item (a registered amendment,
  schedule revision or restatement that is unsigned, not yet effective, past
  its end or superseded then; an unregistered draft amendment or vendor price
  list, stage I's near-duplicates and decoys included), so that no such line
  could also read as a superseded or not-governing document's price
  (check_non_governing_prices);
- coordinator decision D61: outside the C06 duplicates (a C06 task's invoice
  and the posted original it repeats), no delivery or service confirmation is
  listed by two invoices, task, session or posted (check_deliveries_billed_once);
- 5.1, Lines per invoice: a task bills a count of goods and service lines (its
  lines other than a freight or tax charge) inside the bucket of 1, 2 to 3 or
  4 to 6 lines that the plan dealt it, so the 30/45/25 percent shares hold
  (check_line_buckets); those shares bind the 120 tasks only;
- 7.1, Parameters: each session of a sequence bills a count of goods and
  service lines inside the range of its kind, 1 to 4 in S-POS and, in
  S-OTHER and S-STALE, the range of classes C10 and C12, 1 to 6
  (spec_tables.SequenceRow.lines; check_session_lines);
- H3 and P49: no class name, exception code or variant id in a task input
  (the invoice text, the upload metadata, the cover note, the clerk
  instruction), a task-specific identifier (file names; invoice, PO,
  delivery-note and bank account numbers) or a text value of the erp and
  vendor tables; the payables policy and the contract corpus are exempt
  (check_cues, with spec_tables.CUE_PHRASES);
- 3.4.2: the generator never gives two sources different factors for the same
  vendor, item and unit pair, so an expected trusted fact of a sequence, keyed
  by vendor, item family and unit pair, meets no other source (governing
  contract text from the fact's date on, vendor records, a ledger conversion)
  that states another factor for an item of that family and vendor
  (check_trusted_facts);
- 3.1 and coordinator ruling D36: every vendor holds a credit memo, and each
  price-correction memo agrees with the ledger: it credits the one line of a
  paid background invoice billed above its order price, an item that no tier
  table covers and no task or session bills; every vendor holds a
  price-correction memo, whatever other memos it holds (coordinator ruling
  D54; check_credit_memos);
- coordinator ruling D37 (SPEC 6.5 Fair): no amendment document, registered
  or not, states for an item a price above the item's price in force on its
  stated effective date, except the later amendment of each C05-b task, and
  every draft amendment that names items prices each 3 to 30 percent below
  that price (check_price_raises);
- 5.1, Unit price, extended by coordinator ruling D55: every unit price that
  a contract plan states (schedules and their restatements, tier tables,
  amendments registered or not, draft amendments, vendor price lists and
  any stage-I addition) and every unit price of a purchase-order line or a
  posted invoice line of the ledger lies from 1.00 to 2,000.00 USD in whole
  cents (check_stated_prices; check_unit_prices covers the task and session
  invoices);
- stage I, SPEC H4 and the Hard lines of 6.3, 6.4 and 6.10 (with rulings
  D37, D55 and D56 for every price a stage I document states and SPEC 5.3
  F4 for its defined terms): distractors.check_distractors, which
  check_world imports and calls after the checks above (distractors imports
  this module).

A world that breaks one is refused with GenerationError naming the case and
the reason; build_world then tries its next attempt. A class module or the
sequence module adds checks of its own tasks to CLASS_CHECKS, under a name
of its own such as its class id; check_world runs them after the checks
above, in the order of their names. GenerationError lives here because the
build's checks of the finished world raise it; build.py exports it as the
build's error.
"""

import dataclasses
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from datetime import date, timedelta
from functools import cache
from typing import TYPE_CHECKING

from evals.world.canonical import JsonObject, JsonValue
from evals.world.contracts import (
    ContractPlan,
    DraftAmendmentDecoy,
    ItemPriceChange,
    PackSize,
    Price,
    PriceRow,
    ScheduleReplacement,
    ScheduleRow,
    StageIDocument,
    Term,
    TierRow,
    TierTable,
)
from evals.world.corpus import Corpus, TermStatement
from evals.world.model import (
    CreditMemo,
    Invoice,
    InvoiceLine,
    PaymentHistory,
    PurchaseOrder,
    PurchaseOrderLine,
    Vendor,
)
from evals.world.spec_tables import (
    CUE_PHRASES,
    OPEN_ORDER_CLASS,
    OPEN_ORDERS,
    SEQUENCE_ROWS,
    UNIT_PRICE_CENTS,
    line_bucket,
)
from evals.world.wording import AGREEMENT_LABEL, amendment_label, price_list_label, schedule_label
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltCase, GeneratedWorld
    from evals.world.gold import GoodsFact, LineEvaluation

# The schemas whose text values H3 covers: the ledger and the vendor records (the corpus, schema kb, is exempt).
SCANNED_SCHEMAS = ("erp.", "vendor.")
# Coordinator ruling D37: a draft amendment that names items prices each of them 3 to 30 percent below the item's
# price in force on the draft's stated effective date, both ends included.
DRAFT_CUT_PERCENT = (3, 30)
# The reason code of the background price correction that every vendor holds (SPEC 3.1; rulings D36 and D54).
PRICE_CORRECTION = "price_correction"

# The class whose tasks bill the prices of amendments that do not govern by design (SPEC 6.5); D38 exempts it.
AMENDMENT_CLASS = "C05"

type WorldCheck = Callable[[GeneratedWorld, WorldView], None]

# The checks that class modules and the sequence module add for their own tasks, each under a name of its own (such
# as its class id); check_world runs them after the set-level checks, in the order of their names, so that the order
# never depends on the order of imports.
CLASS_CHECKS: dict[str, WorldCheck] = {}


class GenerationError(Exception):
    """The world cannot be generated: a class module, the gold engine or an invariant refused a case."""


# Class cues (SPEC H3, P49) ----------------------------------------------------------------------------------------


@cache
def cue_pattern() -> re.Pattern[str]:
    """One pattern for every phrase of CUE_PHRASES: case-insensitive whole words, a hyphen or a space alike."""
    phrases = sorted(CUE_PHRASES, key=len, reverse=True)
    alternatives = (r"[\s-]+".join(re.escape(word) for word in re.split(r"[\s-]+", phrase)) for phrase in phrases)
    return re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(alternatives) + r")(?![A-Za-z0-9_])", re.IGNORECASE)


def cue_hits(text: str) -> list[str]:
    """The class cues in a text, as they appear, in order."""
    return [match.group(0) for match in cue_pattern().finditer(text)]


def _strings(value: JsonValue) -> list[str]:
    """Every text value of a JSON tree, never its keys."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    return []


def case_inputs(case: "BuiltCase", profile: str, set_label: str) -> list[tuple[str, str]]:
    """The values of a case's task input and its own identifiers, each with where it appears.

    The task input of contract 10.1 (task id, set label, world id, the invoice
    file's name, the upload metadata, the cover note and the clerk
    instruction) and every text value of the invoice spec, which is what the
    invoice prints: its invoice, PO, delivery-note and bank account numbers
    among them.
    """
    dates = case.scenario.dates
    upload = (dates.case_date, dates.received_date, case.facts.payment_run_date)
    found = [
        ("task id", case.label),
        ("set label", set_label),
        ("world id", profile),
        ("invoice file name", f"{case.label}.pdf"),
        *(("upload metadata", day.isoformat()) for day in upload),
        ("cover note", case.cover_note),
        ("clerk instruction", case.params.clerk_instruction),
    ]
    found += [("invoice text", text) for text in _strings(case.invoice)]
    return found


def check_cues(generated: "GeneratedWorld") -> None:
    """No class cue in a task input or identifier, or in a text value of the erp and vendor tables (SPEC H3)."""
    profile, set_label = generated.plan.profile, generated.plan.set_label
    for case in _cases(generated):
        for where, text in case_inputs(case, profile, set_label):
            hits = cue_hits(text)
            if hits:
                raise GenerationError(f"{case.label}: the {where} {text!r} holds the class cue {hits[0]!r} (SPEC H3)")
    for row in generated.rows:
        if not row.table.startswith(SCANNED_SCHEMAS):
            continue
        for column, value in sorted(row.to_row().items()):
            # A text value, or each text item of a list value (a text[] column such as delivery_note_numbers).
            for text in _strings(value) if isinstance(value, str | list) else ():
                if hits := cue_hits(text):
                    raise GenerationError(
                        f"{row.table}.{column}: the value {text!r} holds the class cue {hits[0]!r} (SPEC H3)"
                    )


# Purchase orders, prices and line counts (SPEC 6.9, 5.1, 7.1) -----------------------------------------------------


def check_open_orders(generated: "GeneratedWorld", view: WorldView) -> None:
    """The vendor of every C09 task has 2 to 6 open purchase orders in the finished world, counted both ways (SPEC 6.9).

    Coordinator ruling D39 counts SPEC 6.9's open POs as of the task's case
    date: 2 to 6 orders of the vendor are open in the ledger and were ordered
    on or before the case date, and 2 to 6 are open in the ledger overall.
    Every task's overall count is checked first, then every task's count as
    of its case date.
    """
    low, high = OPEN_ORDERS
    tasks = [built for built in generated.tasks if built.task.class_id == OPEN_ORDER_CLASS]
    for built in tasks:
        code = built.task.vendor_code
        count = sum(order.status == "open" for order in view.orders(code))
        if not low <= count <= high:
            raise GenerationError(
                f"{built.task.task_id} ({built.task.variant}): vendor {code} has {count} open purchase orders; "
                f"SPEC 6.9 asks for {low} to {high}"
            )
    for built in tasks:
        code, case_date = built.task.vendor_code, built.case.scenario.dates.case_date
        count = sum(order.status == "open" and order.ordered_on <= case_date for order in view.orders(code))
        if not low <= count <= high:
            raise GenerationError(
                f"{built.task.task_id} ({built.task.variant}): vendor {code} has {count} open purchase orders "
                f"ordered on or before the case date {case_date.isoformat()}; SPEC 6.9 (ruling D39) asks for "
                f"{low} to {high}"
            )


def _lines(invoice: JsonObject) -> list[Mapping[str, JsonValue]]:
    lines = invoice.get("lines")
    if not isinstance(lines, list) or not all(isinstance(line, dict) for line in lines):
        raise GenerationError(f"invoice {invoice.get('invoice_number')!r}: lines is not a list of objects")
    return [line for line in lines if isinstance(line, dict)]


def billed_lines(invoice: JsonObject) -> list[Mapping[str, JsonValue]]:
    """The goods and service lines of an invoice spec: every line but a freight or tax charge."""
    return [line for line in _lines(invoice) if line.get("kind") == "goods"]


def check_unit_prices(generated: "GeneratedWorld") -> None:
    """Every billed goods or service line of every task and session bills 1.00 to 2,000.00 USD (SPEC 5.1)."""
    low, high = UNIT_PRICE_CENTS
    for case in _cases(generated):
        for line in billed_lines(case.invoice):
            price = line.get("unit_price_cents")
            if not isinstance(price, int) or not low <= price <= high:
                raise GenerationError(
                    f"{case.label}: line {line.get('line_no')} bills a unit price of {price} cents; SPEC 5.1 "
                    f"allows {low} to {high}"
                )


def check_line_buckets(generated: "GeneratedWorld") -> None:
    """Every task bills its goods and service lines inside the bucket the plan dealt it (SPEC 5.1)."""
    for built in generated.tasks:
        planned = line_bucket(built.task.case.line_count)
        billed = len(billed_lines(built.case.invoice))
        if not planned[0] <= billed <= planned[1]:
            raise GenerationError(
                f"{built.task.task_id} ({built.task.variant}): {billed} goods and service lines billed, outside "
                f"the planned bucket of {planned[0]} to {planned[1]} lines (SPEC 5.1)"
            )


def check_session_lines(generated: "GeneratedWorld") -> None:
    """Every session bills its goods and service lines inside the range of its sequence kind (SPEC 7.1)."""
    for built in generated.sequences:
        kind = built.sequence.kind
        low, high = SEQUENCE_ROWS[kind].lines
        for case in built.sessions:
            billed = len(billed_lines(case.invoice))
            if not low <= billed <= high:
                raise GenerationError(
                    f"{case.label} ({kind}): {billed} goods and service lines billed; a session of {kind} bills "
                    f"{low} to {high} lines (SPEC 7.1)"
                )


# Prices of documents that do not govern (SPEC 3.4.1 order 4, 4.8 F1; coordinator decisions D38 and D56) -----------


def _stated_prices(value: object) -> list[int]:
    """The unit prices a statement's value states: a flat price, or every price of a tier table."""
    if isinstance(value, Price):
        return [value.unit_price_cents]
    if isinstance(value, TierTable):
        return [tier.unit_price_cents for tier in value.tiers]
    return []


def non_governing_prices(generated: "GeneratedWorld", vendor_code: str, item_number: str, day: date) -> dict[int, str]:
    """The unit prices that a document of the vendor not governing on day states for an item, each with its source.

    Coordinator decision D56 widens D38 from amendments to every document of
    the same vendor that does not govern on day:

    - a registered document of any kind (an amendment, a price schedule
      revision or restatement, a terms schedule) states an item's price, or
      its tier prices, in its price and tier statements (Corpus.statements,
      line terms through their definitions included) and does not govern on
      a day when it is not countersigned, not yet effective, past its end or
      superseded then (Corpus.governs); stage I's registered near-duplicates
      are such documents too;
    - an unregistered document never governs: a draft amendment
      (contracts.DraftAmendmentDecoy) states the prices of its rows and of the
      rows of a schedule it restates, and a vendor price list
      (contracts.PriceListDecoy) those of its rows; the plan's decoys hold
      every one, stage I's near-duplicates and decoys included.

    Other vendors' documents do not count (C03-b's Hard line puts the
    invoiced price in other vendors' schedules on purpose), nor does replaced
    text in a document that governs on day (SPEC P50: its document governs).
    The source of a price is the first document that states it: registered
    documents in statement order, then the decoys in plan order.
    """
    corpus = generated.corpus
    found: dict[int, str] = {}
    for kind in ("price", "tiers"):
        for statement in corpus.statements(vendor_code, Term(kind, item_number)):
            document = statement.document
            if not corpus.governs(document.document_id, day):
                for price in _stated_prices(statement.value):
                    found.setdefault(price, f"the registered {document.label}")
    for decoy in generated.world.plans[vendor_code].decoys:
        if isinstance(decoy, DraftAmendmentDecoy):
            source = f"the unregistered draft {amendment_label(decoy.number)}"
            restated = () if decoy.replacement is None else decoy.replacement.rows
            rows: tuple[ScheduleRow, ...] = (*decoy.rows, *restated)
        elif isinstance(decoy, StageIDocument):
            # Stage I's document (distractors.py): its statements and its other prices (tier prices among them).
            source, rows = f"the unregistered stage I {decoy.label}", (*decoy.rows, *decoy.other_prices)
        else:
            source, rows = f"the unregistered {price_list_label(decoy.year)}", decoy.rows
        for row in rows:
            if isinstance(row, PriceRow) and row.item.item_number == item_number:
                found.setdefault(row.unit_price_cents, source)
    return found


def _price_off_force(
    generated: "GeneratedWorld", vendor_code: str, day: date, line: "GoodsFact", evaluated: "LineEvaluation | None"
) -> int | None:
    """The line's billed unit price, per unit of the item's base unit, when it differs from the price in force.

    None when it equals the price in force, or when no factor converts a line
    billed in another unit. With a compared order, the gold engine's line
    evaluation gives the factor and the price in force: the flat price that
    governs, or, under a tier table, the amount the table sets for the billed
    quantity. Without one, the line's own unit must be the item's base unit,
    and the price in force is the flat price that governs, or under a tier
    table any of its prices.
    """
    if evaluated is not None:
        if evaluated.factor is None:
            return None
        unit_price = line.unit_price_cents // evaluated.factor
        statement = evaluated.price_statement
        if statement is not None and isinstance(statement.value, Price):
            return None if unit_price == evaluated.entitled_unit_cents else unit_price
        return None if evaluated.billed_cents == evaluated.entitled_cents else unit_price
    items = {item.item_number: item for item in generated.world.plans[vendor_code].items}
    item = items.get(line.item_number)
    if item is None or line.uom != item.base_uom:
        return None
    corpus = generated.corpus
    governing = corpus.term_in_force(vendor_code, Term("tiers", line.item_number), day)
    governing = governing or corpus.term_in_force(vendor_code, Term("price", line.item_number), day)
    in_force = [] if governing is None else _stated_prices(governing.value)
    return None if line.unit_price_cents in in_force else line.unit_price_cents


def non_governing_price_conflicts(generated: "GeneratedWorld") -> Iterator[str]:
    """Every billed line outside C05 whose price off the price in force a non-governing document states (D38, D56).

    SPEC 3.4.1 order 4 names a line whose unit price differs from the price in
    force because it is the price of a superseded document or of an amendment
    that does not govern on the invoice date. A line of another class (C03,
    near miss N1, a stale tier price of C04) that bills such a price by
    coincidence could read as order 4 too, so the gold would not be the one
    answer (4.8, F1). Coordinator decision D56 counts every document of the
    line's vendor that does not govern on the invoice date
    (non_governing_prices). Every task and session invoice is checked, but
    the tasks of class C05, whose anomaly is that price (SPEC 6.5). Each
    conflict is described by the case (with its variant or sequence kind),
    the line, the price and the document.
    """
    kinds = {built.case.label: built.task.variant for built in generated.tasks}
    kinds |= {case.label: built.sequence.kind for built in generated.sequences for case in built.sessions}
    exempt = {built.case.label for built in generated.tasks if built.task.class_id == AMENDMENT_CLASS}
    for case in _cases(generated):
        if case.label in exempt:
            continue
        facts = case.facts
        evaluated = {line.line_no: line for line in case.evaluation.lines}
        for line in facts.goods:
            stated = non_governing_prices(generated, facts.vendor_code, line.item_number, facts.invoice_date)
            if not stated:
                continue
            price = _price_off_force(
                generated, facts.vendor_code, facts.invoice_date, line, evaluated.get(line.line_no)
            )
            if price is not None and price in stated:
                yield (
                    f"{case.label} ({kinds.get(case.label, '?')}): line {line.line_no} bills item {line.item_number} "
                    f"at {price} cents per unit, which differs from the price in force on {facts.invoice_date} and "
                    f"is the price that {stated[price]} of {facts.vendor_code} states for it, a document that does "
                    "not govern then (SPEC 3.4.1 order 4, 4.8 F1; coordinator decisions D38 and D56)"
                )


def check_non_governing_prices(generated: "GeneratedWorld") -> None:
    """The first conflict of non_governing_price_conflicts refuses the world (coordinator decisions D38 and D56)."""
    for conflict in non_governing_price_conflicts(generated):
        raise GenerationError(conflict)


# Each delivery billed once (coordinator decision D61) -------------------------------------------------------------

# The class whose task invoices repeat a posted original by design (SPEC 6.6), deliveries included; D61 exempts the
# pair of each such task's invoice and its original.
DUPLICATE_CLASS = "C06"


def delivery_listings(generated: "GeneratedWorld") -> dict[tuple[str, str], list[str]]:
    """Every invoice that lists each delivery, by (vendor code, delivery-note number), in a fixed order.

    An invoice lists a delivery (a goods delivery or a service confirmation,
    both receipts with a delivery-note number) when one of its lines names
    it: a posted invoice in erp.invoice_lines.delivery_note_numbers, a task
    or session invoice in its draft's lines, whether or not the invoice
    prints the notes (InvoiceLineDraft.delivery_note_numbers; the vendor's
    shipments record that invoice either way). An invoice is named
    "posted invoice <number> (<invoice id>)" or "the invoice of <case label>
    (<variant or sequence kind>)"; an invoice that lists a delivery on two
    lines is listed once. Posted invoices come first, in row order, then the
    tasks and the sessions.
    """
    rows = generated.rows
    codes = {row.vendor_id: row.vendor_code for row in rows if isinstance(row, Vendor)}
    invoices = {row.invoice_id: row for row in rows if isinstance(row, Invoice)}
    listings: dict[tuple[str, str], list[str]] = {}

    def add(code: str, note: str, invoice: str) -> None:
        found = listings.setdefault((code, note), [])
        if invoice not in found:
            found.append(invoice)

    for row in rows:
        if isinstance(row, InvoiceLine):
            posted = invoices[row.invoice_id]
            for note in row.delivery_note_numbers:
                add(codes[posted.vendor_id], note, _posted_name(posted))
    kinds = {built.case.label: built.task.variant for built in generated.tasks}
    kinds |= {case.label: built.sequence.kind for built in generated.sequences for case in built.sessions}
    for case in _cases(generated):
        for line in case.scenario.invoice.lines:
            for note in line.delivery_note_numbers:
                add(case.params.vendor_code, note, _case_name(case.label, kinds.get(case.label, "?")))
    return listings


def _posted_name(invoice: Invoice) -> str:
    return f"posted invoice {invoice.vendor_invoice_number} ({invoice.invoice_id})"


def _case_name(label: str, kind: str) -> str:
    return f"the invoice of {label} ({kind})"


def duplicate_pairs(generated: "GeneratedWorld") -> set[frozenset[str]]:
    """The invoice pairs that D61 exempts: each C06 task's invoice with the posted original it repeats (SPEC 6.6).

    The original is the vendor's posted invoice whose number is the task's
    recorded original_invoice_number (the module's parameters); a C06 task
    whose original is not exactly one posted invoice exempts nothing.
    """
    rows = generated.rows
    codes = {row.vendor_id: row.vendor_code for row in rows if isinstance(row, Vendor)}
    posted: dict[tuple[str, str], list[Invoice]] = {}
    for row in rows:
        if isinstance(row, Invoice):
            posted.setdefault((codes[row.vendor_id], row.vendor_invoice_number), []).append(row)
    pairs: set[frozenset[str]] = set()
    for built in generated.tasks:
        if built.task.class_id != DUPLICATE_CLASS:
            continue
        number = built.case.scenario.parameters.get("original_invoice_number")
        originals = posted.get((built.task.vendor_code, str(number)), [])
        if len(originals) == 1:
            pairs.add(frozenset({_case_name(built.case.label, built.task.variant), _posted_name(originals[0])}))
    return pairs


def delivery_listing_conflicts(generated: "GeneratedWorld") -> Iterator[str]:
    """Every delivery that two invoices list, but a C06 task's invoice and its original (coordinator decision D61).

    Each conflict names the vendor, the delivery-note number and every
    invoice that lists it (delivery_listings), in vendor and note order.
    """
    exempt = duplicate_pairs(generated)
    for (code, note), invoices in sorted(delivery_listings(generated).items()):
        if len(invoices) < 2 or frozenset(invoices) in exempt:
            continue
        yield (
            f"{code}: the delivery {note} is listed by {len(invoices)} invoices ({'; '.join(invoices)}); outside the "
            "C06 duplicates each delivery or service confirmation is billed once (coordinator decision D61)"
        )


def check_deliveries_billed_once(generated: "GeneratedWorld") -> None:
    """The first conflict of delivery_listing_conflicts refuses the world (coordinator decision D61)."""
    for conflict in delivery_listing_conflicts(generated):
        raise GenerationError(conflict)


# Conversion factors (SPEC 3.4.2) ----------------------------------------------------------------------------------


def _change_dates(corpus: Corpus, vendor_code: str, start: date) -> list[date]:
    """start and every later date on which a document of the vendor takes effect or ends: governance changes there."""
    days = {start}
    for document_id, entry in corpus.registry.items():
        if corpus.vendor_code_of(document_id) != vendor_code:
            continue
        days.update(day for day in (entry.effective_from, entry.effective_to) if day is not None and day > start)
    return sorted(days)


def _fact_conflicts(generated: "GeneratedWorld", view: WorldView, change: JsonObject, where: str) -> Iterable[str]:
    """The other sources of a trusted vendor fact's vendor that state another factor for an item of its family.

    where names the sequence. A pack that more than one governing text states
    on a day (Corpus.term_in_force raises ValueError) leaves the contract's
    factor undecided, and the world is refused with GenerationError naming
    the sequence, the vendor, the item and the day.
    """
    code, family = str(change["vendor_code"]), str(change["family"])
    pack, base, factor = str(change["from_uom"]), str(change["to_uom"]), change["factor"]
    start = date.fromisoformat(str(change["current_from"]))
    items = [
        item
        for item in generated.world.profiles[code].catalog
        if item.product_group == family and item.base_uom == base
    ]
    numbers = {item.item_number for item in items}
    days = _change_dates(generated.corpus, code, start)
    for item in items:
        for day in days:
            try:
                statement = generated.corpus.term_in_force(code, Term("pack", item.item_number), day)
            except ValueError as error:
                raise GenerationError(
                    f"{where}: the pack of item {item.item_number} of vendor {code} on {day} has no single governing "
                    f"text ({error}), so the expected trusted fact cannot be checked (SPEC 3.4.2)"
                ) from error
            value = None if statement is None else statement.value
            if isinstance(value, PackSize) and value.pack_uom == pack and value.units != factor:
                yield f"contract text governing on {day} states {value.units} for item {item.item_number}"
        ledger_item = view.item_by_number(item.item_number)
        for conversion in () if ledger_item is None else view.conversions(code, ledger_item.item_id):
            if (conversion.from_uom, conversion.to_uom) == (pack, base) and conversion.factor != factor:
                yield f"a ledger conversion states {conversion.factor} for item {item.item_number}"
    for shipment in view.shipments(code):
        for shipped in view.shipment_lines(shipment.shipment_id):
            item_number = shipped.buyer_item_number
            if item_number is None:
                found = view.item_by_part(code, shipped.vendor_part_number)
                item_number = None if found is None else found.item_number
            if item_number in numbers and shipped.uom == pack and shipped.units_per_pack not in (None, factor):
                yield (
                    f"the vendor's shipment {shipment.delivery_note_number} states {shipped.units_per_pack} for item "
                    f"{item_number}"
                )


def check_trusted_facts(generated: "GeneratedWorld", view: WorldView) -> None:
    """An expected trusted fact of a sequence meets no source with another factor for its family (SPEC 3.4.2)."""
    for built in generated.sequences:
        change = built.memory_change
        if change.get("kind") != "vendor_fact":
            continue
        planned = built.sequence
        for conflict in _fact_conflicts(generated, view, change, f"{planned.sequence_id} ({planned.kind})"):
            raise GenerationError(
                f"{planned.sequence_id} ({planned.kind}): the expected trusted fact of {change['vendor_code']} for "
                f"{change['family']}, {change['from_uom']} to {change['to_uom']} = {change['factor']}, meets "
                f"{conflict} (SPEC 3.4.2)"
            )


# Credit memos (SPEC 3.1; coordinator ruling D36) ------------------------------------------------------------------


def _case_items(generated: "GeneratedWorld") -> set[tuple[str, str]]:
    """Every (vendor code, item number) that a goods or service line of a task or session invoice bills."""
    found: set[tuple[str, str]] = set()
    for case in _cases(generated):
        code = case.params.vendor_code
        profile = generated.world.profiles[code]
        by_part = {item.vendor_part_number: item.item_number for item in (*profile.catalog, *profile.services)}
        for line in billed_lines(case.invoice):
            number, part = line.get("item_number"), line.get("vendor_part_number")
            if isinstance(number, str):
                found.add((code, number))
            if isinstance(part, str) and part in by_part:
                found.add((code, by_part[part]))
    return found


def _price_correction_problem(
    generated: "GeneratedWorld",
    view: WorldView,
    memo: CreditMemo,
    payments: Mapping[str, Sequence[PaymentHistory]],
    billed: set[tuple[str, str]],
) -> str | None:
    """Why a price-correction memo disagrees with the ledger or touches a billed or tiered item; None when it agrees."""
    code = memo.vendor_code
    invoices = [invoice for invoice in view.invoices(code) if invoice.vendor_invoice_number == memo.invoice_reference]
    if len(invoices) != 1:
        return f"it names {memo.invoice_reference}, which is {len(invoices)} posted invoices of the vendor, not one"
    [invoice] = invoices
    if invoice.invoice_date >= generated.world.calendar.tasks_start:
        return f"its invoice {invoice.vendor_invoice_number} of {invoice.invoice_date} is not a background invoice"
    paid = payments.get(invoice.invoice_id, ())
    if len(paid) != 1:
        return f"its invoice {invoice.vendor_invoice_number} has {len(paid)} payments, not one"
    [payment] = paid
    if payment.amount_cents + memo.amount_cents != invoice.total_cents:
        return (
            f"the payment of {payment.amount_cents} cents and the memo of {memo.amount_cents} cents do not add up to "
            f"the total of {invoice.total_cents} cents of invoice {invoice.vendor_invoice_number}"
        )
    if memo.issued_on < payment.paid_on:
        return f"it is issued on {memo.issued_on}, before the payment of {payment.paid_on}"
    above = [
        (line, line.unit_price_cents - view.line(line.po_line_id).unit_price_cents)
        for line in view.invoice_lines(invoice.invoice_id)
        if line.line_kind == "goods"
        and line.po_line_id is not None
        and line.unit_price_cents is not None
        and line.unit_price_cents > view.line(line.po_line_id).unit_price_cents
    ]
    if len(above) != 1:
        return f"invoice {invoice.vendor_invoice_number} bills {len(above)} lines above their order price, not one"
    [(line, excess)] = above
    if line.item_id is None or line.quantity is None or excess * line.quantity != memo.amount_cents:
        return f"it credits {memo.amount_cents} cents, not the {excess} cents billed above the order price per unit"
    number = view.item(line.item_id).item_number
    if generated.corpus.statements(code, Term("tiers", number)):
        return f"a tier table covers the corrected item {number}"
    if (code, number) in billed:
        return f"a task or session invoice bills the corrected item {number}"
    return None


def check_credit_memos(generated: "GeneratedWorld", view: WorldView) -> None:
    """Every vendor holds a credit memo; every price correction agrees with the ledger (SPEC 3.1; ruling D36).

    SPEC 3.1 lists "vendor-side records: shipments and credit memos for each
    vendor". A price-correction memo names one posted background invoice of
    its vendor, dated before the task window, that bills exactly one line
    above its order line's price; it credits that excess (per unit, times the
    quantity), the invoice's one payment is its total less the memo and
    falls on or before the memo's date, no tier table covers the line's item
    on any date, and no task or session invoice bills that item, so the
    correction changes no tier count, gold value or ceiling. Every vendor
    holds at least one price-correction memo (coordinator ruling D54): a
    vendor whose only memos have another reason fails. Memos of other
    reasons (C04's credited returns) are their class module's to check.
    """
    memos = sorted(
        (row for row in generated.rows if isinstance(row, CreditMemo)), key=lambda memo: memo.credit_memo_number
    )
    holders = {memo.vendor_code for memo in memos if memo.reason_code == PRICE_CORRECTION}
    for code in sorted(generated.world.profiles):
        if code not in holders:
            raise GenerationError(
                f"vendor {code} holds no price-correction credit memo; SPEC 3.1 lists credit memos for each vendor "
                "(rulings D36 and D54)"
            )
    payments: dict[str, list[PaymentHistory]] = {}
    for row in generated.rows:
        if isinstance(row, PaymentHistory):
            payments.setdefault(row.invoice_id, []).append(row)
    billed = _case_items(generated)
    for memo in memos:
        if memo.reason_code != PRICE_CORRECTION:
            continue
        problem = _price_correction_problem(generated, view, memo, payments, billed)
        if problem is not None:
            raise GenerationError(
                f"credit memo {memo.credit_memo_number} of {memo.vendor_code}: {problem} (SPEC 3.1; ruling D36)"
            )


# Amendment prices (coordinator ruling D37; SPEC 6.5 Fair) ---------------------------------------------------------

type PriceSteps = tuple[tuple[int, int], ...]


def _steps(value: object) -> PriceSteps | None:
    """A price as steps (from counted quantity, unit price): a flat price is one step, a tier table its tiers."""
    if isinstance(value, Price):
        return ((1, value.unit_price_cents),)
    if isinstance(value, TierTable):
        return tuple((tier.from_quantity, tier.unit_price_cents) for tier in value.tiers)
    return None


def _price_at(steps: PriceSteps, quantity: int) -> int:
    return [price for lower, price in steps if lower <= quantity][-1]


def _raises(new: PriceSteps, old: PriceSteps) -> bool:
    """True when new states a higher unit price than old at some counted quantity."""
    positions = sorted({lower for lower, _ in (*new, *old)})
    return any(_price_at(new, quantity) > _price_at(old, quantity) for quantity in positions)


def _amendment_documents(plan: ContractPlan) -> Iterator[tuple[int, date, tuple[ScheduleRow, ...], bool]]:
    """Every amendment document of a plan: its number, stated effective date, price rows and whether it names items.

    The registered amendments (their schedule restatements and line price
    changes), then the unregistered draft amendments (a draft that restates
    a schedule, or one that names items, the last flagged True).
    """
    for amendment in plan.amendments:
        rows: list[ScheduleRow] = []
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement | ItemPriceChange):
                rows += [row for row in change.rows if isinstance(row, PriceRow | TierRow)]
        yield amendment.number, amendment.effective_from, tuple(rows), False
    for decoy in plan.decoys:
        if isinstance(decoy, DraftAmendmentDecoy):
            stated = decoy.rows if decoy.replacement is None else decoy.replacement.rows
            rows = [row for row in stated if isinstance(row, PriceRow | TierRow)]
            yield decoy.number, decoy.stated_effective_from, tuple(rows), decoy.replacement is None


def _in_force(corpus: Corpus, vendor_code: str, term: Term, day: date) -> TermStatement | None:
    try:
        return corpus.term_in_force(vendor_code, term, day)
    except ValueError as error:
        raise GenerationError(f"{vendor_code}: {term.key} has no single governing text on {day} ({error})") from error


def c05b_later_amendments(generated: "GeneratedWorld") -> set[str]:
    """The document ids of the later amendment of each C05-b task: the registry successor of its governing amendment.

    SPEC 6.5 C05-b: a later amendment, registered and countersigned,
    restates the governing one in full and raises the price; the registry
    records the governing amendment, whose section the task's gold cites, as
    superseded by it.
    """
    later: set[str] = set()
    for built in generated.tasks:
        if built.task.variant != "C05-b":
            continue
        for need in built.case.evaluation.needs:
            entry = generated.corpus.registry.get(need.section.document_id)
            if entry is not None and entry.superseded_by is not None:
                later.add(entry.superseded_by)
    return later


def _price_raise_problems(
    corpus: Corpus, plan: ContractPlan, number: int, day: date, rows: tuple[ScheduleRow, ...], plain: bool
) -> Iterator[str]:
    """Each price of one amendment document above the price it is compared with, and each draft price out of range."""
    code = plan.party.vendor_code
    document = corpus.document_by_label(code, amendment_label(number))
    label = f"the unregistered draft {document.label}" if corpus.is_decoy(document.document_id) else document.label
    # An amendment that governs on its own date replaced the text in force the day before; any other is compared
    # with the text in force on its date.
    compared_on = day - timedelta(days=1) if corpus.governs(document.document_id, day) else day
    restated_tiers = {item for row in rows if isinstance(row, TierRow) for item in plan.covered_items(row.table)}
    for row in rows:
        if isinstance(row, PriceRow):
            stated: list[tuple[str, PriceSteps, bool]] = [(row.item.item_number, ((1, row.unit_price_cents),), False)]
            flat_items = [row.item]
        elif isinstance(row, TierRow):
            steps = tuple((tier.from_quantity, tier.unit_price_cents) for tier in row.table.tiers)
            stated = [(item.item_number, steps, True) for item in plan.covered_items(row.table)]
            flat_items = []
        else:
            continue
        for item_number, steps, is_table in stated:
            tiers = _in_force(corpus, code, Term("tiers", item_number), compared_on)
            flat = _in_force(corpus, code, Term("price", item_number), compared_on)
            if is_table:
                compared = [tiers or flat]
            else:
                compared = [flat]
                if tiers is not None and all(item.item_number != item_number for item in restated_tiers):
                    compared.append(tiers)
            olds = [(statement, _steps(statement.value)) for statement in compared if statement is not None]
            if not olds or any(old is None for _, old in olds):
                yield f"{label} prices item {item_number}, which has no price in force on {compared_on} to compare"
                continue
            for statement, old in olds:
                assert old is not None
                if _raises(steps, old):
                    yield (
                        f"{label} states for item {item_number} a price above its price in force on {compared_on} "
                        f"({statement.document.label} section {statement.section.section_number})"
                    )
        if plain:
            for item in flat_items:
                yield from _draft_range_problems(corpus, code, label, item.item_number, row, day)


def _draft_range_problems(
    corpus: Corpus, vendor_code: str, label: str, item_number: str, row: ScheduleRow, day: date
) -> Iterator[str]:
    """A draft that names an item: no tier table covers it, and its price is 3 to 30 percent below (ruling D37)."""
    if not isinstance(row, PriceRow):
        return
    if corpus.statements(vendor_code, Term("tiers", item_number)):
        yield f"{label} names item {item_number}, which a tier table covers"
        return
    flat = _in_force(corpus, vendor_code, Term("price", item_number), day)
    if flat is None or not isinstance(flat.value, Price):
        yield f"{label} names item {item_number}, which has no flat price in force on {day}"
        return
    low, high = DRAFT_CUT_PERCENT
    in_force, cents = flat.value.unit_price_cents, row.unit_price_cents
    if not (100 - high) * in_force <= 100 * cents <= (100 - low) * in_force:
        yield (
            f"{label} prices item {item_number} at {cents} cents, not {low} to {high} percent below its price in "
            f"force of {in_force} cents on {day}"
        )


def price_raise_problems(
    corpus: Corpus, plans: Iterable[ContractPlan], exempt: Collection[str] = frozenset()
) -> list[str]:
    """Every price of an amendment document that check_price_raises refuses, as messages (ruling D37).

    plans are the vendors' contract plans that corpus was built from; exempt
    holds the document ids of amendments not judged (C05-b's later ones).
    """
    problems: list[str] = []
    for plan in sorted(plans, key=lambda plan: plan.party.vendor_code):
        code = plan.party.vendor_code
        for number, day, rows, plain in _amendment_documents(plan):
            if corpus.document_by_label(code, amendment_label(number)).document_id in exempt:
                continue
            problems += [
                f"{code}: {problem}" for problem in _price_raise_problems(corpus, plan, number, day, rows, plain)
            ]
    return problems


def check_price_raises(generated: "GeneratedWorld", view: WorldView) -> None:
    """No amendment document raises a price, C05-b's later amendment aside (coordinator ruling D37; SPEC 6.5 Fair).

    Every registered amendment and every unregistered draft amendment of
    every vendor: each price or tier table it states for an item, at its
    stated effective date (a draft's stated date, an amendment's effective
    date), is compared with the item's price in force on that date or, when
    the amendment itself governs on that date, on the day before (the text it
    replaced). A flat price is compared with the item's flat price in force
    and, unless the document restates the item's tier table, with a tier
    table in force; a tier table with the tier table in force, or without
    one with the flat price; both as steps over the counted quantity, and a
    price above at any quantity is a raise. The later amendment of each C05-b
    task is exempt (c05b_later_amendments). A draft that names items
    (foundations' drafts, without a schedule restatement) names no item that
    a tier table covers and prices each 3 to 30 percent below the item's flat
    price in force on its stated date. Vendor price lists are no amendments.
    """
    problems = price_raise_problems(generated.corpus, generated.world.plans.values(), c05b_later_amendments(generated))
    if problems:
        raise GenerationError(f"{problems[0]} (ruling D37)")


# Every stated unit price (SPEC 5.1; coordinator ruling D55) ---------------------------------------------------------


def _plan_parts(plan: ContractPlan) -> Iterator[tuple[str, object]]:
    """Each document of a contract plan, as the label it carries and the plan value that states its terms."""
    yield AGREEMENT_LABEL, plan.agreement
    for schedule in plan.schedules:
        yield schedule_label(schedule.letter), schedule
    for amendment in plan.amendments:
        yield amendment_label(amendment.number), amendment
    for decoy in plan.decoys:
        if isinstance(decoy, DraftAmendmentDecoy):
            yield f"the unregistered draft {amendment_label(decoy.number)}", decoy
        elif isinstance(decoy, StageIDocument):
            yield f"the unregistered stage I {decoy.label}", decoy
        else:
            yield f"the unregistered {price_list_label(decoy.year)}", decoy


def plan_unit_prices(value: object, subject: str = "a price") -> Iterator[tuple[str, int]]:
    """Every unit price that a contract plan value states, with what it prices, however deeply it is nested.

    The value's dataclasses, tuples and lists are walked field by field, so a
    construct of any kind (a schedule row, a tier table in the agreement, a
    schedule or an amendment, a draft's rows and its replacement, a price
    list) yields each price it states: a price row for its item ("item N"),
    a tier table for its scope ("the tier table of S") and any other value
    with a unit_price_cents field for the subject it lies under.
    """
    if isinstance(value, PriceRow):
        subject = f"item {value.item.item_number}"
    elif isinstance(value, TierTable):
        subject = f"the tier table of {value.scope}"
    if isinstance(value, tuple | list):
        for child in value:
            yield from plan_unit_prices(child, subject)
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            child = getattr(value, field.name)
            if field.name == "unit_price_cents" and isinstance(child, int):
                yield subject, child
            else:
                yield from plan_unit_prices(child, subject)


def stated_price_problems(generated: "GeneratedWorld") -> list[str]:
    """Every stated unit price outside 1.00 to 2,000.00 USD that check_stated_prices refuses, as messages (D55)."""
    low, high = UNIT_PRICE_CENTS
    problems: list[str] = []
    for code, plan in sorted(generated.world.plans.items()):
        for label, part in _plan_parts(plan):
            for subject, cents in plan_unit_prices(part):
                if not low <= cents <= high:
                    problems.append(f"{code}: {label} states {cents} cents for {subject}")
    orders = {row.po_id: row.po_number for row in generated.rows if isinstance(row, PurchaseOrder)}
    invoices = {row.invoice_id: row.vendor_invoice_number for row in generated.rows if isinstance(row, Invoice)}
    for row in generated.rows:
        if isinstance(row, PurchaseOrderLine) and not low <= row.unit_price_cents <= high:
            problems.append(f"order {orders[row.po_id]} line {row.line_no} states {row.unit_price_cents} cents")
        elif (
            isinstance(row, InvoiceLine)
            and row.unit_price_cents is not None
            and not low <= row.unit_price_cents <= high
        ):
            problems.append(
                f"posted invoice {invoices[row.invoice_id]} line {row.line_no} bills {row.unit_price_cents} cents"
            )
    return problems


def check_stated_prices(generated: "GeneratedWorld") -> None:
    """Every unit price a world record or document states lies in 1.00 to 2,000.00 USD (SPEC 5.1; ruling D55).

    Coordinator ruling D55 extends SPEC 5.1's unit-price range from billed
    lines to every stated unit price. Judged here: every price of every
    vendor's contract plan as the corpus builds it (the agreement's tier
    tables, every schedule's price rows and tier tables, every amendment's
    restatements and line prices, registered or unsigned, every draft
    amendment, plain or restating, and every vendor price list, stage I's
    additions included) and every unit price of a purchase-order line and of
    a posted invoice line of the ledger (background, corrected and class
    planted alike; a freight or tax line states none). The task and session
    invoices are check_unit_prices'.
    """
    problems = stated_price_problems(generated)
    if problems:
        low, high = UNIT_PRICE_CENTS
        raise GenerationError(f"{problems[0]}, outside {low} to {high} cents (SPEC 5.1; ruling D55)")


# The whole check ---------------------------------------------------------------------------------------------------


def _cases(generated: "GeneratedWorld") -> list["BuiltCase"]:
    """Every built invoice case: the tasks, then both sessions of each sequence."""
    sessions: Sequence[BuiltCase] = [case for built in generated.sequences for case in built.sessions]
    return [*(built.case for built in generated.tasks), *sessions]


def check_world(generated: "GeneratedWorld", view: WorldView) -> None:
    """Every invariant of this module on a finished world, then CLASS_CHECKS by name; the first failure is raised."""
    check_open_orders(generated, view)
    check_unit_prices(generated)
    check_non_governing_prices(generated)
    check_deliveries_billed_once(generated)
    check_line_buckets(generated)
    check_session_lines(generated)
    check_cues(generated)
    check_trusted_facts(generated, view)
    check_credit_memos(generated, view)
    check_price_raises(generated, view)
    check_stated_prices(generated)
    # Stage I's rules (SPEC H4; 6.3, 6.4 and 6.10 Hard; D37, D55, D56), imported here: distractors imports this module.
    from evals.world.distractors import check_distractors

    check_distractors(generated, view)
    for name in sorted(CLASS_CHECKS):
        CLASS_CHECKS[name](generated, view)
