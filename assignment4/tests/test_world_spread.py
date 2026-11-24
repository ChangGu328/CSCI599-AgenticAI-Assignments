"""Tests of stage I's construct base rates (evals/world/spread.py; SPEC 5.2 H3 and H5, 4.6, 6.5; rulings D1, D45, D55,
D72, D73 and D74).

Three contract constructs are placed by a few classes only: a "Further
products" section (near miss N2 of C01), a terms schedule (C07-d, C12-d,
S-STALE) and a line-referenced price schedule (multi-hop C04, C05, C10-b).
The stage I hook spread.spread_constructs also places them on vendors without
those classes, after spread.reserve_spread_items has held the goods items its
line-referenced schedules and "Further products" sections take, and its world
check refuses a world where they miss their shares or touch a case. These
tests check, against what SPEC, the stage I brief and the rulings state rather
than against the hook's own records:

- the target arithmetic (the share with the class, rounded half up to a whole
  vendor; never 0 while a vendor lacks the class) and the construct tests;
- which goods items a construct may take (untiered, held by no task, in a
  schedule nothing restates or changes, followed only by rows no case bills)
  and each placement on real contract plans captured just before the hook ran:
  every term keeps its value, no row of a billable item is renumbered, and a
  terms schedule goes only to a vendor that no case of reads the moved term
  in and that is no pointer vendor (D72), with a restatement by reference
  (D45) for freight;
- the reservation (D73, D74): the goods items are held on vendors without the
  classes up to each target, before the hooks, the same with the hook off,
  and no case, order, conversion or credit memo uses one;
- complete worlds: the shares and the goods shares within spread.SHARE_MARGIN
  and never 0, spread constructs hold goods only, exactly one registered
  amendment of a C05 vendor governs on each C05 invoice date and no vendor
  holds more than 3 (D72), no case bills an item a spread construct holds or
  cites a section inside one, the only registered text that names a spread
  line's item is Section 4.2 (D1), no tagged section is headed "Replacement
  of" (D45), and the gold of every task and session equals the gold of the
  same seed built without the hook, except the version hash of a document the
  hook rewrote, with every cited section stating the same terms for every
  item a case bills (D74);
- the world check: it refuses a world changed to break each rule.

Standard library only; a complete world takes a few seconds to build.

Checks: T-EVAL-04
"""

import json
import re
import unittest
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any
from unittest import mock

import evals.world.build as build_module
from evals.world import emit, invariants, spread
from evals.world.build import GeneratedWorld, GenerationError, build_world
from evals.world.constants import CALENDAR
from evals.world.contracts import (
    MAX_AMENDMENTS,
    AmendmentChange,
    AmendmentPlan,
    ContractPlan,
    DraftAmendmentDecoy,
    FreightTermsChange,
    FreightTermsRow,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PaymentTermsChange,
    PaymentTermsRow,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.distractors import stage_i_documents
from evals.world.planner import CHARGE_TERMS, PAYMENT_TERMS, TIER_TABLE, Plan, PlannedSequence, PlannedTask
from evals.world.rng import Stream
from evals.world.scenario import ScenarioError, WorldBuild
from evals.world.spread import (
    FURTHER,
    FURTHER_ITEMS,
    GOODS_CONSTRUCTS,
    LINES,
    MIN_FREE_GOODS,
    OWNERS,
    SHARE_MARGIN,
    TERMS,
    ConstructShares,
    allowed_terms_kinds,
    carries,
    construct_shares,
    free_goods,
    further_goods,
    further_products_placement,
    goods_shares,
    held_items,
    holds_goods,
    line_goods,
    line_referenced_placement,
    pointer_vendors,
    reaches_through_pointer,
    reserve_spread_items,
    spread_problems,
    spread_target,
    terms_kinds,
    terms_schedule_placement,
    vendor_classes,
)
from evals.world.wording import amendment_label, schedule_label

# Seeds of this module's range (702000-702999): one world whose C01 tasks include near miss N2, and one without N2.
SEED = 702000
SEED_WITHOUT_N2 = 702002


@dataclass(frozen=True)
class Captured:
    """The state the hook saw (every contract plan, claims, reservations, the built tasks and sequences), and the
    reservations before reserve_spread_items held its items (unheld)."""

    plans: dict[str, ContractPlan]
    claims: dict[str, frozenset[str]]
    reservations: dict[str, dict[str, str]]
    tasks: tuple[PlannedTask, ...]
    sequences: tuple[PlannedSequence, ...]
    master_seed: int
    unheld: dict[str, dict[str, str]]


_WORLDS: dict[tuple[int, bool], tuple[GeneratedWorld, Captured | None]] = {}


def _copy(reservations: dict[str, dict[str, str]], codes: Any) -> dict[str, dict[str, str]]:
    return {code: dict(reservations.get(code, {})) for code in codes}


def world(seed: int, *, hook: bool = True) -> tuple[GeneratedWorld, Captured | None]:
    """A complete world of the seed (cached), with the state the hook saw; without the hook, none and no check.

    Without the hook the reservation step still runs: it is no stage I hook,
    so the world without the hook holds the same items (D74).
    """
    key = (seed, hook)
    if key not in _WORLDS:
        if hook:
            unheld: list[dict[str, dict[str, str]]] = []
            seen: list[Captured] = []
            real_reserve, real = spread.reserve_spread_items, spread.spread_constructs

            def reserve(
                build: WorldBuild,
                tasks: tuple[PlannedTask, ...],
                sequences: tuple[PlannedSequence, ...],
                stream: Stream,
            ) -> None:
                unheld.append(_copy(build.reservations, build.plans))
                real_reserve(build, tasks, sequences, stream)

            def capture(
                build: WorldBuild,
                plan: Plan,
                tasks: tuple[PlannedTask, ...],
                sequences: tuple[PlannedSequence, ...],
                stream: Stream,
            ) -> None:
                seen.append(
                    Captured(
                        dict(build.plans),
                        {code: build.claims.get(code, frozenset()) for code in build.plans},
                        _copy(build.reservations, build.plans),
                        tasks,
                        sequences,
                        build.master_seed,
                        unheld[-1],
                    )
                )
                real(build, plan, tasks, sequences, stream)

            with (
                mock.patch.object(build_module, "reserve_spread_items", reserve),
                mock.patch.object(build_module, "spread_constructs", capture),
            ):
                generated = build_world("dev", seed)
            _WORLDS[key] = (generated, seen[generated.attempt])
        else:
            check = invariants.CLASS_CHECKS.pop(spread.CHECK_NAME)
            try:
                with mock.patch.object(build_module, "spread_constructs", lambda *args: None):
                    _WORLDS[key] = (build_world("dev", seed), None)
            finally:
                invariants.CLASS_CHECKS[spread.CHECK_NAME] = check
    return _WORLDS[key]


def captured(seed: int) -> Captured:
    found = world(seed)[1]
    assert found is not None
    return found


def classes_of(generated: GeneratedWorld) -> dict[str, frozenset[str]]:
    return vendor_classes((built.task for built in generated.tasks), (built.sequence for built in generated.sequences))


def without_class(generated: GeneratedWorld, construct: str) -> list[str]:
    classes = classes_of(generated)
    return [
        code
        for code in sorted(generated.world.plans)
        if not classes.get(code, frozenset()) & spread.USER_CLASSES[construct]
    ]


def billed_items(generated: GeneratedWorld) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    cases = [built.case for built in generated.tasks] + [
        case for built in generated.sequences for case in built.sessions
    ]
    for case in cases:
        lines = case.invoice["lines"]
        assert isinstance(lines, list)
        for line in lines:
            assert isinstance(line, dict)
            if isinstance(line["item_number"], str):
                found.setdefault(case.params.vendor_code, set()).add(line["item_number"])
    return found


def _tiered_numbers(plan: ContractPlan) -> set[str]:
    tables = [*plan.agreement.tier_tables, *(r.table for s in plan.schedules for r in s.rows if isinstance(r, TierRow))]
    return {item.item_number for table in tables for item in plan.catalog if table.covers(item)}


def price_rows(plan: ContractPlan) -> dict[str, tuple[str, int, PriceRow]]:
    """Each item's price row as (schedule letter, row number, row)."""
    return {
        row.item.item_number: (schedule.letter, number, row)
        for schedule in plan.schedules
        for number, row in enumerate(schedule.rows, start=1)
        if isinstance(row, PriceRow)
    }


def spread_held(reservations: dict[str, dict[str, str]], construct: str) -> dict[str, set[str]]:
    """The item numbers held for the construct, by vendor code."""
    found: dict[str, set[str]] = {}
    for code, held in reservations.items():
        for number, owner in held.items():
            if owner == OWNERS[construct]:
                found.setdefault(code, set()).add(number)
    return found


def changed_lines(plan: ContractPlan) -> set[str]:
    """Schedules a registered amendment or a draft restates, or whose lines or packs an amendment changes."""
    letters = {
        change.schedule_letter
        for amendment in plan.amendments
        for change in amendment.changes
        if isinstance(change, ScheduleReplacement | ItemPriceChange)
    }
    letters |= {
        decoy.replacement.schedule_letter
        for decoy in plan.decoys
        if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is not None
    }
    packed = {
        change.item
        for amendment in plan.amendments
        for change in amendment.changes
        if isinstance(change, PackSizeChange)
    }
    for schedule in plan.price_schedules:
        if any(isinstance(row, PriceRow) and row.item in packed for row in schedule.rows):
            letters.add(schedule.letter)
    return letters


# Target arithmetic and the construct tests --------------------------------------------------------------------


class TargetTests(unittest.TestCase):
    def test_the_target_is_the_share_with_the_class_rounded_half_up_to_a_whole_vendor(self) -> None:
        for with_class, carrying, without, expected in (
            (30, 18, 10, 6),  # 0.6 of 10
            (10, 1, 30, 3),  # 0.1 of 30
            (24, 8, 16, 5),  # 5.33 -> 5
            (8, 3, 12, 5),  # 4.5 -> 5 (half up)
            (4, 1, 6, 2),  # 1.5 -> 2 (half up)
            (40, 1, 10, 1),  # 0.25 -> 0, but never 0
        ):
            with self.subTest(with_class=with_class, carrying=carrying, without=without):
                shares = ConstructShares(LINES, with_class, carrying, without, 0)
                self.assertEqual(spread_target(shares), expected)

    def test_the_target_is_never_0_while_a_vendor_lacks_the_class_and_never_above_those_vendors(self) -> None:
        self.assertEqual(spread_target(ConstructShares(FURTHER, 10, 0, 30, 0)), 1)
        self.assertEqual(spread_target(ConstructShares(FURTHER, 0, 0, 40, 0)), 1)
        self.assertEqual(spread_target(ConstructShares(FURTHER, 40, 12, 0, 0)), 0)
        self.assertEqual(spread_target(ConstructShares(FURTHER, 2, 2, 3, 0)), 3)

    def test_the_shares_count_every_vendor_once_with_or_without_the_class(self) -> None:
        generated, _ = world(SEED)
        classes = classes_of(generated)
        for construct in spread.CONSTRUCTS:
            with self.subTest(construct=construct):
                shares = construct_shares(generated.world.plans, classes, construct)
                self.assertEqual(shares.with_class + shares.without_class, len(generated.world.plans))
                users = spread.USER_CLASSES[construct]
                hosting = [code for code in generated.world.plans if classes.get(code, frozenset()) & users]
                self.assertEqual(shares.with_class, len(hosting))

    def test_the_construct_tests_read_the_plan(self) -> None:
        generated, _ = world(SEED)
        plans = generated.world.plans
        lined = {code for code, plan in plans.items() if any(s.line_referenced for s in plan.price_schedules)}
        further = {code for code, plan in plans.items() if any(s.further_products for s in plan.price_schedules)}
        terms = {code for code, plan in plans.items() if plan.terms_schedules}
        self.assertEqual({code for code in plans if carries(plans[code], LINES)}, lined)
        self.assertEqual({code for code in plans if carries(plans[code], FURTHER)}, further)
        self.assertEqual({code for code in plans if carries(plans[code], TERMS)}, terms)
        self.assertTrue(lined and further and terms, "premise: the world holds every construct")
        goods_lines = {
            code for code, plan in plans.items() if any(not item.is_service for _, _, item in plan.line_references())
        }
        goods_further = {
            code
            for code, plan in plans.items()
            if any(set(s.further_products) & {i.item_number for i in plan.catalog} for s in plan.price_schedules)
        }
        self.assertEqual({code for code in plans if holds_goods(plans[code], LINES)}, goods_lines)
        self.assertEqual({code for code in plans if holds_goods(plans[code], FURTHER)}, goods_further)
        with self.assertRaises(ValueError):
            carries(plans[sorted(plans)[0]], "a construct of no kind")
        with self.assertRaises(ValueError):
            holds_goods(plans[sorted(plans)[0]], TERMS)
        # A construct that holds only a service item carries the construct but holds no goods.
        code = next(code for code in sorted(plans) if not carries(plans[code], LINES) and plans[code].services)
        plan = plans[code]
        service = plan.services[0]
        home = plan.schedule_of_item(service)
        row = price_rows(plan)[service.item_number][2]
        others = [r for r in home.rows if isinstance(r, PriceRow) and r != row]
        self.assertTrue(others, "premise: the service shares its schedule")
        own = SchedulePlan(spread._next_letter(plan), home.effective_from, (row,), line_referenced=True)
        left = replace(home, rows=tuple(r for r in home.rows if r != row))
        service_line = replace(
            plan,
            agreement=replace(plan.agreement, pricing_phrase="as_amended"),
            schedules=(*(left if s == home else s for s in plan.schedules), own),
        )
        self.assertTrue(carries(service_line, LINES))
        self.assertFalse(holds_goods(service_line, LINES))
        if not carries(plan, FURTHER):
            moved = replace(home, further_products=(service.item_number,))
            service_further = replace(plan, schedules=tuple(moved if s == home else s for s in plan.schedules))
            self.assertTrue(carries(service_further, FURTHER))
            self.assertFalse(holds_goods(service_further, FURTHER))
        shares = goods_shares(plans, classes_of(generated), LINES)
        self.assertEqual(shares.construct, f"{LINES}/goods")
        self.assertEqual(shares.with_carrying + shares.without_carrying, len(goods_lines))


# Which goods items a construct can take, and the placements on the plans the hook saw ----------------------------


def _expected_line_goods(plan: ContractPlan, claims: frozenset[str], held: dict[str, str]) -> set[str]:
    """line_goods, computed here from the rule: a free goods row in an unchanged schedule that keeps another price
    row, followed only by service rows no task holds or, without a tier claim, tier rows."""
    tiered, touched = _tiered_numbers(plan), changed_lines(plan)
    found = set()
    for schedule in plan.price_schedules:
        if schedule.line_referenced or schedule.further_products or schedule.letter in touched:
            continue
        if sum(isinstance(row, PriceRow) for row in schedule.rows) < 2:
            continue
        for index, row in enumerate(schedule.rows):
            if not isinstance(row, PriceRow) or row.item.is_service:
                continue
            if row.item.item_number in tiered or row.item.item_number in held:
                continue
            later = schedule.rows[index + 1 :]
            if all(
                (isinstance(other, TierRow) and TIER_TABLE not in claims)
                or (isinstance(other, PriceRow) and other.item.is_service and other.item.item_number not in held)
                for other in later
            ):
                found.add(row.item.item_number)
    return found


class PlacementTests(unittest.TestCase):
    """Which goods items each construct may take, and each placement on real contract plans."""

    def test_free_goods_are_the_untiered_goods_that_nothing_holds(self) -> None:
        state = captured(SEED)
        for code, plan in sorted(state.plans.items()):
            held = state.reservations[code]
            tiered = _tiered_numbers(plan)
            expected = {i.item_number for i in plan.catalog if i.item_number not in tiered | set(held)}
            with self.subTest(vendor=code):
                found = free_goods(plan, held)
                self.assertEqual({item.item_number for item in found}, expected)
                self.assertFalse([item for item in found if item.is_service])

    def test_line_goods_are_free_goods_rows_that_only_rows_no_case_bills_follow(self) -> None:
        state = captured(SEED)
        total = followed_by_service = 0
        for code, plan in sorted(state.plans.items()):
            claims, held = state.claims[code], state.unheld[code]
            found = line_goods(plan, claims, held)
            with self.subTest(vendor=code):
                self.assertEqual({item.item_number for item in found}, _expected_line_goods(plan, claims, held))
                self.assertEqual(len(found), len(set(found)))
            total += len(found)
            for item in found:
                schedule = plan.schedule_of_item(item)
                index = next(i for i, row in enumerate(schedule.rows) if isinstance(row, PriceRow) and row.item == item)
                followed_by_service += any(isinstance(row, PriceRow) for row in schedule.rows[index + 1 :])
        self.assertGreater(total, 0, "premise: some vendor has a goods row to line")
        self.assertGreater(followed_by_service, 0, "premise: a candidate row is followed by a free service row")

    def test_a_goods_row_before_a_row_a_case_may_bill_or_cite_is_not_lined(self) -> None:
        state = captured(SEED)
        code, plan, item, service = next(
            (code, plan, item, row.item)
            for code, plan in sorted(state.plans.items())
            for item in line_goods(plan, state.claims[code], state.unheld[code])
            for schedule in (plan.schedule_of_item(item),)
            for row in schedule.rows[schedule.rows.index(price_rows(plan)[item.item_number][2]) + 1 :]
            if isinstance(row, PriceRow) and row.item.is_service
        )
        held = state.unheld[code]
        self.assertIn(item, line_goods(plan, frozenset(), held), "premise")
        # A service row that a task holds (near miss N5 bills it) may not change its number.
        self.assertNotIn(item, line_goods(plan, frozenset(), {**held, service.item_number: "dev-001"}))
        # A goods row followed by another goods row is never lined.
        letter = plan.schedule_of_item(item).letter
        earlier = [
            row.item
            for row in plan.schedule(letter).rows
            if isinstance(row, PriceRow) and not row.item.is_service and row.item != item
        ]
        self.assertTrue(earlier, "premise: the schedule has another goods row before the item's")
        self.assertFalse(set(earlier) & set(line_goods(plan, frozenset(), held)))
        # A tier row after it may change its number only on a vendor whose tasks claim no tier table.
        home = plan.schedule(letter)
        anchor = next(other for other in earlier if other.item_number not in _tiered_numbers(plan))
        price = price_rows(plan)[anchor.item_number][2].unit_price_cents
        tiers = (Tier(1, price), Tier(100, price - 1))
        table = TierTable("item", anchor.item_number, anchor.base_uom, tiers, "calendar_year", "all_units", "received")
        tiered = replace(home, rows=(*home.rows, TierRow(table)))
        changed = replace(plan, schedules=tuple(tiered if s == home else s for s in plan.schedules))
        self.assertIn(item, line_goods(plan, frozenset({TIER_TABLE}), held))
        self.assertIn(item, line_goods(changed, frozenset(), held))
        self.assertNotIn(item, line_goods(changed, frozenset({TIER_TABLE}), held))

    def test_a_schedule_of_one_price_row_gives_no_line(self) -> None:
        state = captured(SEED)
        code, plan, item = next(
            (code, plan, item)
            for code, plan in sorted(state.plans.items())
            for item in line_goods(plan, state.claims[code], state.unheld[code])
        )
        held, home = state.unheld[code], plan.schedule_of_item(item)
        row = price_rows(plan)[item.item_number][2]
        alone = SchedulePlan(spread._next_letter(plan), home.effective_from, (row,))
        left = replace(home, rows=tuple(other for other in home.rows if other != row))
        single = replace(
            plan,
            agreement=replace(plan.agreement, pricing_phrase="as_amended"),
            schedules=(*(left if s == home else s for s in plan.schedules), alone),
        )
        self.assertNotIn(item, line_goods(single, state.claims[code], held))
        self.assertNotIn(alone.letter, dict(further_goods(single, state.claims[code], held)))
        self.assertEqual(
            {i.item_number for i in line_goods(single, state.claims[code], held)},
            _expected_line_goods(single, state.claims[code], held),
        )

    def test_the_line_referenced_schedule_takes_the_held_goods_row_under_the_next_letter(self) -> None:
        state = captured(SEED)
        placed = 0
        for code, plan in sorted(state.plans.items()):
            held = state.reservations[code]
            items = held_items(plan, held, LINES)
            if not items:
                continue
            [item] = items
            result = line_referenced_placement(plan, item, state.claims[code], held)
            assert result is not None
            placed += 1
            with self.subTest(vendor=code):
                self.assertFalse(item.is_service)
                [new] = [s for s in result.schedules if s.letter not in {old.letter for old in plan.schedules}]
                self.assertTrue(new.line_referenced)
                self.assertGreater(new.letter, max(s.letter for s in plan.schedules))
                [row] = new.rows
                assert isinstance(row, PriceRow)
                self.assertEqual(row.item, item)
                home = plan.schedule_of_item(item)
                self.assertEqual(new.effective_from, home.effective_from)
                self.assertEqual(result.agreement.pricing_phrase, "as_amended")
                self.assertEqual(
                    replace(result.agreement, pricing_phrase=plan.agreement.pricing_phrase), plan.agreement
                )
                self.assertEqual(result.line_of(new.letter, item), f"{new.letter}-1")
                # Every other row keeps its schedule and its terms; only rows of items no case bills follow the moved
                # row, and they alone move up one number.
                index = home.rows.index(row)
                before, after = price_rows(plan), price_rows(result)
                for number, (letter, position, kept) in before.items():
                    if number == item.item_number:
                        self.assertEqual(after[number], (new.letter, 1, kept))
                    elif letter == home.letter and position > index + 1:
                        self.assertTrue(kept.item.is_service and number not in held)
                        self.assertEqual(after[number], (letter, position - 1, kept))
                    else:
                        self.assertEqual(after[number], (letter, position, kept))
                later = home.rows[index + 1 :]
                self.assertTrue(all(isinstance(r, PriceRow | TierRow) for r in later))
                self.assertTrue(not any(isinstance(r, TierRow) for r in later) or TIER_TABLE not in state.claims[code])
                self.assertEqual(result.schedule(home.letter).rows, (*home.rows[:index], *later))
                self.assertEqual(result.amendments, plan.amendments)
                self.assertEqual(result.decoys, plan.decoys)
                # The new schedule takes the effective date of the schedule the row leaves, not the agreement's.
                later_start = replace(home, effective_from=plan.agreement.effective_from + timedelta(days=9))
                shifted = replace(plan, schedules=tuple(later_start if s == home else s for s in plan.schedules))
                moved = line_referenced_placement(shifted, item, state.claims[code], held)
                assert moved is not None
                self.assertEqual(moved.schedule(new.letter).effective_from, later_start.effective_from)
                # An item the vendor did not hold, or a row a case may cite after it, takes no line.
                other = next(
                    i for i in plan.catalog if i not in line_goods(plan, state.claims[code], state.unheld[code])
                )
                self.assertIsNone(line_referenced_placement(plan, other, state.claims[code], held))
        self.assertGreater(placed, 0, "premise: some vendor takes one")

    def test_a_changed_schedule_keeps_its_rows(self) -> None:
        state = captured(SEED)
        code, plan, item = next(
            (code, replace(plan, amendments=(), decoys=()), item)
            for code, plan in sorted(state.plans.items())
            for item in line_goods(plan, frozenset(), state.unheld[code])
        )
        held, home = state.unheld[code], plan.schedule_of_item(item)
        self.assertIn(item, line_goods(plan, frozenset(), held), "premise: the schedule can give")
        self.assertIn(home.letter, dict(further_goods(plan, frozenset(), held)), "premise")
        rows = tuple(row for row in home.rows if isinstance(row, PriceRow | TierRow))
        day = CALENDAR.tasks_start
        priced = tuple(row for row in home.rows if isinstance(row, PriceRow))
        other = next(row for row in priced if row.item != item)
        changes: dict[str, AmendmentChange] = {
            "restatement": ScheduleReplacement(home.letter, rows, True),
            "item price change": ItemPriceChange(
                home.letter, (replace(other, unit_price_cents=other.unit_price_cents - 1),)
            ),
            "pack-size change": PackSizeChange(other.item, PackSize("BX", 10)),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                changed = replace(plan, amendments=(AmendmentPlan(1, day, True, (change,)),))
                self.assertNotIn(item, line_goods(changed, frozenset(), held))
                self.assertNotIn(home.letter, dict(further_goods(changed, frozenset(), held)))
        # A draft decoy that restates the schedule counts as a restatement of it too.
        draft = DraftAmendmentDecoy(1, day, priced, False, ScheduleReplacement(home.letter, priced, True))
        if all(isinstance(row, PriceRow) for row in home.rows) and all(r.item in plan.catalog for r in priced):
            drafted = replace(plan, decoys=(draft,))
            self.assertTrue(spread._restated(drafted, home.letter))
            self.assertNotIn(item, line_goods(drafted, frozenset(), held))
        self.assertFalse(spread._restated(plan, home.letter))
        self.assertFalse(spread._touched(plan, home.letter))

    def test_further_products_moves_only_the_held_goods_and_keeps_every_row_number(self) -> None:
        state = captured(SEED)
        placed = strangers = 0
        for code, plan in sorted(state.plans.items()):
            claims, held = state.claims[code], state.reservations[code]
            items = held_items(plan, held, FURTHER)
            if not items:
                continue
            result = further_products_placement(plan, items, claims, held)
            assert result is not None
            placed += 1
            with self.subTest(vendor=code):
                self.assertTrue(FURTHER_ITEMS[0] <= len(items) <= FURTHER_ITEMS[1])
                self.assertFalse([item for item in items if item.is_service])
                [changed] = [s for s in result.schedules if s.further_products]
                self.assertEqual(set(changed.further_products), {item.item_number for item in items})
                original = plan.schedule(changed.letter)
                self.assertEqual(changed.rows, original.rows)
                self.assertEqual(original.further_products, ())
                self.assertFalse(original.line_referenced)
                self.assertNotIn(changed.letter, changed_lines(plan))
                priced = [row for row in changed.rows if isinstance(row, PriceRow)]
                self.assertLess(len(changed.further_products), len(priced), "Unit prices keeps a row")
                order = [row.item.item_number for row in priced if row.item.item_number in changed.further_products]
                self.assertEqual(list(changed.further_products), order)
                if TIER_TABLE in claims:
                    self.assertFalse(any(isinstance(row, TierRow) for row in changed.rows))
                self.assertEqual(replace(result, schedules=plan.schedules), plan)
                # Items of two schedules, an item the rule refuses, or every price row of the schedule: no section.
                stranger = next((i for i in plan.items if plan.schedule_of_item(i).letter != changed.letter), None)
                if stranger is not None:
                    strangers += 1
                    self.assertIsNone(further_products_placement(plan, (*items, stranger), claims, held))
                self.assertIsNone(further_products_placement(plan, (), claims, held))
        self.assertGreater(strangers, 0, "premise: a vendor with the section has another schedule")
        self.assertGreater(placed, 0, "premise: some vendor takes one")

    def test_further_products_keeps_a_price_row_in_unit_prices(self) -> None:
        state = captured(SEED)
        code, plan, schedule = next(
            (code, replace(plan, amendments=(), decoys=()), schedule)
            for code, plan in sorted(state.plans.items())
            for schedule in plan.price_schedules
            if not schedule.line_referenced
            and not schedule.further_products
            and TIER_TABLE not in state.claims[code]
            and len([r for r in schedule.rows if isinstance(r, PriceRow)]) >= 3
            and all(isinstance(r, PriceRow) and not r.item.is_service for r in schedule.rows)
            and not {r.item.item_number for r in schedule.rows if isinstance(r, PriceRow)} & _tiered_numbers(plan)
        )
        goods = tuple(row.item for row in schedule.rows if isinstance(row, PriceRow))
        self.assertEqual(dict(further_goods(plan, frozenset(), {}))[schedule.letter], goods)
        self.assertIsNone(further_products_placement(plan, goods, frozenset(), {}))
        result = further_products_placement(plan, goods[1:], frozenset(), {})
        assert result is not None
        self.assertEqual(result.schedule(schedule.letter).further_products, tuple(i.item_number for i in goods[1:]))
        self.assertIsNotNone(code)

    def test_further_products_refuses_a_schedule_whose_tier_rows_a_task_placed(self) -> None:
        state = captured(SEED)
        for code, plan in sorted(state.plans.items()):
            held = state.unheld[code]
            if TIER_TABLE in state.claims[code]:
                continue
            tiered = {s.letter for s in plan.price_schedules if any(isinstance(r, TierRow) for r in s.rows)}
            letters = set(dict(further_goods(plan, frozenset(), held))) & tiered
            if not letters:
                continue
            self.assertFalse(letters & set(dict(further_goods(plan, frozenset({TIER_TABLE}), held))))
            return
        self.fail("premise: a vendor without a tier claim has a schedule with a background tier row")

    def test_a_terms_schedule_kind_goes_only_to_a_vendor_no_case_of_which_claims_its_term(self) -> None:
        state = captured(SEED)
        with_tiers = 0
        for code, plan in sorted(state.plans.items()):
            claims = state.claims[code]
            full = len(plan.amendments) >= MAX_AMENDMENTS
            changes = [change for amendment in plan.amendments for change in amendment.changes]
            expected: tuple[str, ...] = ()
            if not plan.terms_schedules:
                pays = PAYMENT_TERMS not in claims and not any(isinstance(c, PaymentTermsChange) for c in changes)
                ships = CHARGE_TERMS not in claims and not any(isinstance(c, FreightTermsChange) for c in changes)
                expected = tuple(kind for kind, ok in (("payment", pays), ("freight", ships and not full)) if ok)
            with self.subTest(vendor=code):
                self.assertEqual(terms_kinds(plan, claims), expected)
            with_tiers += bool(expected) and bool(plan.agreement.tier_tables)
        self.assertGreater(with_tiers, 0, "premise: an agreement with a tier table can take a terms schedule (D74)")
        code, plan = next(
            (code, replace(plan, amendments=(), decoys=()))
            for code, plan in sorted(state.plans.items())
            if not plan.terms_schedules
        )
        self.assertEqual(terms_kinds(plan, frozenset()), ("payment", "freight"))
        self.assertEqual(terms_kinds(plan, frozenset({PAYMENT_TERMS})), ("freight",))
        self.assertEqual(terms_kinds(plan, frozenset({CHARGE_TERMS})), ("payment",))
        self.assertEqual(terms_kinds(plan, frozenset({PAYMENT_TERMS, CHARGE_TERMS})), ())
        day = CALENDAR.tasks_start
        payment = AmendmentPlan(1, day, True, (PaymentTermsChange(plan.agreement.payment, by_reference=True),))
        freight = AmendmentPlan(1, day, True, (FreightTermsChange(plan.agreement.freight, by_reference=True),))
        self.assertEqual(terms_kinds(replace(plan, amendments=(payment,)), frozenset()), ("freight",))
        self.assertEqual(terms_kinds(replace(plan, amendments=(freight,)), frozenset()), ("payment",))
        # A freight-terms schedule is restated, so it needs room for one more amendment; a payment-terms one does not.
        three = tuple(replace(payment, number=number) for number in range(1, MAX_AMENDMENTS + 1))
        self.assertEqual(terms_kinds(replace(plan, amendments=three), frozenset()), ())
        three = tuple(
            AmendmentPlan(number, day, True, (PaymentTermsChange(plan.agreement.payment, by_reference=True),))
            if number == 1
            else AmendmentPlan(number, day, False, (FreightTermsChange(plan.agreement.freight, by_reference=True),))
            for number in range(1, MAX_AMENDMENTS + 1)
        )
        self.assertEqual(terms_kinds(replace(plan, amendments=three[1:]), frozenset()), ("payment",))
        placed = terms_schedule_placement(plan, "freight", CALENDAR, Stream(1, "t"))
        self.assertEqual(terms_kinds(placed, frozenset()), ())
        self.assertEqual(spread.RESTATED_KINDS, frozenset({"freight"}))

    def test_a_terms_schedule_states_the_agreements_terms_and_a_freight_one_is_restated_by_reference(self) -> None:
        state = captured(SEED)
        plan = next(plan for code, plan in sorted(state.plans.items()) if terms_kinds(plan, state.claims[code]))
        row = next(
            row for s in plan.schedules for row in s.rows if isinstance(row, PriceRow) and row.item in plan.catalog
        )
        taken = {a.number for a in plan.amendments} | {
            d.number for d in plan.decoys if isinstance(d, DraftAmendmentDecoy)
        }
        # A draft decoy under the lowest free number: the restatement takes the next number free of both.
        lowest = min(n for n in range(1, 10) if n not in taken)
        draft = DraftAmendmentDecoy(lowest, CALENDAR.tasks_start, (row,), False)
        plan = replace(plan, decoys=(*plan.decoys, draft))
        taken.add(lowest)
        for kind in ("payment", "freight"):
            for index in range(20):
                with self.subTest(kind=kind, draw=index):
                    result = terms_schedule_placement(plan, kind, CALENDAR, Stream(SEED, f"test/{kind}/{index}"))
                    [schedule] = result.terms_schedules
                    self.assertGreater(schedule.letter, max(s.letter for s in plan.schedules))
                    self.assertEqual(schedule.effective_from, plan.agreement.effective_from)
                    expected = (
                        PaymentTermsRow(plan.agreement.payment)
                        if kind == "payment"
                        else FreightTermsRow(plan.agreement.freight)
                    )
                    self.assertEqual(schedule.rows, (expected,))
                    self.assertEqual(result.agreement, plan.agreement)
                    self.assertEqual(result.decoys, plan.decoys)
                    if kind == "payment":
                        # Not restated: a restated payment-terms schedule stays C07-d's construct (D73).
                        self.assertEqual(result.amendments, plan.amendments)
                        continue
                    self.assertEqual(result.amendments[: len(plan.amendments)], plan.amendments)
                    [amendment] = [a for a in result.amendments if a not in plan.amendments]
                    self.assertNotIn(amendment.number, taken)
                    self.assertEqual(amendment.number, min(n for n in range(1, 10) if n not in taken))
                    self.assertTrue(amendment.countersigned)
                    self.assertTrue(CALENDAR.tasks_start <= amendment.effective_from <= CALENDAR.tasks_end)
                    self.assertEqual(amendment.changes, (ScheduleReplacement(schedule.letter, (expected,), True),))


# Pointer vendors (ruling D72) ---------------------------------------------------------------------------------


class PointerTests(unittest.TestCase):
    def test_a_task_reaches_its_clause_through_a_pointer_in_c05_c10_b_and_when_multi_hop(self) -> None:
        state = captured(SEED)
        task = next(task for task in state.tasks if task.class_id == "C02")
        cases = (
            ({"class_id": "C05", "variant": "C05-c", "hop": "multi"}, True),
            ({"class_id": "C05", "variant": "C05-a", "hop": None}, True),
            ({"class_id": "C10", "variant": "C10-b", "hop": None}, True),
            ({"class_id": "C10", "variant": "C10-a", "hop": "single"}, False),
            ({"class_id": "C04", "variant": "C04-a", "hop": "multi"}, True),
            ({"class_id": "C04", "variant": "C04-a", "hop": "single"}, False),
            ({"class_id": "C04", "variant": "C04-b", "hop": None, "constraints": {"hop": "multi"}}, True),
            ({"class_id": "C04", "variant": "C04-b", "hop": None, "constraints": {"hop": "single"}}, False),
            ({"class_id": "C02", "variant": "C02-a", "hop": "single"}, False),
        )
        for fields, expected in cases:
            with self.subTest(**{key: str(value) for key, value in fields.items()}):
                self.assertEqual(reaches_through_pointer(replace(task, **fields)), expected)

    def test_pointer_vendors_host_a_pointer_task_or_carry_a_class_line(self) -> None:
        state = captured(SEED)
        classes = vendor_classes(state.tasks, state.sequences)
        found = pointer_vendors(state.plans, classes, state.tasks)
        hosts = {task.vendor_code for task in state.tasks if reaches_through_pointer(task)}
        lined = {
            code
            for code, plan in state.plans.items()
            if classes.get(code, frozenset()) & spread.USER_CLASSES[LINES] and carries(plan, LINES)
        }
        self.assertEqual(found, frozenset(hosts | lined))
        c05 = {task.vendor_code for task in state.tasks if task.class_id == "C05"}
        multi_c04 = {task.vendor_code for task in state.tasks if task.class_id == "C04" and task.hop == "multi"}
        c10b = {task.vendor_code for task in state.tasks if task.variant == "C10-b"}
        self.assertTrue(c05 and multi_c04 and c10b, "premise: the world hosts every pointer class")
        self.assertTrue(c05 | multi_c04 | c10b <= found)
        single_c04 = {task.vendor_code for task in state.tasks if task.class_id == "C04" and task.hop == "single"}
        self.assertTrue(single_c04 - found, "premise: a single-hop C04 vendor is no pointer vendor")
        # A class line-referenced schedule alone makes a pointer vendor (Section 4.2's pointer), whatever the tasks.
        self.assertEqual(pointer_vendors(state.plans, classes, ()), frozenset(lined))
        self.assertTrue(lined, "premise: class lines exist")


# The reservation (rulings D73 and D74) ------------------------------------------------------------------------


class ReservationTests(unittest.TestCase):
    def test_the_reservation_holds_goods_on_vendors_without_the_classes_up_to_each_target(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            state = captured(seed)
            classes = vendor_classes(state.tasks, state.sequences)
            taken: set[str] = set()
            for construct in GOODS_CONSTRUCTS:
                held = spread_held(state.reservations, construct)
                shares = construct_shares(state.plans, classes, construct)
                with self.subTest(seed=seed, construct=construct):
                    self.assertEqual(len(held), spread_target(shares) - shares.without_carrying)
                    for code, numbers in held.items():
                        plan, before = state.plans[code], state.unheld[code]
                        self.assertFalse(classes.get(code, frozenset()) & spread.USER_CLASSES[construct])
                        self.assertFalse(carries(plan, construct))
                        self.assertNotIn(code, taken, "a vendor holds items for one construct")
                        taken.add(code)
                        free = {item.item_number for item in free_goods(plan, before)}
                        self.assertTrue(numbers <= free, "untiered goods that no task held")
                        self.assertGreaterEqual(len(free_goods(plan, state.reservations[code])), MIN_FREE_GOODS)
                        if construct == LINES:
                            [number] = numbers
                            lined = {i.item_number for i in line_goods(plan, state.claims[code], before)}
                            self.assertIn(number, lined)
                        else:
                            self.assertTrue(FURTHER_ITEMS[0] <= len(numbers) <= FURTHER_ITEMS[1])
                            options = further_goods(plan, state.claims[code], before)
                            self.assertTrue(
                                any(numbers <= {i.item_number for i in items} for _, items in options), numbers
                            )
            # The tasks' and sequences' reservations are untouched.
            for code, held_now in state.reservations.items():
                with self.subTest(seed=seed, vendor=code):
                    kept = {n: o for n, o in held_now.items() if o not in OWNERS.values()}
                    self.assertEqual(kept, state.unheld[code])

    def test_a_vendor_that_would_keep_too_few_free_goods_holds_nothing(self) -> None:
        state = captured(SEED)
        generated, _ = world(SEED)

        def held_with(floor: int) -> dict[str, dict[str, str]]:
            build = replace(
                generated.world,
                plans=dict(state.plans),
                claims=state.claims,
                reservations={code: dict(held) for code, held in state.unheld.items()},
            )
            with mock.patch.object(spread, "MIN_FREE_GOODS", floor):
                reserve_spread_items(
                    build, state.tasks, state.sequences, Stream(state.master_seed, spread.RESERVATION_STREAM)
                )
            return {code: dict(held) for code, held in build.reservations.items()}

        self.assertEqual(held_with(MIN_FREE_GOODS), state.reservations)
        self.assertEqual(held_with(100), state.unheld)
        # Under any floor, a vendor that holds items keeps at least that many free goods.
        holding = 0
        for floor in range(3, 13):
            result = held_with(floor)
            for code, held in result.items():
                if held != state.unheld[code]:
                    holding += 1
                    with self.subTest(floor=floor, vendor=code):
                        self.assertGreaterEqual(len(free_goods(state.plans[code], held)), floor)
        self.assertGreater(holding, 0, "premise: some floor lets vendors hold items")
        # With the floor at the least free count of a vendor that held items, that vendor holds none.
        holders = {code for construct in GOODS_CONSTRUCTS for code in spread_held(state.reservations, construct)}
        least = min(len(free_goods(state.plans[code], state.unheld[code])) for code in holders)
        tight = held_with(least)
        for code in holders:
            if len(free_goods(state.plans[code], state.unheld[code])) == least:
                self.assertEqual(tight[code], state.unheld[code], code)

    def test_the_reservation_is_a_pure_function_of_its_inputs(self) -> None:
        state = captured(SEED)
        generated, _ = world(SEED)
        # The plans did not change between the reservation and the hook, so the captured plans are its inputs.
        results = []
        for _ in range(2):
            build = replace(
                generated.world,
                plans=dict(state.plans),
                claims=state.claims,
                reservations={code: dict(held) for code, held in state.unheld.items()},
            )
            reserve_spread_items(
                build, state.tasks, state.sequences, Stream(state.master_seed, spread.RESERVATION_STREAM)
            )
            results.append({code: dict(held) for code, held in build.reservations.items()})
            self.assertEqual(build.plans, state.plans, "the reservation changes no plan")
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], state.reservations)

    def test_no_case_order_conversion_or_credit_memo_uses_a_held_item(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            numbers = {
                number
                for construct in GOODS_CONSTRUCTS
                for held in spread_held(generated.world.reservations, construct).values()
                for number in held
            }
            self.assertTrue(numbers, "premise: the world holds items")
            ids: set[str] = set()
            for row in generated.rows:
                record = row.to_row()
                if row.table == "erp.items" and record["item_number"] in numbers:
                    ids.add(str(record["item_id"]))
            self.assertEqual(len(ids), len(numbers))
            billed = set().union(*billed_items(generated).values())
            named = 0
            with self.subTest(seed=seed):
                self.assertFalse(numbers & billed)
                for row in generated.rows:
                    if row.table in {"erp.items", "erp.vendor_items"} or row.table.startswith("kb."):
                        continue
                    record = row.to_row()
                    values = {
                        str(record[key]) for key in ("item_id", "item_number", "buyer_item_number") if key in record
                    }
                    named += bool(values)
                    self.assertFalse(values & (ids | numbers), f"{row.table} names a held item")
            self.assertGreater(named, 0, "premise: the rows name items")

    def test_a_build_with_the_hook_off_holds_the_same_items_in_their_schedules(self) -> None:
        hooked, _ = world(SEED)
        base, _ = world(SEED, hook=False)
        for construct in GOODS_CONSTRUCTS:
            held = spread_held(hooked.world.reservations, construct)
            with self.subTest(construct=construct):
                self.assertTrue(held, "premise: items are held")
                self.assertEqual(spread_held(base.world.reservations, construct), held)
                for code, numbers in held.items():
                    plan = base.world.plans[code]
                    for number in numbers:
                        schedule = plan.schedule_of_item(next(i for i in plan.catalog if i.item_number == number))
                        self.assertFalse(schedule.line_referenced)
                        self.assertNotIn(number, schedule.further_products)


# Complete worlds --------------------------------------------------------------------------------------------------


def governing_amendments(generated: GeneratedWorld, code: str, day: date) -> list[str]:
    """The labels of the registered amendments of a vendor that govern on a day (registry fields, SPEC 3.4.3)."""
    corpus = generated.corpus
    return sorted(
        document.label
        for document in corpus.governing_documents(code, day)
        if document.doc_kind == "amendment" and document.document_id in corpus.registry
    )


class CompleteWorldTests(unittest.TestCase):
    """Two complete worlds: one whose C01 tasks include near miss N2, one without N2."""

    def test_the_shares_lie_within_the_margin_and_the_share_without_the_class_is_never_0(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            classes = classes_of(generated)
            for construct in spread.CONSTRUCTS:
                with self.subTest(seed=seed, construct=construct):
                    shares = construct_shares(generated.world.plans, classes, construct)
                    assert shares.share_with is not None and shares.share_without is not None
                    self.assertGreater(shares.without_carrying, 0)
                    self.assertLessEqual(abs(shares.share_with - shares.share_without), SHARE_MARGIN)
                    self.assertEqual(shares.without_carrying, spread_target(replace(shares, without_carrying=0)))

    def test_the_goods_shares_lie_within_the_margin_with_and_without_the_classes(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            classes = classes_of(generated)
            for construct in GOODS_CONSTRUCTS:
                with self.subTest(seed=seed, construct=construct):
                    shares = goods_shares(generated.world.plans, classes, construct)
                    assert shares.share_with is not None and shares.share_without is not None
                    self.assertGreater(shares.without_carrying, 0)
                    self.assertLessEqual(abs(shares.share_with - shares.share_without), SHARE_MARGIN)
            lines = goods_shares(generated.world.plans, classes, LINES)
            self.assertGreater(lines.with_carrying, 0, "premise: class lines define goods")

    def test_spread_constructs_hold_goods_only(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            for construct in GOODS_CONSTRUCTS:
                for code in without_class(generated, construct):
                    plan = generated.world.plans[code]
                    if not carries(plan, construct):
                        continue
                    _, _, items = spread.spread_documents(generated, code, construct)
                    numbers = {
                        item.item_number for item in held_items(plan, generated.world.reservations[code], construct)
                    }
                    with self.subTest(seed=seed, construct=construct, vendor=code):
                        self.assertTrue(items)
                        self.assertEqual(items, numbers, "a spread construct holds exactly the held goods items")
                        self.assertFalse(items & {item.item_number for item in plan.services})
                        self.assertFalse(items & _tiered_numbers(plan))
            # No vendor's Section 4.2 defines a service line, and no "Further products" section holds a service item.
            for code, plan in generated.world.plans.items():
                with self.subTest(seed=seed, vendor=code):
                    self.assertFalse([item for _, _, item in plan.line_references() if item.is_service])
                    services = {item.item_number for item in plan.services}
                    self.assertFalse([s for s in plan.price_schedules if set(s.further_products) & services])

    def test_exactly_one_registered_amendment_of_a_c05_vendor_governs_on_each_c05_invoice_date(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            checked = 0
            for built in generated.tasks:
                if built.task.class_id != "C05":
                    continue
                checked += 1
                day = built.case.facts.invoice_date
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertEqual(len(governing_amendments(generated, built.task.vendor_code, day)), 1)
            self.assertEqual(checked, 10, "premise: a complete world holds the 10 C05 tasks")

    def test_no_vendor_holds_more_than_three_registered_amendments(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            corpus = generated.corpus
            counts: dict[str, int] = {}
            for document in corpus.documents:
                if document.doc_kind == "amendment" and document.document_id in corpus.registry:
                    code = corpus.vendor_code_of(document.document_id)
                    assert code is not None
                    counts[code] = counts.get(code, 0) + 1
            with self.subTest(seed=seed):
                self.assertLessEqual(max(counts.values()), MAX_AMENDMENTS)
                self.assertEqual(max(counts.values()), MAX_AMENDMENTS, "premise: some vendor holds 3")

    def test_no_c05_vendor_carries_a_spread_terms_schedule_and_no_pointer_vendor_a_restated_one(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, state = world(seed)
            assert state is not None
            classes = classes_of(generated)
            tasks = [built.task for built in generated.tasks]
            pointers = pointer_vendors(generated.world.plans, classes, tasks)
            self.assertEqual(pointers, pointer_vendors(state.plans, classes, state.tasks), "the hook adds none")
            c05 = {task.vendor_code for task in tasks if task.class_id == "C05"}
            spread_terms = [
                code for code in without_class(generated, TERMS) if carries(generated.world.plans[code], TERMS)
            ]
            with self.subTest(seed=seed):
                self.assertTrue(spread_terms, "premise: spread terms schedules exist")
                self.assertFalse(set(spread_terms) & c05)
                for code in set(spread_terms) & pointers:
                    plan = generated.world.plans[code]
                    self.assertIsNone(plan.freight_terms_schedule)
                    self.assertEqual(plan.amendments, state.plans[code].amendments, "no amendment is added")

    def test_allowed_terms_kinds_follow_ruling_d72(self) -> None:
        state = captured(SEED)
        code, plan = next(
            (code, replace(plan, amendments=(), decoys=()))
            for code, plan in sorted(state.plans.items())
            if not plan.terms_schedules
        )
        self.assertEqual(terms_kinds(plan, frozenset()), ("payment", "freight"), "premise")
        self.assertEqual(allowed_terms_kinds(plan, frozenset(), hosts_c05=False, pointer=False), ("payment", "freight"))
        self.assertEqual(allowed_terms_kinds(plan, frozenset(), hosts_c05=False, pointer=True), ("payment",))
        self.assertEqual(allowed_terms_kinds(plan, frozenset(), hosts_c05=True, pointer=True), ())
        self.assertEqual(allowed_terms_kinds(plan, frozenset(), hosts_c05=True, pointer=False), ())
        self.assertEqual(allowed_terms_kinds(plan, frozenset({PAYMENT_TERMS}), hosts_c05=False, pointer=True), ())
        self.assertIsNotNone(code)

    def test_spread_terms_schedules_split_payment_and_freight_as_the_class_terms_schedules_do(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            classes = classes_of(generated)
            users = spread.USER_CLASSES[TERMS]
            counts = {(True, "payment"): 0, (True, "freight"): 0, (False, "payment"): 0, (False, "freight"): 0}
            for code, plan in generated.world.plans.items():
                hosts = bool(classes.get(code, frozenset()) & users)
                counts[(hosts, "payment")] += plan.payment_terms_schedule is not None
                counts[(hosts, "freight")] += plan.freight_terms_schedule is not None
            users_payment, users_all = counts[(True, "payment")], counts[(True, "payment")] + counts[(True, "freight")]
            spread_all = counts[(False, "payment")] + counts[(False, "freight")]
            with self.subTest(seed=seed):
                self.assertGreater(users_payment, 0, "premise: a C07-d task places a payment-terms schedule")
                expected = (2 * users_payment * spread_all + users_all) // (2 * users_all)
                self.assertEqual(counts[(False, "payment")], expected)

    def test_without_near_miss_n2_one_vendor_still_carries_further_products(self) -> None:
        generated, _ = world(SEED_WITHOUT_N2)
        shares = construct_shares(generated.world.plans, classes_of(generated), FURTHER)
        self.assertEqual(shares.with_carrying, 0, "premise: no vendor with C01 carries the section")
        self.assertEqual(shares.without_carrying, 1)

    def test_the_hook_changes_only_vendors_without_the_class_and_only_by_its_constructs(self) -> None:
        generated, state = world(SEED)
        assert state is not None
        classes = classes_of(generated)
        for code in sorted(generated.world.plans):
            before = state.plans[code]
            after = generated.world.plans[code]
            spread_here = {
                construct
                for construct in spread.CONSTRUCTS
                if carries(after, construct) and not carries(before, construct)
            }
            with self.subTest(vendor=code):
                for construct in spread_here:
                    self.assertFalse(classes.get(code, frozenset()) & spread.USER_CLASSES[construct])
                self.assertEqual(after.party, before.party)
                self.assertEqual(after.catalog, before.catalog)
                self.assertEqual(after.services, before.services)
                if not spread_here:
                    self.assertEqual(replace(after, decoys=()), replace(before, decoys=()))

    def test_no_case_bills_an_item_a_spread_construct_holds_or_cites_a_section_in_one(self) -> None:
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            billed = billed_items(generated)
            cases = [built.case for built in generated.tasks]
            cases += [case for built in generated.sequences for case in built.sessions]
            for construct in spread.CONSTRUCTS:
                for code in without_class(generated, construct):
                    if not carries(generated.world.plans[code], construct):
                        continue
                    documents, sections, items = spread.spread_documents(generated, code, construct)
                    with self.subTest(seed=seed, construct=construct, vendor=code):
                        self.assertTrue(documents or sections)
                        self.assertFalse(items & billed.get(code, set()))
                        for case in cases:
                            if case.params.vendor_code != code:
                                continue
                            for need in case.evaluation.needs:
                                self.assertNotIn(need.section.document_id, documents)
                                self.assertNotIn(need.section.section_id, sections)
            self.assertEqual(spread_problems(generated), [])

    def test_section_4_2_alone_names_the_goods_item_of_a_spread_line(self) -> None:
        generated, _ = world(SEED)
        corpus = generated.corpus
        checked = 0
        for code in without_class(generated, LINES):
            plan = generated.world.plans[code]
            for schedule in plan.price_schedules:
                if not schedule.line_referenced:
                    continue
                for reference, item in plan.lines(schedule):
                    checked += 1
                    naming = {
                        (corpus.document(section.document_id).label, section.section_number)
                        for section in corpus.sections
                        if corpus.vendor_code_of(section.document_id) == code
                        and section.document_id in corpus.registry
                        and (item.item_number in section.body or item.vendor_part_number in section.body)
                    }
                    with self.subTest(vendor=code, line=reference):
                        self.assertFalse(item.is_service)
                        self.assertEqual(naming, {("Master Agreement", "4.2")})
                        statement = corpus.term_in_force(code, Term("price", item.item_number), CALENDAR.tasks_start)
                        assert statement is not None
                        self.assertEqual(statement.document.label, schedule_label(schedule.letter))
                        self.assertIn(reference, statement.section.body)
                        self.assertNotIn(item.item_number, statement.section.body)
                        self.assertNotIn(item.vendor_part_number, statement.section.body)
        self.assertGreater(checked, 0, "premise: a vendor without the classes carries a spread line")

    def test_a_spread_freight_terms_schedule_is_restated_by_reference_and_no_replacement_section_is_tagged(
        self,
    ) -> None:
        generated, _ = world(SEED)
        corpus = generated.corpus
        restated = unrestated = 0
        for code in without_class(generated, TERMS):
            plan = generated.world.plans[code]
            for schedule in plan.terms_schedules:
                restating = [
                    a
                    for a in plan.amendments
                    if any(
                        isinstance(c, ScheduleReplacement) and c.schedule_letter == schedule.letter for c in a.changes
                    )
                ]
                pointer = "8.2" if isinstance(schedule.rows[0], PaymentTermsRow) else "6"
                agreement = corpus.document_by_label(code, "Master Agreement")
                body = corpus.section_by_number(agreement.document_id, pointer).body
                self.assertIn(f"Schedule {schedule.letter} as amended", body)
                if isinstance(schedule.rows[0], PaymentTermsRow):
                    unrestated += 1
                    self.assertEqual(restating, [])
                    continue
                [amendment] = restating
                restated += 1
                with self.subTest(vendor=code, schedule=schedule.letter):
                    [change] = amendment.changes
                    assert isinstance(change, ScheduleReplacement)
                    self.assertTrue(change.by_reference)
                    self.assertEqual(change.rows, schedule.rows)
                    document = corpus.document_by_label(code, amendment_label(amendment.number))
                    # Both by-reference wordings list the row by its number ("Row 1: "); the in-full ones do not.
                    self.assertIn("\nRow 1: ", document.full_text)
                    self.assertTrue(amendment.countersigned)
                    self.assertTrue(CALENDAR.tasks_start <= amendment.effective_from <= CALENDAR.tasks_end)
        self.assertGreater(restated, 0, "premise: a vendor without the classes carries a spread freight-terms schedule")
        self.assertGreater(
            unrestated, 0, "premise: a vendor without the classes carries a spread payment-terms schedule"
        )
        manifest = corpus.manifest()
        search_tags = manifest["search_tags"]
        assert isinstance(search_tags, dict) and isinstance(search_tags["sections"], list)
        tagged = set()
        for entry in search_tags["sections"]:
            assert isinstance(entry, dict)
            if entry["groups"]:
                tagged.add((entry["document_id"], entry["section_number"]))
        replacements = [section for section in corpus.sections if section.heading.startswith("Replacement of")]
        self.assertTrue(replacements, "premise: the world holds restatements")
        for section in replacements:
            with self.subTest(document=section.document_id, section=section.section_number):
                self.assertNotIn((section.document_id, section.section_number), tagged)

    def test_the_gold_equals_the_gold_without_the_hook_but_the_hash_of_a_document_it_rewrote(self) -> None:
        hooked, _ = world(SEED)
        base, _ = world(SEED, hook=False)
        self.assertEqual(hooked.attempt, base.attempt, "premise: both worlds build from the same attempt seed")
        # Stage I's distractors (evals/world/distractors.py) copy the registered text as the spread hook left it,
        # so the two worlds hold other stage I documents (unregistered, governing nothing). Every other document
        # of the world without the hook is in the world with it, under the same id.
        staged_before = {document.document_id for _, _, document in stage_i_documents(base)}
        staged_after = {document.document_id for _, _, document in stage_i_documents(hooked)}
        self.assertTrue(staged_before and staged_after, "premise: stage I wrote documents in both worlds")
        self.assertFalse(staged_before & set(base.corpus.registry), "a stage I document is never registered")
        self.assertFalse(staged_after & set(hooked.corpus.registry), "a stage I document is never registered")
        before = {d.document_id: d.version_hash for d in base.corpus.documents if d.document_id not in staged_before}
        after = {d.document_id: d.version_hash for d in hooked.corpus.documents if d.document_id not in staged_after}
        self.assertTrue(set(before) <= set(after), "the hook removes no document")
        rewritten = {doc for doc in after if before.get(doc) != after[doc]}
        placeholders = {before[doc]: doc for doc in rewritten if doc in before}
        placeholders |= {after[doc]: doc for doc in rewritten}
        self.assertTrue(rewritten, "premise: the hook rewrote documents")
        cited_rewritten = 0
        for built, other in zip(hooked.tasks, base.tasks, strict=True):
            left = emit.gold_document(hooked, built.case, built.task.class_id, built.task.variant, built.task.near_miss)
            right = emit.gold_document(base, other.case, other.task.class_id, other.task.variant, other.task.near_miss)
            cited_rewritten += left != right
            with self.subTest(task=built.task.task_id):
                self.assertEqual(normalized(left, placeholders), normalized(right, placeholders))
                self.assertEqual(emit.metadata_document(hooked, built), emit.metadata_document(base, other))
        for sequence, twin in zip(hooked.sequences, base.sequences, strict=True):
            for number in (1, 2):
                with self.subTest(sequence=sequence.sequence.sequence_id, session=number):
                    left = emit.session_gold_document(hooked, sequence, number)
                    right = emit.session_gold_document(base, twin, number)
                    self.assertEqual(normalized(left, placeholders), normalized(right, placeholders))
        self.assertGreater(cited_rewritten, 0, "premise: some task cites another section of a rewritten document")

    def test_every_need_keeps_its_section_its_pointers_and_the_terms_its_section_states_for_billed_items(self) -> None:
        hooked, _ = world(SEED)
        base, _ = world(SEED, hook=False)
        cases = zip(
            [b.case for b in hooked.tasks] + [c for b in hooked.sequences for c in b.sessions],
            [b.case for b in base.tasks] + [c for b in base.sequences for c in b.sessions],
            strict=True,
        )
        changed_text = 0
        for left, right in cases:
            with self.subTest(case=left.label):
                self.assertEqual(left.evaluation.round_count, right.evaluation.round_count)
                self.assertEqual(left.evaluation.hop_class, right.evaluation.hop_class)
            billed = {line["item_number"] for line in left.invoice["lines"] if isinstance(line, dict)}  # type: ignore[union-attr]
            code = left.params.vendor_code
            for mine, theirs in zip(left.evaluation.needs, right.evaluation.needs, strict=True):
                with self.subTest(case=left.label, need=mine.need_id):
                    self.assertEqual(
                        (mine.section.section_id, mine.section.section_number, mine.section.heading, mine.pointers),
                        (
                            theirs.section.section_id,
                            theirs.section.section_number,
                            theirs.section.heading,
                            theirs.pointers,
                        ),
                    )
                    self.assertEqual(mine.term, theirs.term)
                    if mine.term is not None and theirs.term is not None:
                        day = left.facts.invoice_date
                        statement = hooked.corpus.term_in_force(code, mine.term, day)
                        other = base.corpus.term_in_force(right.params.vendor_code, theirs.term, day)
                        assert statement is not None and other is not None
                        self.assertEqual(statement.value, other.value)
                        self.assertEqual(statement.section.section_id, other.section.section_id)
                    # D74: a cited section's text may change only where it still states the same terms for every
                    # item the case bills.
                    changed_text += mine.section.body != theirs.section.body
                    for term in hooked.corpus.terms_of(mine.section):
                        if term.item_number is not None and term.item_number not in billed:
                            continue
                        stated = [
                            (s.section.section_id, s.value)
                            for s in hooked.corpus.statements(code, term)
                            if s.section.section_id == mine.section.section_id
                        ]
                        twin = [
                            (s.section.section_id, s.value)
                            for s in base.corpus.statements(code, term)
                            if s.section.section_id == theirs.section.section_id
                        ]
                        self.assertEqual(stated, twin)
        self.assertGreater(changed_text, 0, "premise: the hook changed the text of a cited section")

    def test_the_hook_is_a_pure_function_of_its_inputs(self) -> None:
        state = captured(SEED)
        generated, _ = world(SEED)

        def run() -> dict[str, ContractPlan]:
            build = replace(
                generated.world,
                plans=dict(state.plans),
                claims=state.claims,
                reservations={code: dict(held) for code, held in state.reservations.items()},
            )
            spread.spread_constructs(
                build, generated.plan, state.tasks, state.sequences, Stream(state.master_seed, spread.SPREAD_STREAM)
            )
            self.assertEqual(build.reservations, state.reservations, "the hook holds nothing")
            return build.plans

        first, second = run(), run()
        self.assertEqual(first, second)
        # The build's plans differ from the hook's only by the decoys that price_draft_decoys priced afterwards.
        for code, plan in generated.world.plans.items():
            with self.subTest(vendor=code):
                self.assertEqual(replace(first[code], decoys=plan.decoys), plan)
        # A held item that cannot be placed stops the hook.
        code = next(
            code
            for code in sorted(state.reservations)
            if held_items(state.plans[code], state.reservations[code], LINES)
        )
        [item] = held_items(state.plans[code], state.reservations[code], LINES)
        broken = dict(state.plans)
        home = broken[code].schedule_of_item(item)
        broken[code] = replace(
            broken[code],
            schedules=tuple(replace(s, line_referenced=True) if s == home else s for s in broken[code].schedules),
        )
        build = replace(generated.world, plans=broken, claims=state.claims, reservations=state.reservations)
        with self.assertRaisesRegex(ScenarioError, f"cannot line its held item {item.item_number}"):
            spread.spread_constructs(
                build, generated.plan, state.tasks, state.sequences, Stream(state.master_seed, spread.SPREAD_STREAM)
            )


# No outside facts in a spread construct (SPEC 5.3 F4, 3.4.3 Freight and tax; ruling D50, which names stage I) ----


# The two billable freight forms of D50, exactly (a spread terms schedule restates the agreement's freight terms; no
# spread construct states tax).
BILLABLE_FREIGHT_FORMS = (
    "Freight is billable as a separate invoice line.",
    "The Supplier may invoice freight as a separate line.",
)
# Words that make a term's application depend on a fact the world does not hold (D50: "required by law", "at cost",
# "the cost of", "market", "prevailing", "reasonable", "customary", a rate not stated in the world), read once item,
# vendor and company names are taken out.
OUTSIDE_FACT = re.compile(
    r"\b(?:laws?|legal(?:ly)?|statut\w*|regulat\w*|at cost|costs? of|market\w*|prevailing|reasonabl[ey]"
    r"|customar(?:y|ily)|applicable|notice|going rates?|current rates?|usual rates?|tax rates?|rates? of tax"
    r"|rates? the|at the rate)\b",
    re.IGNORECASE,
)
# A billable charge sentence of any wording: "... billable as a separate ..." or "may invoice ... separate line".
BILLABLE_SENTENCE = re.compile(
    r"[^.\n]*(?:\bbillable as a separate\b|\bmay invoice\b[^.\n]*\bseparate line\b)[^.\n]*\."
)


class OutsideFactTests(unittest.TestCase):
    def test_spread_construct_text_needs_no_outside_fact_and_billable_freight_takes_a_d50_form(self) -> None:
        """Every section of a spread construct, and every agreement section the hook made a pointer, reads alone.

        The sections are those of each spread construct's documents and
        sections (spread_documents), and agreement Sections 4.1 and 4.2 (a
        spread line) and 6 or 8.2 (a spread terms schedule) of its vendor.
        """
        forms: dict[str, int] = {}
        read = 0
        for seed in (SEED, SEED_WITHOUT_N2):
            generated, _ = world(seed)
            corpus = generated.corpus
            for construct in spread.CONSTRUCTS:
                for code in without_class(generated, construct):
                    plan = generated.world.plans[code]
                    if not carries(plan, construct):
                        continue
                    documents, ids, _ = spread.spread_documents(generated, code, construct)
                    sections = [s for s in corpus.sections if s.document_id in documents or s.section_id in ids]
                    agreement = corpus.document_by_label(code, "Master Agreement").document_id
                    pointers = {LINES: ("4.1", "4.2"), FURTHER: ()}.get(construct)
                    if pointers is None:
                        pointers = tuple(
                            "8.2" if isinstance(schedule.rows[0], PaymentTermsRow) else "6"
                            for schedule in plan.terms_schedules
                        )
                    sections += [corpus.section_by_number(agreement, number) for number in pointers]
                    strip = [generated.world.constants.company_name, plan.party.vendor_name]
                    strip += [part for item in plan.items for part in (item.item_number, item.description)]
                    strip += [item.vendor_part_number for item in plan.items]
                    for section in sections:
                        text = f"{section.heading}\n{section.body}"
                        for phrase in sorted(strip, key=len, reverse=True):
                            text = text.replace(phrase, " ")
                        read += 1
                        with self.subTest(seed=seed, construct=construct, vendor=code, section=section.section_id):
                            self.assertEqual(OUTSIDE_FACT.findall(text), [])
                            for sentence in BILLABLE_SENTENCE.findall(text):
                                if " only " in sentence:
                                    continue  # the billable-below form, whose condition the sentence states
                                clause = sentence.strip().removeprefix("Row 1: ")
                                clause = re.sub(r"^.*?(?=Freight is|The Supplier may)", "", clause)
                                self.assertIn(clause, BILLABLE_FREIGHT_FORMS)
                                forms[clause] = forms.get(clause, 0) + 1
        self.assertGreater(read, 0, "premise: the worlds hold spread constructs")
        self.assertTrue(forms, "premise: a spread freight-terms schedule states a billable form")


def normalized(value: Any, placeholders: dict[str, str]) -> str:
    """The JSON text of a gold document with every version hash of a rewritten document replaced by its id."""

    def walk(item: Any) -> Any:
        if isinstance(item, dict):
            return {key: walk(inner) for key, inner in item.items()}
        if isinstance(item, list):
            return [walk(inner) for inner in item]
        if isinstance(item, str) and item in placeholders:
            return f"<rewritten {placeholders[item]}>"
        return item

    return json.dumps(walk(value), sort_keys=True)


# The world check ---------------------------------------------------------------------------------------------------


class CheckTests(unittest.TestCase):
    """check_spread_constructs refuses a world changed to break each rule (the build then tries its next attempt)."""

    def changed(self, generated: GeneratedWorld, plans: dict[str, ContractPlan]) -> GeneratedWorld:
        return replace(generated, world=replace(generated.world, plans=plans))

    def test_the_check_runs_among_the_builds_invariants(self) -> None:
        self.assertIs(invariants.CLASS_CHECKS[spread.CHECK_NAME], spread.check_spread_constructs)
        generated, _ = world(SEED)
        spread.check_spread_constructs(generated, mock.sentinel.view)

    def test_a_world_whose_vendors_without_the_class_carry_no_construct_is_refused(self) -> None:
        generated, state = world(SEED)
        assert state is not None
        for construct in spread.CONSTRUCTS:
            plans = dict(generated.world.plans)
            for code in without_class(generated, construct):
                if carries(plans[code], construct):
                    plans[code] = replace(state.plans[code], decoys=plans[code].decoys)
            with self.subTest(construct=construct):
                problems = spread_problems(self.changed(generated, plans))
                self.assertIn(f"no vendor without the classes of {construct} carries it", problems)
                with self.assertRaises(GenerationError):
                    spread.check_spread_constructs(self.changed(generated, plans), mock.sentinel.view)

    def test_a_world_whose_shares_lie_further_apart_than_the_margin_is_refused(self) -> None:
        generated, state = world(SEED)
        assert state is not None
        plans = dict(generated.world.plans)
        spread_vendors = [code for code in without_class(generated, LINES) if carries(plans[code], LINES)]
        for code in spread_vendors[1:]:
            plans[code] = replace(state.plans[code], decoys=plans[code].decoys)
        problems = spread_problems(self.changed(generated, plans))
        self.assertTrue(any(problem.startswith(f"{LINES}: 1 of ") for problem in problems), problems)
        # A world in which the classes' share is matched passes the margin test.
        self.assertEqual(spread_problems(generated), [])

    def test_a_case_that_bills_an_item_of_a_spread_construct_is_refused(self) -> None:
        generated, _ = world(SEED)
        billed = billed_items(generated)
        plans = dict(generated.world.plans)
        code = next(
            code for code in without_class(generated, FURTHER) if carries(plans[code], FURTHER) and billed.get(code)
        )
        schedule = next(s for s in plans[code].price_schedules if s.further_products)
        priced = {row.item.item_number for row in schedule.rows if isinstance(row, PriceRow)}
        number = sorted(billed[code] & priced - set(schedule.further_products))[0]
        changed = replace(schedule, further_products=(*schedule.further_products, number))
        plans[code] = replace(
            plans[code], schedules=tuple(changed if s == schedule else s for s in plans[code].schedules)
        )
        problems = spread_problems(self.changed(generated, plans))
        self.assertTrue(any(f"bills item {number}" in problem for problem in problems), problems)

    def test_a_case_whose_need_lies_in_a_spread_document_is_refused(self) -> None:
        generated, _ = world(SEED)
        plans = dict(generated.world.plans)
        cases = [built.case for built in generated.tasks]
        for code in without_class(generated, LINES):
            for case in cases:
                if case.params.vendor_code != code:
                    continue
                for need in case.evaluation.needs:
                    document = generated.corpus.document(need.section.document_id)
                    if document.doc_kind != "price_schedule":
                        continue
                    letter = document.label.split()[1]
                    schedule = plans[code].schedule(letter)
                    lined = replace(schedule, line_referenced=True)
                    plans[code] = replace(
                        plans[code], schedules=tuple(lined if s == schedule else s for s in plans[code].schedules)
                    )
                    problems = spread_problems(self.changed(generated, plans))
                    self.assertTrue(
                        any(f"{case.label} need {need.need_id} lies in the spread {LINES}" in p for p in problems),
                        problems,
                    )
                    return
        self.fail("premise: a vendor without the classes and no spread line has a case that cites its schedule")

    def test_a_partial_world_is_not_held_to_the_shares(self) -> None:
        generated, state = world(SEED)
        assert state is not None
        partial = replace(generated, classes=("C02",))
        plans = {code: replace(state.plans[code], decoys=plan.decoys) for code, plan in generated.world.plans.items()}
        self.assertEqual(spread_problems(self.changed(partial, plans)), [])
        self.assertNotEqual(spread_problems(self.changed(generated, plans)), [])

    def test_a_spread_construct_that_holds_a_service_item_is_refused(self) -> None:
        generated, _ = world(SEED)
        plans = dict(generated.world.plans)
        code, schedule, service = next(
            (code, schedule, row.item)
            for code in without_class(generated, FURTHER)
            if not carries(plans[code], FURTHER)
            for schedule in plans[code].price_schedules
            if not schedule.line_referenced and sum(isinstance(r, PriceRow) for r in schedule.rows) >= 2
            for row in schedule.rows
            if isinstance(row, PriceRow) and row.item.is_service
        )
        changed = replace(schedule, further_products=(service.item_number,))
        plans[code] = replace(
            plans[code], schedules=tuple(changed if s == schedule else s for s in plans[code].schedules)
        )
        problems = spread_problems(self.changed(generated, plans))
        self.assertIn(
            f"the spread {FURTHER} of {code} holds service items {[service.item_number]}, not goods only", problems
        )

    def test_a_world_whose_goods_shares_lie_further_apart_than_the_margin_is_refused(self) -> None:
        generated, _ = world(SEED)
        classes = classes_of(generated)
        real = spread.holds_goods
        for construct in GOODS_CONSTRUCTS:
            users = spread.USER_CLASSES[construct]
            lacking = {code for code in generated.world.plans if not classes.get(code, frozenset()) & users}

            def class_side_only(
                plan: ContractPlan, kind: str, construct: str = construct, lacking: set[str] = lacking
            ) -> bool:
                return real(plan, kind) and not (kind == construct and plan.party.vendor_code in lacking)

            with self.subTest(construct=construct), mock.patch.object(spread, "holds_goods", class_side_only):
                problems = spread_problems(generated)
                self.assertIn(f"no vendor without the classes of {construct}/goods carries it", problems)
                self.assertFalse(
                    [p for p in problems if p.startswith(f"no vendor without the classes of {construct} ")]
                )

    def test_a_spread_terms_schedule_on_a_c05_vendor_or_a_restated_one_on_a_pointer_vendor_is_refused(self) -> None:
        generated, _ = world(SEED)
        plans = generated.world.plans
        carrying = [code for code in without_class(generated, TERMS) if carries(plans[code], TERMS)]
        freight = [code for code in carrying if plans[code].freight_terms_schedule is not None]
        payment = [code for code in carrying if plans[code].freight_terms_schedule is None]
        self.assertTrue(freight and payment, "premise: spread terms schedules of both kinds exist")
        self.assertEqual(spread_problems(generated), [])
        restated = f"carries a restated spread {TERMS}, but a case of it reaches its clause through a pointer"
        for code in carrying:
            pointers = frozenset({code})
            with self.subTest(vendor=code), mock.patch.object(spread, "pointer_vendors", return_value=pointers):
                expected = [f"{code} {restated}"] if code in freight else []
                self.assertEqual(spread_problems(generated), expected)
        # A C05 task on a vendor with a spread terms schedule of either kind.
        task = next(built for built in generated.tasks if built.task.class_id == "C05")
        for code in (freight[0], payment[0]):
            moved = replace(task, task=replace(task.task, case=replace(task.task.case, vendor_code=code)))
            tasks = tuple(moved if built is task else built for built in generated.tasks)
            with self.subTest(c05_vendor=code):
                problems = spread_problems(replace(generated, tasks=tasks))
                self.assertIn(f"{code} hosts a C05 task and carries a spread {TERMS}", problems)


class DevelopmentRunTests(unittest.TestCase):
    def test_a_run_of_other_classes_places_each_construct_once(self) -> None:
        generated = build_world("dev", SEED, classes=("C02",))
        classes = classes_of(generated)
        for construct in spread.CONSTRUCTS:
            with self.subTest(construct=construct):
                shares = construct_shares(generated.world.plans, classes, construct)
                self.assertEqual(shares.with_class, 0)
                self.assertEqual(shares.without_carrying, 1)
        self.assertEqual(spread_problems(generated), [])
        self.assertEqual(date(2025, 12, 1), CALENDAR.tasks_start, "premise: the task window of the calendar")


if __name__ == "__main__":
    unittest.main()
