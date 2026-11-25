"""Tests of checker passes 4 and 5 (evals/checks: context, corpus, evaluator): C-08 and the rulings of waves C and D.

The worlds here are test doubles, labelled as such: the small hand-built world
of tests/test_consistency.py (four synthetic vendors, gold written by hand
from SPEC version 4 and the build contract), extended for one rule at a time.
They are not generator output and belong to no generated set; every name,
number and text is invented. Each invoice spec is put into the
delivery-note form of contract 11.6 (delivery_note_numbers, ruling D35), the
form the pinned renderer reads, where a helper of the shared double has not
already written it.

The rules world adds what two rulings need of the shared sound world: two
more pack factors, of two other items, at the vendor of its C10 task
(rulings D42 and D57) and the expected memory change of its S-POS sequence
in the form of contract 11.6 (ruling D40); the legacy world takes both away
again, whatever the shared double holds. The rules world passes both checks
of these passes, context.check_ceiling (C-08) and context.check_rulings
(RULINGS); every test then plants one fault or one variant and asserts what
the check reports. Most tests call the two checks directly; run_all runs
every check of the command line (consistency.CHECKS, which lists C-08 and
RULINGS) on a world. The shared double's manifest records no generator
version, so it reads the forms that wave D retired as before; versioned()
writes a world whose manifest records the version given (contract 11.7,
D58), and new_world() is the rules world without the retired forms.

Covered, pass 4: the price-raising clause of C-08 and ruling D37
(CeilingTest, AmendmentPriceTest, PriceStepTest); S-POS and S-OTHER
conversions in registered contract text, ruling D26 (SequenceConversionTest);
no factor on an invoice, SPEC 3.4.2 (InvoiceFactorTest); order-4 ambiguity,
ruling D38 (OrderFourTest); the memory-fact key, ruling D40 (MemoryKeyTest);
the N6 account history, ruling D48 (N6HistoryTest); the counted scope of
tier tables and the netting of credited returns, ruling D46 (TierScopeTest);
dated sources, ruling D43 (DatedSourceTest); and the delivery-note array of
contract 11.6 (DeliveryNoteTest). Pass 5 (contract 11.7): D37's 3 to 30
percent range of unregistered amendments and their tier coverage
(DraftRangeTest, Q24); the retired forms of a world of generator 0.4.0 or
later, ruling D58 (GeneratorVersionTest, Q13); the four billable freight and
tax forms and outside facts, ruling D50 (ChargeFormTest); ledger returns
under the invoiced counting rule, ruling D60 (ReturnNettingTest); the
S-OTHER family names, ruling D53 (SOtherFamilyNameTest); every stale
document of the vendor in the order-4 rule, ruling D56
(StaleDocumentPriceTest); and two other C10 factors, rulings D42 and D57
(C10FactorTest). Wave F: a row that names another vendor's item number is
a price, never a freight term, ruling D76 (i) (ForeignItemRowTest); D37's
range of stage I price proposals with its C03 and C10 exemptions, and a
draft's row of another vendor's item against that vendor's price, rulings
D69 and D37 (ProposalRangeTest); outside facts beyond a fixed list and the
retired receipts phrases, ruling D79 (OutsideFactBeyondPhrasesTest).
Everything runs on the standard library (python3 with no third-party
package): the invoice files are read with the shared double's JSON
extractor and text layer, never with pdfplumber.

Checks: T-EVAL-04
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_consistency as base

from evals.checks import consistency
from evals.checks.context import (
    Context,
    TextLayer,
    build_context,
    c05b_later_amendments,
    check_ceiling,
    check_rulings,
    extend_check,
    near_identical_family,
    range_holds_a_cent,
    rule_findings,
    task_factor,
)
from evals.checks.corpus import (
    BILLABLE_FORMS,
    UNCLASSIFIED,
    SectionRef,
    Statement,
    charge_form_problem,
    factor_statements,
    is_billable_form,
    known_boilerplate,
    normal_clause,
    outside_fact_phrase,
    parse_stated_date,
    reads_old_forms,
    states_recognised_term,
)
from evals.checks.evaluator import (
    Derivation,
    MemoryFact,
    PostedInvoice,
    SessionState,
    invoice_from_spec,
    memory_attribute,
    raises_price,
)
from evals.checks.loader import WorldDates
from evals.checks.report import CheckResult, Finding

type World = dict[str, Any]

# Two more pack factors at V003, the vendor of the C10-a task dev-009 (rulings D42 and D57): two other items, each
# with a factor other than the task's 50.
PACKS_V003 = (
    "Item ITM-3002 Nitrile gloves large is supplied in boxes (BX) of 20 EA.\n"
    "Item ITM-1003 Lock washer M8 is supplied in packs (PK) of 25 EA."
)
# The new-form key of the S-POS fact of dev-s01: Eyewear, PK to EA (contract 11.6, D40).
EYEWEAR_KEY = "conversion_eyewear_pk_ea"
NEW_ACCOUNT = ("Test Bank Five", "990000055", "880000000055")


def modern(world: World) -> World:
    """The double's invoice specs in the delivery-note form of contract 11.6: delivery_note_numbers (ruling D35)."""
    specs = [entry["gold"]["invoice"] for entry in world["tasks"]]
    specs += [session["gold"]["invoice"] for sequence in world["sequences"] for session in sequence["sessions"]]
    for spec_value in specs:
        for line in spec_value["lines"]:
            if "delivery_note_number" in line:
                note = line.pop("delivery_note_number")
                line["delivery_note_numbers"] = [] if note is None else [note]
    return world


def context(world: World) -> Context:
    return base.context_of(modern(world))


def context_with(world: World, text_layer: TextLayer) -> Context:
    """The checker's context of the world read with another text-layer double."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        base.write_world(modern(world), root)
        return build_context(root, base.SET, base.json_extractor, text_layer)


def run_all(world: World) -> dict[str, CheckResult]:
    """Every check of the command line (consistency.CHECKS) on the world, by check id."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        base.write_world(modern(world), root)
        _ctx, results = consistency.run_checks(root, base.SET, base.json_extractor, base.json_text_layer)
    return {result.check_id: result for result in results}


def rules_world() -> World:
    """The shared sound world with a second pack factor at V003 (D42) and dev-s01's fact in the new form (D40)."""
    world = base.sound_world()
    add_document(world, "PACKS-V003", "V003", "price_schedule", [("1", "Packs", PACKS_V003)], "2025-04-01")
    change = world["sequences"][0]["sessions"][0]["gold"]["expected_memory_change"]
    change.update(table="memory.vendor_facts", attribute=EYEWEAR_KEY, item_number="ITM-5001")
    return world


def legacy_world() -> World:
    """The rules world without the two constructions: no second V003 pack, dev-s01's fact in the 0.3.0 form."""
    world = rules_world()
    world["documents"] = [document for document in world["documents"] if document["key"] != "PACKS-V003"]
    base._finish_documents(world)
    change = world["sequences"][0]["sessions"][0]["gold"]["expected_memory_change"]
    for key in ("table", "attribute", "item_number"):
        change.pop(key)
    return world


def add_document(
    world: World,
    key: str,
    vendor: str,
    kind: str,
    sections: list[tuple[str, str, str]],
    start: str | None,
    *,
    countersigned: bool = True,
) -> None:
    """A document of the vendor: registered from start, or unregistered (a decoy) when start is None."""
    document = base._document(key, vendor, kind, f"DOC-{key}", sections)
    if start is not None:
        base._registered(document, start, countersigned=countersigned)
    world["documents"].append(document)
    base._finish_documents(world)


def findings(result: CheckResult, case: str | None = None, field_part: str = "") -> list[Finding]:
    return [
        finding
        for finding in result.disagreements
        if (case is None or finding.case == case) and field_part in finding.field
    ]


def dates_of(values: dict[str, str]) -> WorldDates:
    return WorldDates(
        case_date=datetime.date.fromisoformat(values["case_date"]),
        received_date=datetime.date.fromisoformat(values["invoice_received_date"]),
        run_date=datetime.date.fromisoformat(values["scheduled_payment_run_date"]),
    )


class RulesWorldTest(unittest.TestCase):
    """The rules world passes both checks of this pass; the shared sound world lacks two constructions."""

    def test_the_rules_world_passes_both_checks(self) -> None:
        ctx = context(rules_world())
        self.assertEqual([], check_ceiling(ctx).disagreements)
        self.assertEqual([], check_rulings(ctx).disagreements)

    def test_the_counts_name_what_each_check_read(self) -> None:
        ctx = context(rules_world())
        ceiling, rulings = check_ceiling(ctx), check_rulings(ctx)
        self.assertEqual(ceiling.counts["billed_lines_priced_by_an_amendment"], 1, "dev-004 under AMD-V002-1")
        self.assertEqual(ceiling.counts["amendment_prices_compared"], 1, "AMD-V002-1 at its registry date")
        self.assertEqual(ceiling.counts["amendment_prices_without_a_stated_effective_date"], 1, "AMD-V002-X")
        self.assertEqual(rulings.counts["S-POS_lines_billed_in_another_unit"], 2)
        self.assertEqual(rulings.counts["C10_lines_billed_in_another_unit"], 1)
        self.assertTrue(any("gate's rule at the sealing commit" in note for note in ceiling.notes))

    def test_a_world_without_the_two_constructions_is_reported(self) -> None:
        result = check_rulings(context(legacy_world()))
        self.assertEqual(
            sorted({(finding.case, finding.field) for finding in result.disagreements}),
            [
                ("dev-009", "C-05 line 1 other pack factors of the vendor"),
                ("dev-s01", "C-03 expected memory change attribute"),
                ("dev-s01", "C-03 expected memory change keys"),
                ("dev-s01", "C-03 expected memory change table"),
            ],
        )

    def test_the_findings_by_check_are_those_of_rulings(self) -> None:
        ctx = context(legacy_world())
        by_check = {(item.check_id, item.finding.case) for item in rule_findings(ctx)}
        self.assertEqual(by_check, {("C-05", "dev-009"), ("C-03", "dev-s01")})
        result = CheckResult("C-05", "ranges")
        extend_check(ctx, result)
        self.assertEqual([finding.case for finding in result.disagreements], ["dev-009"])

    def test_the_command_line_runs_both_checks(self) -> None:
        results = run_all(rules_world())
        self.assertEqual(results["C-08"].disagreements, [])
        self.assertEqual(results["RULINGS"].disagreements, [])
        planted = run_all(raise_v002(rules_world()))
        self.assertEqual(sorted({finding.case for finding in planted["C-08"].disagreements}), ["V002", "dev-004"])

    def test_an_unreadable_world_fails_both_checks_with_the_reason(self) -> None:
        ctx = context(rules_world())
        ctx.ledger, ctx.world_problem = None, "SchemaError: no world"
        for result in (check_ceiling(ctx), check_rulings(ctx)):
            self.assertEqual([(f.case, f.observed) for f in result.disagreements], [("world", "SchemaError: no world")])


def raise_v002(world: World, price: str = "13.10") -> World:
    """AMD-V002-1, which governs dev-004's line from 2026-01-15, raises line P-7 from 12.80 to the price given."""
    base.set_section(
        world, "AMD-V002-1", "1", f"This amendment restates Schedule SCH-V002 in full.\nLine P-7: USD {price} per EA."
    )
    return world


def with_v004_washer_task(world: World) -> World:
    """dev-020: V004 bills Washer M8, whose schedule line AMD-V004-1 replaces from 2025-09-01 (with_line_amendment)."""
    base.add_po(world, "PO-40020", "V004", "2026-01-10", [("ITM-1002", 500, "EA", 335)])
    base.add_receipt(world, "PO-40020", "DN-80020", "2026-02-20", [(1, 500)], full=True)
    spec_value = base.invoice("INV-4020", "V004", "PO-40020", [base.goods(1, "V004", "ITM-1002", 500, 335)], "A")
    base.add_task(
        world,
        "dev-020",
        "C01-a",
        spec_value,
        base.EARLY,
        decision="pay_in_full",
        payable=167500,
        code=None,
        route="payment_run",
        need=("price", "AMD-V004-1", "1", None),
    )
    return world


C05B_LATER = "This amendment restates Schedule SCH-V002 in full.\nLine P-7: USD 12.10 per EA."


def with_c05b_later_amendment(world: World, *, variant: str = "C05-b") -> World:
    """AMD-V002-2 restates AMD-V002-1 from 2026-03-10 and raises P-7 to 12.10; dev-004 relabelled as variant."""
    base.add_amendment(world, "AMD-V002-2", [("1", "Unit prices", C05B_LATER)], "2026-03-10", vendor="V002")
    base.document_of(world, "AMD-V002-1")["registry"]["superseded_by"] = "AMD-V002-2"
    meta = base.task_entry(world, "dev-004")["meta"]
    meta.update(variant=variant, **{"class": variant[:3]})
    return world


def with_later_v002_case(world: World) -> World:
    """dev-021: V002 bills ITM-2001 on 2026-03-12, after the C05-b later amendment takes effect."""
    base.add_po(world, "PO-20021", "V002", "2026-02-20", [("ITM-2001", 300, "EA", 1210)])
    base.add_receipt(world, "PO-20021", "DN-60021", "2026-03-11", [(1, 300)], full=True)
    spec_value = base.invoice(
        "INV-8021",
        "V002",
        "PO-20021",
        [base.goods(1, "V002", "ITM-2001", 300, 1210)],
        "B",
        dated=("2026-03-12", "2026-04-11"),
    )
    dates = {
        "case_date": "2026-03-16",
        "invoice_received_date": "2026-03-13",
        "scheduled_payment_run_date": "2026-03-19",
    }
    base.add_task(
        world,
        "dev-021",
        "C01-a",
        spec_value,
        dates,
        decision="pay_in_full",
        payable=363000,
        code=None,
        route="payment_run",
        need=("price", "AMD-V002-2", "1", None),
        pointers=1,
    )
    return world


RAISING_V003 = (
    "This amendment restates Schedule SCH-V003 in full.\n"
    "Item ITM-1002 Washer M8: USD 3.10 per EA.\n"
    "Item ITM-3002 Nitrile gloves large: USD 9.80 per EA.\n"
    "Item ITM-4001 Cable tie 300 mm: USD 1.20 per EA. One box (BX) holds fifty (50) units (EA)."
)


def with_v003_restatement(world: World, body: str) -> World:
    """AMD-V003-R restates SCH-V003 in full from 2026-02-01 (the registry records the supersession)."""
    base.add_amendment(world, "AMD-V003-R", [("1", "Unit prices", body)], "2026-02-01", vendor="V003")
    base.document_of(world, "SCH-V003")["registry"]["superseded_by"] = "AMD-V003-R"
    return world


class CeilingTest(unittest.TestCase):
    """SPEC 12.3 C-08 second clause, F8, 6.5: no price-raising amendment governs a billed line's price."""

    def test_an_amendment_that_raises_another_items_price_is_a_price_raising_amendment(self) -> None:
        """dev-009's line keeps 1.20 USD per EA under AMD-V003-R, which raises ITM-3002 from 9.60 to 9.80."""
        result = check_ceiling(context(with_v003_restatement(rules_world(), RAISING_V003)))
        self.assertEqual(
            sorted({f.case for f in result.disagreements}), ["V003", "dev-006", "dev-008", "dev-009", "dev-011"]
        )
        reported = findings(result, "dev-009")
        self.assertEqual([finding.field for finding in reported], ["line 1 price in force"])
        self.assertIn(
            "prices item ITM-3002 at 9.80 USD per EA, above the price text it replaced", str(reported[0].observed)
        )
        self.assertIn("item ITM-4001: AMD-V003-R section 1 governs its price", reported[0].detail)

    def test_a_restatement_from_the_schedules_own_start_is_compared_with_the_schedule(self) -> None:
        """AMD-V001-R restates SCH-V001 from 2025-06-01, SCH-V001's own start: no price governs the day before."""
        world = rules_world()
        body = (
            "This amendment restates Schedule SCH-V001 in full.\nItem ITM-1001 Hex bolt M8: USD 12.60 per EA.\n"
            "Item ITM-1002 Washer M8: USD 3.25 per EA. It is supplied in boxes (BX) of 100 EA."
        )
        base.add_amendment(world, "AMD-V001-R", [("1", "Unit prices", body)], "2025-06-01", vendor="V001")
        base.document_of(world, "SCH-V001")["registry"]["superseded_by"] = "AMD-V001-R"
        result = check_ceiling(context(world))
        reported = findings(result, "V001")
        self.assertEqual([finding.field for finding in reported], ["AMD-V001-R section 1 price of item ITM-1001"])
        self.assertEqual(
            reported[0].expected,
            "at most the price text it replaced on 2025-06-01, 12.50 USD per EA (SCH-V001 section 1)",
        )
        self.assertEqual(
            [finding.field for finding in findings(result, "dev-001")],
            ["line 1 price in force", "line 2 price in force"],
            "both lines of dev-001 are priced by the price-raising amendment",
        )

    def test_a_restatement_that_raises_no_price_is_not_reported(self) -> None:
        result = check_ceiling(context(with_v003_restatement(rules_world(), RAISING_V003.replace("9.80", "9.60"))))
        self.assertEqual([], result.disagreements)
        self.assertEqual(result.counts["billed_lines_priced_by_an_amendment"], 5, "dev-004 and four lines of V003")

    def test_a_billed_line_under_a_raising_amendment_is_reported(self) -> None:
        result = check_ceiling(context(raise_v002(rules_world())))
        reported = findings(result, "dev-004")
        self.assertEqual([finding.field for finding in reported], ["line 1 price in force"])
        self.assertEqual(
            reported[0].observed,
            "AMD-V002-1 section 1 prices item ITM-2001 at 13.10 USD per EA, above the price text it replaced on"
            " 2026-01-15, 12.80 USD per EA (SCH-V002 section 1)",
        )

    def test_an_amendment_that_lowers_the_price_is_not_reported(self) -> None:
        for price in ("11.52", "12.80"):
            with self.subTest(price=price):
                self.assertEqual([], findings(check_ceiling(context(raise_v002(rules_world(), price))), "dev-004"))

    def test_a_line_replacement_that_raises_the_schedule_line_is_reported(self) -> None:
        world = with_v004_washer_task(base.with_line_amendment(rules_world(), resolved=True))
        reported = findings(check_ceiling(context(world)), "dev-020")
        self.assertEqual([finding.field for finding in reported], ["line 1 price in force"])
        self.assertIn(
            "at 3.35 USD per EA, above the price text it replaced on 2025-09-01, 3.30 USD per EA (SCH-V004 section 1)",
            str(reported[0].observed),
        )

    def test_a_later_case_under_the_c05b_later_amendment_is_reported(self) -> None:
        world = with_later_v002_case(with_c05b_later_amendment(rules_world()))
        result = check_ceiling(context(world))
        reported = findings(result, "dev-021")
        self.assertEqual([finding.field for finding in reported], ["line 1 price in force"])
        self.assertIn(
            "at 12.10 USD per EA, above the price text it replaced on 2026-03-10, 11.52 USD per EA (AMD-V002-1",
            str(reported[0].observed),
        )
        self.assertEqual([], findings(result, "dev-004"), "on dev-004's invoice date AMD-V002-1 governs")


def with_draft(world: World, key: str, vendor: str, sections: list[tuple[str, str, str]], *, kind: str) -> World:
    add_document(world, key, vendor, kind, sections, None)
    return world


DRAFT_SECTIONS = [
    ("1", "Parties and effect", "Agreement: MSA-1001\nEffective date: 10 February 2026"),
    (
        "2",
        "Revised prices",
        "With effect from {date}, the prices in the sections that follow replace those of the same items in the"
        " Supplier's price schedules.\nItem ITM-1001 Hex bolt M8: USD {price} per EA.",
    ),
]


def draft(price: str, date: str = "10 February 2026") -> list[tuple[str, str, str]]:
    return [(number, heading, body.format(price=price, date=date)) for number, heading, body in DRAFT_SECTIONS]


class AmendmentPriceTest(unittest.TestCase):
    """Ruling D37: no amendment, registered or not, states a price above the price in force on its effective date."""

    def test_an_unregistered_draft_above_the_price_in_force_is_reported(self) -> None:
        world = with_draft(rules_world(), "DRAFT-V001", "V001", draft("13.00"), kind="amendment")
        reported = findings(check_ceiling(context(world)), "V001")
        self.assertEqual([finding.field for finding in reported], ["DRAFT-V001 section 2 price of item ITM-1001"])
        self.assertEqual(
            reported[0].expected, "at most the price in force on 2026-02-10, 12.50 USD per EA (SCH-V001 section 1)"
        )
        self.assertEqual(reported[0].observed, "13.00 USD per EA")
        self.assertIn("unregistered on its stated effective date", reported[0].detail)

    def test_a_draft_below_the_price_in_force_is_not_reported(self) -> None:
        """12.00 is 4 percent below 12.50 (DraftRangeTest judges the range, and a draft at the price in force)."""
        world = with_draft(rules_world(), "DRAFT-V001", "V001", draft("12.00"), kind="amendment")
        self.assertEqual([], check_ceiling(context(world)).disagreements)

    def test_the_price_in_force_is_read_on_the_stated_date(self) -> None:
        """Before SCH-V001 is effective (2025-06-01) no price is in force: the draft is counted, not judged."""
        world = with_draft(rules_world(), "DRAFT-V001", "V001", draft("13.00", "2025-05-01"), kind="amendment")
        result = check_ceiling(context(world))
        self.assertEqual([], result.disagreements, "the section's own date, 2025-05-01, wins over the document's")
        self.assertEqual(result.counts["amendment_prices_with_no_price_in_force_to_compare"], 1)

    def test_a_registered_raise_outside_c05b_is_reported(self) -> None:
        reported = findings(check_ceiling(context(raise_v002(rules_world()))), "V002")
        self.assertEqual([finding.field for finding in reported], ["AMD-V002-1 section 1 price of item ITM-2001"])
        self.assertIn("2026-01-15, 12.80 USD per EA (SCH-V002 section 1)", str(reported[0].expected))
        self.assertIn("governs on its stated effective date", reported[0].detail)

    def test_the_later_amendment_of_a_c05b_task_is_exempt(self) -> None:
        world = with_c05b_later_amendment(rules_world())
        ctx = context(world)
        self.assertEqual(c05b_later_amendments(ctx), {base.document_of(world, "AMD-V002-2")["id"]})
        result = check_ceiling(ctx)
        self.assertEqual([], findings(result, "V002"))
        self.assertEqual(result.counts["raises_by_the_later_amendment_of_a_C05-b_task"], 1)

    def test_the_same_amendment_outside_c05b_is_reported(self) -> None:
        result = check_ceiling(context(with_c05b_later_amendment(rules_world(), variant="C05-a")))
        reported = findings(result, "V002")
        self.assertEqual([finding.field for finding in reported], ["AMD-V002-2 section 1 price of item ITM-2001"])
        self.assertIn("11.52 USD per EA (AMD-V002-1 section 1)", str(reported[0].expected))

    def test_a_vendor_price_list_is_no_amendment(self) -> None:
        world = with_draft(rules_world(), "LIST-V001", "V001", draft("13.00"), kind="price_list")
        self.assertEqual([], check_ceiling(context(world)).disagreements)

    def test_the_stated_effective_date(self) -> None:
        world = with_draft(rules_world(), "DRAFT-V001", "V001", draft("12.00", "2026-04-11"), kind="amendment")
        ctx = context(world)
        assert ctx.corpus is not None
        document = base.document_of(world, "DRAFT-V001")["id"]
        self.assertEqual(ctx.corpus.stated_effective_date(document, "2"), datetime.date(2026, 4, 11))
        self.assertEqual(ctx.corpus.stated_effective_date(document, "1"), datetime.date(2026, 2, 10))
        self.assertEqual(ctx.corpus.stated_effective_date(document), datetime.date(2026, 2, 10))
        self.assertEqual(parse_stated_date("30 September 2026."), datetime.date(2026, 9, 30))
        self.assertEqual(parse_stated_date("It takes effect"), None)


def price(
    kind: str, cents: int | None = None, bands: tuple[tuple[int, int], ...] = (), uom: str | None = "EA"
) -> Statement:
    return Statement(kind, SectionRef("document", "hash", "1"), item_id="item", price_cents=cents, uom=uom, bands=bands)


class PriceStepTest(unittest.TestCase):
    """raises_price compares two price statements as steps over the cumulative quantity, in one unit."""

    def test_flat_prices(self) -> None:
        self.assertTrue(raises_price(price("price", 1001), price("price", 1000)))
        self.assertFalse(raises_price(price("price", 1000), price("price", 1000)))
        self.assertFalse(raises_price(price("price", 999), price("price", 1000)))

    def test_a_tier_table_against_a_flat_price(self) -> None:
        tiers = price("tier", bands=((1, 1050), (500, 950)))
        self.assertTrue(raises_price(tiers, price("price", 1000)), "the first band is above")
        self.assertTrue(raises_price(price("price", 1000), tiers), "below the first band, above the second")
        self.assertFalse(raises_price(price("price", 950), tiers), "at or below every band")
        self.assertTrue(raises_price(price("price", 1000), price("tier", bands=((1, 1000), (500, 900)))))

    def test_statements_that_cannot_be_compared(self) -> None:
        self.assertIsNone(raises_price(price("price", 1001), price("price", 1000, uom="CS")))
        self.assertIsNone(raises_price(price("price", 1001), price("price", None)))
        self.assertIsNone(raises_price(price("price", 1001, uom=None), price("price", 1000)))


def add_v004_pack(world: World, text: str, start: str | None = "2025-03-01") -> World:
    add_document(world, "PACKS-V004", "V004", "price_schedule", [("1", "Packs", text)], start)
    return world


class SequenceConversionTest(unittest.TestCase):
    """SPEC 7.1, ruling D26: S-POS and S-OTHER session 1 have no conversion for the family in registered text."""

    def test_a_registered_pack_of_the_billed_item_is_reported_in_both_s_pos_sessions(self) -> None:
        world = add_v004_pack(rules_world(), "Item ITM-5001 Safety glasses is supplied in packs (PK) of 12 EA.")
        result = check_rulings(context(world))
        reported = findings(result, field_part="C-07")
        self.assertEqual(sorted(finding.case for finding in reported), ["dev-s01-1", "dev-s01-2"])
        self.assertEqual(reported[0].field, "C-07 line 1 conversion for Eyewear in registered contract text")
        self.assertIn("PACKS-V004 section 1 states one PK = 12 EA for item ITM-5001", str(reported[0].observed))

    def test_a_family_statement_is_reported(self) -> None:
        world = add_v004_pack(rules_world(), "Eyewear is supplied in packs (PK) of 6 EA.")
        reported = findings(check_rulings(context(world)), field_part="C-07")
        self.assertEqual(sorted(finding.case for finding in reported), ["dev-s01-1", "dev-s01-2"])
        self.assertIn("for the family Eyewear", str(reported[0].observed))

    def test_a_factor_in_the_billed_unit_to_another_unit_is_reported(self) -> None:
        """Ruling D26 names a factor "in that unit": PK holding boxes is still a factor in PK for Eyewear."""
        world = add_v004_pack(rules_world(), "Item ITM-5001 Safety glasses is supplied in packs (PK) of 3 BX.")
        reported = findings(check_rulings(context(world)), field_part="C-07")
        self.assertEqual(sorted(finding.case for finding in reported), ["dev-s01-1", "dev-s01-2"])
        self.assertIn("states one PK = 3 BX for item ITM-5001", str(reported[0].observed))
        self.assertIn("no factor in PK (the line's PO unit is EA)", str(reported[0].expected))

    def test_text_of_a_registered_document_that_does_not_govern_is_reported(self) -> None:
        world = rules_world()
        text = "Item ITM-5001 Safety glasses is supplied in packs (PK) of 12 EA."
        add_document(
            world, "PACKS-V004", "V004", "price_schedule", [("1", "Packs", text)], "2025-03-01", countersigned=False
        )
        reported = findings(check_rulings(context(world)), field_part="C-07")
        self.assertEqual(len(reported), 2)
        self.assertIn("not_countersigned on the invoice date", reported[0].detail)

    def test_unregistered_text_and_other_units_or_families_are_not_reported(self) -> None:
        variants = {
            "unregistered": ("Item ITM-5001 Safety glasses is supplied in packs (PK) of 12 EA.", None),
            "another unit": ("Item ITM-5001 Safety glasses is supplied in boxes (BX) of 12 EA.", "2025-03-01"),
            "another family": ("Item ITM-1002 Washer M8 is supplied in packs (PK) of 12 EA.", "2025-03-01"),
        }
        for label, (text, start) in variants.items():
            with self.subTest(variant=label):
                world = add_v004_pack(rules_world(), text, start)
                self.assertEqual([], findings(check_rulings(context(world)), field_part="C-07"))

    def test_s_other_session_1_is_judged_and_session_2_is_not(self) -> None:
        world = base.add_s_other(rules_world())
        world["sequences"][1]["sessions"][0]["gold"]["expected_memory_change"].update(
            table="memory.vendor_facts", attribute="conversion_fasteners_cs_ea", item_number="ITM-1001"
        )
        clean = check_rulings(context(world))
        self.assertEqual([], findings(clean, field_part="C-07"), "B's own CS factor is session 2's source")
        add_document(
            world,
            "PACKS-V001",
            "V001",
            "price_schedule",
            [("1", "Packs", "Item ITM-1002 Washer M8 is supplied in cases (CS) of 10 EA.")],
            "2025-06-01",
        )
        reported = findings(check_rulings(context(world)), field_part="C-07")
        self.assertEqual([finding.case for finding in reported], ["dev-s02-1"])
        self.assertIn("for item ITM-1002", str(reported[0].observed))


def describe_line(world: World, task_id: str, text: str) -> World:
    line = base.task_entry(world, task_id)["gold"]["invoice"]["lines"][0]
    line["description"] = f"{line['description']}{text}"
    return world


class InvoiceFactorTest(unittest.TestCase):
    """SPEC 3.4.2 and 6.10 Sources (P52): no invoice states a unit conversion."""

    def test_a_factor_in_a_line_description_is_reported(self) -> None:
        world = describe_line(rules_world(), "dev-009", ", 50 EA per BX")
        reported = findings(check_rulings(context(world)), "dev-009", "C-05 invoice states a factor")
        self.assertEqual([finding.observed for finding in reported], ["50 EA per BX"])
        self.assertIn("invoice spec", reported[0].detail)
        self.assertIn("printed text", reported[0].detail)

    def test_every_corpus_phrasing_is_read(self) -> None:
        units = {"EA", "BX", "CS"}
        for text, factor in (
            ("One box (BX) holds fifty (50) units (EA)", 50),
            ("It is supplied in boxes (BX) of 20 EA.", 20),
            ("one CS holds 12 EA", 12),
            ("24 EA per CS", 24),
        ):
            with self.subTest(text=text):
                self.assertEqual([found[1] for found in factor_statements(text, units)], [factor])

    def test_codes_that_are_no_units_of_the_world_are_not_factors(self) -> None:
        units = {"EA", "BX"}
        self.assertEqual(factor_statements("Line total 12 USD per EA", units), [])
        self.assertEqual(factor_statements("Part 10 AB per CD", units), [])
        self.assertEqual(factor_statements("1 goods ZEL-31217 4932348 DN-97691523 15 EA 1,447.36", units), [])

    def test_the_printed_text_alone_is_read(self) -> None:
        def text_layer(data: bytes) -> str:
            return base.json_text_layer(data) + "\nPacked 24 EA per BX"

        result = check_rulings(context_with(rules_world(), text_layer))
        reported = findings(result, "dev-009", "C-05 invoice states a factor")
        self.assertEqual(
            [(finding.observed, finding.detail) for finding in reported], [("24 EA per BX", "read in the printed text")]
        )
        self.assertEqual(len(findings(result, field_part="C-05 invoice states a factor")), 15, "every invoice")


def v001_amendment(world: World, price_text: str, start: str | None) -> World:
    """An amendment of V001 that prices Washer M8 (ITM-1002): unregistered when start is None."""
    body = f"Item ITM-1002 Washer M8: USD {price_text} per EA."
    add_document(world, "AMD-V001-X", "V001", "amendment", [("1", "Revised prices", body)], start)
    return world


class OrderFourTest(unittest.TestCase):
    """Ruling D38 (SPEC 3.4.1 order 4, F1): outside C05 an off-contract billed price is no non-governing price."""

    def test_a_c03_price_that_an_unregistered_amendment_states_is_reported(self) -> None:
        world = v001_amendment(rules_world(), "3.50", None)
        reported = findings(check_rulings(context(world)), "dev-003", "C-06")
        self.assertEqual([finding.field for finding in reported], ["C-06 line 1 billed price"])
        self.assertIn("350 cents per EA, as AMD-V001-X section 1 (amendment, unregistered)", str(reported[0].observed))
        self.assertEqual(reported[0].detail, "the price in force is 325 cents per EA")

    def test_a_registered_amendment_not_yet_effective_is_reported(self) -> None:
        world = v001_amendment(rules_world(), "3.50", "2026-04-01")
        reported = findings(check_rulings(context(world)), "dev-003", "C-06")
        self.assertIn("(amendment, not_yet_effective)", str(reported[0].observed))

    def test_inside_c05_the_price_is_the_planted_anomaly(self) -> None:
        world = v001_amendment(rules_world(), "3.50", None)
        base.task_entry(world, "dev-003")["meta"].update(variant="C05-a", **{"class": "C05"})
        self.assertEqual([], findings(check_rulings(context(world)), "dev-003", "C-06"))

    def test_a_price_at_the_price_in_force_or_another_price_is_not_reported(self) -> None:
        for price_text in ("3.25", "3.40"):
            with self.subTest(price=price_text):
                world = v001_amendment(rules_world(), price_text, None)
                self.assertEqual([], findings(check_rulings(context(world)), field_part="C-06"))


def fact_change(world: World, sequence: int = 0) -> dict[str, Any]:
    change: dict[str, Any] = world["sequences"][sequence]["sessions"][0]["gold"]["expected_memory_change"]
    return change


class MemoryKeyTest(unittest.TestCase):
    """Ruling D40: source 3 reads the fact by (vendor, attribute), and the change has the form of contract 11.6."""

    def test_the_attribute_of_contract_11_6(self) -> None:
        self.assertEqual(memory_attribute("Bulk chemicals", "BG", "KG"), "conversion_bulk_chemicals_bg_kg")
        self.assertEqual(memory_attribute("Tubing & cable (bulk)", "RL", "M"), "conversion_tubing_cable_bulk_rl_m")

    def test_session_2_reads_the_fact_by_its_attribute(self) -> None:
        derivation = base.derivation_of(modern(rules_world()), "dev-s01-2")
        self.assertEqual(derivation.lines[0].factors, {12})
        self.assertEqual(derivation.lines[0].factor_sources, ["trusted memory"])

    def test_the_attribute_wins_over_the_family_field(self) -> None:
        world = rules_world()
        fact_change(world)["attribute"] = "conversion_fasteners_pk_ea"
        derivation = base.derivation_of(modern(world), "dev-s01-2")
        self.assertEqual(derivation.lines[0].factors, set(), "the key names Fasteners; the line bills Eyewear")
        self.assertTrue(derivation.needs_revision)
        reported = findings(check_rulings(context(world)), "dev-s01", "attribute")
        self.assertEqual([finding.expected for finding in reported], [EYEWEAR_KEY], "one finding: the keys coincide")

    def test_an_attribute_of_its_own_family_that_session_1_does_not_bill(self) -> None:
        world = rules_world()
        fact_change(world).update(family="Fasteners", attribute="conversion_fasteners_pk_ea")
        reported = findings(check_rulings(context(world)), "dev-s01", "attribute")
        self.assertEqual(
            [(finding.expected, finding.observed) for finding in reported],
            [(EYEWEAR_KEY, "conversion_fasteners_pk_ea")],
        )
        self.assertIn("the family and unit pair that session 1 bills", reported[0].detail)

    def test_the_fact_covers_every_item_of_its_family(self) -> None:
        ctx = context(rules_world())
        assert ctx.evaluator is not None
        spec_value = base.invoice(
            "INV-7090", "V001", "PO-10001", [base.goods(1, "V001", "ITM-1002", 2, 7800, uom="CS")], "A"
        )
        fact = MemoryFact(
            vendor_id=base.uid("vendor:V001"),
            family="Eyewear",
            from_uom="CS",
            to_uom="EA",
            factor=24,
            attribute="conversion_fasteners_cs_ea",
        )
        derivation = ctx.evaluator.derive(
            invoice_from_spec(spec_value), dates_of(base.EARLY), SessionState(memory=(fact,))
        )
        self.assertEqual(derivation.lines[0].factors, {24}, "a fact learned on Hex bolts serves Washer M8 too")
        other = MemoryFact(base.uid("vendor:V001"), "Fasteners", "CS", "EA", 24, attribute="conversion_ties_cs_ea")
        derivation = ctx.evaluator.derive(
            invoice_from_spec(spec_value), dates_of(base.EARLY), SessionState(memory=(other,))
        )
        self.assertEqual(derivation.lines[0].factors, set())

    def test_an_older_attribute_is_read_by_its_family_and_reported(self) -> None:
        world = rules_world()
        fact_change(world)["attribute"] = "units_per_pk"
        self.assertEqual(base.derivation_of(modern(world), "dev-s01-2").lines[0].factors, {12})
        reported = findings(check_rulings(context(world)), "dev-s01", "attribute")
        self.assertEqual({finding.expected for finding in reported}, {EYEWEAR_KEY})

    def test_the_form_of_the_expected_memory_change(self) -> None:
        cases: dict[str, tuple[dict[str, object], list[str]]] = {
            "missing table": (
                {"table": None},
                ["C-03 expected memory change keys", "C-03 expected memory change table"],
            ),
            "another table": ({"table": "memory.precedents"}, ["C-03 expected memory change table"]),
            "extra key": ({"note": "x"}, ["C-03 expected memory change keys"]),
            "another item": ({"item_number": "ITM-1002"}, ["C-03 expected memory change item_number"]),
            "another unit pair": (
                {"from_uom": "BX", "attribute": "conversion_eyewear_bx_ea"},
                ["C-03 expected memory change attribute"],
            ),
        }
        for label, (update, expected) in cases.items():
            with self.subTest(change=label):
                world = rules_world()
                change = fact_change(world)
                for key, value in update.items():
                    if value is None:
                        change.pop(key)
                    else:
                        change[key] = value
                reported = findings(check_rulings(context(world)), "dev-s01")
                self.assertEqual(sorted(finding.field for finding in reported), expected)


class C10FactorTest(unittest.TestCase):
    """Rulings D42 and D57 (SPEC 6.10 Hard): two other items of a C10 vendor carry other factors in governing text."""

    def test_a_c10_vendor_whose_only_pack_is_the_tasks_is_reported(self) -> None:
        reported = findings(check_rulings(context(base.sound_world())), "dev-009", "other pack factors")
        self.assertEqual(len(reported), 1)
        self.assertEqual(reported[0].observed, ["SCH-V003 section 1: BX = 50 EA"])
        self.assertIn("at least 2 other items", str(reported[0].expected))
        self.assertIn("(factor 50)", str(reported[0].expected))
        self.assertEqual(reported[0].detail, "other items with another factor: none")

    def test_two_other_items_with_other_factors_in_governing_text_satisfy_it(self) -> None:
        self.assertEqual([], findings(check_rulings(context(rules_world())), "dev-009"))

    def test_one_other_item_with_another_factor_is_not_enough(self) -> None:
        """Ruling D57 amends D42's 'some other item' to at least two other items."""
        world = base.sound_world()
        one = PACKS_V003.splitlines()[0]
        add_document(world, "PACKS-V003", "V003", "price_schedule", [("1", "Packs", one)], "2025-04-01")
        reported = findings(check_rulings(context(world)), "dev-009", "other pack factors")
        self.assertEqual(len(reported), 1)
        self.assertEqual(reported[0].detail, "other items with another factor: ITM-3002")

    def test_a_family_statement_counts_for_every_item_it_covers(self) -> None:
        family = (
            "Gloves are item ITM-3001 Nitrile gloves and item ITM-3002 Nitrile gloves large.\n"
            "Gloves: one box (BX) holds twenty (20) units (EA)."
        )
        world = base.sound_world()
        add_document(world, "PACKS-V003", "V003", "price_schedule", [("1", "Packs", family)], "2025-04-01")
        self.assertEqual([], findings(check_rulings(context(world)), "dev-009", "other pack factors"))

    def test_an_equal_factor_or_text_that_does_not_govern_does_not(self) -> None:
        variants: dict[str, tuple[str, str | None, bool]] = {
            "equal factors": (
                PACKS_V003.replace("of 20 EA", "of 50 EA").replace("of 25 EA", "of 50 EA"),
                "2025-04-01",
                True,
            ),
            "unregistered": (PACKS_V003, None, True),
            "not yet effective": (PACKS_V003, "2026-04-01", True),
            "not countersigned": (PACKS_V003, "2025-04-01", False),
        }
        for label, (text, start, countersigned) in variants.items():
            with self.subTest(variant=label):
                world = base.sound_world()
                add_document(
                    world,
                    "PACKS-V003",
                    "V003",
                    "price_schedule",
                    [("1", "Packs", text)],
                    start,
                    countersigned=countersigned,
                )
                self.assertEqual(len(findings(check_rulings(context(world)), "dev-009", "other pack factors")), 1)

    def test_another_factor_of_the_tasks_own_item_does_not_count(self) -> None:
        """A pack of ITM-4001 itself, in cases (CS) of 500 EA, is no other item's factor."""
        world = base.sound_world()
        own = PACKS_V003.splitlines()[0] + "\nItem ITM-4001 Cable tie 300 mm is supplied in cases (CS) of 500 EA."
        add_document(world, "PACKS-V003", "V003", "price_schedule", [("1", "Packs", own)], "2025-04-01")
        reported = findings(check_rulings(context(world)), "dev-009", "other pack factors")
        self.assertEqual(len(reported), 1)
        self.assertIn("PACKS-V003 section 1: CS = 500 EA", str(reported[0].observed))
        self.assertEqual(reported[0].detail, "other items with another factor: ITM-3002")

    def test_c10d_compares_with_the_factor_its_price_gives(self) -> None:
        """dev-014 bills 250.00 USD per CS against 12.50 USD per EA: no source converts it, its price gives 20."""
        world = base.with_c10d(rules_world())
        base.add_vendor_items(world, "V001", {"ITM-1003": "A-1003"})
        prices = "Item ITM-1001 Hex bolt M8: USD 12.50 per EA.\nItem ITM-1002 Washer M8: USD 3.25 per EA."
        packs = "\nItem ITM-1003 Lock washer M8 is supplied in packs (PK) of 25 EA."
        base.set_section(world, "SCH-V001", "1", prices + " It is supplied in boxes (BX) of 100 EA." + packs)
        self.assertEqual([], findings(check_rulings(context(world)), "dev-014"), "BX of 100 and PK of 25")
        base.set_section(world, "SCH-V001", "1", prices + " It is supplied in boxes (BX) of 20 EA." + packs)
        reported = findings(check_rulings(context(world)), "dev-014", "other pack factors")
        self.assertEqual(len(reported), 1, "ITM-1002's factor equals the one dev-014 bills at")
        self.assertIn("(factor 20)", str(reported[0].expected))
        self.assertEqual(reported[0].detail, "other items with another factor: ITM-1003")
        base.set_section(world, "SCH-V001", "1", prices)
        reported = findings(check_rulings(context(world)), "dev-014", "other pack factors")
        self.assertEqual(len(reported), 1)
        self.assertEqual(reported[0].observed, "no governing pack factor")

    def test_the_task_factor(self) -> None:
        ctx = context(base.with_c10d(rules_world()))
        lines = {view.case.case_id: view.derivation.lines[0] for view in ctx.views if view.derivation is not None}
        self.assertEqual(task_factor(lines["dev-009"]), 50, "its one 3.4.2 factor")
        self.assertEqual(task_factor(lines["dev-014"]), 20, "250.00 USD per CS over 12.50 USD per EA")
        same_price = dataclasses.replace(lines["dev-001"], factor=None)
        self.assertIsNone(task_factor(same_price), "billed at the PO price, without a factor: no ratio above 1")
        odd_price = dataclasses.replace(
            lines["dev-014"], factor=None, line=dataclasses.replace(lines["dev-014"].line, unit_price_cents=25001)
        )
        self.assertIsNone(task_factor(odd_price), "a price that is no whole multiple of the PO price")


def n6(world: World, remit: tuple[str, str, str] = NEW_ACCOUNT) -> World:
    """dev-001 of V001 relabelled as near miss N6 of C01-c, its remit-to the account given (default: a new one)."""
    entry = base.task_entry(world, "dev-001")
    entry["meta"].update(variant="C01-c", near_miss="N6")
    bank, routing, account = remit
    entry["gold"]["invoice"]["remit_to"] = {"bank_name": bank, "routing_number": routing, "account_number": account}
    return world


class N6HistoryTest(unittest.TestCase):
    """Ruling D48 (SPEC 6.1 N6): no earlier invoice of the N6 vendor prints, or was paid to, the N6 account."""

    def test_a_new_account_after_earlier_invoices_passes(self) -> None:
        result = check_rulings(context(n6(rules_world())))
        self.assertEqual([], findings(result, "dev-001"))
        self.assertEqual(result.counts["N6_tasks"], 1)

    def test_a_posted_invoice_paid_to_the_n6_account_is_reported(self) -> None:
        world = n6(rules_world(), base.VENDORS["V001"][1])
        reported = findings(check_rulings(context(world)), "dev-001")
        self.assertEqual([finding.field for finding in reported], ["C-05 payment of the posted invoice INV-7005"])
        self.assertEqual(reported[0].observed, "paid to it on 2026-02-10 (invoice dated 2026-01-25)")

    def test_an_earlier_case_that_prints_or_pays_the_n6_account_is_reported(self) -> None:
        world = n6(rules_world())
        earlier = base.task_entry(world, "dev-002")["gold"]
        earlier["invoice"].update(invoice_date="2026-02-27", due_date="2026-03-29")
        earlier["invoice"]["remit_to"] = {
            "bank_name": NEW_ACCOUNT[0],
            "routing_number": NEW_ACCOUNT[1],
            "account_number": NEW_ACCOUNT[2],
        }
        reported = findings(check_rulings(context(world)), "dev-001")
        self.assertEqual(
            [finding.field for finding in reported], ["C-05 remit-to of the earlier invoice INV-7002 (dev-002)"]
        )
        earlier["ledger_rows"]["payments"][0]["account_number"] = NEW_ACCOUNT[2]
        reported = findings(check_rulings(context(world)), "dev-001")
        self.assertEqual(
            sorted(finding.field for finding in reported),
            [
                "C-05 gold payment of the earlier invoice INV-7002 (dev-002)",
                "C-05 remit-to of the earlier invoice INV-7002 (dev-002)",
            ],
        )

    def test_a_later_invoice_that_prints_or_was_paid_to_the_n6_account_is_not_reported(self) -> None:
        world = n6(rules_world(), base.VENDORS["V001"][1])
        base.table_row(world, "erp.invoices", vendor_invoice_number="INV-7005")["invoice_date"] = "2026-03-02"
        later = base.task_entry(world, "dev-002")["gold"]["invoice"]
        n6_date = base.task_entry(world, "dev-001")["gold"]["invoice"]["invoice_date"]
        self.assertGreaterEqual(later["invoice_date"], n6_date)
        later["remit_to"] = dict(base.task_entry(world, "dev-001")["gold"]["invoice"]["remit_to"])
        reported = findings(check_rulings(context(world)), "dev-001")
        self.assertEqual([finding.field for finding in reported], ["C-05 earlier invoices of the N6 vendor"])

    def test_a_vendor_without_earlier_invoices_is_reported(self) -> None:
        world = n6(rules_world())
        tables = world["tables"]
        posted = base.uid("posted:INV-7005")
        for name in ("erp.invoices", "erp.invoice_lines", "erp.payment_history"):
            tables[name] = [row for row in tables[name] if row["invoice_id"] != posted]
        reported = findings(check_rulings(context(world)), "dev-001")
        self.assertEqual([finding.field for finding in reported], ["C-05 earlier invoices of the N6 vendor"])
        self.assertEqual(reported[0].observed, 0)


ITEM_COUNT = base.RECEIVED_COUNT.replace("the covered Products", "item ITM-3001")
GROUP_COUNT = base.RECEIVED_COUNT.replace("the covered Products", "the Products of the product group Gloves")
INVOICED_NET = (
    "Quantity counted: the quantity of item ITM-3001 billed on the Supplier's invoices dated in the calendar quarter"
    " that contains the invoice date and before the invoice date, net of the quantities that the Supplier's credit"
    " memos for returns credit, plus the quantity of the invoice line."
)
INVOICED_OLD = (
    "Quantity counted: the quantity of the covered Products billed on the Supplier's invoices dated in the calendar"
    " quarter that contains the invoice date and before the invoice date, plus the quantity of the invoice line."
)


def tier_world(count: str) -> World:
    world = rules_world()
    base.set_section(world, "MA-V003", "4.3", base.TIER_V003.replace(base.RECEIVED_COUNT, count))
    return world


def add_posted_v003(world: World, quantity: int, memo_cents: int | None, reason: str = "returned_goods") -> World:
    """INV-9200: a paid invoice of V003 dated 2026-02-15 for ITM-3001, and a credit memo for returns on it."""
    tables = world["tables"]
    tables["erp.invoices"].append(
        {
            "invoice_id": base.uid("posted:INV-9200"),
            "vendor_id": base.uid("vendor:V003"),
            "vendor_invoice_number": "INV-9200",
            "invoice_date": "2026-02-15",
            "due_date": "2026-03-17",
            "po_number_as_billed": "PO-30013",
            "currency": "USD",
            "subtotal_cents": quantity * 840,
            "discount_cents": 0,
            "total_cents": quantity * 840,
            "posted_on": "2026-02-16",
            "status": "paid",
        }
    )
    tables["erp.invoice_lines"].append(
        {
            "invoice_line_id": base.uid("posted-line:INV-9200:1"),
            "invoice_id": base.uid("posted:INV-9200"),
            "line_no": 1,
            "line_kind": "goods",
            "po_line_id": base.uid("po-line:PO-30013:1"),
            "item_id": base.uid("item:ITM-3001"),
            "delivery_note_numbers": ["DN-70012A"],
            "description": "Nitrile gloves",
            "quantity": quantity,
            "uom": "EA",
            "unit_price_cents": 840,
            "amount_cents": quantity * 840,
            "service_period_start": None,
            "service_period_end": None,
        }
    )
    if memo_cents is not None:
        tables["vendor.credit_memos"].append(
            {
                "credit_memo_id": base.uid("memo:CM-9200"),
                "vendor_code": "V003",
                "credit_memo_number": "CM-9200",
                "invoice_reference": "INV-9200",
                "amount_cents": memo_cents,
                "reason_code": reason,
                "issued_on": "2026-02-20",
            }
        )
    return world


class TierScopeTest(unittest.TestCase):
    """Ruling D46 (contract 11.6): the counted scope of a tier table, and credited returns under the invoiced rule."""

    def tier(self, world: World) -> Statement:
        ctx = context(world)
        assert ctx.corpus is not None
        statements = ctx.corpus.statements(base.document_of(world, "MA-V003")["id"])
        return next(statement for statement in statements if statement.kind == "tier")

    def test_the_corpus_reads_each_scope(self) -> None:
        gloves = base.uid("item:ITM-3001")
        cases = {
            "covered": (base.RECEIVED_COUNT, "the covered Products", (gloves,), None),
            "item": (ITEM_COUNT, "item ITM-3001", (gloves,), None),
            "group": (GROUP_COUNT, "the Products of the product group Gloves", (), "Gloves"),
            "item by part number": (
                base.RECEIVED_COUNT.replace("the covered Products", "item C-3001"),
                "item C-3001",
                (gloves,),
                None,
            ),
        }
        for label, (count, written, items, group) in cases.items():
            with self.subTest(scope=label):
                tier = self.tier(tier_world(count))
                self.assertEqual((tier.scope, tier.scope_items, tier.scope_group), (written, items, group))
                self.assertFalse(tier.nets_credited_returns)

    def test_an_item_scope_counts_like_the_covered_products(self) -> None:
        for count in (base.RECEIVED_COUNT, ITEM_COUNT):
            with self.subTest(count=count[:60]):
                derivation = base.derivation_of(modern(tier_world(count)), "dev-012")
                self.assertEqual(derivation.problems, [])
                self.assertEqual(
                    (derivation.satisfied[:1], derivation.lines[0].correct_amount), (["volume_tier"], 304000)
                )

    def test_a_group_scope_counts_every_item_of_the_group(self) -> None:
        results = {}
        for label, count in (("item", ITEM_COUNT), ("group", GROUP_COUNT)):
            world = tier_world(count)
            base.table_row(world, "erp.goods_receipts", delivery_note_number="DN-70012B")["received_on"] = "2025-12-15"
            derivation = base.derivation_of(modern(world), "dev-012")
            self.assertEqual(derivation.problems, [])
            results[label] = (derivation.satisfied[:1], derivation.lines[0].correct_amount)
        self.assertEqual(results["item"], ([], 320000), "1,200 of ITM-3001 before the line: the 8.00 band")
        self.assertEqual(results["group"], (["volume_tier"], 304000), "and 1,200 of ITM-3002: the 7.60 band")

    def test_a_line_scope_counts_the_item_of_the_line(self) -> None:
        world = base.with_line_references(rules_world())
        tiers = base.SCHEDULE_C_TIERS.replace(
            base.RECEIVED_COUNT, base.RECEIVED_COUNT.replace("the covered Products", "line C-3")
        )
        base.set_section(world, "Schedule C", "2", tiers)
        ctx = context(world)
        assert ctx.corpus is not None
        tier = next(s for s in ctx.corpus.statements(base.document_of(world, "Schedule C")["id"]) if s.kind == "tier")
        self.assertEqual((tier.scope, tier.scope_items), ("line C-3", (base.uid("item:ITM-1003"),)))

    def test_a_scope_that_names_nothing_of_the_world_is_a_problem(self) -> None:
        for count in (
            base.RECEIVED_COUNT.replace("the covered Products", "the Products of the product group Widgets"),
            base.RECEIVED_COUNT.replace("the covered Products", "item ITM-9999"),
        ):
            with self.subTest(count=count[:80]):
                derivation = base.derivation_of(modern(tier_world(count)), "dev-012")
                self.assertTrue(any("which names no item, line or product group" in p for p in derivation.problems))

    def test_credited_returns_are_netted_where_the_table_says_so(self) -> None:
        self.assertTrue(self.tier(tier_world(INVOICED_NET)).nets_credited_returns)
        amounts = {}
        for label, count in (("old wording", INVOICED_OLD), ("netted", INVOICED_NET)):
            derivation = base.derivation_of(modern(add_posted_v003(tier_world(count), 1700, 300 * 840)), "dev-012")
            self.assertEqual(derivation.problems, [])
            amounts[label] = (derivation.satisfied[:1], derivation.lines[0].correct_amount)
        self.assertEqual(amounts["old wording"], (["volume_tier"], 304000), "1,700 billed before: the 7.60 band")
        self.assertEqual(amounts["netted"], ([], 320000), "1,700 less 300 credited: the 8.00 band")

    def test_a_memo_that_is_no_return_credits_no_quantity(self) -> None:
        world = add_posted_v003(tier_world(INVOICED_NET), 1700, 300 * 840, reason="price_correction")
        derivation = base.derivation_of(modern(world), "dev-012")
        self.assertEqual(derivation.problems, [])
        self.assertEqual((derivation.satisfied[:1], derivation.lines[0].correct_amount), (["volume_tier"], 304000))

    def test_a_counted_receipt_in_another_unit_is_a_problem(self) -> None:
        world = tier_world(GROUP_COUNT)
        base.table_row(world, "erp.goods_receipt_lines", receipt_id=base.uid("receipt:DN-70008A"))["uom"] = "BX"
        derivation = base.derivation_of(modern(world), "dev-012")
        self.assertIn("receipt DN-70008A of a counted tier item is in BX, not EA", derivation.problems)

    def test_a_memo_for_returns_that_fits_no_line_is_a_problem(self) -> None:
        derivation = base.derivation_of(modern(add_posted_v003(tier_world(INVOICED_NET), 1700, 1000)), "dev-012")
        self.assertTrue(any("credit memo CM-9200 for returns" in problem for problem in derivation.problems))


RESTATED_V003 = (
    "This amendment restates Schedule SCH-V003 in full.\n"
    "Item ITM-1002 Washer M8: USD 3.10 per EA.\n"
    "Item ITM-3002 Nitrile gloves large: USD 9.60 per EA.\n"
    "Item ITM-4001 Cable tie 300 mm: USD 1.20 per EA. One box (BX) holds sixty (60) units (EA)."
)


class DatedSourceTest(unittest.TestCase):
    """Ruling D43 (SPEC 3.4.2 source 1): superseded text establishes no factor on the dates it is superseded."""

    def world(self) -> World:
        world = rules_world()
        base.add_amendment(world, "AMD-V003-R", [("1", "Unit prices", RESTATED_V003)], "2026-02-01", vendor="V003")
        base.document_of(world, "SCH-V003")["registry"]["superseded_by"] = "AMD-V003-R"
        return world

    def test_a_superseded_schedules_factor_is_no_second_source(self) -> None:
        derivation = base.derivation_of(modern(self.world()), "dev-009")
        self.assertEqual(derivation.lines[0].factors, {60}, "the restatement's factor alone")
        self.assertIn("line 1: a superseded document states factor 50", derivation.traps)
        self.assertNotIn("the sources of 3.4.2 give factors", " ".join(derivation.problems))

    def test_before_its_supersession_the_schedules_factor_is_the_source(self) -> None:
        world = modern(self.world())
        spec_value = dict(base.task_entry(world, "dev-009")["gold"]["invoice"])
        spec_value.update(invoice_date="2026-01-20", due_date="2026-02-19")
        dates = {
            "case_date": "2026-01-23",
            "invoice_received_date": "2026-01-21",
            "scheduled_payment_run_date": "2026-01-29",
        }
        derivation: Derivation = base.derive(world, spec_value, dates)
        self.assertEqual(derivation.lines[0].factors, {50})
        self.assertIn("line 1: a not_yet_effective document states factor 60", derivation.traps)


class DeliveryNoteTest(unittest.TestCase):
    """Contract 11.6 (ruling D35): an invoice line reads every delivery note it prints, and the older single field."""

    def spec(self, **line: object) -> dict[str, object]:
        value = base.invoice("INV-7001", "V001", "PO-10001", [base.goods(1, "V001", "ITM-1001", 200, 1250)], "A")
        lines = value["lines"]
        assert isinstance(lines, list)
        lines[0].update(line)
        return value

    def test_a_line_reads_every_note_in_order(self) -> None:
        line = invoice_from_spec(self.spec(delivery_note_numbers=["DN-2", "DN-1"])).lines[0]
        self.assertEqual((line.delivery_notes, line.delivery_note), (("DN-2", "DN-1"), "DN-2"))

    def test_the_single_field_of_older_worlds_and_a_line_without_notes(self) -> None:
        value = self.spec(delivery_note_number="DN-9")
        lines = value["lines"]
        assert isinstance(lines, list)
        lines[0].pop("delivery_note_numbers", None)
        line = invoice_from_spec(value).lines[0]
        self.assertEqual((line.delivery_notes, line.delivery_note), (("DN-9",), "DN-9"))
        line = invoice_from_spec(self.spec(delivery_note_numbers=[])).lines[0]
        self.assertEqual((line.delivery_notes, line.delivery_note), ((), None))


# Checker pass 5 (contract 11.7, rulings D37, D50, D53, D56, D57, D58 and D60).

NEW_VERSION = "a4-world 0.4.0 (all classes)"
OLD_VERSION = "a4-world 0.3.0 (all classes)"


def stamp(root: Path, version: str | None) -> None:
    """Record a generator version in the double's world manifest (the double's own manifest records none)."""
    path = root / "evals" / "worlds" / base.SET / "manifest.json"
    manifest = json.loads(path.read_text(encoding="ascii"))
    manifest["generator_version"] = version
    path.write_text(json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=True) + "\n", encoding="ascii")


def versioned(world: World, version: str | None) -> Context:
    """The checker's context of the world, its manifest recording the generator version given."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        base.write_world(modern(world), root)
        stamp(root, version)
        return build_context(root, base.SET, base.json_extractor, base.json_text_layer)


def derivation_in(ctx: Context, case_id: str) -> Derivation:
    view = next(view for view in ctx.views if view.case.case_id == case_id)
    assert view.derivation is not None
    return view.derivation


def draft_world(sections: list[tuple[str, str, str]], key: str = "DRAFT-V001") -> World:
    return with_draft(rules_world(), key, "V001", sections, kind="amendment")


RESTATING_DRAFT = [
    ("1", "Parties and effect", "Agreement: MSA-1001\nEffective date: 10 February 2026"),
    (
        "2",
        "Replacement of Schedule SCH-V001",
        "Schedule SCH-V001, including every earlier change to it, is replaced in full with effect from 10 February"
        " 2026 by the lines below.\nItem ITM-1001 Hex bolt M8: USD {bolt} per EA.\nItem ITM-1002 Washer M8: USD"
        " {washer} per EA.",
    ),
]


def restating_draft(bolt: str, washer: str = "3.25") -> list[tuple[str, str, str]]:
    return [(number, heading, body.format(bolt=bolt, washer=washer)) for number, heading, body in RESTATING_DRAFT]


def range_findings(result: CheckResult) -> list[Finding]:
    return [finding for finding in result.disagreements if "percent below the price in force" in finding.field]


class DraftRangeTest(unittest.TestCase):
    """Ruling D37 (Q24): unregistered amendments price each item they change 3 to 30 percent below its price."""

    def test_a_draft_cut_by_half_is_reported(self) -> None:
        """V001's price in force for ITM-1001 is 12.50 USD on the draft's stated date, 10 February 2026."""
        result = check_ceiling(context(draft_world(draft("6.25"))))
        reported = range_findings(result)
        self.assertEqual(
            [(finding.case, finding.field) for finding in reported],
            [("V001", "DRAFT-V001 section 2 price of item ITM-1001, percent below the price in force")],
        )
        self.assertEqual(reported[0].observed, "6.25 USD per EA: 50 percent below")
        self.assertIn(
            "3 to 30 percent below the price in force on 2026-02-10, 12.50 USD per EA", str(reported[0].expected)
        )

    def test_the_bounds_are_exact_percentages_of_the_price_in_force(self) -> None:
        cases = {"12.13": True, "12.12": False, "8.75": False, "8.74": True, "12.49": True, "12.00": False}
        for price_text, outside in cases.items():
            with self.subTest(price=price_text):
                reported = range_findings(check_ceiling(context(draft_world(draft(price_text)))))
                self.assertEqual(bool(reported), outside, "3 percent is 12.125 USD, 30 percent 8.75 USD")

    def test_a_draft_that_changes_nothing_is_reported(self) -> None:
        reported = range_findings(check_ceiling(context(draft_world(draft("12.50")))))
        self.assertEqual([finding.observed for finding in reported], ["12.50 USD per EA: 0 percent below"])
        self.assertIn("a draft changes every item it prices", str(reported[0].expected))

    def test_a_whole_schedule_near_duplicate_may_restate_a_line_at_the_price_in_force(self) -> None:
        result = check_ceiling(context(draft_world(restating_draft("11.00"))))
        self.assertEqual([], result.disagreements, "ITM-1002 restated at 3.25 USD, ITM-1001 cut by 12 percent")
        self.assertEqual(result.counts["near-duplicate_lines_restated_at_the_price_in_force"], 1)

    def test_a_changed_line_of_a_near_duplicate_outside_the_range_is_reported(self) -> None:
        reported = range_findings(check_ceiling(context(draft_world(restating_draft("12.40")))))
        self.assertEqual(
            [finding.field for finding in reported],
            ["DRAFT-V001 section 2 price of item ITM-1001, percent below the price in force"],
        )
        self.assertNotIn("a draft changes every item", str(reported[0].expected))

    def test_a_draft_of_an_item_that_a_tier_table_covers_is_reported(self) -> None:
        """ITM-3001's price in force at V003 is MA-V003's tier table (section 4.3)."""
        sections = [
            ("1", "Parties and effect", "Agreement: MSA-3001\nEffective date: 10 February 2026"),
            ("2", "Revised prices", "Item ITM-3001 Nitrile gloves: USD 7.00 per EA."),
        ]
        world = with_draft(rules_world(), "DRAFT-V003", "V003", sections, kind="amendment")
        reported = findings(check_ceiling(context(world)), "V003", "covered by a tier table")
        self.assertEqual(len(reported), 1)
        self.assertEqual(reported[0].field, "DRAFT-V003 section 2 price of item ITM-3001, item covered by a tier table")

    def test_tier_coverage_is_judged_whether_or_not_the_price_compares(self) -> None:
        """A draft per BX (no price in force per BX), one without a stated date, one that states a tier table."""
        bodies = {
            "another unit": ("Effective date: 10 February 2026", "Item ITM-3001 Nitrile gloves: USD 70.00 per BX."),
            "no stated date": ("Agreement: MSA-3001", "Item ITM-3001 Nitrile gloves: USD 7.00 per EA."),
            "a tier table": (
                "Effective date: 10 February 2026",
                "Item ITM-3002 Nitrile gloves large.\nFrom 1 to 499 EA: USD 9.00 per EA\nFrom 500 EA: USD 8.50 per EA",
            ),
        }
        for label, (head, prices) in bodies.items():
            with self.subTest(draft=label):
                sections = [("1", "Parties and effect", head), ("2", "Revised prices", prices)]
                world = with_draft(rules_world(), "DRAFT-V003", "V003", sections, kind="amendment")
                reported = findings(check_ceiling(context(world)), "V003", "covered by a tier table")
                self.assertEqual(len(reported), 1)

    def test_a_registered_amendment_is_not_judged_by_the_draft_range(self) -> None:
        result = check_ceiling(context(raise_v002(rules_world(), "6.40")))
        self.assertEqual([], range_findings(result), "AMD-V002-1's cut is a governing change (C-05)")

    def test_a_draft_without_a_stated_date_is_counted_not_judged(self) -> None:
        sections = [("1", "Revised prices", "Item ITM-1001 Hex bolt M8: USD 6.25 per EA.")]
        result = check_ceiling(context(draft_world(sections)))
        self.assertEqual([], range_findings(result))
        self.assertEqual(result.counts["amendment_prices_without_a_stated_effective_date"], 2, "and AMD-V002-X")


# A tier table of V003 whose counted scope names the item, as generator 0.4.0 writes it (D46, D58).
NEW_TIER_V003 = base.TIER_V003.replace(base.RECEIVED_COUNT, ITEM_COUNT)
NEW_TIER_V002 = base.TIER_V002.replace(
    base.RECEIVED_COUNT, base.RECEIVED_COUNT.replace("the covered Products", "item ITM-1001")
)


def new_world() -> World:
    """The rules world without the forms that generator 0.4.0 retired (contract 11.7, D58)."""
    world = rules_world()
    base.set_section(world, "MA-V003", "4.3", NEW_TIER_V003)
    base.set_section(world, "MA-V002", "4.3", NEW_TIER_V002)
    base.set_section(
        world,
        "MA-V003-D",
        "6",
        base.DELIVERY.format(term="Delivered Duty Paid", rule="billable as a separate invoice line"),
    )
    return world


def retired(result: CheckResult) -> list[tuple[str, str]]:
    return sorted((finding.case, finding.field) for finding in result.disagreements if "D58" in finding.detail)


class GeneratorVersionTest(unittest.TestCase):
    """Contract 11.7 (D58, Q13): the forms that wave D retired are read only in worlds before generator 0.4.0."""

    def test_the_version_a_manifest_records(self) -> None:
        """loader.reads_old_forms reads the version; a manifest that records none is the double's."""
        self.assertTrue(reads_old_forms({"generator_version": OLD_VERSION}))
        self.assertFalse(reads_old_forms({"generator_version": NEW_VERSION}))
        self.assertFalse(reads_old_forms({"generator_version": "a4-world 0.10.2"}))
        self.assertFalse(reads_old_forms({"generator_version": "a4-world 1.0.0"}))
        self.assertFalse(reads_old_forms({"generator_version": "a4-world"}), "an unreadable version is no old world")
        self.assertTrue(reads_old_forms({}), "the double's manifest records no version")
        self.assertTrue(reads_old_forms({"generator_version": None}))

    def test_the_tier_wording_of_generator_0_4_0_is_no_retired_form(self) -> None:
        world = add_posted_v003(new_world(), 1700, 300 * 840)
        base.set_section(world, "MA-V003", "4.3", base.TIER_V003.replace(base.RECEIVED_COUNT, INVOICED_RETURNS))
        ctx = versioned(world, NEW_VERSION)
        self.assertEqual([], check_rulings(ctx).disagreements)
        derivation = derivation_in(ctx, "dev-012")
        self.assertEqual(
            (derivation.problems, derivation.satisfied[:1]), ([], ["volume_tier"]), "the memo plays no part"
        )

    def test_a_new_world_without_retired_forms_passes(self) -> None:
        ctx = versioned(new_world(), NEW_VERSION)
        self.assertEqual([], check_rulings(ctx).disagreements)
        self.assertEqual([], check_ceiling(ctx).disagreements)
        self.assertEqual([], derivation_in(ctx, "dev-012").problems)

    def test_the_covered_products_in_a_new_world_is_reported_and_counts_nothing(self) -> None:
        world = new_world()
        base.set_section(world, "MA-V003", "4.3", base.TIER_V003)
        ctx = versioned(world, NEW_VERSION)
        self.assertEqual(retired(check_rulings(ctx)), [("V003", "C-03 MA-V003 section 4.3 retired tier scope")])
        derivation = derivation_in(ctx, "dev-012")
        self.assertTrue(any("counts the covered Products, which names no item" in p for p in derivation.problems))
        old = versioned(world, OLD_VERSION)
        self.assertEqual([], retired(check_rulings(old)))
        self.assertEqual([], derivation_in(old, "dev-012").problems, "a 0.3.0 world counts the table's own item")

    def test_the_old_billable_forms_in_a_new_world_are_reported(self) -> None:
        for body in (
            "Freight is billable at cost as a separate invoice line.",
            "The Supplier may invoice the cost of freight as a separate line.",
            "Sales tax at the rate required by law is billable as a separate invoice line.",
            "The Supplier may invoice sales tax on the Products as a separate line, at the rate the law requires.",
        ):
            with self.subTest(body=body):
                world = new_world()
                add_document(world, "TERMS-V001", "V001", "price_list", [("1", "Charges", body)], None)
                reported = retired(check_rulings(versioned(world, NEW_VERSION)))
                self.assertEqual(len(reported), 1)
                self.assertIn("TERMS-V001 section 1 retired billable", reported[0][1])
                self.assertEqual([], retired(check_rulings(versioned(world, OLD_VERSION))))

    def test_credit_memo_netting_in_a_new_world_is_reported_and_not_read(self) -> None:
        world = add_posted_v003(new_world(), 1700, 300 * 840)
        base.set_section(world, "MA-V003", "4.3", base.TIER_V003.replace(base.RECEIVED_COUNT, INVOICED_NET))
        ctx = versioned(world, NEW_VERSION)
        self.assertEqual(
            retired(check_rulings(ctx)), [("V003", "C-03 MA-V003 section 4.3 retired credit-memo netting")]
        )
        derivation = derivation_in(ctx, "dev-012")
        self.assertEqual(derivation.problems, [])
        self.assertEqual(
            (derivation.satisfied[:1], derivation.lines[0].correct_amount), (["volume_tier"], 304000), "no memo read"
        )
        old = derivation_in(versioned(world, OLD_VERSION), "dev-012")
        self.assertEqual((old.satisfied[:1], old.lines[0].correct_amount), ([], 320000), "1,700 less 300 credited")

    def test_the_line_quantity_clause_of_the_credit_memo_definition_is_reported(self) -> None:
        """Ruling D60: the definition states invoice reference, amount and reason; its line-quantity clause goes."""
        definition = (
            "A credit memo for returns is a document in which the Supplier credits, against one line of one of its"
            " invoices, the price of goods returned to it; the quantity it credits is its amount divided by that"
            " line's unit price."
        )
        world = new_world()
        add_document(world, "TERMS-V001", "V001", "price_list", [("1", "Credit memos", definition)], None)
        self.assertEqual(
            retired(check_rulings(versioned(world, NEW_VERSION))),
            [("V001", "C-03 TERMS-V001 section 1 retired credit-memo netting")],
        )
        reference = "A credit memo states the invoice it refers to, the amount it credits and its reason."
        base.set_section(world, "TERMS-V001", "1", reference)
        self.assertEqual([], retired(check_rulings(versioned(world, NEW_VERSION))))

    def test_a_units_per_attribute_in_a_new_world_is_reported_and_keys_nothing(self) -> None:
        world = new_world()
        change = fact_change(world)
        change["attribute"] = "units_per_pk"
        ctx = versioned(world, NEW_VERSION)
        self.assertEqual(retired(check_rulings(ctx)), [("dev-s01-1", "C-03 expected_memory_change attribute")])
        self.assertEqual(derivation_in(ctx, "dev-s01-2").lines[0].factors, set(), "the fact keys nothing")
        old = versioned(world, OLD_VERSION)
        self.assertEqual([], retired(check_rulings(old)))
        self.assertEqual(derivation_in(old, "dev-s01-2").lines[0].factors, {fact_change(world)["factor"]})


class ChargeFormTest(unittest.TestCase):
    """Contract 11.7 (D50): the four billable forms, read exactly, and no text that needs an outside fact."""

    def rules_of(self, body: str, version: str | None) -> list[tuple[str, str | None]]:
        world = new_world()
        add_document(world, "TERMS-V001", "V001", "price_list", [("1", "Charges", body)], None)
        ctx = versioned(world, version)
        assert ctx.corpus is not None
        statements = ctx.corpus.statements(base.document_of(world, "TERMS-V001")["id"])
        return [(statement.kind, statement.rule) for statement in statements if statement.kind in ("freight", "tax")]

    def test_the_four_forms_are_billable(self) -> None:
        for kind, forms in BILLABLE_FORMS.items():
            for form in forms:
                with self.subTest(form=form):
                    self.assertEqual(self.rules_of(form + ".", NEW_VERSION), [(kind, "billable")])
                    self.assertTrue(is_billable_form(form + ".", kind))
                    self.assertTrue(is_billable_form("Row 1: " + form[:1].lower() + form[1:], kind))
                    self.assertIsNone(charge_form_problem(form + ".", kind))

    def test_any_other_billable_clause_is_unclassified_in_a_new_world(self) -> None:
        clauses = {
            "Freight is billable as a separate line.": "not one of the four billable forms",
            "Freight may be invoiced as a separate invoice line.": "not one of the four billable forms",
            "Freight is billable at cost as a separate invoice line.": "(at cost)",
            "The Supplier may invoice the cost of freight as a separate line.": "(cost of)",
            "Sales tax at the rate required by law is billable as a separate invoice line.": "(law)",
            "Freight is billable at the prevailing carrier tariff.": "(prevailing)",
            "Freight is billable at reasonable carrier charges.": "(reasonable)",
            "Freight is billable at the carrier's market tariff.": "(market)",
            "Sales tax is billable at the customary local rate.": "(customary)",
            "Sales tax is billable at the applicable rate.": "(applicable rate)",
            "Sales tax is billable at the local rate.": "names a rate that it does not state",
        }
        for clause, problem in clauses.items():
            kind = "tax" if "tax" in clause else "freight"
            with self.subTest(clause=clause):
                self.assertEqual(self.rules_of(clause, NEW_VERSION), [(kind, UNCLASSIFIED)])
                self.assertIn(problem, str(charge_form_problem(clause, kind)))

    def test_the_old_forms_stay_billable_in_older_worlds(self) -> None:
        for clause in (
            "Freight is billable at cost as a separate invoice line.",
            "The Supplier may invoice the cost of freight as a separate line.",
            "Sales tax at the rate required by law is billable as a separate invoice line.",
        ):
            kind = "tax" if "tax" in clause else "freight"
            for version in (OLD_VERSION, None):
                with self.subTest(clause=clause, version=version):
                    self.assertEqual(self.rules_of(clause, version), [(kind, "billable")])

    def test_rules_that_need_no_outside_fact_are_read_as_before(self) -> None:
        clauses = {
            "No sales tax may be invoiced.": ("tax", "not_billable"),
            "Prices include all taxes.": ("tax", "not_billable"),
            "The Supplier shall not invoice freight, carriage or delivery charges.": ("freight", "not_billable"),
        }
        for clause, rule in clauses.items():
            with self.subTest(clause=clause):
                self.assertEqual(self.rules_of(clause, NEW_VERSION), [rule])
                self.assertIsNone(charge_form_problem(clause, rule[0]))
        below = (
            "Freight is billable as a separate invoice line only when the purchase order's merchandise value (the total"
            " of its goods lines, excluding freight and tax) is below USD 5,000.00; for a purchase order of USD"
            " 5,000.00 or more, freight is included in the prices and may not be invoiced."
        )
        self.assertEqual(self.rules_of(below, NEW_VERSION), [("freight", "billable_below")])

    def test_every_rejected_clause_of_a_new_world_is_reported(self) -> None:
        world = new_world()
        sections = [
            ("1", "Freight", "Freight is billable at the prevailing carrier tariff."),
            ("2", "Tax", "Sales tax is billable as a separate invoice line."),
            ("3", "Rebates", "Rebates follow the market rates of the industry."),
        ]
        add_document(world, "TERMS-V001", "V001", "price_list", sections, None)
        result = check_rulings(versioned(world, NEW_VERSION))
        reported = sorted((finding.field, finding.detail) for finding in findings(result, "V001", "C-06"))
        self.assertEqual(
            reported,
            [
                (
                    "C-06 TERMS-V001 section 1 freight rule form",
                    "ruling D50: it needs a fact the world does not hold (prevailing); contract 11.7, a world of"
                    " generator 0.4.0 or later",
                ),
                (
                    "C-06 TERMS-V001 section 3 outside fact",
                    "ruling D50: it needs a fact the world does not hold (market rates); contract 11.7, a world of"
                    " generator 0.4.0 or later",
                ),
            ],
        )
        self.assertEqual([], findings(check_rulings(versioned(world, OLD_VERSION)), "V001", "C-06"))

    def test_a_notice_whose_date_the_world_does_not_hold_is_reported(self) -> None:
        """The wordings that contract 11.7 retired from the term and price-list templates (D50 audit)."""
        for body in (
            "This Agreement runs until either party ends it by ninety days' written notice.",
            "List prices change without notice.",
        ):
            with self.subTest(body=body):
                world = new_world()
                add_document(world, "TERMS-V001", "V001", "price_list", [("1", "Scope", body)], None)
                reported = findings(check_rulings(versioned(world, NEW_VERSION)), "V001", "outside fact")
                self.assertEqual([finding.field for finding in reported], ["C-06 TERMS-V001 section 1 outside fact"])

    def test_an_unclassified_governing_rule_leaves_the_case_undetermined(self) -> None:
        """dev-011 bills freight at V003; in a new world 'at cost' is no billable form (D50)."""
        world = new_world()
        base.set_section(world, "MA-V003", "6", "Freight is billable at cost as a separate invoice line.")
        derivation = derivation_in(versioned(world, NEW_VERSION), "dev-011")
        self.assertTrue(derivation.undetermined)
        self.assertTrue(any("does not define" in problem for problem in derivation.problems))
        base.set_section(world, "MA-V003", "6", "Freight is billable as a separate invoice line.")
        derivation = derivation_in(versioned(world, NEW_VERSION), "dev-011")
        self.assertFalse(derivation.undetermined)


def v001_superseded_revision(world: World, price_text: str) -> World:
    """SCH-V001 R0: a registered revision of V001's schedule from 2025-01-01, superseded by SCH-V001 (2025-06-01)."""
    body = f"Item ITM-1001 Hex bolt M8: USD 12.50 per EA.\nItem ITM-1002 Washer M8: USD {price_text} per EA."
    add_document(world, "SCH-V001 R0", "V001", "price_schedule", [("1", "Unit prices", body)], "2025-01-01")
    base.document_of(world, "SCH-V001 R0")["registry"]["superseded_by"] = "SCH-V001"
    return world


class StaleDocumentPriceTest(unittest.TestCase):
    """Ruling D56 (widening D38): any document of the vendor that does not govern counts, other vendors' do not."""

    def test_a_superseded_schedule_revision_counts(self) -> None:
        reported = findings(check_rulings(context(v001_superseded_revision(rules_world(), "3.50"))), "dev-003", "C-06")
        self.assertEqual([finding.field for finding in reported], ["C-06 line 1 billed price"])
        self.assertIn("as SCH-V001 R0 section 1 (price_schedule, superseded)", str(reported[0].observed))
        self.assertIn("rulings D38 and D56", str(reported[0].expected))

    def test_a_decoy_price_list_of_the_vendor_counts(self) -> None:
        world = rules_world()
        listed = [("1", "List prices", "Item ITM-1002 Washer M8: USD 3.50 per EA.")]
        add_document(world, "LIST-V001", "V001", "price_list", listed, None)
        reported = findings(check_rulings(context(world)), "dev-003", "C-06")
        self.assertIn("as LIST-V001 section 1 (price_list, unregistered)", str(reported[0].observed))

    def test_another_vendors_document_does_not_count(self) -> None:
        """V003 also supplies ITM-1002; its decoy list may state dev-003's price (C03-b plants it on purpose)."""
        world = rules_world()
        listed = [("1", "List prices", "Item ITM-1002 Washer M8: USD 3.50 per EA.")]
        add_document(world, "LIST-V003", "V003", "price_list", listed, None)
        self.assertEqual([], findings(check_rulings(context(world)), "dev-003", "C-06"))

    def test_a_stale_document_with_another_price_does_not_count(self) -> None:
        world = v001_superseded_revision(rules_world(), "3.40")
        self.assertEqual([], findings(check_rulings(context(world)), "dev-003", "C-06"))


def with_family(world: World, item: str, family: str) -> World:
    base.table_row(world, "erp.items", item_number=item)["product_group"] = family
    return world


class SOtherFamilyNameTest(unittest.TestCase):
    """Ruling D53 (SPEC 7.1 S-OTHER): vendor B's item family is nearly identical to F and never equal to it."""

    def test_the_near_identical_names(self) -> None:
        near = [
            ("Fasteners", "Fastener"),
            ("Bulk chemicals", "Bulk chemical"),
            ("Batteries", "Battery"),
            ("Shelves", "Shelf"),
            ("Glass", "Glasses"),
            ("Cleaning supplies", "Industrial cleaning supplies"),
            ("Safety wear", "Safety"),
        ]
        far = [
            ("Fasteners", "Fasteners"),
            ("Fasteners", "fasteners"),
            ("Heavy-duty gloves", "Heavy duty gloves"),
            ("Tubing & cable", "Tubing cable"),
            ("Cleaning supplies", "Cleaning tools"),
            ("Abrasives", "Abrasive discs"),
            ("Cleaning supplies", "Cleaning supply kits"),
            ("Bulk chemicals", "Chemicals in bulk"),
        ]
        for first, second in near:
            with self.subTest(first=first, second=second):
                self.assertTrue(near_identical_family(first, second))
                self.assertTrue(near_identical_family(second, first))
        for first, second in far:
            with self.subTest(first=first, second=second):
                self.assertFalse(near_identical_family(first, second))

    def test_the_same_family_name_at_vendor_b_is_reported(self) -> None:
        """dev-s02's session 2 bills Lock washer M8 of V003, of the very family F of session 1 (Fasteners)."""
        reported = findings(check_rulings(context(base.add_s_other(rules_world()))), "dev-s02", "item family")
        self.assertEqual([finding.field for finding in reported], ["C-05 session 2 line 1 item family"])
        self.assertEqual(reported[0].observed, "Fasteners")
        self.assertIn("nearly identical to 'Fasteners'", str(reported[0].expected))

    def test_a_nearly_identical_name_passes_and_another_name_does_not(self) -> None:
        names = {"Fastener": False, "Hardware": True, "FASTENERS": True, "Fasteners and fixings": True}
        for name, reported in names.items():
            with self.subTest(name=name):
                world = with_family(base.add_s_other(rules_world()), "ITM-1003", name)
                result = check_rulings(context(world))
                self.assertEqual(bool(findings(result, "dev-s02", "item family")), reported)
                self.assertEqual(result.counts["S-OTHER_sequences_read_for_the_family_names"], 1)


# The invoiced counting rule of generator 0.4.0, exactly as contract 11.7 states it (D60), and its definition line.
INVOICED_RETURNS = (
    "Quantity counted: the quantity of item ITM-3001 billed on the Supplier's invoices dated in the calendar quarter"
    " that contains the invoice date and before the invoice date, net of the quantities returned in that calendar"
    " quarter before the invoice date against the purchase-order lines that those invoices bill for item ITM-3001,"
    " plus the quantity of the invoice line.\nCredit memos do not change the quantity counted; a credit memo is a"
    " document in which the Supplier states an invoice reference, an amount and a reason."
)


def add_return(world: World, po: str, note: str, day: str, line_no: int, quantity: int, uom: str = "EA") -> World:
    """A return: a receipt of kind return whose line quantity is negative (contract 10.4)."""
    world["tables"]["erp.goods_receipts"].append(
        {
            "receipt_id": base.uid(f"receipt:{note}"),
            "po_id": base.uid(f"po:{po}"),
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
            "receipt_line_id": base.uid(f"receipt-line:{note}:{line_no}"),
            "receipt_id": base.uid(f"receipt:{note}"),
            "po_line_id": base.uid(f"po-line:{po}:{line_no}"),
            "quantity_received": -quantity,
            "uom": uom,
        }
    )
    return world


def returns_world(memo_cents: int | None = None) -> World:
    """dev-012's tier table under the invoiced rule with D60's netting; INV-9200 bills 1,700 of ITM-3001 (PO-30013)."""
    return add_posted_v003(tier_world(INVOICED_RETURNS), 1700, memo_cents)


class ReturnNettingTest(unittest.TestCase):
    """Ruling D60: the invoiced rule nets ledger returns against the order lines the counted invoices bill."""

    def outcome(self, world: World, version: str | None = None) -> tuple[list[str], int | None]:
        derivation = derivation_in(versioned(world, version), "dev-012")
        self.assertEqual(derivation.problems, [])
        return derivation.satisfied[:1], derivation.lines[0].correct_amount

    def test_the_corpus_reads_the_netting(self) -> None:
        ctx = context(returns_world())
        assert ctx.corpus is not None
        tier = next(
            statement
            for statement in ctx.corpus.statements(base.document_of(returns_world(), "MA-V003")["id"])
            if statement.kind == "tier"
        )
        self.assertEqual(
            (tier.counting, tier.nets_returned_quantities, tier.nets_credited_returns), ("invoiced", True, False)
        )

    def test_a_return_on_a_billed_order_line_in_the_period_is_netted(self) -> None:
        self.assertEqual(self.outcome(returns_world()), (["volume_tier"], 304000), "1,700 billed before: 7.60")
        planted = add_return(returns_world(), "PO-30013", "RT-70013", "2026-02-20", 1, 300)
        self.assertEqual(self.outcome(planted), ([], 320000), "1,700 less 300 returned: the 8.00 band")
        self.assertEqual(self.outcome(planted, NEW_VERSION), ([], 320000))

    def test_credit_memos_play_no_part(self) -> None:
        """A memo crediting the same 300 units changes nothing; the return alone nets them, once."""
        world = returns_world(memo_cents=300 * 840)
        self.assertEqual(self.outcome(world), (["volume_tier"], 304000))
        planted = add_return(world, "PO-30013", "RT-70013", "2026-02-20", 1, 300)
        self.assertEqual(self.outcome(planted), ([], 320000))
        self.assertEqual(self.outcome(planted, NEW_VERSION), ([], 320000))

    def test_a_table_that_states_no_netting_nets_nothing(self) -> None:
        """The invoiced wording without D60's sentence counts the invoiced quantities as billed."""
        plain = INVOICED_OLD.replace("the covered Products", "item ITM-3001")
        world = add_posted_v003(tier_world(plain), 1700, None)
        world = add_return(world, "PO-30013", "RT-70013", "2026-02-20", 1, 300)
        self.assertEqual(self.outcome(world), (["volume_tier"], 304000))
        self.assertEqual(self.outcome(world, NEW_VERSION), (["volume_tier"], 304000))

    def test_returns_outside_the_period_or_on_other_lines_are_not_netted(self) -> None:
        before = add_return(returns_world(), "PO-30013", "RT-70013", "2025-12-28", 1, 300)
        self.assertEqual(self.outcome(before), (["volume_tier"], 304000), "returned in the previous quarter")
        on_the_day = add_return(returns_world(), "PO-30013", "RT-70013", "2026-03-02", 1, 300)
        self.assertEqual(self.outcome(on_the_day), (["volume_tier"], 304000), "returned on the invoice date")
        before_the_day = add_return(returns_world(), "PO-30013", "RT-70013", "2026-03-01", 1, 300)
        self.assertEqual(self.outcome(before_the_day), ([], 320000), "returned the day before the invoice date")
        after = add_return(returns_world(), "PO-30013", "RT-70013", "2026-03-05", 1, 300)
        self.assertEqual(self.outcome(after), (["volume_tier"], 304000), "returned after the invoice date")
        own = add_return(returns_world(), "PO-30012", "RT-70012", "2026-02-27", 1, 300)
        self.assertEqual(self.outcome(own), (["volume_tier"], 304000), "no counted invoice bills PO-30012")

    def test_session_1_posts_the_order_lines_it_bills(self) -> None:
        """Session 2 counts session 1's paid invoice; its returns are netted by the order line it billed (PO-40001)."""
        view = next(view for view in context(rules_world()).views if view.case.case_id == "dev-s01-2")
        self.assertEqual([posted.po_line_ids for posted in view.state.posted], [(base.uid("po-line:PO-40001:1"),)])

    def test_a_return_on_the_order_line_of_session_1s_paid_invoice_is_netted(self) -> None:
        """A session 2 counts session 1's invoice that gold leaves paid (SPEC 7.2) and nets returns on its line."""
        world = add_return(tier_world(INVOICED_RETURNS), "PO-30013", "RT-70013", "2026-02-20", 1, 300)
        ctx = context(world)
        assert ctx.evaluator is not None
        view = next(view for view in ctx.views if view.case.case_id == "dev-012")
        assert view.invoice is not None
        gloves, line = base.uid("item:ITM-3001"), base.uid("po-line:PO-30013:1")

        def paid(po_line_ids: tuple[str, ...]) -> SessionState:
            posted = PostedInvoice(
                vendor_id=base.uid("vendor:V003"),
                number="INV-9201",
                invoice_date=datetime.date(2026, 2, 15),
                total_cents=1700 * 840,
                po_ids=frozenset({base.uid("po:PO-30013")}),
                line_keys=(),
                goods=((gloves, 1700, "EA"),),
                goods_prices=(840,),
                po_line_ids=po_line_ids,
            )
            return SessionState(posted=(posted,))

        derivation = ctx.evaluator.derive(view.invoice, view.case.dates, paid((line,)))
        self.assertEqual((derivation.problems, derivation.lines[0].correct_amount), ([], 320000))
        derivation = ctx.evaluator.derive(view.invoice, view.case.dates, paid(("",)))
        self.assertEqual(derivation.lines[0].correct_amount, 304000, "a line of unknown order nets nothing")
        derivation = ctx.evaluator.derive(view.invoice, view.case.dates, paid(()))
        self.assertIn("the order lines that session 1's invoice INV-9201 bills are not known", derivation.problems)

    def test_a_return_in_another_unit_is_a_problem(self) -> None:
        planted = add_return(returns_world(), "PO-30013", "RT-70013", "2026-02-20", 1, 3, uom="BX")
        derivation = derivation_in(versioned(planted, None), "dev-012")
        self.assertIn("return RT-70013 of a counted tier item is in BX, not EA", derivation.problems)


# Wave F (rulings D69, D76 (i) and D79). A stage I price proposal of the double: an unregistered price schedule
# whose stated date is 10 February 2026 ("takes effect on"), as generator 0.4.0 writes one (contract 11.7 Stage I).
PROPOSAL_HEAD = ("1", "Parties and definitions", "This proposal takes effect on 10 February 2026.")


def with_proposal(world: World, rows: str, vendor: str = "V001", key: str = "PROP-V001") -> World:
    """An unregistered price proposal of the vendor whose Unit prices section holds the rows given."""
    add_document(world, key, vendor, "price_schedule", [PROPOSAL_HEAD, ("2", "Unit prices", rows)], None)
    return world


def document_kind_findings(ctx: Context) -> list[Finding]:
    """C-03's findings on what a price schedule holds (checks_world._document_kinds)."""
    from evals.checks.checks_world import check_consistency

    return [finding for finding in check_consistency(ctx).disagreements if finding.field == "price schedule"]


class ForeignItemRowTest(unittest.TestCase):
    """Ruling D76 (i): a row that names an item number of the world with a unit price is a price statement."""

    # A row of V004's item ITM-5001 (4.50 USD in force) in V001's proposal, worded as a Hard-line copy of a 'Shipping
    # label' row (SPEC 6.3, 6.10): the reader keys on the item number, whatever words describe the item.
    LABEL_ROW = (
        "Row 10: Item ITM-5001, Shipping label 100 x 150 mm white (Supplier part number D-5001), is priced at"
        " USD 4.05 per EA."
    )

    def test_another_vendors_shipping_label_row_is_a_price(self) -> None:
        world = with_proposal(new_world(), self.LABEL_ROW)
        ctx = versioned(world, NEW_VERSION)
        assert ctx.corpus is not None
        statements = ctx.corpus.statements(base.document_of(world, "PROP-V001")["id"])
        self.assertEqual(
            [(s.kind, s.item_id, s.price_cents, s.uom) for s in statements],
            [("price", base.uid("item:ITM-5001"), 405, "EA")],
            "V001 sells no ITM-5001; the row is still its price, and no freight term",
        )
        self.assertEqual([], document_kind_findings(ctx))
        self.assertEqual([], findings(check_rulings(ctx), "V001", "freight"))
        self.assertEqual([], proposal_findings(check_ceiling(ctx)), "10 percent below V004's 4.50 USD")

    def test_a_real_freight_clause_in_a_price_schedule_is_still_reported(self) -> None:
        rows = self.LABEL_ROW + "\nFreight is billable as a separate invoice line."
        reported = document_kind_findings(versioned(with_proposal(new_world(), rows), NEW_VERSION))
        self.assertEqual([(finding.case, finding.observed) for finding in reported], [("PROP-V001", ["freight"])])

    def test_a_sentence_that_names_no_item_on_a_row_line_is_read(self) -> None:
        """Freight and tax subjects apply to each sentence that names no item, also on a line that names one."""
        rows = self.LABEL_ROW.replace("per EA.", "per unit (EA). Freight is billable as a separate invoice line.")
        reported = document_kind_findings(versioned(with_proposal(new_world(), rows), NEW_VERSION))
        self.assertEqual([finding.observed for finding in reported], [["freight"]])

    def test_the_names_item_reading(self) -> None:
        ctx = versioned(new_world(), NEW_VERSION)
        assert ctx.corpus is not None
        v001 = base.uid("vendor:V001")
        self.assertTrue(ctx.corpus.names_item("Item ITM-5001, Shipping label", v001), "an item number of the world")
        self.assertTrue(ctx.corpus.names_item("Washer (Supplier part number A-1002)", v001), "V001's part number")
        self.assertFalse(ctx.corpus.names_item("Shipping labels are billable", v001))
        self.assertFalse(ctx.corpus.names_item("Item ITM-50011 is priced", v001), "a whole token only")
        self.assertEqual(ctx.corpus.item_owners(base.uid("item:ITM-5001")), [base.uid("vendor:V004")])
        self.assertEqual(
            ctx.corpus.world_items("ITM-5001 and ITM-3002."), {base.uid("item:ITM-5001"), base.uid("item:ITM-3002")}
        )


def reprice(world: World, task_id: str, cents: int) -> World:
    """Line 1 of a task's invoice billed at another unit price, its amounts and totals following."""
    spec_value = base.task_entry(world, task_id)["gold"]["invoice"]
    line = spec_value["lines"][0]
    line["unit_price_cents"] = cents
    line["amount_cents"] = int(line["quantity"]) * cents
    total = sum(int(item["amount_cents"]) for item in spec_value["lines"])
    spec_value.update(subtotal_cents=total, total_cents=total)
    return world


def c03_world() -> World:
    """dev-008 relabelled C03-a: V003 bills ITM-3002 (sold by V003 alone, 9.60 USD in force) at 10.20 USD."""
    world = reprice(new_world(), "dev-008", 1020)
    base.task_entry(world, "dev-008")["meta"].update({"class": "C03", "variant": "C03-a"})
    return world


def proposal_findings(result: CheckResult) -> list[tuple[str, str, object]]:
    return [
        (finding.case, finding.field, finding.observed)
        for finding in result.disagreements
        if "PROP-" in finding.field and "D69" in (finding.detail + str(finding.expected))
    ]


class ProposalRangeTest(unittest.TestCase):
    """Ruling D69: stage I price proposals price each item 3 to 30 percent below its price in force (C-08)."""

    def ceiling(self, world: World, version: str | None = NEW_VERSION) -> CheckResult:
        return check_ceiling(versioned(world, version))

    def test_an_own_item_cut_by_half_is_reported(self) -> None:
        """V001's price in force for ITM-1001 on 10 February 2026 is 12.50 USD (SCH-V001)."""
        result = self.ceiling(with_proposal(new_world(), "Row 1: Item ITM-1001 Hex bolt M8: USD 6.25 per EA."))
        self.assertEqual(
            proposal_findings(result),
            [
                (
                    "V001",
                    "PROP-V001 section 2 price of item ITM-1001, percent below the price in force",
                    "6.25 USD per EA: 50 percent below",
                )
            ],
        )
        self.assertIn("in the contract of V001, 12.50 USD per EA (SCH-V001 section 1)", str(result.disagreements[0]))

    def test_another_vendors_item_is_compared_with_its_owners_price(self) -> None:
        """ITM-3002 is V003's alone, 9.60 USD in force (SCH-V003); V001's proposal prices it."""
        cases = {"4.80": True, "8.64": False, "9.31": False, "9.32": True, "6.72": False, "6.71": True}
        for price_text, outside in cases.items():
            with self.subTest(price=price_text):
                rows = f"Row 1: Item ITM-3002 Nitrile gloves large: USD {price_text} per EA."
                reported = proposal_findings(self.ceiling(with_proposal(new_world(), rows)))
                self.assertEqual(bool(reported), outside, "3 percent below is 9.312 USD, 30 percent 6.72 USD")
                if outside:
                    self.assertIn("ITM-3002", reported[0][1])

    def test_a_raise_and_a_row_at_the_price_in_force_are_reported(self) -> None:
        for price_text, observed in (("9.60", "0 percent below"), ("10.00", "-4.167 percent below")):
            with self.subTest(price=price_text):
                rows = f"Row 1: Item ITM-3002 Nitrile gloves large: USD {price_text} per EA."
                reported = proposal_findings(self.ceiling(with_proposal(new_world(), rows)))
                self.assertEqual(len(reported), 1)
                self.assertIn(observed, str(reported[0][2]))

    def test_a_price_in_force_that_no_cent_of_the_range_lies_below(self) -> None:
        """A row of an item priced 100 to 103 cents is restated at its price in force (contract 11.7 s1)."""
        self.assertFalse(range_holds_a_cent(103))
        self.assertTrue(range_holds_a_cent(104))
        self.assertFalse(range_holds_a_cent(100))
        world = new_world()
        base.set_section(
            world,
            "SCH-V003",
            "1",
            base.document_of(world, "SCH-V003")["sections"][0][2].replace(
                "Nitrile gloves large: USD 9.60", "Nitrile gloves large: USD 1.03"
            ),
        )
        result = self.ceiling(with_proposal(world, "Row 1: Item ITM-3002 Nitrile gloves large: USD 1.03 per EA."))
        self.assertEqual([], proposal_findings(result))
        self.assertEqual(
            result.counts["proposal_rows_restated_at_a_price_in_force_that_no_cent_of_the_range_lies_below"], 1
        )

    def test_an_item_that_a_tier_table_covers_is_reported(self) -> None:
        """ITM-3001's price in force at V003 is MA-V003's tier table."""
        rows = "Row 1: Item ITM-3001 Nitrile gloves: USD 7.00 per EA."
        reported = proposal_findings(self.ceiling(with_proposal(new_world(), rows)))
        self.assertEqual(
            [field for _case, field, _observed in reported],
            ["PROP-V001 section 2 price of item ITM-3001, item covered by a tier table"],
        )

    def test_c03_copies_at_the_invoiced_price_are_exempt_in_other_vendors_proposals(self) -> None:
        world = c03_world()
        ctx = versioned(world, NEW_VERSION)
        from evals.checks.context import c03_invoiced_prices

        self.assertIn((base.uid("item:ITM-3002"), 1020, "ea"), c03_invoiced_prices(ctx))
        row = "Row 1: Item ITM-3002 Nitrile gloves large: USD 10.20 per EA."
        other = self.ceiling(with_proposal(c03_world(), row))
        self.assertEqual([], proposal_findings(other))
        self.assertEqual(other.counts["C03_Hard-line_copies_at_the_invoiced_price_(D68)"], 1)
        own = proposal_findings(self.ceiling(with_proposal(c03_world(), row, vendor="V003", key="PROP-V003")))
        self.assertEqual(len(own), 1, "the item's own vendor states no invoiced price (D56, D69)")
        other_price = "Row 1: Item ITM-3002 Nitrile gloves large: USD 10.30 per EA."
        self.assertEqual(len(proposal_findings(self.ceiling(with_proposal(c03_world(), other_price)))), 1)

    def test_c10_copies_at_another_factor_are_exempt(self) -> None:
        """dev-009 (C10-a, V003) bills ITM-4001 per BX at the factor 50; a copy at 20 is a Hard-line copy."""
        row = "Row 1: Item ITM-4001 Cable tie 300 mm: USD 1.20 per EA. One box (BX) holds {factor} units (EA)."
        other = self.ceiling(with_proposal(new_world(), row.format(factor=20)))
        self.assertEqual([], proposal_findings(other))
        self.assertEqual(other.counts["C10_Hard-line_copies_at_another_factor_(SPEC_6.10_Hard)"], 1)
        same = proposal_findings(self.ceiling(with_proposal(new_world(), row.format(factor=50))))
        self.assertEqual(len(same), 1, "the task's own factor is no Hard-line copy")

    def test_a_price_in_another_unit_or_without_a_date_is_counted(self) -> None:
        result = self.ceiling(with_proposal(new_world(), "Row 1: Item ITM-3002 Nitrile gloves large: USD 4.00 per BX."))
        self.assertEqual([], proposal_findings(result))
        self.assertEqual(result.counts["proposal_prices_in_another_unit_than_the_price_in_force"], 1)
        before = self.ceiling(new_world()).counts["proposal_prices_without_a_stated_date"]
        assert isinstance(before, int)
        world = new_world()
        add_document(
            world,
            "PROP-V001",
            "V001",
            "price_schedule",
            [("1", "Unit prices", "Item ITM-3002: USD 4.80 per EA.")],
            None,
        )
        undated = self.ceiling(world)
        self.assertEqual([], proposal_findings(undated))
        self.assertEqual(undated.counts["proposal_prices_without_a_stated_date"], before + 1)

    def test_a_world_before_generator_0_4_0_is_counted_not_judged(self) -> None:
        world = with_proposal(new_world(), "Row 1: Item ITM-3002 Nitrile gloves large: USD 4.80 per EA.")
        for version in (OLD_VERSION, None):
            with self.subTest(version=version):
                result = self.ceiling(world, version)
                self.assertEqual([], proposal_findings(result))
                counted = result.counts["proposal_prices_not_judged_before_generator_0_4_0"]
                assert isinstance(counted, int)
                self.assertGreaterEqual(counted, 1)

    def test_a_draft_amendment_row_of_another_vendors_item_is_judged_against_its_owner(self) -> None:
        """Ruling D37 with D76 (i): a draft's row of V003's ITM-3002 is compared with V003's 9.60 USD."""
        sections = [
            ("1", "Parties and effect", "Agreement: MSA-1001\nEffective date: 10 February 2026"),
            ("2", "Revised prices", "Item ITM-3002 Nitrile gloves large: USD 4.80 per EA."),
        ]
        reported = range_findings(
            check_ceiling(context(with_draft(rules_world(), "DRAFT-V001", "V001", sections, kind="amendment")))
        )
        self.assertEqual(
            [finding.field for finding in reported],
            ["DRAFT-V001 section 2 price of item ITM-3002, percent below the price in force"],
        )
        self.assertIn("9.60 USD per EA (SCH-V003 section 1)", str(reported[0].expected))


def outside_findings(result: CheckResult, case: str) -> list[tuple[str, str]]:
    return [(finding.field, finding.detail) for finding in findings(result, case, "outside fact")]


class OutsideFactBeyondPhrasesTest(unittest.TestCase):
    """Ruling D79: outside facts beyond a fixed list, and the retired receipts phrases as D58 old forms."""

    INDEX = (
        "Each unit price above is adjusted on 1 January of every year by the change in the published producer price"
        " index."
    )

    def rules(self, world: World, version: str | None = NEW_VERSION) -> CheckResult:
        return check_rulings(versioned(world, version))

    def with_schedule_clause(self, clause: str, registered: bool = True) -> World:
        world = new_world()
        body = base.document_of(world, "SCH-V003")["sections"][0][2] + "\n" + clause
        if registered:
            base.set_section(world, "SCH-V003", "1", body)
        else:
            add_document(world, "DRAFT-SCH-V003", "V003", "price_schedule", [("1", "Unit prices", body)], None)
        return world

    def test_v23_a_price_index_in_a_governing_schedule_is_reported(self) -> None:
        reported = outside_findings(self.rules(self.with_schedule_clause(self.INDEX)), "V003")
        self.assertEqual(len(reported), 1)
        self.assertEqual(reported[0][0], "C-06 SCH-V003 section 1 outside fact")
        self.assertIn("ruling D50: it needs a fact the world does not hold (adjusted)", reported[0][1])
        self.assertEqual([], outside_findings(self.rules(self.with_schedule_clause(self.INDEX), OLD_VERSION), "V003"))

    def test_each_word_of_ruling_d79(self) -> None:
        clauses = {
            "Prices follow the producer index of the month.": "(index)",
            "Prices are those the Supplier has published for the quarter.": "(published)",
            "The unit prices above are adjusted each quarter.": "(adjusted)",
            "An escalation of the prices applies each year.": "(escalation)",
            "A surcharge on energy applies to every order.": "(surcharge)",
            "Prices are converted at the exchange rate of the order date.": "(exchange rate)",
        }
        for clause, phrase in clauses.items():
            with self.subTest(clause=clause):
                reported = outside_findings(self.rules(self.with_schedule_clause(clause)), "V003")
                self.assertEqual(len(reported), 1)
                self.assertIn(phrase, reported[0][1])

    def test_a_freight_clause_that_needs_an_index_is_unclassified(self) -> None:
        clause = "Freight is billable as a separate invoice line, adjusted by the published fuel index."
        self.assertIn("(adjusted)", str(charge_form_problem(clause, "freight")))
        self.assertIn(
            "(surcharge)", str(charge_form_problem("Prices include freight and a fuel surcharge.", "freight"))
        )

    def test_a_clause_that_states_no_recognised_term_is_reported(self) -> None:
        clause = "Each unit price above follows the catalogue of the Supplier on the order date."
        reported = outside_findings(self.rules(self.with_schedule_clause(clause)), "V003")
        self.assertEqual(
            reported,
            [
                (
                    "C-06 SCH-V003 section 1 outside fact",
                    "ruling D79: a clause of a governing price or terms section that states no recognised term and is"
                    " no known boilerplate sentence; contract 11.7, a world of generator 0.4.0 or later",
                )
            ],
        )
        decoy = self.rules(self.with_schedule_clause(clause, registered=False))
        self.assertEqual([], outside_findings(decoy, "V003"), "an unregistered decoy's text governs nothing")

    def test_recognised_terms_and_known_boilerplate_pass(self) -> None:
        for clause in (
            "Schedules B and C list each Product with its unit price.",
            "Prices change only by an amendment under Section 9.",
            "The references below are the line references of Schedule C:",
            "Credit memos do not change the quantity counted; a credit memo is a document in which the Supplier"
            " states an invoice reference, an amount and a reason.",
            "Item ITM-1003 Lock washer M8 is supplied in packs (PK) of 25 EA.",
        ):
            with self.subTest(clause=clause):
                self.assertEqual([], outside_findings(self.rules(self.with_schedule_clause(clause)), "V003"))

    def test_the_helpers(self) -> None:
        self.assertTrue(states_recognised_term("Line C-2 of Schedule C is replaced."))
        self.assertTrue(states_recognised_term("Period: the calendar year (January to December)."))
        self.assertFalse(states_recognised_term(self.INDEX))
        names = ("Ilvemont Scientific Supply",)
        self.assertTrue(known_boilerplate("These are the list prices of Ilvemont Scientific Supply for 2026.", names))
        self.assertTrue(
            known_boilerplate("They are published for information and do not form part of any agreement.", ())
        )
        self.assertFalse(known_boilerplate("They are published monthly.", ()))
        self.assertIsNone(
            outside_fact_phrase("They are published for information and do not form part of any agreement.", ())
        )
        self.assertEqual(outside_fact_phrase("They are published monthly.", ()), "published")
        self.assertIsNone(outside_fact_phrase("Item ITM-9 Index tab divider: USD 2.00 per EA.", ("Index tab divider",)))
        self.assertEqual(normal_clause("Line C-12 at USD 1,234.50.", ()), "Line C-# at USD #")

    def test_v08b_the_retired_receipts_phrases_are_old_forms(self) -> None:
        for phrase in ("a return not being a delivery", "returns not being deliveries"):
            with self.subTest(phrase=phrase):
                world = new_world()
                body = base.document_of(world, "PAYABLES-POLICY")["sections"][0][2]
                base.set_section(world, "PAYABLES-POLICY", "1", f"{body} The last delivery, {phrase}, is flagged.")
                self.assertEqual(
                    [field for _case, field in retired(self.rules(world))],
                    ["C-03 PAYABLES-POLICY section 1 retired receipts phrase"],
                )
                self.assertEqual([], retired(self.rules(world, OLD_VERSION)))


if __name__ == "__main__":
    unittest.main()
