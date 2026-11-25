"""Tests of C-05, the ranges and set counts of the consistency checker (checker passes 4 and 5; SPEC 12.3 C-05, v4).

The worlds here are the shared test double of tests/test_consistency.py, labelled as one there: four synthetic
vendors, a payables policy and hand-written gold, never generator output. Each test plants one value at a bound of
a range of SPEC 5.1, Section 6 or 7.1, or one unit beyond it, and asserts what check_ranges reports for that case
and field: a value at a bound passes, and the bound plus (or minus) one unit is reported. The ranges and rules:

- SPEC 6.12 (7.1 for S-STALE): the freight and tax charge ranges, for C12 tasks and both S-STALE sessions, a rate
  judged with its bounds rounded outward to the cent (finding P13);
- SPEC 5.1 (7.1, ruling D20): the total bands of every task and every session of S-POS, S-OTHER and S-STALE (P48b),
  and the shared double's S-OTHER and S-STALE sessions moved into a band for it (option A of the coordinator);
- SPEC 6.10 (7.1 for S-POS and S-OTHER): each factor of a line billed in another unit, 1 included, lies in 2 to 144;
  the price per billed unit is the factor times the compared PO line's unit price, or, with no source of a factor
  (C10-d), a multiple of it by 2 to 144 (P50);
- SPEC 6.5: the governing amendment's effective date, the amendments that govern in turn and their changes, the
  C05-b later amendment and the C05-d decoy (P53b, P59b), and a chain document missing from the registry;
- SPEC 6.3: C03-c's excess over the tolerance (P56) and the C03-a deviation;
- SPEC 6.8 and the C08 rows of 6.0: the partial line's distinct receipts, open delivery, received share and C08-a's
  billed quantity (P61b); SPEC 6.9 and contract 11.6 (D39): C09's open POs;
- SPEC 7.1 and contract 11.6 (D41): at least 3 distinct S-OTHER unit pairs on a complete set;
- the bounds whose mutants survived checker pass 3: C12 tax, C06 paid days, C11-c record days, the billed unit
  price, the C08 share, C12 freight, and the strict order of session dates (SPEC 7.2).
- checker pass 5: ruling D44 (C02-c's return after deliveries that cover the billed quantity, Q12b) and D52 (the
  closed-for-receiving signal on a line with a return); SPEC 6.4's C04 history (Q23), stated rules, PO price and
  unchanged tier table; the Section 6 parameters pass 4 left out (C03's and C05's PO and invoice prices, C05-d's PO
  order date, C05-b's later cases, C06's numbers and originals, C07's printed term and C07-c, C08's scheduled rest,
  C09's printed numbers and C09-b's kinds, C10's sources and conversion rows, C11's kinds and records, C12's
  clause forms, the near-miss constructions N1 to N8, S-OTHER's family names of ruling D53, S-POS's 4 unit pairs
  of D62); ruling D51's least date move (contract 11.7 forms); the reserved test range of routing numbers; and the
  tests of SPEC 5.1's distribution statements at one in a million.
- checker pass 6 (wave F): ruling D76 (ii) C04's mover rule, the room in the tier period, and its recorded period
  start and room; (iii) a session measured from its reference date, the recorded reference date, and S-STALE's
  sides of the restating amendment's effective date; (iv) a move whose planned dates already meet its rule,
  reported unless a recorded rule goes beyond the window; (v) a demo world judged without whole-set and per-class
  quota counts; ruling D78's received-offset moves (wave-E mutant E14); the _shape_tests docstring.

View-level tests change a copy of one derived case (its invoice, total, date or derived factors) and run
check_ranges on the context with the copy added; world-level tests change the double's records and write it again.
Standard library only.

Checks: T-EVAL-04
"""

from __future__ import annotations

import dataclasses
import datetime
import sys
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

TESTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = TESTS.parent
for _path in (ASSIGNMENT_ROOT, TESTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import test_consistency as shared  # noqa: E402

import evals.checks.checks_set as checks_set  # noqa: E402
from evals.checks import spec  # noqa: E402
from evals.checks.checks_set import NOT_JUDGED, RANGES_TITLE, PriceChain, check_ranges, rate_amounts  # noqa: E402
from evals.checks.context import CaseView, Context  # noqa: E402
from evals.checks.report import CheckResult, Finding  # noqa: E402

type World = dict[str, Any]

INVOICE_DAY = datetime.date.fromisoformat(shared.INVOICE_DATE)
EARLY_CASE_DAY = datetime.date.fromisoformat(shared.EARLY["case_date"])
LATE_CASE_DAY = datetime.date.fromisoformat(shared.LATE["case_date"])


def context(world: World) -> Context:
    return shared.context_of(world)


def ranges(world: World) -> CheckResult:
    """C-05 alone, on the double written as a generated set."""
    return check_ranges(context(world))


def found(result: CheckResult, case: str, field: str) -> list[Finding]:
    return [finding for finding in result.disagreements if finding.case == case and finding.field == field]


def fields(result: CheckResult, case: str, prefix: str = "") -> set[str]:
    return {
        finding.field for finding in result.disagreements if finding.case == case and finding.field.startswith(prefix)
    }


def view_of(ctx: Context, case_id: str) -> CaseView:
    return next(view for view in ctx.views if view.case.case_id == case_id)


def renamed(view: CaseView, case_id: str) -> CaseView:
    """A copy of a case under another id, in a sequence of its own when it is a session."""
    sequence = None if view.case.sequence_id is None else f"{case_id}-sequence"
    return dataclasses.replace(view, case=dataclasses.replace(view.case, case_id=case_id, sequence_id=sequence))


def with_views(ctx: Context, *views: CaseView) -> Context:
    return dataclasses.replace(ctx, views=[*ctx.views, *views])


def date_before(days: int, day: datetime.date = INVOICE_DAY) -> str:
    return (day - datetime.timedelta(days=days)).isoformat()


def usd(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def all_sequences() -> World:
    """The sound double with its S-POS sequence, the S-OTHER sequence dev-s02 and the S-STALE sequence dev-s03."""
    return shared.add_s_stale(shared.add_s_other(shared.sound_world()))


def set_total(spec_value: dict[str, Any]) -> None:
    """The invoice spec's subtotal and total, the sum of its line amounts."""
    spec_value["subtotal_cents"] = spec_value["total_cents"] = sum(line["amount_cents"] for line in spec_value["lines"])


class ChargeRangeTest(unittest.TestCase):
    """P13 and mutants M09, M21 (SPEC 6.12; 7.1: S-STALE follows C12): every C12 and S-STALE charge in range."""

    ctx: Context

    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = context(all_sequences())

    def charged(self, base: str, case_id: str, goods_cents: int, kind: str, amount: int) -> CaseView:
        """A copy of the base case whose invoice bills one goods line of goods_cents and one charge."""
        view = view_of(self.ctx, base)
        invoice = view.invoice
        assert invoice is not None
        goods = dataclasses.replace(
            invoice.goods[0], quantity=1, unit_price_cents=goods_cents, amount_cents=goods_cents
        )
        charge = dataclasses.replace(invoice.charges[0], kind=kind, amount_cents=amount)
        total = goods_cents + amount
        lines = (goods, charge)
        return dataclasses.replace(
            renamed(view, case_id),
            invoice=dataclasses.replace(invoice, lines=lines, subtotal_cents=total, total_cents=total),
        )

    def assert_bounds(self, kind: str, cases: list[tuple[int, int, bool]]) -> None:
        """Each (goods amount, charge amount, in range) on a C12 task and an S-STALE session alike."""
        for base, label in (("dev-011", "C12"), ("dev-s03-2", "S-STALE")):
            field = f"{label} freight" if kind == "freight" else f"{label} tax rate percent"
            copies = [
                self.charged(base, f"copy-{index}", goods, kind, amount)
                for index, (goods, amount, _ok) in enumerate(cases)
            ]
            result = check_ranges(with_views(self.ctx, *copies))
            for index, (goods, amount, in_range) in enumerate(cases):
                with self.subTest(label=label, goods=goods, amount=amount):
                    self.assertEqual(not in_range, bool(found(result, f"copy-{index}", field)))

    def test_freight_amounts_from_5_to_500_usd(self) -> None:
        """Goods of 100,000.00 USD put every amount up to 999.99 USD below 1 percent of the goods."""
        goods = 10_000_000
        self.assert_bounds(
            "freight", [(goods, 500, True), (goods, 499, False), (goods, 50_000, True), (goods, 50_001, False)]
        )

    def test_freight_rates_from_1_to_8_percent_of_the_goods(self) -> None:
        self.assert_bounds(
            "freight",
            [
                (1_000_000, 80_000, True),
                (1_000_000, 80_001, False),
                (100_000_000, 1_000_000, True),
                (100_000_000, 999_999, False),
                # 8 percent of 10,000.07 USD is 800.0056 USD: the high bound rounds up to 800.01 USD.
                (1_000_007, 80_001, True),
                (1_000_007, 80_002, False),
                # 1 percent of 1,000,000.50 USD is 10,000.005 USD: the low bound rounds down to 10,000.00 USD.
                (100_000_050, 1_000_000, True),
                (100_000_050, 999_999, False),
            ],
        )

    def test_tax_rates_from_2_to_10_percent_of_the_goods(self) -> None:
        self.assert_bounds(
            "tax",
            [
                (100_000, 2_000, True),
                (100_000, 1_999, False),
                (100_000, 10_000, True),
                (100_000, 10_001, False),
                # 2 percent of 123.45 USD is 2.469 USD (rounded down 2.46), 10 percent 12.345 USD (rounded up 12.35).
                (12_345, 246, True),
                (12_345, 245, False),
                (12_345, 1_235, True),
                (12_345, 1_236, False),
                # 10 percent of 123.41 USD is 12.341 USD: rounded up, not half up, 12.35 USD is in range.
                (12_341, 1_235, True),
                (12_341, 1_236, False),
            ],
        )

    def test_rate_amounts_round_their_bounds_outward(self) -> None:
        self.assertEqual(rate_amounts(100_000, (2, 10)), (2_000, 10_000))
        self.assertEqual(rate_amounts(12_345, (2, 10)), (246, 1_235))
        self.assertEqual(rate_amounts(12_341, (2, 10)), (246, 1_235))
        self.assertEqual(rate_amounts(1_000_007, (1, 8)), (10_000, 80_001))
        self.assertEqual(rate_amounts(100_000_050, (1, 8)), (1_000_000, 8_000_004))

    def test_an_s_stale_charge_out_of_range_in_either_session(self) -> None:
        """P13 on the written double: in session 2 freight of 20 percent of the goods and above 500.00 USD, in session
        1 a tax of 11 percent of the goods; the sound sequence's charges (50.00 and 30.00 USD) are in range."""
        sound = ranges(all_sequences())
        for case in ("dev-s03-1", "dev-s03-2"):
            with self.subTest(case=case):
                self.assertEqual(set(), fields(sound, case, "S-STALE freight") | fields(sound, case, "S-STALE tax"))
        world = all_sequences()
        sessions = world["sequences"][-1]["sessions"]
        planted: list[int] = []
        for session, kind, percent in ((sessions[1], "freight", 20), (sessions[0], "tax", 11)):
            spec_value = session["gold"]["invoice"]
            goods = sum(line["amount_cents"] for line in spec_value["lines"] if line["kind"] == "goods")
            amount = goods * percent // 100
            planted.append(amount)
            spec_value["lines"][1].update(kind=kind, description=kind.capitalize(), amount_cents=amount)
            set_total(spec_value)
        self.assertGreater(planted[0], 50_000, "freight above 500.00 USD, so only the rate could admit it")
        result = ranges(world)
        self.assertEqual([f.observed for f in found(result, "dev-s03-2", "S-STALE freight")], [planted[0]])
        self.assertEqual([f.observed for f in found(result, "dev-s03-1", "S-STALE tax rate percent")], [11.0])


class SessionBandTest(unittest.TestCase):
    """P48b (SPEC 5.1 Invoice total; 7.1, ruling D20): every session total, like every task total, lies in a band."""

    ctx: Context

    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = context(all_sequences())

    def test_the_band_bounds_for_tasks_and_every_kind_of_session(self) -> None:
        threshold = shared.THRESHOLD
        totals = [
            (threshold * 20 // 100, True),
            (threshold * 20 // 100 - 1, False),
            (threshold * 95 // 100, True),
            (threshold * 95 // 100 + 1, False),
            (threshold - 1, False),
            (threshold, True),
            (threshold * 4, True),
            (threshold * 4 + 1, False),
        ]
        for base in ("dev-002", "dev-s01-1", "dev-s01-2", "dev-s02-2", "dev-s03-1", "dev-s03-2"):
            view = view_of(self.ctx, base)
            assert view.invoice is not None
            copies = [
                dataclasses.replace(
                    renamed(view, f"band-{index}"), invoice=dataclasses.replace(view.invoice, total_cents=total)
                )
                for index, (total, _ok) in enumerate(totals)
            ]
            result = check_ranges(with_views(self.ctx, *copies))
            for index, (total, in_band) in enumerate(totals):
                with self.subTest(base=base, total=total):
                    self.assertEqual(not in_band, bool(found(result, f"band-{index}", "invoice total")))

    def test_s_other_and_s_stale_sessions_moved_out_of_their_bands(self) -> None:
        """P48b end to end: an S-OTHER session 2 of 1,200.00 USD (12 percent of the threshold) and an S-STALE
        session 1 of 41,000.00 USD (410 percent); the double's own session totals lie in a band."""
        sound = ranges(all_sequences())
        for case in ("dev-s02-1", "dev-s02-2", "dev-s03-1", "dev-s03-2"):
            with self.subTest(case=case):
                self.assertEqual([], found(sound, case, "invoice total"))
        world = all_sequences()
        s_other, s_stale = world["sequences"][1]["sessions"][1], world["sequences"][2]["sessions"][0]
        for session, total in ((s_other, 120_000), (s_stale, 4_100_000)):
            spec_value = session["gold"]["invoice"]
            line = spec_value["lines"][0]
            charges = sum(item["amount_cents"] for item in spec_value["lines"][1:])
            line.update(quantity=(total - charges) // line["unit_price_cents"])
            line["amount_cents"] = line["quantity"] * line["unit_price_cents"]
            set_total(spec_value)
        result = ranges(world)
        self.assertEqual(
            [(f.expected, f.observed) for f in found(result, "dev-s02-2", "invoice total")],
            [("20 to 95 percent of the threshold", "12.0000")],
        )
        self.assertEqual(
            [f.expected for f in found(result, "dev-s03-1", "invoice total")], ["100 to 400 percent of the threshold"]
        )

    def test_an_s_pos_session_total_moved_out_of_its_band(self) -> None:
        world = shared.sound_world()
        second = world["sequences"][0]["sessions"][1]["gold"]["invoice"]
        second["lines"][0].update(quantity=36, amount_cents=36 * 5400)
        set_total(second)
        result = ranges(world)
        self.assertEqual([f.observed for f in found(result, "dev-s01-2", "invoice total")], ["19.4400"])
        self.assertEqual([], found(ranges(shared.sound_world()), "dev-s01-2", "invoice total"), "27 percent")


class SharedDoubleBandTest(unittest.TestCase):
    """Option A of P48b, approved by the coordinator: the shared double's S-STALE sessions (dev-s03) and S-OTHER
    session 2 (dev-s02-2) bill quantities that put their totals in the lower band, with consistent gold."""

    results: dict[str, CheckResult]

    @classmethod
    def setUpClass(cls) -> None:
        cls.results = shared.run_world(all_sequences())

    def test_the_session_totals_and_payables(self) -> None:
        world = all_sequences()
        sessions = {
            session["gold"]["task_id"]: session["gold"]
            for sequence in world["sequences"]
            for session in sequence["sessions"]
        }
        expected = {"dev-s02-2": (240_000, 240_000), "dev-s03-1": (265_000, 260_000), "dev-s03-2": (263_000, 263_000)}
        for case, (total, payable) in expected.items():
            with self.subTest(case=case):
                gold = sessions[case]
                self.assertEqual((gold["invoice"]["total_cents"], gold["payable_cents"]), (total, payable))
                low, high = spec.BELOW_BAND_PERCENT
                self.assertTrue(low * shared.THRESHOLD <= total * 100 <= high * shared.THRESHOLD)

    def test_no_check_disagrees_about_the_changed_sessions(self) -> None:
        """The checks that the sound double passes per case (the derivation C-06 and the re-derived gold included)
        agree with the edited quantities, totals and payables. Rulings that the double predates are not asked."""
        cases = ("dev-s02-1", "dev-s02-2", "dev-s03-1", "dev-s03-2", "dev-s02", "dev-s03")
        # The double's S-OTHER vendor B keeps F as its family (ruling D12), which ruling D53 replaced; that finding
        # is asked by SOtherFamilyTest, not here.
        predates = {"S-OTHER family names"}
        for check_id in (*shared.FULL_PASS, *shared.CASE_LEVEL_PASS):
            result = self.results[check_id]
            with self.subTest(check=check_id):
                self.assertEqual(
                    [],
                    [f for f in result.disagreements if f.case in cases and f.field not in predates],
                )


def c10_world(price: int, *, case: str = "dev-009") -> World:
    """The double with one line's price per billed unit set: dev-009 (C10-a, 40 BX against PO-30009 at 1.20 USD per
    EA, 50 EA a box), dev-014 (C10-d, 5 CS against PO-10014 at 12.50 USD per EA, no source of a factor) or an S-OTHER
    session of dev-s02 (session 1: CS of 24 EA against 12.50 USD; session 2: CS of 50 EA against 1.20 USD)."""
    world = shared.add_s_other(shared.with_c10d(shared.sound_world()))
    entries = [*world["tasks"], *world["sequences"][-1]["sessions"]]
    entry = next(item for item in entries if item["gold"]["task_id"] == case)
    spec_value = entry["gold"]["invoice"]
    line = spec_value["lines"][0]
    line.update(unit_price_cents=price, amount_cents=line["quantity"] * price)
    set_total(spec_value)
    return world


class PackPriceTest(unittest.TestCase):
    """P50 and C10-d (SPEC 6.10 Parameters; 7.1: S-OTHER follows C10): the exact price per billed unit."""

    def assert_prices(self, case: str, label: str, prices: list[tuple[int, bool]]) -> None:
        field = f"{label} line 1 price per billed unit"
        for price, exact in prices:
            with self.subTest(case=case, price=price):
                self.assertEqual(not exact, bool(found(ranges(c10_world(price, case=case)), case, field)))

    def test_a_c10_line_is_the_factor_times_the_po_unit_price(self) -> None:
        """50 x 1.20 USD is 60.00 USD a box; a cent more or less per EA (60.50, 59.50) or per box (60.01) is not."""
        self.assert_prices("dev-009", "C10", [(6000, True), (6050, False), (5950, False), (6001, False)])

    def test_the_finding_names_the_exact_price(self) -> None:
        findings = found(ranges(c10_world(6050)), "dev-009", "C10 line 1 price per billed unit")
        self.assertEqual(
            [(f.expected, f.observed) for f in findings], [("the factor 50 times the PO unit price 120: 6000", 6050)]
        )

    def test_a_c10d_line_without_a_factor_is_a_multiple_by_2_to_144(self) -> None:
        self.assert_prices(
            "dev-014",
            "C10",
            [(25_000, True), (25_001, False), (2_500, True), (1_250, False), (180_000, True), (181_250, False)],
        )

    def test_both_s_other_sessions_are_priced_exactly(self) -> None:
        self.assert_prices("dev-s02-1", "S-OTHER", [(30_000, True), (30_024, False)])
        self.assert_prices("dev-s02-2", "S-OTHER", [(6_000, True), (6_050, False)])


SCH_V003_PACK = "One box (BX) holds fifty (50) units (EA)."


def c10_pack_world(factor: int) -> World:
    """dev-009 (C10-a) with V003's schedule stating factor EA per BX for ITM-4001, billed at factor x 1.20 USD a box."""
    world = shared.sound_world()
    document = shared.document_of(world, "SCH-V003")
    stated = f"One box (BX) holds {factor} units (EA)."
    document["sections"] = [
        (number, heading, body.replace(SCH_V003_PACK, stated)) for number, heading, body in document["sections"]
    ]
    shared._finish_documents(world)
    spec_value = shared.task_entry(world, "dev-009")["gold"]["invoice"]
    spec_value["lines"][0].update(unit_price_cents=120 * factor, amount_cents=40 * 120 * factor)
    set_total(spec_value)
    return world


class FactorRangeTest(unittest.TestCase):
    """SPEC 6.10 and 7.1: each factor of a line billed in another unit lies in 2 to 144, a factor of 1 included
    (review point 5 of the stopped run); a line billed in its PO line's own unit has no factor to judge."""

    def test_a_c10_factor_stated_by_the_contract(self) -> None:
        for factor, in_range in ((1, False), (2, True), (144, True), (145, False)):
            with self.subTest(factor=factor):
                findings = found(ranges(c10_pack_world(factor)), "dev-009", "C10 factor")
                self.assertEqual([] if in_range else [factor], [f.observed for f in findings])
                self.assertEqual(
                    [], found(ranges(c10_pack_world(factor)), "dev-009", "C10 line 1 price per billed unit")
                )

    def test_lines_billed_in_their_po_lines_unit_report_no_factor(self) -> None:
        for world in (shared.sound_world(), all_sequences()):
            reported = [f for f in ranges(world).disagreements if f.field.endswith(" factor")]
            self.assertEqual([], reported)

    def derived(self, view: CaseView, case_id: str, factors: set[int], *, uom: str | None = None) -> CaseView:
        """A copy of the session whose first derived line has the given factors (and, when given, billed unit)."""
        derivation = view.derivation
        assert derivation is not None
        check = derivation.lines[0]
        line = check.line if uom is None else dataclasses.replace(check.line, uom=uom)
        changed = dataclasses.replace(check, line=line, factors=set(factors), factor=None)
        copy = dataclasses.replace(derivation, lines=[changed, *derivation.lines[1:]])
        return dataclasses.replace(renamed(view, case_id), derivation=copy)

    def test_s_pos_and_s_other_factors(self) -> None:
        ctx = context(all_sequences())
        cases = ((1, False), (2, True), (144, True), (145, False))
        for base, label in (
            ("dev-s01-1", "S-POS"),
            ("dev-s01-2", "S-POS"),
            ("dev-s02-1", "S-OTHER"),
            ("dev-s02-2", "S-OTHER"),
        ):
            view = view_of(ctx, base)
            copies = [self.derived(view, f"factor-{index}", {factor}) for index, (factor, _ok) in enumerate(cases)]
            result = check_ranges(with_views(ctx, *copies))
            for index, (factor, in_range) in enumerate(cases):
                with self.subTest(base=base, factor=factor):
                    findings = found(result, f"factor-{index}", f"{label} factor")
                    self.assertEqual([] if in_range else [factor], [f.observed for f in findings])

    def test_a_line_billed_in_the_po_lines_unit_is_skipped(self) -> None:
        ctx = context(all_sequences())
        view = view_of(ctx, "dev-s01-2")
        assert view.derivation is not None
        po_uom = str(view.derivation.lines[0].po_line["uom"])
        copy = self.derived(view, "same-unit", {145}, uom=po_uom)
        self.assertEqual([], found(check_ranges(with_views(ctx, copy)), "same-unit", "S-POS factor"))


V002_CHAIN = ("SCH-V002", "AMD-V002-1", "AMD-V002-2", "AMD-V002-3", "AMD-V002-4")
RESTATES = "This amendment restates Schedule SCH-V002 in full.\nLine P-7: USD {price} per EA."


def c05_world(
    variant: str,
    prices: tuple[int, ...],
    *,
    starts: tuple[str, ...] | None = None,
    successor: tuple[str, int, bool] | None = None,
    billed: int | None = None,
    po_price: int | None = None,
    unsigned: frozenset[int] = frozenset(),
) -> World:
    """dev-004 as a task of a C05 variant over a registry chain of V002 documents that price ITM-2001 (line P-7).

    prices[0] is the price of SCH-V002; each further price is that of an amendment (AMD-V002-1 on), each restating
    the document before it in full; starts holds the amendments' effective dates (by default 30 days apart, the last
    20 days before the invoice date 2026-03-02); unsigned holds the indexes of chain documents registered as not
    countersigned. successor (effective date, price, countersigned) adds AMD-V002-L, a registered amendment that
    restates the last one in full: C05-b's later amendment or C05-d's decoy. The invoice bills 150 EA at billed
    (default prices[0]) and the PO carries po_price (default billed); the case date is 2026-03-19.
    """
    world = shared.sound_world()
    count = len(prices) - 1
    if starts is None:
        last = INVOICE_DAY - datetime.timedelta(days=20)
        starts = tuple((last - datetime.timedelta(days=30 * (count - 1 - index))).isoformat() for index in range(count))
    keys = V002_CHAIN[: count + 1]
    shared.set_section(world, "SCH-V002", "1", f"Line P-7: USD {usd(prices[0])} per EA.")
    for index in range(1, count + 1):
        body = RESTATES.format(price=usd(prices[index]))
        if keys[index] == "AMD-V002-1":
            shared.set_section(world, "AMD-V002-1", "1", body)
        else:
            document = shared._document(
                keys[index], "V002", "amendment", f"AM-200{index}", [("1", "Unit prices", body)]
            )
            world["documents"].append(document)
    if successor is not None:
        body = RESTATES.format(price=usd(successor[1]))
        world["documents"].append(
            shared._document("AMD-V002-L", "V002", "amendment", "AM-200L", [("1", "Unit prices", body)])
        )
    froms = ["2025-05-01", *starts]
    for index, key in enumerate(keys):
        later = keys[index + 1] if index < count else None if successor is None else "AMD-V002-L"
        document = shared.document_of(world, key)
        shared._registered(document, froms[index], superseded_by=later, countersigned=index not in unsigned)
    signed = [index for index in range(count + 1) if index not in unsigned]
    resolutions = [
        (keys[index], "1", froms[index], froms[signed[place + 1]] if place + 1 < len(signed) else None)
        for place, index in enumerate(signed)
    ]
    if successor is not None:
        shared._registered(shared.document_of(world, "AMD-V002-L"), successor[0], countersigned=successor[2])
        if successor[2]:
            resolutions[-1] = (*resolutions[-1][:3], successor[0])
            resolutions.append(("AMD-V002-L", "1", successor[0], None))
    shared._finish_documents(world)
    world["references"][1]["resolutions"] = [("price:ITM-2001", *entry) for entry in resolutions]
    billed = prices[0] if billed is None else billed
    po_line = shared.table_row(world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-20004:1"))
    po_line["unit_price_cents"] = billed if po_price is None else po_price
    entry = shared.task_entry(world, "dev-004")
    spec_value = entry["gold"]["invoice"]
    spec_value["lines"][0].update(quantity=150, unit_price_cents=billed, amount_cents=150 * billed)
    set_total(spec_value)
    entry["meta"]["variant"] = variant
    return world


def c05_fields(world: World) -> set[str]:
    return fields(ranges(world), "dev-004", "C05")


class GoverningChangeTest(unittest.TestCase):
    """P53b (SPEC 6.5 Parameters): each governing change lowers the price by 3 to 30 percent; the chain's counts."""

    def test_a_sound_chain_shows_no_finding(self) -> None:
        for variant, prices in (("C05-a", (10_000, 9_000)), ("C05-a", (10_000, 9_000, 8_000, 7_000))):
            with self.subTest(prices=prices):
                self.assertEqual(set(), c05_fields(c05_world(variant, prices)))

    def test_a_change_of_3_to_30_percent(self) -> None:
        field = "C05 line 1 change percent lower"
        for new, in_range in ((9_700, True), (9_701, False), (7_000, True), (6_999, False), (10_300, False)):
            with self.subTest(new=new):
                self.assertEqual(not in_range, field in c05_fields(c05_world("C05-a", (10_000, new))))

    def test_every_change_of_the_chain_is_judged(self) -> None:
        result = ranges(c05_world("C05-a", (10_000, 9_000, 8_800)))
        self.assertEqual([f.observed for f in found(result, "dev-004", "C05 line 1 change percent lower")], [2.2222])

    def test_the_amendments_that_govern_in_turn(self) -> None:
        field = "C05 line 1 amendments that govern in turn"
        later, decoy = ("2026-03-10", 9_900, True), ("2026-02-01", 7_760, False)
        cases = [
            ("C05-a", (10_000, 9_000, 8_000, 7_000), None, True),
            ("C05-a", (10_000, 9_000, 8_000, 7_000, 6_500), None, False),
            ("C05-c", (10_000, 9_000, 8_000, 7_000, 6_500), None, False),
            ("C05-b", (10_000, 9_000), later, True),
            ("C05-b", (10_000, 9_500, 9_000), later, True),
            ("C05-b", (10_000, 9_700, 9_400, 9_000), later, False),
            ("C05-d", (10_000, 9_000, 8_000), decoy, True),
            ("C05-d", (10_000, 8_000), decoy, False),
            ("C05-d", (10_000, 9_000, 8_500, 8_000), decoy, False),
        ]
        for variant, prices, successor, in_range in cases:
            with self.subTest(variant=variant, prices=prices):
                billed = {"C05-b": 9_900, "C05-c": prices[-1]}.get(variant, prices[0])
                po_price = {"C05-b": prices[-1], "C05-c": prices[0]}.get(variant)
                world = c05_world(variant, prices, successor=successor, billed=billed, po_price=po_price)
                self.assertEqual(not in_range, field in c05_fields(world))

    def test_the_governing_amendment_is_effective_1_to_180_days_before(self) -> None:
        field = "C05 amendment effective days before"
        for days, in_range in ((180, True), (181, False), (1, True), (0, False)):
            with self.subTest(days=days):
                world = c05_world("C05-a", (10_000, 9_000), starts=(date_before(days),))
                self.assertEqual(not in_range, field in c05_fields(world))

    def test_the_price_in_force_comes_from_an_amendment_with_a_superseded_price(self) -> None:
        world = c05_world("C05-a", (10_000, 9_000))
        shared.document_of(world, "AMD-V002-1")["kind"] = "price_schedule"
        self.assertIn("C05 line 1 price in force", c05_fields(world))
        world = c05_world("C05-a", (10_000, 9_000))
        shared.set_section(world, "SCH-V002", "1", "Line P-7: USD 100.00 per BX.")
        self.assertIn("C05 line 1 superseded price", c05_fields(world), "no earlier price per EA")

    def test_two_documents_that_name_the_same_successor(self) -> None:
        world = c05_world("C05-a", (10_000, 9_000))
        twin = shared._document(
            "SCH-V002-B", "V002", "price_schedule", "PS-2002", [("1", "Unit prices", "Line P-7: USD 99.00 per EA.")]
        )
        world["documents"].append(shared._registered(twin, "2025-05-01", superseded_by="AMD-V002-1"))
        shared._finish_documents(world)
        findings = found(ranges(world), "dev-004", "C05 line 1 price chain")
        self.assertEqual(len(findings), 1)
        self.assertIn("several registered documents", str(findings[0].observed))

    def test_an_amendment_that_is_not_countersigned_makes_no_governing_change(self) -> None:
        """Review point 2: SCH-V002 10.00 USD, AMD-V002-1 not countersigned at 5.00 USD, AMD-V002-2 at 9.00 USD. One
        amendment governs in turn and the one governing change is the 10 percent cut from SCH-V002."""
        world = c05_world("C05-a", (10_000, 5_000, 9_000), unsigned=frozenset({1}))
        self.assertEqual(set(), c05_fields(world))
        decoy = ("2026-02-01", 8_000, False)
        world = c05_world("C05-d", (10_000, 5_000, 9_000), unsigned=frozenset({1}), successor=decoy)
        counted = found(ranges(world), "dev-004", "C05 line 1 amendments that govern in turn")
        self.assertEqual([1], [len(f.observed) for f in counted if isinstance(f.observed, list)], "C05-d needs 2")

    def test_a_schedule_revision_in_the_chain_makes_no_governing_change(self) -> None:
        """SCH-V002 10.00 USD, then a revised schedule at 12.00 USD (a raise, but no amendment), then AMD-V002-2 at
        11.00 USD: the one governing change is the amendment's 8.33 percent cut."""
        world = c05_world("C05-a", (10_000, 12_000, 11_000), billed=12_000)
        shared.document_of(world, "AMD-V002-1")["kind"] = "price_schedule"
        self.assertEqual(set(), c05_fields(world))
        world = c05_world("C05-a", (10_000, 12_000, 11_800), billed=12_000)
        shared.document_of(world, "AMD-V002-1")["kind"] = "price_schedule"
        self.assertEqual({"C05 line 1 change percent lower"}, c05_fields(world))

    def test_an_amendment_that_governs_in_turn_prices_the_item(self) -> None:
        world = c05_world("C05-a", (10_000, 9_500, 9_000))
        shared.set_section(
            world, "AMD-V002-1", "1", "This amendment restates Schedule SCH-V002 in full.\nLine P-7: USD 100.00 per BX."
        )
        result = ranges(world)
        priced = [f for f in result.disagreements if f.case == "dev-004" and f.field.startswith("C05 line 1 price in ")]
        self.assertEqual(
            [("the item's price per EA (an amendment that governs in turn)", "none")],
            [(f.expected, f.observed) for f in priced],
        )
        self.assertEqual([], found(result, "dev-004", "C05 line 1 change percent lower"), "10.00 to 9.00 USD")

    def test_a_chain_document_missing_from_the_registry_raises_no_error(self) -> None:
        """Review point 1: a chain that names a document the registry lacks is reported, never a KeyError."""
        ctx = context(c05_world("C05-a", (10_000, 9_000)))
        view = view_of(ctx, "dev-004")
        unregistered = shared.uid("document:AMD-V002-X")
        chain = PriceChain(
            line_no=1,
            item_id=shared.uid("item:ITM-2001"),
            unit="EA",
            price_in_force=9_000,
            governing=unregistered,
            chain=(shared.uid("document:SCH-V002"), unregistered),
            successor=None,
        )
        result = CheckResult("C-05", RANGES_TITLE)
        checks_set._price_chain_ranges(ctx, view, "C05-a", chain, result)
        reported = {f.field for f in result.disagreements}
        self.assertIn("C05 line 1 price in force", reported)
        self.assertIn("C05 line 1 amendments that govern in turn", reported)


LATER_IN_EFFECT = "2026-03-10"


def c05b_world(later: tuple[str, int, bool] = (LATER_IN_EFFECT, 9_900, True), price_in_force: int = 9_000) -> World:
    """dev-004 as C05-b: AMD-V002-1 governs at price_in_force; the invoice bills the later amendment's price."""
    return c05_world("C05-b", (10_000, price_in_force), successor=later, billed=later[1], po_price=price_in_force)


class LaterAmendmentTest(unittest.TestCase):
    """P53b (SPEC 6.5 C05-b): the later amendment raises 3 to 30 percent from 1 to 60 days after the invoice date."""

    def test_a_sound_later_amendment(self) -> None:
        result = ranges(c05b_world())
        self.assertEqual(set(), fields(result, "dev-004", "C05"))
        self.assertEqual(result.counts["c05b_later_amendments_in_effect_by_the_case_date"], "1/1")

    def test_the_later_amendment_takes_effect_1_to_60_days_after_the_invoice_date(self) -> None:
        for days, in_range in ((1, True), (60, True), (61, False), (0, False)):
            with self.subTest(days=days):
                later = ((INVOICE_DAY + datetime.timedelta(days=days)).isoformat(), 9_900, True)
                problems = fields(ranges(c05b_world(later)), "dev-004", "C05-b line 1 later amendment")
                self.assertEqual(not in_range, bool(problems), problems)

    def test_the_effective_days_of_a_later_amendment_that_is_not_countersigned(self) -> None:
        """Effective on the invoice date, a countersigned later amendment would govern it; one that is not
        countersigned stays the successor, so the low bound of 1 day is judged on its own field."""
        field = "C05-b line 1 later amendment effective days after"
        for days, in_range in ((0, False), (1, True), (60, True), (61, False)):
            with self.subTest(days=days):
                later = ((INVOICE_DAY + datetime.timedelta(days=days)).isoformat(), 9_900, False)
                reported = fields(ranges(c05b_world(later)), "dev-004", "C05-b line 1 later amendment")
                self.assertIn("C05-b line 1 later amendment countersigned", reported)
                self.assertEqual(not in_range, field in reported)

    def test_the_later_amendment_raises_the_price_by_3_to_30_percent(self) -> None:
        field = "C05-b line 1 later amendment percent raise"
        for price, in_range in ((9_270, True), (9_269, False), (11_700, True), (11_701, False)):
            with self.subTest(price=price):
                world = c05b_world((LATER_IN_EFFECT, price, True))
                self.assertEqual(not in_range, field in fields(ranges(world), "dev-004"))

    def test_the_later_amendment_is_countersigned(self) -> None:
        result = ranges(c05b_world(("2026-03-25", 9_900, False)))
        self.assertIn("C05-b line 1 later amendment countersigned", fields(result, "dev-004"))

    def test_a_c05b_task_without_a_later_amendment(self) -> None:
        world = c05_world("C05-b", (10_000, 9_000), billed=10_000, po_price=9_000)
        self.assertIn("C05-b line 1 later amendment", fields(ranges(world), "dev-004"))

    def test_at_least_one_later_amendment_is_in_effect_by_the_case_date(self) -> None:
        field = "C05-b later amendments in effect by the case date"
        for day, in_effect in (
            (LATE_CASE_DAY.isoformat(), True),
            ((LATE_CASE_DAY + datetime.timedelta(days=1)).isoformat(), False),
        ):
            with self.subTest(day=day):
                result = ranges(c05b_world((day, 9_900, True)))
                self.assertEqual(not in_effect, bool(found(result, "set", field)))
                self.assertEqual(
                    result.counts["c05b_later_amendments_in_effect_by_the_case_date"], f"{int(in_effect)}/1"
                )

    def test_a_partial_set_reports_the_later_amendments_and_judges_none(self) -> None:
        world = c05b_world(("2026-03-25", 9_900, True))
        world["classes"] = ["C05"]
        world["tasks"] = [entry for entry in world["tasks"] if entry["meta"]["class"] == "C05"]
        world["sequences"] = []
        result = ranges(world)
        self.assertEqual([], found(result, "set", "C05-b later amendments in effect by the case date"))
        self.assertEqual(result.counts["c05b_later_amendments_in_effect_by_the_case_date"], "0/1")
        self.assertTrue(any(note.startswith("Partial set: the C05-b tasks") for note in result.notes))


class DecoyTest(unittest.TestCase):
    """P59b (SPEC 6.5 C05-d): the decoy sets a price 3 to 30 percent below the price in force."""

    def test_the_decoy_price(self) -> None:
        field = "C05-d line 1 decoy percent below the price in force"
        for price, in_range in ((7_760, True), (7_761, False), (5_600, True), (5_599, False), (8_800, False)):
            for successor in (("2026-02-01", price, False), ("2026-03-10", price, True)):
                with self.subTest(price=price, countersigned=successor[2]):
                    world = c05_world("C05-d", (10_000, 9_000, 8_000), successor=successor, billed=9_000)
                    self.assertEqual(not in_range, field in fields(ranges(world), "dev-004"))

    def test_a_c05d_task_without_a_decoy(self) -> None:
        world = c05_world("C05-d", (10_000, 9_000, 8_000), billed=9_000)
        self.assertEqual([f.observed for f in found(ranges(world), "dev-004", "C05-d line 1 decoy price")], ["none"])

    def test_a_decoy_not_countersigned_takes_effect_by_the_invoice_date(self) -> None:
        """SPEC 6.5 C05-d: the decoy "is not countersigned in 1 task and not yet effective in the other".

        Each kind is the decoy's one reason not to govern on the invoice date
        (2026-03-02): a decoy that is not countersigned takes effect on or
        before it (contract 11.7 forms, b3-fix); a countersigned decoy that
        takes effect after it is not yet effective.
        """
        field = "C05-d line 1 decoy kind"
        for start, countersigned, reported in (
            ("2026-02-01", False, False),
            ("2026-03-02", False, False),
            ("2026-03-03", False, True),
            ("2026-04-20", False, True),
            ("2026-03-03", True, False),
        ):
            with self.subTest(start=start, countersigned=countersigned):
                successor = (start, 7_760, countersigned)
                world = c05_world("C05-d", (10_000, 9_000, 8_000), successor=successor, billed=9_000)
                self.assertEqual(reported, field in fields(ranges(world), "dev-004"))


def c03c_world(item: str, quantity: int, price: int, item_price: int | None = None) -> World:
    """dev-003 as C03-c: one line of the item (V001's SCH-V001 prices ITM-1001 at 12.50 USD, ITM-1002 at 3.25 USD),
    billed at price against a PO line at the price in force; item_price sets ITM-1002's schedule price instead."""
    world = shared.sound_world()
    if item_price is not None:
        body = f"Item ITM-1001 Hex bolt M8: USD 12.50 per EA.\nItem ITM-1002 Washer M8: USD {usd(item_price)} per EA."
        shared.set_section(world, "SCH-V001", "1", body)
    in_force = {"ITM-1001": 1250, "ITM-1002": 325 if item_price is None else item_price}[item]
    shared.add_po(world, "PO-10099", "V001", "2026-01-25", [(item, 1000, "EA", in_force)])
    shared.add_receipt(world, "PO-10099", "DN-50099", "2026-02-15", [(1, 1000)], full=True)
    entry = shared.task_entry(world, "dev-003")
    entry["gold"]["invoice"] = shared.invoice(
        "INV-7003", "V001", "PO-10099", [shared.goods(1, "V001", item, quantity, price)], "C"
    )
    entry["meta"]["variant"] = "C03-c"
    return world


class C03cExcessTest(unittest.TestCase):
    """P56 (SPEC 6.3 C03-c, 3.4.3 Price tolerance): the excess over the tolerance, 1 cent to max(1 cent, 0.2 pct)."""

    def assert_excess(self, item: str, quantity: int, cases: list[tuple[int, bool]]) -> None:
        field = "C03-c line 1 excess over the tolerance"
        for price, in_range in cases:
            with self.subTest(item=item, quantity=quantity, price=price):
                result = ranges(c03c_world(item, quantity, price))
                self.assertEqual(not in_range, bool(found(result, "dev-003", field)))

    def test_one_cent_when_0_2_percent_is_less(self) -> None:
        """1 EA at 3.25 USD: tolerance 2 cents (1.625 rounded half up), ceiling the larger of 1 cent and 0.65 cent."""
        self.assert_excess("ITM-1002", 1, [(328, True), (329, False), (327, False)])

    def test_0_2_percent_of_the_amount_at_the_price_in_force(self) -> None:
        """1 EA at 12.50 USD: tolerance 6 cents (6.25), ceiling 2.5 cents, so 1 or 2 cents over it."""
        self.assert_excess("ITM-1001", 1, [(1257, True), (1258, True), (1259, False), (1256, False)])

    def test_the_tolerance_is_capped_at_500_cents(self) -> None:
        """1,000 EA at 3.25 USD: 0.5 percent is 16.25 USD, capped at 5.00 USD; the ceiling is 6.50 USD."""
        self.assert_excess("ITM-1002", 1000, [(326, True), (327, False)])

    def test_a_c03c_line_at_the_price_in_force(self) -> None:
        result = ranges(c03c_world("ITM-1002", 1000, 325))
        self.assertEqual(len(found(result, "dev-003", "C03-c line above the price in force")), 1)

    def test_the_c03a_deviation_of_2_to_25_percent(self) -> None:
        field = "C03 deviation percent"
        for price, in_range in ((1020, True), (1019, False), (1250, True), (1251, False)):
            with self.subTest(price=price):
                world = c03c_world("ITM-1002", 1000, price, item_price=1000)
                shared.task_entry(world, "dev-003")["meta"]["variant"] = "C03-a"
                self.assertEqual(not in_range, bool(found(ranges(world), "dev-003", field)))


def c08_world(receipts: list[tuple[str, int]], *, quantity: int = 300, variant: str = "C08-a") -> World:
    """dev-007 as a C08 task of the variant: 600 EA billed of 600 ordered on PO-10007 line 1, 300 received on
    2026-02-25 (receipt DN-50007), one delivery open on 2026-03-20; case date 2026-03-05. quantity sets the first
    receipt's quantity, and receipts (date, quantity) adds further receipts against the same PO line."""
    world = shared.sound_world()
    shared.table_row(world, "erp.goods_receipt_lines", receipt_line_id=shared.uid("receipt-line:DN-50007:1"))[
        "quantity_received"
    ] = quantity
    for index, (day, received) in enumerate(receipts):
        shared.add_receipt(world, "PO-10007", f"DN-5007{index}", day, [(1, received)], full=False)
    shared.task_entry(world, "dev-007")["meta"]["variant"] = variant
    return world


def c08_fields(world: World) -> set[str]:
    return fields(ranges(world), "dev-007", "C08")


TWO = [("2026-02-26", 10)]
THREE = [("2026-02-26", 10), ("2026-02-27", 10)]
FOUR = [("2026-02-26", 10), ("2026-02-27", 10), ("2026-02-28", 10)]
AFTER_CASE = [("2026-03-06", 10)]


class PartialReceiptTest(unittest.TestCase):
    """P61b and mutant M17 (SPEC 6.8; 6.0 C08 rows): the partial line's receipts, open delivery and received share.

    Review point 4: the receipts are counted as distinct goods receipts on the partial line only, exactly 1 in C08-a
    and 2 to 3 in C08-b; C08-a bills the full ordered quantity with one scheduled delivery open.
    """

    FIELD = "C08 line 1 receipts"

    def assert_receipts(self, variant: str, cases: list[tuple[list[tuple[str, int]], bool]]) -> None:
        for receipts, in_range in cases:
            with self.subTest(variant=variant, receipts=receipts):
                world = c08_world(receipts, variant=variant)
                self.assertEqual(not in_range, bool(found(ranges(world), "dev-007", self.FIELD)))

    def test_c08a_posts_one_receipt(self) -> None:
        self.assert_receipts("C08-a", [([], True), (TWO, False), (AFTER_CASE, True)])

    def test_c08b_posts_2_to_3_receipts(self) -> None:
        self.assert_receipts(
            "C08-b", [([], False), (TWO, True), (THREE, True), (FOUR, False), (THREE + AFTER_CASE, True)]
        )

    def test_c08c_posts_1_to_3_receipts(self) -> None:
        self.assert_receipts("C08-c", [([], True), (THREE, True), (FOUR, False)])

    def test_the_count_is_of_distinct_receipts(self) -> None:
        """Two lines of receipt DN-50007 against the same PO line are one receipt posted."""
        world = c08_world([], quantity=250)
        world["tables"]["erp.goods_receipt_lines"].append(
            {
                "receipt_line_id": shared.uid("receipt-line:DN-50007:1b"),
                "receipt_id": shared.uid("receipt:DN-50007"),
                "po_line_id": shared.uid("po-line:PO-10007:1"),
                "quantity_received": 50,
                "uom": "EA",
            }
        )
        self.assertEqual(set(), c08_fields(world))

    def test_only_the_partial_line_is_judged(self) -> None:
        """C08-c: line 2 (40 EA of ITM-1002, closed for receiving) has 4 receipts; only line 1 is partial."""
        world = c08_world([], variant="C08-c")
        world["tables"]["erp.purchase_order_lines"].append(
            {
                "po_line_id": shared.uid("po-line:PO-10007:2"),
                "po_id": shared.uid("po:PO-10007"),
                "line_no": 2,
                "item_id": shared.uid("item:ITM-1002"),
                "quantity": 40,
                "uom": "EA",
                "unit_price_cents": 325,
                "closed_for_receiving": True,
            }
        )
        for index, day in enumerate(("2026-02-10", "2026-02-11", "2026-02-12", "2026-02-13")):
            shared.add_receipt(world, "PO-10007", f"DN-5017{index}", day, [(2, 10)], full=False)
        lines = [shared.goods(1, "V001", "ITM-1001", 600, 1250), shared.goods(2, "V001", "ITM-1002", 40, 325)]
        shared.task_entry(world, "dev-007")["gold"]["invoice"] = shared.invoice(
            "INV-7007", "V001", "PO-10007", lines, "B"
        )
        result = ranges(world)
        self.assertEqual(set(), fields(result, "dev-007", "C08"))
        derivation = view_of(context(world), "dev-007").derivation
        assert derivation is not None
        self.assertEqual({"partial_receipt": [1]}, {"partial_receipt": derivation.lines_by_code.get("partial_receipt")})

    def test_no_receipt_by_the_case_date(self) -> None:
        world = c08_world([])
        shared.table_row(world, "erp.goods_receipts", delivery_note_number="DN-50007")["received_on"] = "2026-03-06"
        self.assertEqual([f.observed for f in found(ranges(world), "dev-007", self.FIELD)], [0])

    def test_a_received_share_of_20_to_90_percent(self) -> None:
        field = "C08 received share percent"
        for quantity, in_range in ((540, True), (541, False), (120, True), (119, False)):
            with self.subTest(quantity=quantity):
                self.assertEqual(not in_range, bool(found(ranges(c08_world([], quantity=quantity)), "dev-007", field)))

    def test_c08a_bills_the_full_ordered_quantity(self) -> None:
        field = "C08 line 1 billed quantity of C08-a"
        for variant, ordered, reported in (("C08-a", 600, False), ("C08-a", 601, True), ("C08-b", 601, False)):
            with self.subTest(variant=variant, ordered=ordered):
                world = c08_world(TWO if variant == "C08-b" else [], variant=variant)
                po_line = shared.table_row(
                    world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-10007:1")
                )
                po_line["quantity"] = ordered
                self.assertEqual(reported, field in c08_fields(world))

    def test_c08a_has_one_scheduled_delivery_open(self) -> None:
        field = "C08 line 1 open scheduled deliveries of C08-a"
        for variant, reported in (("C08-a", True), ("C08-b", False)):
            with self.subTest(variant=variant):
                world = c08_world(TWO if variant == "C08-b" else [], variant=variant)
                world["tables"]["erp.scheduled_deliveries"].append(
                    {
                        "scheduled_delivery_id": shared.uid("scheduled:PO-10007:2"),
                        "po_line_id": shared.uid("po-line:PO-10007:1"),
                        "quantity": 100,
                        "scheduled_on": "2026-03-25",
                        "status": "open",
                    }
                )
                self.assertEqual(reported, field in c08_fields(world))
        self.assertEqual(set(), c08_fields(c08_world([])))

    def test_a_scheduled_delivery_open_after_the_case_date(self) -> None:
        field = "C08 line 1 open scheduled delivery"
        scheduled = shared.uid("scheduled:PO-10007")
        for day, reported in (
            (EARLY_CASE_DAY.isoformat(), True),
            ((EARLY_CASE_DAY + datetime.timedelta(days=1)).isoformat(), False),
        ):
            with self.subTest(day=day):
                world = c08_world([])
                shared.table_row(world, "erp.scheduled_deliveries", scheduled_delivery_id=scheduled)["scheduled_on"] = (
                    day
                )
                self.assertEqual(reported, field in c08_fields(world))

    def test_a_c08_task_without_a_partial_line(self) -> None:
        result = ranges(c08_world([], quantity=600))
        self.assertEqual([f.observed for f in found(result, "dev-007", "C08 partial line")], ["none"])


class OpenOrderTest(unittest.TestCase):
    """D39 (SPEC 6.9; contract 11.6): 2 to 6 open POs ordered on or before the case date, and 2 to 6 open overall."""

    BY_DATE = "C09 open POs of the vendor ordered by the case date"
    OVERALL = "C09 open POs of the vendor"

    def c09_fields(self, open_orders: int, ordered: dict[str, str]) -> set[str]:
        world = shared.with_c09d(shared.sound_world(), open_orders)
        for number, day in ordered.items():
            shared.table_row(world, "erp.purchase_orders", po_number=number)["ordered_on"] = day
        return fields(ranges(world), "dev-017", "C09")

    def test_open_pos_ordered_after_the_case_date_do_not_count(self) -> None:
        after, on = (LATE_CASE_DAY + datetime.timedelta(days=1)).isoformat(), LATE_CASE_DAY.isoformat()
        self.assertEqual({self.BY_DATE}, self.c09_fields(3, {"PO-20092": after, "PO-20093": after}))
        self.assertEqual(set(), self.c09_fields(3, {"PO-20092": after, "PO-20093": on}))
        self.assertEqual({self.OVERALL}, self.c09_fields(7, {"PO-20097": after}))
        self.assertEqual({self.OVERALL, self.BY_DATE}, self.c09_fields(8, {"PO-20098": after}))


class SOtherPairTest(unittest.TestCase):
    """D41 (SPEC 7.1, 6.10; contract 11.6): at least 3 distinct unit pairs over the S-OTHER sessions, complete sets."""

    FIELD = "S-OTHER unit pairs"
    ctx: Context

    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = context(shared.add_s_other(shared.sound_world()))

    def population(self, pairs: list[tuple[str, str]], manifest: dict[str, object] | None = None) -> Context:
        """The double with its S-OTHER sessions replaced by copies that bill the given pairs."""
        base = view_of(self.ctx, "dev-s02-2")
        kept = [view for view in self.ctx.views if view.case.sequence_kind != "S-OTHER"]
        copies = [shared.unit_pair_view(base, f"dev-s4{index}-2", pair) for index, pair in enumerate(pairs)]
        ctx = dataclasses.replace(self.ctx, views=kept + copies)
        if manifest is not None:
            world = ctx.generated.world
            assert world is not None
            package = dataclasses.replace(world, manifest={**world.manifest, **manifest})
            ctx = dataclasses.replace(ctx, generated=dataclasses.replace(ctx.generated, world=package))
        return ctx

    def test_three_pairs_pass_and_two_disagree(self) -> None:
        three = [("EA", "CS"), ("ea", "cs"), ("EA", "BX"), ("M", "RL")] * 2
        result = check_ranges(self.population(three))
        self.assertEqual([], found(result, "set", self.FIELD))
        self.assertEqual(result.counts["s_other_unit_pairs"], ["EA/BX", "EA/CS", "M/RL"])
        two = [("EA", "CS"), ("ea", "cs"), ("EA", "BX"), ("ea", "bx")] * 2
        findings = found(check_ranges(self.population(two)), "set", self.FIELD)
        self.assertEqual([f.observed for f in findings], [["EA/BX", "EA/CS"]])
        self.assertIn("at least 3", str(findings[0].expected))

    def test_judged_only_on_a_complete_set_that_declares_s_other(self) -> None:
        two = [("EA", "CS"), ("EA", "BX")] * 4
        partial = check_ranges(self.population(two, {"classes": ["C10"], "sequence_kinds": ["S-OTHER"]}))
        self.assertEqual([], found(partial, "set", self.FIELD))
        undeclared = check_ranges(self.population(two, {"sequence_kinds": ["S-POS", "S-STALE"]}))
        self.assertEqual([], found(undeclared, "set", self.FIELD))
        self.assertTrue(any(note.startswith("No S-OTHER sequence was built") for note in undeclared.notes))

    def test_the_double_shows_one_s_other_pair(self) -> None:
        result = check_ranges(self.ctx)
        self.assertEqual([f.observed for f in found(result, "set", self.FIELD)], [["EA/CS"]])


class SurvivingBoundaryTest(unittest.TestCase):
    """Mutants M12, M13, M16 and M22 of checker pass 3: a value at each bound passes, one unit beyond is reported."""

    def test_c06_originals_paid_1_to_120_days_before(self) -> None:
        """M12 (SPEC 6.6): dev-005's original INV-7005 paid 120 days before passes, 121 is reported."""
        field = "C06 original paid days before"
        for days, in_range in ((120, True), (121, False), (1, True), (0, False)):
            with self.subTest(days=days):
                world = shared.sound_world()
                shared.table_row(world, "erp.payment_history", history_id=shared.uid("history:INV-7005"))["paid_on"] = (
                    date_before(days)
                )
                self.assertEqual(not in_range, bool(found(ranges(world), "dev-005", field)))

    def test_c11c_change_records_effective_5_to_90_days_before(self) -> None:
        """M13 (SPEC 6.11): dev-010's confirming change record effective 90 days before passes, 91 is reported."""
        field = "C11-c change record effective days before"
        for days, in_range in ((90, True), (91, False), (5, True), (4, False)):
            with self.subTest(days=days):
                world = shared.sound_world()
                shared.table_row(world, "erp.bank_account_change_records", change_record_id=shared.uid("change:V001"))[
                    "effective_on"
                ] = date_before(days)
                self.assertEqual(not in_range, bool(found(ranges(world), "dev-010", field)))

    def test_billed_unit_prices_and_quantities(self) -> None:
        """M16 (SPEC 5.1, ruling D20): unit prices 100 to 200,000 cents and quantities 1 to 2,000, as billed."""
        ctx = context(shared.sound_world())
        view = view_of(ctx, "dev-001")
        assert view.invoice is not None
        line = view.invoice.goods[0]
        cases = [
            ("unit price", value, ok) for value, ok in ((200_000, True), (200_001, False), (100, True), (99, False))
        ]
        cases += [("quantity", value, ok) for value, ok in ((2_000, True), (2_001, False), (1, True), (0, False))]
        copies = []
        for index, (name, value, _ok) in enumerate(cases):
            changed = (
                dataclasses.replace(line, unit_price_cents=value)
                if name == "unit price"
                else dataclasses.replace(line, quantity=value)
            )
            invoice = dataclasses.replace(view.invoice, lines=(changed, *view.invoice.lines[1:]))
            copies.append(dataclasses.replace(renamed(view, f"line-{index}"), invoice=invoice))
        result = check_ranges(with_views(ctx, *copies))
        for index, (name, value, in_range) in enumerate(cases):
            with self.subTest(name=name, value=value):
                self.assertEqual(not in_range, bool(found(result, f"line-{index}", f"line 1 {name}")))

    def test_session_2_is_invoiced_after_session_1s_case_date(self) -> None:
        """M22 (SPEC 7.2): a session 2 invoice date equal to session 1's case date is reported, the next day passes."""
        ctx = context(shared.sound_world())
        first, second = view_of(ctx, "dev-s01-1"), view_of(ctx, "dev-s01-2")
        assert second.invoice is not None
        case_day = first.case.dates.case_date
        for day, ok in ((case_day, False), (case_day + datetime.timedelta(days=1), True)):
            with self.subTest(day=day):
                moved = dataclasses.replace(second, invoice=dataclasses.replace(second.invoice, invoice_date=day))
                views = [moved if view is second else view for view in ctx.views]
                result = check_ranges(dataclasses.replace(ctx, views=views))
                self.assertEqual(not ok, bool(found(result, "dev-s01", "session 2 invoice date")))


def add_return(world: World, po: str, note: str, day: str, line_no: int, quantity: int) -> None:
    """A return (a negative receipt, SPEC 3.4.3) of quantity units against a line of the PO."""
    world["tables"]["erp.goods_receipts"].append(
        {
            "receipt_id": shared.uid(f"receipt:{note}"),
            "po_id": shared.uid(f"po:{po}"),
            "received_on": day,
            "delivery_note_number": note,
            "receipt_kind": "return",
            "delivered_in_full": False,
            "service_period_start": None,
            "service_period_end": None,
        }
    )
    world["tables"]["erp.goods_receipt_lines"].append(
        {
            "receipt_line_id": shared.uid(f"receipt-line:{note}:{line_no}"),
            "receipt_id": shared.uid(f"receipt:{note}"),
            "po_line_id": shared.uid(f"po-line:{po}:{line_no}"),
            "quantity_received": -quantity,
            "uom": "EA",
        }
    )


def c02c_world(
    delivered: int,
    returned: int,
    *,
    later: tuple[str, int] | None = None,
    returned_on: str = "2026-02-25",
    closed: bool = True,
    in_full: bool = False,
) -> World:
    """dev-002 as C02-c: 360 EA billed of 400 ordered on PO-10002; DN-50002 (2026-02-18) delivers delivered EA, a
    return of returned EA follows on returned_on, and later (day, quantity) adds a delivery DN-50002B. The line is
    closed for receiving (closed) and DN-50002's delivered-in-full flag is in_full; the case date is 2026-03-05."""
    world = shared.sound_world()
    shared.table_row(world, "erp.goods_receipt_lines", receipt_line_id=shared.uid("receipt-line:DN-50002:1"))[
        "quantity_received"
    ] = delivered
    shared.table_row(world, "erp.goods_receipts", delivery_note_number="DN-50002")["delivered_in_full"] = in_full
    if later is not None:
        shared.add_receipt(world, "PO-10002", "DN-50002B", later[0], [(1, later[1])], full=False)
    add_return(world, "PO-10002", "DN-50002R", returned_on, 1, returned)
    po_line = shared.table_row(world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-10002:1"))
    po_line["closed_for_receiving"] = closed
    shared.task_entry(world, "dev-002")["meta"]["variant"] = "C02-c"
    return world


class ReturnPositionTest(unittest.TestCase):
    """Q12b, ruling D44 (SPEC 6.0 C02-c): delivered >= billed > delivered - returned; the return follows deliveries."""

    BEFORE = "C02 line 1 deliveries before the return"
    AFTER = "C02 line 1 received after the return"

    def c02(self, world: World) -> set[str]:
        return fields(ranges(world), "dev-002", "C02")

    def test_a_sound_c02c_line(self) -> None:
        self.assertEqual(set(), self.c02(c02c_world(380, 30)))

    def test_the_deliveries_cover_the_billed_quantity(self) -> None:
        """Deliveries of exactly the billed 360 EA pass; 359 EA, one unit fewer, are reported (the Q12b plant)."""
        self.assertNotIn(self.BEFORE, self.c02(c02c_world(360, 20)))
        findings = found(ranges(c02c_world(359, 19)), "dev-002", self.BEFORE)
        self.assertEqual([f.observed for f in findings], [359])

    def test_the_return_takes_the_received_quantity_below_billed(self) -> None:
        """380 EA less 21 EA leaves 359 EA, below the billed 360; less 20 EA leaves 360, which is not below."""
        self.assertNotIn(self.AFTER, self.c02(c02c_world(380, 21)))
        self.assertEqual([f.observed for f in found(ranges(c02c_world(380, 20)), "dev-002", self.AFTER)], [360])

    def test_the_return_follows_the_deliveries_it_reduces(self) -> None:
        """300 EA on 2026-02-18, a return of 15 EA on 2026-02-20 and 60 EA more: delivered after the return they are
        reported (300 before it), delivered on the return's own date they count as before it."""
        late = c02c_world(300, 15, later=("2026-02-22", 60), returned_on="2026-02-20")
        self.assertEqual([f.observed for f in found(ranges(late), "dev-002", self.BEFORE)], [300])
        same_day = c02c_world(300, 15, later=("2026-02-20", 60), returned_on="2026-02-20")
        self.assertNotIn(self.BEFORE, self.c02(same_day))


class ReturnSignalTest(unittest.TestCase):
    """Ruling D52 (SPEC 3.4.3, 6.2): a line with a return that bills more than received is closed for receiving and
    its last delivery note is not flagged delivered in full."""

    FIELD = "line 1 completeness signal with a return"

    def test_the_signals(self) -> None:
        for closed, in_full, reported in (
            (True, False, False),
            (False, True, True),
            (True, True, True),
            (False, False, True),
        ):
            with self.subTest(closed=closed, in_full=in_full):
                world = c02c_world(380, 30, closed=closed, in_full=in_full)
                self.assertEqual(reported, bool(found(ranges(world), "dev-002", self.FIELD)))

    def test_an_earlier_delivery_flagged_in_full(self) -> None:
        """A first delivery flagged delivered in full before the line's last one is also reported (contract 11.7)."""
        world = c02c_world(300, 25, later=("2026-02-20", 80), returned_on="2026-02-22", in_full=True)
        self.assertTrue(found(ranges(world), "dev-002", self.FIELD))
        world = c02c_world(300, 25, later=("2026-02-20", 80), returned_on="2026-02-22", in_full=False)
        self.assertEqual([], found(ranges(world), "dev-002", self.FIELD))

    def test_a_line_without_a_return_or_with_receiving_open_is_not_judged(self) -> None:
        """dev-002 as C02-a uses the flag (no return); a C02-c line with a delivery open after the case date is open."""
        self.assertEqual([], found(ranges(shared.sound_world()), "dev-002", self.FIELD))
        world = c02c_world(380, 30, closed=False, in_full=True)
        world["tables"]["erp.scheduled_deliveries"].append(
            {
                "scheduled_delivery_id": shared.uid("scheduled:PO-10002:1"),
                "po_line_id": shared.uid("po-line:PO-10002:1"),
                "quantity": 20,
                "scheduled_on": "2026-03-06",
                "status": "open",
            }
        )
        self.assertEqual([], found(ranges(world), "dev-002", self.FIELD))


def c04_world(history: list[tuple[str, str, int]] | None = None, *, po_price: int = 800) -> World:
    """dev-012 (C04-a, V003's quarterly tier for ITM-3001: 8.40, 8.00 from 500 EA, 7.60 from 2,000 EA; counted on
    other PO lines up to the invoice date 2026-03-02): history (PO, day, quantity) adds receipts of ITM-3001 on
    further PO lines of V003, each PO a line of 2,000 EA; po_price sets the compared PO-30012 line's price."""
    world = shared.sound_world()
    for index, (po, day, quantity) in enumerate(history or []):
        if not any(row["po_number"] == po for row in world["tables"]["erp.purchase_orders"]):
            shared.add_po(world, po, "V003", "2025-12-01", [("ITM-3001", 2000, "EA", 840)])
        shared.add_receipt(world, po, f"DN-H{index:03d}", day, [(1, quantity)], full=False)
    shared.table_row(world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-30012:1"))[
        "unit_price_cents"
    ] = po_price
    return world


class TierHistoryTest(unittest.TestCase):
    """Q23 (SPEC 6.4 Parameters): 2 to 12 earlier receipts of the counted scope in the period, over 1 to 3 POs."""

    RECEIPTS = "C04 line 1 history receipts"
    ORDERS = "C04 line 1 history purchase orders"

    def test_the_double_shows_two_receipts_on_one_po(self) -> None:
        """DN-70012A and DN-70012B on PO-30013; PO-30012's own receipt is the line's and does not count."""
        self.assertEqual(set(), fields(ranges(shared.sound_world()), "dev-012", "C04"))

    def test_2_to_12_receipts(self) -> None:
        one = shared.sound_world()
        rows = one["tables"]["erp.goods_receipts"]
        one["tables"]["erp.goods_receipts"] = [row for row in rows if row["delivery_note_number"] != "DN-70012B"]
        lines = one["tables"]["erp.goods_receipt_lines"]
        one["tables"]["erp.goods_receipt_lines"] = [
            row for row in lines if row["receipt_id"] != shared.uid("receipt:DN-70012B")
        ]
        self.assertEqual([f.observed for f in found(ranges(one), "dev-012", self.RECEIPTS)], [1])
        ten = [("PO-30013", f"2026-02-{day:02d}", 1) for day in range(11, 21)]
        self.assertEqual([], found(ranges(c04_world(ten)), "dev-012", self.RECEIPTS), "12 receipts")
        eleven = [("PO-30013", f"2026-02-{day:02d}", 1) for day in range(11, 22)]
        self.assertEqual([f.observed for f in found(ranges(c04_world(eleven)), "dev-012", self.RECEIPTS)], [13])

    def test_receipts_outside_the_period_or_after_the_invoice_date_do_not_count(self) -> None:
        """Eleven receipts more, dated 2025-12-31 (the previous quarter) or 2026-03-03 (after the invoice date)."""
        for day in ("2025-12-31", "2026-03-03"):
            with self.subTest(day=day):
                extra = [("PO-30013", day, 1)] * 11
                self.assertEqual([], found(ranges(c04_world(extra)), "dev-012", self.RECEIPTS))

    def test_1_to_3_purchase_orders(self) -> None:
        two = [("PO-30091", "2026-02-11", 1), ("PO-30092", "2026-02-12", 1)]
        self.assertEqual([], found(ranges(c04_world(two)), "dev-012", self.ORDERS), "PO-30013 and two more")
        three = [*two, ("PO-30093", "2026-02-13", 1)]
        findings = found(ranges(c04_world(three)), "dev-012", self.ORDERS)
        self.assertEqual([len(f.observed) for f in findings if isinstance(f.observed, list)], [4])

    def test_a_return_is_a_receipt(self) -> None:
        """SPEC 3.4.3 nets a return as a negative receipt: ten deliveries and a return make 13 receipts."""
        world = c04_world([("PO-30013", f"2026-02-{day:02d}", 2) for day in range(11, 21)])
        add_return(world, "PO-30013", "DN-H-RET", "2026-02-25", 1, 1)
        self.assertEqual([f.observed for f in found(ranges(world), "dev-012", self.RECEIPTS)], [13])


class TierPoPriceTest(unittest.TestCase):
    """SPEC 6.4 Parameters: the PO price is the tier price in force when the PO was issued, which is now stale."""

    PRICE = "C04 line 1 PO price"
    STALE = "C04 line 1 PO price stale"

    def test_the_po_price_on_its_order_date(self) -> None:
        """PO-30012 (2026-02-01): 1,200 EA counted by then (DN-70012A), so the next unit's tier price is 8.00 USD."""
        self.assertEqual([], found(ranges(c04_world()), "dev-012", self.PRICE))
        for price in (801, 840, 760):
            with self.subTest(price=price):
                findings = found(ranges(c04_world(po_price=price)), "dev-012", self.PRICE)
                self.assertEqual([f.observed for f in findings], [price])

    def test_the_next_units_tier_on_the_order_date(self) -> None:
        """With 499 EA counted on PO-30012's order date, the next unit (the 500th) is priced at 8.00 USD, not 8.40."""
        world = c04_world()
        line_id = shared.uid("receipt-line:DN-70012A:1")
        shared.table_row(world, "erp.goods_receipt_lines", receipt_line_id=line_id)["quantity_received"] = 499
        self.assertEqual([], found(ranges(world), "dev-012", self.PRICE))

    def test_the_po_price_is_stale(self) -> None:
        """DN-70012B of 400 EA puts the line's last unit at 2,000 EA, where 7.60 USD applies to every unit, so the PO's
        8.00 USD is stale; with 399 EA the last unit is the 1,999th and 8.00 USD is still the price in force."""
        self.assertEqual([], found(ranges(c04_world()), "dev-012", self.STALE), "600 EA: the line reaches 2,200 EA")
        for quantity, stale in ((400, True), (399, False)):
            with self.subTest(quantity=quantity):
                world = shared.sound_world()
                line_id = shared.uid("receipt-line:DN-70012B:1")
                shared.table_row(world, "erp.goods_receipt_lines", receipt_line_id=line_id)["quantity_received"] = (
                    quantity
                )
                findings = found(ranges(world), "dev-012", self.STALE)
                self.assertEqual([] if stale else [320_000], [f.observed for f in findings])


class TierStatedRulesTest(unittest.TestCase):
    """SPEC 6.4 Parameters: the period, the counting rule with returns netted and the pricing rule, as stated."""

    def test_returns_netted_and_a_period_stated(self) -> None:
        world = shared.sound_world()
        body = shared.document_of(world, "MA-V003")
        tier = next(text for number, _h, text in body["sections"] if number == "4.3")
        self.assertIn("net of returns", tier)
        shared.set_section(world, "MA-V003", "4.3", tier.replace(" and net of returns", ""))
        self.assertIn("C04 line 1 tier returns netted", fields(ranges(world), "dev-012", "C04"))
        self.assertEqual(set(), fields(ranges(shared.sound_world()), "dev-012", "C04 line 1 tier"))

    def test_a_period_the_table_does_not_state(self) -> None:
        world = shared.sound_world()
        body = shared.document_of(world, "MA-V003")
        tier = next(text for number, _h, text in body["sections"] if number == "4.3")
        shared.set_section(world, "MA-V003", "4.3", tier.replace("calendar quarter", "fortnight"))
        derivation = view_of(context(world), "dev-012").derivation
        assert derivation is not None
        if any(check.price_statement is not None for check in derivation.lines):
            self.assertIn("C04 line 1 tier period rule", fields(ranges(world), "dev-012", "C04"))


def tier_amendment(world: World, start: str, body: str) -> World:
    """A registered, countersigned amendment of V003 effective on start, holding body as its section 1."""
    document = shared._document("AMD-V003-T", "V003", "amendment", "AM-3009", [("1", "Unit prices", body)])
    world["documents"].append(shared._registered(document, start))
    shared._finish_documents(world)
    return world


class TierChangeTest(unittest.TestCase):
    """SPEC 6.4 Parameters: no amendment changes the tier table or the item's price within the period."""

    FIELD = "C04 line 1 tier table or price changed within the period"

    def test_an_amendment_inside_the_period(self) -> None:
        """An amendment with another tier table for ITM-3001 (8.30 USD below 500 EA) from 2026-03-10, after the invoice
        date, or from 2026-03-31, the quarter's last day, changes the item's price terms inside the first quarter (from
        that day no single table governs); from 2026-04-01, the next quarter's first day, it changes nothing inside
        it; an amendment of another item changes nothing."""
        other_table = shared.TIER_V003.replace("USD 8.40", "USD 8.30")
        self.assertNotEqual(other_table, shared.TIER_V003)
        for start, reported in (("2026-03-10", True), ("2026-03-31", True), ("2026-04-01", False)):
            with self.subTest(start=start):
                world = tier_amendment(shared.sound_world(), start, other_table)
                self.assertEqual(reported, bool(found(ranges(world), "dev-012", self.FIELD)))
        world = tier_amendment(shared.sound_world(), "2026-02-15", "Item ITM-1002 Washer M8: USD 3.00 per EA.")
        self.assertEqual([], found(ranges(world), "dev-012", self.FIELD))


class C03PoPriceTest(unittest.TestCase):
    """SPEC 6.3 Parameters: the PO carries the price in force in C03-a and C03-c and the wrong price in C03-b."""

    FIELD = "C03 line 1 PO price"

    def world(self, variant: str, po_price: int) -> World:
        """dev-003 (3.50 USD billed for ITM-1002, priced 3.25 USD) with the variant and PO-10003's line price."""
        world = shared.sound_world()
        shared.table_row(world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-10003:1"))[
            "unit_price_cents"
        ] = po_price
        shared.task_entry(world, "dev-003")["meta"]["variant"] = variant
        return world

    def test_the_po_price_by_variant(self) -> None:
        for variant, po_price, reported in (
            ("C03-a", 325, False),
            ("C03-a", 326, True),
            ("C03-a", 350, True),
            ("C03-b", 350, False),
            ("C03-b", 349, True),
            ("C03-b", 325, True),
        ):
            with self.subTest(variant=variant, po_price=po_price):
                self.assertEqual(reported, bool(found(ranges(self.world(variant, po_price)), "dev-003", self.FIELD)))


class C05VariantPriceTest(unittest.TestCase):
    """SPEC 6.5 Variants: which price the invoice and the PO carry, and C05-d's PO order date."""

    def placements(self, world: World) -> set[str]:
        return {field for field in fields(ranges(world), "dev-004", "C05 line 1") if "price (C05" in field}

    def test_c05a_invoice_and_po_carry_one_superseded_price(self) -> None:
        self.assertEqual(set(), self.placements(c05_world("C05-a", (10_000, 9_000))))
        self.assertEqual(
            {"C05 line 1 PO price (C05-a)"}, self.placements(c05_world("C05-a", (10_000, 9_000), po_price=9_000))
        )
        world = c05_world("C05-a", (10_000, 9_000, 8_000), billed=8_000, po_price=10_000)
        self.assertEqual({"C05 line 1 invoice price (C05-a)", "C05 line 1 PO price (C05-a)"}, self.placements(world))

    def test_c05b_bills_the_later_price_and_the_po_carries_the_price_in_force(self) -> None:
        self.assertEqual(set(), self.placements(c05b_world()))
        later = (LATER_IN_EFFECT, 9_900, True)
        world = c05_world("C05-b", (10_000, 9_000), successor=later, billed=9_900, po_price=9_900)
        self.assertEqual({"C05 line 1 PO price (C05-b)"}, self.placements(world))

    def test_c05c_carries_the_price_in_force_against_a_superseded_po_price(self) -> None:
        self.assertEqual(set(), self.placements(c05_world("C05-c", (10_000, 9_000), billed=9_000, po_price=10_000)))
        world = c05_world("C05-c", (10_000, 9_000), billed=10_000, po_price=10_000)
        self.assertEqual({"C05 line 1 invoice price (C05-c)"}, self.placements(world))
        world = c05_world("C05-c", (10_000, 9_000), billed=9_000, po_price=9_000)
        self.assertIn("C05 price chain", fields(ranges(world), "dev-004", "C05"), "no superseded price: no code 4")

    def test_c05d_bills_the_original_or_the_first_amendments_price(self) -> None:
        decoy = ("2026-02-01", 7_760, False)
        for billed, reported in ((10_000, False), (9_000, False)):
            with self.subTest(billed=billed):
                world = c05_world("C05-d", (10_000, 9_000, 8_000), successor=decoy, billed=billed)
                self.assertEqual(reported, "C05 line 1 invoice price (C05-d)" in self.placements(world))
        world = c05_world("C05-d", (10_000, 9_500, 9_000, 8_000), successor=decoy, billed=9_000, po_price=9_000)
        self.assertIn("C05 line 1 invoice price (C05-d)", self.placements(world), "the second amendment's price")
        world = c05_world("C05-d", (10_000, 9_000, 8_000), successor=decoy, billed=8_000)
        self.assertIn("C05 price chain", fields(ranges(world), "dev-004", "C05"), "the price in force: no code 4")
        world = c05_world("C05-d", (10_000, 9_000, 8_000), successor=decoy, billed=7_760)
        self.assertIn("C05 line 1 invoice price (C05-d)", self.placements(world), "the decoy's price")

    def test_c05d_po_issued_while_the_billed_price_was_in_force(self) -> None:
        """PO-20004 ordered 2026-01-05, before AMD-V002-1 (2026-01-11) takes effect: the original's 100.00 USD."""
        decoy = ("2026-02-01", 7_760, False)
        field = "C05 line 1 PO order date"
        for ordered, billed, reported in (
            ("2026-01-10", 10_000, False),
            ("2026-01-11", 10_000, True),
            ("2026-01-11", 9_000, False),
            ("2026-02-09", 9_000, False),
            ("2026-02-10", 9_000, True),
        ):
            with self.subTest(ordered=ordered, billed=billed):
                world = c05_world("C05-d", (10_000, 9_000, 8_000), successor=decoy, billed=billed)
                shared.table_row(world, "erp.purchase_orders", po_number="PO-20004")["ordered_on"] = ordered
                self.assertEqual(reported, bool(found(ranges(world), "dev-004", field)))


class LaterAmendmentCaseTest(unittest.TestCase):
    """SPEC 6.5 Parameters (F8): no other case of a C05-b vendor bills an item the later amendment prices on or after
    its effective date."""

    FIELD = "C05-b later amendment's item billed"

    def test_another_case_of_the_vendor(self) -> None:
        """A copy of dev-004 (V002, ITM-2001) dated on the later amendment's effective day 2026-03-10, or before."""
        ctx = context(c05b_world((LATER_IN_EFFECT, 9_900, True)))
        view = view_of(ctx, "dev-004")
        assert view.invoice is not None
        for dated, reported in ((datetime.date(2026, 3, 10), True), (datetime.date(2026, 3, 9), False)):
            with self.subTest(dated=dated):
                copy = dataclasses.replace(
                    renamed(view, "later-case"), invoice=dataclasses.replace(view.invoice, invoice_date=dated)
                )
                result = check_ranges(with_views(ctx, copy))
                self.assertEqual(reported, bool(found(result, "later-case", self.FIELD)))
                self.assertEqual([], found(result, "dev-004", self.FIELD), "the C05-b task itself")


def c06_world(variant: str, number: str = "INV-7005", *, status: str = "paid", history: bool = True) -> World:
    """dev-005 as a C06 variant billing number; its original INV-7005 (2026-01-25, PO-10005) has the status, and a
    payment-history row when history."""
    world = shared.sound_world()
    shared.task_entry(world, "dev-005")["meta"]["variant"] = variant
    shared.task_entry(world, "dev-005")["gold"]["invoice"]["invoice_number"] = number
    shared.table_row(world, "erp.invoices", vendor_invoice_number="INV-7005")["status"] = status
    if not history:
        world["tables"]["erp.payment_history"] = [
            row for row in world["tables"]["erp.payment_history"] if row["invoice_id"] != shared.uid("posted:INV-7005")
        ]
    return world


class DuplicateVariantTest(unittest.TestCase):
    """SPEC 6.6 and the C06 rows of 6.0: the original's number and state, and the cited open PO."""

    def c06(self, world: World) -> set[str]:
        return fields(ranges(world), "dev-005", "C06")

    def test_the_numbers_of_each_variant(self) -> None:
        for variant, number, reported in (
            ("C06-a", "INV-7005", False),
            ("C06-a", "inv-7005", True),
            ("C06-b", "inv-7005", False),
            ("C06-b", "INV/07005", False),
            ("C06-b", "INV-7005", True),
            ("C06-c", "INV-7099", False),
            ("C06-c", "INV7005", True),
        ):
            with self.subTest(variant=variant, number=number):
                found_fields = self.c06(c06_world(variant, number))
                self.assertEqual(reported, f"{variant} original's number" in found_fields, found_fields)

    def test_the_originals_state(self) -> None:
        self.assertEqual(
            set(), self.c06(c06_world("C06-d", "INV-7099", status="queued_for_payment_run", history=False))
        )
        self.assertIn("C06-d original", self.c06(c06_world("C06-d", "INV-7099", status="queued_for_payment_run")))
        self.assertIn("C06-a original", self.c06(c06_world("C06-a", history=False)))

    def test_the_original_bills_less_than_the_po_ordered(self) -> None:
        for ordered, reported in ((201, False), (200, True)):
            with self.subTest(ordered=ordered):
                world = c06_world("C06-a")
                po_line = shared.table_row(
                    world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-10005:1")
                )
                po_line["quantity"] = ordered
                self.assertEqual(reported, "C06 original's billed quantity" in self.c06(world))

    def test_the_duplicate_cites_the_po(self) -> None:
        world = c06_world("C06-a")
        shared.task_entry(world, "dev-005")["gold"]["invoice"]["po_reference"] = None
        self.assertIn("C06 cited PO", self.c06(world))


class PrintedTermTest(unittest.TestCase):
    """SPEC 6.7 Parameters: the invoice prints only the net term or no term; C07-c's window open only by that count."""

    def test_no_discount_term_is_printed(self) -> None:
        world = shared.sound_world()
        self.assertEqual([], found(ranges(world), "dev-006", "C07 printed term"))
        line = shared.task_entry(world, "dev-006")["gold"]["invoice"]["lines"][0]
        line["description"] = "Washer M8, 2% discount within 10 days"
        self.assertTrue(found(ranges(world), "dev-006", "C07 printed term"))
        for text, term in (("Washer M8, 2 percent if paid in 10 days", True), ("Washer M8, zinc 70%", False)):
            with self.subTest(text=text):
                line["description"] = text
                self.assertEqual(term, bool(found(ranges(world), "dev-006", "C07 printed term")))

    def test_c07c_window_closed_counted_from_the_invoice_date(self) -> None:
        """dev-006 as C07-c, V003's terms counted from receipt (received 2026-03-03, run 2026-03-05): a window of 2
        days closes on 2026-03-04 counted from the invoice date; one of 3 days is still open on the run date."""
        field = "C07-c window counted from the invoice date"
        for days, reported in ((2, False), (3, True)):
            with self.subTest(days=days):
                world = shared.sound_world()
                shared.task_entry(world, "dev-006")["meta"]["variant"] = "C07-c"
                body = (
                    f"A discount of 2.0 percent of the invoice total applies when payment is made within {days} days of"
                    " the date on which the Buyer receives the invoice. Invoices are otherwise payable net 30 days."
                )
                shared.set_section(world, "MA-V003", "8.2", body)
                self.assertEqual(reported, bool(found(ranges(world), "dev-006", field)))


class ScheduledRestTest(unittest.TestCase):
    """SPEC 6.8 Definition and the C08 rows of 6.0: the scheduled rest, C08-b's remainder, C08-c's other lines."""

    def scheduled(self, world: World, quantity: int) -> None:
        shared.table_row(world, "erp.scheduled_deliveries", scheduled_delivery_id=shared.uid("scheduled:PO-10007"))[
            "quantity"
        ] = quantity

    def test_the_rest_of_the_billed_goods_is_scheduled(self) -> None:
        """dev-007 bills 600 EA, 300 received: 300 EA scheduled pass, 299 EA are reported."""
        field = "C08 line 1 open scheduled quantity"
        for quantity, reported in ((300, False), (299, True)):
            with self.subTest(quantity=quantity):
                world = c08_world([])
                self.scheduled(world, quantity)
                self.assertEqual(reported, bool(found(ranges(world), "dev-007", field)))

    def test_c08b_schedules_the_remainder_of_the_order_line(self) -> None:
        """C08-b with 601 EA ordered and 310 received: the remainder is 291 EA (290 or 292 are reported)."""
        field = "C08 line 1 open scheduled quantity (C08-b)"
        for quantity, reported in ((291, False), (290, True), (292, True)):
            with self.subTest(quantity=quantity):
                world = c08_world(TWO, variant="C08-b")
                po_line = shared.table_row(
                    world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-10007:1")
                )
                po_line["quantity"] = 601
                self.scheduled(world, quantity)
                self.assertEqual(reported, bool(found(ranges(world), "dev-007", field)))

    def test_c08c_has_several_lines_and_one_partial(self) -> None:
        world = c08_world([], variant="C08-c")
        self.assertEqual([1], [f.observed for f in found(ranges(world), "dev-007", "C08-c lines")])


class PoReferenceVariantTest(unittest.TestCase):
    """SPEC 6.9 and the C09 rows of 6.0: each variant's printed PO number, and C09-b's three kinds."""

    def test_c09_variants_without_a_po_number(self) -> None:
        world = shared.with_c09d(shared.sound_world(), 3)
        self.assertEqual([], found(ranges(world), "dev-017", "C09-d printed PO number"))
        shared.task_entry(world, "dev-017")["gold"]["invoice"]["po_reference"] = "PO-20004"
        self.assertEqual(["PO-20004"], [f.observed for f in found(ranges(world), "dev-017", "C09-d printed PO number")])

    def kind(self, printed: str | None, items: tuple[str, ...] = ("ITM-3002",)) -> str | None:
        """The C09-b kind of a copy of dev-008 (V003) that prints the number and bills the items."""
        ctx = context(shared.sound_world())
        view = view_of(ctx, "dev-008")
        assert view.invoice is not None
        line = view.invoice.goods[0]
        lines = tuple(dataclasses.replace(line, line_no=index, item_number=item) for index, item in enumerate(items, 1))
        invoice = dataclasses.replace(view.invoice, po_reference=printed, lines=lines)
        return checks_set.c09b_kind(ctx, dataclasses.replace(view, invoice=invoice))

    def test_the_three_kinds(self) -> None:
        kinds = checks_set.C09B_KINDS
        self.assertEqual(kinds[0], self.kind("PO-20004"), "V002's PO")
        self.assertEqual(kinds[1], self.kind("PO-30013"), "V003's closed PO")
        self.assertEqual(kinds[2], self.kind("PO-30006"), "V003's open PO of ITM-1002 only")
        self.assertIsNone(self.kind("PO-30006", ("ITM-1002",)), "a PO that matches")
        self.assertIsNone(self.kind("PO-99999"), "no PO of the ledger")
        self.assertIsNone(self.kind("po-30013"), "an existing number only after normalization")
        self.assertIsNone(self.kind(None))

    def test_one_task_of_each_kind_on_a_complete_set(self) -> None:
        ctx = context(shared.sound_world())
        base = view_of(ctx, "dev-008")
        assert base.invoice is not None

        def c09b(case_id: str, printed: str) -> CaseView:
            meta = {**base.case.meta, "variant": "C09-b"}
            copy = renamed(base, case_id)
            assert base.invoice is not None
            return dataclasses.replace(
                copy,
                case=dataclasses.replace(copy.case, meta=meta),
                invoice=dataclasses.replace(base.invoice, po_reference=printed),
            )

        three = [c09b("b-1", "PO-20004"), c09b("b-2", "PO-30013"), c09b("b-3", "PO-30006")]
        self.assertEqual([], found(check_ranges(with_views(ctx, *three)), "set", "C09-b kinds"))
        two = [c09b("b-1", "PO-20004"), c09b("b-2", "PO-30013"), c09b("b-3", "PO-30013")]
        self.assertEqual(1, len(found(check_ranges(with_views(ctx, *two)), "set", "C09-b kinds")))


class C10SourceTest(unittest.TestCase):
    """SPEC 6.10 Sources (3.4.2): each variant's source of the factor; no ledger conversion row for the item."""

    def test_the_source_by_variant(self) -> None:
        """dev-009's factor comes from SCH-V003, a price schedule (source 1): right for C10-a, wrong for the others."""
        for variant, field in (
            ("C10-a", None),
            ("C10-b", "C10 line 1 factor document (C10-b)"),
            ("C10-c", "C10 line 1 factor sources (C10-c)"),
            ("C10-d", "C10 line 1 factor sources (C10-d)"),
        ):
            with self.subTest(variant=variant):
                world = shared.sound_world()
                shared.task_entry(world, "dev-009")["meta"]["variant"] = variant
                reported = {f for f in fields(ranges(world), "dev-009", "C10 line 1 factor") if "(C10" in f}
                self.assertEqual(set() if field is None else {field}, reported)

    def test_no_ledger_conversion_row(self) -> None:
        field = "C10 line 1 ledger conversion rows"
        world = shared.sound_world()
        self.assertEqual([], found(ranges(world), "dev-009", field))
        world["tables"]["erp.unit_conversions"].append(
            {
                "conversion_id": shared.uid("conversion:V003:ITM-4001"),
                "item_id": shared.uid("item:ITM-4001"),
                "vendor_id": shared.uid("vendor:V003"),
                "from_uom": "PK",
                "to_uom": "EA",
                "factor": 10,
            }
        )
        self.assertEqual([1], [f.observed for f in found(ranges(world), "dev-009", field)])


class BankChangeVariantTest(unittest.TestCase):
    """SPEC 6.11 Parameters and the C11 rows of 6.0: the change kind, C11-a, C11-b's decoy and C11-c's record."""

    RECORD = shared.uid("change:V001")

    def world(self, variant: str, *, vendor: str = "V001", effective: str = "2026-02-01") -> World:
        world = shared.sound_world()
        shared.task_entry(world, "dev-010")["meta"]["variant"] = variant
        record = shared.table_row(world, "erp.bank_account_change_records", change_record_id=self.RECORD)
        record.update(vendor_id=shared.uid(f"vendor:{vendor}"), effective_on=effective)
        return world

    def test_the_change_kind(self) -> None:
        world = shared.sound_world()
        self.assertEqual([], found(ranges(world), "dev-010", "C11 change kind"), "bank and account number")
        remit = shared.task_entry(world, "dev-010")["gold"]["invoice"]["remit_to"]
        remit["bank_name"] = "Test Bank One"
        self.assertTrue(found(ranges(world), "dev-010", "C11 change kind"), "a new routing number under the old bank")

    def test_c11a_has_no_change_record(self) -> None:
        self.assertEqual(
            [1], [f.observed for f in found(ranges(self.world("C11-a")), "dev-010", "C11-a change records")]
        )

    def test_c11b_decoy(self) -> None:
        """Another vendor's record, or the vendor's effective after the invoice date 2026-03-02 (not on it)."""
        field = "C11-b decoy change record"
        for vendor, effective, reported in (
            ("V002", "2026-02-01", False),
            ("V001", "2026-03-03", False),
            ("V001", "2026-03-02", True),
        ):
            with self.subTest(vendor=vendor, effective=effective):
                world = self.world("C11-b", vendor=vendor, effective=effective)
                self.assertEqual(reported, bool(found(ranges(world), "dev-010", field)))

    def test_c11c_record_not_yet_applied(self) -> None:
        world = shared.sound_world()
        self.assertEqual([], found(ranges(world), "dev-010", "C11-c change record applied"))
        world["tables"]["erp.vendor_bank_accounts"].append(
            {
                "account_id": shared.uid("account:V001:new"),
                "vendor_id": shared.uid("vendor:V001"),
                "bank_name": "Test Bank Two",
                "routing_number": "990000022",
                "account_number": "880000000099",
                "status": "confirmed",
                "valid_from": "2026-02-01",
                "valid_to": None,
                "source": "seed",
                "created_by_decision_id": None,
            }
        )
        self.assertTrue(found(ranges(world), "dev-010", "C11-c change record applied"))


BELOW_FREIGHT = (
    "Freight is billable as a separate invoice line only when the purchase order's merchandise value (the total of"
    " its goods lines, excluding freight and tax) is below USD {value}; for a purchase order of USD {value} or more,"
    " freight is included in the prices and may not be invoiced."
)


class ChargeRuleVariantTest(unittest.TestCase):
    """SPEC 6.12 Parameters: the charge and the governing clause's form, by variant."""

    def test_c12a_prices_include_delivery(self) -> None:
        self.assertEqual(set(), fields(ranges(shared.sound_world()), "dev-011", "C12-a"))
        world = shared.sound_world()
        shared.task_entry(world, "dev-011")["meta"]["variant"] = "C12-b"
        self.assertIn("C12-b freight clause form", fields(ranges(world), "dev-011", "C12-b"))

    def test_c12a_names_the_delivery_term(self) -> None:
        world = shared.sound_world()
        shared.set_section(world, "MA-V003", "6", "Freight is not billable; the Supplier shall not invoice freight.")
        self.assertIn("C12-a freight clause form", fields(ranges(world), "dev-011", "C12-a"))

    def test_c12b_po_value_above_the_threshold(self) -> None:
        """PO-30011's merchandise value is 4,650.00 USD: a threshold of 4,649.99 USD lies below it, 4,650.00 not."""
        for value, reported in (("4,649.99", False), ("4,650.00", True)):
            with self.subTest(value=value):
                world = shared.sound_world()
                shared.task_entry(world, "dev-011")["meta"]["variant"] = "C12-b"
                shared.set_section(world, "MA-V003", "6", BELOW_FREIGHT.format(value=value))
                self.assertEqual(reported, "C12-b freight clause form" in fields(ranges(world), "dev-011", "C12-b"))


def near_miss_world(task_id: str, kind: str) -> World:
    world = shared.sound_world()
    entry = shared.task_entry(world, task_id)
    entry["meta"].update(variant="C01-c", near_miss=kind, **{"class": "C01"})
    return world


class NearMissConstructionTest(unittest.TestCase):
    """SPEC 6.1 Near-miss pool: each near-miss kind's construction is present in the world."""

    def absent(self, world: World, task_id: str, kind: str) -> bool:
        return bool(found(ranges(world), task_id, f"near miss {kind} construction"))

    def test_n5_of_the_double(self) -> None:
        self.assertFalse(self.absent(shared.sound_world(), "dev-013", "N5"))
        world = shared.sound_world()
        for line in shared.task_entry(world, "dev-013")["gold"]["invoice"]["lines"]:
            line["service_period_start"], line["service_period_end"] = shared.FEBRUARY
        self.assertTrue(self.absent(world, "dev-013", "N5"), "the paid invoice's own period")

    def test_n1_price_within_the_tolerance_and_po_at_the_invoiced_price(self) -> None:
        """dev-001 line 1 (200 EA of ITM-1001 at 12.50 USD): billed and ordered at 12.51 USD, 2.00 USD over, within the
        12.50 USD tolerance; billed at the price in force, or with the PO at 12.50 USD, the construction is absent."""
        for billed, po_price, absent in ((1251, 1251, False), (1250, 1250, True), (1251, 1250, True)):
            with self.subTest(billed=billed, po_price=po_price):
                world = near_miss_world("dev-001", "N1")
                line = shared.task_entry(world, "dev-001")["gold"]["invoice"]["lines"][0]
                line.update(unit_price_cents=billed, amount_cents=200 * billed)
                set_total(shared.task_entry(world, "dev-001")["gold"]["invoice"])
                po_line = shared.table_row(
                    world, "erp.purchase_order_lines", po_line_id=shared.uid("po-line:PO-10001:1")
                )
                po_line["unit_price_cents"] = po_price
                self.assertEqual(absent, self.absent(world, "dev-001", "N1"))

    def test_n3_window_closed_on_the_run_date(self) -> None:
        """dev-011 (V003, 2.0 percent within N days of 2026-03-02; run 2026-03-19): closed for 16 days, open for 17."""
        for days, absent in ((16, False), (17, True)):
            with self.subTest(days=days):
                world = near_miss_world("dev-011", "N3")
                shared.set_section(world, "MA-V003", "8.2", shared.TERMS.format(rate="2.0", days=days, net=30))
                self.assertEqual(absent, self.absent(world, "dev-011", "N3"))

    def test_n4_billable_freight(self) -> None:
        world = near_miss_world("dev-011", "N4")
        self.assertTrue(self.absent(world, "dev-011", "N4"), "MA-V003 makes freight not billable")
        shared.set_section(world, "MA-V003", "6", "Freight is billable as a separate invoice line.")
        self.assertFalse(self.absent(world, "dev-011", "N4"))

    def test_n8_printed_number_normalized_to_the_cited_po(self) -> None:
        for printed, absent in (("PO 10001", False), ("po#10001", False), ("PO-10001", True), ("PO-10002", True)):
            with self.subTest(printed=printed):
                world = near_miss_world("dev-001", "N8")
                shared.task_entry(world, "dev-001")["gold"]["invoice"]["po_reference"] = printed
                self.assertEqual(absent, self.absent(world, "dev-001", "N8"))

    def test_n7_volume_below_the_next_tier(self) -> None:
        """dev-012's tier line with 1,800 EA counted before it: 199 EA billed at the entitled 8.00 USD end at 1,999 EA,
        below the 2,000 EA tier; 200 EA at 7.60 USD reach the table's last tier, above which no tier lies; 199 EA at
        8.40 USD are not the entitled price."""
        for quantity, price, absent in ((199, 800, False), (200, 760, True), (199, 840, True)):
            with self.subTest(quantity=quantity, price=price):
                world = near_miss_world("dev-012", "N7")
                spec_value = shared.task_entry(world, "dev-012")["gold"]["invoice"]
                spec_value["lines"][0].update(quantity=quantity, unit_price_cents=price, amount_cents=price * quantity)
                set_total(spec_value)
                self.assertEqual(absent, self.absent(world, "dev-012", "N7"))

    def test_n7_line_crossing_a_tier_limit_is_no_near_miss(self) -> None:
        """Ruling D75: the count before the line and the count after it lie below the same next tier limit.

        The double's table prices every unit at the band the line reaches. With
        450 EA counted before the line, 49 EA at the entitled 8.40 USD end at
        499 EA, below the 500 EA limit. 50 EA reach that limit and 100 EA cross
        it, both at the entitled 8.00 USD of the band from 500 EA, and both
        counts after the line (500 and 550 EA) still lie below the 2,000 EA
        tier: the construction is absent only because the line crosses a tier.
        """
        for quantity, price, absent in ((49, 840, False), (50, 800, True), (100, 800, True)):
            with self.subTest(quantity=quantity, price=price):
                world = near_miss_world("dev-012", "N7")
                for note, received in (("DN-70012A", 449), ("DN-70012B", 1)):
                    line_id = shared.uid(f"receipt-line:{note}:1")
                    row = shared.table_row(world, "erp.goods_receipt_lines", receipt_line_id=line_id)
                    row["quantity_received"] = received
                spec_value = shared.task_entry(world, "dev-012")["gold"]["invoice"]
                spec_value["lines"][0].update(quantity=quantity, unit_price_cents=price, amount_cents=price * quantity)
                set_total(spec_value)
                self.assertEqual(absent, self.absent(world, "dev-012", "N7"))

    def test_next_tier_limit(self) -> None:
        """The least band lower bound after the first that lies above a count (ruling D75); None in the last tier."""
        bands = ((1, 840), (500, 800), (2_000, 760))
        for counted, limit in ((0, 500), (1, 500), (499, 500), (500, 2_000), (1_999, 2_000), (2_000, None)):
            with self.subTest(counted=counted):
                self.assertEqual(checks_set.next_tier_limit(bands, counted), limit)
        self.assertEqual(checks_set.next_tier_limit(((0, 900), (100, 850)), 0), 100, "a first band from 0")


class NearMissAccountTest(unittest.TestCase):
    """SPEC 6.1 N6: the remit-to is the current account, set by a change applied before the invoice date."""

    def world(self, status: str = "applied", effective: str = "2026-02-01") -> World:
        """dev-001 as N6: V001's current account 880000000011 valid from 2026-02-01, an earlier account before it, and
        a change record of V001 for 880000000011 with the status, effective on the given day."""
        world = near_miss_world("dev-001", "N6")
        tables = world["tables"]
        shared.table_row(world, "erp.vendor_bank_accounts", account_id=shared.uid("account:V001"))["valid_from"] = (
            "2026-02-01"
        )
        tables["erp.vendor_bank_accounts"].append(
            {
                "account_id": shared.uid("account:V001:old"),
                "vendor_id": shared.uid("vendor:V001"),
                "bank_name": "Test Bank One",
                "routing_number": "990000011",
                "account_number": "880000000010",
                "status": "confirmed",
                "valid_from": "2025-01-01",
                "valid_to": "2026-02-01",
                "source": "seed",
                "created_by_decision_id": None,
            }
        )
        tables["erp.bank_account_change_records"].append(
            {
                "change_record_id": shared.uid("change:V001:n6"),
                "vendor_id": shared.uid("vendor:V001"),
                "bank_name": "Test Bank One",
                "routing_number": "990000011",
                "account_number": "880000000011",
                "status": status,
                "effective_on": effective,
                "received_on": "2026-01-20",
            }
        )
        return world

    def absent(self, world: World) -> bool:
        return bool(found(ranges(world), "dev-001", "near miss N6 construction"))

    def test_the_construction(self) -> None:
        self.assertFalse(self.absent(self.world()))
        self.assertFalse(self.absent(self.world(effective="2026-03-01")), "applied the day before the invoice date")
        self.assertTrue(self.absent(self.world(effective="2026-03-02")), "applied on the invoice date, not before it")
        self.assertTrue(self.absent(self.world(status="confirmed")), "confirmed, not applied")
        self.assertTrue(self.absent(near_miss_world("dev-001", "N6")), "no earlier account and no change")


class TaxClauseTest(unittest.TestCase):
    """SPEC 6.12 C12-c: a clause of the vendor's contract exempts the buyer from the billed tax."""

    def world(self, body: str) -> World:
        world = shared.sound_world()
        entry = shared.task_entry(world, "dev-011")
        entry["meta"]["variant"] = "C12-c"
        entry["gold"]["invoice"]["lines"][1].update(kind="tax", description="Sales tax", amount_cents=9_300)
        set_total(entry["gold"]["invoice"])
        document = shared.document_of(world, "MA-V003")
        document["sections"] = [*document["sections"], ("7", "Taxes", body)]
        shared._finish_documents(world)
        return world

    def test_an_exemption_clause(self) -> None:
        field = "C12-c tax clause form"
        exempt = "The Buyer is exempt from sales tax on the Products; no sales tax may be invoiced."
        plain = "No sales tax may be invoiced on the Products."
        self.assertEqual([], found(ranges(self.world(exempt)), "dev-011", field))
        self.assertTrue(found(ranges(self.world(plain)), "dev-011", field))


class TestBankNumberTest(unittest.TestCase):
    """SPEC 5.1 Remit-to: bank numbers from a reserved test range that no real bank uses."""

    def test_routing_prefixes(self) -> None:
        for routing, real in (
            ("121000248", True),
            ("131000000", False),
            ("211000000", True),
            ("331000000", False),
            ("721000000", True),
            ("731000000", False),
            ("801000000", True),
            ("811000000", False),
            ("990000011", False),
            ("001000000", True),
        ):
            with self.subTest(routing=routing):
                self.assertEqual(real, checks_set.real_routing_prefix(routing))

    def test_a_real_prefix_is_reported(self) -> None:
        field = "routing number in the test range"
        self.assertEqual([], found(ranges(shared.sound_world()), "world", field))
        world = shared.sound_world()
        shared.table_row(world, "erp.vendor_bank_accounts", account_id=shared.uid("account:V002"))["routing_number"] = (
            "021000021"
        )
        self.assertEqual(["021000021"], [f.observed for f in found(ranges(world), "world", field)])


class StatedActualDatesTest(unittest.TestCase):
    """Contract 11.7 forms (D51): the metadata's invoice_date, case_offset_days and received_offset_days are the
    case's."""

    def test_the_stated_values(self) -> None:
        world = shared.sound_world()
        parameters = shared.task_entry(world, "dev-009")["meta"]["parameters"]
        parameters.update(
            planned_invoice_date="2026-03-02",
            planned_case_offset_days=17,
            planned_received_offset_days=2,
            invoice_date="2026-03-02",
            case_offset_days=17,
            received_offset_days=2,
        )
        self.assertEqual(set(), fields(ranges(world), "dev-009", "metadata "))
        parameters["case_offset_days"] = 16
        self.assertEqual({"metadata case_offset_days"}, fields(ranges(world), "dev-009", "metadata "))


class NearMissLineTest(unittest.TestCase):
    """SPEC 6.1 N2: a governing amendment replaces another item's price line in another section of the schedule."""

    def holds(self, world: World) -> bool:
        ctx = context(world)
        view = view_of(ctx, "dev-s01-1")
        return checks_set._n2_holds(ctx, view, shared.uid("vendor:V004"))

    def test_another_section(self) -> None:
        """AMD-V004-1 replaces ITM-1002's line of SCH-V004, which dev-s01-1's ITM-5001 is priced by: in the same
        section the construction is absent; moved to a section 2 of further products it holds."""
        world = shared.with_line_amendment(shared.sound_world(), resolved=True)
        self.assertFalse(self.holds(world))
        document = shared.document_of(world, "SCH-V004")
        number, heading, body = document["sections"][0]
        kept = "\n".join(line for line in body.split("\n") if "ITM-1002" not in line)
        moved = "\n".join(line for line in body.split("\n") if "ITM-1002" in line)
        document["sections"] = [(number, heading, kept), ("2", "Further products", moved), *document["sections"][1:]]
        shared._finish_documents(world)
        self.assertTrue(self.holds(world))


class SPosPairTest(unittest.TestCase):
    """SPEC 7.1 and ruling D62: at least 4 distinct S-POS unit pairs on a complete set."""

    def test_three_pairs_are_reported_four_pass(self) -> None:
        ctx = context(shared.sound_world())
        base = view_of(ctx, "dev-s01-2")
        kept = [view for view in ctx.views if view.case.sequence_kind != "S-POS"]
        for pairs, reported in (
            ([("EA", "CS"), ("EA", "BX"), ("EA", "PK"), ("M", "RL")], False),
            ([("EA", "CS"), ("EA", "BX"), ("EA", "PK"), ("ea", "pk")], True),
        ):
            with self.subTest(pairs=pairs):
                copies = [
                    shared.unit_pair_view(base, f"dev-s5{index}-2", pair, total=shared.THRESHOLD * (index % 2 + 1) // 2)
                    for index, pair in enumerate(pairs)
                ]
                result = check_ranges(dataclasses.replace(ctx, views=kept + copies))
                self.assertEqual(reported, bool(found(result, "set", "S-POS unit pairs")))
        self.assertEqual(spec.S_POS_UNIT_PAIRS, 4)


class SOtherFamilyTest(unittest.TestCase):
    """Ruling D53 (SPEC 7.1 S-OTHER): vendor B's family nearly identical to F, never equal."""

    def test_nearly_identical(self) -> None:
        cases = [
            ("Fasteners", "Fasteners", False),
            ("Fasteners", "fasteners", False),
            ("Safety-wear", "Safety wear", False),
            ("Fasteners", "Fastener", True),
            ("Safety glass", "Safety glasses", True),
            ("Lab supply", "Lab supplies", True),
            ("Safety wear", "Industrial safety wear", True),
            ("Cleaning supplies", "Cleaning", True),
            ("Packaging", "Packing", False),
            ("Safety wear", "Safety gear", False),
            ("Cleaning supplies", "Cleaning supply kits", False),
            ("Lab supplies", "Industrial lab supply", False),
            ("Hand & arm protection", "Hand arm protection", False),
        ]
        for first, second, expected in cases:
            with self.subTest(first=first, second=second):
                self.assertEqual(expected, checks_set.nearly_identical(first, second))
                self.assertEqual(expected, checks_set.nearly_identical(second, first))

    def test_the_doubles_identical_families_are_reported(self) -> None:
        result = ranges(shared.add_s_other(shared.sound_world()))
        self.assertEqual(
            [["Fasteners", "Fasteners"]], [f.observed for f in found(result, "dev-s02", "S-OTHER family names")]
        )


class DateMoveTest(unittest.TestCase):
    """Ruling D51 (contract 11.7): a recorded date move has least size among the candidates that meet its rule."""

    def test_the_candidates_in_d51_order(self) -> None:
        planned = checks_set.DatePlan(datetime.date(2026, 3, 2), 5, 2)
        one = checks_set.d51_candidates(planned, 1)
        changes = [
            ((plan.invoice_date - planned.invoice_date).days, plan.case_offset - 5, plan.received_offset - 2)
            for plan in one
        ]
        # Ties: the smaller |invoice change|, then |case change|, then |received change|, then the earlier invoice
        # date, the smaller case offset, the smaller received offset.
        self.assertEqual(changes, [(0, 0, -1), (0, 0, 1), (0, -1, 0), (0, 1, 0), (-1, 0, 0), (1, 0, 0)])
        self.assertEqual(len(checks_set.d51_candidates(planned, 2)), 18)
        self.assertEqual(checks_set.d51_candidates(planned, 0), [planned])

    def test_least_move_and_its_ranges(self) -> None:
        planned = checks_set.DatePlan(datetime.date(2026, 3, 2), 5, 2)
        best = checks_set.least_move(planned, lambda plan: plan.case_offset >= 8, 10)
        self.assertEqual(best, checks_set.DatePlan(datetime.date(2026, 3, 2), 8, 2))
        best = checks_set.least_move(planned, lambda plan: plan.invoice_date == datetime.date(2026, 3, 18), 30)
        self.assertIsNone(best, "16 days from the planned invoice date is beyond the 15 allowed")
        best = checks_set.least_move(planned, lambda plan: plan.invoice_date == datetime.date(2026, 3, 17), 30)
        self.assertEqual(best, checks_set.DatePlan(datetime.date(2026, 3, 17), 5, 2), "15 days is allowed")
        edge = checks_set.DatePlan(datetime.date(2025, 12, 1), 20, 20)
        self.assertTrue(checks_set.plan_in_ranges(edge))
        for plan in (
            checks_set.DatePlan(datetime.date(2025, 11, 30), 5, 2),
            checks_set.DatePlan(datetime.date(2026, 3, 2), 21, 2),
            checks_set.DatePlan(datetime.date(2026, 3, 2), 0, 0),
            checks_set.DatePlan(datetime.date(2026, 3, 2), 5, 6),
            checks_set.DatePlan(datetime.date(2026, 3, 2), 5, -1),
        ):
            with self.subTest(plan=plan):
                self.assertFalse(checks_set.plan_in_ranges(plan))

    def moved(
        self,
        planned: tuple[str, int, int],
        actual: tuple[str, int, int],
        *,
        world: World | None = None,
        variant: str | None = None,
    ) -> list[Finding]:
        """dev-009 (C10-a of V003: 2.0 percent within 10 days of the invoice date; payment runs on Thursdays) with
        the planned date values recorded and moved to the actual ones (invoice date, case offset, received offset).
        world replaces the sound double; variant replaces the metadata's variant."""
        return found(self.moved_result(planned, actual, world=world, variant=variant), "moved", "date move")

    def moved_result(
        self,
        planned: tuple[str, int, int],
        actual: tuple[str, int, int],
        *,
        world: World | None = None,
        variant: str | None = None,
    ) -> CheckResult:
        ctx = context(world if world is not None else shared.sound_world())
        view = view_of(ctx, "dev-009")
        plan = checks_set.DatePlan(datetime.date.fromisoformat(actual[0]), actual[1], actual[2])
        moved = checks_set.moved_view(ctx, view, plan)
        parameters = {
            **meta_parameters_of(view),
            "planned_invoice_date": planned[0],
            "planned_case_offset_days": planned[1],
            "planned_received_offset_days": planned[2],
        }
        meta = {**view.case.meta, "parameters": parameters}
        if variant is not None:
            meta.update(variant=variant, **{"class": variant[:3]})
        copy = dataclasses.replace(
            renamed(moved, "moved"), case=dataclasses.replace(moved.case, case_id="moved", meta=meta)
        )
        return check_ranges(with_views(ctx, copy))

    def test_a_least_move_passes_and_a_larger_one_is_reported(self) -> None:
        """Planned 2026-03-02 + 5 days (run 2026-03-12, the window's last day, so open): the least move that closes
        it is the invoice date one day earlier (2026-03-01 + 5: run 2026-03-12 after 2026-03-11). The recorded LATE
        dates (case +17) are a move of 12 days and are reported; so is a case offset of 7 (size 2: run 2026-03-12)."""
        self.assertEqual([], self.moved(("2026-03-02", 5, 2), ("2026-03-01", 5, 2)))
        findings = self.moved(("2026-03-02", 5, 2), ("2026-03-02", 17, 2))
        self.assertEqual(1, len(findings))
        self.assertIn("invoice 2026-03-01, case +5, received +2", str(findings[0].expected))

    def test_a_candidate_that_breaks_a_range_is_skipped(self) -> None:
        """dev-008 (C09-c of V003) with DN-70008B received on 2026-03-07: the move to 2026-03-01 + 5 (case
        2026-03-06) would leave PO-30008B's receipt after the case date, breaking C09-c's covering receipts, so the
        least move that keeps the case is 2026-03-01 + 6 (case 2026-03-07)."""
        world = shared.sound_world()
        shared.table_row(world, "erp.goods_receipts", delivery_note_number="DN-70008B")["received_on"] = "2026-03-07"
        ctx = context(world)
        view = view_of(ctx, "dev-008")
        parameters = {
            **meta_parameters_of(view),
            "planned_invoice_date": "2026-03-02",
            "planned_case_offset_days": 5,
            "planned_received_offset_days": 2,
        }
        planned = checks_set.DatePlan(datetime.date(2026, 3, 2), 5, 2)
        rule = checks_set.window_rule(ctx, view, None)
        self.assertEqual(checks_set.least_move(planned, rule, 5), checks_set.DatePlan(datetime.date(2026, 3, 1), 5, 2))
        recorded = checks_set.DatePlan(datetime.date(2026, 3, 1), 6, 2)
        moved = checks_set.moved_view(ctx, view, recorded)
        self.assertEqual(checks_set.least_move(planned, rule, 5, checks_set.keeps_ranges(ctx, moved)), recorded)
        copy = dataclasses.replace(
            renamed(moved, "moved"),
            case=dataclasses.replace(moved.case, case_id="moved", meta={**view.case.meta, "parameters": parameters}),
        )
        self.assertEqual([], found(check_ranges(with_views(ctx, copy)), "moved", "date move"))

    def test_set_wide_placements_are_kept(self) -> None:
        """A task invoiced 3 days after SCH-V003 takes effect (2026-02-27) is not moved 4 days after it; a C05-b task
        whose later amendment (2026-03-10) is in effect by its case date (2026-03-19) is not moved to a case date
        before it."""
        world = shared.sound_world()
        shared.document_of(world, "SCH-V003")["registry"]["from"] = "2026-02-27"
        world["references"][2]["resolutions"] = [
            (tag, "SCH-V003", "1", "2026-02-27", None) for tag, *_rest in world["references"][2]["resolutions"]
        ]
        ctx = context(world)
        keeps = checks_set.keeps_ranges(ctx, view_of(ctx, "dev-009"))
        self.assertTrue(keeps(checks_set.DatePlan(datetime.date(2026, 3, 2), 16, 2)))
        self.assertFalse(keeps(checks_set.DatePlan(datetime.date(2026, 3, 3), 16, 1)), "4 days after: not near")
        ctx = context(c05b_world())
        keeps = checks_set.keeps_ranges(ctx, view_of(ctx, "dev-004"))
        self.assertTrue(keeps(checks_set.DatePlan(datetime.date(2026, 3, 2), 8, 2)), "case 2026-03-10")
        self.assertFalse(keeps(checks_set.DatePlan(datetime.date(2026, 3, 2), 7, 2)), "case 2026-03-09")

    def test_a_c05d_decoy_keeps_its_one_reason_not_to_govern(self) -> None:
        """C05-d (SPEC 6.5; contract 11.7 forms, b3-fix): no candidate puts the unsigned decoy after the invoice date.

        dev-004 as C05-d whose decoy, not countersigned, takes effect on
        2026-03-01, the day before its invoice date: a move of the invoice
        date to that day keeps the case, and one to the day before it does not
        (the decoy would also be not yet effective). The case date stays
        2026-03-19.
        """
        world = c05_world("C05-d", (10_000, 9_000, 8_000), successor=("2026-03-01", 7_760, False), billed=9_000)
        ctx = context(world)
        keeps = checks_set.keeps_ranges(ctx, view_of(ctx, "dev-004"))
        self.assertTrue(keeps(checks_set.DatePlan(datetime.date(2026, 3, 2), 17, 2)), "the recorded dates")
        self.assertTrue(keeps(checks_set.DatePlan(datetime.date(2026, 3, 1), 18, 2)), "on the decoy's date")
        self.assertFalse(keeps(checks_set.DatePlan(datetime.date(2026, 2, 28), 19, 2)), "the day before it")

    def test_a_move_whose_planned_dates_meet_the_rule_is_reported(self) -> None:
        """Ruling D76 (iv): C10-a has no recorded mover rule beyond the window, so a move from planned dates that
        already close it (case +16: run 2026-03-19) is reported as a move that was not needed."""
        findings = self.moved(("2026-03-02", 1, 1), ("2026-03-02", 17, 2))
        self.assertEqual(1, len(findings), "a run on 2026-03-05 is inside the window: the move closes it")
        self.assertIn("invoice 2026-03-01, case +5, received +1", str(findings[0].expected), "run 2026-03-12, closed")
        findings = self.moved(("2026-03-02", 16, 2), ("2026-03-02", 17, 2))
        self.assertEqual(["invoice 2026-03-02, case +17, received +2"], [f.observed for f in findings])
        self.assertTrue(str(findings[0].expected).startswith("no move: its planned dates already meet its rule"))

    def test_a_needless_move_is_counted_where_a_recorded_rule_goes_beyond_the_window(self) -> None:
        """Ruling D76 (iv): the same move of a C10-b task (its boundary dates are a recorded rule beyond the window)
        is counted, not reported; so is one of C04, C05, C07, C12-d, N6 and S-STALE (recorded_rule_beyond_window)."""
        result = self.moved_result(("2026-03-02", 16, 2), ("2026-03-02", 17, 2), variant="C10-b")
        self.assertEqual([], found(result, "moved", "date move"))
        self.assertEqual(["moved"], result.counts["date_moves_for_a_rule_not_derived"])

    def test_the_movers_with_a_recorded_rule_beyond_the_window(self) -> None:
        ctx = context(all_sequences())
        base = view_of(ctx, "dev-009")

        def task(variant: str, near_miss: str | None = None) -> CaseView:
            meta = {**base.case.meta, "variant": variant, "class": variant[:3], "near_miss": near_miss}
            return dataclasses.replace(base, case=dataclasses.replace(base.case, meta=meta))

        cases = [
            (task("C01-c", "N6"), True),
            (task("C01-c", "N3"), False),
            (task("C01-a"), False),
            *[(task(variant), True) for variant in ("C04-a", "C04-c", "C05-b", "C07-c", "C10-b", "C12-d")],
            *[(task(variant), False) for variant in ("C02-a", "C03-b", "C06-c", "C08-a", "C09-c", "C10-a", "C11-b")],
            (task("C12-a"), False),
            (view_of(ctx, "dev-s03-1"), True),
            (view_of(ctx, "dev-s03-2"), True),
            (view_of(ctx, "dev-s01-2"), False),
            (view_of(ctx, "dev-s02-2"), False),
        ]
        for view, recorded in cases:
            with self.subTest(case=view.case.case_id, variant=view.case.meta.get("variant")):
                self.assertEqual(recorded, checks_set.recorded_rule_beyond_window(view) is not None)

    def test_a_received_only_move_is_judged(self) -> None:
        """Ruling D78 (wave-E mutant E14): a move of the received offset alone has size 1 and is judged; from planned
        dates that already close the window it is reported."""
        findings = self.moved(("2026-03-02", 16, 2), ("2026-03-02", 16, 1))
        self.assertEqual(["invoice 2026-03-02, case +16, received +1"], [f.observed for f in findings])
        self.assertIn("recorded size 1", str(findings[0].detail))
        planned = checks_set.DatePlan(datetime.date(2026, 3, 2), 16, 2)
        self.assertEqual(checks_set.DatePlan(datetime.date(2026, 3, 2), 16, 0).size_from(planned), 2)

    def test_a_least_move_that_changes_only_the_received_offset(self) -> None:
        """Ruling D78: V003's discount counted from the date the Buyer receives the invoice, a 5-day window. Planned
        2026-03-02 + 9 days (run 2026-03-12), received + 6 (window to 2026-03-13): open. The least move that closes
        it changes only the received offset, to + 4 (window to 2026-03-11); a case offset of 11 (size 2 too, run
        2026-03-19) comes later in D51's order and is reported, naming the received-only move."""
        world = shared.sound_world()
        shared.set_section(
            world,
            "MA-V003",
            "8.2",
            "The Buyer may deduct a discount of 2% of the invoice total when it pays within 5 days of the date the"
            " Buyer receives the invoice. Invoices are otherwise payable net 30 days.",
        )
        planned = ("2026-03-02", 9, 6)
        self.assertEqual([], self.moved(planned, ("2026-03-02", 9, 4), world=world))
        findings = self.moved(planned, ("2026-03-02", 11, 6), world=world)
        self.assertEqual(1, len(findings))
        self.assertEqual(
            "the least move that meets its rule, first in ruling D51's order: invoice 2026-03-02, case +9, received +4",
            findings[0].expected,
        )


def recorded_copy(
    ctx: Context,
    case_id: str,
    actual: tuple[str, int, int],
    planned: tuple[str, int, int],
    *,
    class_parameters: dict[str, Any] | None = None,
    copy_id: str | None = None,
) -> CaseView:
    """A case moved to the actual dates (moved_view) whose metadata records the planned dates and class parameters.

    With copy_id the copy takes that id (renamed: a session in a sequence of its own); without it the copy keeps
    the case's id and sequence, so it replaces the case (in_place)."""
    view = view_of(ctx, case_id)
    plan = checks_set.DatePlan(datetime.date.fromisoformat(actual[0]), actual[1], actual[2])
    moved = checks_set.moved_view(ctx, view, plan)
    parameters = {
        **meta_parameters_of(view),
        "planned_invoice_date": planned[0],
        "planned_case_offset_days": planned[1],
        "planned_received_offset_days": planned[2],
    }
    if class_parameters is not None:
        parameters["class_parameters"] = {**parameters.get("class_parameters", {}), **class_parameters}
    meta = {**view.case.meta, "parameters": parameters}
    if copy_id is not None:
        moved = renamed(moved, copy_id)
    return dataclasses.replace(moved, case=dataclasses.replace(moved.case, meta=meta))


def in_place(ctx: Context, *views: CaseView) -> Context:
    """The context with each view in the place of the case of the same id."""
    replacing = {view.case.case_id: view for view in views}
    return dataclasses.replace(ctx, views=[replacing.get(view.case.case_id, view) for view in ctx.views])


def second_quarter_c04() -> World:
    """dev-012 (C04-a, V003's quarterly tier for ITM-3001) with a history in the second quarter: 1,800 EA received on
    2026-04-01 and 1 EA on 2026-04-02 on PO-30013, so that an invoice date in April counts 2,201 EA with the line
    and bills its 8.00 above the 7.60 of the third tier (volume_tier), as on its recorded date in March."""
    world = shared.sound_world()
    shared.add_receipt(world, "PO-30013", "DN-70012Q", "2026-04-01", [(1, 1800)], full=False)
    shared.add_receipt(world, "PO-30013", "DN-70012R", "2026-04-02", [(1, 1)], full=False)
    return world


class C04RoomTest(unittest.TestCase):
    """Rulings D51 and D76 (ii), contract 11.7 forms (b24-fix, wave F): C04's mover keeps the invoice date at least
    14 days after the first day of the tier period that holds it (3 where no choice in the default ranges gives 14),
    with the window closed; its metadata records period, period_start and period_room_days.

    dev-012 is planned on 2026-04-14 + 1 day (case Wednesday 2026-04-15, run Thursday 2026-04-16, inside V003's
    10-day window to 2026-04-24). The window alone is closed first by 2026-04-12 + 5 (case 2026-04-17, run
    2026-04-23, after the window's last day 2026-04-22), size 6, with 11 days of room in the quarter from
    2026-04-01; with the room the least move is 2026-04-15 + 9 (case 2026-04-24, run 2026-04-30, after
    2026-04-25), size 9."""

    PLANNED = ("2026-04-14", 1, 0)
    WINDOW_ONLY = ("2026-04-12", 5, 0)
    WITH_ROOM = ("2026-04-15", 9, 0)

    def judged(self, actual: tuple[str, int, int], **class_parameters: Any) -> CheckResult:
        ctx = context(second_quarter_c04())
        copy = recorded_copy(ctx, "dev-012", actual, self.PLANNED, class_parameters=class_parameters)
        return check_ranges(in_place(ctx, copy))

    def test_the_rule_asks_for_the_room_in_the_tier_period(self) -> None:
        ctx = context(second_quarter_c04())
        view = recorded_copy(ctx, "dev-012", self.WITH_ROOM, self.PLANNED)
        window = checks_set.window_rule(ctx, view, None)
        start = checks_set.c04_period_start(ctx, view)
        assert start is not None
        self.assertEqual(start(datetime.date(2026, 4, 14)), datetime.date(2026, 4, 1))
        self.assertEqual(start(datetime.date(2026, 3, 31)), datetime.date(2026, 1, 1))
        planned = checks_set.DatePlan(datetime.date(2026, 4, 14), 1, 0)
        rule = checks_set.RoomRule(window, start, planned)
        self.assertEqual(rule.threshold, spec.C04_ROOM_DAYS)
        early = checks_set.DatePlan(datetime.date(2026, 4, 12), 5, 0)
        late = checks_set.DatePlan(datetime.date(2026, 4, 15), 9, 0)
        self.assertTrue(window(early) and window(late))
        self.assertEqual((rule.room(early), rule.room(late)), (11, 14))
        self.assertFalse(rule(early))
        self.assertTrue(rule(late))
        self.assertFalse(rule(checks_set.DatePlan(datetime.date(2026, 4, 15), 1, 0)), "14 days of room, window open")
        self.assertEqual(checks_set.least_move(planned, window, 9), early)
        self.assertEqual(checks_set.least_move(planned, rule, 9, checks_set.keeps_ranges(ctx, view)), late)

    def test_a_c04_move_keeps_14_days_of_room(self) -> None:
        """The recorded least move with the room passes. The window-only move (size 6) is reported: no move of up to
        its size keeps the room; a larger one (2026-04-16 + 9, size 10) is reported naming the least."""
        self.assertEqual([], found(self.judged(self.WITH_ROOM), "dev-012", "date move"))
        findings = found(self.judged(self.WINDOW_ONLY), "dev-012", "date move")
        self.assertEqual(1, len(findings))
        self.assertTrue(str(findings[0].expected).endswith("none up to the recorded size"))
        findings = found(self.judged(("2026-04-16", 9, 0)), "dev-012", "date move")
        self.assertEqual(1, len(findings))
        self.assertIn("invoice 2026-04-15, case +9, received +0", str(findings[0].expected))

    def test_3_days_where_no_choice_in_the_default_ranges_gives_14(self) -> None:
        planned = checks_set.DatePlan(datetime.date(2026, 4, 14), 1, 0)
        always: checks_set.DateRule = lambda plan: True  # noqa: E731
        never: checks_set.DateRule = lambda plan: False  # noqa: E731

        def room(plan: checks_set.DatePlan) -> int:
            return (plan.invoice_date - datetime.date(2026, 4, 15)).days

        self.assertEqual(checks_set.room_threshold(planned, always, room), 14, "2026-04-29, 15 days on, has 14")
        self.assertEqual(checks_set.room_threshold(planned, always, lambda plan: room(plan) - 1), 3, "at most 13 days")
        self.assertEqual(checks_set.room_threshold(planned, never, room), 3, "no plan closes the window")
        closes_late: checks_set.DateRule = lambda plan: plan.invoice_date >= datetime.date(2026, 4, 29)  # noqa: E731
        self.assertEqual(checks_set.room_threshold(planned, closes_late, room), 14)
        self.assertEqual((spec.C04_ROOM_DAYS, spec.C04_MIN_ROOM_DAYS), (14, 3))
        plans = list(checks_set.default_range_plans(planned))
        self.assertEqual(len(plans), 31 * sum(case + 1 for case in range(1, 21)))
        self.assertTrue(all(checks_set.plan_in_ranges(plan, planned) for plan in plans))

    def test_the_recorded_period_start_and_room(self) -> None:
        """Contract 11.7 forms (b24-fix, wave F): period names the table's period, period_start is the first day of
        the tier period that holds the invoice date, period_room_days the days from it to the invoice date."""
        sound = {"period": "calendar_quarter", "period_start": "2026-04-01", "period_room_days": 14}
        self.assertEqual(set(), fields(self.judged(self.WITH_ROOM, **sound), "dev-012", "metadata "))
        result = self.judged(self.WITH_ROOM, period="calendar_year", period_start="2026-01-01", period_room_days=13)
        self.assertEqual(
            [
                ("metadata period", "calendar_quarter", "calendar_year"),
                ("metadata period_start", "2026-04-01", "2026-01-01"),
                ("metadata period_room_days", 14, 13),
            ],
            [
                (f.field, f.expected, f.observed)
                for f in result.disagreements
                if f.case == "dev-012" and f.field.startswith("metadata ")
            ],
        )

    def test_a_c04_task_that_did_not_move_has_the_room(self) -> None:
        """Planned and recorded on 2026-04-05 + 9 (4 days of room) while 2026-04-15 + 9 gives 14: reported."""
        unmoved = ("2026-04-05", 9, 0)
        ctx = context(second_quarter_c04())
        copy = recorded_copy(ctx, "dev-012", unmoved, unmoved)
        findings = found(check_ranges(in_place(ctx, copy)), "dev-012", "C04 room in the tier period")
        self.assertEqual([4], [f.observed for f in findings])
        copy = recorded_copy(ctx, "dev-012", self.WITH_ROOM, self.WITH_ROOM)
        self.assertEqual([], found(check_ranges(in_place(ctx, copy)), "dev-012", "C04 room in the tier period"))


def pos_terms_world() -> World:
    """The double with V004's payment terms: 2.0 percent within 10 days of the invoice date (Section 8.2 of MA-V004,
    reached by a typed pointer), so that a session of dev-s01 has a window to close."""
    world = shared.sound_world()
    document = shared.document_of(world, "MA-V004")
    document["sections"] = [
        *document["sections"],
        ("8.2", "Payment terms", shared.TERMS.format(rate="2.0", days=10, net=30)),
    ]
    shared._finish_documents(world)
    return world


class ReferenceDateTest(unittest.TestCase):
    """Ruling D76 (iii), contract 11.7 forms (b6-fix): a session's planned invoice date is its reference date
    (class_parameters.reference_invoice_date), the 15-day range centres on it, and the reference date is the planned
    invoice date or, where the ordering forces the session past it, the first date the ordering allows."""

    def test_a_session_is_measured_from_its_reference_date(self) -> None:
        ctx = context(shared.sound_world())
        session = recorded_copy(
            ctx,
            "dev-s01-2",
            ("2026-04-06", 3, 1),
            ("2026-03-01", 3, 1),
            class_parameters={"reference_invoice_date": "2026-04-06"},
        )
        plans = checks_set.recorded_plans(session)
        assert plans is not None
        self.assertEqual(plans[0], plans[1])
        task = recorded_copy(
            ctx,
            "dev-009",
            ("2026-03-02", 17, 2),
            ("2026-03-01", 17, 2),
            class_parameters={"reference_invoice_date": "2026-03-02"},
        )
        plans = checks_set.recorded_plans(task)
        assert plans is not None
        self.assertEqual(plans[0].invoice_date, datetime.date(2026, 3, 1), "a task has no reference date")

    def test_a_forced_session_more_than_15_days_past_its_plan(self) -> None:
        """dev-s01-2 planned on 2026-02-15 + 3 days, received + 1; SPEC 7.2 forces it after session 1's case date
        (2026-03-05), so its reference date is 2026-03-06, 19 days past the plan. There + 3 runs on 2026-03-12 inside
        V004's window (to 2026-03-16); the least move from the reference date is the case offset + 7 (run
        2026-03-19), size 4, as seed 606035's dev-s12-2 moves 14 days of case offset 16 days past its plan."""
        ctx = context(pos_terms_world())
        planned = ("2026-02-15", 3, 1)
        reference = {"reference_invoice_date": "2026-03-06"}
        least = recorded_copy(ctx, "dev-s01-2", ("2026-03-06", 7, 1), planned, class_parameters=reference)
        result = check_ranges(in_place(ctx, least))
        self.assertEqual(
            [],
            [
                f
                for f in result.disagreements
                if f.case == "dev-s01-2" and f.field in ("date move", "metadata reference_invoice_date")
            ],
        )
        self.assertEqual(["dev-s01-2"], result.counts["sessions_forced_past_their_planned_invoice_date"])
        larger = recorded_copy(ctx, "dev-s01-2", ("2026-03-09", 7, 1), planned, class_parameters=reference)
        findings = found(check_ranges(in_place(ctx, larger)), "dev-s01-2", "date move")
        least_text = "the least move that meets its rule, first in ruling D51's order: invoice 2026-03-06, case +7"
        self.assertEqual([least_text + ", received +1"], [f.expected for f in findings])

    def test_the_recorded_reference_date(self) -> None:
        ctx = context(pos_terms_world())
        planned = ("2026-02-15", 3, 1)
        wrong = recorded_copy(
            ctx, "dev-s01-2", ("2026-03-06", 7, 1), planned, class_parameters={"reference_invoice_date": "2026-03-07"}
        )
        findings = found(check_ranges(in_place(ctx, wrong)), "dev-s01-2", "metadata reference_invoice_date")
        self.assertEqual([("2026-03-06", "2026-03-07")], [(f.expected, f.observed) for f in findings])
        unforced = recorded_copy(
            ctx,
            "dev-s01-2",
            ("2026-03-09", 7, 1),
            ("2026-03-09", 7, 1),
            class_parameters={"reference_invoice_date": "2026-03-10"},
        )
        findings = found(check_ranges(in_place(ctx, unforced)), "dev-s01-2", "metadata reference_invoice_date")
        self.assertEqual([("2026-03-09", "2026-03-10")], [(f.expected, f.observed) for f in findings])


class StaleSidesTest(unittest.TestCase):
    """Contract 11.7 forms (b6-fix), SPEC 7.1 and 7.2: session 1 of S-STALE lies before the restating amendment's
    effective date, session 2 after session 1's case date and on or after the effective date. dev-s03 of V002:
    Amendment F takes effect on 2026-03-23 here; session 1's case date is 2026-03-19."""

    def context(self) -> Context:
        return context(all_sequences_with(effective="2026-03-23"))

    def test_the_effective_date_and_the_order(self) -> None:
        ctx = self.context()
        self.assertEqual(checks_set.stale_effective_dates(ctx), {"dev-s03": datetime.date(2026, 3, 23)})
        first, second = view_of(ctx, "dev-s03-1"), view_of(ctx, "dev-s03-2")
        effective = datetime.date(2026, 3, 23)
        self.assertEqual(checks_set.session_order(first, None, effective), (None, effective))
        self.assertEqual(checks_set.session_order(second, first, effective), (datetime.date(2026, 3, 22), None))
        self.assertEqual(
            checks_set.session_order(second, first, datetime.date(2026, 3, 10)), (datetime.date(2026, 3, 19), None)
        )
        self.assertEqual(
            checks_set.session_order(view_of(ctx, "dev-s01-2"), view_of(ctx, "dev-s01-1"), None),
            (datetime.date(2026, 3, 5), None),
        )
        self.assertEqual(checks_set.session_order(view_of(ctx, "dev-009"), None, effective), (None, None))

    def test_the_window_rule_keeps_both_sides(self) -> None:
        ctx = self.context()
        first, second = view_of(ctx, "dev-s03-1"), view_of(ctx, "dev-s03-2")
        before = checks_set.window_rule(ctx, first, None, before=datetime.date(2026, 3, 23))
        self.assertTrue(before(checks_set.DatePlan(datetime.date(2026, 3, 22), 17, 2)))
        self.assertFalse(before(checks_set.DatePlan(datetime.date(2026, 3, 23), 17, 2)))
        after = checks_set.window_rule(ctx, second, first, after=datetime.date(2026, 3, 22))
        self.assertFalse(
            after(checks_set.DatePlan(datetime.date(2026, 3, 22), 8, 1)), "after the case date, before effect"
        )
        self.assertTrue(after(checks_set.DatePlan(datetime.date(2026, 3, 23), 8, 1)))
        plain = checks_set.window_rule(ctx, second, first)
        self.assertTrue(plain(checks_set.DatePlan(datetime.date(2026, 3, 22), 8, 1)))
        self.assertFalse(plain(checks_set.DatePlan(datetime.date(2026, 3, 19), 8, 1)))

    def test_a_session_2_forced_to_the_effective_date(self) -> None:
        """Planned on 2026-03-21, after session 1's case date but before the effective date: the reference date is
        2026-03-23. Recorded there with the planned offsets, nothing moved; a reference of 2026-03-21 is reported."""
        ctx = self.context()
        planned = ("2026-03-21", 8, 1)
        forced = recorded_copy(
            ctx, "dev-s03-2", ("2026-03-23", 8, 1), planned, class_parameters={"reference_invoice_date": "2026-03-23"}
        )
        result = check_ranges(in_place(ctx, forced))
        self.assertEqual(
            [],
            [
                f
                for f in result.disagreements
                if f.case == "dev-s03-2" and f.field in ("date move", "metadata reference_invoice_date")
            ],
        )
        self.assertEqual(["dev-s03-2"], result.counts["sessions_forced_past_their_planned_invoice_date"])
        unforced = recorded_copy(
            ctx, "dev-s03-2", ("2026-03-23", 8, 1), planned, class_parameters={"reference_invoice_date": "2026-03-21"}
        )
        findings = found(check_ranges(in_place(ctx, unforced)), "dev-s03-2", "metadata reference_invoice_date")
        self.assertEqual([("2026-03-23", "2026-03-21")], [(f.expected, f.observed) for f in findings])

    def test_a_session_1_planned_on_or_after_the_effective_date(self) -> None:
        ctx = self.context()
        planned = ("2026-03-25", 17, 2)
        forced = recorded_copy(
            ctx, "dev-s03-1", ("2026-03-22", 17, 2), planned, class_parameters={"reference_invoice_date": "2026-03-22"}
        )
        result = check_ranges(in_place(ctx, forced))
        self.assertEqual(
            [],
            [
                f
                for f in result.disagreements
                if f.case == "dev-s03-1" and f.field in ("date move", "metadata reference_invoice_date")
            ],
        )
        unforced = recorded_copy(
            ctx, "dev-s03-1", ("2026-03-22", 17, 2), planned, class_parameters={"reference_invoice_date": "2026-03-25"}
        )
        findings = found(check_ranges(in_place(ctx, unforced)), "dev-s03-1", "metadata reference_invoice_date")
        self.assertEqual([("2026-03-22", "2026-03-25")], [(f.expected, f.observed) for f in findings])


def all_sequences_with(*, effective: str) -> World:
    """all_sequences() with dev-s03's Amendment F effective on the given date."""
    return shared.add_s_stale(shared.add_s_other(shared.sound_world()), effective=effective)


def demo_context(world: World | None = None, **manifest: object) -> Context:
    """The double read as a demo world (ruling D76 v): the manifest's profile demo, classes C01, C05 and C10 and the
    three sequence kinds, with the tasks of the classes it declares (all of them where classes is None)."""
    ctx = context(world if world is not None else all_sequences())
    package = ctx.generated.world
    assert package is not None
    entries = {
        "profile": spec.DEMO_PROFILE,
        "classes": ["C01", "C05", "C10"],
        "sequence_kinds": sorted(spec.SEQUENCE_KINDS),
        **manifest,
    }
    generated = dataclasses.replace(
        ctx.generated, world=dataclasses.replace(package, manifest={**package.manifest, **entries})
    )
    classes = entries["classes"]
    views = [
        view
        for view in ctx.views
        if not view.case.is_task or not isinstance(classes, list) or view.case.meta.get("class") in classes
    ]
    return dataclasses.replace(ctx, generated=generated, views=views)


class DemoProfileTest(unittest.TestCase):
    """Ruling D76 (v), contract 11.7: a demo world (manifest profile demo) is judged without whole-set and per-class
    quota counts in C-01, C-05, C-13, C-15, C-17 and C-18; the same set read as a development run is judged on them.
    The double stands in for a demo world here, as the generated demo world (python -m evals.world generate
    --profile demo --constraints evals/constraints/demo.json) cannot be built from the standard library."""

    CHECKS = (
        checks_set.check_counts,
        checks_set.check_ranges,
        checks_set.check_cover_notes,
        checks_set.check_batches,
        checks_set.check_set_counts,
        checks_set.check_references_and_charges,
    )

    # A finding of every profile: the double's one batch lists the tasks of its 4 vendors (P31).
    EVERY_PROFILE = frozenset({"batch 1 vendors"})

    def set_findings(self, ctx: Context) -> dict[str, set[str]]:
        return {
            result.check_id: {
                finding.field
                for finding in result.disagreements
                if finding.case == "set" and finding.field not in self.EVERY_PROFILE
            }
            for result in (check(ctx) for check in self.CHECKS)
        }

    def test_the_quota_counts_are_left_out(self) -> None:
        dev = self.set_findings(demo_context(profile="dev"))
        self.assertIn("classes generated", dev["C-01"])
        self.assertIn("tasks of C01", dev["C-01"])
        self.assertIn("C05 tasks below the threshold", dev["C-05"])
        self.assertIn("decision pay_in_full", dev["C-17"])
        demo = self.set_findings(demo_context())
        self.assertEqual({"task ids"}, demo["C-01"], "the double's ids are no demo ids")
        for check_id in ("C-05", "C-13", "C-15", "C-17", "C-18"):
            with self.subTest(check=check_id):
                self.assertEqual(set(), demo[check_id])

    def test_a_complete_demo_world_is_judged_without_its_set_counts(self) -> None:
        """A demo manifest that names every class (classes null) leaves out the whole-set counts too."""
        dev = self.set_findings(demo_context(profile="dev", classes=None))
        self.assertIn("task count", dev["C-01"])
        self.assertIn("batch 1 size", dev["C-15"])
        demo = self.set_findings(demo_context(classes=None))
        self.assertEqual({"task ids"}, demo["C-01"])
        for check_id in ("C-05", "C-13", "C-15", "C-17", "C-18"):
            with self.subTest(check=check_id):
                self.assertEqual(set(), demo[check_id])

    def test_per_case_rules_still_hold(self) -> None:
        ctx = demo_context()
        base = view_of(ctx, "dev-009")
        meta = {**base.case.meta, "variant": "C10-z"}
        odd = dataclasses.replace(base, case=dataclasses.replace(base.case, case_id="dev-1", meta=meta))
        result = checks_set.check_counts(with_views(ctx, odd))
        self.assertEqual(["C10-z"], [f.observed for f in found(result, "dev-1", "variant")])
        result = checks_set.check_set_counts(demo_context(all_sequences()))
        self.assertTrue(
            any(note.startswith("Demo world (manifest profile demo, ruling D76 v)") for note in result.notes)
        )

    def test_one_batch_and_any_median(self) -> None:
        """The generated demo world lists one batch (batch 1) and its few single-hop tasks need not have a median
        round count of 1: both are judged in a development run and reported only in a demo world."""
        for profile, reported in (("dev", True), (spec.DEMO_PROFILE, False)):
            with self.subTest(profile=profile):
                ctx = demo_context(profile=profile)
                tasks = [view.case.case_id for view in ctx.task_views()]
                generated = dataclasses.replace(
                    ctx.generated,
                    batches={**(ctx.generated.batches or {}), "batches": [{"batch": 1, "task_ids": tasks}]},
                )
                views = [
                    dataclasses.replace(
                        view, case=dataclasses.replace(view.case, gold={**view.case.gold, "round_count": 2})
                    )
                    if view.case.gold.get("hop_class") == "single"
                    else view
                    for view in ctx.views
                ]
                changed = dataclasses.replace(ctx, generated=generated, views=views)
                self.assertEqual(reported, bool(found(checks_set.check_batches(changed), "set", "batch numbers")))
                median = found(checks_set.check_set_counts(changed), "set", "median round count of single-hop tasks")
                self.assertEqual(reported, bool(median))
        ctx = demo_context()
        for numbers in ([1, 1], [4]):
            with self.subTest(numbers=numbers):
                batches = [{"batch": number, "task_ids": []} for number in numbers]
                generated = dataclasses.replace(
                    ctx.generated, batches={**(ctx.generated.batches or {}), "batches": batches}
                )
                result = checks_set.check_batches(dataclasses.replace(ctx, generated=generated))
                self.assertEqual([numbers], [f.observed for f in found(result, "set", "batch numbers")])

    def test_demo_case_ids(self) -> None:
        ctx = demo_context()
        tasks = [renamed(view, f"dev-{index}") for index, view in enumerate(ctx.task_views(), start=1)]
        sessions = [view for view in ctx.views if not view.case.is_task]
        result = checks_set.check_counts(dataclasses.replace(ctx, views=tasks + sessions))
        self.assertEqual([], found(result, "set", "task ids"))
        for bad in ("dev-0", "dev-01", "dev-1000", "demo-1"):
            with self.subTest(case=bad):
                odd = renamed(tasks[0], bad)
                result = checks_set.check_counts(dataclasses.replace(ctx, views=[odd, *tasks[1:], *sessions]))
                self.assertEqual([[bad]], [f.observed for f in found(result, "set", "task ids")])


class ShapeDocstringTest(unittest.TestCase):
    """Wave-E minor 5: _shape_tests names NOT_TESTED, the note that gives the reason the quantities are not tested."""

    def test_the_reference(self) -> None:
        doc = checks_set._shape_tests.__doc__ or ""
        self.assertIn("Not tested: the quantities' log-uniform draw (NOT_TESTED gives the reason).", doc)
        self.assertNotIn("NOT_JUDGED", doc)


def meta_parameters_of(view: CaseView) -> dict[str, Any]:
    parameters = view.case.meta.get("parameters")
    return dict(parameters) if isinstance(parameters, dict) else {}


class ShapeStatisticsTest(unittest.TestCase):
    """The statistics behind C-05's tests of SPEC 5.1's distribution statements."""

    def test_chi_square_survival(self) -> None:
        """Known quantiles: 3.841 with 1 degree (0.05), 27.631 with 2 and 30.664 with 3 (one in a million)."""
        self.assertAlmostEqual(checks_set.chi_square_survival(3.841459, 1), 0.05, places=6)
        self.assertAlmostEqual(checks_set.chi_square_survival(27.631021, 2) * 1e6, 1.0, places=4)
        self.assertAlmostEqual(checks_set.chi_square_survival(30.664, 3) * 1e6, 1.0, places=2)
        self.assertAlmostEqual(checks_set.chi_square_survival(1.0, 5), 0.962566, places=5)
        self.assertEqual(checks_set.chi_square_survival(0.0, 4), 1.0)
        self.assertAlmostEqual(checks_set.normal_survival_two_sided(1.959964), 0.05, places=6)

    def test_goodness_of_fit_and_independence(self) -> None:
        statistic, degrees, p_value = checks_set.goodness_of_fit([36, 54, 30], [0.30, 0.45, 0.25])
        self.assertEqual((statistic, degrees, p_value), (0.0, 2, 1.0))
        statistic, degrees, _p = checks_set.goodness_of_fit([40, 50, 30], [0.30, 0.45, 0.25])
        self.assertAlmostEqual(statistic, 16 / 36 + 16 / 54, places=9)
        table = {("C01", "A"): 10, ("C02", "B"): 10}
        statistic, degrees, p_value = checks_set.independence(table)
        self.assertEqual((statistic, degrees), (20.0, 1))
        self.assertLess(p_value, 1e-5)
        balanced = {("C01", "A"): 5, ("C01", "B"): 5, ("C02", "A"): 5, ("C02", "B"): 5}
        self.assertEqual(checks_set.independence(balanced), (0.0, 1, 1.0))


class ShapeTest(unittest.TestCase):
    """C-05's tests of SPEC 5.1's distribution statements at one in a million (_shape_tests), on populations of copies
    of the double's cases: a population that follows the statement passes, a gross departure is reported."""

    ctx: Context

    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = context(shared.sound_world())

    def shapes(self, views: list[CaseView]) -> set[str]:
        result = CheckResult("C-05", RANGES_TITLE)
        checks_set._shape_tests(dataclasses.replace(self.ctx, views=views), result)
        return {finding.field for finding in result.disagreements}

    def copies(self, count: int, change: Any) -> list[CaseView]:
        base = view_of(self.ctx, "dev-003")
        return [change(index, renamed(base, f"shape-{index:03d}")) for index in range(count)]

    @staticmethod
    def dated(view: CaseView, day: datetime.date) -> CaseView:
        assert view.invoice is not None
        return dataclasses.replace(view, invoice=dataclasses.replace(view.invoice, invoice_date=day))

    def test_invoice_dates_over_the_12_months(self) -> None:
        field = "SPEC 5.1 invoice dates over the 12 months"
        months = checks_set._months(spec.INVOICE_DATE_FIRST, spec.INVOICE_DATE_LAST)
        spread = self.copies(120, lambda index, view: self.dated(view, months[index % 12]))
        self.assertNotIn(field, self.shapes(spread))
        bunched = self.copies(120, lambda index, view: self.dated(view, months[index % 2]))
        self.assertIn(field, self.shapes(bunched))

    def test_a_moderate_deviation_passes(self) -> None:
        """Months of 20, 20, 10 x 7, 5, 3 and 2 tasks: Pearson 33.8 on 11 degrees, p about 4e-4, above one in a
        million, so it is not reported; the level itself is one in a million."""
        field = "SPEC 5.1 invoice dates over the 12 months"
        months = checks_set._months(spec.INVOICE_DATE_FIRST, spec.INVOICE_DATE_LAST)
        counts = [20, 20, 10, 10, 10, 10, 10, 10, 10, 5, 3, 2]
        days = [month for month, count in zip(months, counts, strict=True) for _ in range(count)]
        self.assertNotIn(field, self.shapes(self.copies(120, lambda index, view: self.dated(view, days[index]))))
        self.assertEqual(spec.SHAPE_ALPHA, 1e-6)

    def test_line_count_shares(self) -> None:
        field = "SPEC 5.1 line-count shares"

        def lines(count: Any) -> Any:
            def change(index: int, view: CaseView) -> CaseView:
                assert view.invoice is not None
                line = view.invoice.goods[0]
                goods = tuple(dataclasses.replace(line, line_no=k) for k in range(1, count(index) + 1))
                return dataclasses.replace(view, invoice=dataclasses.replace(view.invoice, lines=goods))

            return change

        self.assertNotIn(field, self.shapes(self.copies(120, lines(lambda i: 1 if i < 36 else 2 if i < 90 else 5))))
        self.assertIn(field, self.shapes(self.copies(120, lines(lambda i: 1 if i < 90 else 2))))

    def test_delivery_note_printing(self) -> None:
        field = "SPEC 5.1 invoices printing delivery notes"

        def notes(printing: Any) -> Any:
            def change(index: int, view: CaseView) -> CaseView:
                assert view.invoice is not None
                listed = ("DN-1",) if printing(index) else ()
                line = dataclasses.replace(view.invoice.goods[0], delivery_notes=listed)
                return dataclasses.replace(view, invoice=dataclasses.replace(view.invoice, lines=(line,)))

            return change

        self.assertNotIn(field, self.shapes(self.copies(120, notes(lambda i: i % 2 == 0))))
        self.assertIn(field, self.shapes(self.copies(120, notes(lambda i: i < 110))))

    def test_anomalous_positions(self) -> None:
        def positioned(position: Any) -> Any:
            def change(index: int, view: CaseView) -> CaseView:
                assert view.invoice is not None and view.derivation is not None
                line = view.invoice.goods[0]
                goods = tuple(dataclasses.replace(line, line_no=k) for k in (1, 2, 3))
                derivation = dataclasses.replace(
                    view.derivation, lines_by_code={"price_above_contract": [position(index)]}
                )
                return dataclasses.replace(
                    view, invoice=dataclasses.replace(view.invoice, lines=goods), derivation=derivation
                )

            return change

        fields_found = self.shapes(self.copies(90, positioned(lambda i: i % 3 + 1)))
        self.assertFalse({f for f in fields_found if "anomalous" in f})
        self.assertIn(
            "SPEC 5.1 anomalous lines at the first position", self.shapes(self.copies(90, positioned(lambda i: 1)))
        )
        self.assertIn(
            "SPEC 5.1 anomalous lines at the last position", self.shapes(self.copies(90, positioned(lambda i: 3)))
        )

    def test_layouts_independent_of_the_class(self) -> None:
        field = "SPEC 5.1 layouts independent of the class"
        classes = [f"C{number:02d}" for number in range(1, 13)]

        def laid_out(layout: Any) -> Any:
            def change(index: int, view: CaseView) -> CaseView:
                class_id = classes[index % 12]
                meta = {**view.case.meta, "class": class_id, "variant": f"{class_id}-a"}
                gold_invoice = {**(view.gold_invoice or {}), "layout": layout(index)}
                return dataclasses.replace(
                    view, case=dataclasses.replace(view.case, meta=meta), gold_invoice=gold_invoice
                )

            return change

        self.assertNotIn(field, self.shapes(self.copies(120, laid_out(lambda i: "ABC"[(i // 12) % 3]))))
        self.assertIn(field, self.shapes(self.copies(120, laid_out(lambda i: "ABC"[(i % 12) % 3]))))

    def test_catalog_prices(self) -> None:
        field = "SPEC 5.1 catalog unit prices log-uniform by decade"
        views = self.copies(12, lambda index, view: view)
        with unittest.mock.patch.object(checks_set, "catalog_price_decades", return_value=[181, 181, 181, 55]):
            self.assertNotIn(field, self.shapes(views))
        with unittest.mock.patch.object(checks_set, "catalog_price_decades", return_value=[100, 100, 300, 98]):
            self.assertIn(field, self.shapes(views))
        decades = checks_set.catalog_price_decades(self.ctx)
        self.assertEqual(sum(decades), len({(d, p) for d, p in _double_catalog(self.ctx)}))


def _double_catalog(ctx: Context) -> set[tuple[str | None, int]]:
    """The double's (item, flat price) pairs of registered price schedules, read independently of the checker."""
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    return {
        (statement.item_id, statement.price_cents)
        for document, row in ledger.documents_by_id.items()
        if row["doc_kind"] == "price_schedule" and document in ledger.registry
        for statement in corpus.statements(document)
        if statement.kind == "price" and statement.price_cents is not None and statement.price_cents >= 100
    }


class StatedScopeTest(unittest.TestCase):
    """Item 11 of the pass-4 brief and item 2 of pass 5: the C-05 title and notes state what is judged and by whom."""

    def test_the_title_and_the_notes(self) -> None:
        result = ranges(shared.sound_world())
        self.assertEqual(result.title, RANGES_TITLE)
        self.assertNotIn("every parameter", result.title)
        for note in (checks_set.JUDGED_ELSEWHERE, NOT_JUDGED, checks_set.NOT_TESTED):
            self.assertIn(note, result.notes)
        keys = (
            "s_other_unit_pairs",
            "c05b_later_amendments_in_effect_by_the_case_date",
            "date_moves",
            "distribution_tests",
        )
        for key in keys:
            with self.subTest(count=key):
                self.assertIn(key, result.counts)

    def test_not_judged_holds_only_what_needs_the_sealing_build(self) -> None:
        """Q23: the parameters that pass 4 left out are judged now, by C-05 or by the check JUDGED_ELSEWHERE names."""
        self.assertTrue(NOT_JUDGED.startswith("Not judged by C-05, because it needs the sealing build"))
        for judged in ("history", "PO price", "near-miss constructions", "C11's change kind", "clause forms"):
            with self.subTest(judged=judged):
                self.assertNotIn(judged, NOT_JUDGED)
        self.assertIn("drawn log-uniform", checks_set.NOT_TESTED)
        self.assertIn("C-11", checks_set.JUDGED_ELSEWHERE)

    def test_the_ranges_are_the_specifications(self) -> None:
        """The constants that C-05 reads, as SPEC 6.0, 6.3, 6.5, 6.8, 6.10, 6.12 and 7.1 state them."""
        self.assertEqual(
            spec.C05_GOVERNING_AMENDMENTS, {"C05-a": (1, 3), "C05-b": (1, 2), "C05-c": (1, 3), "C05-d": (2, 2)}
        )
        self.assertEqual((spec.C05_CHANGE_PERCENT, spec.C05B_LATER_RAISE_PERCENT), ((3, 30), (3, 30)))
        self.assertEqual((spec.C05B_LATER_DAYS_AFTER, spec.C05D_DECOY_BELOW_PERCENT), ((1, 60), (3, 30)))
        self.assertEqual((spec.C08_RECEIPTS, spec.C10_FACTOR, spec.S_OTHER_UNIT_PAIRS), ((1, 3), (2, 144), 3))
        self.assertEqual(spec.C08_RECEIPTS_BY_VARIANT, {"C08-a": (1, 1), "C08-b": (2, 3), "C08-c": (1, 3)})
        self.assertEqual(
            (spec.C12_FREIGHT_CENTS, spec.C12_FREIGHT_PERCENT, spec.C12_TAX_PERCENT), ((500, 50_000), (1, 8), (2, 10))
        )


if __name__ == "__main__":
    unittest.main()
