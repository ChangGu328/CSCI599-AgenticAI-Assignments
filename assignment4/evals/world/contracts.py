"""Contract terms and contract plans: the input of the corpus builder.

Serves world-and-gold rules 3.4.1 to 3.4.5 and test-set specification rule H2.
A ContractPlan states, with explicit parameters, every commercial term of one
vendor's contract and the document that carries it: the master agreement, its
price schedules, up to three amendments and any decoys. The corpus builder
turns a plan into documents, sections and registry rows, and keeps an
evaluation-side record of which section states which term. Nothing here is
tied to an exception class: the class layer composes the features a task needs
(a tier table, a schedule replaced by reference before a date, a discount that
an amendment introduces, a not-yet-effective amendment), and the foundations
draw a varied mix from the same types. ContractPlan validates a plan as a
whole, so an impossible combination fails before any text is written.
"""

import itertools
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
FREIGHT_KINDS = ("included", "billable", "billable_below_order_value", "billable_up_to_cap")
LIMITED_FREIGHT_KINDS = ("billable_below_order_value", "billable_up_to_cap")
TAX_KINDS = ("billable", "exempt", "included")
PRICING_PHRASES = ("as_amended", "in_force_under_section")
ITEM_TERM_KINDS = ("price", "pack", "tiers")
TERM_KINDS = (*ITEM_TERM_KINDS, "payment", "freight", "tax", "price_basis")
MAX_AMENDMENTS = 3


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
    """A schedule row that prices one item, possibly stating its pack size."""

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
    """A schedule row that holds a tier table."""

    table: TierTable


type ScheduleRow = PriceRow | TierRow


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
class FreightTerms:
    """Whether freight is billable; the limit is an order value or a cap in cents."""

    kind: str
    limit_cents: int | None = None

    def __post_init__(self) -> None:
        _check(self.kind in FREIGHT_KINDS, f"freight kind {self.kind} is not one of {FREIGHT_KINDS}")
        limited = self.kind in LIMITED_FREIGHT_KINDS
        _check(limited == (self.limit_cents is not None), "only a limited freight term has a limit")
        _check(self.limit_cents is None or self.limit_cents > 0, "a freight limit is positive")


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
    """A price schedule (label "Schedule B rev 1"): one section per row."""

    letter: str
    effective_from: date
    rows: tuple[ScheduleRow, ...]

    def __post_init__(self) -> None:
        _check(len(self.letter) == 1 and self.letter.isupper(), "a schedule letter is one capital letter")
        _check(bool(self.rows), "a schedule has at least one row")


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
    item code, description or part number appears; otherwise it names them.
    """

    schedule_letter: str
    rows: tuple[ScheduleRow, ...]
    by_reference: bool


@dataclass(frozen=True)
class ItemPriceChange:
    """Changes the prices of named items; the schedule stays in force."""

    schedule_letter: str
    rows: tuple[PriceRow, ...]


@dataclass(frozen=True)
class PaymentTermsChange:
    """Introduces, changes or removes an early-payment discount, or changes the net term."""

    terms: PaymentTerms
    by_reference: bool


@dataclass(frozen=True)
class FreightTermsChange:
    """Replaces the freight terms."""

    terms: FreightTerms
    by_reference: bool


@dataclass(frozen=True)
class TaxTermsChange:
    """Replaces the tax terms."""

    terms: TaxTerms
    by_reference: bool


@dataclass(frozen=True)
class PackSizeChange:
    """States or changes the pack size of a named item."""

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
    """An unregistered, unsigned draft amendment that names items with other prices."""

    number: int
    stated_effective_from: date
    rows: tuple[PriceRow, ...]
    marked_draft: bool


@dataclass(frozen=True)
class PriceListDecoy:
    """An unregistered vendor price list that names items with other prices."""

    year: int
    rows: tuple[PriceRow, ...]


type DecoyPlan = DraftAmendmentDecoy | PriceListDecoy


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
    return False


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
            _check(len(self.schedules) == 1, "'the schedule in force under Section 4' needs exactly one schedule")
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
        self._check_amendments()
        self._check_decoys()

    @property
    def items(self) -> tuple[CatalogItem, ...]:
        """Every item the contract prices: the goods of the catalog, then the service items."""
        return (*self.catalog, *self.services)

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
                    rows = self.schedule(change.schedule_letter).rows
                    items = {row.item for row in rows if isinstance(row, PriceRow)}
                    _check(bool(change.rows), "an item price change names at least one item")
                    _check(all(row.item in items for row in change.rows), "changed items belong to the schedule")
                elif isinstance(change, PackSizeChange):
                    _check(change.item in self.catalog, "a pack-size change names a catalog item")
                    _check(change.pack.fits(change.item.base_uom), "the pack unit fits the item's unit")

    def _check_decoys(self) -> None:
        amendment_numbers = {amendment.number for amendment in self.amendments}
        draft_numbers = [decoy.number for decoy in self.decoys if isinstance(decoy, DraftAmendmentDecoy)]
        _check(len(set(draft_numbers)) == len(draft_numbers), "draft decoy numbers are unique")
        _check(not amendment_numbers & set(draft_numbers), "a draft decoy does not reuse an amendment number")
        years = [decoy.year for decoy in self.decoys if isinstance(decoy, PriceListDecoy)]
        _check(len(set(years)) == len(years), "one price list per year")
        for decoy in self.decoys:
            _check(bool(decoy.rows), "a decoy names at least one item")
            _check(all(row.item in self.catalog for row in decoy.rows), "a decoy names catalog items")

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
