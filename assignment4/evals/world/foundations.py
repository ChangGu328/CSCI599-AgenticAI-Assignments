"""The background world: vendors, catalogs, contracts and history, without tasks.

Serves the foundations-only generate command and is the base the class layer
extends. Each stage is a function of explicit inputs and of its own entity
streams, so the class layer calls the same stages with the contract features
its tasks need instead of re-implementing them:

1. draw_banks and draw_vendor_profiles: the 40 vendor identity slots with
   names, product groups, catalogs, invoice numbering, bank accounts with their
   history, personas and agreement numbers. Each vendor also sells one service
   item (unit MO, product group Services; test-set specification 3.4.3, P51),
   drawn after every goods catalog from streams of its own, so the goods draws
   are those of a world without services. The service item is priced by a row
   of the main schedule; no tier table, pack size, decoy or ledger conversion
   touches it, and no background order but the credit-memo order of a vendor
   whose cases took every goods item (stage 4) names it; otherwise only the
   class layer bills it.
2. deal_contract_features and draw_contract_plan: a varied mix of contract
   features. The features are dealt from a deck, so every world holds every
   amendment kind (schedule replaced by reference or naming the items, item
   prices, payment, freight and tax terms by name or by reference, pack size),
   chains of replacements, unsigned and not-yet-effective amendments, tier
   tables in the agreement and in schedules, and both kinds of decoy. Every
   amendment that changes prices lowers them, by 3 to 30 percent, and a draft
   amendment decoy prices each of its items 3 to 30 percent below the item's
   price in force on the draft's stated effective date (coordinator ruling
   D37: no amendment document, registered or not, raises a price). The class
   layer's contract phase may change those prices in force after the drafts
   are drawn, so price_draft_decoys prices every plain draft again against the
   registered contract as it finally stands, just before the corpus is built.
   Every unit price that foundations states lies in 1.00 to 2,000.00 USD
   (SPEC 5.1, coordinator ruling D55): catalog prices are drawn inside that
   range, no tier, amendment or draft price falls below 1.00 USD (an item
   whose draft range holds no such price gets no draft, and a tier table
   takes an item whose price leaves room for its tiers), and no vendor price
   list or corrected background invoice states more than 2,000.00 USD
   (_draft_range, _tier_price, _cut_price, _list_price, _correction_excess).
3. build_corpus: the policy and every contract plan into the corpus.
4. add_vendor_master, add_ledger_conversions and add_background_history: the
   ledger and the vendor records. Every purchase order prints its vendor's
   base contract number (specification 4.6). Every receipt has a delivery note
   and a shipment that mirrors it; the delivery that completes a closed order
   is flagged as delivered in full and the lines of a closed order are closed
   for receiving. An open order's undelivered quantity is an open scheduled
   delivery in the ledger, part of it maybe in transit on the vendor side. No
   ledger row reveals a deciding term of the five contract-language classes
   (specification H2): orders use only items whose price in force comes from
   the original schedule and no tier table; posted invoices bill goods only,
   so no freight or tax line hints at billability; payments fall on or after
   the due date, after any discount window, so no discount appears (a vendor
   with a payment fence, near miss N6 of the class layer, pays an invoice
   early where the fence asks for it, still without a discount; PaymentFence);
   and an
   item whose pack size a contract states has no ledger conversion. Items that
   the class layer reserves for its tasks get no ledger conversion and appear
   on no background order. Every posted invoice records its number on the
   vendor shipment of the delivery it bills (vendor.shipments.invoice_number).
   Every vendor holds a credit memo (test-set specification 3.1, "shipments
   and credit memos for each vendor"; coordinator ruling D36): add_credit_memos
   adds, for each vendor, one closed order of its credit-memo item
   (credit_memo_item), an item that no task holds, no task or session bills
   and no tier table covers, ordered in the history year while its original
   schedule price governs, below 2,000.00 USD; it is invoiced above its order
   price (at most 2,000.00 USD) and paid at it, and the vendor's
   price-correction credit memo credits the difference. Every vendor
   therefore holds a price-correction memo, whatever other memos the class
   layer adds (coordinator ruling D54).
   A world build adds them after the class layer's records phase, when every
   billed item is known, so the memos change no task's draws. The item is
   one that no order of a task or session names either, goods first, then
   the vendor's service item; only when the cases took all of those is it an
   item that such an order names but no case bills (as background orders may
   name it). No other background invoice is corrected.

All background activity lies inside the calendar's history year, before the
task window.
"""

import itertools
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta

from evals.world import vocab
from evals.world.canonical import JsonObject
from evals.world.constants import CALENDAR, CONSTANTS, VENDOR_SLOTS, WorldCalendar, WorldConstants
from evals.world.contracts import (
    COUNTING_RULES,
    DISCOUNT_BASES,
    DISCOUNT_BASIS_DATES,
    FREIGHT_KINDS,
    MAX_AMENDMENTS,
    PERIODS,
    PRICING_RULES,
    TAX_KINDS,
    TIER_SCOPES,
    AgreementTerms,
    AmendmentChange,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
    DecoyPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    FreightTermsChange,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PaymentTerms,
    PaymentTermsChange,
    Price,
    PriceListDecoy,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    ScheduleRow,
    TaxTerms,
    TaxTermsChange,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.corpus import Corpus, CorpusBuilder
from evals.world.ids import (
    ACCOUNT_NUMBER,
    AGREEMENT_NUMBER,
    CREDIT_MEMO_NUMBER,
    DELIVERY_NOTE_NUMBER,
    INVOICE_NUMBER,
    ITEM_NUMBER,
    PO_NUMBER,
    ROUTING_NUMBER,
    VENDOR_PART_NUMBER,
    IdentifierRegistry,
    InvoiceNumberStyle,
    account_number,
    agreement_number,
    credit_memo_number,
    delivery_note_number,
    draw_invoice_style,
    item_number,
    po_number,
    routing_number,
    vendor_code,
    vendor_part_number,
    world_namespace,
)
from evals.world.invariants import GenerationError
from evals.world.ledger import (
    BilledLine,
    GoodsReceiptRecord,
    LedgerBuilder,
    OrderLine,
    PurchaseOrderRecord,
    ReceivedLine,
)
from evals.world.model import Item, PurchaseOrder, PurchaseOrderLine, Vendor, WorldRow
from evals.world.names import (
    PRODUCT_GROUPS,
    SERVICE_GROUP,
    SERVICE_UOM,
    bank_name,
    description_order,
    draw_description,
    draw_stem,
    initials,
    product_group,
    service_description_order,
    vendor_name,
)
from evals.world.rng import Stream
from evals.world.spec_tables import UNIT_PRICE_CENTS
from evals.world.vendor_side import ShippedLine, VendorSideBuilder, draw_persona, mirror_receipt

AMENDMENT_KINDS = (
    "schedule_by_reference",
    "schedule_naming_items",
    "item_prices",
    "payment_terms",
    "payment_terms_by_reference",
    "freight",
    "freight_by_reference",
    "tax",
    "tax_by_reference",
    "pack_size",
)

AMENDMENT_TIMINGS = ("history", "tasks")
TIER_PLACEMENTS = ("none", "agreement", "schedule")

# The amendment programs of one world of 40 vendors, dealt in a seeded order.
# Each kind appears at least twice; three programs chain two replacements.
AMENDMENT_PROGRAMS: tuple[tuple[str, ...], ...] = (
    *((),) * 6,
    *(("schedule_by_reference",),) * 4,
    *(("schedule_by_reference", "schedule_by_reference"),) * 2,
    *(("schedule_naming_items",),) * 3,
    *(("item_prices",),) * 3,
    *(("payment_terms",),) * 3,
    *(("payment_terms_by_reference",),) * 2,
    *(("freight",),) * 2,
    *(("freight_by_reference",),) * 2,
    *(("tax",),) * 2,
    *(("tax_by_reference",),) * 2,
    *(("pack_size",),) * 3,
    ("schedule_by_reference", "payment_terms"),
    ("item_prices", "freight", "tax_by_reference"),
    ("schedule_naming_items", "pack_size"),
    ("schedule_by_reference", "schedule_by_reference", "payment_terms_by_reference"),
    ("pack_size", "freight_by_reference"),
    ("payment_terms", "tax"),
)
# Tier placements dealt the same way: (placement, scope).
TIER_PROGRAMS = (
    *((("agreement", "item"),) * 4),
    *((("agreement", "group"),) * 4),
    *((("schedule", "item"),) * 4),
    *((("schedule", "group"),) * 4),
    *((("none", ""),) * 24),
)
UNSIGNED_AMENDMENTS = 4
FUTURE_AMENDMENTS = 4
DRAFT_DECOYS = 12
PRICE_LIST_DECOYS = 10
# Every price change of an amendment that foundations draws lowers the price by 3 to 30 percent, and a draft
# amendment decoy prices each of its items 3 to 30 percent below the item's price in force on the draft's stated
# effective date (coordinator ruling D37): basis points of the cut, inclusive.
PRICE_CUT_BASIS_POINTS = (300, 3_000)
# Every unit price that foundations states, in cents, both ends included: SPEC 5.1's 1.00 to 2,000.00 USD, which
# coordinator ruling D55 extends to every price a world record or document states. Catalog prices are drawn
# log-uniform over it (ruling D31); a derived price (a lower tier, an amendment's cut, a draft) stops at the floor
# and a raised one (a vendor price list, a corrected background invoice) at the top.
PRICE_FLOOR_CENTS, PRICE_TOP_CENTS = UNIT_PRICE_CENTS
# A vendor price list names items 5 to 25 percent above their schedule prices: basis points of the markup, inclusive.
LIST_PRICE_BASIS_POINTS = (500, 2_500)
# The excess of the corrected background invoice: 1 to 8 percent of the order price, in basis points, inclusive.
CORRECTION_BASIS_POINTS = (100, 800)
BANK_COUNT = 8
PACK_UNITS = {
    "CS": (6, 10, 12, 24, 48),
    "BX": (10, 20, 50, 100),
    "PK": (2, 3, 4, 5, 6),
    "BG": (5, 10, 20, 25),
    "RL": (25, 50, 100),
}
# Service items per vendor, and the range of a service item's monthly price in
# cents (50.00 to 2,000.00 USD, inside the unit-price range of SPEC 5.1).
SERVICES_PER_VENDOR = 1
SERVICE_PRICE_CENTS = (5_000, 200_000)
# Goods per vendor: 8 to 12 items of the main product group and 4 to 6 of a
# second group, enough that the items the tasks, the C09 anchors and the
# sequences reserve leave the vendor's other tasks items to bill.
MAIN_GROUP_ITEMS = (8, 12)
SECOND_GROUP_ITEMS = (4, 6)


@dataclass(frozen=True)
class Bank:
    """A fictional bank and its synthetic routing number."""

    name: str
    routing_number: str


@dataclass(frozen=True)
class AccountSpec:
    """A vendor bank account to load: its bank, number, status and validity."""

    bank: Bank
    account_number: str
    status: str
    valid_from: date
    valid_to: date | None


@dataclass(frozen=True)
class PaymentFence:
    """A bank-detail change that every earlier invoice of a vendor is paid before (test-set specification 6.1, N6).

    An applied change makes a new account the vendor master's current account
    from change_on (C), ahead of an invoice dated invoice_date (D) whose
    remit-to is that account and differs from the account of the vendor's
    earlier invoices (specification 5.1, Remit-to). The account of an earlier
    invoice is the account its payment went to. So every invoice of the vendor
    dated before D that is posted as paid is paid before C, to an account of
    record before the change: on its own payment run when that falls before
    C, else early, on the latest payment run before C (payment_date). And no
    invoice of the vendor dated before D is posted so late that no payment run
    before C follows its posting (admits). An invoice dated on or after D is
    not bound. No invoice is ever moved: a paid invoice whose payment no day
    before C can take, and any invoice posted too late, are refused. The
    class layer (scenario.TaskContext.post_invoice) and the background history
    (add_background_history) both apply the fence, and the build retries a
    refused world with its next attempt.
    """

    change_on: date
    invoice_date: date

    def __post_init__(self) -> None:
        if not self.change_on < self.invoice_date:
            raise ValueError("a payment fence's change takes effect before its invoice date")

    def binds(self, invoice_date: date) -> bool:
        """True when an invoice of this date is one of the vendor's earlier invoices, which the fence binds."""
        return invoice_date < self.invoice_date

    def last_run(self, constants: WorldConstants) -> date:
        """The latest payment run before the change."""
        day = self.change_on - timedelta(days=1)
        return day - timedelta(days=(day.isoweekday() - constants.payment_run_weekday) % 7)

    def admits(self, constants: WorldConstants, invoice_date: date, posted_on: date) -> bool:
        """True when an invoice of this date and posting date is not bound or can be paid before the change."""
        return not self.binds(invoice_date) or posted_on <= self.last_run(constants)

    def payment_date(
        self, constants: WorldConstants, invoice_date: date, posted_on: date, paid_on: date
    ) -> date | None:
        """The day a paid invoice of the vendor is paid under the fence, or None when no day meets it.

        An invoice that the fence does not bind, or whose own payment date
        paid_on falls before the change, keeps paid_on. Any other is paid
        early, on the latest payment run before the change, which must fall
        on or after its posting date; None when it does not.
        """
        if not self.binds(invoice_date) or paid_on < self.change_on:
            return paid_on
        return self.last_run(constants) if self.admits(constants, invoice_date, posted_on) else None


@dataclass(frozen=True)
class VendorProfile:
    """Everything drawn for one vendor identity slot before its contract.

    catalog holds the vendor's goods; services its service items (unit MO),
    which only TaskContext.service_items offers to the class layer.
    payment_fence is None as drawn; near miss N6 of the class layer sets it in
    its contract phase, before any payment of the vendor exists, and the
    background history and every posted invoice of the class layer respect it
    (PaymentFence).
    """

    vendor_code: str
    name: str
    groups: tuple[str, ...]
    catalog: tuple[CatalogItem, ...]
    invoice_style: InvoiceNumberStyle
    agreement_number: str
    accounts: tuple[AccountSpec, ...]
    persona: str
    services: tuple[CatalogItem, ...] = ()
    payment_fence: PaymentFence | None = None


@dataclass(frozen=True)
class AmendmentFeature:
    """One amendment to draw: its kind, whether it is countersigned, and when it takes effect.

    timing "history" places it inside the history year; "tasks" places it in the
    task window, so it is not yet effective during the background history.
    """

    kind: str
    countersigned: bool = True
    timing: str = "history"

    def __post_init__(self) -> None:
        if self.kind not in AMENDMENT_KINDS or self.timing not in AMENDMENT_TIMINGS:
            raise ValueError(f"unknown amendment kind {self.kind!r} or timing {self.timing!r}")


@dataclass(frozen=True)
class ContractFeatures:
    """The features of one vendor's contract that draw_contract_plan fills with values."""

    tier_placement: str
    tier_scope: str
    pack_rows: int
    discount: bool
    freight_kind: str
    tax_kind: str
    pricing_phrase: str
    amendments: tuple[AmendmentFeature, ...]
    draft_decoy: bool
    price_list_decoy: bool

    def __post_init__(self) -> None:
        if self.tier_placement not in TIER_PLACEMENTS:
            raise ValueError(f"tier placement {self.tier_placement!r} is not one of {TIER_PLACEMENTS}")
        if (self.tier_placement == "none") != (self.tier_scope == "") or self.tier_scope not in ("", *TIER_SCOPES):
            raise ValueError("a tier table has the scope item or group; no tier table has no scope")
        if self.pack_rows < 0 or len(self.amendments) > MAX_AMENDMENTS:
            raise ValueError(f"pack rows are not negative and a contract has at most {MAX_AMENDMENTS} amendments")


@dataclass(frozen=True)
class FoundationsWorld:
    """The background world and the builders the class layer continues with."""

    master_seed: int
    constants: WorldConstants
    calendar: WorldCalendar
    numbers: IdentifierRegistry
    profiles: tuple[VendorProfile, ...]
    plans: tuple[ContractPlan, ...]
    corpus: Corpus
    ledger: LedgerBuilder
    vendor_side: VendorSideBuilder

    def rows(self) -> list[WorldRow]:
        """Every row of the world tables."""
        return [*self.ledger.rows(), *self.corpus.rows(), *self.vendor_side.rows()]

    def corpus_manifest(self) -> JsonObject:
        return self.corpus.manifest()


def _day_between(stream: Stream, first: date, last: date) -> date:
    return first + timedelta(days=stream.randint(0, (last - first).days))


def _scaled(cents: int, change_basis_points: int) -> int:
    """A price changed by a number of basis points, in whole cents (floor), at least 1."""
    return max(1, cents * (10_000 + change_basis_points) // 10_000)


def _cut_price(cents: int, change_basis_points: int) -> int:
    """A price an amendment cuts by a number of basis points, never below 1.00 USD (coordinator ruling D55).

    A price of 1.04 USD or more cut by 3 to 30 percent stays 3 to 30 percent
    below (whole cents, floor); a lower one stops at 1.00 USD.
    """
    return max(PRICE_FLOOR_CENTS, _scaled(cents, change_basis_points))


def _tier_price(drawn: int, previous: int, after: int) -> int:
    """A lower tier's price: drawn, below the tier before, at least 1.00 USD plus one cent per tier after it.

    Tier prices decrease strictly, so a table keeps every tier at or above
    1.00 USD (coordinator ruling D55) when each tier keeps one cent for each
    tier after it; previous, the tier before, keeps one more, so the result
    always lies below it.
    """
    return max(PRICE_FLOOR_CENTS + after, min(drawn, previous - 1))


# Stage 1: banks and vendor profiles ----------------------------------------------


def draw_banks(master_seed: int, numbers: IdentifierRegistry, count: int = BANK_COUNT) -> tuple[Bank, ...]:
    """The fictional banks of a world, each with a synthetic routing number."""
    banks = []
    for index in range(count):
        stream = Stream(master_seed, f"bank/{index}")
        name = bank_name(draw_stem(stream, numbers), stream)
        banks.append(Bank(name, numbers.draw(ROUTING_NUMBER, stream, routing_number)))
    return tuple(banks)


def _assign_groups(master_seed: int, count: int, two_groups: frozenset[int]) -> list[tuple[str, ...]]:
    """Main product groups dealt evenly over the slots.

    A quarter of vendors, and every slot index in two_groups, also get a second
    group. The chance is drawn for every slot, so two_groups changes no other
    slot's draws.
    """
    stream = Stream(master_seed, "vendors/groups")
    names = [group.name for group in PRODUCT_GROUPS]
    deck = stream.shuffled(list(itertools.islice(itertools.cycle(names), count)))
    assigned: list[tuple[str, ...]] = []
    for index, main in enumerate(deck):
        second = stream.choice([name for name in names if name != main])
        drawn = stream.chance(1, 4)
        assigned.append((main, second) if drawn or index in two_groups else (main,))
    return assigned


def main_groups(master_seed: int, slots: int = VENDOR_SLOTS) -> dict[str, str]:
    """Each vendor's main product group, exactly as draw_vendor_profiles assigns it (vendor code to group name).

    The main groups are dealt before any second group is drawn, so they do not
    depend on two_groups; the planner reads them to give the two vendors of an
    S-OTHER sequence one item family (test-set specification 7.1).
    """
    assigned = _assign_groups(master_seed, slots, frozenset())
    return {vendor_code(slot): groups[0] for slot, groups in enumerate(assigned, start=1)}


def _draw_catalog(
    stream: Stream, groups: tuple[str, ...], prefix: str, numbers: IdentifierRegistry
) -> tuple[CatalogItem, ...]:
    """The vendor's goods: MAIN_GROUP_ITEMS of its main group, then SECOND_GROUP_ITEMS of a second group.

    Each group's descriptions come in the vendor's own order (a child stream
    per group), skipping those another vendor's item holds, so the draw is
    total (names.draw_description).
    """
    catalog = []
    for rank, name in enumerate(groups):
        group = product_group(name)
        count = stream.randint(*(MAIN_GROUP_ITEMS if rank == 0 else SECOND_GROUP_ITEMS))
        order = description_order(group, stream.child(f"descriptions/{rank}"))
        for _ in range(count):
            catalog.append(
                CatalogItem(
                    item_number=numbers.draw(ITEM_NUMBER, stream, item_number),
                    description=draw_description(order, numbers),
                    vendor_part_number=numbers.draw(
                        VENDOR_PART_NUMBER, stream, lambda s: vendor_part_number(s, prefix)
                    ),
                    base_uom=group.base_uom,
                    product_group=group.name,
                )
            )
    return tuple(catalog)


def _draw_accounts(
    stream: Stream, banks: tuple[Bank, ...], numbers: IdentifierRegistry, calendar: WorldCalendar
) -> tuple[AccountSpec, ...]:
    """One confirmed account; a quarter of vendors also have the account they used before a change."""
    opened = calendar.contracts_start - timedelta(days=stream.randint(30, 400))
    if not stream.chance(1, 4):
        current = AccountSpec(
            stream.choice(banks), numbers.draw(ACCOUNT_NUMBER, stream, account_number), "confirmed", opened, None
        )
        return (current,)
    changed = _day_between(
        stream, calendar.history_start + timedelta(days=60), calendar.history_end - timedelta(days=60)
    )
    old = AccountSpec(
        stream.choice(banks), numbers.draw(ACCOUNT_NUMBER, stream, account_number), "retired", opened, changed
    )
    new = AccountSpec(
        stream.choice(banks), numbers.draw(ACCOUNT_NUMBER, stream, account_number), "confirmed", changed, None
    )
    return (old, new)


def draw_vendor_profiles(
    master_seed: int,
    numbers: IdentifierRegistry,
    banks: tuple[Bank, ...],
    calendar: WorldCalendar,
    two_groups: frozenset[int] = frozenset(),
    slots: int = VENDOR_SLOTS,
    personas: Mapping[str, str] | None = None,
) -> tuple[VendorProfile, ...]:
    """The vendor identity slots V001 onward, each with its drawn identity and catalog.

    two_groups names the slot indexes (0 for V001) that need a second product
    group, such as a vendor whose tier table covers its whole main group. The
    service items are drawn in a second pass, after every goods catalog, so
    that they change no goods draw. personas, the plan's vendor code to
    persona map (planner.Plan.personas, test-set specification 10.1 A2),
    replaces the persona draw; without it each persona is drawn.
    """
    profiles = []
    prefixes = []
    for slot, groups in enumerate(_assign_groups(master_seed, slots, two_groups), start=1):
        code = vendor_code(slot)
        stream = Stream(master_seed, f"vendor/{code}")
        stem = draw_stem(stream.child("name"), numbers)
        prefix = initials(stem)
        prefixes.append(prefix)
        profiles.append(
            VendorProfile(
                vendor_code=code,
                name=vendor_name(stem, product_group(groups[0]), stream.child("trade")),
                groups=groups,
                catalog=_draw_catalog(stream.child("catalog"), groups, prefix, numbers),
                invoice_style=draw_invoice_style(stream.child("invoices"), prefix),
                agreement_number=numbers.draw(AGREEMENT_NUMBER, stream.child("agreement"), agreement_number),
                accounts=_draw_accounts(stream.child("accounts"), banks, numbers, calendar),
                persona=draw_persona(stream.child("persona")) if personas is None else personas[code],
            )
        )
    return tuple(
        replace(profile, services=_draw_services(Stream(master_seed, f"vendor/{profile.vendor_code}"), prefix, numbers))
        for profile, prefix in zip(profiles, prefixes, strict=True)
    )


def _draw_services(stream: Stream, prefix: str, numbers: IdentifierRegistry) -> tuple[CatalogItem, ...]:
    """A vendor's service items: unit MO, product group Services, numbered like its goods."""
    source = stream.child("services")
    order = service_description_order(source.child("descriptions"))
    return tuple(
        CatalogItem(
            item_number=numbers.draw(ITEM_NUMBER, source, item_number),
            description=draw_description(order, numbers),
            vendor_part_number=numbers.draw(VENDOR_PART_NUMBER, source, lambda s: vendor_part_number(s, prefix)),
            base_uom=SERVICE_UOM,
            product_group=SERVICE_GROUP,
        )
        for _ in range(SERVICES_PER_VENDOR)
    )


# Stage 2: contract features and plans -------------------------------------------------


def deal_contract_features(master_seed: int, count: int) -> tuple[ContractFeatures, ...]:
    """Contract features for count vendors; the decks guarantee every feature appears.

    With 40 vendors each amendment program, tier placement and decoy count of
    the decks is used exactly once; then four amendments lose their
    countersignature and four others move into the task window.
    """
    stream = Stream(master_seed, "contracts/features")
    programs = stream.shuffled(list(itertools.islice(itertools.cycle(AMENDMENT_PROGRAMS), count)))
    tiers = stream.shuffled(list(itertools.islice(itertools.cycle(TIER_PROGRAMS), count)))
    drafts = set(stream.sample(range(count), min(DRAFT_DECOYS, count)))
    price_lists = set(stream.sample(range(count), min(PRICE_LIST_DECOYS, count)))
    amended = [index for index, program in enumerate(programs) if program]
    marked = stream.sample(amended, min(UNSIGNED_AMENDMENTS + FUTURE_AMENDMENTS, len(amended)))
    unsigned, future = set(marked[:UNSIGNED_AMENDMENTS]), set(marked[UNSIGNED_AMENDMENTS:])
    features = []
    for index in range(count):
        vendor_stream = stream.child(str(index))
        amendments = [AmendmentFeature(kind) for kind in programs[index]]
        if index in unsigned:
            amendments[-1] = replace(amendments[-1], countersigned=False)
        if index in future:
            amendments[-1] = replace(amendments[-1], timing="tasks")
        placement, scope = tiers[index]
        features.append(
            ContractFeatures(
                tier_placement=placement,
                tier_scope=scope,
                pack_rows=vendor_stream.weighted_choice([0, 1, 2], [5, 3, 2]),
                discount=vendor_stream.chance(2, 5),
                freight_kind=vendor_stream.weighted_choice(FREIGHT_KINDS, [4, 2, 2]),
                tax_kind=vendor_stream.weighted_choice(TAX_KINDS, [4, 3, 3]),
                pricing_phrase=vendor_stream.weighted_choice(["as_amended", "in_force_under_section"], [2, 1]),
                amendments=tuple(amendments),
                draft_decoy=index in drafts,
                price_list_decoy=index in price_lists,
            )
        )
    return tuple(features)


def _tier_room(base_cents: int) -> bool:
    """True when a tier table whose first tier is base_cents can have two tiers at or above 1.00 USD (ruling D55)."""
    return base_cents > PRICE_FLOOR_CENTS


def _draw_tier_table(stream: Stream, scope_kind: str, scope: str, uom: str, base_cents: int) -> TierTable:
    """A tier table of 2 to 4 tiers from base_cents, each lower tier 2 to 15 percent below the one before.

    No tier falls below 1.00 USD (coordinator ruling D55, _tier_price): a
    base price that leaves no room for the drawn number of tiers keeps as
    many as fit, at least two; ValueError when not even two fit (_tier_room).
    """
    if not _tier_room(base_cents):
        raise ValueError(f"a tier table from {base_cents} cents has no room for two tiers of 1.00 USD or more")
    count = min(stream.randint(2, 4), base_cents - PRICE_FLOOR_CENTS + 1)
    limits: set[int] = set()
    while len(limits) < count - 1:
        limits.add(stream.log_uniform(100, 10_000))
    tiers = [Tier(1, base_cents)]
    for rank, limit in enumerate(sorted(limits), start=1):
        price = _scaled(tiers[-1].unit_price_cents, -stream.randint(200, 1500))
        tiers.append(Tier(limit, _tier_price(price, tiers[-1].unit_price_cents, count - 1 - rank)))
    return TierTable(
        scope_kind=scope_kind,
        scope=scope,
        uom=uom,
        tiers=tuple(tiers),
        period=stream.choice(PERIODS),
        pricing_rule=stream.choice(PRICING_RULES),
        counting_rule=stream.choice(COUNTING_RULES),
    )


def _draw_pack(stream: Stream, item: CatalogItem, avoid: PackSize | None = None) -> PackSize:
    choices = [
        PackSize(pack, units)
        for base, pack in vocab.UNIT_PAIRS
        if base == item.base_uom
        for units in PACK_UNITS[pack]
        if PackSize(pack, units) != avoid
    ]
    return stream.choice(choices)


def _draw_payment(stream: Stream, with_discount: bool, previous: DiscountTerms | None = None) -> PaymentTerms:
    net = stream.choice((30, 45, 60))
    if not with_discount:
        return PaymentTerms(net)
    while True:
        discount = DiscountTerms(
            rate_basis_points=50 * stream.randint(1, 6),
            window_days=stream.randint(7, 20),
            basis=stream.choice(DISCOUNT_BASIS_DATES),
            base=stream.choice(DISCOUNT_BASES),
        )
        if discount != previous:
            return PaymentTerms(net, discount)


def _draw_freight(stream: Stream, kind: str) -> FreightTerms:
    if kind == "billable_below_order_value":
        return FreightTerms(kind, 10_000 * stream.log_uniform(25, 500))
    return FreightTerms(kind)


def _repriced(rows: tuple[ScheduleRow, ...], change_basis_points: int) -> tuple[ScheduleRow, ...]:
    """Every row of a schedule with one common price change; items, packs and tier limits stay.

    No price falls below 1.00 USD (coordinator ruling D55): a flat price
    stops at it (_cut_price) and each tier keeps one cent above it per tier
    after it (_tier_price), so a row already at that floor keeps its price.
    """
    repriced: list[ScheduleRow] = []
    for row in rows:
        if isinstance(row, PriceRow):
            repriced.append(replace(row, unit_price_cents=_cut_price(row.unit_price_cents, change_basis_points)))
        elif isinstance(row, TierRow):
            tiers: list[Tier] = []
            count = len(row.table.tiers)
            for rank, tier in enumerate(row.table.tiers):
                price = _scaled(tier.unit_price_cents, change_basis_points)
                after = count - 1 - rank
                price = (
                    max(PRICE_FLOOR_CENTS + after, price)
                    if not tiers
                    else _tier_price(price, tiers[-1].unit_price_cents, after)
                )
                tiers.append(Tier(tier.from_quantity, price))
            repriced.append(replace(row, table=replace(row.table, tiers=tuple(tiers))))
        else:
            # A payment-terms row states no price.
            repriced.append(row)
    return tuple(repriced)


def _price_change(stream: Stream) -> int:
    """A price cut of 3 to 30 percent, in signed basis points: no amendment raises a price (ruling D37)."""
    return -stream.randint(*PRICE_CUT_BASIS_POINTS)


def _tier_item(stream: Stream, items: list[CatalogItem], prices: Mapping[str, int]) -> CatalogItem:
    """The item of an item-scope tier table, drawn from items: one whose price leaves room for tiers (ruling D55).

    The first draw is among all the items; only when it falls on an item at
    1.00 USD, which no tier below it can follow (_tier_room), is the item
    drawn again among those that leave room. ValueError when none does.
    """
    item = stream.choice(items)
    if _tier_room(prices[item.item_number]):
        return item
    roomy = [other for other in items if _tier_room(prices[other.item_number])]
    if not roomy:
        raise ValueError("no item leaves room for a tier table of two tiers at or above 1.00 USD")
    return stream.choice(roomy)


class _PlanDraft:
    """The running state while one contract plan is drawn."""

    def __init__(self, profile: VendorProfile) -> None:
        self.profile = profile
        self.schedules: dict[str, SchedulePlan] = {}
        self.current_rows: dict[str, tuple[ScheduleRow, ...]] = {}
        self.packs: dict[str, PackSize] = {}


def draw_contract_plan(
    profile: VendorProfile, features: ContractFeatures, calendar: WorldCalendar, stream: Stream, vendor_id: str
) -> ContractPlan:
    """A contract plan with the given features and drawn values (prices, dates, rates)."""
    party = ContractParty(vendor_id, profile.vendor_code, profile.name, profile.agreement_number)
    draft = _PlanDraft(profile)
    start = _day_between(stream.child("start"), calendar.contracts_start, calendar.contracts_end)
    price_stream = stream.child("prices")
    # Catalog and contract prices: log-uniform over SPEC 5.1's unit-price range, in whole cents (ruling D31).
    prices = {item.item_number: price_stream.log_uniform(*UNIT_PRICE_CENTS) for item in profile.catalog}
    main_items = [item for item in profile.catalog if item.product_group == profile.groups[0]]
    tier_stream = stream.child("tiers")
    tier_table = None
    if features.tier_placement != "none":
        if features.tier_scope == "item":
            item = _tier_item(tier_stream, main_items, prices)
            tier_table = _draw_tier_table(
                tier_stream, "item", item.item_number, item.base_uom, prices[item.item_number]
            )
        else:
            # A group's tier table prices every item of the group alike, so
            # the group's items share one base price, the first tier's: the
            # first item's price that leaves room for tiers (ruling D55).
            shared = next(
                (prices[item.item_number] for item in main_items if _tier_room(prices[item.item_number])), None
            )
            if shared is None:
                raise ValueError(f"no item of {profile.vendor_code}'s main group leaves room for a tier table")
            for item in main_items:
                prices[item.item_number] = shared
            tier_table = _draw_tier_table(tier_stream, "group", profile.groups[0], main_items[0].base_uom, shared)
    pack_stream = stream.child("packs")
    for item in pack_stream.sample(profile.catalog, features.pack_rows):
        draft.packs[item.item_number] = _draw_pack(pack_stream, item)
    service_stream = stream.child("service-prices")
    service_rows = [PriceRow(item, service_stream.log_uniform(*SERVICE_PRICE_CENTS)) for item in profile.services]
    letters = "BC"[: len(profile.groups)]
    for letter, group_name in zip(letters, profile.groups, strict=True):
        rows: list[ScheduleRow] = [
            PriceRow(item, prices[item.item_number], draft.packs.get(item.item_number))
            for item in profile.catalog
            if item.product_group == group_name
        ]
        if letter == "B":
            # The main schedule prices the service items too, in its one price section.
            rows += service_rows
        if tier_table is not None and features.tier_placement == "schedule" and letter == "B":
            rows.append(TierRow(tier_table))
        draft.schedules[letter] = SchedulePlan(letter, start, tuple(rows))
        draft.current_rows[letter] = tuple(rows)
    terms_stream = stream.child("terms")
    agreement = AgreementTerms(
        effective_from=start,
        pricing_phrase=features.pricing_phrase if len(letters) == 1 else "as_amended",
        payment=_draw_payment(terms_stream, features.discount),
        freight=_draw_freight(terms_stream, features.freight_kind),
        tax=TaxTerms(features.tax_kind),
        tier_tables=(tier_table,) if tier_table is not None and features.tier_placement == "agreement" else (),
    )
    amendments = _draw_amendments(draft, agreement, features, calendar, stream.child("amendments"))
    plan = ContractPlan(
        party=party,
        catalog=profile.catalog,
        agreement=agreement,
        schedules=tuple(draft.schedules.values()),
        amendments=amendments,
        services=profile.services,
    )
    return replace(plan, decoys=_draw_decoys(plan, features, calendar, stream.child("decoys")))


def _amendment_dates(features: ContractFeatures, start: date, calendar: WorldCalendar, stream: Stream) -> list[date]:
    history = [feature for feature in features.amendments if feature.timing == "history"]
    # History amendments fall after the first quarter of the history year, so
    # that orders priced by the original schedule can precede them.
    first = max(start + timedelta(days=60), calendar.history_start + timedelta(days=90))
    last = calendar.history_end - timedelta(days=150)
    span = list(range((last - first).days + 1))
    history_days = sorted(first + timedelta(days=offset) for offset in stream.sample(span, len(history)))
    dates = []
    for feature in features.amendments:
        if feature.timing == "history":
            dates.append(history_days.pop(0))
        else:
            dates.append(
                _day_between(stream, calendar.tasks_start + timedelta(days=30), calendar.tasks_end - timedelta(days=30))
            )
    return dates


def _draw_amendments(
    draft: _PlanDraft, agreement: AgreementTerms, features: ContractFeatures, calendar: WorldCalendar, stream: Stream
) -> tuple[AmendmentPlan, ...]:
    dates = _amendment_dates(features, agreement.effective_from, calendar, stream.child("dates"))
    payment, freight, tax = agreement.payment, agreement.freight, agreement.tax
    tiered = {
        item.item_number
        for table in [
            *agreement.tier_tables,
            *(row.table for rows in draft.current_rows.values() for row in rows if isinstance(row, TierRow)),
        ]
        for item in draft.profile.catalog
        if table.covers(item)
    }
    amendments = []
    for number, (feature, effective_from) in enumerate(zip(features.amendments, dates, strict=True), start=1):
        change_stream = stream.child(str(number))
        letter = change_stream.choice(sorted(draft.schedules))
        change: AmendmentChange
        if feature.kind in ("schedule_by_reference", "schedule_naming_items"):
            rows = _repriced(draft.current_rows[letter], _price_change(change_stream))
            change = ScheduleReplacement(letter, rows, by_reference=feature.kind == "schedule_by_reference")
            if feature.countersigned:
                draft.current_rows[letter] = rows
        elif feature.kind == "item_prices":
            price_rows = [
                row for row in draft.current_rows[letter] if isinstance(row, PriceRow) and not row.item.is_service
            ]
            # Items priced by a tier table keep their price, and so does an
            # item that no cut of 3 percent or more can lower without falling
            # below 1.00 USD (ruling D55); if every item is excluded, the first
            # row changes anyway, stopping at 1.00 USD.
            candidates = [
                row
                for row in price_rows
                if row.item.item_number not in tiered
                and _scaled(row.unit_price_cents, -PRICE_CUT_BASIS_POINTS[0]) >= PRICE_FLOOR_CENTS
            ] or price_rows[:1]
            chosen = change_stream.sample(candidates, min(len(candidates), change_stream.randint(1, 3)))
            change = ItemPriceChange(
                letter,
                tuple(
                    replace(row, unit_price_cents=_cut_price(row.unit_price_cents, _price_change(change_stream)))
                    for row in chosen
                ),
            )
        elif feature.kind.startswith("payment_terms"):
            payment = _draw_payment(change_stream, True, payment.discount)
            change = PaymentTermsChange(payment, by_reference=feature.kind.endswith("by_reference"))
        elif feature.kind.startswith("freight"):
            kind = change_stream.choice([kind for kind in FREIGHT_KINDS if kind != freight.kind])
            freight = _draw_freight(change_stream, kind)
            change = FreightTermsChange(freight, by_reference=feature.kind.endswith("by_reference"))
        elif feature.kind.startswith("tax"):
            tax = TaxTerms(change_stream.choice([kind for kind in TAX_KINDS if kind != tax.kind]))
            change = TaxTermsChange(tax, by_reference=feature.kind.endswith("by_reference"))
        else:
            # A pack-size change replaces no line, so it takes an item whose line states no pack: one governing text
            # states a term on any date (SPEC 3.4.3).
            unpacked = [item for item in draft.profile.catalog if item.item_number not in draft.packs]
            item = change_stream.choice(unpacked)
            pack = _draw_pack(change_stream, item, avoid=draft.packs.get(item.item_number))
            change = PackSizeChange(item, pack)
            if feature.countersigned:
                # No later change replaces the item's line (ContractPlan refuses one on or after a pack-size change),
                # so the schedule's rows keep stating no pack for it; a later pack-size change takes another item.
                draft.packs[item.item_number] = pack
        amendments.append(AmendmentPlan(number, effective_from, feature.countersigned, (change,)))
    return tuple(amendments)


def _draw_decoys(
    plan: ContractPlan, features: ContractFeatures, calendar: WorldCalendar, stream: Stream
) -> tuple[DecoyPlan, ...]:
    """Unregistered documents that name the vendor's items with prices no registered document states.

    A draft amendment decoy names one or two items that no tier table of the
    plan covers and prices each 3 to 30 percent below the item's schedule
    price, its price in force on the draft's stated effective date unless an
    amendment changes it (price_draft_decoys prices the draft again against
    the finished contract). A vendor price list is no amendment: it names two
    to four items 5 to 25 percent above their schedule prices.

    Every price lies in 1.00 to 2,000.00 USD (coordinator ruling D55). An
    item whose draft range holds no price of 1.00 USD or more that no
    registered document states (_draft_range) gets no draft, and an item
    priced so high that 5 percent above it passes 2,000.00 USD gets no list
    row: each such item that the sample draws is replaced by an item that
    has room, drawn from the same stream (left out when none has), and a
    list price stops at 2,000.00 USD (_list_price).
    """
    schedule_rows = [row for schedule in plan.schedules for row in schedule.rows if isinstance(row, PriceRow)]
    base = {row.item.item_number: row.unit_price_cents for row in schedule_rows}
    stated = {number: {cents} for number, cents in base.items()}
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement | ItemPriceChange):
                for row in change.rows:
                    if isinstance(row, PriceRow):
                        stated[row.item.item_number].add(row.unit_price_cents)

    decoys: list[DecoyPlan] = []
    if features.draft_decoy:
        draft_stream = stream.child("draft")
        stated_effective_from = _day_between(draft_stream, calendar.history_start, calendar.tasks_end)
        tables = [
            *plan.agreement.tier_tables,
            *(row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)),
        ]
        untiered = [item for item in plan.catalog if not any(table.covers(item) for table in tables)]
        items = draft_stream.sample(untiered, min(len(untiered), draft_stream.randint(1, 2)))
        items = _with_room(
            draft_stream,
            items,
            untiered,
            lambda item: _has_draft_price(base[item.item_number], stated[item.item_number]),
        )
        draft_rows = []
        for item in items:
            price = base[item.item_number]
            cut = _scaled(price, -draft_stream.randint(*PRICE_CUT_BASIS_POINTS))
            draft_rows.append(PriceRow(item, _draft_price(price, cut, stated[item.item_number])))
        if draft_rows:
            decoys.append(
                DraftAmendmentDecoy(
                    number=len(plan.amendments) + 1,
                    stated_effective_from=stated_effective_from,
                    rows=tuple(draft_rows),
                    marked_draft=draft_stream.chance(1, 2),
                )
            )
    if features.price_list_decoy:
        list_stream = stream.child("price-list")
        year = list_stream.choice((calendar.history_end.year, calendar.tasks_start.year))
        listed = list_stream.sample(plan.catalog, min(len(plan.catalog), list_stream.randint(2, 4)))
        listed = _with_room(list_stream, listed, list(plan.catalog), lambda item: _list_room(base[item.item_number]))
        list_rows = []
        for item in listed:
            schedule_price = base[item.item_number]
            drawn = _scaled(schedule_price, list_stream.randint(*LIST_PRICE_BASIS_POINTS))
            list_rows.append(PriceRow(item, _list_price(drawn, schedule_price, stated[item.item_number])))
        if list_rows:
            decoys.append(PriceListDecoy(year, tuple(list_rows)))
    return tuple(decoys)


def _with_room(
    stream: Stream, drawn: list[CatalogItem], pool: list[CatalogItem], has_room: Callable[[CatalogItem], bool]
) -> list[CatalogItem]:
    """The drawn items, each one without room replaced by an item of pool with room, drawn from stream (ruling D55).

    A replacement is none of the drawn items nor an earlier replacement; a
    drawn item without room is left out when no such item has room. Items
    with room keep their place, so a sample with room is returned unchanged
    and draws nothing more.
    """
    kept: list[CatalogItem] = []
    for item in drawn:
        if not has_room(item):
            spare = [other for other in pool if has_room(other) and other not in drawn and other not in kept]
            if not spare:
                continue
            item = stream.choice(spare)
        kept.append(item)
    return kept


def _list_room(schedule_price: int) -> bool:
    """True when the lowest list markup (5 percent) keeps an item's list price at or below 2,000.00 USD (D55)."""
    return _scaled(schedule_price, LIST_PRICE_BASIS_POINTS[0]) <= PRICE_TOP_CENTS


def _list_price(drawn: int, schedule_price: int, taken: Collection[int]) -> int:
    """A vendor price list's price for an item: drawn, at most 2,000.00 USD (ruling D55), off every taken price.

    The price starts at drawn, or at 2,000.00 USD when drawn is higher, and
    moves up a cent at a time, up to 2,000.00 USD, then down from the start,
    to just above schedule_price, until no registered document states it
    (taken). ValueError when every such price is taken.
    """
    start = min(drawn, PRICE_TOP_CENTS)
    for cents in itertools.chain(range(start, PRICE_TOP_CENTS + 1), range(start - 1, schedule_price, -1)):
        if cents not in taken:
            return cents
    raise ValueError(f"every list price above {schedule_price} cents up to {PRICE_TOP_CENTS} cents is taken")


def _draft_range(in_force: int) -> range:
    """The whole-cent prices a draft may state for an item priced in_force (rulings D37 and D55).

    They lie 3 to 30 percent below in_force, both ends included, and at
    1.00 USD or more; the range is empty for a price below 1.04 USD.
    """
    low_cut, high_cut = PRICE_CUT_BASIS_POINTS
    low = max(PRICE_FLOOR_CENTS, -(-in_force * (10_000 - high_cut) // 10_000))
    high = in_force * (10_000 - low_cut) // 10_000
    return range(low, high + 1)


def _has_draft_price(in_force: int, taken: Collection[int]) -> bool:
    """True when the draft range of an item priced in_force holds a price that is not in taken."""
    return any(cents not in taken for cents in _draft_range(in_force))


def _draft_price(in_force: int, target: int, taken: Collection[int]) -> int:
    """The price nearest target in the draft range of in_force (_draft_range) that is not in taken (D37, D55).

    Ties go to the lower price. ValueError when every price of the range is
    taken or the range holds no whole cent of 1.00 USD or more.
    """
    span = _draft_range(in_force)
    if not span:
        raise ValueError(f"no whole-cent price of 1.00 USD or more lies 3 to 30 percent below {in_force} cents")
    low, high = span[0], span[-1]
    start = min(high, max(low, target))
    for offset in range(high - low + 1):
        for cents in (start - offset, start + offset):
            if low <= cents <= high and cents not in taken:
                return cents
    raise ValueError(f"every price 3 to 30 percent below {in_force} cents is stated by a registered document")


def _below_by_a_cut(in_force: int, cents: int) -> bool:
    """True when cents lies 3 to 30 percent below in_force, both ends included (ruling D37)."""
    low_cut, high_cut = PRICE_CUT_BASIS_POINTS
    return (10_000 - high_cut) * in_force <= 10_000 * cents <= (10_000 - low_cut) * in_force


def _plain_drafts(plan: ContractPlan) -> list[DraftAmendmentDecoy]:
    """The plan's draft amendment decoys that name items (foundations' drafts), not a schedule restatement."""
    return [decoy for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is None]


def price_draft_decoys(
    master_seed: int, constants: WorldConstants, calendar: WorldCalendar, plans: tuple[ContractPlan, ...]
) -> tuple[ContractPlan, ...]:
    """The plans with every plain draft amendment decoy priced against the finished registered contract (D37).

    Coordinator ruling D37: no amendment document, registered or not, states
    for an item a price above that item's price in force on the amendment's
    stated effective date, and an unregistered draft prices its items 3 to 30
    percent below it. A draft is drawn with its contract (draw_contract_plan),
    but the class layer's contract phase may then add amendments, tier tables
    or a schedule of its own, so this pass builds the corpus of the plans as
    they stand (drafts govern nothing, so they leave every price in force as
    it is) and reads each named item's price in force on the draft's stated
    effective date. A row whose drawn price already lies 3 to 30 percent below
    that price keeps it, so a draft whose items no amendment touches keeps its
    drawn prices and a second pass changes nothing; any other row takes the
    ratio of its drawn price to the item's schedule price, applied to the
    price in force and clamped into the range. Either price then moves to the
    nearest cent of the range that no registered document states for the
    item. The range holds no price below 1.00 USD (coordinator ruling D55,
    _draft_range). A row whose item a tier table covers, on any date, that
    has no flat price in force on the stated date, or whose range holds no
    price that no registered document states (an item priced below 1.04 USD
    gets no draft), or that a schedule restated in full by a registered
    amendment prices (ruling D67: a C05 task's items), names another item of
    the vendor instead, one that qualifies, drawn from the stream
    contracts/<vendor>/draft-prices/<draft number>: an item of no restated
    schedule where one qualifies (a restated row keeps its own item where
    none does). A draft that restates a schedule (a class module's
    near-duplicate, with a replacement) is the class module's to price and
    is left as it is. ValueError when no item or no price qualifies, or the
    corpus cannot be built.
    """
    if not any(_plain_drafts(plan) for plan in plans):
        return plans
    corpus = build_corpus(master_seed, constants, calendar, plans)
    return tuple(_priced_drafts(plan, corpus, master_seed) for plan in plans)


def _registered_prices(corpus: Corpus, vendor_code: str, item: CatalogItem) -> set[int]:
    """Every flat price that a registered document states for the item, governing or not."""
    return {
        statement.value.unit_price_cents
        for statement in corpus.statements(vendor_code, Term("price", item.item_number))
        if isinstance(statement.value, Price)
    }


def _draftable(corpus: Corpus, vendor_code: str, item: CatalogItem, day: date) -> Price | None:
    """The item's flat price in force on day, when a draft can name the item; else None.

    A draft can name an item that no tier table covers on any date, that has
    a flat price in force on day, and whose draft range (_draft_range: 3 to
    30 percent below that price, 1.00 USD or more) holds a price that no
    registered document states for it (rulings D37 and D55).
    """
    if corpus.statements(vendor_code, Term("tiers", item.item_number)):
        return None
    statement = corpus.term_in_force(vendor_code, Term("price", item.item_number), day)
    if statement is None or not isinstance(statement.value, Price):
        return None
    taken = _registered_prices(corpus, vendor_code, item)
    return statement.value if _has_draft_price(statement.value.unit_price_cents, taken) else None


def _priced_drafts(plan: ContractPlan, corpus: Corpus, master_seed: int) -> ContractPlan:
    """One plan with its plain drafts priced against the corpus (price_draft_decoys)."""
    code = plan.party.vendor_code
    schedule_prices = {
        row.item.item_number: row.unit_price_cents
        for schedule in plan.schedules
        for row in schedule.rows
        if isinstance(row, PriceRow)
    }
    # Coordinator ruling D67 (SPEC 6.5): a plain draft names no item of a schedule that a registered amendment
    # restates in full (a C05 task's schedule among them), so no C05 task gains an unregistered amendment that
    # prices its item; such a row names another item, as an undraftable one does, and keeps its own only where no
    # other item qualifies (a background contract restates in full in a foundations-only world).
    restated = {
        row.item
        for amendment in plan.amendments
        for change in amendment.changes
        if isinstance(change, ScheduleReplacement)
        for row in plan.schedule(change.schedule_letter).rows
        if isinstance(row, PriceRow)
    }
    decoys: list[DecoyPlan] = []
    for decoy in plan.decoys:
        if not isinstance(decoy, DraftAmendmentDecoy) or decoy.replacement is not None:
            decoys.append(decoy)
            continue
        day = decoy.stated_effective_from
        stream = Stream(master_seed, f"contracts/{code}/draft-prices/{decoy.number}")
        named = {row.item for row in decoy.rows}
        rows = []
        for row in decoy.rows:
            item = row.item
            in_force = None if item in restated else _draftable(corpus, code, item, day)
            if in_force is None:
                pool = [other for other in plan.catalog if other not in named and _draftable(corpus, code, other, day)]
                others = [other for other in pool if other not in restated]
                if not others and item in restated:
                    in_force = _draftable(corpus, code, item, day)
                if in_force is None:
                    others = others or pool
                    if not others:
                        raise ValueError(f"no item of {code} has a flat price in force on {day} for a draft amendment")
                    item = stream.choice(others)
                    named.add(item)
                    in_force = _draftable(corpus, code, item, day)
                    assert in_force is not None
            price, target = in_force.unit_price_cents, row.unit_price_cents
            if item != row.item or not _below_by_a_cut(price, target):
                schedule_price = schedule_prices[row.item.item_number]
                target = (2 * price * row.unit_price_cents + schedule_price) // (2 * schedule_price)
            rows.append(PriceRow(item, _draft_price(price, target, _registered_prices(corpus, code, item))))
        decoys.append(replace(decoy, rows=tuple(rows)))
    return replace(plan, decoys=tuple(decoys))


# Stage 3: the corpus ----------------------------------------------------------------------


def build_corpus(
    master_seed: int, constants: WorldConstants, calendar: WorldCalendar, plans: tuple[ContractPlan, ...]
) -> Corpus:
    """The payables policy and every contract plan, built into the corpus."""
    builder = CorpusBuilder(world_namespace(master_seed), constants)
    builder.add_policy(calendar.contracts_start, Stream(master_seed, "corpus/policy"))
    for plan in plans:
        builder.add_contract(plan, Stream(master_seed, f"corpus/{plan.party.vendor_code}"))
    return builder.build()


# Stage 4: the ledger and the vendor records ------------------------------------------------


def add_vendor_master(
    ledger: LedgerBuilder, vendor_side: VendorSideBuilder, profiles: tuple[VendorProfile, ...]
) -> None:
    """Vendors, items (goods and service items), vendor part numbers, bank accounts and personas."""
    for profile in profiles:
        vendor = ledger.add_vendor(profile.vendor_code, profile.name)
        for catalog_item in (*profile.catalog, *profile.services):
            item = ledger.add_item(catalog_item)
            ledger.add_vendor_item(vendor, item, catalog_item.vendor_part_number)
        for account in profile.accounts:
            ledger.add_bank_account(
                vendor,
                account.bank.name,
                account.bank.routing_number,
                account.account_number,
                status=account.status,
                valid_from=account.valid_from,
                valid_to=account.valid_to,
            )
        vendor_side.set_persona(profile.vendor_code, profile.persona)


def add_ledger_conversions(
    ledger: LedgerBuilder,
    corpus: Corpus,
    profiles: tuple[VendorProfile, ...],
    master_seed: int,
    reserved: frozenset[str] = frozenset(),
    excluded: frozenset[tuple[str, str, str]] = frozenset(),
) -> None:
    """Ledger unit conversions for some items whose pack size no contract states; none for reserved items.

    Every row is for the item's own vendor: source 4 of test-set
    specification 3.4.2 is "a unit-conversion row of the ledger for that
    vendor and item", and erp.unit_conversions.vendor_id is NOT NULL. Each item
    draws from its own stream, so a reservation changes no other item's
    conversion, and about three items in ten get a row. excluded names
    (vendor code, product group, pack unit) triples whose drawn rows are left
    out, every draw unchanged: a sequence's trusted fact is keyed by vendor,
    item family and unit pair, so no row may give another item of that family
    another factor for that unit (SPEC 3.4.2).
    """
    for profile in profiles:
        vendor = ledger.vendor(profile.vendor_code)
        for catalog_item in profile.catalog:
            if catalog_item.item_number in reserved:
                continue
            if corpus.statements(profile.vendor_code, Term("pack", catalog_item.item_number)):
                continue
            stream = Stream(master_seed, f"conversions/{profile.vendor_code}/{catalog_item.item_number}")
            if stream.chance(3, 10):
                pack = _draw_pack(stream, catalog_item)
                if (profile.vendor_code, catalog_item.product_group, pack.pack_uom) in excluded:
                    continue
                ledger.add_unit_conversion(
                    ledger.item(catalog_item.item_number), vendor, pack.pack_uom, catalog_item.base_uom, pack.units
                )


def _schedule_price(corpus: Corpus, vendor_code: str, item: CatalogItem, day: date) -> int | None:
    """The item's price on day if the original schedule states it and no tier table prices the item.

    Background orders use only such prices, so no amended price and no tier
    price reaches a ledger row (specification H2).
    """
    if corpus.statements(vendor_code, Term("tiers", item.item_number)):
        return None
    statement = corpus.term_in_force(vendor_code, Term("price", item.item_number), day)
    if statement is None or statement.document.doc_kind != "price_schedule" or not isinstance(statement.value, Price):
        return None
    return statement.value.unit_price_cents


def _net_days_on(corpus: Corpus, vendor_code: str, day: date) -> int:
    statement = corpus.term_in_force(vendor_code, Term("payment"), day)
    if statement is None or not isinstance(statement.value, PaymentTerms):
        raise ValueError(f"no payment terms in force for {vendor_code} on {day}")
    return statement.value.net_days


@dataclass(frozen=True)
class HistoryContext:
    """What adding one vendor's history needs: the builders, the corpus and the vendor.

    open_orders is the most open orders the history plants (the plan's
    allowance, planner.VendorPlan.open_order_allowance; test-set
    specification 6.9).
    """

    ledger: LedgerBuilder
    vendor_side: VendorSideBuilder
    corpus: Corpus
    numbers: IdentifierRegistry
    constants: WorldConstants
    calendar: WorldCalendar
    profile: VendorProfile
    plan: ContractPlan
    vendor: Vendor
    reserved: frozenset[str] = frozenset()
    open_orders: int = 2

    def parts(self) -> dict[str, tuple[str, str]]:
        """Item id to vendor part number and buyer item number, for shipment lines (goods and service items)."""
        return {
            self.ledger.item(item.item_number).item_id: (item.vendor_part_number, item.item_number)
            for item in (*self.profile.catalog, *self.profile.services)
        }


def credit_memo_item(
    profile: VendorProfile,
    corpus: Corpus,
    reserved: frozenset[str],
    master_seed: int,
    calendar: WorldCalendar = CALENDAR,
    *,
    ordered: frozenset[str] = frozenset(),
) -> CatalogItem:
    """The item of the vendor's background price correction (SPEC 3.1; coordinator ruling D36).

    It is drawn, from the stream history/<vendor>/credit-memo-item, among the
    vendor's goods outside reserved (the items a task holds or a case bills,
    add_credit_memos) and outside ordered (the items of an order line that a
    task or session planted), that no tier table covers on any date and
    whose price in force on the first day of the history year is their
    original schedule's, as every background order's is (_add_order), so the
    correction changes no tier count, gold value or ceiling. When the cases
    have taken every such goods item, the vendor's service item takes its
    place on the same terms (a service line, _add_credit_memo_order). When
    the cases have taken that too, the same two pools are drawn again with
    only reserved left out: an item that a planted order names but no case
    bills and no task holds, which the background orders may name as well
    (_add_order leaves out only the items a task holds). D36 asks only that
    no task or session bill the item. The schedule price must also lie below
    2,000.00 USD, so that the invoice can bill above it within the unit-price
    range (coordinator ruling D55). The pools are credit_memo_pools'.
    GenerationError when every goods and service item is held, billed or not
    plainly priced by its schedule below 2,000.00 USD.

    Coordinator ruling D54 has the plan leave every vendor an item that no
    case can bill; the item works here when no task reserves it, no tier
    table covers it and its schedule prices it on the first day of the
    history year below 2,000.00 USD, a goods item or the service item alike.
    """
    code = profile.vendor_code
    for eligible in credit_memo_pools(profile, corpus, reserved, calendar, ordered=ordered):
        if eligible:
            return Stream(master_seed, f"history/{code}/credit-memo-item").choice(list(eligible))
    raise GenerationError(
        f"{code}: no goods or service item is free of tasks, cases and tier tables and priced by its schedule for "
        "the vendor's background credit memo (SPEC 3.1; ruling D36)"
    )


def credit_memo_pools(
    profile: VendorProfile,
    corpus: Corpus,
    reserved: frozenset[str],
    calendar: WorldCalendar = CALENDAR,
    *,
    ordered: frozenset[str] = frozenset(),
) -> tuple[tuple[CatalogItem, ...], ...]:
    """The pools credit_memo_item draws from, in order; it takes the first that is not empty (ruling D36).

    Each pool holds the items, in catalog order, that no tier table covers on
    any date and whose price in force on the first day of the history year
    is stated by a price schedule and lies below 2,000.00 USD (_memo_price):
    the goods outside reserved and ordered, the service items outside
    reserved and ordered, then (when ordered is not empty) the goods and the
    service items outside reserved alone.
    """
    code = profile.vendor_code
    pools: list[tuple[CatalogItem, ...]] = []
    for excluded in dict.fromkeys((reserved | ordered, reserved)):
        for pool in (profile.catalog, profile.services):
            pools.append(
                tuple(
                    item
                    for item in pool
                    if item.item_number not in excluded
                    and _memo_price(corpus, code, item, calendar.history_start) is not None
                )
            )
    return tuple(pools)


def _memo_price(corpus: Corpus, vendor_code: str, item: CatalogItem, day: date) -> int | None:
    """The item's schedule price on day (_schedule_price) when an invoice can bill above it within 2,000.00 USD."""
    price = _schedule_price(corpus, vendor_code, item, day)
    return price if price is not None and price < PRICE_TOP_CENTS else None


def order_line_ids(ledger: LedgerBuilder) -> frozenset[str]:
    """The ids of every purchase-order line the ledger holds so far (add_credit_memos: the background's)."""
    return frozenset(row.po_line_id for row in ledger.rows() if isinstance(row, PurchaseOrderLine))


def _touched_items(ledger: LedgerBuilder, history_lines: Collection[str]) -> dict[str, set[str]]:
    """The item numbers, by vendor code, of every purchase-order line that is not one of history_lines."""
    rows = ledger.rows()
    numbers = {row.item_id: row.item_number for row in rows if isinstance(row, Item)}
    codes = {row.vendor_id: row.vendor_code for row in rows if isinstance(row, Vendor)}
    vendors = {row.po_id: codes[row.vendor_id] for row in rows if isinstance(row, PurchaseOrder)}
    found: dict[str, set[str]] = {}
    for row in rows:
        if isinstance(row, PurchaseOrderLine) and row.po_line_id not in history_lines:
            found.setdefault(vendors[row.po_id], set()).add(numbers[row.item_id])
    return found


def add_credit_memos(
    histories: Iterable[HistoryContext],
    cases: Iterable[tuple[str, JsonObject]],
    master_seed: int,
    history_lines: Collection[str] | None = None,
) -> dict[str, CatalogItem]:
    """Each vendor's credit memo, after every case is planted (SPEC 3.1; coordinator ruling D36).

    cases holds every task and session invoice as (vendor code, invoice
    spec), and history_lines the ids of the purchase-order lines the ledger
    held before the records phase (order_line_ids; None when there was no
    records phase). Left out are the items a task holds (history.reserved)
    and the items a case bills, so no task or session bills the corrected
    item; the items of an order line a task or session planted are left out
    too while another item qualifies (credit_memo_item, ordered). Each
    vendor's item is drawn by credit_memo_item and its order, receipt,
    invoice, payment and memo are planted by _add_credit_memo_order from the
    stream history/<vendor>/credit-memo. Added last, the memos change no
    draw of a task or session. Returns the items by vendor code.
    """
    histories = list(histories)
    ordered: dict[str, set[str]] = {}
    if histories and history_lines is not None:
        ordered = _touched_items(histories[0].ledger, history_lines)
    billed: dict[str, set[str]] = {}
    for case_vendor, invoice in cases:
        lines = invoice.get("lines")
        for line in lines if isinstance(lines, list) else []:
            number = line.get("item_number") if isinstance(line, dict) else None
            if isinstance(number, str):
                billed.setdefault(case_vendor, set()).add(number)
    found: dict[str, CatalogItem] = {}
    for history in histories:
        code = history.profile.vendor_code
        held = history.reserved | frozenset(billed.get(code, ()))
        item = credit_memo_item(
            history.profile,
            history.corpus,
            held,
            master_seed,
            history.calendar,
            ordered=frozenset(ordered.get(code, ())),
        )
        _add_credit_memo_order(history, Stream(master_seed, f"history/{code}/credit-memo"), item)
        found[code] = item
    return found


def add_background_history(history: HistoryContext, stream: Stream) -> None:
    """Closed orders received, invoiced and paid, then open orders still being delivered.

    The open orders are drawn as always and the earliest history.open_orders
    of them are planted, so the allowance changes no other draw. The
    vendor's credit memo comes later (add_credit_memos).
    """
    calendar = history.calendar
    closed_last = calendar.history_end - timedelta(days=150)
    closed = sorted(_day_between(stream, calendar.history_start, closed_last) for _ in range(stream.randint(3, 6)))
    open_first, open_last = calendar.history_end - timedelta(days=60), calendar.history_end - timedelta(days=15)
    opened = sorted(_day_between(stream, open_first, open_last) for _ in range(stream.randint(1, 2)))
    opened = opened[: max(0, history.open_orders)]
    for index, ordered_on in enumerate([*closed, *opened]):
        order_stream = stream.child(f"order/{index}")
        is_closed = index < len(closed)
        order = _add_order(history, order_stream, ordered_on, "closed" if is_closed else "open")
        if order is None:
            continue
        if is_closed:
            _receive_invoice_and_pay(history, order_stream, order)
        else:
            _deliver_in_part(history, order_stream, order)


def _add_order(history: HistoryContext, stream: Stream, ordered_on: date, status: str) -> PurchaseOrderRecord | None:
    """An order of one to four items priced by the original schedule; None if no item qualifies."""
    code = history.profile.vendor_code
    priced = [
        (item, price)
        for item in history.profile.catalog
        if item.item_number not in history.reserved
        and (price := _schedule_price(history.corpus, code, item, ordered_on)) is not None
    ]
    if not priced:
        return None
    chosen = stream.sample(priced, min(len(priced), stream.randint(1, 4)))
    lines = [
        OrderLine(
            history.ledger.item(item.item_number),
            stream.log_uniform(5, 400),
            item.base_uom,
            price,
            closed_for_receiving=status == "closed",
        )
        for item, price in chosen
    ]
    return history.ledger.add_purchase_order(
        history.vendor,
        history.numbers.draw(PO_NUMBER, stream, po_number),
        ordered_on=ordered_on,
        status=status,
        contract_reference=history.plan.party.agreement_number,
        lines=lines,
    )


def _receive(
    history: HistoryContext,
    stream: Stream,
    order: PurchaseOrderRecord,
    received_on: date,
    quantities: dict[str, int],
    *,
    completes: bool = False,
    service_period: tuple[date, date] | None = None,
) -> GoodsReceiptRecord:
    """A receipt of the given quantity per order line, and the delivered shipment that mirrors it.

    completes flags the delivery note as delivered in full: it is the delivery
    that completes the order. service_period makes it the service
    confirmation of that period (an order of a service item).
    """
    note = history.numbers.draw(DELIVERY_NOTE_NUMBER, stream, delivery_note_number)
    lines = [
        ReceivedLine(line, quantities[line.po_line_id], line.uom)
        for line in order.lines
        if quantities[line.po_line_id] > 0
    ]
    receipt = history.ledger.add_goods_receipt(
        order,
        received_on=received_on,
        delivery_note_number=note,
        lines=lines,
        delivered_in_full=completes,
        service_period=service_period,
    )
    shipped_on = received_on - timedelta(days=stream.randint(1, 4))
    history.vendor_side.add_shipment(
        history.profile.vendor_code,
        order.order.po_number,
        note,
        shipped_on,
        mirror_receipt(receipt, order, history.parts()),
    )
    return receipt


def _split(stream: Stream, order: PurchaseOrderRecord) -> list[dict[str, int]]:
    """The quantities of one or two receipts that together receive the whole order.

    Two receipts never bill equal lines and quantities, so their two invoices
    cannot meet the payables policy's resubmission rule by accident.
    """
    whole = {line.po_line_id: line.quantity for line in order.lines}
    if not stream.chance(1, 3):
        return [whole]
    first = {
        line.po_line_id: stream.randint(1, line.quantity - 1) if line.quantity > 1 else line.quantity
        for line in order.lines
    }
    second = {line.po_line_id: line.quantity - first[line.po_line_id] for line in order.lines}
    return [first, second] if any(second.values()) and first != second else [whole]


def _receive_invoice_and_pay(history: HistoryContext, stream: Stream, order: PurchaseOrderRecord) -> None:
    received_on = order.order.ordered_on
    parts = _split(stream, order)
    for part, quantities in enumerate(parts):
        received_on += timedelta(days=stream.randint(5, 20))
        receipt = _receive(
            history, stream.child(f"receipt/{part}"), order, received_on, quantities, completes=part == len(parts) - 1
        )
        _invoice_and_pay(history, stream.child(f"invoice/{part}"), order, receipt)


def _invoice_and_pay(
    history: HistoryContext,
    stream: Stream,
    order: PurchaseOrderRecord,
    receipt: GoodsReceiptRecord,
    *,
    corrected: bool = False,
) -> None:
    """A posted invoice of the receipt's goods, paid on the first payment run on or after its due date.

    Under the vendor's payment fence (PaymentFence) an invoice whose run falls
    on or after the fence's change is paid early, on the latest run before it,
    and one that no run before it can pay stops the build attempt.
    Goods lines only, and payment after any discount window: no freight or tax
    line hints at billability and no discount at discount terms (H2). A
    corrected invoice (the credit-memo order's, _add_credit_memo_order) bills
    its first line above the order price by 1 to 8 percent of that price,
    rounded down to whole cents and at least one cent (so a low price can
    be raised by a little less than 1 percent), and never above 2,000.00
    USD (_correction_excess, ruling D55); it is paid at the order
    price and the vendor's price-correction credit memo, issued 3 to 20 days
    after the payment, credits the difference (ruling D36).
    """
    code = history.profile.vendor_code
    invoice_date = receipt.receipt.received_on + timedelta(days=stream.randint(0, 3))
    by_id = {line.po_line_id: line for line in order.lines}
    items = {
        history.ledger.item(item.item_number).item_id: history.ledger.item(item.item_number)
        for item in (*history.profile.catalog, *history.profile.services)
    }
    goods: list[BilledLine] = []
    credit = 0
    for line in receipt.lines:
        po_line = by_id[line.po_line_id]
        price = po_line.unit_price_cents
        if corrected and not goods:
            excess = _correction_excess(price, stream.randint(*CORRECTION_BASIS_POINTS))
            credit = excess * line.quantity_received
            price += excess
        goods.append(
            BilledLine.goods(
                items[po_line.item_id],
                line.quantity_received,
                line.uom,
                price,
                po_line=po_line,
                delivery_note_numbers=(receipt.receipt.delivery_note_number,),
                service_period=receipt.receipt.service_period,
            )
        )
    invoice = history.ledger.add_invoice(
        history.vendor,
        history.numbers.draw(INVOICE_NUMBER, stream, history.profile.invoice_style.make),
        invoice_date=invoice_date,
        due_date=invoice_date + timedelta(days=_net_days_on(history.corpus, code, invoice_date)),
        po_number_as_billed=order.order.po_number if stream.chance(4, 5) else None,
        lines=goods,
        discount_cents=0,
        posted_on=invoice_date + timedelta(days=stream.randint(1, 4)),
    )
    header = invoice.invoice
    history.vendor_side.bill_shipment(code, receipt.receipt.delivery_note_number, header.vendor_invoice_number)
    paid_on = history.constants.next_payment_run(header.due_date)
    fence = history.profile.payment_fence
    if fence is not None:
        # The vendor's payment fence (near miss N6): paid before its bank-detail change, early if need be.
        fenced = fence.payment_date(history.constants, header.invoice_date, header.posted_on, paid_on)
        if fenced is None:
            raise GenerationError(
                f"{code}: the background invoice {header.vendor_invoice_number} of {header.invoice_date} cannot be "
                f"paid before the bank-detail change of {fence.change_on} (payment fence, SPEC 6.1 N6)"
            )
        paid_on = fenced
    account = history.ledger.account_on(history.vendor, paid_on)
    history.ledger.add_payment(
        invoice, account, amount_cents=header.total_cents - credit, discount_cents=0, paid_on=paid_on
    )
    if credit:
        history.vendor_side.add_credit_memo(
            code,
            history.numbers.draw(CREDIT_MEMO_NUMBER, stream, credit_memo_number),
            header.vendor_invoice_number,
            credit,
            "price_correction",
            paid_on + timedelta(days=stream.randint(3, 20)),
        )


def _correction_excess(price: int, basis_points: int) -> int:
    """The excess per unit a corrected invoice bills above the order price (rulings D36 and D55).

    basis_points of the order price, rounded down to whole cents and at least
    one cent, and no more than lifts the billed price to 2,000.00 USD. The
    order price lies below 2,000.00 USD (_memo_price), so the excess is
    always at least one cent; ValueError otherwise.
    """
    if price >= PRICE_TOP_CENTS:
        raise ValueError(f"an order price of {price} cents leaves no room for a correction within the range")
    return min(max(1, price * basis_points // 10_000), PRICE_TOP_CENTS - price)


def _add_credit_memo_order(history: HistoryContext, stream: Stream, item: CatalogItem) -> None:
    """The vendor's credit memo: a closed order of item, received in full, invoiced above its price (ruling D36).

    The order falls in the history year with the other closed orders, on a
    day up to which the item's schedule price has governed since the year's
    first day below 2,000.00 USD (_memo_price), and names item alone at that
    price; one delivery receives it, and the posted invoice bills it above
    that price (by 1 to 8 percent, in whole cents rounded down, at most
    2,000.00 USD, _invoice_and_pay), is paid
    at the order price and gets the vendor's price-correction credit memo for
    the difference (_invoice_and_pay). The memo therefore credits exactly
    what the invoice billed and the payment withheld. A service item is
    ordered for the calendar month after the order date, received by the
    service confirmation of that month on its last day and billed on a
    service line of that period (SPEC 3.4.3, P51).
    """
    code, calendar = history.profile.vendor_code, history.calendar
    last = calendar.history_start
    while last < calendar.history_end - timedelta(days=150) and _memo_price(
        history.corpus, code, item, last + timedelta(days=1)
    ):
        last += timedelta(days=1)
    ordered_on = _day_between(stream, calendar.history_start, last)
    price = _memo_price(history.corpus, code, item, ordered_on)
    if price is None:
        raise GenerationError(
            f"{code}: the credit-memo item {item.item_number} has no schedule price below {PRICE_TOP_CENTS} cents "
            f"on {ordered_on}"
        )
    period: tuple[date, date] | None = None
    if item.is_service:
        start = (ordered_on.replace(day=1) + timedelta(days=32)).replace(day=1)
        period = (start, (start + timedelta(days=32)).replace(day=1) - timedelta(days=1))
    quantity = stream.log_uniform(1, 20) if item.is_service else stream.log_uniform(5, 400)
    line = OrderLine(
        history.ledger.item(item.item_number),
        quantity,
        item.base_uom,
        price,
        closed_for_receiving=True,
        service_period=period,
    )
    order = history.ledger.add_purchase_order(
        history.vendor,
        history.numbers.draw(PO_NUMBER, stream, po_number),
        ordered_on=ordered_on,
        status="closed",
        contract_reference=history.plan.party.agreement_number,
        lines=[line],
    )
    [ordered] = order.lines
    received_on = ordered_on + timedelta(days=stream.randint(5, 20)) if period is None else period[1]
    quantities = {ordered.po_line_id: ordered.quantity}
    receipt = _receive(
        history, stream.child("receipt"), order, received_on, quantities, completes=True, service_period=period
    )
    _invoice_and_pay(history, stream.child("invoice"), order, receipt, corrected=True)


def _deliver_in_part(history: HistoryContext, stream: Stream, order: PurchaseOrderRecord) -> None:
    """An open order: part received, the rest an open scheduled delivery, part of it maybe in transit."""
    calendar, code = history.calendar, history.profile.vendor_code
    received = {line.po_line_id: 0 for line in order.lines}
    if stream.chance(1, 2):
        for line in order.lines:
            if line.quantity > 1:
                received[line.po_line_id] = stream.randint(1, line.quantity - 1)
        if any(received.values()):
            received_on = min(calendar.history_end, order.order.ordered_on + timedelta(days=stream.randint(5, 10)))
            _receive(history, stream.child("receipt"), order, received_on, received)
    parts = history.parts()
    in_transit = []
    for line in order.lines:
        remaining = line.quantity - received[line.po_line_id]
        scheduled_on = _day_between(
            stream, calendar.tasks_start + timedelta(days=5), calendar.tasks_start + timedelta(days=45)
        )
        history.ledger.add_scheduled_delivery(line, quantity=remaining, scheduled_on=scheduled_on, status="open")
        if stream.chance(1, 2):
            part, item_number = parts[line.item_id]
            in_transit.append(ShippedLine(part, item_number, remaining, line.uom, None, "in_transit"))
    if in_transit:
        note = history.numbers.draw(DELIVERY_NOTE_NUMBER, stream, delivery_note_number)
        shipped_on = _day_between(stream, calendar.history_end - timedelta(days=10), calendar.history_end)
        history.vendor_side.add_shipment(code, order.order.po_number, note, shipped_on, in_transit)


# The whole background world -----------------------------------------------------------------------


def build_foundations_world(master_seed: int) -> FoundationsWorld:
    """The background world of a seed: 40 vendors, their contracts and history, no tasks."""
    numbers = IdentifierRegistry()
    namespace = world_namespace(master_seed)
    banks = draw_banks(master_seed, numbers)
    features = deal_contract_features(master_seed, VENDOR_SLOTS)
    # A group tier table prices the whole main group, so its vendor also sells
    # a second group whose items the background orders can use.
    group_tiers = frozenset(index for index, feature in enumerate(features) if feature.tier_scope == "group")
    profiles = draw_vendor_profiles(master_seed, numbers, banks, CALENDAR, group_tiers)
    ledger = LedgerBuilder(namespace)
    ledger.set_company(CONSTANTS)
    vendor_side = VendorSideBuilder(namespace)
    add_vendor_master(ledger, vendor_side, profiles)
    plans = tuple(
        draw_contract_plan(
            profile,
            feature,
            CALENDAR,
            Stream(master_seed, f"contracts/{profile.vendor_code}"),
            ledger.vendor(profile.vendor_code).vendor_id,
        )
        for profile, feature in zip(profiles, features, strict=True)
    )
    plans = price_draft_decoys(master_seed, CONSTANTS, CALENDAR, plans)
    corpus = build_corpus(master_seed, CONSTANTS, CALENDAR, plans)
    add_ledger_conversions(ledger, corpus, profiles, master_seed)
    histories = []
    for profile, plan in zip(profiles, plans, strict=True):
        history = HistoryContext(
            ledger, vendor_side, corpus, numbers, CONSTANTS, CALENDAR, profile, plan, ledger.vendor(profile.vendor_code)
        )
        add_background_history(history, Stream(master_seed, f"history/{profile.vendor_code}"))
        histories.append(history)
    add_credit_memos(histories, (), master_seed)
    return FoundationsWorld(master_seed, CONSTANTS, CALENDAR, numbers, profiles, plans, corpus, ledger, vendor_side)
