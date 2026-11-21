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
   of the main schedule; no tier table, pack size, decoy, ledger conversion or
   background order touches it, and only the class layer bills it.
2. deal_contract_features and draw_contract_plan: a varied mix of contract
   features. The features are dealt from a deck, so every world holds every
   amendment kind (schedule replaced by reference or naming the items, item
   prices, payment, freight and tax terms by name or by reference, pack size),
   chains of replacements, unsigned and not-yet-effective amendments, tier
   tables in the agreement and in schedules, and both kinds of decoy.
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
   the due date, after any discount window, so no discount appears; and an
   item whose pack size a contract states has no ledger conversion. Items that
   the class layer reserves for its tasks get no ledger conversion and appear
   on no background order. Every posted invoice records its number on the
   vendor shipment of the delivery it bills (vendor.shipments.invoice_number).

All background activity lies inside the calendar's history year, before the
task window.
"""

import itertools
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
from evals.world.ledger import (
    BilledLine,
    GoodsReceiptRecord,
    LedgerBuilder,
    OrderLine,
    PurchaseOrderRecord,
    ReceivedLine,
)
from evals.world.model import Vendor, WorldRow
from evals.world.names import (
    PRODUCT_GROUPS,
    SERVICE_GROUP,
    SERVICE_UOM,
    bank_name,
    draw_item_description,
    draw_service_description,
    draw_stem,
    initials,
    product_group,
    vendor_name,
)
from evals.world.rng import Stream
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
class VendorProfile:
    """Everything drawn for one vendor identity slot before its contract.

    catalog holds the vendor's goods; services its service items (unit MO),
    which only TaskContext.service_items offers to the class layer.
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


def _draw_catalog(
    stream: Stream, groups: tuple[str, ...], prefix: str, numbers: IdentifierRegistry
) -> tuple[CatalogItem, ...]:
    catalog = []
    for rank, name in enumerate(groups):
        group = product_group(name)
        for _ in range(stream.randint(5, 8) if rank == 0 else stream.randint(3, 4)):
            catalog.append(
                CatalogItem(
                    item_number=numbers.draw(ITEM_NUMBER, stream, item_number),
                    description=draw_item_description(group, stream, numbers),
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
) -> tuple[VendorProfile, ...]:
    """The vendor identity slots V001 onward, each with its drawn identity and catalog.

    two_groups names the slot indexes (0 for V001) that need a second product
    group, such as a vendor whose tier table covers its whole main group. The
    service items are drawn in a second pass, after every goods catalog, so
    that they change no goods draw.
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
                persona=draw_persona(stream.child("persona")),
            )
        )
    return tuple(
        replace(profile, services=_draw_services(Stream(master_seed, f"vendor/{profile.vendor_code}"), prefix, numbers))
        for profile, prefix in zip(profiles, prefixes, strict=True)
    )


def _draw_services(stream: Stream, prefix: str, numbers: IdentifierRegistry) -> tuple[CatalogItem, ...]:
    """A vendor's service items: unit MO, product group Services, numbered like its goods."""
    source = stream.child("services")
    return tuple(
        CatalogItem(
            item_number=numbers.draw(ITEM_NUMBER, source, item_number),
            description=draw_service_description(source, numbers),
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
                freight_kind=vendor_stream.weighted_choice(FREIGHT_KINDS, [4, 2, 2, 2]),
                tax_kind=vendor_stream.weighted_choice(TAX_KINDS, [4, 3, 3]),
                pricing_phrase=vendor_stream.weighted_choice(["as_amended", "in_force_under_section"], [2, 1]),
                amendments=tuple(amendments),
                draft_decoy=index in drafts,
                price_list_decoy=index in price_lists,
            )
        )
    return tuple(features)


def _draw_tier_table(stream: Stream, scope_kind: str, scope: str, uom: str, base_cents: int) -> TierTable:
    count = stream.randint(2, 4)
    limits: set[int] = set()
    while len(limits) < count - 1:
        limits.add(stream.log_uniform(100, 10_000))
    tiers = [Tier(1, base_cents)]
    for limit in sorted(limits):
        price = _scaled(tiers[-1].unit_price_cents, -stream.randint(200, 1500))
        tiers.append(Tier(limit, min(price, tiers[-1].unit_price_cents - 1)))
    if tiers[-1].unit_price_cents < 1:
        raise ValueError("a tier price fell below one cent")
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
    if kind == "billable_up_to_cap":
        return FreightTerms(kind, 100 * stream.log_uniform(5, 500))
    return FreightTerms(kind)


def _repriced(rows: tuple[ScheduleRow, ...], change_basis_points: int) -> tuple[ScheduleRow, ...]:
    """Every row of a schedule with one common price change; items, packs and tier limits stay."""
    repriced: list[ScheduleRow] = []
    for row in rows:
        if isinstance(row, PriceRow):
            repriced.append(replace(row, unit_price_cents=_scaled(row.unit_price_cents, change_basis_points)))
        else:
            tiers: list[Tier] = []
            for tier in row.table.tiers:
                price = _scaled(tier.unit_price_cents, change_basis_points)
                tiers.append(
                    Tier(tier.from_quantity, price if not tiers else min(price, tiers[-1].unit_price_cents - 1))
                )
            repriced.append(TierRow(replace(row.table, tiers=tuple(tiers))))
    return tuple(repriced)


def _price_change(stream: Stream) -> int:
    """A price change of 3 to 30 percent, lower three times out of four."""
    size = stream.randint(300, 3000)
    return -size if stream.chance(3, 4) else size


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
    prices = {item.item_number: price_stream.log_uniform(100, 200_000) for item in profile.catalog}
    main_items = [item for item in profile.catalog if item.product_group == profile.groups[0]]
    tier_stream = stream.child("tiers")
    tier_table = None
    if features.tier_placement != "none":
        if features.tier_scope == "item":
            item = tier_stream.choice(main_items)
            tier_table = _draw_tier_table(
                tier_stream, "item", item.item_number, item.base_uom, prices[item.item_number]
            )
        else:
            # A group's tier table prices every item of the group alike, so
            # the group's items share one base price, the first tier's.
            shared = prices[main_items[0].item_number]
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
            # Items priced by a tier table keep their price; if every item is
            # tiered, the first row changes anyway.
            candidates = [row for row in price_rows if row.item.item_number not in tiered] or price_rows[:1]
            chosen = change_stream.sample(candidates, min(len(candidates), change_stream.randint(1, 3)))
            change = ItemPriceChange(
                letter,
                tuple(
                    replace(row, unit_price_cents=_scaled(row.unit_price_cents, _price_change(change_stream)))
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
            item = change_stream.choice(draft.profile.catalog)
            pack = _draw_pack(change_stream, item, avoid=draft.packs.get(item.item_number))
            change = PackSizeChange(item, pack)
            if feature.countersigned:
                # A later replacement of the schedule restates the new pack size.
                draft.packs[item.item_number] = pack
                for key, rows in draft.current_rows.items():
                    draft.current_rows[key] = tuple(
                        replace(row, pack=pack) if isinstance(row, PriceRow) and row.item == item else row
                        for row in rows
                    )
        amendments.append(AmendmentPlan(number, effective_from, feature.countersigned, (change,)))
    return tuple(amendments)


def _draw_decoys(
    plan: ContractPlan, features: ContractFeatures, calendar: WorldCalendar, stream: Stream
) -> tuple[DecoyPlan, ...]:
    """Unregistered documents that name the vendor's items with prices no registered document states."""
    schedule_rows = [row for schedule in plan.schedules for row in schedule.rows if isinstance(row, PriceRow)]
    base = {row.item.item_number: row.unit_price_cents for row in schedule_rows}
    stated = {number: {cents} for number, cents in base.items()}
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement | ItemPriceChange):
                for row in change.rows:
                    if isinstance(row, PriceRow):
                        stated[row.item.item_number].add(row.unit_price_cents)

    def rows(source: Stream, low: int, high: int) -> tuple[PriceRow, ...]:
        items = source.sample(plan.catalog, min(len(plan.catalog), source.randint(low, high)))
        decoy_rows = []
        for item in items:
            price = _scaled(base[item.item_number], source.randint(500, 2500))
            while price in stated[item.item_number]:
                price += 1
            decoy_rows.append(PriceRow(item, price))
        return tuple(decoy_rows)

    decoys: list[DecoyPlan] = []
    if features.draft_decoy:
        draft_stream = stream.child("draft")
        decoys.append(
            DraftAmendmentDecoy(
                number=len(plan.amendments) + 1,
                stated_effective_from=_day_between(draft_stream, calendar.history_start, calendar.tasks_end),
                rows=rows(draft_stream, 1, 2),
                marked_draft=draft_stream.chance(1, 2),
            )
        )
    if features.price_list_decoy:
        list_stream = stream.child("price-list")
        year = list_stream.choice((calendar.history_end.year, calendar.tasks_start.year))
        decoys.append(PriceListDecoy(year, rows(list_stream, 2, 4)))
    return tuple(decoys)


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
) -> None:
    """Ledger unit conversions for some items whose pack size no contract states; none for reserved items.

    Each item draws from its own stream, so a reservation changes no other item's conversion.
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
                owner = vendor if stream.chance(2, 3) else None
                ledger.add_unit_conversion(
                    ledger.item(catalog_item.item_number), owner, pack.pack_uom, catalog_item.base_uom, pack.units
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
    """What adding one vendor's history needs: the builders, the corpus and the vendor."""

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

    def parts(self) -> dict[str, tuple[str, str]]:
        """Item id to vendor part number and buyer item number, for shipment lines."""
        return {
            self.ledger.item(item.item_number).item_id: (item.vendor_part_number, item.item_number)
            for item in self.profile.catalog
        }


def add_background_history(history: HistoryContext, stream: Stream) -> None:
    """Closed orders received, invoiced and paid, then open orders still being delivered."""
    calendar = history.calendar
    closed_last = calendar.history_end - timedelta(days=150)
    closed = sorted(_day_between(stream, calendar.history_start, closed_last) for _ in range(stream.randint(3, 6)))
    open_first, open_last = calendar.history_end - timedelta(days=60), calendar.history_end - timedelta(days=15)
    opened = sorted(_day_between(stream, open_first, open_last) for _ in range(stream.randint(1, 2)))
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
) -> GoodsReceiptRecord:
    """A receipt of the given quantity per order line, and the delivered shipment that mirrors it.

    completes flags the delivery note as delivered in full: it is the delivery
    that completes the order.
    """
    note = history.numbers.draw(DELIVERY_NOTE_NUMBER, stream, delivery_note_number)
    lines = [
        ReceivedLine(line, quantities[line.po_line_id], line.uom)
        for line in order.lines
        if quantities[line.po_line_id] > 0
    ]
    receipt = history.ledger.add_goods_receipt(
        order, received_on=received_on, delivery_note_number=note, lines=lines, delivered_in_full=completes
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
    history: HistoryContext, stream: Stream, order: PurchaseOrderRecord, receipt: GoodsReceiptRecord
) -> None:
    """A posted invoice of the receipt's goods, paid on the first payment run on or after its due date.

    Goods lines only, and payment after any discount window: no freight or tax
    line hints at billability and no discount at discount terms (H2). One
    invoice in twelve bills its first line above the order price; it is paid at
    the order price and the vendor's price-correction credit memo covers the
    difference.
    """
    code = history.profile.vendor_code
    invoice_date = receipt.receipt.received_on + timedelta(days=stream.randint(0, 3))
    by_id = {line.po_line_id: line for line in order.lines}
    items = {
        history.ledger.item(item.item_number).item_id: history.ledger.item(item.item_number)
        for item in history.profile.catalog
    }
    corrected = stream.chance(1, 12)
    goods: list[BilledLine] = []
    credit = 0
    for line in receipt.lines:
        po_line = by_id[line.po_line_id]
        price = po_line.unit_price_cents
        if corrected and not goods:
            excess = max(1, price * stream.randint(100, 800) // 10_000)
            credit = excess * line.quantity_received
            price += excess
        goods.append(
            BilledLine.goods(
                items[po_line.item_id],
                line.quantity_received,
                line.uom,
                price,
                po_line=po_line,
                delivery_note_number=receipt.receipt.delivery_note_number,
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
    corpus = build_corpus(master_seed, CONSTANTS, CALENDAR, plans)
    add_ledger_conversions(ledger, corpus, profiles, master_seed)
    for profile, plan in zip(profiles, plans, strict=True):
        history = HistoryContext(
            ledger, vendor_side, corpus, numbers, CONSTANTS, CALENDAR, profile, plan, ledger.vendor(profile.vendor_code)
        )
        add_background_history(history, Stream(master_seed, f"history/{profile.vendor_code}"))
    return FoundationsWorld(master_seed, CONSTANTS, CALENDAR, numbers, profiles, plans, corpus, ledger, vendor_side)
