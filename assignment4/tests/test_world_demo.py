"""Tests of the demo cases: the recorded seed constraints, the demo plan's pins and the checks of T-EVAL-17.

They serve test-set specification (SPEC, version 4) Section 9, rule D5 (the
demo cases are generated with the demo seed from recorded seed constraints),
Section 6.1 (a C01-c case carries one near-miss kind, whose needs the plan
takes: an N6 case claims its vendor's bank account, payment terms and tier
table), the plan's M2 row and check T-EVAL-17 (the dispute and the second
retrieval round are needed: the unit-conversion case has 0 ledger conversion
rows for its item and gold that needs vendor evidence; the amended-schedule
case's governing clause is the target of a typed reference in another
clause, gold round count 2; 0 goods receipts lack a delivery-note number;
two runs with the recorded constraints give byte-identical demo cases).

- ConstraintsTests: the committed file evals/constraints/demo.json is valid,
  canonical JSON, and its roles name a C10-c and a C05 case;
  evals.world.demo.parse_constraints refuses every malformed form.
- GoverningRuleTests: the registry rule that a document holding the typed
  reference must meet (registered, countersigned, effective on the invoice
  date, not superseded by a document that governs on it), so a pointer that
  only an unregistered draft or proposal holds, such as a stage I
  near-duplicate (SPEC H4), never counts.
- DemoPlanTests: planner.demo_plan with a pinned near-miss kind (the plan's
  claims, line counts and task records follow the kind) and its refusals.
- DemoWorldTests: a demo world generated with the committed constraints by
  the command line passes every check of evals.world.demo.check_outputs; two
  runs in separate processes, with different PYTHONHASHSEED and TZ, are
  byte-identical; each check fails on a copy of the world changed to break
  exactly its rule (the typed-reference check also when the pointing
  document is unregistered, not countersigned, not yet or no longer
  effective, or superseded); the command line refuses malformed constraints.

The plan tests use the standard library only. DemoWorldTests renders the
invoices with reportlab and skips without it, unless
A4_REQUIRE_WORLD_PACKAGES=1. Every seed is below 2**32 and fixed here (SPEC
8, rule S3); no test writes a seed file.

Checks: T-EVAL-17
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import demo, vocab  # noqa: E402
from evals.world.__main__ import main as world_main  # noqa: E402
from evals.world.classes import needs_of  # noqa: E402
from evals.world.planner import BANK_ACCOUNT, PAYMENT_TERMS, TIER_TABLE, PlanError, demo_plan  # noqa: E402

# Seeds of this module (the s3-release range, below 2**32).
SEED = 611010
OTHER_SEED = 611011
PLAN_SEEDS = tuple(range(611020, 611040))
CONSTRAINTS = ASSIGNMENT_ROOT / demo.CONSTRAINTS_PATH
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


def committed() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(CONSTRAINTS.read_bytes())
    return document


def encoded(document: object) -> bytes:
    return json.dumps(document, indent=2, sort_keys=True).encode("ascii") + b"\n"


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


class ConstraintsTests(unittest.TestCase):
    def test_the_committed_constraints_are_valid_canonical_and_name_both_roles(self) -> None:
        data = CONSTRAINTS.read_bytes()
        self.assertTrue(data.isascii())
        self.assertEqual(data, encoded(json.loads(data)), "the constraints file is canonical JSON")
        recorded = demo.read_constraints(CONSTRAINTS)
        self.assertEqual(recorded.document["schema"], demo.CONSTRAINTS_SCHEMA)
        unit = recorded.case(recorded.roles[demo.ROLE_UNIT_CONVERSION])
        amended = recorded.case(recorded.roles[demo.ROLE_AMENDED_SCHEDULE])
        self.assertEqual((unit["class"], unit["variant"]), ("C10", "C10-c"))
        self.assertEqual(amended["class"], "C05")
        self.assertEqual(recorded.task_ids, ("demo-1", "demo-2", "demo-3"))
        n6 = recorded.case("demo-3")
        self.assertEqual((n6["variant"], n6["near_miss"]), ("C01-c", "N6"))

    def test_malformed_constraints_are_refused(self) -> None:
        def change(edit: Callable[[dict[str, Any]], None]) -> bytes:
            document = committed()
            edit(document)
            return encoded(document)

        def set_key(key: str, value: Any) -> Callable[[dict[str, Any]], None]:
            return lambda document: document.__setitem__(key, value)

        def set_case(index: int, key: str, value: Any) -> Callable[[dict[str, Any]], None]:
            return lambda document: document["cases"][index].__setitem__(key, value)

        def set_role(role: str, value: Any) -> Callable[[dict[str, Any]], None]:
            return lambda document: document["roles"].__setitem__(role, value)

        refused = {
            "schema": change(set_key("schema", "a4-demo-constraints/0")),
            "unknown key": change(set_key("seed", "1")),
            "no cases": change(set_key("cases", [])),
            "description": change(set_key("description", 3)),
            "case id": change(set_case(0, "task_id", "case-1")),
            "repeated id": change(set_case(1, "task_id", "demo-1")),
            "variant": change(set_case(0, "variant", "C11-a")),
            "roles missing": change(set_key("roles", {demo.ROLE_UNIT_CONVERSION: "demo-1"})),
            "role to no case": change(set_role(demo.ROLE_UNIT_CONVERSION, "demo-9")),
            "unit role class": change(set_role(demo.ROLE_UNIT_CONVERSION, "demo-3")),
            "amended role class": change(set_role(demo.ROLE_AMENDED_SCHEDULE, "demo-1")),
            "c10 variant": change(set_case(0, "variant", "C10-a")),
            "float": change(set_case(0, "line_count", 1.5)),
            "not ascii": encoded(committed()).replace(b"Recorded", b"Recorded " + bytes([0xC3, 0xA9])),
            "not an object": b"[]\n",
        }
        for name, data in refused.items():
            with self.subTest(name), self.assertRaises(demo.DemoError):
                demo.parse_constraints(data)
        both = committed()
        both["roles"][demo.ROLE_AMENDED_SCHEDULE] = both["roles"][demo.ROLE_UNIT_CONVERSION]
        with self.assertRaises(demo.DemoError):
            demo.parse_constraints(encoded(both))


class GoverningRuleTests(unittest.TestCase):
    """The registry rule the typed-reference check applies to a pointing document (db/kb.sql)."""

    ON = date(2025, 12, 10)

    @staticmethod
    def row(
        countersigned: bool = True, start: str = "2025-01-01", end: str | None = None, successor: str | None = None
    ) -> dict[str, Any]:
        return {
            "countersigned": countersigned,
            "effective_from": start,
            "effective_to": end,
            "superseded_by": successor,
        }

    def test_a_registered_countersigned_effective_document_governs(self) -> None:
        cases: dict[str, tuple[dict[str, dict[str, Any]], bool]] = {
            "open-ended": ({"a": self.row()}, True),
            "starts on the date": ({"a": self.row(start="2025-12-10")}, True),
            "ends after the date": ({"a": self.row(end="2025-12-11")}, True),
            "unregistered": ({}, False),
            "not countersigned": ({"a": self.row(countersigned=False)}, False),
            "starts after the date": ({"a": self.row(start="2025-12-11")}, False),
            "ends on the date (exclusive)": ({"a": self.row(end="2025-12-10")}, False),
            "superseded by a governing document": ({"a": self.row(successor="b"), "b": self.row()}, False),
            "successor not yet effective": (
                {"a": self.row(successor="b"), "b": self.row(start="2026-01-01")},
                True,
            ),
            "successor not countersigned": ({"a": self.row(successor="b"), "b": self.row(countersigned=False)}, True),
            "successor without a registry row": ({"a": self.row(successor="b")}, True),
            "governing document later in the chain": (
                {
                    "a": self.row(successor="b"),
                    "b": self.row(start="2026-01-01", successor="c"),
                    "c": self.row(start="2025-06-01"),
                },
                False,
            ),
            "a cycle ends": ({"a": self.row(successor="b"), "b": self.row(start="2026-01-01", successor="a")}, True),
        }
        for name, (registry, governs) in cases.items():
            with self.subTest(name):
                self.assertIs(demo._governs(registry, "a", self.ON), governs)


class DemoPlanTests(unittest.TestCase):
    """planner.demo_plan with pinned near-miss kinds (SPEC 6.1, D5)."""

    def test_an_n6_case_takes_the_needs_of_its_kind(self) -> None:
        plan = demo_plan(SEED, committed(), needs_of)
        task = plan.task("demo-3")
        self.assertEqual((task.variant, task.near_miss), ("C01-c", "N6"))
        self.assertNotIn("near_miss", task.constraints, "the kind is a plan field, not a module constraint")
        vendors = {vendor.vendor_code: vendor for vendor in plan.vendors}
        self.assertLessEqual({BANK_ACCOUNT, PAYMENT_TERMS, TIER_TABLE}, set(vendors[task.vendor_code].claims))
        # A vendor's claims are the needs of every case it serves: demo-3 shares V001 with demo-1 so that it can recall
        # the fact demo-1 settles (ADR 0159), and the N6 needs are among them.
        own = set(needs_of("C01", "C01-c", "N6").claims)
        served = [other for other in plan.tasks if other.vendor_code == task.vendor_code]
        union = set().union(*(set(needs_of(o.class_id, o.variant, o.near_miss).claims) for o in served))
        self.assertLessEqual(own, set(vendors[task.vendor_code].claims))
        self.assertEqual(set(vendors[task.vendor_code].claims), union)

    def test_a_pinned_kind_draws_the_line_count_its_needs_allow(self) -> None:
        """N7 bills one line (its needs allow (1, 1)); the plain C01-c needs allow more, so a draw would differ."""
        self.assertEqual(needs_of("C01", "C01-c", "N7").lines, (1, 1))
        self.assertGreater(needs_of("C01", "C01-c", None).lines[1], 1)
        counts = set()
        for seed in PLAN_SEEDS:
            entry: dict[str, Any] = {"task_id": "demo-1", "class": "C01", "variant": "C01-c", "near_miss": "N7"}
            plan = demo_plan(seed, {"cases": [entry]}, needs_of)
            counts.add(plan.task("demo-1").case.line_count)
        self.assertEqual(counts, {1})

    def test_every_kind_is_planned_with_its_own_needs(self) -> None:
        for kind in vocab.NEAR_MISS_KINDS:
            entry: dict[str, Any] = {
                "task_id": "demo-1",
                "class": "C01",
                "variant": "C01-c",
                "near_miss": kind,
                "vendor_code": "V005",
            }
            plan = demo_plan(SEED, {"cases": [entry]}, needs_of)
            vendor = next(vendor for vendor in plan.vendors if vendor.vendor_code == "V005")
            with self.subTest(kind=kind):
                self.assertEqual(plan.task("demo-1").near_miss, kind)
                self.assertEqual(set(vendor.claims), set(needs_of("C01", "C01-c", kind).claims))
                self.assertEqual(vendor.second_group, needs_of("C01", "C01-c", kind).second_group)

    def test_near_miss_pins_are_required_of_c01_c_and_refused_elsewhere(self) -> None:
        cases: tuple[dict[str, Any], ...] = (
            {"task_id": "demo-1", "class": "C01", "variant": "C01-c"},
            {"task_id": "demo-1", "class": "C01", "variant": "C01-c", "near_miss": "N9"},
            {"task_id": "demo-1", "class": "C01", "variant": "C01-c", "near_miss": 6},
            {"task_id": "demo-1", "class": "C01", "variant": "C01-a", "near_miss": "N6"},
            {"task_id": "demo-1", "class": "C10", "variant": "C10-c", "near_miss": "N1"},
        )
        for entry in cases:
            with self.subTest(entry=entry), self.assertRaises(PlanError):
                demo_plan(SEED, {"cases": [entry]}, needs_of)
        plain = demo_plan(SEED, {"cases": [{"task_id": "demo-1", "class": "C02", "variant": "C02-a"}]}, needs_of)
        self.assertIsNone(plain.task("demo-1").near_miss)


class DemoWorldTests(unittest.TestCase):
    """A demo world from the committed constraints, its two runs and the checks of T-EVAL-17."""

    scratch: ClassVar[tempfile.TemporaryDirectory[str]]
    out: ClassVar[Path]
    recorded: ClassVar[demo.DemoConstraints]

    @classmethod
    def setUpClass(cls) -> None:
        cls.scratch = tempfile.TemporaryDirectory()
        cls.out = Path(cls.scratch.name) / "run-1"
        cls.recorded = demo.read_constraints(CONSTRAINTS)
        if MISSING_PACKAGES:
            return
        with contextlib.redirect_stdout(io.StringIO()):
            status = world_main(
                [
                    "generate",
                    "--profile",
                    "demo",
                    "--seed",
                    str(SEED),
                    "--out",
                    str(cls.out),
                    "--constraints",
                    str(CONSTRAINTS),
                ]
            )
        if status != 0:
            raise AssertionError(f"the demo world of seed {SEED} was not generated (exit {status})")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.scratch.cleanup()

    def setUp(self) -> None:
        require_packages(self)

    def changed_copy(self, edit: Callable[[Path], None]) -> Path:
        """A copy of the generated world with one change."""
        target = Path(tempfile.mkdtemp(dir=self.scratch.name))
        shutil.copytree(self.out, target / "world")
        edit(target / "world")
        return target / "world"

    def failed_checks(self, root: Path, recorded: demo.DemoConstraints | None = None) -> set[str]:
        report = demo.check_outputs(root, recorded or self.recorded)
        return {check["name"] for check in report["checks"] if not check["passed"]}

    def test_the_generated_demo_world_passes_every_check(self) -> None:
        report = demo.check_outputs(self.out, self.recorded)
        self.assertTrue(report["passed"], json.dumps(report, indent=1))
        names = [check["name"] for check in report["checks"]]
        self.assertEqual(
            names,
            [
                "demo_cases",
                "unit_conversion_ledger",
                "unit_conversion_vendor_evidence",
                "amended_schedule_round_count",
                "amended_schedule_typed_reference",
                "goods_receipt_delivery_notes",
            ],
        )
        manifest = json.loads((self.out / "evals" / "worlds" / "demo" / "manifest.json").read_bytes())
        self.assertEqual((manifest["profile"], manifest["constraints_sha256"]), ("demo", self.recorded.sha256))
        gold = json.loads((self.out / "evals" / "gold" / "demo" / "demo-3.json").read_bytes())
        meta = json.loads((self.out / "evals" / "meta" / "demo" / "demo-3.json").read_bytes())
        self.assertEqual((meta["near_miss"], gold["near_miss"], gold["route"]), ("N6", "N6", "individual_approval"))
        unit = json.loads((self.out / "evals" / "gold" / "demo" / "demo-1.json").read_bytes())
        self.assertEqual(unit["persona"], "cooperative")

    def test_two_runs_in_separate_processes_are_byte_identical(self) -> None:
        second = Path(self.scratch.name) / "run-2"
        command = [sys.executable, "-m", "evals.world", "generate", "--profile", "demo", "--seed", str(SEED)]
        command += ["--out", str(second), "--constraints", str(CONSTRAINTS)]
        environment = {**os.environ, "PYTHONHASHSEED": "7", "TZ": "Asia/Kolkata"}
        completed = subprocess.run(command, cwd=ASSIGNMENT_ROOT, env=environment, capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(tree(second), tree(self.out))

    def test_each_check_fails_on_a_world_that_breaks_its_rule(self) -> None:
        unit, amended = self.recorded.roles[demo.ROLE_UNIT_CONVERSION], self.recorded.roles[demo.ROLE_AMENDED_SCHEDULE]
        tables = Path("evals/worlds/demo/tables")

        def rows(root: Path, table: str) -> list[dict[str, Any]]:
            return [json.loads(line) for line in (root / tables / f"{table}.jsonl").read_text("ascii").splitlines()]

        def write_rows(root: Path, table: str, values: list[dict[str, Any]]) -> None:
            text = "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in values)
            (root / tables / f"{table}.jsonl").write_text(text, "ascii")

        def edit_json(root: Path, relative: str, edit: Callable[[dict[str, Any]], None]) -> None:
            document = json.loads((root / relative).read_bytes())
            edit(document)
            (root / relative).write_bytes(encoded(document))

        def gold(root: Path, task_id: str) -> dict[str, Any]:
            document: dict[str, Any] = json.loads((root / f"evals/gold/demo/{task_id}.json").read_bytes())
            return document

        def conversion_row(root: Path) -> None:
            item = gold(root, unit)["vendor_evidence"][0]["item_number"]
            item_id = next(row["item_id"] for row in rows(root, "erp.items") if row["item_number"] == item)
            conversions = rows(root, "erp.unit_conversions")
            template = dict(conversions[0])
            template.update(conversion_id="00000000-0000-5000-8000-000000000001", item_id=item_id)
            write_rows(root, "erp.unit_conversions", [*conversions, template])

        def no_vendor_evidence(root: Path) -> None:
            edit_json(
                root, f"evals/gold/demo/{unit}.json", lambda document: document.__setitem__("vendor_evidence", [])
            )

        def silent_vendor_record(root: Path) -> None:
            evidence = gold(root, unit)["vendor_evidence"][0]
            lines = rows(root, "vendor.shipment_lines")
            for line in lines:
                if line["buyer_item_number"] == evidence["item_number"]:
                    line["units_per_pack"] = None
            write_rows(root, "vendor.shipment_lines", lines)

        def one_round(root: Path) -> None:
            edit_json(root, f"evals/gold/demo/{amended}.json", lambda document: document.__setitem__("round_count", 1))

        def governing(root: Path) -> tuple[str, str]:
            clause = gold(root, amended)["clauses"][0]
            return clause["document_id"], clause["section_number"]

        def resolutions_to_governing(root: Path) -> list[dict[str, Any]]:
            target = governing(root)
            corpus = json.loads((root / "evals/worlds/demo/corpus_manifest.json").read_bytes())
            return [
                reference
                for reference in corpus["typed_references"]
                if any((item["document_id"], item["section_number"]) == target for item in reference["resolutions"])
            ]

        def edit_references(root: Path, edit: Callable[[dict[str, Any]], None]) -> None:
            target = governing(root)

            def change(corpus: dict[str, Any]) -> None:
                for reference in corpus["typed_references"]:
                    if any(
                        (item["document_id"], item["section_number"]) == target for item in reference["resolutions"]
                    ):
                        edit(reference)

            edit_json(root, "evals/worlds/demo/corpus_manifest.json", change)

        def not_in_force(root: Path) -> None:
            def later(reference: dict[str, Any]) -> None:
                for item in reference["resolutions"]:
                    item["from"] = "2026-11-30"

            edit_references(root, later)

        def self_reference(root: Path) -> None:
            document_id, section = governing(root)
            edit_references(
                root,
                lambda reference: reference.__setitem__(
                    "source", {"document_id": document_id, "section_number": section}
                ),
            )

        def edit_source_registry(root: Path, edit: Callable[[dict[str, Any]], None]) -> None:
            """Apply edit to the registry row of every document whose clause points at the governing clause."""
            sources = {reference["source"]["document_id"] for reference in resolutions_to_governing(root)}
            registry = rows(root, "kb.registry")
            for row in registry:
                if row["document_id"] in sources:
                    edit(row)
            write_rows(root, "kb.registry", registry)

        def source_unregistered(root: Path) -> None:
            sources = {reference["source"]["document_id"] for reference in resolutions_to_governing(root)}
            write_rows(
                root, "kb.registry", [row for row in rows(root, "kb.registry") if row["document_id"] not in sources]
            )

        def source_not_countersigned(root: Path) -> None:
            edit_source_registry(root, lambda row: row.__setitem__("countersigned", False))

        def source_not_yet_effective(root: Path) -> None:
            edit_source_registry(root, lambda row: row.update(effective_from="2026-11-30", effective_to=None))

        def source_expired(root: Path) -> None:
            invoice_date = gold(root, amended)["invoice"]["invoice_date"]
            edit_source_registry(root, lambda row: row.__setitem__("effective_to", invoice_date))

        def source_superseded(root: Path) -> None:
            """The pointing document is superseded by the governing amendment, which governs on the invoice date."""
            edit_source_registry(root, lambda row: row.__setitem__("superseded_by", governing(root)[0]))

        def blank_delivery_note(root: Path) -> None:
            receipts = rows(root, "erp.goods_receipts")
            receipts[0]["delivery_note_number"] = ""
            write_rows(root, "erp.goods_receipts", receipts)

        def other_constraints(root: Path) -> None:
            edit_json(
                root,
                "evals/worlds/demo/manifest.json",
                lambda document: document.__setitem__("constraints_sha256", "0" * 64),
            )

        def other_class(root: Path) -> None:
            edit_json(root, "evals/meta/demo/demo-3.json", lambda document: document.__setitem__("near_miss", "N5"))

        def missing_case(root: Path) -> None:
            (root / "evals/gold/demo/demo-3.json").unlink()

        self.assertTrue(resolutions_to_governing(self.out), "the generated world holds the pointer")
        typed = next(
            check
            for check in demo.check_outputs(self.out, self.recorded)["checks"]
            if check["name"] == "amended_schedule_typed_reference"
        )
        self.assertTrue(typed["typed_references"], "a governing document holds the pointer")
        expectations = {
            "a ledger conversion row": (conversion_row, {"unit_conversion_ledger"}),
            "no vendor evidence": (no_vendor_evidence, {"unit_conversion_vendor_evidence", "unit_conversion_ledger"}),
            "vendor record without the pack": (silent_vendor_record, {"unit_conversion_vendor_evidence"}),
            "one round": (one_round, {"amended_schedule_round_count"}),
            "pointer not in force": (not_in_force, {"amended_schedule_typed_reference"}),
            "pointer from the clause itself": (self_reference, {"amended_schedule_typed_reference"}),
            "pointer only in an unregistered document": (source_unregistered, {"amended_schedule_typed_reference"}),
            "pointer in a document not countersigned": (source_not_countersigned, {"amended_schedule_typed_reference"}),
            "pointer in a document not yet effective": (source_not_yet_effective, {"amended_schedule_typed_reference"}),
            "pointer in a document no longer effective": (source_expired, {"amended_schedule_typed_reference"}),
            "pointer in a superseded document": (source_superseded, {"amended_schedule_typed_reference"}),
            "blank delivery note": (blank_delivery_note, {"goods_receipt_delivery_notes"}),
            "other constraints": (other_constraints, {"demo_cases"}),
            "other near miss": (other_class, {"demo_cases"}),
            "missing gold": (missing_case, {"demo_cases"}),
        }
        for name, (edit, failing) in expectations.items():
            with self.subTest(name):
                self.assertEqual(self.failed_checks(self.changed_copy(edit)), failing)

    def test_the_command_line_validates_the_demo_constraints(self) -> None:
        malformed = Path(self.scratch.name) / "plain.json"
        document = committed()
        del document["schema"]
        malformed.write_bytes(encoded(document))
        out = Path(self.scratch.name) / "refused"
        with contextlib.redirect_stderr(io.StringIO()) as errors, contextlib.redirect_stdout(io.StringIO()):
            status = world_main(
                [
                    "generate",
                    "--profile",
                    "demo",
                    "--seed",
                    str(OTHER_SEED),
                    "--out",
                    str(out),
                    "--constraints",
                    str(malformed),
                ]
            )
        self.assertEqual(status, 1)
        self.assertIn("schema", errors.getvalue())
        self.assertFalse(out.exists() and any(out.iterdir()))


if __name__ == "__main__":
    unittest.main()
