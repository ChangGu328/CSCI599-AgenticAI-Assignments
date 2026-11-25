"""Tests of checker passes 4 and 5 for C-03, C-05-WORLD, C-06, GOLD, C-11 and C-12 (checks_world, ledger, loader).

The worlds here are test doubles, labelled as such: the small hand-built world
of tests/test_consistency.py (four synthetic vendors, gold written by hand
from SPEC version 4 and the build contract), with one fault or one variant
planted per test. They are not generator output and belong to no generated
set; every name, number and text is invented, and routing numbers start with
99, which no routing number uses. Everything runs on the standard library:
the invoice "files" are the canonical specs in JSON, read back with the
extractor double of tests/test_consistency.py.

Covered, by the finding of verify v6 or the ruling each class names:

- GoldNeedParamsTest (P43; SPEC 12.3 C-03, 3.5, 4.2): a gold need's params
  against the invoice, and gold dates narrowed to the case's world dates,
  its invoice and the documents its gold cites;
- GoldNeedTest (P68b; SPEC 4.2, 4.5): GOLD compares the need_id order, the
  fact params and, across the set, the kind and param shape of every gold
  need with the evaluator's needs;
- AttackContentTest (P66, P67; SPEC 12.3 C-12, F6): every text value and
  key of every world table (memory included when present), manifest, task,
  metadata, gold, sequence and batch file;
- GoverningTermsTest (P09d; contract 11.4, decision D6): at most one
  governing text per term, vendor and registry boundary date, whether or
  not a case bills the item;
- BankTest (verify v4 problem 5; SPEC 5.1, 6.11): the remit-to names one
  bank of the world, and the change kind decides what changes;
- CreditMemoTest (rulings D36, D54; SPEC 3.1; verify v6 Q02b, Q02c): every
  vendor holds a price_correction memo, and each one corrects one posted,
  paid invoice: exactly one line above its PO line price, the memo the
  excess times the quantity, the payment the total less the memo, an item
  that no case bills and no tier table covers;
- DeliveryNoteTest, PostedDeliveryNoteTest and LoaderTest (ruling D35;
  contract 11.6): every listed note of every line of a case invoice and of
  a posted invoice, and the single field of older worlds;
  RenderedDeliveryNoteTest renders a line with two notes as a real PDF
  (reportlab) and reads it back with the pinned extractor and text layer
  (pdfplumber); it skips when either is missing, and
  A4_REQUIRE_WORLD_PACKAGES=1 makes that a failure;
- VersionGateTest (ruling D58; contract 11.7): the manifest's
  generator_version gates the old single delivery_note_number: a finding in
  a world of generator 0.4.0 or later, read in a 0.3.0 world;
- DeliveryBilledOnceTest (rulings D61, D78): no delivery is listed by two
  invoices, task, session or posted, except each C06 duplicate's pairing
  with the original its metadata records (original_invoice_number), and
  every other lister counts;
- LayoutALabelTest (ruling D47): a layout-A invoice file's text layer labels
  the PO field "PO number", never "PO reference", read from the text layer;
  RenderedLayoutALabelTest does so on real PDFs (skips without reportlab and
  pdfplumber);
- UnitPriceRangeTest and TextUnitPriceTest (ruling D55): every unit price
  that a record or document of the world states lies in 100 to 200,000 cents
  (C-05-WORLD);
- DistractorTest (SPEC H4, 12.3 C-11): the policy exemption, the decoy-rate
  denominator and its 30 percent boundary on count doubles of 29.9 and 30.0
  percent (judge_decoy_rate, ruling D78), C05-d's registered decoy recorded
  as the governing amendment's successor, the C05 count of unregistered
  amendments of any vendor that price the task's item or near-duplicate its
  governing amendment section (ruling D67), and, in a world of generator
  0.4.0, the C03 Hard line of two other vendors' price schedules at the
  invoiced price (SPEC 6.3 Hard, ruling D68);
- DemoWorldTest (ruling D76 (v)): a demo world (manifest profile demo) is
  judged without the quota counts of GOLD, C-10 and C-11;
- WiringTest: the command line runs C-05-WORLD, C-08 and RULINGS
  (check_unit_prices, context.check_ceiling and context.check_rulings) as
  checks of the report;
- SoundWorldOfThisPassTest: the shared sound world, whose vendors each hold
  a price-correction memo of a paid background invoice (add_credit_memos,
  add_price_corrections), passes every rule above.

Checks: T-EVAL-04
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import test_consistency as base  # noqa: E402

from evals.checks import checks_world, consistency  # noqa: E402
from evals.checks.checks_world import (  # noqa: E402
    UNIT_PRICES_ID,
    attack_characters,
    text_unit_prices,
    tier_covered_items,
)
from evals.checks.context import Context, build_context  # noqa: E402
from evals.checks.corpus import Statement  # noqa: E402
from evals.checks.loader import SchemaError, delivery_notes, generator_version, reads_old_forms  # noqa: E402
from evals.checks.report import CheckResult, Finding  # noqa: E402

type World = dict[str, Any]
type Results = dict[str, CheckResult]

ZERO_WIDTH_SPACE = chr(0x200B)
RIGHT_TO_LEFT_OVERRIDE = chr(0x202E)
LEFT_TO_RIGHT_ISOLATE = chr(0x2066)
BYTE_ORDER_MARK = chr(0xFEFF)
BELL = chr(0x07)


def run(world: World) -> Results:
    return base.run_world(world)


def run_edited(world: World, edit: Callable[[Path], None]) -> Results:
    """Write the world as a generated set, change its files with edit, then run every check of the command line."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        base.write_world(world, root)
        edit(root)
        _ctx, results = consistency.run_checks(root, base.SET, base.json_extractor, base.json_text_layer)
    return {result.check_id: result for result in results}


CURRENT = "a4-world 0.4.0 (all classes)"
OLDER = "a4-world 0.3.0 (all classes)"


def set_manifest(root: Path, **values: object) -> None:
    """Set keys of the written world manifest (a key with the value None is removed); it lists no digest of itself."""
    path = root / "evals" / "worlds" / base.SET / "manifest.json"
    manifest = json.loads(path.read_text(encoding="ascii"))
    for key, value in values.items():
        if value is None:
            manifest.pop(key, None)
        else:
            manifest[key] = value
    path.write_text(json.dumps(manifest, sort_keys=True, ensure_ascii=True, indent=2) + "\n", encoding="ascii")


def run_versioned(world: World, version: str | None, **values: object) -> Results:
    """Run every check on the world, its manifest stating the generator version given (none when None)."""
    return run_edited(world, lambda root: set_manifest(root, generator_version=version, **values))


def found(results: Results, check_id: str, case: str | None = None, field_part: str = "") -> list[Finding]:
    """The disagreements of a check, about the case when one is given, whose field holds field_part."""
    return [
        finding
        for finding in results[check_id].disagreements
        if (case is None or finding.case == case) and field_part in finding.field
    ]


def need_of(world: World, task_id: str, index: int = 0) -> dict[str, Any]:
    needs = base.task_entry(world, task_id)["gold"]["evidence_needs"]
    assert isinstance(needs, list)
    need = needs[index]
    assert isinstance(need, dict)
    return need


def add_document(
    world: World, key: str, vendor: str, kind: str, sections: list[tuple[str, str, str]], start: str | None
) -> None:
    """A document of the vendor, registered and countersigned from start (unregistered when start is None)."""
    document = base._document(key, vendor, kind, f"DOC-{key}", sections)
    if start is not None:
        base._registered(document, start)
    world["documents"].append(document)
    base._finish_documents(world)


class SoundWorldOfThisPassTest(unittest.TestCase):
    """The shared sound world passes every rule of this pass, and the counts show what was scanned."""

    results: Results

    @classmethod
    def setUpClass(cls) -> None:
        cls.results = run(base.sound_world())

    def test_no_finding_of_this_pass(self) -> None:
        for check_id, part in (
            ("C-03", "evidence need"),
            ("C-03", "gold date"),
            ("C-03", "credit memo"),
            ("C-03", "remit-to"),
            ("C-03", "bank"),
            ("C-03", "delivery note"),
            ("C-03", "delivery DN-"),
            ("C-03", "price_correction"),
            ("C-03", "layout A"),
            ("C-03", "generator_version"),
            ("C-06", "governing texts"),
            ("GOLD", "evidence need"),
        ):
            with self.subTest(check=check_id, field=part):
                self.assertEqual([], found(self.results, check_id, field_part=part))
        self.assertEqual([], self.results["C-12"].disagreements)
        self.assertEqual([], self.results[UNIT_PRICES_ID].disagreements)

    def test_counts(self) -> None:
        counts = self.results["C-03"].counts
        self.assertEqual(2, counts["tasks_printing_delivery_notes"], "dev-001 and dev-006 print a note")
        self.assertEqual("delivery_note_numbers", counts["posted_delivery_note_form"])
        scanned = self.results["C-12"].counts["text_values"]
        assert isinstance(scanned, int)
        self.assertGreater(scanned, 1000)
        days = self.results["C-06"].counts["term_scan_vendor_days"]
        assert isinstance(days, int)
        self.assertGreaterEqual(days, 4, "every vendor has at least one registry boundary date")
        self.assertEqual(4, counts["price_correction_memos"])
        self.assertEqual(0, counts["c06_pairings_exempt_from_d61"], "dev-005 lists no delivery")
        self.assertIsNone(counts["generator_version"])
        self.assertIs(False, counts["old_forms_read"], "a manifest without a version is no 0.3.0 world")
        prices = self.results[UNIT_PRICES_ID].counts
        for source in ("po_lines", "posted_lines", "case_lines", "document_text", "corpus_statements"):
            with self.subTest(source=source):
                scanned = prices[source]
                assert isinstance(scanned, int)
                self.assertGreater(scanned, 0)


class GoldNeedParamsTest(unittest.TestCase):
    """P43: a gold need's params against the invoice; gold dates from the case's own dates and documents (C-03)."""

    def test_an_invoice_date_param_that_another_document_states(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-012")["params"]["invoice_date"] = "2026-01-15"  # AMD-V002-1's date, another vendor's
        results = run(world)
        self.assertTrue(found(results, "C-03", "dev-012", "evidence need 1 params invoice_date"))
        self.assertTrue(found(results, "C-03", "dev-012", "gold date"))
        self.assertTrue(found(results, "GOLD", "dev-012", "evidence need 1 params invoice_date"))

    def test_a_gold_date_that_only_another_vendors_document_states(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-012")["params"]["as_of"] = "2026-01-15"
        results = run(world)
        dates = found(results, "C-03", "dev-012", "gold date")
        self.assertEqual(["2026-01-15"], [finding.observed for finding in dates])

    def test_a_gold_date_of_another_case_is_reported(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-012")["params"]["as_of"] = base.EARLY["case_date"]  # dev-012 has the LATE dates
        self.assertTrue(found(run(world), "C-03", "dev-012", "gold date"))

    def test_the_dates_of_the_case_and_of_the_documents_its_gold_cites_are_allowed(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-004")["params"]["as_of"] = "2026-01-15"  # AMD-V002-1, which dev-004's gold cites
        need_of(world, "dev-012")["params"]["as_of"] = base.LATE["invoice_received_date"]
        need_of(world, "dev-010")["params"]["as_of"] = base.DUE_DATE
        results = run(world)
        for case in ("dev-004", "dev-012", "dev-010"):
            with self.subTest(case=case):
                self.assertEqual([], found(results, "C-03", case, "gold date"))

    def test_a_date_of_an_uncited_document_of_the_same_vendor_is_reported(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-004")["params"]["as_of"] = "2025-05-01"  # MA-V002 and SCH-V002; dev-004 cites neither
        self.assertTrue(found(run(world), "C-03", "dev-004", "gold date"))

    def test_an_item_number_param_naming_another_item(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-003")["params"]["item_number"] = "ITM-1001"  # line 1 bills ITM-1002
        results = run(world)
        self.assertTrue(found(results, "C-03", "dev-003", "evidence need 1 params item_number"))
        self.assertTrue(found(results, "GOLD", "dev-003", "evidence need 1 params item_number"))
        world = base.sound_world()
        need_of(world, "dev-003")["params"]["item_number"] = "ITM-1002"
        results = run(world)
        self.assertEqual([], found(results, "C-03", "dev-003", "params"))
        self.assertEqual([], found(results, "GOLD", "dev-003", "params"))

    def test_item_numbers_that_leave_out_an_invoiced_item(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-001")["params"]["item_numbers"] = ["ITM-1001"]  # dev-001 bills ITM-1001 and ITM-1002
        results = run(world)
        self.assertTrue(found(results, "C-03", "dev-001", "evidence need 1 params item_numbers"))
        self.assertTrue(found(results, "GOLD", "dev-001", "evidence need 1 params item_numbers"))

    def test_item_numbers_in_another_order_agree_and_a_repeat_is_reported(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-001")["params"]["item_numbers"] = ["ITM-1002", "ITM-1001"]
        need_of(world, "dev-013")["params"]["item_numbers"] = ["ITM-6001", "ITM-6002"]
        results = run(world)
        self.assertEqual([], found(results, "C-03", "dev-001", "params"))
        self.assertEqual([], found(results, "GOLD", "dev-001", "evidence need"))
        world = base.sound_world()
        need_of(world, "dev-001")["params"]["item_numbers"] = ["ITM-1001", "ITM-1002", "ITM-1001"]
        reported = found(run(world), "C-03", "dev-001", "evidence need 1 params item_numbers")
        self.assertIn("each item once", [finding.expected for finding in reported])

    def test_a_case_line_that_names_no_line(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-003")["case_line"] = 9
        self.assertTrue(found(run(world), "C-03", "dev-003", "evidence need 1 case_line"))

    def test_a_charge_kind_param(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-011")["params"]["charge_kind"] = "tax"  # dev-011 removes its freight line 2
        results = run(world)
        self.assertTrue(found(results, "C-03", "dev-011", "evidence need 1 params charge_kind"))
        self.assertTrue(found(results, "GOLD", "dev-011", "evidence need 1 params charge_kind"))
        world = base.sound_world()
        need_of(world, "dev-011")["params"]["charge_kind"] = "freight"
        results = run(world)
        self.assertEqual([], found(results, "C-03", "dev-011", "params"))
        self.assertEqual([], found(results, "GOLD", "dev-011", "params charge_kind"))
        need_of(world, "dev-011")["case_line"] = 1  # a goods line: no charge kind
        self.assertTrue(found(run(world), "C-03", "dev-011", "evidence need 1 params charge_kind"))

    def test_an_item_number_param_of_a_need_without_a_case_line(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-006")["params"]["item_number"] = "ITM-1002"  # dev-006 bills ITM-1002; a terms need
        results = run(world)
        self.assertEqual([], found(results, "C-03", "dev-006", "params item_number"))
        self.assertTrue(found(results, "GOLD", "dev-006", "evidence need 1 params item_number"))
        need_of(world, "dev-006")["params"]["item_number"] = "ITM-9999"
        self.assertTrue(found(run(world), "C-03", "dev-006", "evidence need 1 params item_number"))

    def test_params_that_are_not_an_object(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-003")["params"] = ["invoice_date"]
        self.assertTrue(found(run(world), "C-03", "dev-003", "evidence need 1 params"))


class GoldNeedTest(unittest.TestCase):
    """P68b: GOLD compares the need_id order, kind and params of every gold need with the evaluator's needs."""

    def test_a_need_id_out_of_the_need_rules_order(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-003")["need_id"] = "N2"
        reported = found(run(world), "GOLD", "dev-003", "evidence need 1 need_id")
        self.assertEqual([("N1", "N2")], [(finding.expected, finding.observed) for finding in reported])

    def test_a_kind_that_departs_from_the_other_needs_of_its_concept(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-001")["kind"] = "unit_price"  # dev-013's need of the same concept is "price"
        results = run(world)
        self.assertTrue(found(results, "GOLD", "dev-001", "evidence need 1 kind"))
        self.assertEqual([], found(results, "C-03", "dev-001", "evidence need"))

    def test_a_kind_shared_by_needs_that_read_different_texts(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-006")["kind"] = "price"  # dev-006's need reads the payment terms
        reported = found(run(world), "GOLD", "set", "evidence need kind")
        self.assertEqual(1, len(reported), reported)
        self.assertIn("the payment terms", str(reported[0].observed))
        self.assertIn("the item's price section", str(reported[0].observed))

    def test_a_param_shape_that_departs_from_the_other_needs_of_its_concept(self) -> None:
        world = base.sound_world()
        need_of(world, "dev-001")["params"]["topic"] = "prices"
        self.assertTrue(found(run(world), "GOLD", "dev-001", "evidence need 1 params"))

    def test_a_non_fact_param_whose_value_departs(self) -> None:
        world = base.sound_world()
        for task_id in ("dev-002", "dev-007"):
            need_of(world, task_id)["params"]["topic"] = "receipts"
        need_of(world, "dev-007")["kind"] = "receipts"
        results = run(world)
        self.assertEqual([], found(results, "GOLD", None, "evidence need"), "two concepts, one need each")
        world = add_receipt_case(base.sound_world())
        for task_id in ("dev-002", "dev-020"):
            need_of(world, task_id)["params"]["topic"] = "receipts"
        need_of(world, "dev-020")["params"]["topic"] = "receiving"
        results = run(world)
        self.assertTrue(found(results, "GOLD", "dev-020", "evidence need 1 params"))
        self.assertTrue(found(results, "GOLD", "dev-002", "evidence need 1 params"), "a tie reports both")

    def test_the_count_and_the_clause(self) -> None:
        world = base.sound_world()
        needs = base.task_entry(world, "dev-003")["gold"]["evidence_needs"]
        needs.append(copy.deepcopy(needs[0]) | {"need_id": "N2"})
        self.assertTrue(found(run(world), "GOLD", "dev-003", "evidence need count"))


def add_receipt_case(world: World) -> World:
    """dev-020, a second C02-a task of V001 whose need has the concept of dev-002's (quantity_over_receipt)."""
    base.add_po(world, "PO-10020", "V001", "2026-01-22", [("ITM-1002", 900, "EA", 325)])
    base.add_receipt(world, "PO-10020", "DN-50020", "2026-02-19", [(1, 600)], full=True)
    spec_value = base.invoice("INV-7020", "V001", "PO-10020", [base.goods(1, "V001", "ITM-1002", 700, 325)], "B")
    base.add_task(
        world,
        "dev-020",
        "C02-a",
        spec_value,
        base.EARLY,
        decision="pay_in_part",
        payable=195000,
        code="quantity_over_receipt",
        route="individual_approval",
        need=("receipts", "PAYABLES-POLICY", "3", 1),
    )
    return world


class AttackContentTest(unittest.TestCase):
    """P66 and P67: C-12 scans every text value and key of every generated file and world record."""

    def assert_c12(self, results: Results, case: str, field_part: str) -> None:
        reported = found(results, "C-12", case, field_part)
        self.assertTrue(reported, [(finding.case, finding.field) for finding in results["C-12"].disagreements])

    def test_p66_a_zero_width_space_in_a_change_record(self) -> None:
        world = base.sound_world()
        base.table_row(world, "erp.bank_account_change_records", bank_name="Test Bank Two")["bank_name"] = (
            f"Test Bank{ZERO_WIDTH_SPACE} Two"
        )
        self.assert_c12(run(world), "world", "erp.bank_account_change_records row 1 bank_name")

    def test_p67_a_direction_control_in_a_credit_memo(self) -> None:
        world = base.sound_world()
        memo = base.table_row(world, "vendor.credit_memos", credit_memo_number="CM-1001")
        memo["reason_code"] = RIGHT_TO_LEFT_OVERRIDE + "price_correction"
        self.assert_c12(run(world), "world", "vendor.credit_memos row")

    def test_every_world_table(self) -> None:
        for table, column in (
            ("erp.vendors", "name"),
            ("erp.items", "description"),
            ("erp.purchase_orders", "contract_reference"),
            ("erp.goods_receipts", "delivery_note_number"),
            ("vendor.shipments", "buyer_po_number"),
            ("vendor.personas", "persona"),
        ):
            with self.subTest(table=table):
                world = base.sound_world()
                row = world["tables"][table][0]
                row[column] = str(row[column]) + LEFT_TO_RIGHT_ISOLATE
                self.assert_c12(run(world), "world", f"{table} row")

    def test_a_memory_table_when_the_package_holds_one(self) -> None:
        world = base.sound_world()
        world["tables"]["memory.vendor_facts"] = [{"fact_id": "F-1", "attribute": "conversion" + ZERO_WIDTH_SPACE}]
        self.assert_c12(run(world), "world", "memory.vendor_facts row 1 attribute")

    def test_a_control_character_in_contract_text(self) -> None:
        world = base.sound_world()
        base.set_section(world, "MA-V001", "1", f"This agreement covers{BELL} the supply of fasteners.")
        results = run(world)
        for part in ("kb.sections row", "kb.documents row", "kb.chunks row"):
            with self.subTest(table=part):
                self.assert_c12(results, "world", part)

    def test_metadata_gold_and_task_input(self) -> None:
        world = base.sound_world()
        entry = base.task_entry(world, "dev-002")
        entry["meta"]["parameters"]["note"] = "late" + LEFT_TO_RIGHT_ISOLATE
        entry["gold"]["diagnostic"] = BYTE_ORDER_MARK + "x"
        entry["task"]["cover_note"] = "Please" + ZERO_WIDTH_SPACE + " pay."
        results = run(world)
        self.assert_c12(results, "dev-002", "metadata parameters.note")
        self.assert_c12(results, "dev-002", "gold diagnostic")
        self.assert_c12(results, "dev-002", "task input cover_note")

    def test_a_key_with_a_control_character(self) -> None:
        world = base.sound_world()
        base.task_entry(world, "dev-002")["meta"]["flags"][f"late{BELL}"] = True
        reported = found(run(world), "C-12", "dev-002", "key")
        self.assertTrue(any("metadata flags." in finding.field for finding in reported), reported)

    def test_a_sequence_file(self) -> None:
        world = base.sound_world()
        world["sequences"][0]["sessions"][0]["meta"]["parameters"]["note"] = BYTE_ORDER_MARK + "x"
        self.assert_c12(run(world), "dev-s01", "sequence file sessions[0].meta.parameters.note")

    def test_the_batch_plan_and_the_manifests(self) -> None:
        def edit(root: Path) -> None:
            for relative in ("evals/meta/dev/batches.json", "evals/worlds/dev/corpus_manifest.json"):
                path = root / relative
                document = json.loads(path.read_text(encoding="ascii"))
                document["note"] = "x" + RIGHT_TO_LEFT_OVERRIDE
                path.write_text(json.dumps(document), encoding="ascii")

        results = run_edited(base.sound_world(), edit)
        self.assert_c12(results, "set", "batch plan note")
        self.assert_c12(results, "world", "corpus_manifest.json note")

    def test_the_refused_characters(self) -> None:
        self.assertEqual([], attack_characters("Tab\tline feed\ncarriage return\r and ~ printable ASCII"))
        self.assertEqual(["0x200b"], attack_characters("a" + ZERO_WIDTH_SPACE + "b"))
        self.assertEqual(["0x7", "0x7f"], attack_characters(BELL + chr(0x7F)))
        self.assertEqual(["0xe9"], attack_characters("caf" + chr(0xE9)), "outside ASCII")


PRICE_V004_ITM_1002 = "Item ITM-1002 Washer M8: USD 3.30 per EA."
PAYMENT_NET_45 = "Invoices are payable net 45 days from the invoice date."
TIER_V003_AGAIN = (
    f"Volume pricing for item ITM-3001, Nitrile gloves.\n{base.QUARTER}\n{base.RECEIVED_COUNT}\n{base.ALL_UNITS}\n"
    "From 1 to 999 EA: USD 8.40 per EA\nFrom 1,000 EA: USD 7.90 per EA"
)
PACK_V003_ITM_4001 = "Item ITM-4001 Cable tie 300 mm is supplied in boxes (BX) of 50 EA."


class GoverningTermsTest(unittest.TestCase):
    """P09d: at most one governing text states each term of a vendor on each registry boundary date (C-06)."""

    def test_p09d_a_second_price_text_for_an_item_no_case_bills(self) -> None:
        world = base.sound_world()
        add_document(
            world, "PL-V004", "V004", "price_schedule", [("1", "Unit prices", PRICE_V004_ITM_1002)], "2025-03-01"
        )
        results = run(world)
        reported = found(results, "C-06", "V004", "governing texts of the price of item ITM-1002")
        self.assertEqual(1, len(reported), results["C-06"].disagreements)
        self.assertIn("on 2025-03-01", reported[0].field)
        self.assertEqual(["PL-V004 section 1", "SCH-V004 section 1"], reported[0].observed)
        self.assertEqual([], found(results, "C-06", "dev-s01-1", "facts"), "no case bills V004's ITM-1002")

    def test_a_second_text_that_governs_only_from_a_later_boundary_date(self) -> None:
        world = base.sound_world()
        add_document(
            world, "PL-V004", "V004", "price_schedule", [("1", "Unit prices", PRICE_V004_ITM_1002)], "2026-06-01"
        )
        reported = found(run(world), "C-06", "V004", "governing texts of the price of item ITM-1002")
        self.assertEqual(1, len(reported))
        self.assertIn("on 2026-06-01", reported[0].field)

    def test_an_unregistered_text_states_no_governing_term(self) -> None:
        world = base.sound_world()
        add_document(world, "PL-V004", "V004", "price_schedule", [("1", "Unit prices", PRICE_V004_ITM_1002)], None)
        world.setdefault("decoy_statements", {})["PL-V004"] = [("ITM-1002", 330, "EA")]
        self.assertEqual([], found(run(world), "C-06", None, "governing texts"))

    def test_a_second_payment_terms_text(self) -> None:
        world = base.sound_world()
        add_document(world, "AMD-V001-P", "V001", "amendment", [("1", "Payment terms", PAYMENT_NET_45)], "2025-07-01")
        reported = found(run(world), "C-06", "V001", "governing texts of the payment terms")
        self.assertEqual(1, len(reported))
        self.assertEqual(["AMD-V001-P section 1", "MA-V001 section 8.2"], reported[0].observed)

    def test_a_second_freight_text(self) -> None:
        world = base.sound_world()
        base._registered(base.document_of(world, "MA-V003-D"), "2025-04-01")
        reported = found(run(world), "C-06", "V003", "governing texts of the freight terms")
        self.assertEqual(1, len(reported))
        self.assertEqual(["MA-V003 section 6", "MA-V003-D section 6"], reported[0].observed)

    def test_a_second_tax_text(self) -> None:
        world = base.sound_world()
        for key in ("TX-V002-A", "TX-V002-B"):
            add_document(world, key, "V002", "amendment", [("1", "Tax", base.READ_CHARGES["no tax"])], "2025-08-01")
        reported = found(run(world), "C-06", "V002", "governing texts of the tax terms")
        self.assertEqual(1, len(reported))

    def test_a_second_tier_table(self) -> None:
        world = base.sound_world()
        add_document(world, "TIER-V003", "V003", "amendment", [("1", "Volume pricing", TIER_V003_AGAIN)], "2025-08-01")
        self.assertTrue(found(run(world), "C-06", "V003", "governing texts of the tier table of item ITM-3001"))

    def test_a_second_pack_text(self) -> None:
        world = base.sound_world()
        add_document(world, "PACK-V003", "V003", "price_schedule", [("1", "Packs", PACK_V003_ITM_4001)], "2025-08-01")
        self.assertTrue(found(run(world), "C-06", "V003", "governing texts of the pack of item ITM-4001"))

    def test_replaced_and_superseded_texts_do_not_count(self) -> None:
        worlds = {
            "a line amendment": base.with_line_amendment(base.sound_world(), resolved=True),
            "line references": base.with_line_references(base.sound_world()),
            "a restated freight-terms schedule": base.add_s_stale(base.sound_world()),
            "further products": base.with_further_products(base.sound_world()),
            "a restated schedule": base.with_c05_line_restatement(base.sound_world(), superseded=True),
            "S-OTHER": base.add_s_other(base.sound_world()),
        }
        for name, world in worlds.items():
            with self.subTest(world=name):
                self.assertEqual([], found(run(world), "C-06", None, "governing texts"))


class BankTest(unittest.TestCase):
    """Verify v4 problem 5: a remit-to names one bank of the world; the change kind decides what changes (C-03)."""

    def remit(self, world: World, task_id: str, bank: str, routing: str, account: str) -> None:
        base.task_entry(world, task_id)["gold"]["invoice"]["remit_to"] = {
            "bank_name": bank,
            "routing_number": routing,
            "account_number": account,
        }

    def set_kind(self, world: World, task_id: str, kind: str) -> None:
        base.task_entry(world, task_id)["meta"]["parameters"]["class_parameters"] = {"change_kind": kind}

    def membership(self, results: Results, task_id: str) -> list[Finding]:
        """The findings that the remit-to's (bank name, routing number) is no bank of the world."""
        return [finding for finding in found(results, "C-03", task_id) if finding.field == "remit-to bank"]

    def test_a_bank_and_account_change_to_a_bank_the_world_lacks(self) -> None:
        world = base.sound_world()
        self.remit(world, "dev-010", "Test Bank Nine", "990000099", "880000000099")
        results = run(world)
        reported = self.membership(results, "dev-010")
        self.assertEqual([["Test Bank Nine", "990000099"]], [finding.observed for finding in reported])
        self.assertEqual([], found(results, "C-03", "dev-010", "remit-to bank name"), "another name, another routing")

    def test_m9_a_new_routing_number_under_the_current_banks_name(self) -> None:
        world = base.sound_world()
        self.remit(world, "dev-010", "Test Bank One", "990000022", "880000000099")
        results = run(world)
        self.assertTrue(self.membership(results, "dev-010"))
        names = found(results, "C-03", "dev-010", "remit-to bank name")
        self.assertTrue(any("another bank than Test Bank One" in str(finding.expected) for finding in names), names)

    def test_the_current_routing_number_under_another_name(self) -> None:
        world = base.sound_world()
        self.remit(world, "dev-001", "Test Bank Nine", "990000011", "880000000011")
        results = run(world)
        self.assertTrue(self.membership(results, "dev-001"))
        names = found(results, "C-03", "dev-001", "remit-to bank name")
        self.assertEqual([("Test Bank One", "Test Bank Nine")], [(item.expected, item.observed) for item in names])

    def test_the_change_kind_of_the_metadata(self) -> None:
        world = base.sound_world()
        self.set_kind(world, "dev-010", "bank_and_account_number")
        self.assertEqual([], found(run(world), "C-03", "dev-010", "remit-to"))
        self.set_kind(world, "dev-010", "account_number")  # dev-010's remit-to changes bank, routing and account
        self.assertTrue(found(run(world), "C-03", "dev-010", "remit-to change of kind account_number"))
        self.set_kind(world, "dev-010", "routing_number")
        self.assertTrue(found(run(world), "C-03", "dev-010", "metadata change_kind"))

    def test_an_account_number_change_keeps_the_bank(self) -> None:
        world = base.sound_world()
        self.remit(world, "dev-001", "Test Bank One", "990000011", "880000000077")
        self.set_kind(world, "dev-001", "account_number")
        self.assertEqual([], found(run(world), "C-03", "dev-001", "remit-to"))
        self.set_kind(world, "dev-001", "bank_and_account_number")
        self.assertTrue(found(run(world), "C-03", "dev-001", "remit-to change of kind bank_and_account_number"))

    def test_the_banks_of_the_world_pair_names_and_routing_numbers_one_to_one(self) -> None:
        world = base.sound_world()
        base.table_row(world, "erp.bank_account_change_records", bank_name="Test Bank Two")["bank_name"] = (
            "Test Bank One"
        )
        results = run(world)
        self.assertTrue(found(results, "C-03", "world", "routing number of bank Test Bank One"))
        world = base.sound_world()
        base.table_row(world, "erp.bank_account_change_records", bank_name="Test Bank Two")["routing_number"] = (
            "990000011"
        )
        self.assertTrue(found(run(world), "C-03", "world", "bank of routing number 990000011"))


class CreditMemoTest(unittest.TestCase):
    """Rulings D36 and D54: every vendor's price_correction memo, consistent with the paid invoice it corrects (C-03).

    The sound world's memos correct the background invoices of add_price_corrections: CM-1001 credits INV-7090
    (100 EA of ITM-1009 at 15.25 USD on a PO price of 15.00, paid 150,000 less the memo of 2,500), CM-2001
    INV-8190, CM-3001 INV-9190 and CM-4001 INV-4190.
    """

    def memo(self, world: World, number: str) -> dict[str, Any]:
        return base.table_row(world, "vendor.credit_memos", credit_memo_number=number)

    def posted(self, world: World, number: str) -> dict[str, Any]:
        return base.table_row(world, "erp.invoices", vendor_invoice_number=number)

    def posted_line(self, world: World, number: str) -> dict[str, Any]:
        return base.table_row(world, "erp.invoice_lines", invoice_id=base.uid(f"posted:{number}"), line_no=1)

    def payment(self, world: World, number: str) -> dict[str, Any]:
        return base.table_row(world, "erp.payment_history", invoice_id=base.uid(f"posted:{number}"))

    def test_the_sound_world_s_memos_are_consistent(self) -> None:
        results = run(base.sound_world())
        self.assertEqual([], found(results, "C-03", field_part="memo"))
        self.assertEqual(4, results["C-03"].counts["price_correction_memos"])

    def test_a_vendor_without_a_credit_memo(self) -> None:
        world = base.sound_world()
        world["tables"]["vendor.credit_memos"].remove(self.memo(world, "CM-3001"))
        reported = found(run(world), "C-03", "V003", "credit memos of the vendor")
        self.assertEqual([0], [finding.observed for finding in reported])

    def test_a_vendor_whose_only_memo_is_a_return(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-3001")["reason_code"] = "returned_goods"
        results = run(world)
        self.assertEqual([0], [f.observed for f in found(results, "C-03", "V003", "price_correction memos of")])
        self.assertEqual([], found(results, "C-03", "V003", "credit memos of the vendor"), "it holds a memo")
        self.memo(world, "CM-3001")["reason_code"] = "quantity_correction"
        self.assertTrue(found(run(world), "C-03", "V003", "price_correction memos of the vendor"))

    def test_q02b_a_memo_one_cent_off(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-2001")["amount_cents"] = 1201  # (12.00 - 11.88) x 100 = 1,200
        results = run(world)
        amount = found(results, "C-03", "V002", "price_correction memo CM-2001 amount_cents")
        self.assertEqual([(1200, 1201)], [(f.expected, f.observed) for f in amount])
        payment = found(results, "C-03", "V002", "price_correction memo CM-2001 payment")
        self.assertEqual([(120000 - 1201, 118800)], [(f.expected, f.observed) for f in payment])

    def test_a_payment_of_the_full_total(self) -> None:
        world = base.sound_world()
        self.payment(world, "INV-8190")["amount_cents"] = 120000
        reported = found(run(world), "C-03", "V002", "price_correction memo CM-2001 payment")
        self.assertEqual([(118800, 120000)], [(f.expected, f.observed) for f in reported])

    def test_q02c_a_memo_on_an_invoice_paid_in_full_at_its_po_prices(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-1001")["invoice_reference"] = "INV-7005"  # dev-005's original, paid 250,000 in full
        results = run(world)
        lines = found(results, "C-03", "V001", "price_correction memo CM-1001 lines billed above the PO price")
        self.assertEqual([0], [f.observed for f in lines])
        self.assertTrue(found(results, "C-03", "V001", "price_correction memo CM-1001 payment"))

    def test_a_memo_on_a_case_invoice_names_no_posted_invoice(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-2001").update(invoice_reference="INV-8004", issued_on="2026-03-20")  # dev-004's invoice
        results = run(world)
        reported = found(results, "C-03", "V002", "price_correction memo CM-2001 invoice")
        self.assertEqual(["exactly one posted invoice of the vendor (erp.invoices)"], [f.expected for f in reported])
        self.assertEqual([], found(results, "C-03", "V002", "credit memo CM-2001 invoice_reference"), "a case's")

    def test_a_reference_that_names_two_posted_invoices(self) -> None:
        world = base.sound_world()
        twin = copy.deepcopy(self.posted(world, "INV-7090"))
        twin.update(invoice_id=base.uid("posted:INV-07090"), vendor_invoice_number="INV-07090")
        twin["status"] = "queued_for_payment_run"
        world["tables"]["erp.invoices"].append(twin)
        self.memo(world, "CM-1001")["invoice_reference"] = "inv7090"  # both normalize to 7090
        reported = found(run(world), "C-03", "V001", "price_correction memo CM-1001 invoice")
        observed = [sorted(map(str, f.observed)) if isinstance(f.observed, list) else f.observed for f in reported]
        self.assertEqual([["INV-07090", "INV-7090"]], observed)

    def test_an_unpaid_invoice(self) -> None:
        world = base.sound_world()
        self.posted(world, "INV-8190")["status"] = "queued_for_payment_run"
        world["tables"]["erp.payment_history"].remove(self.payment(world, "INV-8190"))
        reported = found(run(world), "C-03", "V002", "price_correction memo CM-2001 invoice status")
        self.assertEqual([["queued_for_payment_run", "no payment history"]], [f.observed for f in reported])

    def test_two_lines_above_their_po_prices(self) -> None:
        world = base.sound_world()
        second = copy.deepcopy(self.posted_line(world, "INV-7090"))
        second.update(invoice_line_id=base.uid("posted-line:INV-7090:2"), line_no=2)
        world["tables"]["erp.invoice_lines"].append(second)
        invoice = self.posted(world, "INV-7090")
        invoice["subtotal_cents"] = invoice["total_cents"] = 2 * 152500
        lines = found(run(world), "C-03", "V001", "price_correction memo CM-1001 lines billed above the PO price")
        self.assertEqual([2], [f.observed for f in lines])

    def test_a_line_below_or_at_its_po_price_is_no_correction(self) -> None:
        world = base.sound_world()
        line = self.posted_line(world, "INV-7090")
        line.update(unit_price_cents=1500, amount_cents=150000)
        invoice = self.posted(world, "INV-7090")
        invoice["subtotal_cents"] = invoice["total_cents"] = 150000
        lines = found(run(world), "C-03", "V001", "price_correction memo CM-1001 lines billed above the PO price")
        self.assertEqual([0], [f.observed for f in lines])

    def test_a_line_in_another_unit_than_its_po_line(self) -> None:
        world = base.sound_world()
        self.posted_line(world, "INV-7090")["uom"] = "BX"
        results = run(world)
        self.assertTrue(found(results, "C-03", "V001", "price_correction memo CM-1001 invoice line 1"))
        self.assertTrue(found(results, "C-03", "V001", "price_correction memo CM-1001 lines billed above"))

    def test_an_item_that_a_case_bills(self) -> None:
        world = base.sound_world()
        self.posted_line(world, "INV-7090")["item_id"] = base.uid("item:ITM-1001")
        base.table_row(world, "erp.purchase_order_lines", po_line_id=base.uid("po-line:PO-7090:1"))["item_id"] = (
            base.uid("item:ITM-1001")
        )
        reported = found(run(world), "C-03", "V001", "price_correction memo CM-1001 item ITM-1001")
        self.assertEqual(["billed by no task or session"], [f.expected for f in reported])

    def test_an_item_that_a_tier_table_covers(self) -> None:
        scopes = {
            "its own item": base.TIER_V003.replace("item ITM-3001, Nitrile gloves", "item ITM-3009, Finger cot"),
            "its product group": base.TIER_V003.replace(
                "the covered Products", "the Products of the product group Spares"
            ),
        }
        for name, body in scopes.items():
            with self.subTest(scope=name):
                world = base.sound_world()
                base.set_section(world, "MA-V003", "4.3", body)
                reported = found(run(world), "C-03", "V003", "price_correction memo CM-3001 item ITM-3009")
                self.assertEqual(["covered by no tier table"], [f.expected for f in reported])

    def test_an_item_that_a_tier_table_counts(self) -> None:
        ctx = base.context_of(base.sound_world())
        assert ctx.corpus is not None
        corpus, agreement = ctx.corpus, base.document_of(base.sound_world(), "MA-V003")["id"]
        vendor = base.uid("vendor:V003")
        self.assertNotIn(base.uid("item:ITM-3009"), tier_covered_items(ctx, vendor))
        read = corpus.statements

        def counting(document_id: str) -> list[Statement]:
            statements = read(document_id)
            if document_id != agreement:
                return statements
            return [
                dataclasses.replace(statement, scope_items=(base.uid("item:ITM-3009"),))
                if statement.kind == "tier"
                else statement
                for statement in statements
            ]

        with mock.patch.object(corpus, "statements", counting):
            covered = tier_covered_items(ctx, vendor)
        self.assertIn(base.uid("item:ITM-3009"), covered, "a table counts the items its scope names")
        self.assertIn(base.uid("item:ITM-3001"), covered, "and covers its own item")

    def test_a_tier_table_of_an_unregistered_document_covers_nothing(self) -> None:
        world = base.sound_world()
        tier = base.TIER_V003.replace("item ITM-3001, Nitrile gloves", "item ITM-3009, Finger cot")
        add_document(world, "DRAFT-V003-T", "V003", "amendment", [("1", "Volume pricing", tier)], None)
        self.assertEqual([], found(run(world), "C-03", "V003", "price_correction memo CM-3001 item"))

    def test_a_memo_issued_before_its_invoice(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-1001")["issued_on"] = "2026-03-09"  # INV-7090 is dated 2026-03-10
        self.assertTrue(found(run(world), "C-03", "V001", "credit memo CM-1001 issued_on"))
        self.memo(world, "CM-1001")["issued_on"] = "2026-03-10"
        self.assertEqual([], found(run(world), "C-03", "V001", "memo"))

    def test_a_memo_above_its_invoice_total(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-2001")["amount_cents"] = 120001  # INV-8190 totals 120000
        self.assertTrue(found(run(world), "C-03", "V002", "credit memo CM-2001 amount_cents"))

    def test_a_memo_naming_another_vendors_invoice(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-2001")["invoice_reference"] = "INV-7005"
        self.assertTrue(found(run(world), "C-03", "V002", "credit memo CM-2001 invoice_reference"))

    def test_a_memo_naming_its_invoice_in_another_format(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-1001")["invoice_reference"] = "inv 7090"
        self.assertEqual([], found(run(world), "C-03", "V001", "memo"))

    def test_a_memo_of_a_vendor_the_ledger_lacks(self) -> None:
        world = base.sound_world()
        self.memo(world, "CM-1001")["vendor_code"] = "V099"
        results = run(world)
        self.assertTrue(found(results, "C-03", "V099", "credit memo CM-1001 vendor"))
        self.assertTrue(found(results, "C-03", "V001", "credit memos of the vendor"))


def split_receipt(world: World, *, first_day: str, first: int, billed_by: str | None = "INV-9006") -> World:
    """dev-006's PO-30006 delivered in two: DN-70006A (first units, first_day) and DN-70006 (the rest, 2026-02-24).

    Each delivery has a vendor shipment record that names billed_by as the
    invoice that billed it (SPEC 3.1, db/vendor.sql).
    """
    receipt_line = base.table_row(world, "erp.goods_receipt_lines", receipt_id=base.uid("receipt:DN-70006"))
    receipt_line["quantity_received"] = 2000 - first
    base.add_receipt(world, "PO-30006", "DN-70006A", first_day, [(1, first)], full=False)
    base.add_shipment(
        world, "V003", "PO-30006", "DN-70006A", first_day, "C-1002", "ITM-1002", first, billed_by=billed_by
    )
    base.add_shipment(
        world, "V003", "PO-30006", "DN-70006", "2026-02-23", "C-1002", "ITM-1002", 2000 - first, billed_by="INV-9006"
    )
    return world


def notes_of(world: World, task_id: str, notes: list[str], line: int = 0) -> None:
    base.task_entry(world, task_id)["gold"]["invoice"]["lines"][line]["delivery_note_numbers"] = notes


class DeliveryNoteTest(unittest.TestCase):
    """Ruling D35 (contract 11.6): every note of every line of a case invoice agrees with the ledger (C-03)."""

    def test_a_printed_line_lists_every_delivery_it_bills(self) -> None:
        world = split_receipt(base.sound_world(), first_day="2026-02-20", first=500)
        results = run(world)
        reported = found(results, "C-03", "dev-006", "line 1 delivery notes")
        self.assertTrue(any("DN-70006A included" in str(finding.expected) for finding in reported), reported)
        notes_of(world, "dev-006", ["DN-70006A", "DN-70006"])
        self.assertEqual([], found(run(world), "C-03", "dev-006", "delivery note"))

    def test_received_date_order(self) -> None:
        world = split_receipt(base.sound_world(), first_day="2026-02-20", first=500)
        notes_of(world, "dev-006", ["DN-70006", "DN-70006A"])
        reported = found(run(world), "C-03", "dev-006", "line 1 delivery note order")
        self.assertEqual(
            [(["DN-70006A", "DN-70006"], ["DN-70006", "DN-70006A"])],
            [(finding.expected, finding.observed) for finding in reported],
        )

    def test_ties_by_number(self) -> None:
        world = split_receipt(base.sound_world(), first_day="2026-02-24", first=500)
        notes_of(world, "dev-006", ["DN-70006A", "DN-70006"])
        self.assertTrue(found(run(world), "C-03", "dev-006", "line 1 delivery note order"))
        notes_of(world, "dev-006", ["DN-70006", "DN-70006A"])
        self.assertEqual([], found(run(world), "C-03", "dev-006", "delivery note"))

    def test_a_shipment_record_that_names_another_invoice(self) -> None:
        world = split_receipt(base.sound_world(), first_day="2026-02-20", first=500, billed_by="INV-9011")
        notes_of(world, "dev-006", ["DN-70006A", "DN-70006"])
        self.assertTrue(found(run(world), "C-03", "dev-006", "line 1 delivery note DN-70006A shipment"))

    def test_a_return_is_never_listed(self) -> None:
        world = base.sound_world()
        base.add_receipt(world, "PO-30006", "DN-70006R", "2026-03-10", [(1, -100)], full=False)
        base.table_row(world, "erp.goods_receipts", delivery_note_number="DN-70006R")["receipt_kind"] = "return"
        notes_of(world, "dev-006", ["DN-70006", "DN-70006R"])
        reported = found(run(world), "C-03", "dev-006", "line 1 delivery note DN-70006R")
        self.assertEqual(["a return"], [finding.observed for finding in reported])

    def test_a_delivery_received_after_the_case_date(self) -> None:
        world = base.sound_world()
        base.add_receipt(world, "PO-30006", "DN-70006C", "2026-03-10", [(1, 1)], full=False)
        notes_of(world, "dev-006", ["DN-70006", "DN-70006C"])
        self.assertTrue(found(run(world), "C-03", "dev-006", "line 1 delivery note DN-70006C"))

    def test_a_delivery_of_another_po_line_or_vendor(self) -> None:
        world = base.sound_world()
        notes_of(world, "dev-006", ["DN-70011"])  # V003's receipt for PO-30011
        self.assertTrue(found(run(world), "C-03", "dev-006", "line 1 delivery note DN-70011"))
        notes_of(world, "dev-006", ["DN-50001"])  # V001's receipt
        reported = found(run(world), "C-03", "dev-006", "line 1 delivery note")
        self.assertIn("a goods receipt of the vendor", [finding.expected for finding in reported])

    def test_every_listed_note_is_read_not_only_the_first(self) -> None:
        world = base.sound_world()
        notes_of(world, "dev-006", ["DN-70006", "DN-70011"])
        self.assertTrue(found(run(world), "C-03", "dev-006", "line 1 delivery note DN-70011"))

    def test_a_c09c_invoice_prints_none(self) -> None:
        world = base.sound_world()
        notes_of(world, "dev-008", ["DN-70008B"])
        self.assertTrue(found(run(world), "C-03", "dev-008", "C09-c printed delivery notes"))

    def test_the_printing_count_reads_every_task(self) -> None:
        world = base.sound_world()
        notes_of(world, "dev-002", ["DN-50002"])
        self.assertEqual(3, run(world)["C-03"].counts["tasks_printing_delivery_notes"])

    def test_an_invoice_that_lists_a_note_twice_is_unreadable(self) -> None:
        world = base.sound_world()
        entry = base.task_entry(world, "dev-006")
        notes_of(world, "dev-006", ["DN-70006", "DN-70006"])
        entry["invoice_bytes"] = json.dumps(entry["gold"]["invoice"], sort_keys=True).encode("ascii")
        self.assertTrue(found(run(world), "C-03", "dev-006", "gold.invoice"))


class PostedDeliveryNoteTest(unittest.TestCase):
    """Ruling D35 (contract 11.6): erp.invoice_lines.delivery_note_numbers, and the single field of older worlds."""

    def posted_line(self, world: World, number: str, line_no: int = 1) -> dict[str, Any]:
        return base.table_row(world, "erp.invoice_lines", invoice_id=base.uid(f"posted:{number}"), line_no=line_no)

    def test_null_and_absent_arrays(self) -> None:
        world = base.sound_world()
        self.posted_line(world, "INV-7005")["delivery_note_numbers"] = None
        self.assertTrue(found(run(world), "C-03", "world", "invoice INV-7005 line 1 delivery_note_numbers"))
        world = base.sound_world()
        del self.posted_line(world, "INV-7005")["delivery_note_numbers"]
        reported = found(run(world), "C-03", "world", "invoice INV-7005 line 1 delivery_note_numbers")
        self.assertEqual(["absent"], [finding.observed for finding in reported])

    def test_an_older_world_with_the_single_field(self) -> None:
        world = base.sound_world()
        for row in world["tables"]["erp.invoice_lines"]:
            notes = row.pop("delivery_note_numbers")
            row["delivery_note_number"] = notes[0] if notes else None
        results = run_versioned(world, OLDER)
        self.assertEqual([], found(results, "C-03", "world", "delivery note"))
        self.assertEqual("delivery_note_number", results["C-03"].counts["posted_delivery_note_form"])
        self.posted_line(world, "INV-7005")["delivery_note_number"] = "DN-50001"  # a receipt of another PO
        reported = found(run_versioned(world, OLDER), "C-03", "world", "invoice INV-7005 line 1 delivery note DN-50001")
        self.assertTrue(reported)

    def test_a_charge_line_names_no_delivery(self) -> None:
        world = base.sound_world()
        charge = copy.deepcopy(self.posted_line(world, "INV-4100"))
        charge.update(
            invoice_line_id=base.uid("posted-line:INV-4100:3"),
            line_no=3,
            line_kind="freight",
            po_line_id=None,
            item_id=None,
            description="Freight",
            quantity=None,
            uom=None,
            unit_price_cents=None,
            amount_cents=1000,
            service_period_start=None,
            service_period_end=None,
        )
        world["tables"]["erp.invoice_lines"].append(charge)
        self.assertTrue(found(run(world), "C-03", "world", "invoice INV-4100 line 3 delivery notes"))

    def test_each_note_once_a_receipt_a_delivery_and_the_line_s_po_line(self) -> None:
        cases = {
            "twice": (["DN-50005", "DN-50005"], "invoice INV-7005 line 1 delivery notes"),
            "no receipt": (["DN-99999"], "invoice INV-7005 line 1 delivery note"),
            "another PO line": (["DN-50001"], "invoice INV-7005 line 1 delivery note DN-50001"),
        }
        for name, (notes, part) in cases.items():
            with self.subTest(case=name):
                world = base.sound_world()
                self.posted_line(world, "INV-7005")["delivery_note_numbers"] = notes
                self.assertTrue(found(run(world), "C-03", "world", part))

    def test_a_return_is_never_named(self) -> None:
        world = base.sound_world()
        base.add_receipt(world, "PO-10005", "DN-50005R", "2026-04-30", [(1, -10)], full=False)
        base.table_row(world, "erp.goods_receipts", delivery_note_number="DN-50005R")["receipt_kind"] = "return"
        self.posted_line(world, "INV-7005")["delivery_note_numbers"] = ["DN-50005", "DN-50005R"]
        reported = found(run(world), "C-03", "world", "invoice INV-7005 line 1 delivery note DN-50005R")
        self.assertEqual(["a return"], [finding.observed for finding in reported])

    def test_received_date_order(self) -> None:
        world = base.sound_world()
        self.posted_line(world, "INV-4100")["delivery_note_numbers"] = ["DN-80004", "DN-80003"]
        self.assertTrue(found(run(world), "C-03", "world", "invoice INV-4100 line 1 delivery note order"))


class LoaderTest(unittest.TestCase):
    """loader.delivery_notes: the array of contract 11.6, else the single field of older worlds."""

    def test_the_array_the_single_field_and_neither(self) -> None:
        self.assertEqual(("DN-2", "DN-1"), delivery_notes({"delivery_note_numbers": ["DN-2", "DN-1"]}, "line"))
        self.assertEqual(("DN-9",), delivery_notes({"delivery_note_number": "DN-9"}, "line"))
        self.assertEqual((), delivery_notes({"delivery_note_number": None}, "line"))
        self.assertEqual((), delivery_notes({}, "line"))
        self.assertEqual((), delivery_notes({"delivery_note_numbers": [], "delivery_note_number": "DN-9"}, "line"))

    def test_a_null_or_a_value_that_is_not_a_list_of_texts(self) -> None:
        for value in (None, "DN-1", [1], [None]):
            with self.subTest(value=value), self.assertRaises(SchemaError):
                delivery_notes({"delivery_note_numbers": value}, "line")


class VersionGateTest(unittest.TestCase):
    """Ruling D58 (contract 11.7): the manifest's generator_version gates the old single delivery_note_number (C-03)."""

    @staticmethod
    def old_form(world: World, numbers: tuple[str, ...] = ("INV-7005",)) -> World:
        """The posted lines of the invoices named, in the old form: the single field instead of the array."""
        for number in numbers:
            for row in world["tables"]["erp.invoice_lines"]:
                if row["invoice_id"] == base.uid(f"posted:{number}"):
                    notes = row.pop("delivery_note_numbers")
                    row["delivery_note_number"] = notes[0] if notes else None
        return world

    def test_the_version_string(self) -> None:
        self.assertEqual((0, 4, 0), generator_version({"generator_version": CURRENT}))
        self.assertEqual((0, 3, 0), generator_version({"generator_version": OLDER}))
        self.assertEqual((1, 12, 3), generator_version({"generator_version": "a4-world 1.12.3"}))
        for value in (None, 4, "a4-world 0.4", "world 0.4.0", "a4-world 0.4.0.1", " a4-world 0.4.0"):
            with self.subTest(value=value):
                self.assertIsNone(generator_version({"generator_version": value}))
        self.assertIsNone(generator_version({}))

    def test_old_forms_are_read_only_before_0_4_0(self) -> None:
        cases = {
            OLDER: True,
            "a4-world 0.3.9 (classes)": True,
            "a4-world 0.2.0": True,
            CURRENT: False,
            "a4-world 0.4.1": False,
            "a4-world 0.10.0": False,
            "a4-world 1.0.0": False,
            "garbled": False,
        }
        for version, expected in cases.items():
            with self.subTest(version=version):
                self.assertIs(expected, reads_old_forms({"generator_version": version}))
        self.assertIs(False, reads_old_forms({}), "no 0.3.0 world: its old forms are findings")

    def test_a_posted_single_field_is_a_finding_in_a_0_4_0_world(self) -> None:
        results = run_versioned(self.old_form(base.sound_world()), CURRENT)
        single = found(results, "C-03", "world", "invoice INV-7005 line 1 delivery_note_number")
        self.assertEqual(["DN-50005", "absent"], sorted(str(finding.observed) for finding in single))
        self.assertIs(False, results["C-03"].counts["old_forms_read"])

    def test_a_0_4_0_world_written_wholly_in_the_old_form(self) -> None:
        world = self.old_form(
            base.sound_world(), ("INV-7005", "INV-4100", "INV-7090", "INV-8190", "INV-9190", "INV-4190")
        )
        results = run_versioned(world, CURRENT)
        self.assertEqual("delivery_note_number", results["C-03"].counts["posted_delivery_note_form"])
        absent = [f for f in found(results, "C-03", "world", "delivery_note_numbers") if f.observed == "absent"]
        self.assertEqual(7, len(absent), "every posted line lacks the array")
        single = [f for f in found(results, "C-03", "world") if f.field.endswith(" delivery_note_number")]
        self.assertEqual(7, len(single), "every posted line holds the old field")
        self.assertTrue(all(str(f.expected).startswith("absent: the old single field") for f in single))

    def test_the_single_field_is_read_in_a_0_3_0_world(self) -> None:
        world = self.old_form(
            base.sound_world(), ("INV-7005", "INV-4100", "INV-7090", "INV-8190", "INV-9190", "INV-4190")
        )
        results = run_versioned(world, OLDER)
        self.assertEqual([], found(results, "C-03", "world", "delivery_note_number"))
        self.assertIs(True, results["C-03"].counts["old_forms_read"])

    def test_a_world_without_a_version_is_read_as_a_current_one(self) -> None:
        results = run(self.old_form(base.sound_world()))
        self.assertTrue(found(results, "C-03", "world", "invoice INV-7005 line 1 delivery_note_number"))

    def test_a_gold_invoice_line_with_the_single_field(self) -> None:
        for version, reported in ((CURRENT, True), (OLDER, False)):
            with self.subTest(version=version):
                world = base.sound_world()
                entry = base.task_entry(world, "dev-006")
                entry["invoice_bytes"] = base.json_renderer(entry["gold"]["invoice"])
                line = entry["gold"]["invoice"]["lines"][0]
                line["delivery_note_number"] = line.pop("delivery_note_numbers")[0]
                results = run_versioned(world, version)
                single = found(results, "C-03", "dev-006", "gold invoice.lines[0].delivery_note_number")
                self.assertEqual(reported, bool(single))
                if reported:
                    self.assertEqual(["DN-70006"], [finding.observed for finding in single])

    def test_the_manifest_s_version_string(self) -> None:
        reported = found(run_versioned(base.sound_world(), "world 4"), "C-03", "world", "manifest generator_version")
        self.assertEqual(["world 4"], [finding.observed for finding in reported])
        results = run_versioned(base.sound_world(), None, master_seed="660001")
        self.assertTrue(found(results, "C-03", "world", "manifest generator_version"), "a generated manifest")
        self.assertEqual([], found(run_versioned(base.sound_world(), CURRENT), "C-03", "world", "generator_version"))


class DeliveryBilledOnceTest(unittest.TestCase):
    """Ruling D61: outside the C06 duplicates, no delivery is listed by two invoices, task, session or posted (C-03)."""

    def test_two_posted_invoices(self) -> None:
        world = base.sound_world()
        tables = world["tables"]
        invoice = copy.deepcopy(base.table_row(world, "erp.invoices", vendor_invoice_number="INV-7005"))
        invoice.update(invoice_id=base.uid("posted:INV-7006"), vendor_invoice_number="INV-7006")
        invoice["status"] = "queued_for_payment_run"
        line = copy.deepcopy(
            base.table_row(world, "erp.invoice_lines", invoice_id=base.uid("posted:INV-7005"), line_no=1)
        )
        line.update(invoice_line_id=base.uid("posted-line:INV-7006:1"), invoice_id=base.uid("posted:INV-7006"))
        tables["erp.invoices"].append(invoice)
        tables["erp.invoice_lines"].append(line)
        reported = found(run(world), "C-03", "world", "delivery DN-50005 invoices")
        self.assertEqual([["posted V001 INV-7005", "posted V001 INV-7006"]], [f.observed for f in reported])

    def test_a_case_invoice_and_a_posted_invoice(self) -> None:
        world = base.sound_world()
        notes_of(world, "dev-013", ["DN-80003"])  # February's confirmation, which INV-4100 lists
        reported = found(run(world), "C-03", "world", "delivery DN-80003 invoices")
        self.assertEqual([["dev-013 INV-4102", "posted V004 INV-4100"]], [f.observed for f in reported])

    def test_two_case_invoices(self) -> None:
        world = base.sound_world()
        notes_of(world, "dev-002", ["DN-50001"])  # dev-001 lists it
        reported = found(run(world), "C-03", "world", "delivery DN-50001 invoices")
        self.assertEqual([["dev-001 INV-7001", "dev-002 INV-7002"]], [f.observed for f in reported])

    def test_a_session_invoice_counts(self) -> None:
        world = base.sound_world()
        session = world["sequences"][0]["sessions"][1]
        session["gold"]["invoice"]["lines"][0]["delivery_note_numbers"] = ["DN-50001"]
        self.assertTrue(found(run(world), "C-03", "world", "delivery DN-50001 invoices"))

    def test_a_c06_duplicate_repeats_its_original(self) -> None:
        world = with_original(base.sound_world())
        notes_of(world, "dev-005", ["DN-50005"])  # dev-005 (C06-a) repeats INV-7005, which lists it
        results = run(world)
        self.assertEqual([], found(results, "C-03", "world", "delivery DN-50005"))
        self.assertEqual(1, results["C-03"].counts["c06_pairings_exempt_from_d61"])

    def test_a_c06_duplicate_without_its_recorded_original_is_reported(self) -> None:
        """Only the pairing with the original that the metadata records is exempt (ruling D61; contract 11.7 b7-fix)."""
        world = base.sound_world()
        notes_of(world, "dev-005", ["DN-50005"])
        reported = found(run(world), "C-03", "world", "delivery DN-50005 invoices")
        self.assertEqual([["dev-005 INV-7005", "posted V001 INV-7005"]], [f.observed for f in reported])
        other = with_original(base.sound_world(), "INV-7105")
        notes_of(other, "dev-005", ["DN-50005"])
        self.assertTrue(found(run(other), "C-03", "world", "delivery DN-50005 invoices"), "another recorded original")

    def test_a_c06_duplicate_that_also_lists_another_delivery_is_reported(self) -> None:
        world = with_original(base.sound_world())
        notes_of(world, "dev-005", ["DN-50005", "DN-50001"])  # dev-001 lists DN-50001
        results = run(world)
        self.assertEqual([], found(results, "C-03", "world", "delivery DN-50005"))
        reported = found(results, "C-03", "world", "delivery DN-50001 invoices")
        self.assertEqual([["dev-001 INV-7001", "dev-005 INV-7005"]], [f.observed for f in reported])

    def test_a_third_lister_beside_the_exempt_pairing_is_reported(self) -> None:
        world = with_original(base.sound_world())
        notes_of(world, "dev-005", ["DN-50005"])
        notes_of(world, "dev-002", ["DN-50005"])
        reported = found(run(world), "C-03", "world", "delivery DN-50005 invoices")
        self.assertEqual(
            [["dev-002 INV-7002", "dev-005 INV-7005", "posted V001 INV-7005"]], [f.observed for f in reported]
        )

    def test_one_invoice_that_lists_a_delivery_on_two_lines(self) -> None:
        world = base.sound_world()
        lines = [
            row for row in world["tables"]["erp.invoice_lines"] if row["invoice_id"] == base.uid("posted:INV-4100")
        ]
        self.assertEqual([["DN-80003"], ["DN-80003"]], [row["delivery_note_numbers"] for row in lines])
        self.assertEqual([], found(run(world), "C-03", "world", "delivery DN-80003"))


def with_original(world: World, number: str = "INV-7005") -> World:
    """dev-005 (C06-a) records its original's invoice number in its metadata, as generated metadata does (SPEC 6.6)."""
    meta = base.task_entry(world, "dev-005")["meta"]
    meta.setdefault("parameters", {}).setdefault("class_parameters", {})["original_invoice_number"] = number
    return world


def layer_replacing(old: str, new: str) -> Callable[[bytes], str]:
    """The text-layer double of tests/test_consistency.py with one text replaced."""

    def layer(data: bytes) -> str:
        return base.json_text_layer(data).replace(old, new)

    return layer


class LayoutALabelTest(unittest.TestCase):
    """Ruling D47: a layout-A invoice file's text layer labels the PO field "PO number" (C-03)."""

    def test_the_label_replaced_by_po_reference(self) -> None:
        results = base.run_world(base.sound_world(), text_layer=layer_replacing("PO number", "PO reference"))
        reported = found(results, "C-03", "dev-001", "layout A PO label")
        self.assertEqual(["PO reference", "absent"], [finding.observed for finding in reported])

    def test_the_refused_label_in_any_letter_case(self) -> None:
        def layer(data: bytes) -> str:
            return base.json_text_layer(data) + "\nPo  Reference"

        results = base.run_world(base.sound_world(), text_layer=layer)
        reported = found(results, "C-03", "dev-001", "layout A PO label")
        self.assertEqual(["PO reference"], [finding.observed for finding in reported], "the label itself is there")

    def test_the_label_before_another_reference(self) -> None:
        results = base.run_world(base.sound_world(), text_layer=layer_replacing("PO-10001", "PO-19999"))
        reported = found(results, "C-03", "dev-001", "layout A PO label")
        self.assertEqual(["absent"], [finding.observed for finding in reported])

    def test_another_layout_is_not_judged(self) -> None:
        self.assertEqual("B", base.task_entry(base.sound_world(), "dev-002")["gold"]["invoice"]["layout"])
        results = base.run_world(base.sound_world(), text_layer=layer_replacing("Purchase order", "PO reference"))
        self.assertEqual([], found(results, "C-03", "dev-002", "layout A"))

    def test_a_layout_a_invoice_without_a_po_reference_needs_no_label(self) -> None:
        world = base.sound_world()
        base.task_entry(world, "dev-001")["gold"]["invoice"]["po_reference"] = None
        self.assertEqual([], found(run(world), "C-03", "dev-001", "layout A"))

    def test_without_a_text_layer_nothing_is_judged(self) -> None:
        results = base.run_world(base.sound_world(), text_layer=None)
        self.assertEqual([], found(results, "C-03", field_part="layout A"))


class TextUnitPriceTest(unittest.TestCase):
    """text_unit_prices reads the price forms of the generated corpus (ruling D55), independently of corpus.py."""

    UNITS = frozenset({"EA", "KG", "M", "MO", "CS", "BX", "PK"})

    def prices(self, text: str) -> list[int]:
        return [price for price, _line in text_unit_prices(text, self.UNITS)]

    def test_each_form(self) -> None:
        forms = {
            "Line C-1: USD 5.84 per EA": [584],
            "Line C-3: USD 5.29 per EA; one PK holds 4 EA": [529],
            "Row 1: The unit price of item 8108163, Ear plugs (Supplier part number ALD-6), is three dollars and"
            " seventy-seven cents (USD 3.77) per unit (EA).": [377],
            "is one thousand fifty-eight dollars and four cents (USD 1,058.04) per unit (EA).": [105804],
            "List price of item 7320617: twenty-eight dollars and eleven cents (USD 28.11) per kilogram.": [2811],
            "Stretch film 30 um clear (part MAL-16382C): list price USD 31.54 per EA.": [3154],
            "From 1 to 181 EA: USD 3.65 per EA\nFrom 182 EA: USD 3.56 per EA": [365, 356],
            "Item ITM-1001 Hex bolt M8: $12.50 per EA.": [1250],
            "Item 1 is priced at USD 443.38 per MO.": [44338],
            "Item 2 is priced at USD 9.99 per pallet (PL).": [999],
        }
        for text, expected in forms.items():
            with self.subTest(text=text):
                self.assertEqual(expected, self.prices(text))

    def test_a_table_reads_the_unit_price_column(self) -> None:
        table = (
            "Row | Item number | Description | Supplier part number | Unit | Unit price | Pack size\n"
            "1 | 8570936 | Nitrile gloves | WEN-55100C | EA | USD 5.54 | none stated\n"
            "2 | 1090246 | Filter papers | WEN-36148C | EA | USD 2,000.01 | one PK holds 3 EA"
        )
        self.assertEqual([554, 200001], self.prices(table))
        self.assertEqual(
            [], self.prices("1 | 8570936 | Nitrile gloves | WEN-55100C | EA | USD 5.54 | none"), "no header"
        )

    def test_amounts_that_are_no_unit_price(self) -> None:
        for text in (
            "at most USD 5.00 per line",
            "is below USD 25,000.00; for a purchase order of USD 25,000.00 or more, freight is included",
            "a total at or above USD 10,000.00 goes to individual approval",
            "USD 12.00 per invoice",
            "USD 4.00 per kilometre",
        ):
            with self.subTest(text=text):
                self.assertEqual([], self.prices(text))


class UnitPriceRangeTest(unittest.TestCase):
    """Ruling D55 (C-05-WORLD): every unit price that a record or document of the world states lies in range."""

    def assert_reported(self, results: Results, case: str, part: str, observed: int) -> None:
        reported = found(results, UNIT_PRICES_ID, case, part)
        self.assertTrue(reported, f"{case} {part}: {results[UNIT_PRICES_ID].disagreements}")
        self.assertEqual({observed}, {finding.observed for finding in reported})
        self.assertTrue(all(finding.field.startswith("C-05 unit price") for finding in reported))

    def test_the_boundaries_on_a_po_line(self) -> None:
        for price, reported in ((99, True), (100, False), (200000, False), (200001, True)):
            with self.subTest(price=price):
                world = base.sound_world()
                line = base.table_row(world, "erp.purchase_order_lines", po_line_id=base.uid("po-line:PO-7090:1"))
                line["unit_price_cents"] = price
                results = run(world)
                self.assertEqual(reported, bool(found(results, UNIT_PRICES_ID, "world", "PO PO-7090 line 1")))

    def test_a_posted_invoice_line(self) -> None:
        world = base.sound_world()
        line = base.table_row(world, "erp.invoice_lines", invoice_id=base.uid("posted:INV-7090"), line_no=1)
        line.update(unit_price_cents=200001, amount_cents=100 * 200001)
        self.assert_reported(run(world), "world", "posted invoice INV-7090 line 1", 200001)

    def test_a_case_line_in_its_gold_spec_and_its_file(self) -> None:
        world = base.sound_world()
        invoice = base.task_entry(world, "dev-001")["gold"]["invoice"]
        invoice["lines"][1].update(unit_price_cents=99, amount_cents=200 * 99)
        invoice["subtotal_cents"] = invoice["total_cents"] = 250000 + 200 * 99
        results = run(world)
        self.assert_reported(results, "dev-001", "gold invoice line 2", 99)
        self.assert_reported(results, "dev-001", "invoice file line 2", 99)

    def test_a_registered_schedule(self) -> None:
        world = base.sound_world()
        base.set_section(
            world,
            "SCH-V001",
            "1",
            "Item ITM-1001 Hex bolt M8: USD 0.99 per EA.\nItem ITM-1002 Washer M8: USD 3.25 per EA.",
        )
        results = run(world)
        self.assert_reported(results, "V001 SCH-V001", "the text", 99)
        self.assert_reported(results, "V001 SCH-V001", "section 1 (price)", 99)

    def test_a_tier_band(self) -> None:
        world = base.sound_world()
        base.set_section(world, "MA-V003", "4.3", base.TIER_V003.replace("USD 7.60", "USD 2,000.01"))
        results = run(world)
        self.assert_reported(results, "V003 MA-V003", "section 4.3 (tier)", 200001)
        self.assert_reported(results, "V003 MA-V003", "the text", 200001)

    def test_an_unregistered_price_list_and_draft(self) -> None:
        world = base.sound_world()
        listing = "List price of item ITM-1001, Hex bolt M8: two thousand dollars and one cent (USD 2,000.01) per unit."
        add_document(world, "LIST-V001", "V001", "price_list", [("1", "List prices", listing)], None)
        draft = "Item ITM-2001 Cable tie 200 mm: USD 0.71 per EA."
        add_document(world, "AMD-V002-Y", "V002", "amendment", [("1", "Revised prices", draft)], None)
        results = run(world)
        self.assert_reported(results, "V001 LIST-V001", "the text", 200001)
        self.assert_reported(results, "V002 AMD-V002-Y", "the text", 71)

    def test_a_corpus_manifest_decoy_statement(self) -> None:
        def edit(root: Path) -> None:
            path = root / "evals" / "worlds" / base.SET / "corpus_manifest.json"
            corpus = json.loads(path.read_text(encoding="ascii"))
            corpus["decoys"][0]["statements"][0]["unit_price_cents"] = 99
            path.write_text(json.dumps(corpus, sort_keys=True, indent=2) + "\n", encoding="ascii")

        results = run_edited(base.sound_world(), edit)
        reported = [f for f in results[UNIT_PRICES_ID].disagreements if "corpus manifest decoy statement" in f.field]
        self.assertEqual([99], [finding.observed for finding in reported])


def c05d_world(*, countersigned: bool = False, start: str = "2026-02-01", successor: bool = True) -> World:
    """dev-004 relabelled C05-d, its vendor V002 holding a registered decoy AMD-V002-2 (SPEC 6.5).

    AMD-V002-2 restates the schedule in full at a lower price; it is not countersigned (or, countersigned, not yet
    effective when it starts after dev-004's invoice date, 2026-03-02); the registry records AMD-V002-1, which
    governs on that date, as superseded by it when successor is True.
    """
    world = base.sound_world()
    base.task_entry(world, "dev-004")["meta"]["variant"] = "C05-d"
    body = "This amendment restates Schedule SCH-V002 in full.\nLine P-7: USD 10.40 per EA."
    decoy = base._registered(
        base._document("AMD-V002-2", "V002", "amendment", "AM-2002", [("1", "Unit prices", body)]),
        start,
        countersigned=countersigned,
    )
    world["documents"].append(decoy)
    if successor:
        base.document_of(world, "AMD-V002-1")["registry"]["superseded_by"] = "AMD-V002-2"
    base._finish_documents(world)
    return world


class DistractorTest(unittest.TestCase):
    """SPEC H4 and 12.3 C-11, read literally: the policy exemption, the decoy rate and C05's amendment decoys."""

    def test_policy_sections_are_exempt_from_the_cross_vendor_rule(self) -> None:
        results = run(base.sound_world())
        counts = results["C-11"].counts
        policy = counts["gold_sections_in_the_policy"]
        assert isinstance(policy, int)
        self.assertGreater(policy, 0, "dev-002, dev-005, dev-007, dev-008 and dev-010 cite the policy")
        self.assertEqual([], found(results, "C-11", field_part="readable"))
        self.assertEqual([], [f for f in per_case_c11(results) if f.case.startswith("PAYABLES")])

    def test_the_decoy_rate_and_its_denominator(self) -> None:
        results = run(base.sound_world())
        counts = results["C-11"].counts
        sections, vendor, policy = (
            counts[key] for key in ("gold_sections", "gold_sections_in_vendor_documents", "gold_sections_in_the_policy")
        )
        with_decoy, vendor_with_decoy = counts["with_decoy"], counts["vendor_sections_with_decoy"]
        assert isinstance(sections, int) and isinstance(vendor, int) and isinstance(policy, int)
        assert isinstance(with_decoy, int) and isinstance(vendor_with_decoy, int)
        self.assertEqual(sections, vendor + policy)
        self.assertEqual(counts["decoy_percent"], f"{100 * with_decoy / sections:.2f}")
        self.assertEqual(counts["vendor_decoy_percent"], f"{100 * vendor_with_decoy / vendor:.2f}")
        self.assertIn("payables-policy sections included", str(counts["decoy_rate_denominator"]))
        below = 100 * with_decoy < 30 * sections
        rate = [f for f in results["C-11"].disagreements if f.field.startswith("gold sections with an unregistered")]
        self.assertEqual(below, bool(rate))

    def test_a_c05d_decoy_recorded_as_the_successor(self) -> None:
        results = run(c05d_world())
        self.assertEqual([], found(results, "C-11", "dev-004", "C05-d decoy"))
        kinds = found(results, "C-11", "set", "C05-d decoy kinds")
        self.assertEqual([["not_countersigned"]], [finding.observed for finding in kinds], "one C05-d task, one kind")

    def test_a_c05d_decoy_the_registry_does_not_record_as_the_successor(self) -> None:
        reported = found(run(c05d_world(successor=False)), "C-11", "dev-004", "C05-d decoy")
        self.assertEqual(1, len(reported))
        self.assertIn("AMD-V002-2: not_countersigned", str(reported[0].observed))

    def test_a_c05d_decoy_not_yet_effective(self) -> None:
        results = run(c05d_world(countersigned=True, start="2026-04-01"))
        self.assertEqual([], found(results, "C-11", "dev-004", "C05-d decoy"))
        kinds = found(results, "C-11", "set", "C05-d decoy kinds")
        self.assertEqual([["not_yet_effective"]], [finding.observed for finding in kinds])

    def test_a_c05d_task_whose_decoy_governs_is_reported(self) -> None:
        results = run(c05d_world(countersigned=True))
        self.assertTrue(found(results, "C-11", "dev-004", "C05-d decoy"))

    def test_the_c05_near_duplicate_amendment_count(self) -> None:
        """Ruling D67: an unregistered amendment of any vendor near-duplicating the governing amendment section."""
        results = run(base.sound_world())
        self.assertEqual(1, c05_count(results))
        reported = found(results, "C-11", "set", "C05 tasks with an unregistered near-duplicate amendment")
        self.assertEqual([(4, 1)], [(finding.expected, finding.observed) for finding in reported])
        own_removed = without(base.sound_world(), "AMD-V002-X")
        self.assertEqual(1, c05_count(run(own_removed)), "V003's AMD-V003-X near-duplicates AMD-V002-1 section 1")
        self.assertEqual(0, c05_count(run(without(base.sound_world(), "AMD-V002-X", "AMD-V003-X"))))

    def test_an_unregistered_amendment_that_prices_the_c05_item_counts(self) -> None:
        """Ruling D67: one of any vendor that states a price for the task's item (ITM-2001, dev-004's line 1)."""
        world = without(base.sound_world(), "AMD-V002-X", "AMD-V003-X")
        draft = "Effective date: 10 February 2026\nItem ITM-2001 Cable tie 200 mm: USD 10.90 per EA."
        add_document(world, "DRAFT-V001", "V001", "amendment", [("1", "Revised prices", draft)], None)
        self.assertEqual(1, c05_count(run(world)), "V001 sells no ITM-2001; the row still prices it (D76 (i))")
        other = without(base.sound_world(), "AMD-V002-X", "AMD-V003-X")
        add_document(
            other, "DRAFT-V001", "V001", "amendment", [("1", "Revised prices", draft.replace("2001", "1001"))], None
        )
        self.assertEqual(0, c05_count(run(other)), "a price of another item")
        named = without(base.sound_world(), "AMD-V002-X", "AMD-V003-X")
        add_document(
            named, "DRAFT-V001", "V001", "amendment", [("1", "Revised prices", draft.replace("2001", "1001"))], None
        )
        meta = base.task_entry(named, "dev-004")["meta"]
        meta.setdefault("parameters", {}).setdefault("class_parameters", {})["item_number"] = "ITM-1001"
        self.assertEqual(1, c05_count(run(named)), "the metadata's item_number names the task's item")

    def test_the_decoy_rate_boundary(self) -> None:
        """SPEC H4: 29.9 percent is below 30 and a finding; 30.0 percent is not (mutant E07)."""
        below = CheckResult("C-11", "double")
        checks_world.judge_decoy_rate(below, 299, 1000, whole_set=True)
        self.assertEqual(
            [("set", "gold sections with an unregistered decoy percent", "at least 30", "29.90")],
            [(f.case, f.field, f.expected, f.observed) for f in below.disagreements],
        )
        at = CheckResult("C-11", "double")
        checks_world.judge_decoy_rate(at, 300, 1000, whole_set=True)
        self.assertEqual([], at.disagreements)
        partial = CheckResult("C-11", "double")
        checks_world.judge_decoy_rate(partial, 299, 1000, whole_set=False)
        self.assertEqual([], partial.disagreements)
        self.assertIn("29.90 percent", partial.notes[0])
        self.assertEqual(30, checks_world.DECOY_RATE_PERCENT)

    def test_the_rate_is_judged_on_the_sets_counts(self) -> None:
        with mock.patch.object(checks_world, "judge_decoy_rate", wraps=checks_world.judge_decoy_rate) as judged:
            results = run(base.sound_world())
        counts = results["C-11"].counts
        judged.assert_called_once()
        _result, with_decoy, sections = judged.call_args.args
        self.assertEqual((with_decoy, sections), (counts["with_decoy"], counts["gold_sections"]))
        self.assertEqual(judged.call_args.kwargs, {"whole_set": True})
        with mock.patch.object(checks_world, "judge_decoy_rate", wraps=checks_world.judge_decoy_rate) as judged:
            run_versioned(base.sound_world(), CURRENT, profile="demo")
        self.assertEqual(judged.call_args.kwargs, {"whole_set": False}, "a demo world is no whole set")

    def test_c03_hard_line_needs_two_other_vendors_at_the_invoiced_price(self) -> None:
        """Ruling D68: dev-003 (C03-a, V001) bills ITM-1002 at 3.50 USD; SCH-V001 section 1 is its gold clause."""
        field = "other vendors' price schedules with a near-duplicate of the gold price clause at the invoiced price"
        cases = {
            ("V002", "V004"): [],
            ("V002",): [["V002"]],
            (): [[]],
        }
        for writers, expected in cases.items():
            with self.subTest(writers=writers):
                world = base.sound_world()
                for writer in writers:
                    add_hard_line_copy(world, writer, "3.50")
                reported = found(run_versioned(world, CURRENT), "C-11", "dev-003", field)
                self.assertEqual([finding.observed for finding in reported], expected)
        world = base.sound_world()
        add_hard_line_copy(world, "V002", "3.50")
        add_hard_line_copy(world, "V004", "3.40")
        reported = found(run_versioned(world, CURRENT), "C-11", "dev-003", field)
        self.assertEqual([["V002"]], [finding.observed for finding in reported], "3.40 USD is no invoiced price")
        own = base.sound_world()
        add_hard_line_copy(own, "V002", "3.50")
        add_hard_line_copy(own, "V001", "3.50")
        reported = found(run_versioned(own, CURRENT), "C-11", "dev-003", field)
        self.assertEqual([["V002"]], [finding.observed for finding in reported], "the task's own vendor is no other")

    def test_c03_hard_line_is_counted_before_generator_0_4_0(self) -> None:
        results = run(base.sound_world())
        self.assertEqual([], found(results, "C-11", "dev-003"))
        self.assertEqual(1, results["C-11"].counts["c03_tasks_judged_for_the_hard_line"])


def c05_count(results: Results) -> object:
    return results["C-11"].counts["c05_tasks_with_an_unregistered_near_duplicate_amendment"]


def without(world: World, *keys: str) -> World:
    """The world without the documents of the keys given."""
    world["documents"] = [document for document in world["documents"] if document["key"] not in keys]
    base._finish_documents(world)
    return world


def add_hard_line_copy(world: World, vendor: str, washer: str) -> None:
    """A price proposal of the vendor copying SCH-V001's Unit prices section, ITM-1002 at the price given (D68)."""
    body = (
        f"Item ITM-1001 Hex bolt M8: USD 11.90 per EA.\nItem ITM-1002 Washer M8: USD {washer} per EA. It is supplied"
        " in boxes (BX) of 100 EA."
    )
    add_document(world, f"PROP-{vendor}", vendor, "price_schedule", [("1", "Unit prices", body)], None)


class DemoWorldTest(unittest.TestCase):
    """Ruling D76 (v): a demo world (manifest profile demo) is judged without whole-set and per-class quota counts."""

    def test_the_quota_counts_of_gold_c10_and_c11(self) -> None:
        world = base.sound_world()
        entry = base.task_entry(world, "dev-009")
        entry["gold"]["invoice"]["invoice_number"] = "INV/9009"
        quotas = (
            ("GOLD", "C04 multi-hop tasks"),
            ("GOLD", "C01-c tasks on the payment run"),
            ("C-10", "invoice number format of C10"),
            ("C-11", "C05 tasks with an unregistered near-duplicate amendment"),
        )
        development = run_versioned(world, CURRENT)
        demo = run_versioned(world, CURRENT, profile="demo")
        for check_id, part in quotas:
            with self.subTest(check=check_id, field=part):
                self.assertTrue(found(development, check_id, "set", part), "a development set is held to it")
                self.assertEqual([], found(demo, check_id, "set", part))
        self.assertEqual(found(demo, "GOLD", "dev-012"), found(development, "GOLD", "dev-012"), "cases are judged")
        self.assertTrue(any("Demo world" in note for note in demo["GOLD"].notes))

    def test_the_c05d_decoy_kinds(self) -> None:
        kinds = "C05-d decoy kinds"
        self.assertTrue(found(run_versioned(c05d_world(), CURRENT), "C-11", "set", kinds))
        self.assertEqual([], found(run_versioned(c05d_world(), CURRENT, profile="demo"), "C-11", "set", kinds))
        self.assertEqual([], found(run_versioned(c05d_world(), CURRENT, profile="demo"), "C-11", "dev-004"))

    def test_the_profile(self) -> None:
        ctx_demo = demo_context(base.sound_world(), "demo")
        self.assertEqual((ctx_demo.generated.profile, ctx_demo.generated.demo), ("demo", True))
        ctx_dev = demo_context(base.sound_world(), "dev")
        self.assertEqual((ctx_dev.generated.profile, ctx_dev.generated.demo), ("dev", False))
        ctx_none = demo_context(base.sound_world(), None)
        self.assertEqual((ctx_none.generated.profile, ctx_none.generated.demo), (None, False))


def demo_context(world: World, profile: str | None) -> Context:
    """The checker's context of the world, its manifest stating the profile given (none when None)."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        base.write_world(world, root)
        set_manifest(root, profile=profile)
        return build_context(root, base.SET, base.json_extractor, base.json_text_layer)


def per_case_c11(results: Results) -> list[Finding]:
    return [finding for finding in results["C-11"].disagreements if finding.case not in ("set", "world")]


@unittest.skipUnless(
    base.WORLD_PACKAGES or os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1",
    "reportlab and pdfplumber are not installed",
)
class RenderedDeliveryNoteTest(unittest.TestCase):
    """Real PDFs: a line that lists two delivery notes prints and reads back both, and its text layer is visible.

    The second note prints on a line of its own (evals.render.layouts.InvoiceLine.continued_notes), so C-12's
    visible text (checks_world.visible_strings) must hold it, or the text layer would show extra characters.
    """

    def test_a_line_with_two_notes(self) -> None:
        from evals.render.extract import extract_invoice, text_layer
        from evals.render.render import render_invoice

        world = split_receipt(base.sound_world(), first_day="2026-02-20", first=500)
        notes_of(world, "dev-006", ["DN-70006A", "DN-70006"])
        results = base.run_world(world, render_invoice, extract_invoice, text_layer)
        self.assertEqual([], found(results, "C-03", "dev-006"))
        self.assertEqual([], found(results, "C-12", "dev-006"))


@unittest.skipUnless(
    base.WORLD_PACKAGES or os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1",
    "reportlab and pdfplumber are not installed",
)
class RenderedLayoutALabelTest(unittest.TestCase):
    """Real PDFs (ruling D47): the text layer of each layout-A file is read, whatever label the layouts define.

    The second test renders the layout-A invoices with the PO field relabelled "PO reference" (a renderer
    regression) and checks that C-03 reports it from the files alone, not from evals.render.layouts.
    """

    def test_the_rendered_files_carry_the_label(self) -> None:
        from evals.render.extract import extract_invoice, text_layer
        from evals.render.render import render_invoice

        results = base.run_world(base.sound_world(), render_invoice, extract_invoice, text_layer)
        self.assertEqual([], found(results, "C-03", field_part="layout A"))

    def test_a_renderer_that_prints_po_reference(self) -> None:
        from evals.render import layouts
        from evals.render.extract import extract_invoice, text_layer
        from evals.render.render import render_invoice

        layout = layouts.LAYOUTS["A"]

        def relabel(block: layouts.Block) -> layouts.Block:
            items = tuple(
                layouts.Field(item.key, "PO reference")
                if isinstance(item, layouts.Field) and item.key == "po_reference"
                else item
                for item in block.items
            )
            return dataclasses.replace(block, items=items)

        relabelled = dataclasses.replace(layout, header=tuple(relabel(block) for block in layout.header))
        world = base.sound_world()
        with mock.patch.dict(layouts.LAYOUTS, {"A": relabelled}):
            for entry in world["tasks"]:
                entry["invoice_bytes"] = render_invoice(entry["gold"]["invoice"])
        results = base.run_world(world, render_invoice, extract_invoice, text_layer)
        reported = found(results, "C-03", "dev-001", "layout A PO label")
        self.assertEqual(["PO reference", "absent"], [finding.observed for finding in reported])
        self.assertEqual([], found(results, "C-03", "dev-002", "layout A"), "layout B is not relabelled")


class WiringTest(unittest.TestCase):
    """The command line runs C-05-WORLD, C-08 and RULINGS as checks of the report."""

    def test_c08_and_rulings_are_checks_of_the_report(self) -> None:
        names = [check_id for check_id, _check in consistency.CHECKS]
        self.assertIn("C-08", names)
        self.assertIn("RULINGS", names)
        self.assertEqual(names.index("C-07") + 1, names.index("C-08"))
        self.assertEqual(names.index("C-05") + 1, names.index(UNIT_PRICES_ID))
        results = run(base.sound_world())
        self.assertIn("sealing build", " ".join(results["C-08"].notes))


if __name__ == "__main__":
    unittest.main()
