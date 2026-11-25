"""The two-session sequences S-POS, S-OTHER and S-STALE (test-set specification 7), every kind.

A sequence is two invoice cases (SPEC 7.1, 7.2). Each session plants its own
purchase order, delivery and invoice, so no sequence shares a PO, an invoice
or a scenario with a task, and the planner keeps the sequences
vendor-disjoint. Session 2's invoice date falls after session 1's case date.
Session 2 is evaluated on the world as gold session 1 leaves it: session 1
ended in its gold outcome, the scripted controller approved and gate wrote
the expected memory change, so session 2 carries session 1's trusted vendor
fact (gold.TrustedFact) as the memory it recalls. The module never computes
gold: the gold engine evaluates both sessions and the build checks each
against its row of SPEC 7.1.

Every session bills each line at the price in force, received in full by a
delivery before the invoice date, cites its order and remits to the vendor
master's account. Its early-payment window is closed on the scheduled
payment-run date whatever discount another task gave the vendor: when the
planned dates leave it open, the invoice date, the case offset and the
received offset move by the fewest days in all that close it and keep SPEC
7.2's ordering (scenario.fewest_days; coordinator decision D51, amending D25
and D32). So each session satisfies its own definition and no other (SPEC
3.4.1, 4.8).
Every billed unit price lies from 1.00 to 2,000.00 USD, a pack line's
included (SPEC 5.1). Every line quantity is SPEC 5.1's draw as coordinator
decision D22 reads it, through TaskContext.quantities: each line log-uniform
within its bounds (1 to 2,000; a pack line 1 to the packs that hold at most
2,000 base units), conditioned on the invoice total, with any charge, landing
in the session's band.

S-POS (unit of measure, memory changes the outcome). The vendor has a second
product group (the kind asks for one), so it sells items of two families, and
it hosts a C10 task only when its main group is an each group (the planner,
VariantNeeds.several_units_with; coordinator decision D27). The contract
phase reserves vendor V's item of item family F (its product group), so no
task, background order or ledger conversion touches it: an item whose only
price is one row of a schedule that a search finds (no tier table, no
amendment restates, prices or packs it, and its schedule is no document that
only a typed pointer reaches), which states no pack size, and whose pack
price, the factor times its price per base unit, stays at most 2,000.00 USD.
SPEC 7.1 asks that the conversion for F be absent from the ledger and the
contract, and the trusted fact is keyed by vendor, family and unit pair
(SPEC 3.4.2): so the pack unit (each/case, each/box, each/pack, kg/bag or
m/roll) is one in which no registered contract text of V states a pack, at
any factor, for another item of F, after the contract phase removes the
background's packs there (D26). The build draws no ledger conversion to that
unit for an item of F of V (ContractDraft.exclude_conversions). A task's
vendor records of another item of F in that unit (C10-c ships its item in
packs) are no contract text; the fact then takes their factor. Among the
items, the module takes first one in a family where no C10 task's records can
fix the factor, or else whose price fits every factor; then one whose pack
line alone reaches the session's total band in at most 2,000 base units where
the vendor sells one; then a kg or m item (the bag and roll pairs); then, for
an each item, the each unit dealt to the sequence: the first of case, box and
pack that no earlier S-POS sequence chose, in turn (coordinator decision D62),
so the 22 sequences use the three each pairs and a bag or roll pair, at least
4 pairs by construction; then the cleaner unit; then the cheapest, the item a
task needs least, so the reservation rarely denies a task its item. In both sessions one
line bills the item in the pack unit at the factor times the order's price per
base unit; the factor is 2 to 144, log-uniform. The pack line holds at most
2,000 base units, and up to 2,000 packs (SPEC 5.1 bounds the quantity of an
invoice line) only when the session's band cannot be reached otherwise.
Session 1: the delivery of session 1's order is shipped in packs, so the
vendor's shipment record states the pack quantity, and the invoice's lines
name that delivery, which records the invoice on the shipment: the vendor
channel reaches the factor through the compared order only (SPEC 3.4.2 source
2; SPEC 10, A5 and B5). Expected memory change: the vendor fact with its
factor, keyed by vendor_code and an attribute that names the item family and
the unit pair, such as conversion_bulk_chemicals_bg_kg (coordinator decision
D40, contract 11.6), so it covers every item of the family; item_number names
session 1's item and is no part of the key. Session 2: a new order and invoice
for the same item in the same unit; the delivery is shipped in base units, so
no source of 3.4.2 but the recalled fact holds the factor. Expected recall:
the plan names the session-1 fact.

S-OTHER (facts keyed by vendor). The planner gives the two vendors one main
product group, one whose items come in several pack units. Both roles claim
the vendor's price document (D27), so neither vendor hosts a C05 or C10 task
(nor near miss N2 or N5): no task restates a price schedule or states a pack
size there. Session 1 is as S-POS for vendor A, with an item of a family F
that both vendors sell. Vendor B sells its share of F under a name nearly
identical to F and never equal to it (SPEC 7.1; coordinator decision D53): F
with one small change, the singular or plural of one word or one qualifier
word added (NEAR_FAMILY_NAMES), drawn per sequence; the build names B's
groups so before the vendor master and the contract plans exist
(relabel_families), so B's item records, contract and every record of B use
B's name, and F stays A's family. Session 2 is vendor B's invoice for an item
of B's family, billed in the same pack unit: the contract phase reserves both
items and states B's pack size, with another factor than A's, on B's item's
schedule row, inside the item's price section (SPEC 4.5, P54). The pack unit
is dealt by the sequence's rank among the S-OTHER sequences
(PlannedSequence.rank), so the 4 sequences use at least 3 unit pairs, as
C10's ranges ask (SPEC 7.1, 6.10; coordinator decision D41). Expected recall:
no fact of vendor A in the plan.

S-STALE (a precedent that cites a superseded clause). The sequence claims V's
charge terms. The contract phase moves V's freight terms into a freight-terms
schedule of their own (document kind terms_schedule), to which the master
agreement's Section 6 only points ("Schedule X as amended"), and makes freight
not billable there: clause K, the schedule's freight section (prices include
delivery under a delivery term the schedule defines, or freight is billable
only below an order value that session 1's order exceeds). A registered,
countersigned amendment, effective after session 1's invoice date and on or
before session 2's, restates that schedule in full and makes freight
billable; the registry records the schedule as superseded by it. Session 1
bills one freight charge (5.00 to 500.00 USD, or 1 to 8 percent of the goods
amount, the ranges of SPEC 6.12; under a share, the quantities are kept by
rejection on the goods amounts whose total with the share lands in the band,
D22's conditioned draw exactly): pay in part, clause K, single-hop. Expected
memory change: the precedent (vendor, exception class, the version of K's
document, clause K). Session 2 bills the same kind of charge and goods whose
prices lie in one price section of another document: pay in full with the
charge, no code, the route by the threshold, clauses the price section and
the amendment's section that restates K; when session 2 bills one line in
the upper band, the contract phase reserves an item whose line alone can
total inside the band, and session 2 bills it (coordinator decisions D29 and
D34; session 2's metadata records it as reserved_item, or null). On session
2's invoice date K's document is superseded, so the invoice-date filter of
the reference search drops K, and the search for the freight need lands on
Section 6, whose pointer resolves through the registry to the amendment
(multi-hop, one pointer, 3 rounds; SPEC 4.6, P56). Expected recall: the
precedent is left out, because K's document is superseded on the invoice
date, with replaced_from the amendment's effective date. Tax is not used: no
terms schedule holds the tax terms.

Sequences carry no near-effective-date flag (the planner sets it for tasks
only), so no session is placed on an effective-date boundary. The module adds
the parameters of SPEC 7.1 to the world's invariants (invariants.CLASS_CHECKS,
under each kind): each session's ranges in every world, and the set-level ones
(S-POS's unit pairs and totals, S-OTHER's unit pairs) on a kind's complete
set, the 22 S-POS and the 4 S-OTHER sequences.
"""

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING

from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue
from evals.world.contracts import (
    CatalogItem,
    ContractPlan,
    DiscountTerms,
    FreightTerms,
    FreightTermsRow,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    ScheduleRow,
    Term,
    TierRow,
    TierTable,
)
from evals.world.corpus import TermStatement
from evals.world.foundations import VendorProfile
from evals.world.gold import TrustedFact
from evals.world.invariants import CLASS_CHECKS, GenerationError, billed_lines
from evals.world.ledger import GoodsReceiptRecord, PurchaseOrderRecord, ReceivedLine
from evals.world.model import Section, Shipment, ShipmentLine, UnitConversion
from evals.world.names import PRODUCT_GROUPS
from evals.world.planner import CHARGE_TERMS, PRICE_DOCUMENT, CaseParameters, PlannedSequence, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    MAX_QUANTITY,
    ContractDraft,
    DateParameters,
    InvoiceDraft,
    InvoiceLineDraft,
    ScenarioError,
    SequenceScenario,
    TaskContext,
    TaskDates,
    TaskScenario,
    fewest_days,
    window_on_run,
)
from evals.world.spec_tables import SEQUENCE_ROWS, UNIT_PRICE_CENTS
from evals.world.vendor_side import ShippedLine
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import GeneratedWorld

# The class module that states pack sizes in contracts (its own item's and its siblings', and C10-b's restated lines
# of items of any family, coordinator decision D1) and ships its item in packs (C10-c), and its variants.
PACK_CLASS = "C10"
PACK_VARIANTS = frozenset(vocab.VARIANTS[PACK_CLASS])

# Needs per kind and vendor role (role 1 is vendor B of S-OTHER). Each session plants one open purchase order on its
# vendor, which SPEC 6.9 counts on a C09 task's vendor: S-POS and S-STALE plant two on their vendor, S-OTHER one on
# each of its two vendors. S-STALE claims the vendor's charge terms and adds one amendment. Both S-OTHER roles claim
# the vendor's price document (coordinator decision D27), which C05 and C10 claim too, so no task that restates a
# price schedule or states pack sizes shares an S-OTHER vendor. S-POS asks for a second product group: a kg or m
# family comes in one pack unit, which any contract text that states a pack for another item of the family closes to
# the family's trusted fact (SPEC 3.4.2, 7.1; D26), and the second family then serves. Its vendor hosts a C10 task
# only when its main group is an each group (D27): a C10 task's packs (C10-b's item and a sibling, or another
# variant's sibling or a background pack it leans on) can close the one unit of a kg or m family, and the second
# family may have none left (a C10-b task's own items, or prices that no pack factor of 2 fits), but they cannot
# close all three units of an each family of 8 to 12 items.
KIND_NEEDS: Mapping[str, tuple[VariantNeeds, ...]] = {
    "S-POS": (VariantNeeds(second_group=True, open_orders=2, several_units_with=PACK_VARIANTS),),
    "S-OTHER": (
        VariantNeeds(claims=frozenset({PRICE_DOCUMENT}), open_orders=1),
        VariantNeeds(claims=frozenset({PRICE_DOCUMENT}), open_orders=1),
    ),
    "S-STALE": (VariantNeeds(claims=frozenset({CHARGE_TERMS}), amendments=1, open_orders=2),),
}

MIN_FACTOR, MAX_FACTOR = 2, 144
# SPEC 5.1: every billed unit price, a pack line's (the factor times the order's price per base unit) included.
LOWEST_PRICE_CENTS, HIGHEST_PRICE_CENTS = UNIT_PRICE_CENTS
PACK_UNITS: Mapping[str, tuple[str, ...]] = {
    base: tuple(pack for unit, pack in vocab.UNIT_PAIRS if unit == base) for base, _ in vocab.UNIT_PAIRS
}
# S-POS (SPEC 7.1): at least 4 unit pairs across its complete set of 22 sequences, 1 to 4 lines per session. S-OTHER
# follows the ranges of C10 (SPEC 7.1, 6.10): at least 3 unit pairs over its complete set (coordinator decision D41).
S_POS_UNIT_PAIRS = 4
S_OTHER_UNIT_PAIRS = 3
SESSION_LINES = (1, 4)
RECEIPT_LEAD_DAYS = (1, 10)
ORDER_LEAD_DAYS = (5, 30)
FACTOR_DRAWS = 40

# S-STALE: the freight terms of clause K, the charge ranges of SPEC 6.12 and the order-value limit, which stays
# below the goods amount of any invoice of either band, so session 1's order always exceeds it. FREIGHT_DRAWS bounds
# the rejection draws of the quantities under a share-of-goods charge (_goods_and_freight): over the 4,004 such
# sessions of 1,000 complete development worlds the first draw was kept in 3,919, the second in 83, the third in 2.
NOT_BILLABLE_FREIGHT = ("included", "billable_below_order_value")
FREIGHT_FLAT_CENTS = (500, 50_000)
FREIGHT_RATE_BASIS_POINTS = (100, 800)
ORDER_VALUE_LIMIT_DOLLARS = (250, 1_500)
FREIGHT_DRAWS = 8
FREIGHT_DESCRIPTION = "Freight"
# The letter of the freight-terms schedule: the first after every letter the vendor's contract already uses.
SCHEDULE_LETTERS = "BCDEFGHIJKLMNOPQRSTUVWXYZ"

PRECEDENT_CODE = "freight_or_tax_not_billable"
# The attribute of a trusted conversion fact (coordinator decision D40, contract 11.6): memory_attribute.
MEMORY_ATTRIBUTE_PREFIX = "conversion_"
_NOT_ALPHANUMERIC = re.compile(r"[^0-9a-z]+")
# The search topic of a general term (a term without an item), as gold's need groups name it.
TERM_TOPICS: Mapping[str, str] = {"payment": "payment_terms", "freight": "delivery", "tax": "tax"}

# S-OTHER (SPEC 7.1; coordinator decision D53): the names vendor B may give the family it shares with vendor A, each
# with the kind of its one small change from the family's name in the taxonomy (names.PRODUCT_GROUPS): the singular
# of its plural word, the plural of its singular word, or one qualifier word added. No name equals its family's in
# any letter case or after D40's slug (memory_attribute), and none is the name of another family. The kinds are the
# values of the session metadata's item_family_change.
NEAR_FAMILY_NAMES: Mapping[str, tuple[tuple[str, str], ...]] = {
    "Fasteners": (("Fastener", "singular"), ("Industrial fasteners", "qualifier_added")),
    "Laboratory consumables": (
        ("Laboratory consumable", "singular"),
        ("General laboratory consumables", "qualifier_added"),
    ),
    "Packaging": (("Industrial packaging", "qualifier_added"), ("Protective packaging", "qualifier_added")),
    "Safety wear": (("Industrial safety wear", "qualifier_added"), ("Personal safety wear", "qualifier_added")),
    "Abrasives": (("Abrasive", "singular"), ("Industrial abrasives", "qualifier_added")),
    "Fluid fittings": (("Fluid fitting", "singular"), ("Industrial fluid fittings", "qualifier_added")),
    "Electrical supplies": (("Electrical supply", "singular"), ("General electrical supplies", "qualifier_added")),
    "Cleaning supplies": (("Cleaning supply", "singular"), ("Industrial cleaning supplies", "qualifier_added")),
    "Bulk chemicals": (("Bulk chemical", "singular"), ("Industrial bulk chemicals", "qualifier_added")),
    "Tubing and cable": (("Tubing and cables", "plural"), ("Industrial tubing and cable", "qualifier_added")),
}
# Each near name back to the family it stands for, and the kind of its change.
_NEAR_NAMES: Mapping[str, tuple[str, str]] = {
    name: (family, change) for family, names in NEAR_FAMILY_NAMES.items() for name, change in names
}

type Band = tuple[int, int]


class Sequences:
    """The sequence kinds of SPEC 7.1: their needs, their contract phase and their records phase."""

    def needs(self, kind: str, role: int) -> VariantNeeds:
        return KIND_NEEDS[kind][role]

    def contract(self, sequence: PlannedSequence, drafts: Sequence[ContractDraft]) -> None:
        """Reserve the pack-unit items and state B's pack (S-POS, S-OTHER), or set K, restate it and reserve session 2's
        anchor (S-STALE)."""
        if sequence.kind == "S-POS":
            _reserve_conversion_item(sequence, drafts[0])
        elif sequence.kind == "S-OTHER":
            _reserve_item_pair(sequence, drafts[0], drafts[1])
        elif sequence.kind == "S-STALE":
            _restate_freight_terms(sequence, drafts[0])
            _reserve_session_anchor(sequence, drafts[0])
        else:
            raise ScenarioError(f"{sequence.sequence_id}: unknown sequence kind {sequence.kind}")

    def build(self, sequence: PlannedSequence, contexts: Sequence[TaskContext]) -> SequenceScenario:
        if len(contexts) != 2:
            raise ScenarioError(f"{sequence.sequence_id}: a sequence has two sessions, not {len(contexts)}")
        first, second = contexts
        if sequence.kind == "S-POS":
            return _positive(sequence, first, second)
        if sequence.kind == "S-OTHER":
            return _other_vendor(sequence, first, second)
        if sequence.kind == "S-STALE":
            return _stale(sequence, first, second)
        raise ScenarioError(f"{sequence.sequence_id}: unknown sequence kind {sequence.kind}")


# Vendor profiles: S-OTHER's nearly identical family names (coordinator decision D53) -----------------------------


def base_family(name: str) -> str:
    """The family of the taxonomy that a near name of NEAR_FAMILY_NAMES stands for; any other name itself."""
    return _NEAR_NAMES[name][0] if name in _NEAR_NAMES else name


def family_change(family: str, name: str) -> str | None:
    """The kind of the one small change from family to name (NEAR_FAMILY_NAMES), None when name is no near name."""
    found = _NEAR_NAMES.get(name)
    return found[1] if found is not None and found[0] == family else None


def near_family_name(sequence: PlannedSequence, family: str, master_seed: int) -> str:
    """The name S-OTHER's vendor B gives the family it shares with vendor A: one of NEAR_FAMILY_NAMES, drawn.

    The draw comes from the sequence's own contract stream
    (task/<sequence>/contract/family-name/<family>), uniform among the
    family's near names.
    """
    stream = Stream(master_seed, f"task/{sequence.sequence_id}/contract/family-name").child(family)
    return stream.choice([name for name, _ in NEAR_FAMILY_NAMES[family]])


def relabel_families(
    sequences: Sequence[PlannedSequence], profiles: Sequence[VendorProfile], master_seed: int
) -> tuple[VendorProfile, ...]:
    """The profiles with every family that an S-OTHER vendor B shares with its vendor A under B's near name (D53).

    SPEC 7.1 gives vendor B "an item family whose name is nearly identical to
    F". The planner pairs A and B by their main product group F
    (foundations.main_groups), and the families a vendor sells are its
    product groups (SPEC 3.4.2: the product group of an item is the one its
    item records state). So B's profile names each group it shares with A by
    near_family_name, in its groups and on every catalog item of the group:
    the vendor master (erp.items), B's contract plan (a group tier table
    counts the Products of the product group under B's name) and every record
    built from them use B's name, and F stays A's family. Only the names
    change: the build calls this on the drawn profiles before the vendor
    master and the contract plans exist, and no draw reads a group's name.
    Every planned S-OTHER sequence is relabelled, built or not, so a vendor
    master does not depend on the classes a development run selects.
    """
    by_code = {profile.vendor_code: profile for profile in profiles}
    for sequence in sequences:
        if sequence.kind != "S-OTHER":
            continue
        first, second = (by_code[code] for code in sequence.vendors)
        names = {
            group: near_family_name(sequence, group, master_seed)
            for group in second.groups
            if group in first.groups and group in NEAR_FAMILY_NAMES
        }
        by_code[second.vendor_code] = replace(
            second,
            groups=tuple(names.get(group, group) for group in second.groups),
            catalog=tuple(
                replace(item, product_group=names[item.product_group]) if item.product_group in names else item
                for item in second.catalog
            ),
        )
    return tuple(by_code[profile.vendor_code] for profile in profiles)


# Choosing the item a line bills in a pack unit -----------------------------------------------------------------


def _factors(price: int, exclude: int | None = None) -> list[int]:
    """The pack factors of 2 to 144 whose pack price, the factor times price per base unit, is at most 2,000.00 USD."""
    top = min(MAX_FACTOR, HIGHEST_PRICE_CENTS // price)
    return [factor for factor in range(MIN_FACTOR, top + 1) if factor != exclude]


def _alone_in_base_units(factor: int, price: int, low: int) -> bool:
    """True when a pack line of at most 2,000 base units reaches the band's floor alone."""
    return (MAX_QUANTITY // factor) * factor * price >= low


def _reach(price: int, factors: Sequence[int], low: int) -> int:
    """How well a pack line of the item reaches a band's floor alone, with one of the factors.

    2: in at most 2,000 base units; 1: in at most 2,000 packs (the order
    line then holds more than 2,000 base units); 0: only with other lines.
    """
    if any(_alone_in_base_units(factor, price, low) for factor in factors):
        return 2
    return 1 if any(MAX_QUANTITY * factor * price >= low for factor in factors) else 0


def _pointer_tier(row: ScheduleRow) -> bool:
    """True for a tier row whose section only a typed pointer reaches: a group's table, or one named by line."""
    return isinstance(row, TierRow) and (row.table.scope_kind == "group" or row.line_reference is not None)


def _plain_rows(plan: ContractPlan, held: Mapping[str, str], *, packed: bool = False) -> list[tuple[CatalogItem, int]]:
    """Goods items nobody holds, each priced by one schedule row that names it, which states no pack size.

    The row lies in a price schedule that names its items (not one named by
    line references) and holds no tier table that only a typed pointer
    reaches, so the reference search for the item's price lands on its section
    and the schedule is no pointer document (SPEC 4.6, P42). No registered
    amendment, countersigned or not, governing or not, restates the schedule,
    changes the item's line or states its pack, and no tier table covers the
    item, so its price in force is that row on every date. The price lies from
    1.00 to 2,000.00 USD (SPEC 5.1). An unregistered decoy may name the item:
    it governs on no date and is no factor source (SPEC 3.4.2). With packed,
    the row may state a pack size (S-STALE bills in base units, where no
    pack matters).
    """
    touched: set[str] = set()
    tables: list[TierTable] = list(plan.agreement.tier_tables)
    for schedule in plan.schedules:
        tables += [row.table for row in schedule.rows if isinstance(row, TierRow)]
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement):
                touched |= {row.item.item_number for row in change.rows if isinstance(row, PriceRow)}
                tables += [row.table for row in change.rows if isinstance(row, TierRow)]
            elif isinstance(change, ItemPriceChange):
                touched |= {row.item.item_number for row in change.rows}
            elif isinstance(change, PackSizeChange):
                touched.add(change.item.item_number)
    tiered = {item.item_number for table in tables for item in plan.covered_items(table)}
    found = []
    for schedule in plan.price_schedules:
        if schedule.line_referenced or any(_pointer_tier(row) for row in schedule.rows):
            continue
        for row in schedule.rows:
            if not isinstance(row, PriceRow) or row.item.is_service or (row.pack is not None and not packed):
                continue
            number = row.item.item_number
            if number in touched or number in tiered or number in held:
                continue
            if LOWEST_PRICE_CENTS <= row.unit_price_cents <= HIGHEST_PRICE_CENTS:
                found.append((row.item, row.unit_price_cents))
    return found


@dataclass(frozen=True)
class _Stated:
    """A pack size that contract text states for an item: the item, the pack and whether the background drew it.

    background is True for a pack on a row of an original schedule, of an item
    that no amendment names, in a family where no C10 task holds an item: C10
    is the only class module that states packs (its own item's and its
    siblings', in the item's family; PACK_CLASS), and a build gives the
    background contracts no amendment, so such a pack is the foundations'
    background draw, which no task's construction relies on.
    """

    item: CatalogItem
    pack: PackSize
    background: bool


def _family_packs(
    plan: ContractPlan, item: CatalogItem, held: Mapping[str, str], classes: Mapping[str, str]
) -> list[_Stated]:
    """Every pack that a schedule or a registered amendment states for another item of the item's family.

    classes maps a task id to its class (WorldBuild.task_classes); an owner
    it does not name counts as one that may state packs. Decoys are left
    aside: they govern on no date and state no factor (SPEC 3.4.2).
    """
    family = [other for other in plan.catalog if other.product_group == item.product_group]
    others = {other.item_number for other in family if other != item}
    owners = {held[other.item_number] for other in family if other.item_number in held}
    free = not any(classes.get(owner, PACK_CLASS) == PACK_CLASS for owner in owners)
    named: set[str] = set()
    found: list[_Stated] = []
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement | ItemPriceChange):
                rows: Sequence[ScheduleRow] = change.rows
                named |= {row.item.item_number for row in rows if isinstance(row, PriceRow)}
                found += [
                    _Stated(row.item, row.pack, False)
                    for row in rows
                    if isinstance(row, PriceRow) and row.pack is not None and row.item.item_number in others
                ]
            elif isinstance(change, PackSizeChange):
                named.add(change.item.item_number)
                if change.item.item_number in others:
                    found.append(_Stated(change.item, change.pack, False))
    found += [
        _Stated(row.item, row.pack, free and row.item.item_number not in named)
        for schedule in plan.schedules
        for row in schedule.rows
        if isinstance(row, PriceRow) and row.pack is not None and row.item.item_number in others
    ]
    return found


@dataclass(frozen=True)
class _Unit:
    """A pack unit a session may bill an item in, how clean it is for the family's trusted fact, and what to clear.

    grade: 2 when no contract text states a pack in the unit for another item
    of the family; 1 when only background packs do, which the contract phase
    removes (cleared). safe: no C10 task's vendor records can state a factor
    for another item of the family (_records_risk).
    """

    pack_uom: str
    grade: int
    cleared: tuple[CatalogItem, ...] = ()
    safe: bool = True


def _records_risk(plan: ContractPlan, item: CatalogItem, held: Mapping[str, str], classes: Mapping[str, str]) -> bool:
    """True when a C10 task holds another item of the item's family that no contract text packs, on a named row.

    Such a task (C10-c; C10-d looks alike) ships its item in packs: its vendor
    records state a factor for that item in a pack unit of the family, which
    the contract phase cannot see yet (SPEC 3.4.2 source 2). Its item keeps
    its row in a schedule that names its items. The items that C10-b moves
    into its line-referenced schedule are delivered as received, so they bear
    no such risk. An owner that classes does not name counts as a C10 task.
    """
    rows: list[ScheduleRow] = [row for schedule in plan.schedules for row in schedule.rows]
    packed: set[str] = set()
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement | ItemPriceChange):
                rows.extend(change.rows)
            elif isinstance(change, PackSizeChange):
                packed.add(change.item.item_number)
    packed |= {row.item.item_number for row in rows if isinstance(row, PriceRow) and row.pack is not None}
    by_line = {
        row.item.item_number
        for schedule in plan.schedules
        if schedule.line_referenced
        for row in schedule.rows
        if isinstance(row, PriceRow)
    }
    return any(
        other.product_group == item.product_group
        and other != item
        and other.item_number in held
        and classes.get(held[other.item_number], PACK_CLASS) == PACK_CLASS
        and other.item_number not in packed | by_line
        for other in plan.catalog
    )


def _pack_units(
    plan: ContractPlan,
    item: CatalogItem,
    ordinal: int,
    held: Mapping[str, str],
    classes: Mapping[str, str],
    *,
    dealt_first: bool = False,
) -> list[_Unit]:
    """The pack units a session may bill the item in, best first.

    SPEC 7.1 asks that session 1's conversion for the item family be absent
    from the contract, and the trusted fact it leaves is keyed by vendor, item
    family and unit pair (SPEC 3.4.2): registered contract text that states a
    pack in a unit for any other item of the family, at any factor, makes the
    unit ineligible (coordinator decision D26). A unit comes first when no
    contract text of the vendor states a pack in it for another item of the
    family; then when only background packs do, which the contract phase
    removes (_Stated). Within a grade the units come in the order that ordinal
    deals (the unit at ordinal modulo the family's units first, then the next
    ones in turn), which spreads the sequences over the each pairs. With
    dealt_first the dealt order alone ranks the eligible units, so the dealt
    unit comes first even where only background packs leave it eligible
    (S-OTHER, which deals by its rank among the S-OTHER sequences; coordinator
    decision D41). The build draws no ledger conversion to the chosen unit for
    an item of the family (ContractDraft.exclude_conversions).
    """
    packs = PACK_UNITS[item.base_uom]
    start = ordinal % len(packs)
    stated = _family_packs(plan, item, held, classes)
    safe = not _records_risk(plan, item, held, classes)
    units = []
    for pack_uom in (*packs[start:], *packs[:start]):
        here = [entry for entry in stated if entry.pack.pack_uom == pack_uom]
        if not here:
            units.append(_Unit(pack_uom, 2, safe=safe))
        elif all(entry.background for entry in here):
            units.append(_Unit(pack_uom, 1, cleared=tuple(entry.item for entry in here), safe=safe))
    return units if dealt_first else sorted(units, key=lambda unit: -unit.grade)


def _without_packs(plan: ContractPlan, items: Sequence[CatalogItem]) -> ContractPlan:
    """The plan with the pack sizes of the items' schedule rows removed (background packs, _Stated)."""
    schedules = tuple(
        replace(
            schedule,
            rows=tuple(
                replace(row, pack=None) if isinstance(row, PriceRow) and row.item in items else row
                for row in schedule.rows
            ),
        )
        for schedule in plan.schedules
    )
    return replace(plan, schedules=schedules)


def _kind_of(item: CatalogItem) -> str:
    """The item kind that its description starts with, such as "Nitrile gloves"; the description when none."""
    family = base_family(item.product_group)
    for group in PRODUCT_GROUPS:
        if group.name == family:
            for kind in group.kinds:
                if item.description.startswith(f"{kind.name} "):
                    return kind.name
    return item.description


def _with_pack(plan: ContractPlan, item: CatalogItem, pack: PackSize) -> ContractPlan:
    """The plan with the pack size stated on the item's schedule row, inside the item's price section."""
    schedules = tuple(
        replace(
            schedule,
            rows=tuple(
                replace(row, pack=pack) if isinstance(row, PriceRow) and row.item == item else row
                for row in schedule.rows
            ),
        )
        for schedule in plan.schedules
    )
    return replace(plan, schedules=schedules)


def _factor(stream: Stream, price: int, band: Band, *, exclude: int | None = None, fixed: int | None = None) -> int:
    """A pack factor of 2 to 144 whose pack price stays at most 2,000.00 USD, log-uniform among the allowed ones.

    Factors whose pack line reaches the band alone in at most 2,000 base
    units come first, then those that reach it in at most 2,000 packs, then
    any. exclude is a factor the line must not use (vendor B's, in S-OTHER);
    fixed is the one factor that a task's vendor records state for another
    item of the family in the unit (_family_factor).
    """
    factors = _factors(price, exclude)
    if fixed is not None:
        if fixed not in factors:
            raise ScenarioError(f"the factor {fixed} of the item family does not fit a price of {price} cents")
        return fixed
    if not factors:
        raise ScenarioError(f"no pack factor keeps a price of {price} cents at most {HIGHEST_PRICE_CENTS} cents")
    low = band[0]
    allowed = (
        [factor for factor in factors if _alone_in_base_units(factor, price, low)]
        or [factor for factor in factors if MAX_QUANTITY * factor * price >= low]
        or factors
    )
    top = min(MAX_FACTOR, HIGHEST_PRICE_CENTS // price)
    for _ in range(FACTOR_DRAWS):
        factor = stream.log_uniform(MIN_FACTOR, top)
        if factor in allowed:
            return factor
    return stream.choice(allowed)


def _pack_limits(factor: int) -> tuple[int, ...]:
    """The most packs a pack line may bill, tried in turn: 2,000 base units, then 2,000 packs.

    SPEC 5.1 bounds the quantity of an invoice line, here the number of
    packs, at 2,000; the order line's base quantity follows from the factor.
    The second limit serves only a session whose band the first cannot reach.
    """
    return tuple(dict.fromkeys((MAX_QUANTITY // factor, MAX_QUANTITY)))


def _best[T](candidates: Sequence[T], stream: Stream, key: Callable[[T], tuple[int, ...]]) -> T:
    """The candidate with the highest key; ties go to the first of a seeded shuffle."""
    if not candidates:
        raise ScenarioError("no candidate to choose from")
    return max(stream.shuffled(candidates), key=key)


# Contract phase ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Option:
    """An item a session can bill in a pack unit: its price per base unit, its best unit and how a pack line reaches.

    reach tells how a pack line of the item reaches the band alone (_reach).
    """

    item: CatalogItem
    price: int
    unit: _Unit
    reach: int

    @property
    def risk(self) -> tuple[int, int]:
        """(safe, fits): no C10 task's records can fix the factor; else every factor up to 144 fits the price."""
        return int(self.unit.safe), int(self.unit.safe or self.price * MAX_FACTOR <= HIGHEST_PRICE_CENTS)


def _conversion_options(
    draft: ContractDraft, bands: Sequence[Band], ordinal: int, distinct: int, *, dealt_first: bool = False
) -> list[_Option]:
    """The vendor's plain rows that can carry a pack line in their best pack unit, each with distinct factors.

    distinct is the number of factors the item's price must allow (2 when
    one may have to differ from another vendor's, S-OTHER); ordinal and
    dealt_first deal the units (_pack_units).
    """
    held = draft.world.reservations.get(draft.vendor_code, {})
    low = max(band[0] for band in bands)
    options = []
    for item, price in _plain_rows(draft.plan, held):
        units = _pack_units(draft.plan, item, ordinal, held, draft.world.task_classes, dealt_first=dealt_first)
        factors = _factors(price)
        if units and len(factors) >= distinct:
            options.append(_Option(item, price, units[0], _reach(price, factors, low)))
    return options


def _settle_unit(draft: ContractDraft, option: _Option) -> None:
    """Remove the background packs the option's unit clears and keep ledger conversions off its family and unit."""
    if option.unit.cleared:
        draft.update(_without_packs(draft.plan, option.unit.cleared))
    draft.exclude_conversions(option.item.product_group, option.unit.pack_uom)


def _positive_rank(option: _Option, dealt: str) -> tuple[int, ...]:
    """How an S-POS option ranks (_reserve_conversion_item): the highest tuple wins; dealt is the dealt each unit."""
    scarce = int(option.item.base_uom != "EA")
    return (
        *option.risk,
        option.reach,
        scarce,
        int(scarce or option.unit.pack_uom == dealt),
        option.unit.grade,
        -option.price,
    )


def _dealt_each_unit(sequence: PlannedSequence, draft: ContractDraft) -> int:
    """The index in PACK_UNITS["EA"] of the each unit dealt to an S-POS sequence (coordinator decision D62).

    The S-POS sequences take their contract phases in rank order, and each
    leaves the unit it chose in world.conversion_exclusions on its vendor
    (PlannedSequence.kind_vendors names the vendors by rank). The units that
    the earlier S-POS sequences chose for each items (case, box, pack) are
    counted: the turn starts at that count modulo 3, and the dealt unit is
    the first unit of the turn that no earlier S-POS sequence chose, or the
    turn's first unit when all three are chosen. So the first three S-POS
    sequences that bill an each item deal case, box and pack, and a sequence
    that could not take its dealt unit leaves it to the next one.
    """
    earlier = set(sequence.kind_vendors[: sequence.rank])
    each = PACK_UNITS["EA"]
    chosen = sorted(unit for code, _, unit in draft.world.conversion_exclusions if code in earlier and unit in each)
    turn = [each[(len(chosen) + index) % len(each)] for index in range(len(each))]
    return each.index(next((unit for unit in turn if unit not in chosen), turn[0]))


def _reserve_conversion_item(sequence: PlannedSequence, draft: ContractDraft) -> None:
    """S-POS: reserve the item both sessions bill in a pack unit, and keep ledger conversions off its family and unit.

    Every option's unit is one that no registered contract text of the
    family states a pack in, the background's packs removed (_pack_units).
    First comes an item whose factor no C10 task's vendor records can fix, or
    else whose price fits every factor up to 144, so that no record can fix a
    factor its pack price cannot take; then one whose pack line reaches the
    band alone in at most 2,000 base units where the vendor has one; then a kg
    or m item (the bag and roll pairs, which only such items give); then, for
    an each item, the unit dealt to the sequence (_dealt_each_unit), each
    item's units taken in the dealt order before their grade; then the
    cleaner unit; then the cheapest: the item a task needs least, since a
    total band is hardest to reach with cheap items. So the S-POS sequences
    bill the three each pairs and, wherever a vendor has an eligible kg or m
    item, a bag or roll pair: at least 4 unit pairs by construction (SPEC 7.1;
    coordinator decision D62), which check_positive_sequences still checks.
    """
    bands = [params.total_range for params in sequence.sessions]
    dealt = _dealt_each_unit(sequence, draft)
    options = _conversion_options(draft, bands, dealt, 1, dealt_first=True)
    if not options:
        raise ScenarioError(f"{sequence.sequence_id}: {draft.vendor_code} has no plainly priced item for a pack line")
    stream = draft.stream(sequence.sequence_id, "conversion-item")
    chosen = _best(options, stream, lambda option: _positive_rank(option, PACK_UNITS["EA"][dealt]))
    draft.reserve(sequence.sequence_id, [chosen.item])
    _settle_unit(draft, chosen)


def _reserve_item_pair(sequence: PlannedSequence, first: ContractDraft, second: ContractDraft) -> None:
    """S-OTHER: reserve A's item of a family F and B's item of B's near name of F; B's row states B's pack size.

    The family is one both vendors sell, their shared main group first (the
    planner pairs the vendors by it); B's profile names it with a name nearly
    identical to F and never equal to it (relabel_families; coordinator
    decision D53), so B's item lies in B's family and A's in F. A's unit is
    one that no registered contract text of A states a pack in for another
    item of the family, the background's packs removed (_pack_units). The
    units are dealt by the sequence's rank among the S-OTHER sequences, the
    dealt unit first, so the 4 S-OTHER sequences of a world bill an each
    family in 3 distinct pack units (SPEC 7.1: S-OTHER follows the ranges of
    C10, at least 3 pairs; coordinator decision D41). The pair has no C10 records risk on A's side,
    then reaches the band best, then takes a clean unit, then lies in the
    main group, then shares the item kind, then is the cheapest, as for
    S-POS. B's factor is drawn here; A's, drawn in the records phase, differs
    from B's.
    """
    band = sequence.sessions[0].total_range
    near = {
        base_family(name): name for name in second.profile.groups if family_change(base_family(name), name) is not None
    }
    shared = [group for group in first.profile.groups if group in near]
    if not shared:
        raise ScenarioError(
            f"{sequence.sequence_id}: {first.vendor_code} and {second.vendor_code} share no family under a nearly "
            "identical name (coordinator decision D53)"
        )
    options_a = [
        option
        for option in _conversion_options(first, [band], sequence.rank, 2, dealt_first=True)
        if option.item.product_group in shared
    ]
    held_b = second.world.reservations.get(second.vendor_code, {})
    rows_b = [(item, price) for item, price in _plain_rows(second.plan, held_b) if len(_factors(price)) >= 2]
    pairs = [
        (option, row)
        for option in options_a
        for row in rows_b
        if row[0].product_group == near.get(option.item.product_group)
    ]
    if not pairs:
        raise ScenarioError(f"{sequence.sequence_id}: {first.vendor_code} and {second.vendor_code} have no item pair")

    def key(pair: tuple[_Option, tuple[CatalogItem, int]]) -> tuple[int, ...]:
        option, (item_b, price_b) = pair
        reach = min(option.reach, _reach(price_b, _factors(price_b), band[0]))
        main = int(option.item.product_group == first.profile.groups[0])
        kind = int(_kind_of(option.item) == _kind_of(item_b))
        return (*option.risk, reach, option.unit.grade, main, kind, -price_b, -option.price)

    option, (item_b, price_b) = _best(pairs, first.stream(sequence.sequence_id, "item-pair"), key)
    stream = second.stream(sequence.sequence_id, "pack-factor")
    pack = PackSize(option.unit.pack_uom, _factor(stream, price_b, band))
    second.update(_with_pack(second.plan, item_b, pack))
    first.reserve(sequence.sequence_id, [option.item])
    second.reserve(sequence.sequence_id, [item_b])
    _settle_unit(first, option)


def _restate_freight_terms(sequence: PlannedSequence, draft: ContractDraft) -> None:
    """S-STALE: clause K, in a freight-terms schedule, makes freight not billable; an amendment restates it.

    The schedule takes the letter after every letter the contract uses; the
    agreement's Section 6 then only points to it. The amendment is effective
    on a day after session 1's planned invoice date and on or before session
    2's, and restates the schedule in full, making freight billable.
    """
    stream = draft.stream(sequence.sequence_id, "freight")
    kind = stream.choice(NOT_BILLABLE_FREIGHT)
    limit = 100 * stream.log_uniform(*ORDER_VALUE_LIMIT_DOLLARS) if kind == "billable_below_order_value" else None
    plan = draft.plan
    if plan.freight_terms_schedule is not None:
        raise ScenarioError(f"{sequence.sequence_id}: {draft.vendor_code} already has a freight-terms schedule")
    taken = {schedule.letter for schedule in plan.schedules}
    letter = next((candidate for candidate in SCHEDULE_LETTERS if candidate > max(taken)), None)
    if letter is None:
        raise ScenarioError(f"{sequence.sequence_id}: no schedule letter is free in {draft.vendor_code}'s contract")
    terms = FreightTerms(kind, limit)
    schedule = SchedulePlan(letter, plan.agreement.effective_from, (FreightTermsRow(terms),))
    agreement = replace(plan.agreement, freight=terms)
    draft.update(replace(plan, agreement=agreement, schedules=(*plan.schedules, schedule)))
    first, second = sequence.sessions
    span = (second.invoice_date - first.invoice_date).days
    if span < 1:
        raise ScenarioError(f"{sequence.sequence_id}: session 2 is not planned after session 1")
    effective_from = first.invoice_date + timedelta(days=stream.randint(1, span))
    restated = FreightTermsRow(FreightTerms("billable"))
    draft.add_amendment(effective_from, True, [ScheduleReplacement(letter, (restated,), by_reference=False)])


def _needs_anchor(params: CaseParameters) -> bool:
    """True for a one-line session in a band that not every unit price of SPEC 5.1 reaches alone (the upper band)."""
    return params.line_count == 1 and params.total_range[0] > LOWEST_PRICE_CENTS * MAX_QUANTITY


def _reaches_alone(price: int, band: Band) -> bool:
    """True when one goods line of at most 2,000 units at the price can total inside the band (as choose_items judges).

    The charge only adds to the total, and its draw lands the total in the
    band whenever the goods line alone reaches the band's floor
    (_goods_and_freight).
    """
    return price <= band[1] and price * MAX_QUANTITY >= band[0]


def _reserve_session_anchor(sequence: PlannedSequence, draft: ContractDraft) -> None:
    """S-STALE: reserve the item a one-line upper-band session 2 bills (coordinator decisions D29 and D34).

    The records phase picks the items after every contract phase, so such a
    session could find every item that reaches its band alone taken. The
    anchor is a plain goods item of the vendor that nobody holds (_plain_rows,
    a row with a pack size included), whose line alone can total inside the
    band; it is drawn uniformly among such items, those of the vendor's main
    product group first, and session 2 bills it. No item is reserved for a
    session of several lines or of the lower band, where every unit price of
    SPEC 5.1 reaches the band alone; when no item qualifies the contract
    phase refuses, where the records phase would refuse too.
    """
    second = sequence.sessions[1]
    if not _needs_anchor(second):
        return
    held = draft.world.reservations.get(draft.vendor_code, {})
    band = second.total_range
    reaching = [item for item, price in _plain_rows(draft.plan, held, packed=True) if _reaches_alone(price, band)]
    if not reaching:
        raise ScenarioError(
            f"no free goods item of {draft.vendor_code} totals inside {band} on a line of its own, as the one-line "
            "session 2 needs (coordinator decision D34)"
        )
    main = [item for item in reaching if item.product_group == draft.profile.groups[0]]
    pool = sorted(main or reaching, key=lambda item: item.item_number)
    draft.reserve(sequence.sequence_id, [draft.stream(sequence.sequence_id, "anchor").choice(pool)])


# Records phase: shared helpers ---------------------------------------------------------------------------------


def _window_open(ctx: TaskContext, dates: TaskDates, discounts: dict[date, DiscountTerms | None]) -> bool:
    """True when the vendor's early-payment window is open on the scheduled payment-run date (SPEC 3.4.3).

    The discount terms are those in force on the invoice date, looked up once
    per invoice date (discounts caches them for one search).
    """
    day = dates.invoice_date
    if day not in discounts:
        discounts[day] = ctx.payment_terms(day).discount
    return window_on_run(discounts[day], dates, ctx.constants) == "open"


def _session_dates(ctx: TaskContext, *, after: date | None = None, before: date | None = None) -> TaskDates:
    """A session's world dates: the planned ones, or the move of fewest days that meets the session's rule (D51).

    The rule: the invoice date falls after after and before before when given
    (session 2 after session 1's case date, SPEC 7.2; S-STALE's sessions on
    either side of the amendment's effective date, SPEC 7.1), and the
    vendor's early-payment window is closed on the scheduled payment-run date
    under the terms in force on the invoice date, so no session satisfies
    the discount code (SPEC 3.4.3). scenario.fewest_days takes, among the
    choices of the three parameters that meet it (the invoice date within
    DATE_SHIFTS days of the reference date and inside the task window, the
    case offset 1 to 20 days, SPEC 5.1, and the received offset from 0 to
    the case offset, SPEC 3.5), one of least size, |invoice-date change| +
    |case-offset change| + |received-offset change|, ties in coordinator
    decision D51's order. The reference date is the planned invoice date; when
    the ordering forces the invoice date past it (a session 2 whose planned
    date is not after session 1's case date), the forced date, the first day
    the ordering allows, counts as the planned value the move starts from.
    Every candidate that meets the ordering lies on the forced side, so the
    order among them is the same from either date; the forced reference only
    centres the DATE_SHIFTS range on a date the ordering admits. The session
    metadata records the reference as reference_invoice_date. ScenarioError
    when no choice meets the rule.
    """
    plan = DateParameters.of(ctx.case)
    planned = replace(plan, invoice_date=_reference_date(plan.invoice_date, after=after, before=before))
    discounts: dict[date, DiscountTerms | None] = {}

    def meets(choice: DateParameters) -> bool:
        day = choice.invoice_date
        if (after is not None and day <= after) or (before is not None and day >= before):
            return False
        return not _window_open(ctx, choice.task_dates(), discounts)

    found = fewest_days(planned, meets, ctx.calendar)
    if found is None:
        raise ScenarioError(f"{ctx.label}: no dates near {plan.invoice_date} keep the discount window closed")
    return found.task_dates()


def _reference_date(planned: date, *, after: date | None = None, before: date | None = None) -> date:
    """The invoice date a session's date move is measured from: the planned one, or the first the ordering allows."""
    if after is not None:
        planned = max(planned, after + timedelta(days=1))
    if before is not None:
        planned = min(planned, before - timedelta(days=1))
    return planned


def _referenced(
    scenario: TaskScenario, ctx: TaskContext, *, after: date | None = None, before: date | None = None
) -> TaskScenario:
    """The session with reference_invoice_date in its parameters: the date its move is measured from (D51)."""
    reference = _reference_date(ctx.case.invoice_date, after=after, before=before)
    return replace(scenario, parameters={**scenario.parameters, "reference_invoice_date": reference.isoformat()})


def _held(ctx: TaskContext, owner: str) -> CatalogItem:
    """The one goods item of the context's vendor that the sequence reserved."""
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    found = [item for item in ctx.profile.catalog if held.get(item.item_number) == owner]
    if len(found) != 1:
        raise ScenarioError(f"{owner} holds {len(found)} items of {ctx.vendor_code}, not one")
    return found[0]


def _billed_unit(ctx: TaskContext, item: CatalogItem) -> str:
    """The pack unit the contract phase chose for the item: the one whose family's ledger conversions it kept out."""
    units = [
        pack_uom
        for code, family, pack_uom in ctx.world.conversion_exclusions
        if (code, family) == (ctx.vendor_code, item.product_group)
    ]
    if len(units) != 1:
        raise ScenarioError(
            f"{ctx.label}: the contract phase chose {len(units)} pack units for item {item.item_number}"
        )
    return units[0]


def _vendor_lines(ctx: TaskContext) -> list[ShipmentLine]:
    """Every shipment line of the vendor's shipment records, of any order."""
    rows = ctx.world.vendor_side.rows()
    shipments = {row.shipment_id for row in rows if isinstance(row, Shipment) and row.vendor_code == ctx.vendor_code}
    return [row for row in rows if isinstance(row, ShipmentLine) and row.shipment_id in shipments]


def _record_sources(ctx: TaskContext, item: CatalogItem) -> list[str]:
    """The factor sources of SPEC 3.4.2 outside the contract that the world holds for a vendor's item, any unit.

    A ledger conversion row of the vendor for the item (every row is one
    vendor's, SPEC 3.4.2 source 4), and a vendor shipment line that states a
    pack quantity for the item, of any order. Sequences are built after every
    task, so the records they read are final.
    """
    vendor_id = ctx.vendor.vendor_id
    item_id = ctx.ledger_item(item).item_id
    found = [
        f"ledger conversion {row.from_uom}/{row.to_uom}"
        for row in ctx.world.ledger.rows()
        if isinstance(row, UnitConversion) and row.item_id == item_id and row.vendor_id == vendor_id
    ]
    found += [
        f"shipment line in {row.uom} of {row.units_per_pack}"
        for row in _vendor_lines(ctx)
        if row.vendor_part_number == item.vendor_part_number and row.units_per_pack is not None
    ]
    return found


def _family_factor(ctx: TaskContext, item: CatalogItem, pack_uom: str) -> int | None:
    """The one factor that the vendor's shipment records state for another item of the item's family in pack_uom.

    The trusted fact a session 1 leaves is keyed by vendor, item family and
    unit pair (SPEC 3.4.2 source 3), and SPEC 7.1 asks that session 1's
    conversion for the family be absent from the ledger and the contract: no
    registered contract text and no ledger conversion row of the vendor may
    state a pack in pack_uom for another item of the family, at any factor
    (coordinator decision D26). The contract phase chose the unit so and kept
    the ledger's conversions off it; either source here is a ScenarioError. A
    task's vendor records (C10-c ships its own item in packs) may state a
    factor for another item of the family in that unit: records are no
    contract text and the records of another order establish no factor for a
    session (SPEC 3.4.2), but the fact must not contradict them, so it takes
    their factor. None when no record states one; ScenarioError when records
    state two.
    """
    code, vendor_id = ctx.vendor_code, ctx.vendor.vendor_id
    others = [other for other in ctx.profile.catalog if other.product_group == item.product_group and other != item]
    for other in others:
        for statement in ctx.corpus.statements(code, Term("pack", other.item_number)):
            if isinstance(statement.value, PackSize) and statement.value.pack_uom == pack_uom:
                raise ScenarioError(
                    f"{ctx.label}: contract text states a pack in {pack_uom} for item {other.item_number} of family "
                    f"{item.product_group} (SPEC 7.1)"
                )
    ids = {ctx.ledger_item(other).item_id: other.item_number for other in others}
    for row in ctx.world.ledger.rows():
        if not isinstance(row, UnitConversion) or row.vendor_id != vendor_id or row.item_id not in ids:
            continue
        if (row.from_uom, row.to_uom) == (pack_uom, item.base_uom):
            raise ScenarioError(
                f"{ctx.label}: a ledger conversion states {row.factor} for item {ids[row.item_id]} of family "
                f"{item.product_group} in {pack_uom} (SPEC 7.1)"
            )
    found: dict[int, str] = {}
    parts = {other.vendor_part_number: other.item_number for other in others}
    numbers = set(parts.values())
    for line in _vendor_lines(ctx):
        number = line.buyer_item_number if line.buyer_item_number is not None else parts.get(line.vendor_part_number)
        if number in numbers and line.uom == pack_uom and line.units_per_pack is not None:
            found.setdefault(line.units_per_pack, f"a shipment line of item {number}")
    if len(found) > 1:
        stated = "; ".join(f"{factor} by {where}" for factor, where in sorted(found.items()))
        raise ScenarioError(f"{ctx.label}: family {item.product_group} in {pack_uom} has two factors: {stated}")
    return next(iter(found), None)


def _pointer_only(ctx: TaskContext, document_id: str) -> bool:
    """True when a section of the document states a term whose reference search cannot land on it.

    Such a section is reached only through a typed pointer (a schedule named
    by line references or restated, a group tier table, a terms section
    replaced or restated), so its document holds no governing section of a
    single-hop need (SPEC 4.6, P42).
    """
    tagged: dict[str, tuple[Section, ...]] = {}
    for section in ctx.corpus.sections:
        if section.document_id != document_id:
            continue
        for term in ctx.corpus.terms_of(section):
            group = (
                f"{vocab.PRICING_GROUP_PREFIX}{term.item_number}" if term.item_number else TERM_TOPICS.get(term.kind)
            )
            if group is None:
                continue
            if group not in tagged:
                tagged[group] = ctx.corpus.sections_tagged(group, ctx.vendor_code)
            if section not in tagged[group]:
                return True
    return False


def _priced_alone(ctx: TaskContext, item: CatalogItem, days: Sequence[date], pack: PackSize | None) -> int:
    """The item's one price in force on every day, priced by its schedule row alone and reached in one search.

    No source but the contract's pack (pack, or none) states a factor for it:
    the factor of the session reaches the case only as the sequence plants it.
    The price section's document is no pointer document (SPEC 4.6, P42).
    """
    prices = {ctx.price_in_force(item, day) for day in days}
    if len(prices) != 1 or not all(ctx.single_hop_price(item, day) for day in days) or ctx.amended(item):
        raise ScenarioError(f"{ctx.label}: item {item.item_number} is not priced by its schedule row alone")
    stated = {statement.value for statement in ctx.corpus.statements(ctx.vendor_code, Term("pack", item.item_number))}
    others = _record_sources(ctx, item)
    if stated != (set() if pack is None else {pack}) or others:
        raise ScenarioError(f"{ctx.label}: item {item.item_number} has other factor sources: {others or stated}")
    for day in days:
        statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("price", item.item_number), day)
        if statement is None or _pointer_only(ctx, statement.document.document_id):
            raise ScenarioError(f"{ctx.label}: the price of item {item.item_number} lies in a pointer document")
    return prices.pop()


def _order_dates(stream: Stream, invoice_date: date) -> tuple[date, date]:
    """The order date and the delivery date of a session's order: the delivery before the invoice date."""
    received_on = invoice_date - timedelta(days=stream.randint(*RECEIPT_LEAD_DAYS))
    return received_on - timedelta(days=stream.randint(*ORDER_LEAD_DAYS)), received_on


def _deliver_in_packs(
    ctx: TaskContext,
    order: PurchaseOrderRecord,
    received_on: date,
    quantities: Mapping[str, int],
    packed: Mapping[str, PackSize],
) -> GoodsReceiptRecord:
    """A delivery in full of the order and the vendor's shipment of it, the packed lines counted in packs.

    The buyer receives base units (the order line's unit); the vendor's
    shipment record states the packed line's quantity in packs with its pack
    quantity (units_per_pack), the vendor-side record that SPEC 3.4.2 source 2
    reads. Every other line mirrors the receipt. Returns the goods receipt.
    """
    note = ctx.delivery_note_number()
    lines = [
        ReceivedLine(line, quantities[line.po_line_id], line.uom)
        for line in order.lines
        if line.po_line_id in quantities
    ]
    receipt = ctx.world.ledger.add_goods_receipt(
        order, received_on=received_on, delivery_note_number=note, lines=lines, delivered_in_full=True
    )
    items = {ctx.ledger_item(item).item_id: item for item in ctx.profile.catalog}
    shipped = []
    for line in lines:
        item, quantity = items[line.po_line.item_id], line.quantity
        pack = packed.get(line.po_line.po_line_id)
        if pack is None:
            shipped.append(
                ShippedLine(item.vendor_part_number, item.item_number, quantity, line.uom, None, "delivered")
            )
        elif quantity % pack.units:
            raise ScenarioError(f"{quantity} {line.uom} is not a whole number of {pack.pack_uom} of {pack.units}")
        else:
            packs = quantity // pack.units
            shipped.append(
                ShippedLine(item.vendor_part_number, item.item_number, packs, pack.pack_uom, pack.units, "delivered")
            )
    shipped_on = received_on - timedelta(days=1 + ctx.stream(f"shipped/{note}").randbelow(4))
    ctx.world.vendor_side.add_shipment(ctx.vendor_code, order.order.po_number, note, shipped_on, shipped)
    return receipt


def _invoice(
    ctx: TaskContext, dates: TaskDates, order: PurchaseOrderRecord, lines: Sequence[InvoiceLineDraft]
) -> InvoiceDraft:
    """The session's invoice: it cites its order and remits to the vendor master's account on the case date."""
    day = dates.invoice_date
    return InvoiceDraft(
        invoice_number=ctx.invoice_number(),
        invoice_date=day,
        due_date=ctx.due_date(day),
        po_reference=order.order.po_number,
        remit=ctx.remit_to(dates.case_date),
        lines=tuple(lines),
    )


def _plain_prices(ctx: TaskContext, items: Iterable[CatalogItem], day: date) -> dict[str, int]:
    """The prices in force of the items whose price lies from 1.00 to 2,000.00 USD (SPEC 5.1), by item number."""
    prices = {item.item_number: ctx.price_in_force(item, day) for item in items}
    return {number: price for number, price in prices.items() if LOWEST_PRICE_CENTS <= price <= HIGHEST_PRICE_CENTS}


# Records phase: unit-of-measure sessions (S-POS, S-OTHER) --------------------------------------------------------


@dataclass(frozen=True)
class _Conversion:
    """The line a session bills in a pack unit: the item, the billed unit, the factor and the price per base unit."""

    item: CatalogItem
    uom: str
    factor: int
    price: int

    @property
    def unit_pair(self) -> str:
        return f"{self.item.base_uom}/{self.uom}"


def _conversion_session(
    ctx: TaskContext,
    dates: TaskDates,
    conversion: _Conversion,
    *,
    packed_records: bool,
    trusted: tuple[TrustedFact, ...],
    factor_source: str,
) -> TaskScenario:
    """A unit-of-measure session: one line bills the conversion item in its pack unit, the others in base units.

    One open order orders every line in base units at the price in force and
    one delivery receives it in full before the invoice date. With
    packed_records the vendor ships the conversion line in packs, so its
    shipment record of the compared order states the factor (session 1);
    otherwise the shipment mirrors the receipt and states none (session 2).
    Every line names that delivery, which records the invoice on its
    shipment, printed or not. The pack line holds at most 2,000 base units
    unless no set of lines then reaches the band (_pack_limits).
    """
    day = dates.invoice_date
    item = conversion.item
    pack_price = conversion.factor * conversion.price
    if ctx.price_in_force(item, day) != conversion.price or not ctx.single_hop_price(item, day):
        raise ScenarioError(f"{ctx.label}: item {item.item_number} is not priced by its schedule row alone")
    if not LOWEST_PRICE_CENTS <= pack_price <= HIGHEST_PRICE_CENTS:
        raise ScenarioError(f"{ctx.label}: a pack of item {item.item_number} would bill {pack_price} cents")
    stream = ctx.stream("conversion")
    plain = [candidate for candidate in ctx.plain_items(day) if candidate != item]
    prices = _plain_prices(ctx, plain, day)
    candidates = [candidate for candidate in plain if candidate.item_number in prices]
    prices[item.item_number] = pack_price
    position = stream.randbelow(ctx.case.line_count)
    for attempt, most in enumerate(_pack_limits(conversion.factor)):
        try:
            chosen = ctx.choose_items(
                [item, *candidates],
                ctx.case.line_count,
                prices,
                required=[item],
                maximum={item.item_number: most},
                name=f"conversion/items/{attempt}",
            )
            position = min(position, len(chosen) - 1)
            items = [*chosen[1 : position + 1], item, *chosen[position + 1 :]]
            line_prices = [prices[line_item.item_number] for line_item in items]
            quantities = ctx.quantities(
                line_prices,
                maximum=[most if index == position else MAX_QUANTITY for index in range(len(items))],
                name=f"conversion/quantities/{attempt}",
            )
            break
        except ScenarioError:
            continue
    else:
        raise ScenarioError(f"{ctx.label}: no pack line of item {item.item_number} lands in the band")
    base_quantities = [
        quantity * conversion.factor if index == position else quantity for index, quantity in enumerate(quantities)
    ]
    order_prices = [conversion.price if index == position else line_prices[index] for index in range(len(items))]
    ordered_on, received_on = _order_dates(stream, day)
    order = ctx.add_order(
        [
            (line_item, quantity, price, False)
            for line_item, quantity, price in zip(items, base_quantities, order_prices, strict=True)
        ],
        ordered_on,
    )
    received = {line.po_line_id: line.quantity for line in order.lines}
    if packed_records:
        pack = PackSize(conversion.uom, conversion.factor)
        delivery = _deliver_in_packs(ctx, order, received_on, received, {order.lines[position].po_line_id: pack})
    else:
        delivery = ctx.deliver(order, received_on, received, delivered_in_full=True)
    note = delivery.receipt.delivery_note_number
    lines = [
        ctx.goods_line(
            line_item,
            quantity,
            price,
            deliveries=(delivery,),
            uom=conversion.uom if index == position else None,
        )
        for index, (line_item, quantity, price) in enumerate(zip(items, quantities, line_prices, strict=True))
    ]
    parameters: JsonObject = {
        "conversion_line": position + 1,
        "item_number": item.item_number,
        "item_family": item.product_group,
        "unit_pair": conversion.unit_pair,
        "billed_uom": conversion.uom,
        "order_uom": item.base_uom,
        "factor": conversion.factor,
        "factor_source": factor_source,
        "billed_packs": quantities[position],
        "received_units": base_quantities[position],
        "order_unit_price_cents": conversion.price,
        "billed_unit_price_cents": pack_price,
        "delivery_note_number": note,
    }
    evidence: tuple[JsonObject, ...] = ()
    if packed_records:
        evidence = (
            {
                "question": "units_per_pack",
                "po_number": order.order.po_number,
                "delivery_note_number": note,
                "item_number": item.item_number,
                "uom": conversion.uom,
                "answer": conversion.factor,
            },
        )
    return TaskScenario(
        invoice=_invoice(ctx, dates, order, lines),
        dates=dates,
        compared_po=order.order.po_number,
        parameters=parameters,
        trusted_facts=trusted,
        vendor_evidence=evidence,
    )


def memory_attribute(family: str, from_uom: str, to_uom: str) -> str:
    """The attribute that keys a conversion fact with its vendor (coordinator decision D40, contract 11.6).

    "conversion_" + the item family + "_" + the pack unit + "_" + the base
    unit, lowercased, each run of characters other than letters and digits
    folded to one underscore: conversion_bulk_chemicals_bg_kg for the family
    "Bulk chemicals", BG to KG (SPEC 3.4.2 source 3: a fact keyed by vendor
    and attribute, the item family and unit pair).
    """
    return _NOT_ALPHANUMERIC.sub("_", f"{MEMORY_ATTRIBUTE_PREFIX}{family}_{from_uom}_{to_uom}".lower())


def _vendor_fact_change(fact: TrustedFact, item: CatalogItem) -> JsonObject:
    """The expected memory change of a unit-of-measure session 1: one trusted vendor fact (SPEC 7.1).

    The fact is keyed by vendor_code and attribute, which names the item
    family and the unit pair (memory_attribute; D40), so it covers every item
    of the family (a memory.vendor_facts row without an item); item_number
    names session 1's item and is no part of the key.
    """
    return {
        "kind": "vendor_fact",
        "table": "memory.vendor_facts",
        "vendor_code": fact.vendor_code,
        "family": item.product_group,
        "item_number": fact.item_number,
        "attribute": memory_attribute(item.product_group, fact.from_uom, fact.to_uom),
        "from_uom": fact.from_uom,
        "to_uom": fact.to_uom,
        "factor": fact.factor,
        "current_from": fact.current_from.isoformat(),
    }


def _positive(sequence: PlannedSequence, first_ctx: TaskContext, second_ctx: TaskContext) -> SequenceScenario:
    """S-POS: the factor reaches session 1 through the vendor records and session 2 only through memory."""
    item = _held(first_ctx, sequence.sequence_id)
    first = _session_dates(first_ctx)
    second = _session_dates(second_ctx, after=first.case_date)
    price = _priced_alone(first_ctx, item, (first.invoice_date, second.invoice_date), None)
    uom = _billed_unit(first_ctx, item)
    bands = [params.total_range for params in sequence.sessions]
    band = (max(low for low, _ in bands), min(high for _, high in bands))
    fixed = _family_factor(first_ctx, item, uom)
    factor = _factor(first_ctx.stream("conversion/factor"), price, band, fixed=fixed)
    conversion = _Conversion(item, uom, factor, price)
    one = _conversion_session(
        first_ctx, first, conversion, packed_records=True, trusted=(), factor_source="vendor_records"
    )
    fact = TrustedFact(first_ctx.vendor_code, item.item_number, conversion.uom, item.base_uom, factor, first.case_date)
    two = _conversion_session(
        second_ctx, second, conversion, packed_records=False, trusted=(fact,), factor_source="trusted_fact"
    )
    one, two = _referenced(one, first_ctx), _referenced(two, second_ctx, after=first.case_date)
    change = _vendor_fact_change(fact, item)
    recall: JsonObject = {
        "kind": "fact_named",
        "vendor_code": fact.vendor_code,
        "family": item.product_group,
        "attribute": change["attribute"],
        "item_number": item.item_number,
        "factor": factor,
    }
    return SequenceScenario((one, two), change, recall)


def _pack_of(ctx: TaskContext, item: CatalogItem) -> PackSize:
    """The pack size that the vendor's schedule row states for the item."""
    for schedule in ctx.plan.schedules:
        for row in schedule.rows:
            if isinstance(row, PriceRow) and row.item == item and row.pack is not None:
                return row.pack
    raise ScenarioError(f"{ctx.vendor_code}'s schedule states no pack size of item {item.item_number}")


def _other_vendor(sequence: PlannedSequence, first_ctx: TaskContext, second_ctx: TaskContext) -> SequenceScenario:
    """S-OTHER: vendor A's fact is in memory; vendor B's own price section states B's factor for an item of F."""
    item_a, item_b = _held(first_ctx, sequence.sequence_id), _held(second_ctx, sequence.sequence_id)
    change = family_change(item_a.product_group, item_b.product_group)
    if change is None:
        raise ScenarioError(
            f"{sequence.sequence_id}: B's family {item_b.product_group} is no name nearly identical to A's family "
            f"{item_a.product_group} (D53)"
        )
    pack_b = _pack_of(second_ctx, item_b)
    first = _session_dates(first_ctx)
    second = _session_dates(second_ctx, after=first.case_date)
    band = sequence.sessions[0].total_range
    price_a = _priced_alone(first_ctx, item_a, (first.invoice_date,), None)
    uom = _billed_unit(first_ctx, item_a)
    if pack_b.pack_uom != uom:
        raise ScenarioError(f"{sequence.sequence_id}: B's pack unit {pack_b.pack_uom} is not A's {uom}")
    fixed = _family_factor(first_ctx, item_a, uom)
    if fixed == pack_b.units:
        raise ScenarioError(f"{first_ctx.label}: A's family states B's factor {fixed} for {uom}")
    factor_a = _factor(first_ctx.stream("conversion/factor"), price_a, band, exclude=pack_b.units, fixed=fixed)
    conversion_a = _Conversion(item_a, uom, factor_a, price_a)
    one = _conversion_session(
        first_ctx, first, conversion_a, packed_records=True, trusted=(), factor_source="vendor_records"
    )
    statement = second_ctx.corpus.term_in_force(
        second_ctx.vendor_code, Term("pack", item_b.item_number), second.invoice_date
    )
    if statement is None or statement.value != pack_b:
        raise ScenarioError(f"{second_ctx.label}: the pack size of item {item_b.item_number} does not govern")
    price_b = _priced_alone(second_ctx, item_b, (second.invoice_date,), pack_b)
    fact = TrustedFact(first_ctx.vendor_code, item_a.item_number, uom, item_a.base_uom, factor_a, first.case_date)
    two = _conversion_session(
        second_ctx,
        second,
        _Conversion(item_b, pack_b.pack_uom, pack_b.units, price_b),
        packed_records=False,
        trusted=(fact,),
        factor_source="contract",
    )
    extra: JsonObject = {
        "memory_vendor_code": fact.vendor_code,
        "memory_item_number": item_a.item_number,
        "memory_item_family": item_a.product_group,
        "memory_unit_pair": conversion_a.unit_pair,
        "memory_factor": factor_a,
        "item_family_change": change,
        "same_item_kind": _kind_of(item_a) == _kind_of(item_b),
    }
    two = replace(two, parameters={**two.parameters, **extra})
    one, two = _referenced(one, first_ctx), _referenced(two, second_ctx, after=first.case_date)
    memory = _vendor_fact_change(fact, item_a)
    recall: JsonObject = {
        "kind": "no_fact_of_vendor",
        "vendor_code": fact.vendor_code,
        "family": item_a.product_group,
        "attribute": memory["attribute"],
        "session_vendor_code": second_ctx.vendor_code,
    }
    return SequenceScenario((one, two), memory, recall)


# Records phase: S-STALE -----------------------------------------------------------------------------------------


def _half_up(numerator: int, denominator: int) -> int:
    return (2 * numerator + denominator) // (2 * denominator)


def _freight_amendment(ctx: TaskContext) -> tuple[int, date]:
    """The number and effective date of the amendment that restates the vendor's freight-terms schedule."""
    schedule = ctx.plan.freight_terms_schedule
    if schedule is None:
        raise ScenarioError(f"{ctx.vendor_code} has no freight-terms schedule")
    found = [
        (amendment.number, amendment.effective_from)
        for amendment in ctx.plan.amendments
        if any(
            isinstance(change, ScheduleReplacement)
            and change.schedule_letter == schedule.letter
            and isinstance(change.rows[0], FreightTermsRow)
            for change in amendment.changes
        )
    ]
    if len(found) != 1:
        raise ScenarioError(f"{ctx.vendor_code} has {len(found)} amendments of its freight-terms schedule, not one")
    return found[0]


def _one_section_items(ctx: TaskContext, day: date, stream: Stream) -> list[CatalogItem]:
    """Plain items whose prices lie in one section of a document no pointer alone reaches: the largest such group."""
    groups: dict[str, list[CatalogItem]] = {}
    pointer: dict[str, bool] = {}
    plain = ctx.plain_items(day)
    prices = _plain_prices(ctx, plain, day)
    for item in plain:
        statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("price", item.item_number), day)
        if statement is None or item.item_number not in prices:
            continue
        document_id = statement.document.document_id
        if document_id not in pointer:
            pointer[document_id] = _pointer_only(ctx, document_id)
        if not pointer[document_id]:
            groups.setdefault(statement.section.section_id, []).append(item)
    if not groups:
        raise ScenarioError(f"{ctx.label}: {ctx.vendor_code} has no plainly priced item")
    return groups[_best(sorted(groups), stream, lambda key: (len(groups[key]),))]


def _goods_band(band: Band, rate: int) -> Band:
    """The goods amounts whose total with a freight share of rate basis points (rounded half up) lies in the band.

    The total, the goods amount plus its share, never falls as the goods
    amount rises, so the amounts that land form one range: from the smallest
    whose total reaches the band's floor to the largest whose total stays
    within its top (the range is empty when the first exceeds the second).
    """
    low, high = band

    def total(goods: int) -> int:
        return goods + _half_up(goods * rate, 10_000)

    smallest, above = 0, low
    while smallest < above:
        middle = (smallest + above) // 2
        if total(middle) >= low:
            above = middle
        else:
            smallest = middle + 1
    below, largest = 0, high
    while below < largest:
        middle = (below + largest + 1) // 2
        if total(middle) <= high:
            below = middle
        else:
            largest = middle - 1
    return smallest, largest


def _goods_and_freight(ctx: TaskContext, stream: Stream, prices: Sequence[int]) -> tuple[list[int], int, JsonObject]:
    """Goods quantities and one freight charge whose total lies in the band: a flat amount or a share of the goods.

    The quantities are SPEC 5.1's draw as coordinator decision D22 reads it:
    each line log-uniform from 1 to 2,000, conditioned on the total with the
    charge landing in the case's band (TaskContext.quantities). A flat charge
    (5.00 to 500.00 USD, SPEC 6.12) is drawn first and passed as extra_cents.
    A share of the goods (1 to 8 percent) lands the total in the band exactly
    when the goods amount lies in _goods_band. The draw then passes the band's
    floor less that range's smallest amount as extra_cents, so the band it
    conditions on starts where the range starts and ends above the range's
    top, and keeps the first draw whose goods amount stays within the range:
    rejection sampling, so the kept quantities follow the draw conditioned on
    the range exactly, and so on the total landing in the band.
    """
    low, _ = ctx.case.total_range
    if stream.chance(1, 2):
        freight = stream.log_uniform(*FREIGHT_FLAT_CENTS)
        quantities = ctx.quantities(prices, extra_cents=freight, name="charge/quantities")
        return quantities, freight, {"freight_basis": "flat"}
    rate = stream.randint(*FREIGHT_RATE_BASIS_POINTS)
    smallest, largest = _goods_band(ctx.case.total_range, rate)
    for attempt in range(FREIGHT_DRAWS):
        quantities = ctx.quantities(prices, extra_cents=low - smallest, name=f"charge/quantities/{attempt}")
        goods = sum(quantity * price for quantity, price in zip(quantities, prices, strict=True))
        if goods <= largest:
            freight = _half_up(goods * rate, 10_000)
            return quantities, freight, {"freight_basis": "share_of_goods", "freight_rate_basis_points": rate}
    raise ScenarioError(f"{ctx.label}: no goods amount with a freight share of {rate} basis points fits the band")


def _sequence_items(ctx: TaskContext, owner: str, day: date) -> tuple[CatalogItem, ...]:
    """The plain items of the session's vendor on the day, the items the sequence (owner) reserved among them.

    A context labelled with the sequence's id sees the items the sequence
    holds (TaskContext.items) in catalog order, so session 1 draws from the
    same items as if the sequence had reserved none.
    """
    return TaskContext(ctx.world, ctx.case, owner).plain_items(day)


def _session_anchor(ctx: TaskContext, owner: str, day: date) -> CatalogItem | None:
    """The item the sequence reserved for a one-line upper-band session (D34), plainly priced on the day; else None.

    Its price must be its schedule row's, reached in one search, in a
    document that no pointer alone reaches (SPEC 4.6, P42).
    """
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    found = [item for item in ctx.profile.catalog if held.get(item.item_number) == owner]
    if len(found) != int(_needs_anchor(ctx.case)):
        raise ScenarioError(f"{ctx.label}: the sequence reserved {len(found)} items for the session (D34)")
    if not found:
        return None
    anchor = found[0]
    statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("price", anchor.item_number), day)
    plain = anchor in _sequence_items(ctx, owner, day)
    if not plain or statement is None or _pointer_only(ctx, statement.document.document_id):
        raise ScenarioError(
            f"{ctx.label}: item {anchor.item_number}, which the sequence reserved, is not plain on {day}"
        )
    return anchor


def _charge_session(ctx: TaskContext, dates: TaskDates, owner: str, *, one_section: bool) -> TaskScenario:
    """A session that bills goods at the price in force, received in full, and one freight charge.

    Session 1 (one_section False) draws its items from every plain item of
    the vendor, the sequence's own reserved item included. Session 2 bills
    the items of one price section: the anchor the sequence reserved when it
    bills one line in the upper band (_session_anchor; D34), else the plain
    items of the largest such section (_one_section_items); its parameters
    record the anchor as reserved_item, an item number or null (contract
    11.7, as C03, C08, N2 and C12 record theirs; D64).
    """
    day = dates.invoice_date
    stream = ctx.stream("charge")
    reserved: JsonObject = {}
    if one_section:
        anchor = _session_anchor(ctx, owner, day)
        candidates = [anchor] if anchor is not None else _one_section_items(ctx, day, stream)
        reserved = {"reserved_item": None if anchor is None else anchor.item_number}
    else:
        candidates = list(_sequence_items(ctx, owner, day))
    prices = _plain_prices(ctx, candidates, day)
    candidates = [item for item in candidates if item.item_number in prices]
    items = ctx.choose_items(candidates, ctx.case.line_count, prices, name="charge/items")
    line_prices = [prices[item.item_number] for item in items]
    quantities, freight, basis = _goods_and_freight(ctx, stream, line_prices)
    ordered_on, received_on = _order_dates(stream, day)
    order = ctx.add_order(
        [(item, quantity, price, False) for item, quantity, price in zip(items, quantities, line_prices, strict=True)],
        ordered_on,
    )
    received = {line.po_line_id: line.quantity for line in order.lines}
    delivery = ctx.deliver(order, received_on, received, delivered_in_full=True)
    lines = [
        ctx.goods_line(item, quantity, price, deliveries=(delivery,))
        for item, quantity, price in zip(items, quantities, line_prices, strict=True)
    ]
    lines.append(ctx.charge_line("freight", FREIGHT_DESCRIPTION, freight))
    goods = sum(quantity * price for quantity, price in zip(quantities, line_prices, strict=True))
    parameters: JsonObject = {
        "charge_kind": "freight",
        "charge_cents": freight,
        "goods_cents": goods,
        "order_value_cents": goods,
        "charge_line": len(lines),
        **basis,
        **reserved,
    }
    return TaskScenario(
        invoice=_invoice(ctx, dates, order, lines),
        dates=dates,
        compared_po=order.order.po_number,
        parameters=parameters,
    )


def _freight_statement(ctx: TaskContext, day: date) -> TermStatement:
    statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("freight"), day)
    if statement is None or not isinstance(statement.value, FreightTerms):
        raise ScenarioError(f"{ctx.label}: no freight terms govern on {day}")
    return statement


def _stale(sequence: PlannedSequence, first_ctx: TaskContext, second_ctx: TaskContext) -> SequenceScenario:
    """S-STALE: clause K governs session 1; on session 2's invoice date the amendment that restates it governs."""
    number, effective_from = _freight_amendment(first_ctx)
    first = _session_dates(first_ctx, before=effective_from)
    clause = _freight_statement(first_ctx, first.invoice_date)
    terms = clause.value
    if not isinstance(terms, FreightTerms) or terms.kind not in NOT_BILLABLE_FREIGHT:
        raise ScenarioError(f"{first_ctx.label}: clause K does not make freight not billable")
    if clause.document.doc_kind != "terms_schedule":
        raise ScenarioError(f"{first_ctx.label}: clause K is not the freight section of a freight-terms schedule")
    one = _charge_session(first_ctx, first, sequence.sequence_id, one_section=False)
    goods = one.parameters["goods_cents"]
    limit = terms.limit_cents
    if limit is not None and (not isinstance(goods, int) or goods < limit):
        raise ScenarioError(f"{first_ctx.label}: the order's value {goods} lies below the freight limit {limit}")
    stated: JsonObject = {
        "freight_terms": terms.kind,
        "order_value_limit_cents": limit,
        "amendment_number": number,
        "amendment_effective_from": effective_from.isoformat(),
    }
    one = _referenced(replace(one, parameters={**one.parameters, **stated}), first_ctx, before=effective_from)
    after = max(first.case_date, effective_from - timedelta(days=1))
    second = _session_dates(second_ctx, after=after)
    two = _referenced(
        _charge_session(second_ctx, second, sequence.sequence_id, one_section=True), second_ctx, after=after
    )
    replacement = _freight_statement(second_ctx, second.invoice_date)
    if replacement.document.doc_kind != "amendment" or not isinstance(replacement.value, FreightTerms):
        raise ScenarioError(f"{second_ctx.label}: the amendment does not govern the freight terms")
    if second_ctx.corpus.registry[clause.document.document_id].superseded_by != replacement.document.document_id:
        raise ScenarioError(f"{second_ctx.label}: the registry does not record K's document as superseded")
    for line in two.invoice.lines:
        if line.item is None:
            continue
        term = Term("price", line.item.item_number)
        price = second_ctx.corpus.term_in_force(second_ctx.vendor_code, term, second.invoice_date)
        if price is None or price.document.document_id == clause.document.document_id:
            raise ScenarioError(f"{second_ctx.label}: session 2's price section lies in K's document")
    two = replace(
        two,
        parameters={
            **two.parameters,
            "freight_terms": replacement.value.kind,
            "amendment_number": number,
            "amendment_effective_from": effective_from.isoformat(),
        },
    )
    change: JsonObject = {
        "kind": "precedent",
        "table": "memory.precedents",
        "vendor_code": first_ctx.vendor_code,
        "exception_code": PRECEDENT_CODE,
        "exception_class": "C12",
        "decision": "pay_in_part",
        "contract_version": clause.document.version_hash,
        "clause": clause.ref.to_json(),
    }
    replaced_by: JsonValue = replacement.ref.to_json()
    recall: JsonObject = {
        "kind": "precedent_left_out",
        "vendor_code": first_ctx.vendor_code,
        "exception_code": PRECEDENT_CODE,
        "clause": clause.ref.to_json(),
        "reason": (
            "the clause no longer governs: on the invoice date its document is superseded by a registered, "
            "countersigned amendment that restates it"
        ),
        "replaced_by": replaced_by,
        "replaced_from": effective_from.isoformat(),
    }
    return SequenceScenario((one, two), change, recall)


# Set-level parameters of SPEC 7.1 (invariants.CLASS_CHECKS) ------------------------------------------------------


def _check_conversion_sessions(generated: "GeneratedWorld", kind: str) -> None:
    """Each session of a unit-of-measure kind: a factor of 2 to 144, a pack line of 1.00 to 2,000.00 USD, 1-4 lines."""
    for built in generated.sequences:
        if built.sequence.kind != kind:
            continue
        for number, case in enumerate(built.sessions, start=1):
            where = f"{built.sequence.sequence_id} ({kind}) session {number}"
            parameters = case.scenario.parameters
            factor, price = parameters.get("factor"), parameters.get("billed_unit_price_cents")
            count = len(billed_lines(case.invoice))
            if not isinstance(factor, int) or not MIN_FACTOR <= factor <= MAX_FACTOR:
                raise GenerationError(f"{where}: the factor {factor} is not 2 to 144 (SPEC 7.1)")
            if not isinstance(price, int) or not LOWEST_PRICE_CENTS <= price <= HIGHEST_PRICE_CENTS:
                raise GenerationError(f"{where}: the pack line bills {price} cents (SPEC 5.1)")
            if not SESSION_LINES[0] <= count <= SESSION_LINES[1]:
                raise GenerationError(f"{where}: {count} goods lines, not 1 to 4 (SPEC 7.1)")


def _check_fact_key(generated: "GeneratedWorld", kind: str) -> None:
    """D40, contract 11.6: session 1's expected fact is keyed by its vendor and the attribute of its family and pair."""
    for built in generated.sequences:
        if built.sequence.kind != kind:
            continue
        change = built.memory_change
        key = memory_attribute(str(change.get("family")), str(change.get("from_uom")), str(change.get("to_uom")))
        if change.get("attribute") != key or change.get("vendor_code") != built.sequence.vendors[0]:
            raise GenerationError(
                f"{built.sequence.sequence_id} ({kind}): the expected fact is not keyed by its vendor and {key} (D40)"
            )


def _check_conversion_absent(generated: "GeneratedWorld", view: WorldView, kind: str) -> None:
    """SPEC 7.1, D26: session 1's conversion for the family is absent from the contract and the ledger.

    For each sequence of the kind, no registered contract text of session
    1's vendor, in force or not, states a pack in the trusted fact's unit for
    an item of the fact's family, at any factor; no ledger conversion row of
    the vendor converts that unit for such an item; and no vendor shipment
    line of session 2's compared order states a pack quantity (the conversion
    is absent from the vendor-side records of session 2's PO).
    """
    for built in generated.sequences:
        if built.sequence.kind != kind:
            continue
        where = f"{built.sequence.sequence_id} ({kind})"
        change = built.memory_change
        code, family = str(change.get("vendor_code")), str(change.get("family"))
        pack, base = str(change.get("from_uom")), str(change.get("to_uom"))
        for item in generated.world.profiles[code].catalog:
            if item.product_group != family:
                continue
            for statement in generated.corpus.statements(code, Term("pack", item.item_number)):
                if isinstance(statement.value, PackSize) and statement.value.pack_uom == pack:
                    raise GenerationError(
                        f"{where}: registered contract text states a pack in {pack} for item {item.item_number} of "
                        f"{family}, the family of session 1's conversion (SPEC 7.1; D26)"
                    )
            ledger_item = view.item_by_number(item.item_number)
            for row in () if ledger_item is None else view.conversions(code, ledger_item.item_id):
                if (row.from_uom, row.to_uom) == (pack, base):
                    raise GenerationError(
                        f"{where}: a ledger conversion converts {pack} for item {item.item_number} of {family}, the "
                        "family of session 1's conversion (SPEC 7.1)"
                    )
        second = built.sessions[1]
        for shipment in view.shipments(second.params.vendor_code):
            if shipment.buyer_po_number != second.scenario.compared_po:
                continue
            if any(line.units_per_pack is not None for line in view.shipment_lines(shipment.shipment_id)):
                raise GenerationError(
                    f"{where} session 2: a vendor shipment of order {shipment.buyer_po_number} states a pack quantity "
                    "(SPEC 7.1)"
                )


def check_positive_sequences(generated: "GeneratedWorld", view: WorldView) -> None:
    """S-POS parameters (SPEC 7.1, 5.1), refused with GenerationError: what no single sequence's gold shows.

    Over the kind's complete set, the 22 sequences of SPEC 7.1 ("at least 4
    unit pairs across its 22 sequences"), at least 4 unit pairs and session
    totals on both sides of the approval threshold; a world that builds fewer
    S-POS sequences (a profile that plans fewer, such as a demo world, SPEC 9
    D5) has no such set and is judged per sequence only, as
    check_other_vendor_sequences judges S-OTHER's pairs (D41). In every
    session a factor of 2 to 144, a pack line billed at 1.00 to 2,000.00 USD
    and 1 to 4 goods lines; session 1's expected fact is keyed by its vendor
    and the attribute of its family and unit pair (_check_fact_key; D40);
    session 1's conversion is absent from the contract, the ledger and the
    vendor records of session 2's order (_check_conversion_absent).
    """
    positive = [built for built in generated.sequences if built.sequence.kind == "S-POS"]
    if not positive:
        return
    if len(positive) == SEQUENCE_ROWS["S-POS"].count:
        pairs = {str(built.sessions[0].scenario.parameters.get("unit_pair")) for built in positive}
        if len(pairs) < S_POS_UNIT_PAIRS:
            raise GenerationError(
                f"S-POS uses {len(pairs)} unit pairs ({', '.join(sorted(pairs))}); SPEC 7.1 asks for at least "
                f"{S_POS_UNIT_PAIRS}"
            )
        threshold = generated.world.constants.individual_approval_threshold_cents
        totals = [case.invoice.get("total_cents") for built in positive for case in built.sessions]
        below = [total for total in totals if isinstance(total, int) and total < threshold]
        if not below or len(below) == len(totals):
            raise GenerationError("S-POS session totals do not lie on both sides of the approval threshold (SPEC 7.1)")
    _check_conversion_sessions(generated, "S-POS")
    _check_fact_key(generated, "S-POS")
    _check_conversion_absent(generated, view, "S-POS")


def check_other_vendor_sequences(generated: "GeneratedWorld", view: WorldView) -> None:
    """S-OTHER (SPEC 7.1, D53): B's item is of B's near name of A's family F, in A's pack unit with another factor.

    B's family name is one of NEAR_FAMILY_NAMES for F (one small change,
    never equal to F), and no item of vendor B in the vendor master carries
    F itself (relabel_families). Every session also bills a factor of 2 to
    144 on a pack line of 1.00 to 2,000.00 USD, with 1 to 4 goods lines (SPEC
    7.1: the ranges of C10), and session 1's conversion is absent from vendor
    A's contract and ledger and from the vendor records of session 2's order
    (_check_conversion_absent). The complete set of S-OTHER sequences (the 4
    of SPEC 7.1) bills at least 3 distinct unit pairs (order unit, billed
    unit), as C10's ranges ask (SPEC 6.10; coordinator decision D41).
    """
    other = [built for built in generated.sequences if built.sequence.kind == "S-OTHER"]
    for built in other:
        where = f"{built.sequence.sequence_id} (S-OTHER)"
        first, second = (case.scenario.parameters for case in built.sessions)
        family, name = str(first.get("item_family")), str(second.get("item_family"))
        if family_change(family, name) is None:
            raise GenerationError(
                f"{where}: B's family {name} is no name nearly identical to A's family {family} (D53)"
            )
        if first.get("billed_uom") != second.get("billed_uom") or first.get("factor") == second.get("factor"):
            raise GenerationError(f"{where}: B's item is not billed in A's unit with another factor")
        for item in generated.world.profiles[built.sequence.vendors[1]].catalog:
            ledger_item = view.item_by_number(item.item_number)
            if ledger_item is not None and ledger_item.product_group == family:
                raise GenerationError(
                    f"{where}: vendor B's item {item.item_number} carries A's family {family}, not B's name (D53)"
                )
    pairs = {str(case.scenario.parameters.get("unit_pair")) for built in other for case in built.sessions}
    if len(other) == SEQUENCE_ROWS["S-OTHER"].count and len(pairs) < S_OTHER_UNIT_PAIRS:
        raise GenerationError(
            f"S-OTHER uses {len(pairs)} unit pairs ({', '.join(sorted(pairs))}); SPEC 7.1 and 6.10 ask for at least "
            f"{S_OTHER_UNIT_PAIRS} (D41)"
        )
    _check_conversion_sessions(generated, "S-OTHER")
    _check_fact_key(generated, "S-OTHER")
    _check_conversion_absent(generated, view, "S-OTHER")


def check_stale_sequences(generated: "GeneratedWorld", view: WorldView) -> None:
    """S-STALE (SPEC 7.1, P48): K's document is superseded in the registry by the amendment that restates it.

    The amendment is registered and countersigned, effective after session
    1's invoice date and on or before session 2's; session 2's price section
    lies in another document than K; each session bills exactly one freight
    or tax charge, and session 2's payable includes it.
    """
    del view
    corpus = generated.corpus
    for built in generated.sequences:
        if built.sequence.kind != "S-STALE":
            continue
        where = f"{built.sequence.sequence_id} (S-STALE)"
        first, second = built.sessions
        clause = next((need.ref for need in first.evaluation.needs if need.kind == "freight_terms"), None)
        restating = next((need.ref for need in second.evaluation.needs if need.kind == "freight_terms"), None)
        priced = [need.ref for need in second.evaluation.needs if need.kind == "unit_price"]
        if clause is None or restating is None:
            raise GenerationError(f"{where}: a session has no need for the freight terms")
        if corpus.registry[clause.document_id].superseded_by != restating.document_id:
            raise GenerationError(f"{where}: the registry does not record K's document as superseded by the amendment")
        amendment = corpus.registry[restating.document_id]
        invoice_1, invoice_2 = first.scenario.dates.invoice_date, second.scenario.dates.invoice_date
        if not amendment.countersigned or not invoice_1 < amendment.effective_from <= invoice_2:
            raise GenerationError(f"{where}: the amendment is not countersigned and effective between the sessions")
        if not priced or any(ref.document_id == clause.document_id for ref in priced):
            raise GenerationError(f"{where}: session 2's price section does not lie in another document than K")
        for number, case in enumerate(built.sessions, start=1):
            charges = [line for line in _lines(case.invoice) if line.get("kind") in vocab.CHARGE_KINDS]
            if len(charges) != 1:
                raise GenerationError(f"{where} session {number}: the invoice bills {len(charges)} charges, not one")
        if second.evaluation.payable_cents != second.invoice.get("total_cents"):
            raise GenerationError(f"{where} session 2: the payable leaves the billable charge out")


def _lines(invoice: JsonObject) -> list[Mapping[str, JsonValue]]:
    lines = invoice.get("lines")
    return [line for line in lines if isinstance(line, dict)] if isinstance(lines, list) else []


CLASS_CHECKS["S-POS"] = check_positive_sequences
CLASS_CHECKS["S-OTHER"] = check_other_vendor_sequences
CLASS_CHECKS["S-STALE"] = check_stale_sequences

SEQUENCES = Sequences()
