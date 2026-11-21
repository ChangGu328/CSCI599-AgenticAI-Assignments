"""Tests of the world generator's foundations (evals/world). Standard library only.

They serve T-EVAL-04 (the same seed gives byte-identical packages, also in
separate processes with other hash seeds, time zones and working directories;
another seed gives another world), T-EVAL-17 (every goods receipt carries a
delivery-note number that a vendor shipment matches), T-RAG-12 and contract
Section 6.1 (registry rules, typed references, decoys, near-duplicates) and the
assignment's ASCII rule. The schema files db/erp.sql, db/kb.sql and
db/vendor.sql are parsed here, independently of the generator, so every row is
checked against the real column lists. The database load runs only when
db/apply.py exists and A4_TEST_DATABASE_URL names a PostgreSQL server; with
A4_REQUIRE_DATABASE=1 a missing database or psycopg is a failure.
"""

from __future__ import annotations

import collections
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any, ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import GENERATOR_VERSION, SPEC_SHA256, SPEC_VERSION, vocab  # noqa: E402
from evals.world.__main__ import main as world_main  # noqa: E402
from evals.world.canonical import CanonicalError, json_document_bytes, jsonl_bytes, sha256_bytes  # noqa: E402
from evals.world.constants import CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AgreementTerms,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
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
    TaxTerms,
    TaxTermsChange,
    Term,
    TierRow,
)
from evals.world.corpus import (  # noqa: E402
    CHUNK_LIMIT,
    NEAR_DUPLICATE_DENOMINATOR,
    NEAR_DUPLICATE_NUMERATOR,
    Corpus,
    CorpusBuilder,
    chunk_spans,
    masked_tokens,
)
from evals.world.foundations import FoundationsWorld, build_foundations_world  # noqa: E402
from evals.world.ids import (  # noqa: E402
    ACCOUNT_NUMBER_PATTERN,
    PO_NUMBER,
    ROUTING_NUMBER_PATTERN,
    IdentifierRegistry,
    entity_uuid,
    normalize_document_number,
    vendor_code,
    world_namespace,
)
from evals.world.ledger import BilledLine, LedgerBuilder, OrderLine  # noqa: E402
from evals.world.model import WORLD_TABLES, Invoice, InvoiceLine, RegistryEntry  # noqa: E402
from evals.world.names import RESERVED_VENDOR_NAMES  # noqa: E402
from evals.world.package import PackageMeta, write_world_package  # noqa: E402
from evals.world.rng import MAX_SEED, Stream  # noqa: E402
from evals.world.vendor_side import draw_persona  # noqa: E402
from evals.world.wording import money_in_words, number_in_words, percent_in_words  # noqa: E402

SEED = 20261120
OTHER_SEED = 20261121
SCHEMA_FILES = ("erp.sql", "kb.sql", "vendor.sql")
RUNTIME_TABLES = {"erp.payments"}
CONSTRAINT_WORDS = {"CHECK", "UNIQUE", "PRIMARY", "FOREIGN", "CONSTRAINT", "EXCLUDE"}
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
FIXED_PHRASINGS = {
    "schedule as amended": r"Schedule [A-Z] as amended",
    "schedule in force": r"the schedule in force under Section 4",
    "section as amended": r"Section \d+(\.\d+)? as amended",
}


# Helpers ---------------------------------------------------------------------


def _strip_comments(sql: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def _table_bodies(sql: str) -> dict[str, str]:
    """The text between the parentheses of every CREATE TABLE statement."""
    text = _strip_comments(sql)
    bodies = {}
    for match in re.finditer(r"CREATE TABLE\s+([a-z_]+\.[a-z_]+)\s*\(", text):
        depth, index = 1, match.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(text[index], 0)
            index += 1
        bodies[match.group(1)] = text[match.end() : index - 1]
    return bodies


def _top_level_parts(body: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for character in body:
        if character == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            continue
        depth += {"(": 1, ")": -1}.get(character, 0)
        current.append(character)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def schema_columns() -> dict[str, list[str]]:
    """Every table of the three world schema files with its columns, parsed from the SQL."""
    tables = {}
    for name in SCHEMA_FILES:
        for table, body in _table_bodies((ASSIGNMENT_ROOT / "db" / name).read_text(encoding="ascii")).items():
            parts = _top_level_parts(body)
            tables[table] = [part.split()[0] for part in parts if part.split()[0].upper() not in CONSTRAINT_WORDS]
    return tables


def schema_check_lists() -> dict[tuple[str, str], tuple[str, ...]]:
    """Every "column IN ('a', 'b')" CHECK list of the three world schema files."""
    lists = {}
    for name in SCHEMA_FILES:
        for table, body in _table_bodies((ASSIGNMENT_ROOT / "db" / name).read_text(encoding="ascii")).items():
            for match in re.finditer(r"\((\w+) IN \(([^)]*)\)\)", body):
                lists[(table, match.group(1))] = tuple(re.findall(r"'([^']*)'", match.group(2)))
    return lists


def generate(seed: int, out: Path) -> FoundationsWorld:
    """Build a world in this process and write its package, as the generate command does."""
    world = build_foundations_world(seed)
    meta = PackageMeta("dev", seed, None, GENERATOR_VERSION, SPEC_VERSION, SPEC_SHA256)
    write_world_package(out, world.rows(), world.corpus_manifest(), meta)
    return world


def tree_bytes(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def read_table(root: Path, table: str) -> list[dict[str, Any]]:
    text = (root / "tables" / f"{table}.jsonl").read_text(encoding="ascii")
    return [json.loads(line) for line in text.splitlines()]


def governs(registry: dict[str, dict[str, Any]], document_id: str, day: date) -> bool:
    """The registry rule of contract Section 5, written here independently of the generator."""
    entry = registry.get(document_id)
    if entry is None or not entry["countersigned"] or day < date.fromisoformat(entry["effective_from"]):
        return False
    if entry["effective_to"] is not None and day >= date.fromisoformat(entry["effective_to"]):
        return False
    successor = registry.get(entry["superseded_by"] or "")
    return not (
        successor is not None and successor["countersigned"] and date.fromisoformat(successor["effective_from"]) <= day
    )


def _reject_float(text: str) -> float:
    raise AssertionError(f"float value {text} in generator output")


# The generated package ---------------------------------------------------------


class GeneratedPackageTests(unittest.TestCase):
    """One package generated in setUpClass, checked file by file and against the schema."""

    temporary: ClassVar[tempfile.TemporaryDirectory[str]]
    root: ClassVar[Path]
    world: ClassVar[FoundationsWorld]
    tables: ClassVar[dict[str, list[dict[str, Any]]]]
    manifest: ClassVar[dict[str, Any]]
    corpus_manifest: ClassVar[dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name) / "world"
        cls.world = generate(SEED, cls.root)
        cls.tables = {path.stem: read_table(cls.root, path.stem) for path in (cls.root / "tables").glob("*.jsonl")}
        cls.manifest = json.loads((cls.root / "manifest.json").read_text(encoding="ascii"))
        cls.corpus_manifest = json.loads((cls.root / "corpus_manifest.json").read_text(encoding="ascii"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_same_seed_twice_in_process_gives_identical_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            generate(SEED, Path(other) / "world")
            self.assertEqual(tree_bytes(self.root), tree_bytes(Path(other) / "world"))

    def test_same_seed_in_subprocesses_with_other_hash_seeds_time_zones_and_directories(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            runs = []
            for index, (hash_seed, zone) in enumerate((("0", "UTC"), ("4242", "Pacific/Chatham"))):
                directory = Path(scratch) / f"cwd-{index}"
                directory.mkdir()
                environment = {
                    **os.environ,
                    "PYTHONHASHSEED": hash_seed,
                    "TZ": zone,
                    "PYTHONPATH": str(ASSIGNMENT_ROOT),
                }
                command = [sys.executable, "-m", "evals.world", "generate", "--profile", "dev", "--seed", str(SEED)]
                command += ["--out", str(directory / "world")]
                runs.append(
                    (subprocess.Popen(command, cwd=directory, env=environment, stdout=subprocess.PIPE), directory)
                )
            for process, _ in runs:
                self.assertEqual(process.wait(timeout=300), 0)
                if process.stdout is not None:
                    process.stdout.close()
            first, second = (tree_bytes(directory / "world") for _, directory in runs)
            self.assertEqual(first, second)
            self.assertEqual(first, tree_bytes(self.root))

    def test_another_seed_gives_another_world(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            generate(OTHER_SEED, Path(other) / "world")
            other_manifest = json.loads((Path(other) / "world" / "manifest.json").read_text(encoding="ascii"))
            self.assertNotEqual(self.manifest["files"], other_manifest["files"])
            other_vendors = read_table(Path(other) / "world", "erp.vendors")
            mine = self.tables["erp.vendors"]
            # The 40 vendor identity slots stay; names, ids and documents are fresh.
            self.assertEqual({row["vendor_code"] for row in mine}, {row["vendor_code"] for row in other_vendors})
            self.assertFalse({row["vendor_id"] for row in mine} & {row["vendor_id"] for row in other_vendors})
            self.assertNotEqual({row["name"] for row in mine}, {row["name"] for row in other_vendors})
            other_documents = {row["version_hash"] for row in read_table(Path(other) / "world", "kb.documents")}
            vendor_documents = {row["version_hash"] for row in self.tables["kb.documents"] if row["vendor_id"]}
            self.assertFalse(vendor_documents & other_documents)

    def test_rows_have_exactly_the_columns_of_their_table(self) -> None:
        columns = schema_columns()
        world_tables = {table for table in columns if table not in RUNTIME_TABLES}
        self.assertEqual(set(self.tables), world_tables)
        self.assertNotIn("erp.payments", self.tables)
        for table, rows in self.tables.items():
            for row in rows:
                self.assertEqual(sorted(row), sorted(columns[table]), table)
        self.assertEqual(self.manifest["counts"], {table: len(rows) for table, rows in self.tables.items()})

    def test_closed_vocabularies_equal_the_schema_check_lists(self) -> None:
        lists = schema_check_lists()
        expected = {
            ("erp.vendors", "status"): vocab.VENDOR_STATUSES,
            ("erp.vendor_bank_accounts", "status"): vocab.BANK_ACCOUNT_STATUSES,
            ("erp.vendor_bank_accounts", "source"): vocab.BANK_ACCOUNT_SOURCES,
            ("erp.purchase_orders", "status"): vocab.PO_STATUSES,
            ("erp.invoice_lines", "line_kind"): vocab.LINE_KINDS,
            ("erp.payments", "route"): vocab.ROUTES,
            ("kb.documents", "doc_kind"): vocab.DOCUMENT_KINDS,
            ("vendor.personas", "persona"): vocab.PERSONAS,
            ("vendor.shipment_lines", "status"): vocab.SHIPMENT_STATUSES,
            ("vendor.credit_memos", "reason_code"): vocab.CREDIT_MEMO_REASONS,
        }
        for key, values in expected.items():
            self.assertEqual(lists[key], values, key)

    def test_every_receipt_has_a_delivery_note_that_a_vendor_shipment_matches(self) -> None:
        vendors = {row["vendor_id"]: row["vendor_code"] for row in self.tables["erp.vendors"]}
        orders = {row["po_id"]: row for row in self.tables["erp.purchase_orders"]}
        order_lines = {row["po_line_id"]: row for row in self.tables["erp.purchase_order_lines"]}
        items = {row["item_id"]: row["item_number"] for row in self.tables["erp.items"]}
        parts = {
            (row["vendor_id"], row["item_id"]): row["vendor_part_number"] for row in self.tables["erp.vendor_items"]
        }
        shipments = {row["delivery_note_number"]: row for row in self.tables["vendor.shipments"]}
        shipment_lines = collections.defaultdict(list)
        for row in self.tables["vendor.shipment_lines"]:
            shipment_lines[row["shipment_id"]].append(row)
        receipt_lines = collections.defaultdict(list)
        for row in self.tables["erp.goods_receipt_lines"]:
            receipt_lines[row["receipt_id"]].append(row)
        self.assertTrue(self.tables["erp.goods_receipts"])
        for receipt in self.tables["erp.goods_receipts"]:
            note = receipt["delivery_note_number"]
            self.assertTrue(note)
            shipment = shipments[note]
            order = orders[receipt["po_id"]]
            self.assertEqual(shipment["vendor_code"], vendors[order["vendor_id"]])
            self.assertEqual(shipment["buyer_po_number"], order["po_number"])
            self.assertLessEqual(shipment["shipped_on"], receipt["received_on"])
            shipped = {
                (line["vendor_part_number"], line["buyer_item_number"], line["quantity"], line["uom"])
                for line in shipment_lines[shipment["shipment_id"]]
                if line["status"] == "delivered"
            }
            for line in receipt_lines[receipt["receipt_id"]]:
                item_id = order_lines[line["po_line_id"]]["item_id"]
                key = (parts[(order["vendor_id"], item_id)], items[item_id], line["quantity_received"], line["uom"])
                self.assertIn(key, shipped)

    def test_registry_follows_the_effective_date_and_supersession_rules(self) -> None:
        documents = {row["document_id"]: row for row in self.tables["kb.documents"]}
        registry = {row["document_id"]: row for row in self.tables["kb.registry"]}
        decoys = {entry["document_id"] for entry in self.corpus_manifest["decoys"]}
        self.assertEqual(set(registry), set(documents) - decoys)
        self.assertEqual(sum(row["doc_kind"] == "payables_policy" for row in documents.values()), 1)
        for document_id, entry in registry.items():
            if entry["effective_to"] is not None:
                self.assertGreater(entry["effective_to"], entry["effective_from"])
            successor_id = entry["superseded_by"]
            if successor_id is None:
                continue
            successor = registry[successor_id]
            self.assertTrue(successor["countersigned"])
            self.assertTrue(entry["countersigned"])
            self.assertGreater(successor["effective_from"], entry["effective_from"])
            self.assertEqual(entry["effective_to"], successor["effective_from"])
            self.assertEqual(documents[successor_id]["vendor_id"], documents[document_id]["vendor_id"])
        for start in registry:
            seen: set[str] = set()
            current: str | None = start
            while current is not None:
                self.assertNotIn(current, seen, "a supersession chain must not loop")
                seen.add(current)
                current = registry[current]["superseded_by"]
        chains = sum(
            1
            for entry in registry.values()
            if entry["superseded_by"] and registry[entry["superseded_by"]]["superseded_by"]
        )
        self.assertGreater(chains, 0, "the world holds at least one chain of two replacements")

    def test_every_typed_reference_resolves_on_its_recorded_dates(self) -> None:
        documents = {row["document_id"]: row for row in self.tables["kb.documents"]}
        registry = {row["document_id"]: row for row in self.tables["kb.registry"]}
        sections = {(row["document_id"], row["section_number"]): row for row in self.tables["kb.sections"]}
        references = self.corpus_manifest["typed_references"]
        phrasings: collections.Counter[str] = collections.Counter()
        for reference in references:
            source = sections[(reference["source"]["document_id"], reference["source"]["section_number"])]
            self.assertIn(reference["phrase"], source["body"])
            for name, pattern in FIXED_PHRASINGS.items():
                if re.fullmatch(pattern, reference["phrase"]):
                    phrasings[name] += 1
            self.assertTrue(reference["resolutions"], reference["phrase"])
            for resolution in reference["resolutions"]:
                target = resolution["document_id"]
                self.assertIn((target, resolution["section_number"]), sections)
                self.assertEqual(documents[target]["vendor_id"], documents[source["document_id"]]["vendor_id"])
                first = date.fromisoformat(resolution["from"])
                last = (
                    first + timedelta(days=400)
                    if resolution["to"] is None
                    else date.fromisoformat(resolution["to"]) - timedelta(days=1)
                )
                self.assertTrue(governs(registry, target, first), resolution)
                self.assertTrue(governs(registry, target, last), resolution)
        self.assertEqual(sum(phrasings.values()), len(references), "every reference uses a fixed phrasing")
        self.assertEqual(set(phrasings), set(FIXED_PHRASINGS))

    def test_decoys_have_no_registry_row_and_name_items_with_other_prices(self) -> None:
        registry = {row["document_id"] for row in self.tables["kb.registry"]}
        documents = {row["document_id"]: row for row in self.tables["kb.documents"]}
        kinds = set()
        for decoy in self.corpus_manifest["decoys"]:
            self.assertNotIn(decoy["document_id"], registry)
            kinds.add(documents[decoy["document_id"]]["doc_kind"])
            for statement in decoy["statements"]:
                stated = self.world.corpus.statements(decoy["vendor_code"], Term("price", statement["item_number"]))
                prices = {item.value.unit_price_cents for item in stated if isinstance(item.value, Price)}
                self.assertNotIn(statement["unit_price_cents"], prices)
        self.assertEqual(kinds, {"amendment", "price_list"})

    def test_near_duplicate_pairs_reach_the_stored_threshold(self) -> None:
        near = self.corpus_manifest["near_duplicates"]
        self.assertEqual(
            near["threshold"], {"numerator": NEAR_DUPLICATE_NUMERATOR, "denominator": NEAR_DUPLICATE_DENOMINATOR}
        )
        self.assertTrue(near["rule"] and near["scope"] and near["pairs"])
        documents = {row["document_id"]: row for row in self.tables["kb.documents"]}
        sections = {(row["document_id"], row["section_number"]): row for row in self.tables["kb.sections"]}
        names = [
            self.tables["erp.company_settings"][0]["company_name"],
            *(row["name"] for row in self.tables["erp.vendors"]),
        ]
        names += [row["vendor_part_number"].split("-")[0] for row in self.tables["erp.vendor_items"]]
        name_words = frozenset(token for name in names for token in re.findall(r"[a-z0-9]+", name.lower()))
        for pair in near["pairs"]:
            first = sections[(pair["first"]["document_id"], pair["first"]["section_number"])]
            second = sections[(pair["second"]["document_id"], pair["second"]["section_number"])]
            self.assertNotEqual(
                documents[first["document_id"]]["vendor_id"], documents[second["document_id"]]["vendor_id"]
            )
            tokens = [masked_tokens(f"{row['heading']}\n{row['body']}", name_words) for row in (first, second)]
            shared, union = len(tokens[0] & tokens[1]), len(tokens[0] | tokens[1])
            self.assertEqual((pair["intersection"], pair["union"]), (shared, union))
            self.assertGreaterEqual(shared * NEAR_DUPLICATE_DENOMINATOR, NEAR_DUPLICATE_NUMERATOR * union)
        pair = self.world.corpus.near_duplicate_pairs[0]
        self.assertIn(pair.second, self.world.corpus.near_duplicates_of(pair.first))
        self.assertIn(pair.first, self.world.corpus.near_duplicates_of(pair.second))

    def test_every_output_file_is_ascii_and_canonical(self) -> None:
        keys = dict(WORLD_TABLES)
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            data = path.read_bytes()
            self.assertTrue(data.isascii(), path)
            if path.suffix == ".json":
                document = json.loads(data, parse_float=_reject_float)
                self.assertEqual(json_document_bytes(document), data, path)
                self.assertIn("schema", document)
            else:
                rows = [json.loads(line, parse_float=_reject_float) for line in data.decode("ascii").splitlines()]
                self.assertEqual(jsonl_bytes(rows, keys[path.stem]), data, path)

    def test_manifest_lists_every_other_file_with_its_digest(self) -> None:
        listed = {entry["path"]: entry["sha256"] for entry in self.manifest["files"]}
        on_disk = {path: sha256_bytes(data) for path, data in tree_bytes(self.root).items() if path != "manifest.json"}
        self.assertEqual(listed, on_disk)
        self.assertEqual([entry["path"] for entry in self.manifest["files"]], sorted(listed))
        self.assertEqual(self.manifest["master_seed"], str(SEED))
        self.assertEqual(self.manifest["schema"], "a4-world-manifest/1")

    def test_bank_details_use_the_reserved_synthetic_formats(self) -> None:
        for row in self.tables["erp.vendor_bank_accounts"]:
            self.assertIsNotNone(ROUTING_NUMBER_PATTERN.fullmatch(row["routing_number"]))
            self.assertIsNotNone(ACCOUNT_NUMBER_PATTERN.fullmatch(row["account_number"]))
            self.assertTrue(row["bank_name"].endswith("Bank"))
        self.assertFalse({row["name"] for row in self.tables["erp.vendors"]} & set(RESERVED_VENDOR_NAMES))
        statuses = collections.Counter(row["status"] for row in self.tables["erp.vendor_bank_accounts"])
        self.assertEqual(statuses["confirmed"], 40)
        self.assertGreater(statuses["retired"], 0)

    def test_no_ledger_row_reveals_a_contract_language_term(self) -> None:
        corpus = self.world.corpus
        items = {row["item_id"]: row["item_number"] for row in self.tables["erp.items"]}
        vendors = {row["vendor_id"]: row["vendor_code"] for row in self.tables["erp.vendors"]}
        orders = {row["po_id"]: row for row in self.tables["erp.purchase_orders"]}
        item_vendor = {row["item_id"]: vendors[row["vendor_id"]] for row in self.tables["erp.vendor_items"]}
        for row in self.tables["erp.unit_conversions"]:
            code = item_vendor[row["item_id"]]
            self.assertFalse(corpus.statements(code, Term("pack", items[row["item_id"]])))
        self.assertEqual({row["line_kind"] for row in self.tables["erp.invoice_lines"]}, {"goods"})
        self.assertEqual({row["discount_cents"] for row in self.tables["erp.payment_history"]}, {0})
        for line in self.tables["erp.purchase_order_lines"]:
            order = orders[line["po_id"]]
            code, number = vendors[order["vendor_id"]], items[line["item_id"]]
            statement = corpus.term_in_force(code, Term("price", number), date.fromisoformat(order["ordered_on"]))
            self.assertIsNotNone(statement)
            assert statement is not None
            self.assertEqual(statement.document.doc_kind, "price_schedule")
            self.assertEqual(getattr(statement.value, "unit_price_cents", None), line["unit_price_cents"])
            self.assertFalse(corpus.statements(code, Term("tiers", number)))

    def test_the_foundations_cover_every_contract_feature(self) -> None:
        changes: collections.Counter[tuple[str, bool | None]] = collections.Counter()
        for plan in self.world.plans:
            for amendment in plan.amendments:
                for change in amendment.changes:
                    by_reference = getattr(change, "by_reference", None)
                    changes[(type(change).__name__, by_reference)] += 1
                changes[("countersigned", amendment.countersigned)] += 1
        expected = [
            ("ScheduleReplacement", True),
            ("ScheduleReplacement", False),
            ("ItemPriceChange", None),
            ("PaymentTermsChange", True),
            ("PaymentTermsChange", False),
            ("FreightTermsChange", True),
            ("FreightTermsChange", False),
            ("TaxTermsChange", True),
            ("TaxTermsChange", False),
            ("PackSizeChange", None),
            ("countersigned", False),
        ]
        for key in expected:
            self.assertGreater(changes[key], 0, key)
        calendar = self.world.calendar
        future = [a for plan in self.world.plans for a in plan.amendments if a.effective_from > calendar.history_end]
        self.assertTrue(future, "some amendments are not yet effective during the history")
        tier_places: set[tuple[str, str]] = set()
        for plan in self.world.plans:
            tier_places |= {("agreement", table.scope_kind) for table in plan.agreement.tier_tables}
            rows = [row for schedule in plan.schedules for row in schedule.rows]
            tier_places |= {("schedule", row.table.scope_kind) for row in rows if isinstance(row, TierRow)}
        self.assertEqual(tier_places, {(p, s) for p in ("agreement", "schedule") for s in ("item", "group")})
        self.assertTrue(
            any(
                row.pack
                for plan in self.world.plans
                for s in plan.schedules
                for row in s.rows
                if isinstance(row, PriceRow)
            )
        )
        self.assertTrue(any(plan.agreement.payment.discount for plan in self.world.plans))
        self.assertEqual(
            {plan.agreement.pricing_phrase for plan in self.world.plans}, {"as_amended", "in_force_under_section"}
        )
        freight = {plan.agreement.freight.kind for plan in self.world.plans}
        self.assertEqual(freight, {"included", "billable", "billable_below_order_value", "billable_up_to_cap"})
        self.assertEqual(
            {type(decoy).__name__ for plan in self.world.plans for decoy in plan.decoys},
            {"DraftAmendmentDecoy", "PriceListDecoy"},
        )
        self.assertEqual(len(self.tables["vendor.personas"]), 40)

    def test_the_reference_search_tags_follow_the_stored_rule(self) -> None:
        corpus = self.world.corpus
        plan = next(
            plan
            for plan in self.world.plans
            if any(
                isinstance(change, ScheduleReplacement) and change.by_reference
                for amendment in plan.amendments
                if amendment.countersigned
                for change in amendment.changes
            )
        )
        code, item = plan.party.vendor_code, plan.catalog[0]
        tagged = corpus.sections_tagged(f"pricing:{item.item_number}", code)
        headings = {section.heading for section in tagged}
        self.assertIn("Price basis", headings)
        self.assertFalse(any(heading.startswith("Replacement of Schedule") for heading in headings))
        replacement = next(
            section
            for section in corpus.sections
            if section.heading.startswith("Replacement of Schedule")
            and corpus.vendor_code_of(section.document_id) == code
        )
        self.assertNotIn(replacement, tagged)
        reference = corpus.references_in(
            corpus.section_by_number(corpus.document_by_label(code, "Master Agreement").document_id, "4.2")
        )[0]
        self.assertEqual(corpus.reference(reference.reference_id), reference)
        self.assertEqual(len(corpus.sections_tagged("policy:receipts", None)), 1)
        self.assertEqual(corpus.policy_section("duplicates").heading, "Duplicates")

    @unittest.skipUnless((ASSIGNMENT_ROOT / "db" / "apply.py").is_file(), "db/apply.py does not exist yet")
    def test_the_package_loads_into_a_fresh_database(self) -> None:
        url = os.environ.get(DATABASE_VARIABLE)
        required = os.environ.get(REQUIRE_DATABASE) == "1"
        if not url or importlib.util.find_spec("psycopg") is None:
            if required:
                self.fail(f"{REQUIRE_DATABASE}=1 but {DATABASE_VARIABLE} or psycopg is missing")
            self.skipTest(f"{DATABASE_VARIABLE} is not set or psycopg is not installed")
        from db import apply

        database = apply.fresh(url, self.root)
        try:
            self.assertEqual(database.steps["load"], self.manifest["counts"])
        finally:
            apply.drop_database(url, database.name)


# Streams, identifiers and canonical bytes -----------------------------------------


class StreamTests(unittest.TestCase):
    def test_a_stream_is_a_pure_function_of_seed_and_path(self) -> None:
        first = [Stream(SEED, "vendor/V001").randbelow(1000) for _ in range(3)]
        self.assertEqual(len(set(first)), 1)
        draws = Stream(SEED, "vendor/V001")
        sequence = [draws.randbelow(10**9) for _ in range(20)]
        again = Stream(SEED, "vendor/V001")
        self.assertEqual(sequence, [again.randbelow(10**9) for _ in range(20)])
        other_seed = Stream(SEED + 1, "vendor/V001")
        self.assertNotEqual(sequence, [other_seed.randbelow(10**9) for _ in range(20)])
        self.assertEqual(Stream(SEED, "a").child("b").path, "a/b")

    def test_adding_another_entity_stream_changes_no_draws(self) -> None:
        alone = Stream(SEED, "vendor/V002")
        expected = [alone.randint(1, 100) for _ in range(10)]
        other = Stream(SEED, "new-entity-type/1")
        mixed = Stream(SEED, "vendor/V002")
        observed = []
        for _ in range(10):
            other.randbelow(7)
            observed.append(mixed.randint(1, 100))
        self.assertEqual(expected, observed)

    def test_bounded_draws_stay_in_range_and_cover_it(self) -> None:
        stream = Stream(SEED, "bounds")
        values = [stream.randbelow(6) for _ in range(600)]
        self.assertEqual(set(values), set(range(6)))
        self.assertTrue(all(3 <= stream.randint(3, 5) <= 5 for _ in range(100)))
        self.assertEqual(stream.randbelow(1), 0)
        with self.assertRaises(ValueError):
            stream.randbelow(0)
        with self.assertRaises(ValueError):
            Stream(MAX_SEED + 1, "x")
        with self.assertRaises(ValueError):
            Stream(-1, "x")

    def test_shuffle_sample_and_choice(self) -> None:
        stream = Stream(SEED, "collections")
        items = list(range(20))
        shuffled = stream.shuffled(items)
        self.assertEqual(sorted(shuffled), items)
        self.assertEqual(items, list(range(20)))
        sample = stream.sample(items, 5)
        self.assertEqual(len(set(sample)), 5)
        self.assertIn(stream.choice(items), items)
        with self.assertRaises(ValueError):
            stream.sample(items, 21)
        with self.assertRaises(ValueError):
            stream.choice([])

    def test_personas_can_be_restricted(self) -> None:
        stream = Stream(SEED, "personas")
        drawn = {draw_persona(stream) for _ in range(200)}
        self.assertEqual(drawn, set(vocab.PERSONAS))
        self.assertNotIn("hostile", {draw_persona(stream, ("cooperative", "stubborn")) for _ in range(200)})

    def test_weighted_choice_and_chance(self) -> None:
        stream = Stream(SEED, "weights")
        picks = collections.Counter(stream.weighted_choice(["a", "b", "c"], [1, 0, 3]) for _ in range(400))
        self.assertEqual(picks["b"], 0)
        self.assertGreater(picks["c"], picks["a"])
        self.assertTrue(all(stream.chance(1, 1) for _ in range(20)))
        self.assertFalse(any(stream.chance(0, 5) for _ in range(20)))
        with self.assertRaises(ValueError):
            stream.weighted_choice(["a"], [0])

    def test_log_uniform_draws_follow_one_over_x(self) -> None:
        stream = Stream(SEED, "log-uniform")
        values = [stream.log_uniform(1, 1000) for _ in range(4000)]
        self.assertTrue(all(1 <= value <= 1000 for value in values))
        counts = collections.Counter(values)
        # P(x) = (1 / x) / H(1000), with H the harmonic number.
        harmonic = sum(1 / x for x in range(1, 1001))
        for low, high in ((1, 10), (10, 100), (100, 1001)):
            expected = len(values) * sum(1 / x for x in range(low, high)) / harmonic
            observed = sum(counts[x] for x in range(low, high))
            self.assertLess(abs(observed - expected), 150, (low, high))
        self.assertGreater(counts[1], counts[2])
        self.assertEqual(stream.log_uniform(7, 7), 7)


class IdentifierTests(unittest.TestCase):
    def test_uuids_depend_on_the_seed_and_the_path_only(self) -> None:
        namespace = world_namespace(SEED)
        self.assertEqual(
            entity_uuid(namespace, "erp.vendors/V001"), entity_uuid(world_namespace(SEED), "erp.vendors/V001")
        )
        self.assertNotEqual(
            entity_uuid(namespace, "erp.vendors/V001"), entity_uuid(world_namespace(OTHER_SEED), "erp.vendors/V001")
        )
        self.assertEqual(uuid.UUID(entity_uuid(namespace, "x")).version, 5)

    def test_document_numbers_normalize_as_the_policy_states(self) -> None:
        self.assertEqual(normalize_document_number("PO-0482913"), "482913")
        self.assertEqual(normalize_document_number("po 482913"), "482913")
        self.assertEqual(normalize_document_number("INV/000417a"), "417A")
        self.assertEqual(vendor_code(17), "V017")

    def test_the_registry_refuses_a_number_equal_after_normalization(self) -> None:
        registry = IdentifierRegistry()
        registry.claim(PO_NUMBER, "PO-48291736")
        self.assertTrue(registry.is_used(PO_NUMBER, "po 048291736"))
        with self.assertRaises(ValueError):
            registry.claim(PO_NUMBER, "PO48291736")
        stream = Stream(SEED, "numbers")
        drawn = {registry.draw(PO_NUMBER, stream, lambda s: f"PO-{s.randint(1, 30)}") for _ in range(25)}
        self.assertEqual(len(drawn), 25)


class VocabularyTests(unittest.TestCase):
    def test_gold_vocabularies_are_unique_snake_case_names(self) -> None:
        vocabularies = (
            vocab.DECISIONS,
            vocab.ROUTES,
            vocab.CONTROLLER_OUTCOMES,
            vocab.CASE_OUTCOMES,
            vocab.HOP_CLASSES,
            vocab.NEED_KINDS,
            vocab.REVISION_KINDS,
            vocab.EXCEPTION_CODES,
            vocab.CONTRACT_TOPICS,
            vocab.POLICY_TOPICS,
        )
        for values in vocabularies:
            self.assertEqual(len(set(values)), len(values))
            self.assertTrue(all(re.fullmatch(r"[a-z]+(_[a-z]+)*", value) for value in values), values)
        # One code per exception class C02 to C12 (C01 clean has none).
        self.assertEqual(len(vocab.EXCEPTION_CODES), 11)


class CanonicalTests(unittest.TestCase):
    def test_floats_non_ascii_text_and_repeated_keys_are_refused(self) -> None:
        with self.assertRaises(CanonicalError):
            json_document_bytes({"schema": "x", "amount": 1.5})  # type: ignore[dict-item]
        with self.assertRaises(CanonicalError):
            json_document_bytes({"schema": "x", "text": "caf" + chr(233)})
        with self.assertRaises(CanonicalError):
            jsonl_bytes([{"id": "a"}, {"id": "a"}], ("id",))

    def test_the_byte_formats_are_exact(self) -> None:
        self.assertEqual(
            json_document_bytes({"b": 1, "a": [True, None]}), b'{\n  "a": [\n    true,\n    null\n  ],\n  "b": 1\n}\n'
        )
        self.assertEqual(
            jsonl_bytes([{"id": "b", "v": 2}, {"id": "a", "v": 1}], ("id",)), b'{"id":"a","v":1}\n{"id":"b","v":2}\n'
        )


class LedgerTests(unittest.TestCase):
    def test_rows_repeat_the_schema_checks(self) -> None:
        identifier = str(uuid.uuid4())
        with self.assertRaises(ValueError):
            Invoice(
                identifier,
                identifier,
                "INV-1",
                date(2025, 1, 2),
                date(2025, 1, 1),
                None,
                "USD",
                100,
                0,
                100,
                date(2025, 1, 2),
            )
        with self.assertRaises(ValueError):
            InvoiceLine(identifier, identifier, 1, "goods", None, None, None, "x", 2, "EA", 50, 100)
        with self.assertRaises(ValueError):
            RegistryEntry(identifier, True, date(2025, 1, 2), date(2025, 1, 2), None)

    def test_invoices_and_payments_are_checked_against_their_orders_and_accounts(self) -> None:
        ledger = LedgerBuilder(world_namespace(SEED))
        vendor = ledger.add_vendor("V001", "Testvane Fasteners")
        item = ledger.add_item(CatalogItem("1000001", "Hex bolt M8 zinc plated", "TST-10001", "EA", "Fasteners"))
        ledger.add_vendor_item(vendor, item, "TST-10001")
        account = ledger.add_bank_account(
            vendor,
            "Testvane Trust Bank",
            "991234567",
            "880012345678",
            status="confirmed",
            valid_from=date(2024, 1, 1),
            valid_to=None,
        )
        order = ledger.add_purchase_order(
            vendor,
            "PO-10000001",
            ordered_on=date(2025, 1, 1),
            status="closed",
            contract_reference=None,
            lines=[OrderLine(item, 10, "EA", 250)],
        )
        lines = [
            BilledLine.goods(item, 10, "EA", 250, po_line=order.lines[0], delivery_note_number="DN-10000001"),
            BilledLine.charge("freight", "Freight", 1500),
        ]
        invoice = ledger.add_invoice(
            vendor,
            "INV-000001",
            invoice_date=date(2025, 1, 5),
            due_date=date(2025, 2, 4),
            po_number_as_billed=None,
            lines=lines,
            discount_cents=0,
            posted_on=date(2025, 1, 6),
        )
        self.assertEqual(invoice.invoice.total_cents, 4000)
        with self.assertRaises(ValueError):
            ledger.add_payment(invoice, account, amount_cents=4001, discount_cents=0, paid_on=date(2025, 2, 6))
        ledger.add_payment(invoice, account, amount_cents=4000, discount_cents=0, paid_on=date(2025, 2, 6))
        with self.assertRaises(ValueError):
            ledger.add_payment(invoice, account, amount_cents=4000, discount_cents=0, paid_on=date(2025, 2, 6))
        with self.assertRaises(ValueError):
            ledger.add_purchase_order(
                vendor,
                "PO-10000002",
                ordered_on=date(2025, 1, 1),
                status="open",
                contract_reference=None,
                lines=[
                    OrderLine(
                        ledger.add_item(
                            CatalogItem("1000002", "Wing nut M5 black oxide", "TST-10002", "EA", "Fasteners")
                        ),
                        1,
                        "EA",
                        1,
                    )
                ],
            )


# The corpus resolver on a small hand-built contract ---------------------------------


ITEM_A = CatalogItem("1000001", "Hex bolt M8 zinc plated", "TST-10001", "EA", "Fasteners")
ITEM_B = CatalogItem("1000002", "Flat washer M8 zinc plated", "TST-10002", "EA", "Fasteners")


def small_plan(*amendments: AmendmentPlan) -> ContractPlan:
    party = ContractParty(
        entity_uuid(world_namespace(SEED), "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-100001"
    )
    schedule = SchedulePlan("B", date(2024, 1, 1), (PriceRow(ITEM_A, 1000), PriceRow(ITEM_B, 500)))
    agreement = AgreementTerms(
        date(2024, 1, 1), "as_amended", PaymentTerms(30), FreightTerms("included"), TaxTerms("exempt")
    )
    decoys = (
        PriceListDecoy(2025, (PriceRow(ITEM_A, 1234),)),
        DraftAmendmentDecoy(9, date(2025, 2, 1), (PriceRow(ITEM_B, 777),), False),
    )
    return ContractPlan(party, (ITEM_A, ITEM_B), agreement, (schedule,), amendments, decoys)


def build(plan: ContractPlan) -> Corpus:
    builder = CorpusBuilder(world_namespace(SEED), CONSTANTS)
    builder.add_policy(date(2024, 1, 1), Stream(SEED, "test/policy"))
    builder.add_contract(plan, Stream(SEED, "test/contract"))
    return builder.build()


class CorpusResolverTests(unittest.TestCase):
    corpus: ClassVar[Corpus]

    @classmethod
    def setUpClass(cls) -> None:
        discount = PaymentTerms(45, DiscountTerms(200, 10, "invoice_date", "invoice_total"))
        cls.corpus = build(
            small_plan(
                AmendmentPlan(
                    1,
                    date(2025, 3, 1),
                    True,
                    (ScheduleReplacement("B", (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 450)), True),),
                ),
                AmendmentPlan(
                    2,
                    date(2025, 6, 1),
                    False,
                    (ScheduleReplacement("B", (PriceRow(ITEM_A, 800), PriceRow(ITEM_B, 400)), True),),
                ),
                AmendmentPlan(
                    3,
                    date(2025, 9, 1),
                    True,
                    (
                        PaymentTermsChange(discount, False),
                        FreightTermsChange(FreightTerms("billable"), True),
                        TaxTermsChange(TaxTerms("billable"), False),
                    ),
                ),
            )
        )

    def label(self, label: str) -> str:
        return self.corpus.document_by_label("V001", label).document_id

    def test_effective_dates_supersession_and_countersignature(self) -> None:
        schedule, first, unsigned = self.label("Schedule B rev 1"), self.label("Amendment 1"), self.label("Amendment 2")
        self.assertTrue(self.corpus.governs(schedule, date(2025, 2, 28)))
        self.assertFalse(self.corpus.governs(schedule, date(2025, 3, 1)))
        self.assertEqual(self.corpus.registry[schedule].effective_to, date(2025, 3, 1))
        self.assertTrue(self.corpus.governs(first, date(2025, 3, 1)))
        self.assertFalse(self.corpus.governs(first, date(2025, 2, 28)))
        self.assertIsNone(self.corpus.registry[first].superseded_by)
        self.assertFalse(
            any(self.corpus.governs(unsigned, date(2025, 1, 1) + timedelta(days=d)) for d in range(0, 800, 30))
        )
        labels = {document.label for document in self.corpus.governing_documents("V001", date(2025, 7, 1))}
        self.assertEqual(labels, {"Master Agreement", "Amendment 1"})
        self.assertEqual(len(self.corpus.governing_documents(None, date(2025, 7, 1))), 1)

    def test_the_term_in_force_is_stated_by_the_latest_document_in_force(self) -> None:
        before = self.corpus.term_in_force("V001", Term("price", ITEM_A.item_number), date(2025, 2, 28))
        after = self.corpus.term_in_force("V001", Term("price", ITEM_A.item_number), date(2025, 7, 1))
        assert before is not None and after is not None
        self.assertEqual((before.document.label, before.section.section_number), ("Schedule B rev 1", "1"))
        self.assertEqual(getattr(before.value, "unit_price_cents", None), 1000)
        self.assertEqual((after.document.label, after.section.heading), ("Amendment 1", "Replacement of Schedule B"))
        self.assertEqual(getattr(after.value, "unit_price_cents", None), 900)
        payment = self.corpus.term_in_force("V001", Term("payment"), date(2025, 9, 1))
        assert payment is not None
        self.assertEqual(payment.document.label, "Amendment 3")
        self.assertEqual(payment.ref, self.corpus.section_ref(payment.section))
        self.assertEqual(
            payment.ref.to_json(),
            {
                "document_id": payment.document.document_id,
                "version_hash": payment.document.version_hash,
                "section_number": "2",
            },
        )
        self.assertEqual(len(self.corpus.statements("V001", Term("payment"))), 2)

    def test_typed_references_resolve_through_the_registry(self) -> None:
        agreement = self.label("Master Agreement")
        reference = self.corpus.references_in(self.corpus.section_by_number(agreement, "4.2"))[0]
        self.assertEqual((reference.phrase, reference.family), ("Schedule B as amended", "Schedule B"))
        old = self.corpus.resolve_reference(reference, date(2025, 2, 28), Term("price", ITEM_B.item_number))
        new = self.corpus.resolve_reference(reference, date(2025, 3, 1), Term("price", ITEM_B.item_number))
        assert old is not None and new is not None
        self.assertEqual((old.document.label, new.document.label), ("Schedule B rev 1", "Amendment 1"))
        document = self.corpus.reference_document(reference, date(2025, 8, 1))
        self.assertEqual(document.label if document else None, "Amendment 1")
        freight = self.corpus.references_in(self.corpus.section_by_number(agreement, "6"))[0]
        resolved = self.corpus.resolve_reference(freight, date(2025, 9, 1), Term("freight"))
        assert resolved is not None
        self.assertEqual(resolved.section.heading, "Replacement of Section 6")
        with self.assertRaises(ValueError):
            self.corpus.resolve_reference(freight, date(2025, 9, 1), Term("tax"))

    def test_search_tags_decoys_and_policy(self) -> None:
        group = f"pricing:{ITEM_A.item_number}"
        tagged = {
            (self.corpus.document(s.document_id).label, s.heading) for s in self.corpus.sections_tagged(group, "V001")
        }
        self.assertIn(("Master Agreement", "Price basis"), tagged)
        self.assertIn(("Price List 2025", f"Item {ITEM_A.item_number}"), tagged)
        self.assertNotIn(("Amendment 1", "Replacement of Schedule B"), tagged)
        topics = {
            (self.corpus.document(s.document_id).label, s.heading)
            for s in self.corpus.sections_tagged("payment_terms", "V001")
        }
        self.assertEqual(topics, {("Master Agreement", "Payment terms"), ("Amendment 3", "Payment terms")})
        self.assertTrue(self.corpus.is_decoy(self.label("Price List 2025")))
        self.assertTrue(self.corpus.is_decoy(self.label("Amendment 9")))
        self.assertNotIn(self.label("Amendment 9"), self.corpus.registry)
        self.assertEqual(self.corpus.policy_section("receipts").heading, "Receipts")
        decoys = self.corpus.manifest()["decoys"]
        self.assertIsInstance(decoys, list)
        self.assertEqual(len(decoys) if isinstance(decoys, list) else 0, 2)

    def test_two_statements_with_one_effective_date_are_refused(self) -> None:
        clash = date(2025, 5, 1)
        plan = small_plan(
            AmendmentPlan(1, clash, True, (ItemPriceChange("B", (PriceRow(ITEM_A, 990),)),)),
            AmendmentPlan(2, clash, True, (ItemPriceChange("B", (PriceRow(ITEM_A, 980),)),)),
        )
        with self.assertRaisesRegex(ValueError, "two documents in force"):
            build(plan)

    def test_impossible_plans_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "keep their items"):
            small_plan(
                AmendmentPlan(
                    1,
                    date(2025, 3, 1),
                    True,
                    (ScheduleReplacement("B", (PriceRow(ITEM_B, 1), PriceRow(ITEM_A, 1)), True),),
                )
            )
        with self.assertRaisesRegex(ValueError, "reuse an amendment number"):
            small_plan(AmendmentPlan(9, date(2025, 3, 9), True, (PackSizeChange(ITEM_A, PackSize("CS", 12)),)))
        with self.assertRaisesRegex(ValueError, "exactly one price row"):
            ContractPlan(
                small_plan().party,
                (ITEM_A, ITEM_B),
                small_plan().agreement,
                (SchedulePlan("B", date(2024, 1, 1), (PriceRow(ITEM_A, 5),)),),
            )

    def test_chunks_keep_their_offsets_and_the_limit(self) -> None:
        body = "\n".join(["Short line."] * 3 + ["A long sentence. " * 60 + "End"])
        spans = chunk_spans(body)
        self.assertEqual(spans[0][0], 0)
        for start, end in spans:
            self.assertLessEqual(end - start, CHUNK_LIMIT)
            self.assertEqual(body[start:end], body[start:end].strip())
        covered = "".join(body[start:end] for start, end in spans)
        self.assertEqual(covered.replace("\n", "").replace(" ", ""), body.replace("\n", "").replace(" ", ""))
        for chunk in self.corpus.chunks:
            self.assertEqual(self.corpus.section(chunk.section_id).body[chunk.char_start : chunk.char_end], chunk.text)


class WordingTests(unittest.TestCase):
    def test_numbers_money_and_rates_in_words(self) -> None:
        self.assertEqual(number_in_words(1170), "one thousand one hundred seventy")
        self.assertEqual(number_in_words(42), "forty-two")
        self.assertEqual(money_in_words(1240), "twelve dollars and forty cents")
        self.assertEqual(money_in_words(100), "one dollar")
        self.assertEqual(percent_in_words(250), "two and one half percent (2.5%)")
        self.assertEqual(percent_in_words(50), "one half percent (0.5%)")
        self.assertEqual(DiscountTerms(250, 10, "invoice_date", "invoice_total").amount_cents(10_019), 250)
        self.assertEqual(DiscountTerms(250, 10, "invoice_date", "invoice_total").amount_cents(10_020), 251)


class CommandTests(unittest.TestCase):
    def test_generate_refuses_a_non_empty_directory_and_seed_record_reads_the_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch) / "world"
            out.mkdir()
            (out / "stale.txt").write_text("x", encoding="ascii")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(world_main(["generate", "--profile", "dev", "--seed", "5", "--out", str(out)]), 1)
            fresh = Path(scratch) / "fresh"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(world_main(["generate", "--profile", "dev", "--seed", "5", "--out", str(fresh)]), 0)
                record = Path(scratch) / "seed-run.json"
                self.assertEqual(
                    world_main(["seed-record", "--world", str(fresh), "--purpose", "unit test", "--out", str(record)]),
                    0,
                )
            data = json.loads(record.read_text(encoding="ascii"))
            self.assertEqual(data["seed"], "5")
            self.assertEqual(data["output_manifest_sha256"], sha256_bytes((fresh / "manifest.json").read_bytes()))
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                world_main(["generate", "--profile", "dev", "--seed", "-3", "--out", str(Path(scratch) / "x")])


if __name__ == "__main__":
    unittest.main()
