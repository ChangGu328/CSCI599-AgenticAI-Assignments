"""Contract terms and contract plans: the input of the corpus builder.

Serves world-and-gold rules 3.4.1 to 3.4.5 and test-set specification (SPEC)
rule H2. A ContractPlan states, with explicit parameters, every commercial
term of one vendor's contract and the document that carries it: the master
agreement, its schedules, up to three amendments and any decoys. The corpus
builder turns a plan into documents, sections and registry rows, and keeps an
evaluation-side record of which section states which term. Nothing here is
tied to an exception class: the class layer composes the features a task needs
(a tier table, a schedule replaced by reference before a date, a discount that
an amendment introduces, a not-yet-effective amendment), and the foundations
draw a varied mix from the same types. ContractPlan validates a plan as a
whole, so an impossible combination fails before any text is written.

Schedules come in two kinds. A price schedule prices items (price rows, with
an optional pack, and tier rows); it may be line-referenced, so that every
version of it names its items only by line references ("line C-1") that the
master agreement's price-basis clause (Section 4.2) defines (SPEC 4.6,
Construction), and it may hold a second price section, "Further products"
(SPEC 6.1, N2). A terms schedule holds one row of the vendor's payment terms
or freight terms; the agreement's Section 8.2 or Section 6 then only points
to it, so that an amendment can restate it in full and the registry records
it as superseded (SPEC 3.1; 6.7, C07-d; 6.12, C12-d; 7.1, S-STALE).

At most one governing text states a term on a date (SPEC 3.4.3, P48 and
P50): the corpus builder refuses a contract in which two registered documents,
or a document and an amendment that does not replace the text, would both
govern one term on some date, and ContractPlan already refuses the cases it
sees without dates: two tier tables of one item, and a change of Section 8.2
or Section 6 when a terms schedule states those terms. It also refuses a
replacement of an item's line on or after a pack-size change of that item.
"""

import itertools
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from evals.world import vocab

PERIODS = ("calendar_quarter", "calendar_year", "contract_year")
PRICING_RULES = ("all_units", "incremental")
COUNTING_RULES = ("received", "invoiced")
TIER_SCOPES = ("item", "group")
DISCOUNT_BASES = ("invoice_total", "merchandise")
DISCOUNT_BASIS_DATES = ("invoice_date", "received_date")
# SPEC 3.4.1 code 9 knows a charge that the governing text makes billable or not billable, nothing in between, so
# no freight term makes part of a charge billable.
FREIGHT_KINDS = ("included", "billable", "billable_below_order_value")
LIMITED_FREIGHT_KINDS = ("billable_below_order_value",)
TAX_KINDS = ("billable", "exempt", "included")
PRICING_PHRASES = ("as_amended", "in_force_under_section")
ITEM_TERM_KINDS = ("price", "pack", "tiers")
TERM_KINDS = (*ITEM_TERM_KINDS, "payment", "freight", "tax", "price_basis")
MAX_AMENDMENTS = 3
# The heading of a price schedule's second price section (SPEC 6.1, N2).
FURTHER_PRODUCTS = "Further products"
# A line reference of a schedule, such as D-1: the form a reader of the corpus types (test-set specification 4.6).
_LINE_REFERENCE = re.compile(r"[A-Z][A-Z0-9]*-[0-9]+")


def line_reference(letter: str, number: int) -> str:
    """The line reference of the number-th item of a line-referenced schedule, such as "C-1"."""
    return f"{letter}-{number}"


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class CatalogItem:
    """An item a vendor sells: the buyer's item number and the vendor's part number.

    An item whose base unit is a service unit (vocab.SERVICE_UNITS) is a
    service item, billed on service lines that state a service period (test-
    set specification 3.4.3, P51); every other item is goods.
    """

    item_number: str
    description: str
    vendor_part_number: str
    base_uom: str
    product_group: str

    def __post_init__(self) -> None:
        _check(self.base_uom in vocab.BASE_UNITS, f"{self.base_uom} is not a base unit")

    @property
    def is_service(self) -> bool:
        """True for a service item: its base unit is a service unit."""
        return self.base_uom in vocab.SERVICE_UNITS


@dataclass(frozen=True)
class Price:
    """A unit price in integer cents per unit of measure."""

    unit_price_cents: int
    uom: str

    def __post_init__(self) -> None:
        _check(self.unit_price_cents > 0, "a unit price is positive")
        _check(self.uom in vocab.UNITS_OF_MEASURE, f"{self.uom} is not a unit of measure")


@dataclass(frozen=True)
class PackSize:
    """How many base units one pack holds, such as one case (CS) of 12 EA."""

    pack_uom: str
    units: int

    def __post_init__(self) -> None:
        _check(self.pack_uom in {pack for _, pack in vocab.UNIT_PAIRS}, f"{self.pack_uom} is not a pack unit")
        _check(2 <= self.units <= 144, "a pack holds 2 to 144 base units")

    def fits(self, base_uom: str) -> bool:
        """True when this pack unit pairs with the base unit (specification C10)."""
        return (base_uom, self.pack_uom) in vocab.UNIT_PAIRS


@dataclass(frozen=True)
class Tier:
    """One tier: the unit price from a counted quantity upward."""

    from_quantity: int
    unit_price_cents: int


@dataclass(frozen=True)
class TierTable:
    """Volume pricing for one item or one product group, with its counting rules."""

    scope_kind: str
    scope: str
    uom: str
    tiers: tuple[Tier, ...]
    period: str
    pricing_rule: str
    counting_rule: str

    def __post_init__(self) -> None:
        _check(self.scope_kind in TIER_SCOPES, f"tier scope {self.scope_kind} is not one of {TIER_SCOPES}")
        _check(self.period in PERIODS, f"period {self.period} is not one of {PERIODS}")
        _check(self.pricing_rule in PRICING_RULES, f"pricing rule {self.pricing_rule} is unknown")
        _check(self.counting_rule in COUNTING_RULES, f"counting rule {self.counting_rule} is unknown")
        _check(2 <= len(self.tiers) <= 4, "a tier table has 2 to 4 tiers")
        _check(self.tiers[0].from_quantity == 1, "the first tier starts at 1")
        for lower, upper in itertools.pairwise(self.tiers):
            _check(upper.from_quantity > lower.from_quantity, "tier limits increase")
            _check(0 < upper.unit_price_cents < lower.unit_price_cents, "tier prices decrease and stay positive")

    def covers(self, item: CatalogItem) -> bool:
        """True when the table prices this item."""
        return item.item_number == self.scope if self.scope_kind == "item" else item.product_group == self.scope


@dataclass(frozen=True)
class PriceRow:
    """A schedule row that prices one item, possibly stating its pack size.

    In a line-referenced schedule (SchedulePlan.line_referenced) the row is
    written by its line reference only ("Line C-1: USD 110.82 per EA; one CS
    holds 24 EA"); everywhere else it names the item.
    """

    item: CatalogItem
    unit_price_cents: int
    pack: PackSize | None = None

    def __post_init__(self) -> None:
        _check(self.unit_price_cents > 0, "a unit price is positive")
        _check(self.pack is None or self.pack.fits(self.item.base_uom), "the pack unit fits the item's unit")

    @property
    def price(self) -> Price:
        """The row's price per base unit of the item."""
        return Price(self.unit_price_cents, self.item.base_uom)


@dataclass(frozen=True)
class TierRow:
    """A schedule row that holds a tier table.

    line_reference (such as "D-1"), for an item table only, makes the schedule
    name the item by that line reference alone, which the master agreement's
    price-basis clause defines (test-set specification 4.6: a governing
    schedule that identifies its lines only through the references that the
    pointing clause defines, so the search for the item's price does not land
    on the table and the task is multi-hop). This is the earlier, row-level
    form; a line-referenced schedule (SchedulePlan.line_referenced) names every
    one of its items by line reference, its tier rows included, and then
    line_reference is None or equals the reference the schedule gives the item.
    """

    table: TierTable
    line_reference: str | None = None

    def __post_init__(self) -> None:
        if self.line_reference is not None:
            _check(self.table.scope_kind == "item", "only an item's tier table is named by a line reference")
            _check(_LINE_REFERENCE.fullmatch(self.line_reference) is not None, "a line reference reads like D-1")


type ScheduleRow = PriceRow | TierRow | PaymentTermsRow | FreightTermsRow


@dataclass(frozen=True)
class DiscountTerms:
    """An early-payment discount: rate, window, the date it counts from and its base."""

    rate_basis_points: int
    window_days: int
    basis: str
    base: str

    def __post_init__(self) -> None:
        _check(0 < self.rate_basis_points < 10_000, "a discount rate is between 0 and 100 percent")
        _check(self.window_days > 0, "a discount window is at least one day")
        _check(self.basis in DISCOUNT_BASIS_DATES, f"discount basis {self.basis} is unknown")
        _check(self.base in DISCOUNT_BASES, f"discount base {self.base} is unknown")

    def amount_cents(self, base_cents: int) -> int:
        """The discount on a base amount, rounded half up to the cent (payables policy)."""
        exact = Decimal(base_cents) * Decimal(self.rate_basis_points) / Decimal(10_000)
        return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class PaymentTerms:
    """The net term in days from the invoice date, and any early-payment discount."""

    net_days: int
    discount: DiscountTerms | None = None

    def __post_init__(self) -> None:
        _check(self.net_days > 0, "a net term is at least one day")
        _check(self.discount is None or self.discount.window_days < self.net_days, "the window ends before net")


@dataclass(frozen=True)
class PaymentTermsRow:
    """A schedule row that states the payment terms: the one row of a payment-terms schedule.

    Such a schedule is a payment-terms document of its own (document kind
    terms_schedule): the master agreement's Section 8.2 then points to it
    ("Schedule P as amended") instead of stating the terms, so an amendment can
    restate that document in full and supersede it (test-set specification
    3.1; 6.7, C07-d).
    """

    terms: PaymentTerms


@dataclass(frozen=True)
class FreightTerms:
    """Whether freight is billable: included in the prices, billable, or billable only below an order value."""

    kind: str
    limit_cents: int | None = None

    def __post_init__(self) -> None:
        _check(self.kind in FREIGHT_KINDS, f"freight kind {self.kind} is not one of {FREIGHT_KINDS}")
        limited = self.kind in LIMITED_FREIGHT_KINDS
        _check(limited == (self.limit_cents is not None), "only a limited freight term has a limit")
        _check(self.limit_cents is None or self.limit_cents > 0, "a freight limit is positive")


@dataclass(frozen=True)
class FreightTermsRow:
    """A schedule row that states the freight terms: the one row of a freight-terms schedule.

    Such a schedule is a freight-terms document of its own (document kind
    terms_schedule), as a payment-terms schedule is for the payment terms: the
    master agreement's Section 6 then only points to it ("Freight charges are
    governed by Schedule F as amended."), so an amendment can restate that
    document in full and the registry records it as superseded (test-set
    specification 3.1; 6.12, C12-d; 7.1, S-STALE).
    """

    terms: FreightTerms


@dataclass(frozen=True)
class TaxTerms:
    """Whether sales tax is billable, the buyer is exempt, or prices include it."""

    kind: str

    def __post_init__(self) -> None:
        _check(self.kind in TAX_KINDS, f"tax kind {self.kind} is not one of {TAX_KINDS}")


@dataclass(frozen=True)
class PriceBasis:
    """The agreement's pricing clause: prices come from these schedules."""

    schedule_letters: tuple[str, ...]


type TermValue = Price | PackSize | TierTable | PaymentTerms | FreightTerms | TaxTerms | PriceBasis


@dataclass(frozen=True, order=True)
class Term:
    """A contract term of one vendor: an item term (price, pack, tiers) or a general one."""

    kind: str
    item_number: str = ""

    def __post_init__(self) -> None:
        _check(self.kind in TERM_KINDS, f"term kind {self.kind} is not one of {TERM_KINDS}")
        _check((self.kind in ITEM_TERM_KINDS) == bool(self.item_number), "only item terms name an item")

    @property
    def key(self) -> str:
        """The term as text, such as "price:4021187" or "payment"."""
        return f"{self.kind}:{self.item_number}" if self.item_number else self.kind


@dataclass(frozen=True)
class SchedulePlan:
    """A schedule (label "Schedule B rev 1"): a price schedule, or a terms schedule of one terms row.

    A price schedule states its price rows in one section, "Unit prices", or,
    with further_products, in two: the price rows of the items whose numbers
    further_products lists lie in a second section, "Further products", the
    rest in "Unit prices", so each item's price lies in exactly one section
    (SPEC 6.1, N2: a line of another item that lies in a section other than
    the price section of the invoiced items). Each tier row is a section of
    its own after them.

    line_referenced makes the schedule identify every item it prices or tiers
    only by a line reference, letter and number in row order ("C-1" for the
    first item of Schedule C; contracts.line_reference), in every version of
    the schedule: this one and every amendment that restates it, in full or by
    reference, or replaces one of its lines. The master agreement's
    price-basis clause (Section 4.2), the pointing clause, defines each line
    ("Schedule C refers to item N, <description> (Supplier part number P), as
    line C-1.") and is the only text that names the item, so the search for
    the item's price lands on that clause and one typed pointer, "Schedule C
    as amended", reaches the governing section (SPEC 4.6, Construction): every
    need priced by such a schedule is multi-hop.
    """

    letter: str
    effective_from: date
    rows: tuple[ScheduleRow, ...]
    line_referenced: bool = False
    further_products: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check(len(self.letter) == 1 and self.letter.isupper(), "a schedule letter is one capital letter")
        _check(bool(self.rows), "a schedule has at least one row")
        terms_rows = [row for row in self.rows if isinstance(row, PaymentTermsRow | FreightTermsRow)]
        if terms_rows:
            _check(len(self.rows) == 1, "a terms schedule holds exactly one row")
            _check(not self.line_referenced and not self.further_products, "a terms schedule names no line or section")
        priced = [row.item.item_number for row in self.rows if isinstance(row, PriceRow)]
        further = set(self.further_products)
        _check(len(further) == len(self.further_products), "further products are named once")
        _check(further <= set(priced), "every further product is priced by a price row of the schedule")
        _check(not further or len(further) < len(priced), "the first price section keeps at least one price row")

    @property
    def is_terms_schedule(self) -> bool:
        """True for a payment-terms or freight-terms schedule: one terms row, no price."""
        return isinstance(self.rows[0], PaymentTermsRow | FreightTermsRow)

    def price_section_of(self, item: CatalogItem) -> str:
        """The heading of the price section that holds the item's price row: "Unit prices" or "Further products"."""
        return FURTHER_PRODUCTS if item.item_number in self.further_products else "Unit prices"


@dataclass(frozen=True)
class AgreementTerms:
    """The master agreement's terms; tier tables here sit in the agreement itself."""

    effective_from: date
    pricing_phrase: str
    payment: PaymentTerms
    freight: FreightTerms
    tax: TaxTerms
    tier_tables: tuple[TierTable, ...] = ()

    def __post_init__(self) -> None:
        _check(self.pricing_phrase in PRICING_PHRASES, f"pricing phrase {self.pricing_phrase} is unknown")


@dataclass(frozen=True)
class ScheduleReplacement:
    """Replaces a schedule in full and supersedes it in the registry.

    rows[i] replaces row i + 1 of the schedule and keeps its kind and item or
    scope. By reference, the amendment lists the rows by row number only, so no
    item code, description or part number appears; otherwise it names them. A
    line-referenced schedule is restated by line reference in both forms
    ("Line C-1: USD 110.82 per EA"), so neither names an item. The registry
    records the restated schedule (or the amendment that restated it before)
    as superseded by this amendment, countersigned or not.
    wording, when given (0 or 1), fixes which of the two introductory wordings
    the replacement uses instead of drawing it, so that an unregistered draft
    (DraftAmendmentDecoy.replacement) can repeat a registered replacement's
    words: the unregistered near-duplicate amendment of test-set
    specification 6.5 (P18).
    """

    schedule_letter: str
    rows: tuple[ScheduleRow, ...]
    by_reference: bool
    wording: int | None = None

    def __post_init__(self) -> None:
        _check(self.wording in (None, 0, 1), "a replacement's introductory wording is 0, 1 or drawn")


@dataclass(frozen=True)
class ItemPriceChange:
    """Replaces the lines of named items in one price section of a schedule; the schedule is not superseded.

    SPEC 3.4.3 (P50): on each date on which the amendment governs, the
    replaced lines no longer govern and the amendment's lines do (price and
    pack size: a line states both), while the rest of the schedule governs as
    before. Every changed item's row lies in the same price section; the
    amendment names the schedule and, for a line of "Further products", that
    section and the item (SPEC 6.1, N2). In a line-referenced schedule the
    lines are written by line reference.
    """

    schedule_letter: str
    rows: tuple[PriceRow, ...]


@dataclass(frozen=True)
class PaymentTermsChange:
    """Replaces Section 8.2 of the agreement: introduces, changes or removes a discount, or changes the net term.

    SPEC 3.4.3 (P50): on each date on which the amendment governs, its terms
    govern instead of Section 8.2's. By reference, its section ("Replacement
    of Section 8.2") carries no search tag; otherwise it is headed "Payment
    terms" and tagged payment_terms. A contract whose payment terms lie in a
    payment-terms schedule changes them by restating that schedule
    (ScheduleReplacement) instead.
    """

    terms: PaymentTerms
    by_reference: bool


@dataclass(frozen=True)
class FreightTermsChange:
    """Replaces Section 6 of the agreement, the freight terms (SPEC 3.4.3, P50); see PaymentTermsChange.

    A contract whose freight terms lie in a freight-terms schedule changes
    them by restating that schedule (ScheduleReplacement with a
    FreightTermsRow) instead, which the registry records as a supersession.
    """

    terms: FreightTerms
    by_reference: bool


@dataclass(frozen=True)
class TaxTermsChange:
    """Replaces Section 7 of the agreement, the tax terms (SPEC 3.4.3, P50); see PaymentTermsChange."""

    terms: TaxTerms
    by_reference: bool


@dataclass(frozen=True)
class PackSizeChange:
    """States the pack size of a named item that no other governing text states (SPEC 3.4.3).

    The change replaces no line, so the item's line must state no pack size on
    any date on which the change governs; otherwise two governing texts would
    state the pack and the corpus builder refuses the contract. No amendment
    replaces the item's line on or after the change (ContractPlan refuses
    one), so no later text leaves it open which text states the pack.
    """

    item: CatalogItem
    pack: PackSize


type AmendmentChange = (
    ScheduleReplacement | ItemPriceChange | PaymentTermsChange | FreightTermsChange | TaxTermsChange | PackSizeChange
)


@dataclass(frozen=True)
class AmendmentPlan:
    """A registered amendment (label "Amendment N"); it may be unsigned or not yet effective."""

    number: int
    effective_from: date
    countersigned: bool
    changes: tuple[AmendmentChange, ...]

    def __post_init__(self) -> None:
        _check(self.number >= 1, "amendments are numbered from 1")
        _check(bool(self.changes), "an amendment changes at least one term")


@dataclass(frozen=True)
class DraftAmendmentDecoy:
    """An unregistered, unsigned draft amendment that names items with other prices.

    With replacement, the draft instead restates a schedule in full, worded as
    a registered amendment's replacement is (by reference: by row number only,
    or by line reference when the schedule is line-referenced), so that it
    near-duplicates that amendment's section (test-set specification 6.5,
    P18: an unregistered near-duplicate amendment); its rows are then exactly
    the replacement's rows, every one a price row.
    """

    number: int
    stated_effective_from: date
    rows: tuple[PriceRow, ...]
    marked_draft: bool
    replacement: ScheduleReplacement | None = None


@dataclass(frozen=True)
class PriceListDecoy:
    """An unregistered vendor price list that names items with other prices."""

    year: int
    rows: tuple[PriceRow, ...]


# The document kinds of a stage I document (kb.documents CHECK): a price proposal or draft schedule revision
# (price_schedule), or an unsigned draft amendment whose parties and effect section defines what its copies use.
STAGE_I_KINDS = ("price_schedule", "amendment")


@dataclass(frozen=True)
class StageIDocument:
    """An unregistered document that stage I writes whole (evals/world/distractors.py; SPEC 3.1 and 5.2 H4).

    Each section is (number, heading, body, topics), text only: it states no
    term in force and declares no line term, so the corpus resolves nothing
    through it and no rule of governing text reads it; its topics are the
    topic tags of the section it copies (the stored tag rule reads them from
    the heading). Its sections near-duplicate registered sections under the
    stored A-6 rule: near_duplicate_of names, for each section in order, the
    (vendor code, document label, section number) it copies, or None for a
    section that copies nothing (a draft amendment's own "Parties and effect"
    section). rows are the flat prices its text states for its own vendor's
    items, each with the pack the text states: the corpus manifest lists them
    as the decoy's statements. other_prices are the other prices its text
    states, in the same form: flat prices of the Buyer's items that another
    vendor sells (a proposal for them) and each tier price of a tier table
    (one entry per tier). The price rules of coordinator rulings D37, D55 and
    D56 judge both against the vendor that sells the item
    (distractors.check_distractors). stated_effective_from is the date the
    title states. hard_line, when set, names the class rule the document
    serves ("C03-b <task id>" or "C10 <task id>"). late marks a document that
    stage I adds after the records phases (distractors.add_late_distractors);
    the corpus numbers late documents after every other one, and stage I
    documents after every document of the contract plans, so no other
    document's number depends on them.
    """

    label: str
    doc_kind: str
    title: str
    sections: tuple[tuple[str, str, str, tuple[str, ...]], ...]
    near_duplicate_of: tuple[tuple[str, str, str] | None, ...]
    stated_effective_from: date
    rows: tuple[PriceRow, ...] = ()
    other_prices: tuple[PriceRow, ...] = ()
    hard_line: str | None = None
    late: bool = False

    def __post_init__(self) -> None:
        _check(self.doc_kind in STAGE_I_KINDS, f"a stage I document is one of {STAGE_I_KINDS}")
        _check(bool(self.sections), "a stage I document has at least one section")
        _check(len(self.near_duplicate_of) == len(self.sections), "every stage I section names what it copies")
        numbers = [number for number, _, _, _ in self.sections]
        _check(len(set(numbers)) == len(numbers), "stage I section numbers are unique")


type DecoyPlan = DraftAmendmentDecoy | PriceListDecoy | StageIDocument


@dataclass(frozen=True)
class ContractParty:
    """The vendor side of a contract, as the documents name it."""

    vendor_id: str
    vendor_code: str
    vendor_name: str
    agreement_number: str


def _same_row_kind(original: ScheduleRow, replacement: ScheduleRow) -> bool:
    if isinstance(original, PriceRow) and isinstance(replacement, PriceRow):
        return original.item == replacement.item
    if isinstance(original, TierRow) and isinstance(replacement, TierRow):
        old, new = original.table, replacement.table
        return (old.scope_kind, old.scope) == (new.scope_kind, new.scope)
    if isinstance(original, FreightTermsRow):
        return isinstance(replacement, FreightTermsRow)
    return isinstance(original, PaymentTermsRow) and isinstance(replacement, PaymentTermsRow)


@dataclass(frozen=True)
class ContractPlan:
    """Every document and term of one vendor's contract.

    catalog holds the vendor's goods and services its service items (test-set
    specification 3.4.3, P51). Both are priced by schedule rows; tier tables,
    pack sizes and decoys concern goods only, so a class module that iterates
    the catalog never meets a service item by accident.
    """

    party: ContractParty
    catalog: tuple[CatalogItem, ...]
    agreement: AgreementTerms
    schedules: tuple[SchedulePlan, ...]
    amendments: tuple[AmendmentPlan, ...] = ()
    decoys: tuple[DecoyPlan, ...] = ()
    services: tuple[CatalogItem, ...] = ()

    def __post_init__(self) -> None:
        numbers = [item.item_number for item in self.items]
        _check(bool(self.catalog) and len(set(numbers)) == len(numbers), "catalog item numbers are unique")
        _check(not any(item.is_service for item in self.catalog), "the catalog holds goods, not service items")
        _check(all(item.is_service for item in self.services), "the services are service items")
        letters = [schedule.letter for schedule in self.schedules]
        _check(bool(letters) and len(set(letters)) == len(letters), "schedule letters are unique")
        if self.agreement.pricing_phrase == "in_force_under_section":
            _check(len(self.price_schedules) == 1, "'the schedule in force under Section 4' needs exactly one schedule")
        self._check_terms_schedules()
        priced = [row.item for schedule in self.schedules for row in schedule.rows if isinstance(row, PriceRow)]
        exactly_once = len(priced) == len(self.items) and set(priced) == set(self.items)
        _check(exactly_once, "each catalog item and service item has exactly one price row")
        for schedule in self.schedules:
            _check(schedule.effective_from >= self.agreement.effective_from, "a schedule starts with the agreement")
        tables = [*self.agreement.tier_tables]
        tables += [row.table for schedule in self.schedules for row in schedule.rows if isinstance(row, TierRow)]
        for table in tables:
            covered = self.covered_items(table)
            _check(bool(covered), f"tier table for {table.scope} covers no catalog item")
            _check(all(item.base_uom == table.uom for item in covered), "a tier table uses its items' unit")
            _check(not any(table.covers(item) for item in self.services), "a tier table prices no service item")
        # The agreement and its schedules all govern from their start, so two tables of one item would be two governing
        # texts of its tiers (SPEC 3.4.3); an amendment may replace a table, never add a second one.
        for item in self.catalog:
            _check(
                sum(table.covers(item) for table in tables) <= 1,
                f"item {item.item_number} is priced by more than one tier table",
            )
        self._check_amendments()
        self._check_decoys()

    @property
    def items(self) -> tuple[CatalogItem, ...]:
        """Every item the contract prices: the goods of the catalog, then the service items."""
        return (*self.catalog, *self.services)

    @property
    def price_schedules(self) -> tuple[SchedulePlan, ...]:
        """The schedules that price items (Section 4 of the agreement names them): all but the terms schedules."""
        return tuple(schedule for schedule in self.schedules if not schedule.is_terms_schedule)

    @property
    def terms_schedules(self) -> tuple[SchedulePlan, ...]:
        """The payment-terms and freight-terms schedules (document kind terms_schedule)."""
        return tuple(schedule for schedule in self.schedules if schedule.is_terms_schedule)

    @property
    def payment_terms_schedule(self) -> SchedulePlan | None:
        """The payment-terms schedule that Section 8.2 points to, if the contract has one."""
        found = [schedule for schedule in self.schedules if isinstance(schedule.rows[0], PaymentTermsRow)]
        return found[0] if found else None

    @property
    def freight_terms_schedule(self) -> SchedulePlan | None:
        """The freight-terms schedule that Section 6 points to, if the contract has one."""
        found = [schedule for schedule in self.schedules if isinstance(schedule.rows[0], FreightTermsRow)]
        return found[0] if found else None

    def _check_terms_schedules(self) -> None:
        """A terms schedule states the agreement's terms; each kind at most once; line references are unique."""
        payment = [schedule for schedule in self.schedules if isinstance(schedule.rows[0], PaymentTermsRow)]
        freight = [schedule for schedule in self.schedules if isinstance(schedule.rows[0], FreightTermsRow)]
        _check(len(payment) <= 1, "a contract has at most one payment-terms schedule")
        _check(len(freight) <= 1, "a contract has at most one freight-terms schedule")
        for schedule in payment:
            row = schedule.rows[0]
            _check(
                isinstance(row, PaymentTermsRow) and row.terms == self.agreement.payment,
                "a payment-terms schedule states the agreement's payment terms",
            )
        for schedule in freight:
            row = schedule.rows[0]
            _check(
                isinstance(row, FreightTermsRow) and row.terms == self.agreement.freight,
                "a freight-terms schedule states the agreement's freight terms",
            )
        named: dict[str, tuple[str, str]] = {}
        for schedule in self.price_schedules:
            if schedule.line_referenced:
                derived = {item.item_number: reference for reference, item in self.lines(schedule)}
                for row in schedule.rows:
                    if isinstance(row, TierRow) and row.line_reference is not None:
                        _check(
                            derived.get(row.table.scope) == row.line_reference,
                            "a tier row of a line-referenced schedule takes the line reference of its item",
                        )
            for reference, item in self.lines(schedule):
                owner = named.setdefault(reference, (schedule.letter, item.item_number))
                _check(owner == (schedule.letter, item.item_number), "line references are unique in a contract")

    def lines(self, schedule: SchedulePlan) -> tuple[tuple[str, CatalogItem], ...]:
        """The line references a price schedule uses, each with its item, in row order.

        A line-referenced schedule gives every item that its price rows and
        item tier rows name the reference letter-number, numbered from 1 in
        the order the items first appear; any other schedule uses only the
        line references of its tier rows (TierRow.line_reference). The master
        agreement's Section 4.2 defines every one of them.
        """
        if not schedule.line_referenced:
            return tuple(
                (row.line_reference, item)
                for row in schedule.rows
                if isinstance(row, TierRow) and row.line_reference is not None
                for item in self.covered_items(row.table)
            )
        items: list[CatalogItem] = []
        for row in schedule.rows:
            if isinstance(row, PriceRow) and row.item not in items:
                items.append(row.item)
            elif isinstance(row, TierRow) and row.table.scope_kind == "item":
                items.extend(item for item in self.covered_items(row.table) if item not in items)
        return tuple((line_reference(schedule.letter, number), item) for number, item in enumerate(items, start=1))

    def line_of(self, letter: str, item: CatalogItem) -> str | None:
        """The line reference by which Schedule letter names the item, or None when it names the item itself."""
        for reference, lined in self.lines(self.schedule(letter)):
            if lined == item:
                return reference
        return None

    def line_references(self) -> tuple[tuple[str, str, CatalogItem], ...]:
        """Every line reference of the contract as (schedule letter, reference, item): what Section 4.2 defines."""
        return tuple(
            (schedule.letter, reference, item)
            for schedule in self.price_schedules
            for reference, item in self.lines(schedule)
        )

    def _check_amendments(self) -> None:
        numbers = [amendment.number for amendment in self.amendments]
        _check(len(set(numbers)) == len(numbers), "amendment numbers are unique")
        _check(len(numbers) <= MAX_AMENDMENTS, f"a contract has at most {MAX_AMENDMENTS} amendments")
        for amendment in self.amendments:
            _check(amendment.effective_from > self.agreement.effective_from, "an amendment follows the agreement")
            for change in amendment.changes:
                if isinstance(change, ScheduleReplacement):
                    original = self.schedule(change.schedule_letter).rows
                    _check(len(change.rows) == len(original), "a replacement restates every row")
                    pairs = zip(original, change.rows, strict=True)
                    _check(all(_same_row_kind(old, new) for old, new in pairs), "replacement rows keep their items")
                elif isinstance(change, ItemPriceChange):
                    schedule = self.schedule(change.schedule_letter)
                    items = {row.item for row in schedule.rows if isinstance(row, PriceRow)}
                    _check(bool(change.rows), "an item price change names at least one item")
                    _check(all(row.item in items for row in change.rows), "changed items belong to the schedule")
                    changed = [row.item.item_number for row in change.rows]
                    _check(len(set(changed)) == len(changed), "an item price change names each item once")
                    sections = {schedule.price_section_of(row.item) for row in change.rows}
                    _check(len(sections) == 1, "an item price change replaces lines of one price section")
                elif isinstance(change, PackSizeChange):
                    _check(change.item in self.catalog, "a pack-size change names a catalog item")
                    _check(change.pack.fits(change.item.base_uom), "the pack unit fits the item's unit")
                elif isinstance(change, PaymentTermsChange):
                    # Section 8.2 only points to a payment-terms schedule: the terms change by restating it.
                    _check(
                        self.payment_terms_schedule is None,
                        "payment terms that a payment-terms schedule states change only by restating that schedule",
                    )
                elif isinstance(change, FreightTermsChange):
                    # Section 6 only points to a freight-terms schedule: the terms change by restating it.
                    _check(
                        self.freight_terms_schedule is None,
                        "freight terms that a freight-terms schedule states change only by restating that schedule",
                    )
        self._check_pack_changes()

    def _check_pack_changes(self) -> None:
        """Refuse a replacement of an item's line on or after a pack-size change of the item (SPEC 3.4.3, P50).

        A pack-size change states the pack of an item whose line states none,
        without replacing that line. An item price change that names the item
        replaces its line (price and pack), and a restatement of its schedule
        replaces every line, so either one dated on or after the pack-size
        change would leave it open which text states the pack: that the change
        ends the pack-size amendment's statement, leaves it governing beside a
        line that states no pack, or repeats it. One rule removes all three
        readings: no amendment, countersigned or not, replaces the line of an
        item on or after a pack-size change of that item.
        """
        packed = [
            (amendment.effective_from, change.item)
            for amendment in self.amendments
            for change in amendment.changes
            if isinstance(change, PackSizeChange)
        ]
        for amendment in self.amendments:
            for change in amendment.changes:
                if isinstance(change, ItemPriceChange):
                    lines = {row.item for row in change.rows}
                elif isinstance(change, ScheduleReplacement):
                    rows = self.schedule(change.schedule_letter).rows
                    lines = {row.item for row in rows if isinstance(row, PriceRow)}
                else:
                    continue
                for day, item in packed:
                    _check(
                        amendment.effective_from < day or item not in lines,
                        f"Amendment {amendment.number} replaces the line of item {item.item_number} on or after the "
                        f"pack-size change of {day.isoformat()}; no line is replaced after its pack-size change",
                    )

    def _check_decoys(self) -> None:
        amendment_numbers = {amendment.number for amendment in self.amendments}
        draft_numbers = [decoy.number for decoy in self.decoys if isinstance(decoy, DraftAmendmentDecoy)]
        _check(len(set(draft_numbers)) == len(draft_numbers), "draft decoy numbers are unique")
        _check(not amendment_numbers & set(draft_numbers), "a draft decoy does not reuse an amendment number")
        years = [decoy.year for decoy in self.decoys if isinstance(decoy, PriceListDecoy)]
        _check(len(set(years)) == len(years), "one price list per year")
        stage_i = [decoy.label for decoy in self.decoys if isinstance(decoy, StageIDocument)]
        _check(len(set(stage_i)) == len(stage_i), "stage I document labels are unique")
        for decoy in self.decoys:
            if isinstance(decoy, StageIDocument):
                # Stage I's own document: its rows may name another vendor's item, and its prices are judged by
                # distractors.check_distractors (D37, D55, D56).
                continue
            _check(bool(decoy.rows), "a decoy names at least one item")
            _check(all(row.item in self.catalog for row in decoy.rows), "a decoy names catalog items")
            if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is not None:
                original = self.schedule(decoy.replacement.schedule_letter).rows
                restated = decoy.replacement.rows
                _check(len(restated) == len(original), "a draft replacement restates every row")
                pairs = zip(original, restated, strict=True)
                _check(all(_same_row_kind(old, new) for old, new in pairs), "draft replacement rows keep their items")
                _check(restated == decoy.rows, "a draft replacement's rows are the draft's rows")

    def schedule(self, letter: str) -> SchedulePlan:
        """The schedule with this letter."""
        for schedule in self.schedules:
            if schedule.letter == letter:
                return schedule
        raise ValueError(f"the contract of {self.party.vendor_code} has no Schedule {letter}")

    def schedule_of_item(self, item: CatalogItem) -> SchedulePlan:
        """The schedule whose price row prices this item."""
        for schedule in self.schedules:
            if any(isinstance(row, PriceRow) and row.item == item for row in schedule.rows):
                return schedule
        raise ValueError(f"no schedule prices item {item.item_number}")

    def covered_items(self, table: TierTable) -> tuple[CatalogItem, ...]:
        """The catalog items a tier table prices."""
        return tuple(item for item in self.catalog if table.covers(item))
