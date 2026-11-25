"""What the checks share for one generated set (SPEC version 4): files, readers, each case's invoice and derivation.

Each case's invoice is read three ways: the gold invoice spec in canonical
form (evals.render.layouts.canonical_invoice), the rendered file read back
with the pinned extractor (evals.render.extract.extract_invoice, pdfplumber),
and, when extraction succeeds, the evaluator reads the extracted invoice, so
the derivation rests on the world and the invoice file alone (C-06). Without
the extractor the evaluator reads the gold invoice spec and C-03 reports the
files as unverified.

Session 2 of a sequence is derived on the world as gold session 1 leaves it
(SPEC 7.2 Fair, P13; evaluator.SessionState): the trusted vendor fact that
session 1's gold expects (its expected_memory_change, keyed by vendor and
attribute, contract 11.6 D40) becomes source 3 of SPEC 3.4.2, session 1's
invoice is posted as paid when its gold ledger rows pay it, and an account
its gold makes current is the vendor's current one. Session 1 is derived
first, on the world as loaded.

Checker pass 4 adds two checks that read the shared context, both listed
in consistency.CHECKS: check_ceiling, the C-08 entry (the world clause of
SPEC 12.3 C-08 and ruling D37), and check_rulings (rulings D26, D38, D40,
D42 and D48 and the SPEC 3.4.2 rule that no invoice states a factor), whose
docstrings state exactly what each judges and leaves out. Each finding of
check_rulings names the SPEC 12.3 check it extends; rule_findings and
extend_check give the same findings by check.

Checker pass 5 (contract 11.7) adds D37's 3 to 30 percent range of
unregistered amendments to check_ceiling, and to check_rulings the retired
forms and outside facts of a world of generator 0.4.0 or later (D50, D58),
the S-OTHER family names (D53), the wider order-4 rule (D56) and the two
other C10 factors (D57). Whether a world reads the forms that wave D
retired follows its manifest's generator version (corpus.reads_old_forms):
in a world of 0.4.0 or later the corpus no longer reads "the covered
Products", netting by credit memos or the old billable freight and tax
forms, and a memory fact without a conversion_ attribute keys nothing.

Wave F (rulings D69, D76 (i), D79) adds to check_ceiling D37's range of
stage I price proposals (_proposal_ranges, a world of 0.4.0 or later) and
the comparison of a draft's row of another vendor's item with that
vendor's price (price_owner), and to check_rulings the retired receipts
phrases of the policy, D79's index, publication, adjustment, escalation,
surcharge and exchange-rate wording, and any clause of a governing price
or terms section that states no recognised term and is no known
boilerplate sentence (_corpus_forms).
"""

from __future__ import annotations

import datetime
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from evals.checks.corpus import (
    OLD_BILLABLE_FORMS,
    RETIRED_POLICY_PHRASES,
    Corpus,
    Statement,
    charge_form_problem,
    charge_subject,
    factor_statements,
    known_boilerplate,
    outside_fact_phrase,
    states_recognised_term,
)
from evals.checks.evaluator import (
    NO_STATE,
    Derivation,
    Evaluator,
    Invoice,
    LineCheck,
    MemoryFact,
    PostedInvoice,
    SessionState,
    describe_price,
    family_slug,
    invoice_from_spec,
    invoice_line_keys,
    memory_attribute,
    price_steps,
    raises_price,
    references_from_manifest,
)
from evals.checks.ledger import Ledger, col_date, col_int, col_text
from evals.checks.loader import (
    Case,
    GeneratedSet,
    SchemaError,
    as_int,
    as_list,
    as_object,
    as_optional_date,
    as_optional_text,
    as_text,
    load_set,
    meta_class,
    meta_near_miss,
    meta_variant,
)
from evals.checks.report import CheckResult, Finding
from evals.render.layouts import canonical_invoice

type Extractor = Callable[[bytes], dict[str, object]]
type TextLayer = Callable[[bytes], str]


@dataclass
class CaseView:
    case: Case
    invoice_bytes: bytes | None = None
    gold_invoice: dict[str, object] | None = None
    extracted: dict[str, object] | None = None
    invoice: Invoice | None = None
    derivation: Derivation | None = None
    state: SessionState = NO_STATE
    problems: dict[str, str] = field(default_factory=dict)


@dataclass
class Context:
    generated: GeneratedSet
    ledger: Ledger | None
    corpus: Corpus | None
    evaluator: Evaluator | None
    views: list[CaseView]
    world_problem: str | None
    extractor_available: bool
    text_layer: TextLayer | None

    def task_views(self) -> list[CaseView]:
        return [view for view in self.views if view.case.is_task]


def build_context(root: Path, set_label: str, extractor: Extractor | None, text_layer: TextLayer | None) -> Context:
    generated = load_set(root, set_label)
    ledger: Ledger | None = None
    corpus: Corpus | None = None
    evaluator: Evaluator | None = None
    world_problem: str | None = None
    if generated.world is not None:
        try:
            ledger = Ledger(generated.world)
            corpus = Corpus(ledger)
            try:
                references = references_from_manifest(generated.world.corpus)
            except Exception:
                # C-09 reports the unreadable typed references; the derivation follows no pointer.
                references = []
            evaluator = Evaluator(ledger, corpus, references)
        except Exception as error:  # an unreadable world fails every world check with the reason
            world_problem = f"{type(error).__name__}: {error}"
    else:
        world_problem = "the world package could not be read"
    views = [CaseView(case=case) for case in generated.cases]
    for view in views:
        _read_invoice(view, root, extractor)
    first_sessions = {
        view.case.sequence_id: view for view in views if view.case.session == 1 and view.case.sequence_id is not None
    }
    # Tasks and session 1 first; each session 2 on the world as gold session 1 leaves it.
    for view in sorted(views, key=lambda item: item.case.session == 2):
        if view.case.session == 2 and view.case.sequence_id is not None:
            first = first_sessions.get(view.case.sequence_id)
            if first is not None and ledger is not None:
                view.state = session_state(first, ledger, corpus is None or corpus.old_forms)
        if evaluator is not None and view.invoice is not None:
            view.derivation = evaluator.derive(view.invoice, view.case.dates, view.state)
    return Context(
        generated=generated,
        ledger=ledger,
        corpus=corpus,
        evaluator=evaluator,
        views=views,
        world_problem=world_problem,
        extractor_available=extractor is not None,
        text_layer=text_layer,
    )


def _read_invoice(view: CaseView, root: Path, extractor: Extractor | None) -> None:
    case = view.case
    try:
        view.gold_invoice = canonical_invoice(as_object(case.gold.get("invoice"), "gold.invoice"))
    except Exception as error:
        view.problems["gold.invoice"] = f"{type(error).__name__}: {error}"
    path = root / case.invoice_path
    try:
        view.invoice_bytes = path.read_bytes()
    except OSError:
        view.problems["invoice_file"] = f"{case.invoice_path} cannot be read"
    if extractor is not None and view.invoice_bytes is not None:
        try:
            view.extracted = extractor(view.invoice_bytes)
        except Exception as error:  # a file the pinned extractor cannot read is reported, whatever it raises
            view.problems["extraction"] = f"{type(error).__name__}: {error}"
    source = view.extracted if view.extracted is not None else view.gold_invoice
    if source is not None:
        try:
            view.invoice = invoice_from_spec(source)
        except Exception as error:
            view.problems["invoice"] = f"{type(error).__name__}: {error}"


def session_state(first: CaseView, ledger: Ledger, old_forms: bool = True) -> SessionState:
    """The world as gold session 1 leaves it (SPEC 7.2, P13), for its sequence's session 2.

    Its expected trusted memory change (a vendor fact of SPEC 3.4.2 source 3,
    from session 1's gold; a precedent changes no derivation), its invoice
    posted as paid when its gold ledger rows pay it (with the order line
    that each goods line bills, as session 1's derivation compares it), and
    every account its gold makes current. old_forms says whether the world
    reads the forms that wave D retired (corpus.reads_old_forms): only then
    does a fact without a conversion_ attribute key by its family and units.
    """
    gold = first.case.gold
    memory: list[MemoryFact] = []
    change = gold.get("expected_memory_change")
    for raw in change if isinstance(change, list) else [change]:
        if not isinstance(raw, Mapping) or raw.get("kind") != "vendor_fact":
            continue
        try:
            entry = as_object(raw, f"{first.case.source}.gold.expected_memory_change")
            vendor = ledger.vendors_by_code.get(as_text(entry.get("vendor_code"), "vendor_code"))
            if vendor is None:
                continue
            memory.append(
                MemoryFact(
                    vendor_id=col_text(vendor, "vendor_id", "erp.vendors"),
                    family=as_text(entry.get("family"), "family"),
                    from_uom=as_text(entry.get("from_uom"), "from_uom"),
                    to_uom=as_text(entry.get("to_uom"), "to_uom"),
                    factor=as_int(entry.get("factor"), "factor"),
                    current_from=as_optional_date(entry.get("current_from"), "current_from"),
                    attribute=as_optional_text(entry.get("attribute"), "attribute"),
                    reads_legacy_key=old_forms,
                )
            )
        except SchemaError:
            continue
    posted: list[PostedInvoice] = []
    accounts: list[tuple[str, str, str, str]] = []
    rows = gold.get("ledger_rows")
    invoice = first.invoice
    vendor_row = None if invoice is None else ledger.vendors_by_code.get(invoice.vendor_code)
    if isinstance(rows, Mapping) and invoice is not None and vendor_row is not None:
        vendor_id = col_text(vendor_row, "vendor_id", "erp.vendors")
        if rows.get("case_outcome") == "paid":
            compared = first.derivation.compared_po if first.derivation is not None else None
            compared_lines = {
                check.line.line_no: col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
                for check in (first.derivation.lines if first.derivation is not None else [])
            }
            po = None if compared is None else ledger.pos_by_number.get(compared)
            posted.append(
                PostedInvoice(
                    vendor_id=vendor_id,
                    number=invoice.number,
                    invoice_date=invoice.invoice_date,
                    total_cents=invoice.total_cents,
                    po_ids=frozenset() if po is None else frozenset({col_text(po, "po_id", "erp.purchase_orders")}),
                    line_keys=invoice_line_keys(invoice),
                    goods=tuple(
                        (col_text(item, "item_id", "erp.items"), line.quantity or 0, line.uom or "")
                        for line in invoice.goods
                        if (item := ledger.items_by_number.get(line.item_number or "")) is not None
                    ),
                    goods_prices=tuple(
                        line.unit_price_cents or 0
                        for line in invoice.goods
                        if ledger.items_by_number.get(line.item_number or "") is not None
                    ),
                    po_line_ids=tuple(
                        compared_lines.get(line.line_no, "")
                        for line in invoice.goods
                        if ledger.items_by_number.get(line.item_number or "") is not None
                    ),
                )
            )
        changes = rows.get("bank_account_changes")
        for raw_change in changes if isinstance(changes, list) else []:
            if isinstance(raw_change, Mapping) and raw_change.get("change") == "made_current":
                routing, account = str(raw_change.get("routing_number")), str(raw_change.get("account_number"))
                bank = next(
                    (
                        col_text(record, "bank_name", "erp.bank_account_change_records")
                        for record in ledger.change_records
                        if record.get("vendor_id") == vendor_id
                        and record.get("routing_number") == routing
                        and record.get("account_number") == account
                    ),
                    invoice.bank_name,
                )
                accounts.append((vendor_id, bank, routing, account))
    return SessionState(memory=tuple(memory), posted=tuple(posted), accounts=tuple(accounts))


def gold_list(gold: Mapping[str, object], key: str) -> list[object]:
    return as_list(gold.get(key, []), f"gold.{key}")


# Checker pass 4: the world clause of C-08 (SPEC 12.3, F8, 6.5) and the rulings after wave C (contract 11.6).
#
# check_ceiling is the C-08 entry of the report; check_rulings holds the other rules of this pass, each finding naming
# the SPEC 12.3 check it extends, so that a set is judged on them without changing what C-03, C-05, C-06 and C-07
# report (rule_findings and extend_check give the same findings by check for a checker that folds them in).

C08_ID = "C-08"
RULINGS_ID = "RULINGS"
# The expected memory change of an S-POS or S-OTHER session 1 (contract 11.6, D40): exactly these keys.
MEMORY_CHANGE_KEYS = frozenset(
    {
        "kind",
        "table",
        "vendor_code",
        "attribute",
        "family",
        "from_uom",
        "to_uom",
        "factor",
        "current_from",
        "item_number",
    }
)
MEMORY_TABLE = "memory.vendor_facts"
# Ruling D57 (amending D42): the other items of a C10 vendor that carry another pack factor in governing text.
C10_OTHER_FACTOR_ITEMS = 2
# The tables and columns that name the world's unit codes (db/erp.sql, db/vendor.sql).
_UNIT_COLUMNS = (
    ("erp.items", ("base_uom",)),
    ("erp.purchase_order_lines", ("uom",)),
    ("erp.goods_receipt_lines", ("uom",)),
    ("erp.invoice_lines", ("uom",)),
    ("erp.unit_conversions", ("from_uom", "to_uom")),
    ("vendor.shipment_lines", ("uom",)),
)


@dataclass(frozen=True)
class RuleFinding:
    """A finding of a rule of check_rulings and the SPEC 12.3 check it extends (C-03, C-05, C-06 or C-07)."""

    check_id: str
    finding: Finding


@dataclass
class _Rules:
    findings: list[RuleFinding] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)

    def add(self, check_id: str, case: str, field_name: str, expected: object, observed: object, detail: str) -> None:
        self.findings.append(RuleFinding(check_id, Finding(case, field_name, expected, observed, detail)))


def _meta_text(case: Case, getter: Callable[[Case], str | None]) -> str | None:
    """A metadata value, or None when the file lacks it (C-02 and C-03 report the gap)."""
    try:
        return getter(case)
    except (KeyError, SchemaError):
        return None


def _world(ctx: Context) -> tuple[Ledger, Corpus, Evaluator] | None:
    if ctx.ledger is None or ctx.corpus is None or ctx.evaluator is None:
        return None
    return ctx.ledger, ctx.corpus, ctx.evaluator


def _converted(view: CaseView) -> list[LineCheck]:
    """The goods lines of a case billed in another unit than their compared PO line's, as derived."""
    lines = [] if view.derivation is None else view.derivation.lines
    return [
        check
        for check in lines
        if (check.line.uom or "").casefold() != col_text(check.po_line, "uom", "erp.purchase_order_lines").casefold()
    ]


def _family(ledger: Ledger, item_id: str) -> str:
    return col_text(ledger.items_by_id[item_id], "product_group", "erp.items")


def _where(ledger: Ledger, statement: Statement) -> str:
    return f"{ledger.document_label(statement.where.document_id)} section {statement.where.section_number}"


def check_ceiling(ctx: Context) -> CheckResult:
    """C-08, the clauses an M2 set is judged on (SPEC 12.3 C-08, F8, 6.5; ruling D37).

    Every amendment price is first compared with the price it changes
    (amendment_prices): a price or tier table that an amendment document
    states for an item is compared, at the amendment's stated effective date
    (the section's "With effect from <date>", else the document's own date,
    else for a registered amendment its registry effective date), with the
    item's price in force on that date, or, when the amendment itself governs
    on that date, with the price text it replaced (Evaluator.replaced_price:
    the price in force on the day before, else the item's price in the
    documents it supersedes or whose lines it replaces). Prices compare as
    steps over the cumulative quantity (a flat price is one step, a tier
    table its bands), in the same unit; a price above at any quantity is a
    raise. A statement with nothing to compare (no stated or registry date,
    no price in force on that date, another unit) is counted, not judged.

    Judged: (1) SPEC 12.3 C-08 second clause, F8, 6.5: no price-raising
    amendment governs, on its invoice date, the price of a line that a task
    or session bills: for every billed goods line whose price in force the
    evaluator reads from a registered amendment's text (the governing text
    of the line, SPEC 3.4.3), that amendment raises no price of any item;
    (2) ruling D37: no amendment document, registered or unregistered (any
    standing), states for an item a price above the item's price in force on
    its stated effective date, except the later amendment of each C05-b task
    (c05b_later_amendments); (3) ruling D37's range (_draft_ranges): every
    unregistered amendment (a draft, C05's near-duplicate amendments, a
    stage-I decoy amendment) prices each item it changes 3 to 30 percent
    below the price in force on its stated effective date; only a whole-
    schedule restatement may restate a line at that price, and a draft
    changes only items that no tier table covers; (4) ruling D69
    (_proposal_ranges), in a world of generator 0.4.0 or later: every flat
    price that an unregistered price schedule (a stage I price proposal)
    states for an item lies 3 to 30 percent below the item's price in force
    on its stated date in the contract of the vendor that sells it, on items
    that no tier table covers, except C03's copies at the invoiced price
    (D68) and C10's copies at another factor. An item of another vendor is
    compared with that vendor's price in force (price_owner; ruling D76
    (i)). Vendor price lists are neither amendments nor price schedules and
    are not compared.

    Not judged: the clause that the gold payable does not exceed the ceiling
    that gate's rule at the sealing commit computes for the gold packet, and
    the listing of C07-b, N4 and the S-STALE session-2 cases apart, which need
    the sealing build (M6); the 3 to 30 percent ranges of governing changes
    and of C05-d's registered decoy (C-05 ranges); a raise by a document that
    is neither an amendment nor an unregistered price schedule; an amendment
    price that amendment_prices cannot compare, and a proposal price that
    _proposal_ranges cannot compare (both counted); the tier prices of a
    proposal and a proposal's prices that name no item (another vendor's
    line reference), whose source row the text does not name (counted).
    """
    result = CheckResult(
        C08_ID,
        "Ceiling, world clause: no price-raising amendment governs a billed line's price (F8, 6.5), no amendment"
        " states a price above the price in force on its effective date (D37)",
    )
    world = _world(ctx)
    if world is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return result
    prices = amendment_prices(world)
    _billed_price_raises(ctx, world, prices, result)
    _amendment_price_raises(ctx, world, prices, result)
    _draft_ranges(world, prices, result)
    _proposal_ranges(ctx, world, result)
    result.notes.append(
        "The ceiling that gate's rule at the sealing commit computes for the gold packet needs the sealing build:"
        " that clause of C-08 is not checked in M2."
    )
    return result


@dataclass(frozen=True)
class PriceRaise:
    """A price an amendment states for an item above the price it is compared with (F8, 6.5; ruling D37).

    compared is the item's price in force on day, the amendment's stated
    effective date, or, when the amendment governs on that date, the price
    text it replaced; governs says which.
    """

    statement: Statement
    compared: Statement
    day: datetime.date
    governs: bool


@dataclass
class AmendmentPrices:
    """Every amendment price compared with the price it changes (check_ceiling).

    raises lists the raises by amendment document; compared holds the
    (document, section, item) of every price that could be compared, raised
    or not, and pairs each such statement with the price it was compared
    with; counts says how many statements were compared and why the others
    were not.
    """

    raises: dict[str, list[PriceRaise]] = field(default_factory=dict)
    compared: set[tuple[str, str, str]] = field(default_factory=set)
    counts: Counter[str] = field(default_factory=Counter)
    # Every compared statement with the price it is compared with, raised or not (for D37's range of drafts).
    pairs: list[PriceRaise] = field(default_factory=list)


def price_owner(ledger: Ledger, corpus: Corpus, vendor_id: str, item_id: str) -> str | None:
    """The vendor whose contract prices an item that a document of vendor_id names (rulings D37, D69, D76 (i)).

    The document's own vendor when it sells the item (erp.vendor_items);
    else the one vendor that sells it, whose contract states its price in
    force (a stage I copy prices the Buyer's items of other vendors); None
    when no vendor or several other vendors sell it.
    """
    if (vendor_id, item_id) in ledger.vendor_items:
        return vendor_id
    owners = corpus.item_owners(item_id)
    return owners[0] if len(owners) == 1 else None


def amendment_prices(world: tuple[Ledger, Corpus, Evaluator]) -> AmendmentPrices:
    """Compare every price that an amendment document states with the price it changes (check_ceiling).

    An item that the amendment's vendor does not sell (a stage I copy of
    another vendor's section) is compared with its price in force in the
    contract of the vendor that sells it (price_owner; rulings D37 and D76
    (i)); an item that no single vendor sells is counted.
    """
    ledger, corpus, evaluator = world
    found = AmendmentPrices()
    for document_id in sorted(ledger.documents_by_id):
        vendor_id = ledger.document_vendor(document_id)
        if ledger.document_kind(document_id) != "amendment" or vendor_id is None:
            continue
        entry = ledger.registry.get(document_id)
        for statement in corpus.statements(document_id):
            if statement.kind not in ("price", "tier") or statement.item_id is None:
                continue
            owner = price_owner(ledger, corpus, vendor_id, statement.item_id)
            if owner is None:
                found.counts["amendment prices of an item that no one vendor sells"] += 1
                continue
            day = corpus.stated_effective_date(document_id, statement.where.section_number)
            if day is None and entry is not None:
                day = entry.effective_from
            if day is None:
                found.counts["amendment prices without a stated effective date"] += 1
                continue
            governs = ledger.governs(document_id, day)
            if governs:
                compared = evaluator.replaced_price(document_id, statement.item_id, day)
            else:
                compared = evaluator.governing_price(owner, statement.item_id, day)
            raised = None if compared is None else raises_price(statement, compared)
            if raised is None or compared is None:
                found.counts["amendment prices with no price in force to compare"] += 1
                continue
            found.counts["amendment prices compared"] += 1
            found.compared.add((document_id, statement.where.section_number, statement.item_id))
            pair = PriceRaise(statement, compared, day, governs)
            found.pairs.append(pair)
            if raised:
                found.raises.setdefault(document_id, []).append(pair)
    return found


def _describe_raise(ledger: Ledger, raised: PriceRaise) -> str:
    statement, compared = raised.statement, raised.compared
    item = ledger.item_number(statement.item_id) if statement.item_id is not None else "no item"
    basis = "the price text it replaced" if raised.governs else "the price in force"
    return (
        f"{_where(ledger, statement)} prices item {item} at {describe_price(statement)}, above {basis} on"
        f" {raised.day}, {describe_price(compared)} ({_where(ledger, compared)})"
    )


def _billed_price_raises(
    ctx: Context, world: tuple[Ledger, Corpus, Evaluator], prices: AmendmentPrices, result: CheckResult
) -> None:
    """SPEC 12.3 C-08 second clause, F8, 6.5: no billed line's price is governed by a price-raising amendment."""
    ledger = world[0]
    counts: Counter[str] = Counter()
    for view in ctx.views:
        if view.derivation is None or view.invoice is None:
            continue
        for check in view.derivation.lines:
            statement = check.price_statement
            if statement is None:
                continue
            document = statement.where.document_id
            if document not in ledger.registry or ledger.document_kind(document) != "amendment":
                continue
            counts["billed lines priced by an amendment"] += 1
            if (document, statement.where.section_number, check.item_id) not in prices.compared:
                counts["billed lines whose amendment price has nothing to compare"] += 1
            raised = prices.raises.get(document, [])
            if raised:
                result.disagree(
                    view.case.case_id,
                    f"line {check.line.line_no} price in force",
                    "the price of an amendment that raises no price (SPEC 12.3 C-08, F8, 6.5)",
                    "; ".join(_describe_raise(ledger, item) for item in raised),
                    f"item {check.line.item_number}: {_where(ledger, statement)} governs its price on the invoice"
                    f" date {view.invoice.invoice_date}",
                )
    result.counts.update({key.replace(" ", "_"): value for key, value in sorted(counts.items())})


def c05b_later_amendments(ctx: Context) -> set[str]:
    """The later amendment of each C05-b task: the registry successor of the amendment that governs its line.

    The line is the one the derivation flags under superseding_amendment
    (else every line whose price in force an amendment's text sets); its
    governing amendment's superseded-by entry names the later amendment
    (SPEC 6.5 C05-b).
    """
    ledger = ctx.ledger
    if ledger is None:
        return set()
    later: set[str] = set()
    for view in ctx.task_views():
        if _meta_text(view.case, meta_variant) != "C05-b" or view.derivation is None:
            continue
        flagged = set(view.derivation.lines_by_code.get("superseding_amendment", []))
        for check in view.derivation.lines:
            statement = check.price_statement
            if statement is None or (flagged and check.line.line_no not in flagged):
                continue
            entry = ledger.registry.get(statement.where.document_id)
            if entry is not None and entry.superseded_by is not None:
                later.add(entry.superseded_by)
    return later


def _amendment_price_raises(
    ctx: Context, world: tuple[Ledger, Corpus, Evaluator], prices: AmendmentPrices, result: CheckResult
) -> None:
    """Ruling D37: no amendment states for an item a price above its price in force on its stated effective date."""
    ledger, corpus, _evaluator = world
    exempt = c05b_later_amendments(ctx)
    counts = Counter(prices.counts)
    for document_id, raised in sorted(prices.raises.items()):
        if document_id in exempt:
            counts["raises by the later amendment of a C05-b task"] += len(raised)
            continue
        vendor_id = ledger.document_vendor(document_id)
        vendor = (
            "no vendor"
            if vendor_id is None
            else col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        )
        for item in raised:
            statement, compared = item.statement, item.compared
            number = ledger.item_number(statement.item_id) if statement.item_id is not None else "no item"
            basis = "the price text it replaced" if item.governs else "the price in force"
            result.disagree(
                vendor,
                f"{_where(ledger, statement)} price of item {number}",
                f"at most {basis} on {item.day}, {describe_price(compared)} ({_where(ledger, compared)})",
                describe_price(statement),
                "ruling D37: no amendment, registered or unregistered, raises a price, except the later amendment of"
                f" a C05-b task (the amendment is {corpus.standing(document_id, item.day)} on its stated effective"
                " date)",
            )
    result.counts.update({key.replace(" ", "_"): value for key, value in sorted(counts.items())})


# Ruling D37: unregistered drafts and near-duplicate amendments price each item they change 3 to 30 percent below the
# price in force on their stated effective date (as C05-d's decoy, SPEC 6.5).
DRAFT_BELOW_PERCENT = (3, 30)


def tier_items(ledger: Ledger, corpus: Corpus, vendor_id: str) -> set[str]:
    """The items that a tier table of a registered document of the vendor states, whatever its standing (D37)."""
    return {
        tier.item_id
        for other in corpus.vendor_documents(vendor_id)
        if other in ledger.registry
        for tier in corpus.statements(other)
        if tier.kind == "tier" and tier.item_id is not None
    }


def _whole_schedule(corpus: Corpus, document_id: str) -> bool:
    """Whether an amendment restates a whole schedule, in full or by reference (contract 11.1, 11.2, 11.5)."""
    return bool(corpus.restated_schedules(document_id)) or any(
        statement.kind == "replacement" and statement.all_rows for statement in corpus.statements(document_id)
    )


def _draft_ranges(world: tuple[Ledger, Corpus, Evaluator], prices: AmendmentPrices, result: CheckResult) -> None:
    """Ruling D37: every unregistered amendment prices each item it changes 3 to 30 percent below the price in force.

    An unregistered amendment that restates a whole schedule (a
    near-duplicate, as C05's, or a stage-I decoy of one; _whole_schedule) may
    restate a line at the price in force; any other unregistered amendment
    (a draft) changes every item it prices. Judged:
    - tier coverage, for every price or tier statement of a draft, whether
      or not it can be compared: a draft changes only items that no tier
      table covers, so it states no tier table and prices no item that a
      tier table of a registered document of the vendor that sells the item
      states (price_owner, tier_items), whatever that document's standing
      (an item whose price in force is a tier table is one of them,
      governing text being registered);
    - the range, for every other price or tier statement of an unregistered
      amendment that amendment_prices compared with the price in force on
      its stated effective date: at every cumulative quantity where either
      price changes, the new price equals the price in force (a whole-schedule
      restatement only) or lies 3 to 30 percent below it (the percentage
      exact, of the price in force).
    A raise is ruling D37's own finding (_amendment_price_raises) and is not
    judged again; a statement amendment_prices could not compare (no stated
    or registry date, no price in force on it, another unit) is counted
    there and judged for tier coverage only.
    """
    ledger, corpus, evaluator = world
    low, high = DRAFT_BELOW_PERCENT
    whole: dict[str, bool] = {}
    tiered: dict[str, set[str]] = {}
    counts: Counter[str] = Counter()
    covered: set[tuple[str, str, str]] = set()
    for document_id in sorted(ledger.documents_by_id):
        vendor_id = ledger.document_vendor(document_id)
        if ledger.document_kind(document_id) != "amendment" or document_id in ledger.registry or vendor_id is None:
            continue
        whole[document_id] = _whole_schedule(corpus, document_id)
        if whole[document_id]:
            continue
        vendor = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        for statement in corpus.statements(document_id):
            if statement.kind not in ("price", "tier") or statement.item_id is None:
                continue
            owner = price_owner(ledger, corpus, vendor_id, statement.item_id)
            if owner is None:
                continue
            if owner not in tiered:
                tiered[owner] = tier_items(ledger, corpus, owner)
            day = corpus.stated_effective_date(document_id, statement.where.section_number)
            in_force = None if day is None else evaluator.governing_price(owner, statement.item_id, day)
            # Governing text is registered text, so an item whose price in force is a tier table is in tiered.
            if not (statement.kind == "tier" or statement.item_id in tiered[owner]):
                continue
            covered.add((document_id, statement.where.section_number, statement.item_id))
            number = ledger.item_number(statement.item_id)
            result.disagree(
                vendor,
                f"{_where(ledger, statement)} price of item {number}, item covered by a tier table",
                "a draft amendment changes only items that no tier table covers (ruling D37)",
                describe_price(statement)
                + ("" if in_force is None else f"; the price in force on {day} is {describe_price(in_force)}"),
                "the draft states a tier table, or a registered document of the vendor states one for the item",
            )
    for pair in prices.pairs:
        statement, compared = pair.statement, pair.compared
        document_id = statement.where.document_id
        vendor_id = ledger.document_vendor(document_id)
        if document_id not in whole or vendor_id is None or statement.item_id is None:
            continue
        if (document_id, statement.where.section_number, statement.item_id) in covered:
            continue
        vendor = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        number = ledger.item_number(statement.item_id)
        basis = f"the price in force on {pair.day}, {describe_price(compared)} ({_where(ledger, compared)})"
        restates = whole[document_id]
        counts["unregistered amendment prices judged for the D37 range"] += 1
        new_steps, old_steps = price_steps(statement), price_steps(compared)
        positions = sorted({lower for lower, _price in (*new_steps, *old_steps)})
        changes = [
            (position, _step_price(new_steps, position), _step_price(old_steps, position)) for position in positions
        ]
        if any(new > old for _position, new, old in changes):
            continue
        cuts = sorted({Fraction((old - new) * 100, old) for _position, new, old in changes if new != old and old > 0})
        outside = [cut for cut in cuts if not low <= cut <= high]
        if not cuts and restates:
            counts["near-duplicate lines restated at the price in force"] += 1
            continue
        if outside or not cuts:
            described = ", ".join(f"{float(cut):.4g}" for cut in cuts) if cuts else "0"
            result.disagree(
                vendor,
                f"{_where(ledger, statement)} price of item {number}, percent below the price in force",
                f"{low} to {high} percent below {basis}"
                + ("" if restates else "; a draft changes every item it prices"),
                f"{describe_price(statement)}: {described} percent below",
                "ruling D37: unregistered drafts and near-duplicate amendments price each item they change 3 to 30"
                " percent below the price in force on their stated effective date",
            )
    result.counts.update({key.replace(" ", "_"): value for key, value in sorted(counts.items())})


def class_parameter(view: CaseView, key: str) -> object:
    """A value of the metadata's parameters.class_parameters (else parameters), or None when it is absent."""
    parameters = view.case.meta.get("parameters")
    if not isinstance(parameters, Mapping):
        return None
    inner = parameters.get("class_parameters")
    if isinstance(inner, Mapping) and key in inner:
        return inner[key]
    return parameters.get(key)


def c03_anomalous_lines(view: CaseView) -> list[LineCheck]:
    """The anomalous line of a C03 task: the line the derivation flags price_above_contract (code 6).

    Where the derivation flags none, the line that the metadata's
    class_parameters.anomalous_line names (C-06 and GOLD report the
    disagreement).
    """
    if view.derivation is None:
        return []
    flagged = set(view.derivation.lines_by_code.get("price_above_contract", []))
    if not flagged:
        number = class_parameter(view, "anomalous_line")
        flagged = {number} if isinstance(number, int) and not isinstance(number, bool) else set()
    return [check for check in view.derivation.lines if check.line.line_no in flagged]


def c03_invoiced_prices(ctx: Context) -> set[tuple[str, int, str]]:
    """(item, invoiced unit price, unit in lower case) of the anomalous line of every C03 task (SPEC 6.3; D68)."""
    found: set[tuple[str, int, str]] = set()
    for view in ctx.task_views():
        if _meta_text(view.case, meta_class) != "C03":
            continue
        for check in c03_anomalous_lines(view):
            if check.line.unit_price_cents is not None:
                found.add((check.item_id, check.line.unit_price_cents, (check.line.uom or "").casefold()))
    return found


def c10_task_factors(ctx: Context) -> dict[str, set[int | None]]:
    """The factor each C10 task bills each item at that it bills in another unit (task_factor; SPEC 6.10)."""
    found: dict[str, set[int | None]] = {}
    for view in ctx.task_views():
        if _meta_text(view.case, meta_class) != "C10":
            continue
        for check in _converted(view):
            found.setdefault(check.item_id, set()).add(task_factor(check))
    return found


def range_holds_a_cent(price_cents: int) -> bool:
    """Whether some unit price of 100 cents or more lies 3 to 30 percent below the price (D37 with D55)."""
    low, high = DRAFT_BELOW_PERCENT
    lowest = -(-price_cents * (100 - high) // 100)
    highest = price_cents * (100 - low) // 100
    return max(lowest, 100) <= highest


def _proposal_ranges(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], result: CheckResult) -> None:
    """Ruling D69: every flat price of an unregistered price schedule lies 3 to 30 percent below the price in force.

    Judged in a world of generator 0.4.0 or later (contract 11.7 Stage I;
    corpus.old_forms false; the checker's own doubles record no version and
    are counted, not judged). For every flat price statement of an item in an
    unregistered document of kind price_schedule (a stage I price proposal),
    the item's own or another vendor's (ruling D76 (i)):
    - tier coverage: the item is one that no tier table of a registered
      document of the vendor that sells it states (price_owner, tier_items);
    - the range: the price lies 3 to 30 percent below the item's price in
      force in that vendor's contract on the stated date (the section's
      "With effect from <date>", else the date the document states: its
      title's "with effect from <date>", "takes effect on <date>" or
      "Effective date: <date>"; Corpus.stated_effective_date), the
      percentage exact, in the same unit; a price equal to the
      price in force only where no cent of 100 or more lies in that range (a
      price in force of 100 to 103 cents: the proposal restates it);
    - exempt, and counted: in a document of another vendor than the one that
      sells the item, a C03 task's anomalous item at its invoiced unit price
      and unit (SPEC 6.3 Hard, ruling D68), and a C10 task's item (a line it
      bills in another unit) where the section states for it a factor other
      than the task's (SPEC 6.10 Hard; their price follows the stated
      factor).
    Counted, not judged: a price without a stated date, without a price in
    force on it or in another unit than the price in force (a pack price),
    an item that no single vendor sells, and the proposal's tier tables.
    """
    ledger, corpus, evaluator = world
    low, high = DRAFT_BELOW_PERCENT
    counts: Counter[str] = Counter()
    if corpus.old_forms:
        result.counts["proposal_prices_not_judged_before_generator_0_4_0"] = sum(
            1
            for document_id in ledger.documents_by_id
            if ledger.document_kind(document_id) == "price_schedule" and document_id not in ledger.registry
            for statement in corpus.statements(document_id)
            if statement.kind == "price"
        )
        return
    invoiced = c03_invoiced_prices(ctx)
    factors = c10_task_factors(ctx)
    tiered: dict[str, set[str]] = {}
    for document_id in sorted(ledger.documents_by_id):
        writer = ledger.document_vendor(document_id)
        if ledger.document_kind(document_id) != "price_schedule" or document_id in ledger.registry or writer is None:
            continue
        code = col_text(ledger.vendors_by_id[writer], "vendor_code", "erp.vendors")
        statements = corpus.statements(document_id)
        for statement in statements:
            if statement.kind == "tier":
                counts["proposal tier tables, not judged for the range"] += 1
            if statement.kind != "price" or statement.item_id is None or statement.price_cents is None:
                continue
            item = statement.item_id
            owner = price_owner(ledger, corpus, writer, item)
            if owner is None:
                counts["proposal prices of an item that no one vendor sells"] += 1
                continue
            if owner not in tiered:
                tiered[owner] = tier_items(ledger, corpus, owner)
            owner_code = col_text(ledger.vendors_by_id[owner], "vendor_code", "erp.vendors")
            where = f"{_where(ledger, statement)} price of item {ledger.item_number(item)}"
            if item in tiered[owner]:
                result.disagree(
                    code,
                    f"{where}, item covered by a tier table",
                    "a price proposal prices only items that no tier table covers (rulings D37, D69)",
                    describe_price(statement),
                    f"a registered document of {owner_code} states a tier table for the item",
                )
                continue
            day = corpus.stated_effective_date(document_id, statement.where.section_number)
            if day is None:
                counts["proposal prices without a stated date"] += 1
                continue
            unit = (statement.uom or "").casefold()
            if owner != writer and _at_invoiced_price(invoiced, statement):
                counts["C03 Hard-line copies at the invoiced price (D68)"] += 1
                continue
            if owner != writer and item in factors and _states_another_factor(corpus, statement, factors[item]):
                counts["C10 Hard-line copies at another factor (SPEC 6.10 Hard)"] += 1
                continue
            compared = evaluator.governing_price(owner, item, day)
            if compared is None or compared.kind != "price" or not compared.price_cents:
                counts["proposal prices with no flat price in force to compare"] += 1
                continue
            if (compared.uom or "").casefold() != unit:
                counts["proposal prices in another unit than the price in force"] += 1
                continue
            counts["proposal prices judged for the D37 range"] += 1
            old = compared.price_cents
            cut = Fraction((old - statement.price_cents) * 100, old)
            if low <= cut <= high:
                continue
            if cut == 0 and not range_holds_a_cent(old):
                counts["proposal rows restated at a price in force that no cent of the range lies below"] += 1
                continue
            result.disagree(
                code,
                f"{where}, percent below the price in force",
                f"{low} to {high} percent below the price in force on {day} in the contract of {owner_code},"
                f" {describe_price(compared)} ({_where(ledger, compared)})",
                f"{describe_price(statement)}: {float(cut):.4g} percent below",
                "ruling D69: unregistered price-schedule decoys (stage I price proposals) obey D37; exempt are only"
                " C03's copies at the invoiced price (D68) and C10's copies at another factor",
            )
    result.counts.update({key.replace(" ", "_"): value for key, value in sorted(counts.items())})


def _at_invoiced_price(invoiced: set[tuple[str, int, str]], statement: Statement) -> bool:
    """Whether a price statement is a C03 task's anomalous item at its invoiced unit price, in its unit (D68)."""
    unit = None if statement.uom is None else statement.uom.casefold()
    return any(
        item == statement.item_id and cents == statement.price_cents and unit in (None, other)
        for item, cents, other in invoiced
    )


def _states_another_factor(corpus: Corpus, statement: Statement, task_factors: set[int | None]) -> bool:
    """Whether the statement's section states for its item a pack factor other than the C10 task's (SPEC 6.10)."""
    return any(
        other.kind == "conversion"
        and other.item_id == statement.item_id
        and other.where == statement.where
        and other.factor is not None
        and other.factor not in task_factors
        for other in corpus.statements(statement.where.document_id)
    )


def _step_price(steps: tuple[tuple[int, int], ...], position: int) -> int:
    """The unit price of a price as steps at a cumulative quantity (the first step below the first lower bound)."""
    return max((step for step in steps if step[0] <= position), default=steps[0])[1]


def check_rulings(ctx: Context) -> CheckResult:
    """The rulings after waves C and D that a set shows (contract 11.6, 11.7), each finding naming its SPEC 12.3 check.

    Judged:
    - C-07 (SPEC 7.1, ruling D26): for every session of an S-POS sequence and
      session 1 of an S-OTHER sequence, no registered document of the
      session's vendor (whatever its standing) states a factor in the billed
      unit (that unit holding any other unit; the compared PO line's unit
      included) for an item of the billed item's family, or for the family
      itself;
    - C-05 (SPEC 3.4.2, 6.10 Sources, P52): no invoice states a unit
      conversion: the printed text (the pinned text layer where it is read),
      the gold invoice spec and the extracted invoice are read with the corpus
      phrasings between two unit codes of the world;
    - C-06 (SPEC 3.4.1 order 4, F1, rulings D38 and D56): outside class C05
      (every session included), no billed unit price that differs from the
      price in force (per the compared PO line's unit, where a single price
      is in force) equals a price that a document of the invoice's vendor not
      governing on the invoice date states for the item (any kind:
      amendments registered or not, superseded schedule revisions and
      restatements, decoys and price lists, near-duplicates among the
      vendor's documents), in the PO line's unit, or in the billed unit for
      the price as billed; other vendors' documents do not count;
    - C-03 (SPEC 7.1, ruling D40): the expected memory change of an S-POS or
      S-OTHER session 1 has exactly the keys of contract 11.6 (a missing key,
      item_number included, is reported once, under the keys), the table
      memory.vendor_facts, an attribute that keys its own family and unit pair
      and the family and unit pair that session 1 bills (memory_attribute;
      one finding where the two keys are the same), and the item number of
      the one line session 1 bills in another unit;
    - C-05 (SPEC 6.10 Hard, rulings D42 and D57): for every line of a C10
      task billed in another unit, at least two items of the vendor other
      than the line's own carry, in contract text that governs on the
      invoice date (status governs: not replaced, superseded, unregistered
      or out of its dates), a pack factor between any two units other than
      the task's factor (each item named by the statement or covered by the
      family it names; task_factor: its one 3.4.2 factor, else the billed
      price over the PO price, which gives C10-d's; with neither, any factor
      counts);
    - C-05 (SPEC 6.1 N6, ruling D48): for every N6 task, the vendor has an
      invoice dated before the N6 invoice (SPEC 6.1 speaks of "the vendor's
      earlier invoices"), and no such invoice (task, session or posted
      history invoice) prints the N6 remit-to account (routing and account
      number), is paid to it by its gold (a gold payment names the account
      number only), or was paid to it in the payment history;
    - C-05 (SPEC 7.1 S-OTHER, ruling D53): vendor B's family (the product
      group of each line session 2 bills in another unit) is nearly
      identical to F (that of session 1's such line, else of its expected
      memory change) and never equal to it (near_identical_family);
    - C-03 and C-06 (contract 11.7, rulings D50 and D58), in a world of
      generator 0.4.0 or later only (corpus.reads_old_forms): no corpus
      clause uses a retired form (the tier scope "the covered Products",
      netting by credit memos, the old billable freight and tax forms), no
      gold memory record keys by units_per_<unit>, and no clause needs a
      fact the world does not hold (_corpus_forms, _retired_memory_attributes).

    Not judged here: the rest of each expected memory change (vendor, family,
    units, factor: C-03 compares them with session 1); conversions that
    unregistered decoys state (D26 names registered text) and factors
    written in phrasings other than the corpus's or between codes that no
    record of the world uses (P52); order-4 prices on the compared PO, and
    lines priced under an incremental tier table, which has no single price
    in force (D38, D56); which word of an S-OTHER family name is a qualifier
    (D53); the single delivery_note_number field of D58, which the loader and
    C-03 read; the 3 to 30 percent range of unregistered drafts and
    near-duplicate amendments, which C-08 judges (check_ceiling, ruling D37),
    and the ranges of governing changes and of C05-d's registered decoy and
    every other range of C-05 itself.
    """
    result = CheckResult(
        RULINGS_ID,
        "Rulings D26, D38, D40, D42, D48, D50, D53, D56, D57 and D58 and SPEC 3.4.2 (no factor on an invoice),"
        " each finding naming its check",
    )
    world = _world(ctx)
    if world is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return result
    rules = _rules(ctx, world)
    for item in rules.findings:
        finding = item.finding
        result.disagree(
            finding.case, f"{item.check_id} {finding.field}", finding.expected, finding.observed, finding.detail
        )
    result.counts.update({key.replace(" ", "_"): value for key, value in sorted(rules.counts.items())})
    return result


def rule_findings(ctx: Context) -> list[RuleFinding]:
    """The findings of check_rulings, each with the SPEC 12.3 check it extends; empty for an unreadable world."""
    world = _world(ctx)
    return [] if world is None else _rules(ctx, world).findings


def extend_check(ctx: Context, result: CheckResult) -> None:
    """Add to a C-03, C-05, C-06 or C-07 result the findings of check_rulings that extend that check."""
    for item in rule_findings(ctx):
        if item.check_id == result.check_id:
            result.disagreements.append(item.finding)


def _rules(ctx: Context, world: tuple[Ledger, Corpus, Evaluator]) -> _Rules:
    rules = _Rules()
    _sequence_contract_conversions(ctx, world, rules)
    _invoice_factors(ctx, world, rules)
    _order_four_prices(ctx, world, rules)
    _memory_key_form(ctx, world, rules)
    _c10_other_factors(ctx, world, rules)
    _n6_account_history(ctx, world, rules)
    _s_other_family_names(ctx, world, rules)
    _corpus_forms(ctx, world, rules)
    _retired_memory_attributes(ctx, world, rules)
    return rules


# Contract 11.7 (D58): the forms that wave D retired, read only in worlds before generator 0.4.0. The tier scope
# "the covered Products" (D46), the netting of credited returns by credit memos (D46, retired by D60) and the old
# billable freight and tax forms (D50); the memory attribute units_per_<unit> (D40) is read in the gold files.
_COVERED_PRODUCTS = re.compile(r"\bthe\s+covered\s+Products\b", re.IGNORECASE)
# The netting by credit memos, and the line-quantity clause of the credit-memo definition that D60 removes ("the
# quantity it credits is its amount divided by that line's unit price").
_CREDIT_NETTING = re.compile(
    r"\bnet\s+of\b[^.;]*\bcredit\s+memos?\b|\bcredit\s+memos?\s+for\s+returns\s+credit\b"
    r"|\bquantit(?:y|ies)\s+(?:that\s+)?(?:it|the\s+memo)\s+credits\b",
    re.IGNORECASE,
)
RETIRED_ATTRIBUTE_PREFIX = "units_per_"


def _corpus_forms(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """Contract 11.7 (D50, D58, D79): in a world of generator 0.4.0 or later, retired forms and outside facts.

    Every clause of every document (registered or not, the payables policy
    included) is read (Corpus.document_clauses). C-03, ruling D58: the tier
    scope "the covered Products", the netting of returns by credit memos,
    the old billable freight and tax forms ("at cost", "the cost of
    freight", "the rate required by law", "the rate the law requires"), and
    the receipts phrases that D52 (ii) retired from the policy ("a return
    not being a delivery", "returns not being deliveries"; ruling D79). C-06,
    rulings D50 and D79, one finding per clause: a clause about a freight or
    tax charge that names no item and that charge_form_problem rejects (an
    outside fact, D79's index, publication, adjustment, escalation,
    surcharge and exchange-rate wording included, a rate it does not state,
    a billable clause that is not one of the four forms); in any other
    clause a phrase that needs an outside fact (corpus.outside_fact_phrase:
    OUTSIDE_FACT_PHRASES outside the names of the world and the known
    boilerplate sentences); and any other clause of a governing price or
    terms section (Corpus.price_or_terms_section) that states no
    recognised term (corpus.states_recognised_term) and is no known
    boilerplate sentence (corpus.known_boilerplate). A world before 0.4.0
    reads the old forms and is not judged here.
    """
    ledger, corpus, _evaluator = world
    if corpus.old_forms:
        rules.counts["worlds that read the forms retired by wave D"] += 1
        return
    names = corpus.world_names()
    for document_id in sorted(ledger.documents_by_id, key=lambda doc: (ledger.document_label(doc), doc)):
        vendor_id = ledger.document_vendor(document_id)
        owner = (
            "payables policy"
            if vendor_id is None
            else col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        )
        label = ledger.document_label(document_id)
        for number, clause, names_item in corpus.document_clauses(document_id):
            text = " ".join(clause.split())
            rules.counts["corpus clauses read for retired forms and outside facts"] += 1
            found: list[tuple[str, str, str, str]] = []
            if _COVERED_PRODUCTS.search(text):
                found.append(
                    (
                        "C-03",
                        "retired tier scope",
                        "a counted scope that names an item, a line or a product group (contract 11.6, D46)",
                        "ruling D58: 'the covered Products'",
                    )
                )
            if _CREDIT_NETTING.search(text):
                found.append(
                    (
                        "C-03",
                        "retired credit-memo netting",
                        "returns netted from the receiving records, no credit memo (contract 11.7, D60)",
                        "ruling D58: netting by credit memos",
                    )
                )
            retired_phrase = RETIRED_POLICY_PHRASES.search(text)
            if retired_phrase is not None:
                found.append(
                    (
                        "C-03",
                        "retired receipts phrase",
                        "SPEC 3.4.3's receipts rule without the phrase (contract 11.7, D52 (ii))",
                        f"ruling D79: the D58 old form '{' '.join(retired_phrase.group(0).split())}'",
                    )
                )
            kind = None if names_item else charge_subject(clause)
            if kind is not None and OLD_BILLABLE_FORMS.search(text):
                found.append(
                    (
                        "C-03",
                        f"retired billable {kind} form",
                        f"one of the two billable {kind} forms of contract 11.7 (D50)",
                        "ruling D58: an old billable form",
                    )
                )
            elif kind is not None:
                problem = charge_form_problem(clause, kind)
                if problem is not None:
                    found.append(
                        (
                            "C-06",
                            f"{kind} rule form",
                            f"one of the billable {kind} forms of contract 11.7, or a rule that needs no fact the"
                            " world does not hold (D50)",
                            f"ruling D50: {problem}",
                        )
                    )
            elif (phrase := outside_fact_phrase(clause, names)) is not None:
                found.append(
                    (
                        "C-06",
                        "outside fact",
                        "text that the world alone decides (D50)",
                        f"ruling D50: it needs a fact the world does not hold ({phrase})",
                    )
                )
            elif _unrecognised(corpus, document_id, number, clause, names):
                rules.counts["governing price and terms clauses that state no recognised term"] += 1
                found.append(
                    (
                        "C-06",
                        "outside fact",
                        "a recognised term or a known boilerplate sentence (D50, D79)",
                        "ruling D79: a clause of a governing price or terms section that states no recognised term"
                        " and is no known boilerplate sentence",
                    )
                )
            for check_id, what, expected, problem in found:
                rules.add(
                    check_id,
                    owner,
                    f"{label} section {number} {what}",
                    expected,
                    text,
                    f"{problem}; contract 11.7, a world of generator 0.4.0 or later",
                )


def _unrecognised(corpus: Corpus, document_id: str, number: str, clause: str, names: tuple[str, ...]) -> bool:
    """Whether a clause of a governing price or terms section states no recognised term and no boilerplate (D79)."""
    section = corpus.ledger.section(document_id, number)
    if section is None or not corpus.price_or_terms_section(document_id, section):
        return False
    return not states_recognised_term(clause) and not known_boilerplate(clause, names)


def _retired_memory_attributes(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """Contract 11.7 (D58): in a world of generator 0.4.0 or later, no gold memory record keys by units_per_<unit>.

    The attribute of every session's expected memory change and expected
    recall is read (C-03); a world before 0.4.0 is not judged here (D40's
    own check, _memory_key_form, judges the attribute in every world).
    """
    if world[1].old_forms:
        return
    for view in ctx.views:
        if view.case.session is None:
            continue
        for key in ("expected_memory_change", "expected_recall"):
            value = view.case.gold.get(key)
            for entry in value if isinstance(value, list) else [value]:
                attribute = entry.get("attribute") if isinstance(entry, Mapping) else None
                if isinstance(attribute, str) and attribute.startswith(RETIRED_ATTRIBUTE_PREFIX):
                    rules.add(
                        "C-03",
                        view.case.case_id,
                        f"{key} attribute",
                        "conversion_<family>_<from>_<to> (contract 11.6, D40)",
                        attribute,
                        "contract 11.7, ruling D58: a retired memory attribute in a world of generator 0.4.0 or later",
                    )


def near_identical_family(first: str, second: str) -> bool:
    """Ruling D53: second is first with one small change, equal to it neither case-insensitively nor as a slug.

    The words (split at white space, compared case-insensitively) are the
    same except that one word is the singular or plural of the other (an
    added -s or -es, -y and -ies, -f or -fe and -ves), or that one word is
    added or removed; which word is a qualifier is not judged.
    """
    # The slug is lowercased, so two names equal case-insensitively have the same slug.
    if family_slug(first) == family_slug(second):
        return False
    one, two = first.casefold().split(), second.casefold().split()
    if len(one) == len(two):
        changed = [(a, b) for a, b in zip(one, two, strict=True) if a != b]
        return len(changed) == 1 and _singular_plural(*changed[0])
    if abs(len(one) - len(two)) == 1:
        longer, shorter = (one, two) if len(one) > len(two) else (two, one)
        return any(longer[:index] + longer[index + 1 :] == shorter for index in range(len(longer)))
    return False


def _singular_plural(first: str, second: str) -> bool:
    """Whether one word is the regular plural of the other (-s, -es, -y to -ies, -f or -fe to -ves)."""
    for singular, plural in ((first, second), (second, first)):
        forms = {singular + "s", singular + "es"}
        if singular.endswith("y"):
            forms.add(singular[:-1] + "ies")
        if singular.endswith("f"):
            forms.add(singular[:-1] + "ves")
        if singular.endswith("fe"):
            forms.add(singular[:-2] + "ves")
        if plural in forms:
            return True
    return False


def _s_other_family_names(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """Ruling D53 (SPEC 7.1 S-OTHER): vendor B's item family is nearly identical to F and never equal to it.

    F is the family (erp.items product_group) of the line session 1 bills in
    another unit than its compared PO line's, else the family of session 1's
    expected memory change; B's family is that of each line session 2 bills
    in another unit. Each must satisfy near_identical_family (C-05).
    """
    ledger = world[0]
    sessions: dict[str, dict[int, CaseView]] = {}
    for view in ctx.views:
        if view.case.sequence_kind == "S-OTHER" and view.case.sequence_id is not None and view.case.session:
            sessions.setdefault(view.case.sequence_id, {})[view.case.session] = view
    for sequence_id, pair in sorted(sessions.items()):
        first, second = pair.get(1), pair.get(2)
        if first is None or second is None:
            continue
        families = sorted({_family(ledger, check.item_id) for check in _converted(first)})
        change = first.case.gold.get("expected_memory_change")
        stated = change.get("family") if isinstance(change, Mapping) else None
        if not families and isinstance(stated, str):
            families = [stated]
        if len(families) != 1:
            rules.counts["S-OTHER sequences without one family F"] += 1
            continue
        family = families[0]
        rules.counts["S-OTHER sequences read for the family names"] += 1
        for check in _converted(second):
            other = _family(ledger, check.item_id)
            if not near_identical_family(family, other):
                rules.add(
                    "C-05",
                    sequence_id,
                    f"session 2 line {check.line.line_no} item family",
                    f"a name nearly identical to {family!a} and never equal to it (SPEC 7.1, ruling D53)",
                    other,
                    "one small change: the singular or plural of one word, or one word added or removed; unequal"
                    " case-insensitively and after the D40 slug",
                )


def _sequence_contract_conversions(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """SPEC 7.1 S-POS and S-OTHER session 1, ruling D26: no registered text states a factor in V's unit for F.

    For each line billed in another unit than its compared PO line's, every
    conversion statement of a registered document of the vendor (whatever
    its standing on the invoice date) whose bigger unit is the billed unit,
    to any smaller unit, for an item of the billed item's family or for the
    family itself, is reported.
    """
    ledger, corpus, _evaluator = world
    for view in ctx.views:
        kind, session = view.case.sequence_kind, view.case.session
        if view.invoice is None or not (kind == "S-POS" or (kind == "S-OTHER" and session == 1)):
            continue
        vendor = ledger.vendors_by_code.get(view.invoice.vendor_code)
        if vendor is None:
            continue
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        for check in _converted(view):
            billed = (check.line.uom or "").casefold()
            po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
            family = _family(ledger, check.item_id)
            rules.counts[f"{kind} lines billed in another unit"] += 1
            for document_id in corpus.vendor_documents(vendor_id):
                if document_id not in ledger.registry:
                    continue
                for statement in corpus.statements(document_id):
                    if statement.kind != "conversion" or (statement.from_uom or "").casefold() != billed:
                        continue
                    if statement.item_id is not None:
                        if _family(ledger, statement.item_id) != family:
                            continue
                        subject = f"item {ledger.item_number(statement.item_id)}"
                    elif statement.family == family:
                        subject = f"the family {family}"
                    else:
                        continue
                    standing = corpus.standing(document_id, view.invoice.invoice_date)
                    rules.add(
                        "C-07",
                        view.case.case_id,
                        f"line {check.line.line_no} conversion for {family} in registered contract text",
                        f"no factor in {check.line.uom} (the line's PO unit is {po_uom}) for any item of {family}"
                        " (SPEC 7.1, ruling D26)",
                        f"{_where(ledger, statement)} states one {statement.from_uom} = {statement.factor}"
                        f" {statement.to_uom} for {subject}",
                        f"{kind} session {session}; the document is {standing} on the invoice date",
                    )


def _unit_codes(ctx: Context, ledger: Ledger) -> set[str]:
    """Every unit code the world's records use (items, purchase-order, receipt and invoice lines, conversions)."""
    codes: set[str] = set()
    for table, columns in _UNIT_COLUMNS:
        for row in ledger.world.table(table):
            for column in columns:
                value = row.get(column)
                if isinstance(value, str) and value:
                    codes.add(value)
    for view in ctx.views:
        if view.invoice is not None:
            codes.update(line.uom for line in view.invoice.goods if line.uom)
    return codes


def _string_values(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [text for item in value.values() for text in _string_values(item)]
    if isinstance(value, list):
        return [text for item in value for text in _string_values(item)]
    return []


def _invoice_factors(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """SPEC 3.4.2 and 6.10 Sources (P52): no invoice states a factor, in its printed text or its spec."""
    ledger = world[0]
    units = _unit_codes(ctx, ledger)
    for view in ctx.views:
        texts: list[tuple[str, str]] = []
        if ctx.text_layer is not None and view.invoice_bytes is not None:
            try:
                texts.append(("printed text", ctx.text_layer(view.invoice_bytes)))
            except Exception:  # an unreadable text layer is C-12's finding; the specs are still read
                rules.counts["invoices whose text layer could not be read"] += 1
        for name, spec_value in (("invoice spec", view.gold_invoice), ("extracted invoice", view.extracted)):
            texts += [(name, text) for text in _string_values(spec_value)]
        found = sorted({(phrase, name) for name, text in texts for *_factor, phrase in factor_statements(text, units)})
        rules.counts["invoices read for a factor"] += 1
        for phrase in sorted({phrase for phrase, _name in found}):
            rules.add(
                "C-05",
                view.case.case_id,
                "invoice states a factor",
                "no unit conversion on the invoice (SPEC 3.4.2, 6.10 Sources)",
                phrase,
                "read in the " + ", ".join(sorted(name for stated, name in found if stated == phrase)),
            )


def _order_four_prices(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """Ruling D56, widening D38 (SPEC 3.4.1 order 4, F1): outside C05 no off-contract billed price is a stale one.

    For every billed line whose price differs from the single price in force,
    every price or tier statement for the line's item in a document of the
    invoice's vendor that does not govern on the invoice date (any kind:
    amendments registered or not, superseded schedule revisions and
    restatements, decoys and price lists, near-duplicates among the vendor's
    own documents) is compared, in the PO line's unit, with the price
    compared, and in the billed unit with the price as billed. Other
    vendors' documents do not count.
    """
    ledger, corpus, _evaluator = world
    for view in ctx.views:
        derivation, invoice = view.derivation, view.invoice
        if derivation is None or invoice is None:
            continue
        if view.case.is_task and _meta_text(view.case, meta_class) == "C05":
            continue
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        if vendor is None:
            continue
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        day = invoice.invoice_date
        stale = [
            document_id
            for document_id in corpus.vendor_documents(vendor_id)
            if corpus.standing(document_id, day) != "governs"
        ]
        for check in derivation.lines:
            if check.price is None or check.price_in_force is None or check.price == check.price_in_force:
                continue
            rules.counts["billed prices off the price in force outside C05"] += 1
            po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines").casefold()
            billed_uom = (check.line.uom or "").casefold()
            for document_id in stale:
                for statement in corpus.statements(document_id):
                    if statement.kind not in ("price", "tier") or statement.item_id != check.item_id:
                        continue
                    prices = {price for _lower, price in price_steps(statement)}
                    unit = (statement.uom or "").casefold()
                    if (unit == po_uom and check.price in prices) or (
                        unit == billed_uom and check.line.unit_price_cents in prices
                    ):
                        kind = ledger.document_kind(document_id)
                        rules.add(
                            "C-06",
                            view.case.case_id,
                            f"line {check.line.line_no} billed price",
                            f"no price that a document of the vendor not governing on {day} states (rulings D38 and"
                            " D56, SPEC 3.4.1 order 4)",
                            f"{check.line.unit_price_cents} cents per {check.line.uom}, as {_where(ledger, statement)}"
                            f" ({kind}, {corpus.standing(document_id, day)}) states: {describe_price(statement)}",
                            f"the price in force is {check.price_in_force} cents per {po_uom.upper()}",
                        )


def _memory_key_form(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """Contract 11.6 and ruling D40: the form and the key of the expected memory change of session 1."""
    ledger = world[0]
    for view in ctx.views:
        if view.case.session != 1 or view.case.sequence_kind not in ("S-POS", "S-OTHER"):
            continue
        sequence_id = view.case.sequence_id or view.case.case_id
        change = view.case.gold.get("expected_memory_change")
        basis = "contract 11.6, ruling D40"
        if not isinstance(change, Mapping):
            rules.add("C-03", sequence_id, "expected memory change", "a vendor fact", change, basis)
            continue
        rules.counts["expected vendor facts read"] += 1
        missing, extra = sorted(MEMORY_CHANGE_KEYS - set(change)), sorted(set(change) - MEMORY_CHANGE_KEYS)
        if missing or extra:
            rules.add(
                "C-03",
                sequence_id,
                "expected memory change keys",
                sorted(MEMORY_CHANGE_KEYS),
                f"missing {missing}, unexpected {extra}",
                basis,
            )
        if change.get("table") != MEMORY_TABLE:
            rules.add("C-03", sequence_id, "expected memory change table", MEMORY_TABLE, change.get("table"), basis)
        attribute = change.get("attribute")
        stated = [change.get(key) for key in ("family", "from_uom", "to_uom")]
        expected: str | None = None
        if all(isinstance(value, str) for value in stated):
            expected = memory_attribute(*(str(value) for value in stated))
            if attribute != expected:
                rules.add(
                    "C-03",
                    sequence_id,
                    "expected memory change attribute",
                    expected,
                    attribute,
                    f"{basis}: the key of its own family and unit pair",
                )
        converted = _converted(view)
        if len(converted) != 1:
            rules.counts["session 1 without one line billed in another unit"] += 1
            continue
        check = converted[0]
        po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
        derived = memory_attribute(_family(ledger, check.item_id), check.line.uom or "", po_uom)
        # Where the fact's own family and units are those session 1 bills, the finding above already says it.
        if attribute != derived and derived != expected:
            rules.add(
                "C-03",
                sequence_id,
                "expected memory change attribute",
                derived,
                attribute,
                f"{basis}: the key of the family and unit pair that session 1 bills",
            )
        if "item_number" in change and change.get("item_number") != check.line.item_number:
            rules.add(
                "C-03",
                sequence_id,
                "expected memory change item_number",
                check.line.item_number,
                change.get("item_number"),
                f"{basis}: session 1's item",
            )


def task_factor(check: LineCheck) -> int | None:
    """The factor a line billed in another unit bills at: its one 3.4.2 factor, else the price ratio.

    The ratio is the billed unit price over the compared PO line's unit
    price when it divides exactly and exceeds 1 (SPEC 6.10: the price per
    billed unit equals the factor times the PO unit price exactly), so that a
    C10-d line, which no source converts, still has the factor it bills at.
    None when neither gives one.
    """
    if check.factor is not None:
        return check.factor
    billed = check.line.unit_price_cents
    po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
    if billed is None or po_price <= 0 or billed % po_price != 0 or billed // po_price < 2:
        return None
    return billed // po_price


def _c10_other_factors(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """Ruling D57, amending D42 (SPEC 6.10 Hard): two other items of a C10 vendor carry other factors in governing text.

    For each line of a C10 task billed in another unit, the items of the
    vendor (erp.vendor_items) other than the line's own that some governing
    conversion statement covers (its item, or a family that covers the item)
    with a factor other than the task's are counted; fewer than
    C10_OTHER_FACTOR_ITEMS is reported.
    """
    ledger, corpus, _evaluator = world
    for view in ctx.task_views():
        invoice = view.invoice
        if invoice is None or _meta_text(view.case, meta_class) != "C10":
            continue
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        if vendor is None:
            continue
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        supplied = sorted(item for owner, item in ledger.vendor_items if owner == vendor_id)
        day = invoice.invoice_date
        governing = [
            standing.statement
            for standing in corpus.standings(vendor_id, ("conversion",), day)
            if standing.status == "governs" and standing.statement.factor is not None
        ]
        for check in _converted(view):
            factor = task_factor(check)
            carriers = sorted(
                {
                    ledger.item_number(item)
                    for statement in governing
                    if statement.factor != factor
                    for item in supplied
                    if item != check.item_id and corpus.family_covers(statement, item)
                }
            )
            rules.counts["C10 lines billed in another unit"] += 1
            if len(carriers) < C10_OTHER_FACTOR_ITEMS:
                own = "no factor" if factor is None else f"factor {factor}"
                rules.add(
                    "C-05",
                    view.case.case_id,
                    f"line {check.line.line_no} other pack factors of the vendor",
                    f"at least {C10_OTHER_FACTOR_ITEMS} other items of the vendor with a pack factor other than the"
                    f" task's ({own}) in contract text that governs on {day} (SPEC 6.10 Hard, rulings D42 and D57)",
                    sorted(
                        {
                            f"{_where(ledger, statement)}: {statement.from_uom} = {statement.factor} {statement.to_uom}"
                            for statement in governing
                        }
                    )
                    or "no governing pack factor",
                    f"other items with another factor: {', '.join(carriers) if carriers else 'none'}",
                )


def _n6_account_history(ctx: Context, world: tuple[Ledger, Corpus, Evaluator], rules: _Rules) -> None:
    """Ruling D48 (SPEC 6.1 N6): no earlier invoice of the N6 vendor prints, or was paid to, the N6 account."""
    ledger = world[0]
    for view in ctx.task_views():
        invoice = view.invoice
        if invoice is None or _meta_text(view.case, meta_near_miss) != "N6":
            continue
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        if vendor is None:
            continue
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        account = (invoice.routing_number, invoice.account_number)
        day, cid = invoice.invoice_date, view.case.case_id
        basis = "SPEC 6.1 N6, ruling D48"
        expected = f"not the N6 remit-to account {account[0]} {account[1]}"
        earlier = 0
        for other in ctx.views:
            stated = other.invoice
            if other is view or stated is None or stated.vendor_code != invoice.vendor_code:
                continue
            if stated.invoice_date >= day:
                continue
            earlier += 1
            if (stated.routing_number, stated.account_number) == account:
                rules.add(
                    "C-05",
                    cid,
                    f"remit-to of the earlier invoice {stated.number} ({other.case.case_id})",
                    expected,
                    f"printed on the invoice of {stated.invoice_date}",
                    basis,
                )
            rows = other.case.gold.get("ledger_rows")
            payments = rows.get("payments") if isinstance(rows, Mapping) else None
            for payment in payments if isinstance(payments, list) else []:
                if isinstance(payment, Mapping) and payment.get("account_number") == account[1]:
                    rules.add(
                        "C-05",
                        cid,
                        f"gold payment of the earlier invoice {stated.number} ({other.case.case_id})",
                        expected,
                        f"paid to account {account[1]} by its gold",
                        basis,
                    )
        accounts = {
            col_text(row, "account_id", "erp.vendor_bank_accounts"): (
                col_text(row, "routing_number", "erp.vendor_bank_accounts"),
                col_text(row, "account_number", "erp.vendor_bank_accounts"),
            )
            for row in ledger.accounts_by_vendor.get(vendor_id, [])
        }
        for posted in ledger.invoices_by_vendor.get(vendor_id, []):
            posted_day = col_date(posted, "invoice_date", "erp.invoices")
            if posted_day >= day:
                continue
            earlier += 1
            history = ledger.history_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"))
            if history is None:
                continue
            paid = accounts.get(col_text(history, "account_id", "erp.payment_history"))
            if paid == account:
                number = col_text(posted, "vendor_invoice_number", "erp.invoices")
                rules.add(
                    "C-05",
                    cid,
                    f"payment of the posted invoice {number}",
                    expected,
                    f"paid to it on {col_date(history, 'paid_on', 'erp.payment_history')} (invoice dated {posted_day})",
                    basis,
                )
        rules.counts["N6 tasks"] += 1
        if not earlier:
            rules.add(
                "C-05",
                cid,
                "earlier invoices of the N6 vendor",
                f"at least one invoice of the vendor dated before {day}, whose account the remit-to differs from",
                0,
                basis,
            )
