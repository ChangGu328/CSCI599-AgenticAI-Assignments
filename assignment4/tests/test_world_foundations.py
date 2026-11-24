"""Tests of the world generator's foundations (evals/world). Standard library only.

They serve T-EVAL-04 (the same seed gives byte-identical packages, also in
separate processes with other hash seeds, time zones and working directories;
another seed gives another world), T-EVAL-17 (every goods receipt carries a
delivery-note number that a vendor shipment matches), T-RAG-12 and contract
Section 6.1 (registry rules, typed references, decoys, near-duplicates) and the
assignment's ASCII rule. Coordinator ruling D36 (SPEC 3.1, "credit memos for
each vendor"): every vendor holds a price-correction credit memo that agrees
with the ledger, on an item that no tier table covers and no other invoice,
task or session bills. Coordinator ruling D37 (SPEC 6.5 Fair): no amendment
document, registered or not, raises a price, C05-b's later amendment aside,
and a draft amendment that names items prices each 3 to 30 percent below its
price in force on the draft's stated effective date. Item descriptions are drawn totally, each vendor
walking them in orders drawn from its own streams, so two worlds share few of
them; no description names a count or a container, a weight for a weighed
item (KG) or a length in meters for a measured one (M), which would read as a
pack factor next to a bag or a roll. The schema files db/erp.sql, db/kb.sql and
db/vendor.sql are parsed here, independently of the generator, so every row is
checked against the real column lists. The database load, and the live probe
that the CHECK constraints of the service periods and of the shipments'
invoice numbers refuse what the row model refuses, run only when db/apply.py
exists and A4_TEST_DATABASE_URL names a PostgreSQL server; with
A4_REQUIRE_DATABASE=1 a missing database or psycopg is a failure.

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import contextlib
import copy
import importlib.util
import io
import itertools
import json
import os
import pkgutil
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

import evals.world as world_package  # noqa: E402
import evals.world.classes as class_package  # noqa: E402
from evals.world import GENERATOR_VERSION, SPEC_SHA256, SPEC_VERSION, vocab  # noqa: E402
from evals.world import build as build_module  # noqa: E402
from evals.world import foundations as foundations_module  # noqa: E402
from evals.world.__main__ import main as world_main  # noqa: E402
from evals.world.build import GeneratedWorld, build_world  # noqa: E402
from evals.world.canonical import CanonicalError, JsonObject, json_document_bytes, jsonl_bytes, sha256_bytes  # noqa: E402
from evals.world.classes import c01  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS, VENDOR_SLOTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    COUNTING_RULES,
    PERIODS,
    PRICING_RULES,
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
    StageIDocument,
    TaxTerms,
    TaxTermsChange,
    Term,
    Tier,
    TierRow,
    TierTable,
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
from evals.world.foundations import (  # noqa: E402
    PRICE_FLOOR_CENTS,
    PRICE_TOP_CENTS,
    SERVICES_PER_VENDOR,
    AmendmentFeature,
    ContractFeatures,
    FoundationsWorld,
    HistoryContext,
    _correction_excess,
    _cut_price,
    _draft_price,
    _draft_range,
    _draw_amendments,
    _draw_decoys,
    _draw_tier_table,
    _list_price,
    _PlanDraft,
    _repriced,
    _tier_item,
    add_background_history,
    add_credit_memos,
    add_vendor_master,
    build_foundations_world,
    credit_memo_item,
    credit_memo_pools,
    deal_contract_features,
    draw_banks,
    draw_contract_plan,
    draw_vendor_profiles,
    order_line_ids,
    price_draft_decoys,
)
from evals.world.ids import (  # noqa: E402
    ACCOUNT_NUMBER_PATTERN,
    ITEM_DESCRIPTION,
    PART_SUFFIXES,
    PO_NUMBER,
    ROUTING_NUMBER_PATTERN,
    DrawOrder,
    IdentifierRegistry,
    WorldDrawError,
    entity_uuid,
    normalize_document_number,
    vendor_code,
    world_namespace,
)
from evals.world.invariants import (  # noqa: E402
    GenerationError,
    c05b_later_amendments,
    check_credit_memos,
    check_price_raises,
    check_stated_prices,
    check_world,
    price_raise_problems,
    stated_price_problems,
)
from evals.world.ledger import BilledLine, LedgerBuilder, OrderLine, ReceivedLine  # noqa: E402
from evals.world.model import (  # noqa: E402
    WORLD_TABLES,
    CreditMemo,
    GoodsReceipt,
    Invoice,
    InvoiceLine,
    Item,
    PaymentHistory,
    PurchaseOrder,
    PurchaseOrderLine,
    RegistryEntry,
    Shipment,
    Vendor,
)
from evals.world.names import (  # noqa: E402
    BANK_KINDS,
    PRODUCT_GROUPS,
    RESERVED_VENDOR_NAMES,
    SERVICE_GROUP,
    SERVICE_KINDS,
    SERVICE_PLANS,
    STEM_ENDINGS,
    STEM_STARTS,
    ItemKind,
    ProductGroup,
    description_order,
    draw_description,
    initials,
    service_description_order,
    service_descriptions,
)
from evals.world.package import PackageMeta, write_world_package  # noqa: E402
from evals.world.rng import MAX_SEED, Stream  # noqa: E402
from evals.world.vendor_side import VendorSideBuilder, draw_persona  # noqa: E402
from evals.world.wording import money, money_in_words, number_in_words, percent_in_words  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 20261120
OTHER_SEED = 20261121
SCHEMA_FILES = ("erp.sql", "kb.sql", "vendor.sql")
RUNTIME_TABLES = {"erp.payments"}
CONSTRAINT_WORDS = {"CHECK", "UNIQUE", "PRIMARY", "FOREIGN", "CONSTRAINT", "EXCLUDE"}
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
# Builds the foundations world of a seed and writes its package, as generate() does, in a fresh process.
WRITE_FOUNDATIONS = (
    "import sys\n"
    "from pathlib import Path\n"
    "from evals.world import GENERATOR_VERSION, SPEC_SHA256, SPEC_VERSION\n"
    "from evals.world.foundations import build_foundations_world\n"
    "from evals.world.package import PackageMeta, write_world_package\n"
    "seed = int(sys.argv[1])\n"
    "world = build_foundations_world(seed)\n"
    "meta = PackageMeta('dev', seed, None, GENERATOR_VERSION, SPEC_VERSION, SPEC_SHA256)\n"
    "write_world_package(Path(sys.argv[2]), world.rows(), world.corpus_manifest(), meta)\n"
)
FIXED_PHRASINGS = {
    "schedule as amended": r"Schedule [A-Z] as amended",
    "schedule in force": r"the schedule in force under Section 4",
    "section as amended": r"Section \d+(\.\d+)? as amended",
}
# The class cues of test-set specification rule H3 (scoped by P49), written here from the specification and
# independently of the generator: the class names as the headings of Sections 6.1 to 6.12 give them (without the
# "(contract language)" marker), the designations C01 to C12 that those headings print before the names, the 11
# exception codes of 3.4.1 and the 42 variant ids of 6.0.
CUE_CLASS_NAMES = (
    "Clean",
    "Quantity over receipt",
    "Price above contract",
    "Volume tier",
    "Superseding amendment",
    "Duplicate",
    "Early-payment discount",
    "Partial receipt",
    "Missing or wrong purchase-order reference",
    "Unit-of-measure mismatch",
    "Changed bank details",
    "Freight or tax not billable",
)
CUE_CLASS_IDS = tuple(f"C{number:02d}" for number in range(1, 13))
CUE_EXCEPTION_CODES = (
    "duplicate",
    "po_reference",
    "unit_of_measure",
    "superseding_amendment",
    "volume_tier",
    "price_above_contract",
    "quantity_over_receipt",
    "partial_receipt",
    "freight_or_tax_not_billable",
    "early_payment_discount",
    "bank_details_changed",
)
CUE_VARIANT_LETTERS = ("abc", "abc", "abc", "abc", "abcd", "abcd", "abcd", "abc", "abcd", "abcd", "abc", "abcd")
CUE_VARIANT_IDS = tuple(
    f"{class_id}-{letter}"
    for class_id, letters in zip(CUE_CLASS_IDS, CUE_VARIANT_LETTERS, strict=True)
    for letter in letters
)
# Words that read as a pack factor next to a pack unit, since no invoice states a factor (SPEC 3.4.2): a count, the
# pack units themselves and the containers that a pack unit could stand for, each also in its plural.
PACK_WORDS = (
    *("count", "ct", "pc", "piece", "dozen", "pair", "set", "kit", "ply"),
    *("bg", "bx", "cs", "pk", "rl"),
    *("bag", "sack", "box", "case", "carton", "crate", "pack", "packet", "package", "bundle", "pallet", "bale"),
    *("roll", "reel", "spool", "coil", "tube", "bottle", "vial", "jar", "can", "tin", "tub", "jug", "drum", "pail"),
    *("bucket", "barrel", "keg", "canister", "cylinder", "cartridge", "sachet", "pouch", "sleeve", "tray"),
    *("container", "refill"),
)
# Coordinator ruling D50 (SPEC 5.3 F4, "No outside knowledge"): phrases that make a term's application rest on a fact
# the world does not hold (a law, a cost, a market, what is reasonable or customary, a notice the world never records).
OUTSIDE_FACT_PHRASES = (
    "required by law",
    "the law requires",
    "by law",
    "at cost",
    "the cost of",
    "market",
    "prevailing",
    "reasonable",
    "reasonably",
    "customary",
    "usual",
    "written notice",
    "without notice",
)
OUTSIDE_FACT_PATTERN = re.compile(r"\b(?:" + "|".join(map(re.escape, OUTSIDE_FACT_PHRASES)) + r")\b", re.IGNORECASE)
# The modules whose text is the contract corpus or the payables policy, which rule H3 exempts (P49), and the name
# endings of the module-level pools whose text reaches a task input or a value of the ledger or vendor records:
# cover notes, clerk instructions, invoice-line descriptions and credit-memo reasons.
CORPUS_MODULES = frozenset({"contracts", "corpus", "wording"})
TEXT_POOL_SUFFIXES = ("_NOTES", "_INSTRUCTIONS", "_DESCRIPTION", "_DESCRIPTIONS", "_REASONS")
# Seeds whose vendor profiles the description tests draw, among them seeds whose world build ran out of item
# descriptions before the draw became total (stage-C verifier findings).
PROFILE_SEEDS = (SEED, OTHER_SEED, 1784, 5057, 1000014, 2500000047, 4294966349)
PROFILE_SWEEP = range(2000)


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


def price_steps(value: object) -> list[tuple[int, int]]:
    """A price as (from quantity, unit price) steps: a flat price is one step, a tier table its tiers."""
    if isinstance(value, Price):
        return [(1, value.unit_price_cents)]
    assert isinstance(value, TierTable), value
    return [(tier.from_quantity, tier.unit_price_cents) for tier in value.tiers]


def above_somewhere(new: list[tuple[int, int]], old: list[tuple[int, int]]) -> bool:
    """True when new prices some counted quantity above old (both as steps)."""

    def at(steps: list[tuple[int, int]], quantity: int) -> int:
        return [price for lower, price in steps if lower <= quantity][-1]

    return any(at(new, quantity) > at(old, quantity) for quantity in {lower for lower, _ in new + old})


def plain_draft_rows(generated: GeneratedWorld) -> list[tuple[str, DraftAmendmentDecoy, PriceRow, int, str]]:
    """Every row of a draft amendment that names items: (vendor, draft, row, price in force, the draft's text)."""
    found = []
    for code, plan in sorted(generated.world.plans.items()):
        for decoy in plan.decoys:
            if not isinstance(decoy, DraftAmendmentDecoy) or decoy.replacement is not None:
                continue
            text = generated.corpus.document_by_label(code, f"Amendment {decoy.number}").full_text
            for row in decoy.rows:
                statement = generated.corpus.term_in_force(
                    code, Term("price", row.item.item_number), decoy.stated_effective_from
                )
                assert statement is not None and isinstance(statement.value, Price)
                found.append((code, decoy, row, statement.value.unit_price_cents, text))
    return found


def built_cases(generated: GeneratedWorld) -> list[Any]:
    """Every built invoice case of a world: the tasks, then both sessions of each sequence."""
    return [
        *(built.case for built in generated.tasks),
        *(case for built in generated.sequences for case in built.sessions),
    ]


def corrected_items(generated: GeneratedWorld) -> dict[str, str]:
    """Each vendor's corrected item: the one line of its price-correction memo's invoice; one memo per vendor."""
    view = WorldView(generated.rows, generated.corpus, CONSTANTS)
    found: dict[str, str] = {}
    for memo in generated.rows:
        if isinstance(memo, CreditMemo) and memo.reason_code == "price_correction":
            [invoice] = [
                i for i in view.invoices(memo.vendor_code) if i.vendor_invoice_number == memo.invoice_reference
            ]
            [line] = view.invoice_lines(invoice.invoice_id)
            assert line.item_id is not None and memo.vendor_code not in found
            found[memo.vendor_code] = view.item(line.item_id).item_number
    return found


def contract_prices(plan: ContractPlan) -> list[tuple[str, int]]:
    """Every unit price a contract plan states, by kind, enumerated here independently of the generator's walk."""

    def rows(kind: str, stated: Iterable[Any]) -> list[tuple[str, int]]:
        found: list[tuple[str, int]] = []
        for row in stated:
            if isinstance(row, PriceRow):
                found.append((kind, row.unit_price_cents))
            elif isinstance(row, TierRow):
                found += [("tier", tier.unit_price_cents) for tier in row.table.tiers]
        return found

    found = [("tier", tier.unit_price_cents) for table in plan.agreement.tier_tables for tier in table.tiers]
    for schedule in plan.schedules:
        found += rows("schedule row", schedule.rows)
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement | ItemPriceChange):
                found += rows("amendment row", change.rows)
    for decoy in plan.decoys:
        if isinstance(decoy, DraftAmendmentDecoy):
            found += rows("draft row", decoy.rows)
            if decoy.replacement is not None:
                found += rows("draft row", decoy.replacement.rows)
        elif isinstance(decoy, StageIDocument):
            # Stage I's documents (distractors.py): the prices of its own vendor's items and every other price.
            found += rows("stage I row", (*decoy.rows, *decoy.other_prices))
        else:
            found += rows("price list row", decoy.rows)
    return found


def governs(registry: dict[str, dict[str, Any]], document_id: str, day: date) -> bool:
    """The registry rule of test-set specification 3.4.3 (version 3), written here independently of the generator.

    A document governs when it is registered, countersigned and effective on
    the day, and no document of its superseded-by chain governs on the day.
    """
    entry = registry.get(document_id)
    if entry is None or not entry["countersigned"] or day < date.fromisoformat(entry["effective_from"]):
        return False
    if entry["effective_to"] is not None and day >= date.fromisoformat(entry["effective_to"]):
        return False
    successor = entry["superseded_by"]
    while successor is not None:
        if governs(registry, successor, day):
            return False
        successor = registry[successor]["superseded_by"]
    return True


def _reject_float(text: str) -> float:
    raise AssertionError(f"float value {text} in generator output")


def _words_pattern(phrases: Iterable[str], plural: str = "") -> re.Pattern[str]:
    """Each phrase case-insensitively as whole words; any run of spaces, hyphens or underscores separates two words."""
    alternatives = sorted(
        (r"[\s_-]+".join(re.escape(word) for word in re.split(r"[\s_-]+", phrase)) for phrase in phrases),
        key=len,
        reverse=True,
    )
    return re.compile(rf"(?<![A-Za-z0-9])(?:{'|'.join(alternatives)}){plural}(?![A-Za-z0-9])", re.IGNORECASE)


CUE_PATTERN = _words_pattern((*CUE_CLASS_NAMES, *CUE_CLASS_IDS, *CUE_EXCEPTION_CODES, *CUE_VARIANT_IDS))
PACK_WORD_PATTERN = _words_pattern(PACK_WORDS, plural="(?:e?s)?")


def cue_hits(text: str) -> list[str]:
    """The class cues in a text (SPEC H3), as it spells them; "Early payment discount" and "c04_a" count."""
    return [found.group(0) for found in CUE_PATTERN.finditer(text)]


def pack_words(text: str) -> list[str]:
    """The words in a text that read as a pack factor or a container next to a pack unit."""
    return [found.group(0) for found in PACK_WORD_PATTERN.finditer(text)]


def name_pools() -> dict[str, tuple[str, ...]]:
    """Every pool of names.py and the identifier routines, with every name and description they can compose."""
    stems = tuple(start + ending for start in STEM_STARTS for ending in STEM_ENDINGS)
    trades = tuple(trade for group in PRODUCT_GROUPS for trade in group.trades)
    kinds = tuple(kind for group in PRODUCT_GROUPS for kind in group.kinds)
    return {
        "company name": (CONSTANTS.company_name,),
        "name stem starts": STEM_STARTS,
        "name stem endings": STEM_ENDINGS,
        "name stems": stems,
        "bank kinds": BANK_KINDS,
        "bank names": tuple(f"{stem} {kind}" for stem in stems for kind in BANK_KINDS),
        "vendor trade words": trades,
        "vendor names": tuple(f"{stem} {trade}" for stem in stems for trade in trades),
        "reserved vendor names": RESERVED_VENDOR_NAMES,
        "part-number and invoice-number prefixes": (*sorted({initials(stem) for stem in stems}), "INV"),
        "part-number suffixes": tuple(suffix for suffix in PART_SUFFIXES if suffix),
        "product groups": (*(group.name for group in PRODUCT_GROUPS), SERVICE_GROUP),
        "item kinds": tuple(kind.name for kind in kinds),
        "item sizes": tuple(size for kind in kinds for size in kind.sizes),
        "item grades": tuple(grade for group in PRODUCT_GROUPS for grade in group.grades),
        "item descriptions": tuple(text for group in PRODUCT_GROUPS for text in group.descriptions()),
        "service kinds": SERVICE_KINDS,
        "service plans": SERVICE_PLANS,
        "service descriptions": service_descriptions(),
    }


def text_pools() -> dict[str, tuple[str, ...]]:
    """Every module-level pool of free text of the generator outside the corpus modules, by its dotted name.

    A pool is a string, or a tuple, list, set or mapping of strings, whose
    name ends in one of TEXT_POOL_SUFFIXES, in a module of evals.world or
    evals.world.classes.
    """
    pools: dict[str, tuple[str, ...]] = {}
    for package in (world_package, class_package):
        for module_info in pkgutil.iter_modules(package.__path__):
            if module_info.name in CORPUS_MODULES or module_info.name.startswith("_"):
                continue
            module = importlib.import_module(f"{package.__name__}.{module_info.name}")
            for name, value in vars(module).items():
                if not name.endswith(TEXT_POOL_SUFFIXES):
                    continue
                if isinstance(value, str):
                    values: tuple[Any, ...] = (value,)
                elif isinstance(value, dict):
                    values = tuple(value.values())
                elif isinstance(value, tuple | list):
                    values = tuple(value)
                elif isinstance(value, set | frozenset):
                    values = tuple(sorted(value, key=repr))
                else:
                    continue
                if values and all(isinstance(text, str) for text in values):
                    pools[f"{module.__name__}.{name}"] = values
    return pools


def record_vocabularies() -> dict[str, tuple[str, ...]]:
    """The closed vocabularies that the ledger and vendor tables store as values, from the schema's CHECK lists."""
    return {
        f"{table}.{column}": values
        for (table, column), values in schema_check_lists().items()
        if table.startswith(("erp.", "vendor."))
    }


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
                command = [sys.executable, "-c", WRITE_FOUNDATIONS, str(SEED), str(directory / "world")]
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
            ("erp.bank_account_change_records", "status"): vocab.CHANGE_RECORD_STATUSES,
            ("erp.purchase_orders", "status"): vocab.PO_STATUSES,
            ("erp.goods_receipts", "receipt_kind"): vocab.RECEIPT_KINDS,
            ("erp.scheduled_deliveries", "status"): vocab.SCHEDULED_DELIVERY_STATUSES,
            ("erp.invoices", "status"): vocab.INVOICE_STATUSES,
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

    def test_every_posted_invoice_is_recorded_on_the_shipment_it_bills(self) -> None:
        """vendor.shipments.invoice_number names the invoice that billed the delivery; an unbilled one is null."""
        invoices = {row["invoice_id"]: row for row in self.tables["erp.invoices"]}
        vendors = {row["vendor_id"]: row["vendor_code"] for row in self.tables["erp.vendors"]}
        billed: dict[str, tuple[str, str]] = {}
        for line in self.tables["erp.invoice_lines"]:
            invoice = invoices[line["invoice_id"]]
            # A background invoice bills one delivery: each of its goods lines names it (contract 11.6).
            self.assertEqual(len(line["delivery_note_numbers"]), 1 if line["line_kind"] == "goods" else 0)
            for note in line["delivery_note_numbers"]:
                billed[note] = (vendors[invoice["vendor_id"]], invoice["vendor_invoice_number"])
        self.assertTrue(billed)
        shipments = self.tables["vendor.shipments"]
        for shipment in shipments:
            note = shipment["delivery_note_number"]
            with self.subTest(note=note):
                if note in billed:
                    self.assertEqual((shipment["vendor_code"], shipment["invoice_number"]), billed[note])
                else:
                    self.assertIsNone(shipment["invoice_number"])
        self.assertTrue(any(shipment["invoice_number"] is None for shipment in shipments))

    def test_every_vendor_sells_one_service_item_that_only_its_main_schedule_prices(self) -> None:
        corpus = self.world.corpus
        items = {row["item_id"]: row for row in self.tables["erp.items"]}
        services = {row["item_number"] for row in self.tables["erp.items"] if row["base_uom"] in vocab.SERVICE_UNITS}
        self.assertEqual(len(services), 40)
        self.assertEqual(
            {row["product_group"] for row in items.values() if row["item_number"] in services}, {"Services"}
        )
        for profile, plan in zip(self.world.profiles, self.world.plans, strict=True):
            with self.subTest(vendor=profile.vendor_code):
                [service] = profile.services
                self.assertEqual(plan.services, profile.services)
                self.assertNotIn(service, plan.catalog)
                self.assertTrue(service.is_service and not any(item.is_service for item in plan.catalog))
                self.assertEqual(plan.schedule_of_item(service).letter, "B")
                self.assertIn(service.item_number, services)
                code = profile.vendor_code
                self.assertFalse(corpus.statements(code, Term("tiers", service.item_number)))
                self.assertFalse(corpus.statements(code, Term("pack", service.item_number)))
                # Before the first amendment of the history year, the schedule itself states the price.
                statement = corpus.term_in_force(code, Term("price", service.item_number), date(2024, 12, 15))
                self.assertIsNotNone(statement)
                assert statement is not None
                self.assertEqual(getattr(statement.value, "uom", None), "MO")
                tagged = corpus.sections_tagged(f"pricing:{service.item_number}", code)
                self.assertIn(statement.section, tagged)
        ordered = {items[row["item_id"]]["item_number"] for row in self.tables["erp.purchase_order_lines"]}
        converted = {items[row["item_id"]]["item_number"] for row in self.tables["erp.unit_conversions"]}
        self.assertFalse(services & (ordered | converted), "no background order or conversion touches a service")
        self.assertTrue(all(row["service_period_start"] is None for row in self.tables["erp.goods_receipts"]))
        self.assertTrue(all(row["service_period_start"] is None for row in self.tables["erp.purchase_order_lines"]))
        self.assertTrue(all(row["service_period_end"] is None for row in self.tables["erp.purchase_order_lines"]))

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
            self.assertGreater(successor["effective_from"], entry["effective_from"])
            chain: list[str] = []
            current: str | None = successor_id
            while current is not None:
                chain.append(current)
                current = registry[current]["superseded_by"]
            signed = [registry[name]["effective_from"] for name in chain if registry[name]["countersigned"]]
            self.assertEqual(entry["effective_to"], signed[0] if signed else None)
            self.assertEqual(documents[successor_id]["vendor_id"], documents[document_id]["vendor_id"])
        for start in registry:
            seen: set[str] = set()
            current = start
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

    def test_every_vendor_holds_one_price_correction_on_an_item_no_other_invoice_bills(self) -> None:
        """SPEC 3.1 and ruling D36: one credit memo per vendor, on the one overbilled line of a paid invoice."""
        vendors = {row["vendor_id"]: row["vendor_code"] for row in self.tables["erp.vendors"]}
        items = {row["item_id"]: row["item_number"] for row in self.tables["erp.items"]}
        order_lines = {row["po_line_id"]: row for row in self.tables["erp.purchase_order_lines"]}
        invoices = {
            (vendors[row["vendor_id"]], row["vendor_invoice_number"]): row for row in self.tables["erp.invoices"]
        }
        lines: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for line in self.tables["erp.invoice_lines"]:
            lines[line["invoice_id"]].append(line)
        payments: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in self.tables["erp.payment_history"]:
            payments[row["invoice_id"]].append(row)
        memos = self.tables["vendor.credit_memos"]
        self.assertEqual(sorted(memo["vendor_code"] for memo in memos), sorted(vendors.values()))
        corrected: dict[str, str] = {}
        for memo in memos:
            code = memo["vendor_code"]
            with self.subTest(vendor=code):
                self.assertEqual(memo["reason_code"], "price_correction")
                invoice = invoices[(code, memo["invoice_reference"])]
                self.assertLess(date.fromisoformat(invoice["invoice_date"]), CALENDAR.tasks_start)
                [payment] = payments[invoice["invoice_id"]]
                self.assertEqual(payment["amount_cents"] + memo["amount_cents"], invoice["total_cents"])
                self.assertGreaterEqual(memo["issued_on"], payment["paid_on"])
                [line] = lines[invoice["invoice_id"]]
                ordered = order_lines[line["po_line_id"]]["unit_price_cents"]
                excess = line["unit_price_cents"] - ordered
                self.assertEqual(excess * line["quantity"], memo["amount_cents"])
                # 1 to 8 percent of the order price, in whole cents (floor), at least one cent, and at most what
                # lifts the billed price to 2,000.00 USD (ruling D55).
                self.assertTrue(excess > 0 and 100 * excess <= 8 * ordered, (excess, ordered))
                self.assertTrue(ordered - 100 < 100 * excess or ordered + excess == PRICE_TOP_CENTS, (excess, ordered))
                self.assertLessEqual(line["unit_price_cents"], PRICE_TOP_CENTS)
                self.assertFalse(self.world.corpus.statements(code, Term("tiers", items[line["item_id"]])))
                corrected[line["item_id"]] = invoice["invoice_id"]
        # No other background invoice is corrected: every other line is billed at its order price.
        for invoice_id, billed in lines.items():
            for line in billed:
                if corrected.get(line["item_id"]) != invoice_id:
                    self.assertEqual(line["unit_price_cents"], order_lines[line["po_line_id"]]["unit_price_cents"])

    def test_every_background_amendment_cuts_the_prices_it_states(self) -> None:
        """Ruling D37: each price or tier table an amendment states lies at or below the text of its kind it changes."""
        corpus, cuts = self.world.corpus, 0
        for plan in self.world.plans:
            code = plan.party.vendor_code
            for amendment in plan.amendments:
                document = corpus.document_by_label(code, f"Amendment {amendment.number}").document_id
                day = amendment.effective_from
                compared_on = day - timedelta(days=1) if corpus.governs(document, day) else day
                for change in amendment.changes:
                    if not isinstance(change, ScheduleReplacement | ItemPriceChange):
                        continue
                    for row in change.rows:
                        if isinstance(row, PriceRow):
                            stated = [(Term("price", row.item.item_number), [(1, row.unit_price_cents)])]
                        elif isinstance(row, TierRow):
                            steps = [(tier.from_quantity, tier.unit_price_cents) for tier in row.table.tiers]
                            stated = [
                                (Term("tiers", item.item_number), steps) for item in plan.covered_items(row.table)
                            ]
                        else:
                            continue
                        for term, steps in stated:
                            before = corpus.term_in_force(code, term, compared_on)
                            assert before is not None, (code, amendment.number, term)
                            with self.subTest(vendor=code, amendment=amendment.number, term=term.key):
                                self.assertFalse(above_somewhere(steps, price_steps(before.value)))
                                cuts += steps != price_steps(before.value)
        self.assertGreater(cuts, 20)

    def test_every_draft_amendment_names_untiered_items_three_to_thirty_percent_below_their_price(self) -> None:
        """Ruling D37: a draft prices each item 3 to 30 percent below its price in force on its stated date."""
        corpus, rows = self.world.corpus, 0
        for plan in self.world.plans:
            code = plan.party.vendor_code
            for decoy in plan.decoys:
                if not isinstance(decoy, DraftAmendmentDecoy):
                    continue
                self.assertIsNone(decoy.replacement)
                text = corpus.document(corpus.document_by_label(code, f"Amendment {decoy.number}").document_id)
                for row in decoy.rows:
                    number, cents = row.item.item_number, row.unit_price_cents
                    with self.subTest(vendor=code, item=number):
                        self.assertFalse(corpus.statements(code, Term("tiers", number)))
                        statement = corpus.term_in_force(code, Term("price", number), decoy.stated_effective_from)
                        assert statement is not None and isinstance(statement.value, Price)
                        price = statement.value.unit_price_cents
                        self.assertTrue(70 * price <= 100 * cents <= 97 * price, (cents, price))
                        self.assertIn(money(cents), text.full_text)
                        rows += 1
        self.assertGreaterEqual(rows, 12)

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

    def test_no_value_of_the_ledger_or_the_vendor_records_holds_a_class_cue(self) -> None:
        # SPEC H3 and P49: the text values of the erp and vendor tables, never their column names; schema kb (the
        # contract corpus and the payables policy) is exempt. The item descriptions also name no count or container.
        scanned = 0
        for table, rows in sorted(self.tables.items()):
            if not table.startswith(("erp.", "vendor.")):
                continue
            for row in rows:
                for column, value in row.items():
                    if isinstance(value, str):
                        scanned += 1
                        self.assertEqual(cue_hits(value), [], f"{table}.{column} = {value!r}")
        self.assertGreater(scanned, 10_000)
        goods = [row["description"] for row in self.tables["erp.items"] if row["base_uom"] not in vocab.SERVICE_UNITS]
        self.assertGreaterEqual(len(goods), 40 * 8)
        self.assertEqual([text for text in goods if pack_words(text)], [])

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
        self.assertEqual(freight, {"included", "billable", "billable_below_order_value"})
        self.assertEqual(
            {type(decoy).__name__ for plan in self.world.plans for decoy in plan.decoys},
            {"DraftAmendmentDecoy", "PriceListDecoy"},
        )
        self.assertEqual(len(self.tables["vendor.personas"]), 40)

    def test_the_reference_search_tags_follow_the_stored_rule(self) -> None:
        corpus = self.world.corpus
        stored = {
            (entry["document_id"], entry["section_number"]): set(entry["groups"])
            for entry in self.corpus_manifest["search_tags"]["sections"]
        }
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
        self.assertIn("Price basis", {section.heading for section in tagged})
        # The replacement by reference lists rows by number only: it names no item and carries no tag at all, so the
        # item's search lands on the price basis, which a typed reference leads from to the replacement.
        by_reference = [
            section
            for amendment in plan.amendments
            if amendment.countersigned
            for change in amendment.changes
            if isinstance(change, ScheduleReplacement) and change.by_reference
            for section in corpus.sections
            if section.document_id == corpus.document_by_label(code, f"Amendment {amendment.number}").document_id
            and section.heading == f"Replacement of Schedule {change.schedule_letter}"
        ]
        self.assertTrue(by_reference)
        for section in by_reference:
            self.assertNotIn(section, tagged)
            self.assertEqual(stored.get((section.document_id, section.section_number), set()), set())
        # Every replacement section of every vendor, by reference or in full (decision D24 heads a whole-schedule
        # restatement "Replacement of Schedule X" in both forms), carries no topic tag and a pricing tag for exactly
        # the items whose number, description or part number its text names. That is the stored rule
        # (SEARCH_TAG_RULE), whichever amendment programs one vendor draws.
        items = {each.party.vendor_code: each.items for each in self.world.plans}
        kinds: collections.Counter[str] = collections.Counter()
        for section in corpus.sections:
            vendor = corpus.vendor_code_of(section.document_id)
            if vendor is None or not section.heading.startswith("Replacement of"):
                continue
            text = f"{section.heading}\n{section.body}"
            named = {
                f"pricing:{entry.item_number}"
                for entry in items[vendor]
                if any(
                    re.search(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])", text)
                    for phrase in (entry.item_number, entry.description, entry.vendor_part_number)
                )
            }
            with self.subTest(vendor=vendor, heading=section.heading):
                self.assertEqual(stored.get((section.document_id, section.section_number), set()), named)
            kinds["names its items" if named else "untagged"] += 1
        self.assertGreater(kinds["untagged"], 0, kinds)
        self.assertGreater(kinds["names its items"], 0, f"a background schedule is restated in full by name: {kinds}")
        reference = corpus.references_in(
            corpus.section_by_number(corpus.document_by_label(code, "Master Agreement").document_id, "4.2")
        )[0]
        self.assertEqual(corpus.reference(reference.reference_id), reference)
        self.assertEqual(len(corpus.sections_tagged("policy:receipts", None)), 1)
        self.assertEqual(corpus.policy_section("duplicates").heading, "Duplicates")

    @unittest.skipUnless((ASSIGNMENT_ROOT / "db" / "apply.py").is_file(), "db/apply.py does not exist yet")
    def test_every_stated_unit_price_lies_in_the_unit_price_range(self) -> None:
        """Ruling D55 on the foundations world, which also holds registered amendments of every kind."""
        kinds: collections.Counter[str] = collections.Counter()
        for plan in self.world.plans:
            for kind, cents in contract_prices(plan):
                with self.subTest(vendor=plan.party.vendor_code, kind=kind):
                    self.assertTrue(PRICE_FLOOR_CENTS <= cents <= PRICE_TOP_CENTS, cents)
                kinds[kind] += 1
        self.assertEqual(set(kinds), {"schedule row", "tier", "amendment row", "draft row", "price list row"})
        stated = [
            row["unit_price_cents"]
            for table in ("erp.purchase_order_lines", "erp.invoice_lines")
            for row in self.tables[table]
            if row["unit_price_cents"] is not None
        ]
        stated += [
            statement["unit_price_cents"]
            for decoy in self.corpus_manifest["decoys"]
            for statement in decoy["statements"]
        ]
        self.assertTrue(stated and all(PRICE_FLOOR_CENTS <= cents <= PRICE_TOP_CENTS for cents in stated))

    def test_no_text_of_the_foundations_needs_an_outside_fact(self) -> None:
        """Ruling D50 (SPEC 5.3 F4): no text a foundations world writes makes a term rest on a fact the world lacks.

        Every text value of every table is scanned (the corpus documents,
        sections and chunks, the ledger and the vendor records), with every
        name and text pool the generator composes from. The foundations world
        holds every amendment kind, both decoys and every freight and tax
        kind (test_the_foundations_cover_every_contract_feature).
        """
        hits = [
            (table, column, match.group(0))
            for table, rows in sorted(self.tables.items())
            for row in rows
            for column, value in row.items()
            if isinstance(value, str)
            for match in OUTSIDE_FACT_PATTERN.finditer(value)
        ]
        self.assertEqual(hits, [])
        pools = {**name_pools(), **text_pools()}
        found = {name: [text for text in texts if OUTSIDE_FACT_PATTERN.search(text)] for name, texts in pools.items()}
        self.assertEqual({name: texts for name, texts in found.items() if texts}, {})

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

    def test_a_draw_that_finds_no_unused_value_raises_a_world_draw_error(self) -> None:
        registry = IdentifierRegistry()
        registry.claim(PO_NUMBER, "PO-1")
        with self.assertRaisesRegex(WorldDrawError, "no unused po_number after 1000 draws from numbers"):
            registry.draw(PO_NUMBER, Stream(SEED, "numbers"), lambda stream: f"PO-{stream.randint(1, 1)}")
        # A class of its own, so that no handler of a ValueError (a class module's refusal) swallows it.
        self.assertEqual(WorldDrawError.__bases__, (Exception,))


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


class TextPoolTests(unittest.TestCase):
    """No pool that the generator draws text from holds a class cue (SPEC H3, P49).

    The pools are those of names.py and the identifier routines with every
    name and description they can compose, every free-text pool of the
    generator's modules (cover notes, clerk instructions, invoice-line
    descriptions, credit-memo reasons) and the closed vocabularies that the
    ledger and vendor tables store. No item description holds a word that
    reads as a pack factor or a container next to a pack unit (SPEC 3.4.2).
    """

    def test_the_cue_scan_finds_every_spelling_of_a_cue_and_nothing_else(self) -> None:
        self.assertEqual((len(CUE_CLASS_NAMES), len(CUE_EXCEPTION_CODES), len(CUE_VARIANT_IDS)), (12, 11, 42))
        found = {
            "Pipette tips 10 uL certified clean": ["clean"],
            "CLEAN": ["CLEAN"],
            "an early payment discount": ["early payment discount"],
            "Early-payment-discount": ["Early-payment-discount"],
            "missing or wrong purchase order reference": ["missing or wrong purchase order reference"],
            "the unit of measure": ["unit of measure"],
            "PO_REFERENCE and po-reference": ["PO_REFERENCE", "po-reference"],
            "Hex bolt M8 duplicate": ["duplicate"],
            "variant c04_a or C04 a": ["c04_a", "C04 a"],
            "class C11": ["C11"],
        }
        for text, cues in found.items():
            self.assertEqual(cue_hits(text), cues, text)
        for text in ("Floor cleaner 5 L citrus", "Holvamere Cleaning Supply", "duplicated", "Unclean", "M10", "C5"):
            self.assertEqual(cue_hits(text), [], text)

    def test_no_pool_holds_a_class_cue(self) -> None:
        discovered = text_pools()
        for suffix in ("_NOTES", "_INSTRUCTIONS", "_DESCRIPTIONS", "_REASONS"):
            self.assertTrue(any(name.endswith(suffix) for name in discovered), suffix)
        pools = {**name_pools(), **discovered, **record_vocabularies()}
        for pool, values in sorted(pools.items()):
            with self.subTest(pool=pool):
                self.assertTrue(values)
                self.assertTrue(all(text.isascii() for text in values))
                self.assertEqual([text for text in values if cue_hits(text)], [])

    def test_no_item_description_names_a_count_or_a_container(self) -> None:
        self.assertEqual(pack_words("Disinfectant wipes 100 count eco label"), ["count"])
        self.assertEqual(pack_words("Corrugated box 400 x 300 x 200 mm heavy duty"), ["box"])
        self.assertEqual(pack_words("Paper towel rolls 2 ply, billed in PK"), ["rolls", "ply", "PK"])
        self.assertEqual(pack_words("Packing tape 48 mm brown"), [])
        # A weight next to a bag (BG) of a weighed item, or a length in meters next to a roll (RL) of a measured
        # one, reads as the pack's factor just as a count does (names.py: KG sizes are forms, M sizes are no lengths).
        measures = {
            "KG": re.compile(r"\d\s*(?:k?g|t|lb)\b", re.IGNORECASE),
            "M": re.compile(r"\d\s*m\b", re.IGNORECASE),
        }
        for text in ("Bentonite 25 kg", "Salt 1 t", "Clay 50 lb", "Pellets 500g"):
            self.assertIsNotNone(measures["KG"].search(text), text)
        self.assertIsNotNone(measures["M"].search("Garden hose 25 m"))
        for text in ("Tube 6 mm", "Cable 2.5 mm2", "Cat6", "fine powder", "anhydrous"):
            self.assertIsNone(measures["KG"].search(text) or measures["M"].search(text), text)
        self.assertLessEqual({"KG", "M"}, {group.base_uom for group in PRODUCT_GROUPS})
        for group in PRODUCT_GROUPS:
            sizes = tuple(size for kind in group.kinds for size in kind.sizes)
            parts = (group.name, *(kind.name for kind in group.kinds), *sizes, *group.grades, *group.descriptions())
            with self.subTest(group=group.name):
                self.assertEqual([text for text in parts if pack_words(text)], [])
                measure = measures.get(group.base_uom)
                if measure is not None:
                    self.assertEqual([text for text in (*sizes, *group.descriptions()) if measure.search(text)], [])
        self.assertEqual([text for text in (*SERVICE_KINDS, *service_descriptions()) if pack_words(text)], [])

    def test_the_composed_names_and_descriptions_of_several_worlds_hold_no_cue(self) -> None:
        pools = {group.name: frozenset(group.descriptions()) for group in PRODUCT_GROUPS}
        pools[SERVICE_GROUP] = frozenset(service_descriptions())
        for seed in PROFILE_SEEDS:
            for two_groups in (frozenset(), frozenset(range(VENDOR_SLOTS))):
                numbers = IdentifierRegistry()
                banks = draw_banks(seed, numbers)
                profiles = draw_vendor_profiles(seed, numbers, banks, CALENDAR, two_groups)
                items = [item for profile in profiles for item in (*profile.catalog, *profile.services)]
                descriptions = [item.description for item in items]
                texts = [*descriptions, *(item.vendor_part_number for item in items)]
                texts += [bank.name for bank in banks] + [bank.routing_number for bank in banks]
                for profile in profiles:
                    texts += [profile.name, profile.agreement_number, profile.invoice_style.make(Stream(seed, "probe"))]
                    texts += [account.account_number for account in profile.accounts]
                with self.subTest(seed=seed, second_groups=len(two_groups)):
                    self.assertEqual(len(set(descriptions)), len(descriptions))
                    self.assertEqual([text for text in texts if cue_hits(text)], [])
                    self.assertEqual([item for item in items if item.description not in pools[item.product_group]], [])
                    self.assertEqual([text for text in descriptions if pack_words(text)], [])


class DescriptionDrawTests(unittest.TestCase):
    """Item descriptions are drawn totally, so a world never runs out of them.

    Each vendor walks the descriptions of a group in an order drawn from its
    own stream (ids.DrawOrder) and skips those that another item holds; a draw
    fails, with WorldDrawError, only when every description of the group is
    taken, and no group can be exhausted by 40 vendors.
    """

    def test_a_draw_order_is_a_uniform_permutation_fixed_by_its_stream_path(self) -> None:
        values = tuple(f"value {index}" for index in range(50))
        first = list(DrawOrder("the test values", values, Stream(SEED, "order/a")))
        self.assertEqual(sorted(first), sorted(values))
        self.assertNotEqual(first, list(values))
        self.assertEqual(first, list(DrawOrder("the test values", values, Stream(SEED, "order/a"))))
        self.assertNotEqual(first, list(DrawOrder("the test values", values, Stream(SEED, "order/b"))))
        self.assertEqual(len(DrawOrder("the test values", values, Stream(SEED, "order/a"))), 50)
        letters = ("a", "b", "c", "d")
        orders = [list(DrawOrder("four letters", letters, Stream(SEED, f"order/{index}"))) for index in range(2000)]
        for position in (0, 3):
            counts = collections.Counter(order[position] for order in orders)
            self.assertEqual(set(counts), set(letters))
            self.assertTrue(all(400 <= count <= 600 for count in counts.values()), (position, counts))
        with self.assertRaisesRegex(ValueError, "list a value twice"):
            DrawOrder("the repeated values", ("x", "y", "x"), Stream(SEED, "order/c"))

    def test_a_draw_skips_taken_values_and_fails_only_when_its_pool_is_exhausted(self) -> None:
        values = tuple(f"description {index:05d}" for index in range(20_000))
        registry = IdentifierRegistry()
        free = values[12_345]
        for value in values:
            if value != free:
                registry.claim(ITEM_DESCRIPTION, value)
        order = DrawOrder("the test descriptions", values, Stream(SEED, "vendor/V001/catalog/descriptions/0"))
        self.assertEqual(draw_description(order, registry), free)
        message = "no unused item_description is left: all 20000 of the test descriptions are taken"
        with self.assertRaisesRegex(WorldDrawError, message):
            draw_description(order, registry)
        with self.assertRaisesRegex(WorldDrawError, message):
            draw_description(DrawOrder("the test descriptions", values, Stream(SEED, "vendor/V002")), registry)

    def test_each_vendor_walks_descriptions_in_an_order_drawn_from_its_own_streams(self) -> None:
        with (
            mock.patch("evals.world.foundations.description_order", wraps=description_order) as goods,
            mock.patch(
                "evals.world.foundations.service_description_order", wraps=service_description_order
            ) as services,
        ):
            numbers = IdentifierRegistry()
            profiles = draw_vendor_profiles(SEED, numbers, draw_banks(SEED, numbers), CALENDAR, frozenset({0, 5}))
        expected_goods = [
            (SEED, f"vendor/{profile.vendor_code}/catalog/descriptions/{rank}", group)
            for profile in profiles
            for rank, group in enumerate(profile.groups)
        ]
        found_goods = [
            (call.args[1].master_seed, call.args[1].path, call.args[0].name) for call in goods.call_args_list
        ]
        self.assertEqual(found_goods, expected_goods)
        self.assertTrue(any(len(profile.groups) == 2 for profile in profiles))
        expected_services = [(SEED, f"vendor/{profile.vendor_code}/services/descriptions") for profile in profiles]
        found_services = [(call.args[0].master_seed, call.args[0].path) for call in services.call_args_list]
        self.assertEqual(found_services, expected_services)

    def test_two_worlds_share_few_goods_descriptions(self) -> None:
        drawn = []
        for seed in (SEED, OTHER_SEED):
            numbers = IdentifierRegistry()
            profiles = draw_vendor_profiles(seed, numbers, draw_banks(seed, numbers), CALENDAR, frozenset())
            drawn.append({item.description for profile in profiles for item in profile.catalog})
        first, second = drawn
        shared = len(first & second)
        self.assertLess(10 * shared, 3 * min(len(first), len(second)), f"{shared} of {len(first)} and {len(second)}")

    def test_a_forced_tiny_group_exhausts_with_a_world_draw_error(self) -> None:
        tiny = ProductGroup(
            "Laboratory consumables",
            "EA",
            ("Lab Supply",),
            (ItemKind("Pipette tips", ("10 uL", "200 uL")),),
            ("sterile",),
        )
        numbers = IdentifierRegistry()
        banks = draw_banks(SEED, numbers)
        message = "all 2 of the item descriptions of product group Laboratory consumables are taken"
        with (
            mock.patch("evals.world.foundations.product_group", return_value=tiny),
            self.assertRaisesRegex(WorldDrawError, message),
        ):
            draw_vendor_profiles(SEED, numbers, banks, CALENDAR, slots=1)
        self.assertTrue(all(numbers.is_used(ITEM_DESCRIPTION, text) for text in tiny.descriptions()))

    def test_every_group_holds_more_descriptions_than_forty_vendors_can_take(self) -> None:
        # A group is the main group of 40 / 10 = 4 vendors (dealt evenly) and the second group of at most the other
        # 36; a main catalog holds at most 12 items and a second one at most 6.
        mains = VENDOR_SLOTS // len(PRODUCT_GROUPS)
        most = mains * 12 + (VENDOR_SLOTS - mains) * 6
        self.assertEqual(most, 264)
        for group in PRODUCT_GROUPS:
            descriptions = group.descriptions()
            kinds = [kind.name for kind in group.kinds]
            with self.subTest(group=group.name):
                self.assertEqual(len(set(descriptions)), len(descriptions))
                self.assertGreater(len(descriptions), most)
                # The kind comes first, and no kind's name starts another's: the description's start names its kind.
                starts = [[kind for kind in kinds if text.startswith(f"{kind} ")] for text in descriptions]
                self.assertTrue(all(len(found) == 1 for found in starts))
        services = service_descriptions()
        self.assertEqual(len(set(services)), len(services))
        self.assertGreaterEqual(len(services), 3 * VENDOR_SLOTS * SERVICES_PER_VENDOR)

    def test_two_thousand_worlds_draw_every_catalog_in_range_without_a_failure(self) -> None:
        # Every slot sells a second group, the highest demand on the descriptions.
        pools = {group.name: frozenset(group.descriptions()) for group in PRODUCT_GROUPS}
        every_slot = frozenset(range(VENDOR_SLOTS))
        main_sizes: collections.Counter[int] = collections.Counter()
        second_sizes: collections.Counter[int] = collections.Counter()
        demand: collections.Counter[str] = collections.Counter()
        problems: list[tuple[int, str]] = []
        for seed in PROFILE_SWEEP:
            numbers = IdentifierRegistry()
            profiles = draw_vendor_profiles(seed, numbers, draw_banks(seed, numbers), CALENDAR, every_slot)
            if set(collections.Counter(profile.groups[0] for profile in profiles).values()) != {4}:
                problems.append((seed, "main groups not dealt evenly"))
            drawn: collections.Counter[str] = collections.Counter()
            for profile in profiles:
                main, second = profile.groups
                groups = [item.product_group for item in profile.catalog]
                count = groups.count(main)
                if groups != [main] * count + [second] * (len(groups) - count):
                    problems.append((seed, f"{profile.vendor_code}: catalog not main group first, then second"))
                if any(item.description not in pools[item.product_group] for item in profile.catalog):
                    problems.append((seed, f"{profile.vendor_code}: a description outside its group"))
                main_sizes[count] += 1
                second_sizes[len(groups) - count] += 1
                drawn.update(groups)
            descriptions = [item.description for profile in profiles for item in profile.catalog]
            if len(set(descriptions)) != len(descriptions):
                problems.append((seed, "a description held twice"))
            for name, taken in drawn.items():
                demand[name] = max(demand[name], taken)
        self.assertEqual(problems, [])
        self.assertEqual(sorted(main_sizes), [8, 9, 10, 11, 12])
        self.assertEqual(sorted(second_sizes), [4, 5, 6])
        for group in PRODUCT_GROUPS:
            self.assertGreaterEqual(len(group.descriptions()), 3 * demand[group.name], group.name)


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
                "paid",
            )
        with self.assertRaises(ValueError):
            InvoiceLine(identifier, identifier, 1, "goods", None, None, (), "x", 2, "EA", 50, 100)
        # erp.invoice_lines.delivery_note_numbers (contract 11.6): each number once, none blank, none on a charge.
        goods_line = (identifier, identifier, 1, "goods", None, identifier)
        listed = InvoiceLine(*goods_line, ("DN-2", "DN-1"), "x", 2, "EA", 50, 100)
        self.assertEqual(listed.to_row()["delivery_note_numbers"], ["DN-2", "DN-1"])
        for notes, message in (
            (("DN-1", "DN-1"), "each delivery note once"),
            (("DN-1", " "), "not blank"),
            (["DN-1"], "a tuple"),
        ):
            with self.subTest(notes=notes), self.assertRaisesRegex(ValueError, message):
                InvoiceLine(*goods_line, notes, "x", 2, "EA", 50, 100)  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "a freight or tax line names no delivery note"):
            InvoiceLine(identifier, identifier, 2, "freight", None, None, ("DN-1",), "Freight", None, None, None, 100)
        with self.assertRaises(ValueError):
            RegistryEntry(identifier, True, date(2025, 1, 2), date(2025, 1, 2), None)
        day = date(2026, 3, 1)
        with self.assertRaisesRegex(ValueError, "both ends or neither"):
            GoodsReceipt(identifier, identifier, day, "DN-1", "delivery", False, service_period_start=day)
        with self.assertRaisesRegex(ValueError, "ends on or after its start"):
            GoodsReceipt(identifier, identifier, day, "DN-1", "delivery", False, day, day - timedelta(days=1))
        with self.assertRaisesRegex(ValueError, "only a delivery confirms a service period"):
            GoodsReceipt(identifier, identifier, day, "DN-1", "return", False, day, day)
        confirmation = GoodsReceipt(identifier, identifier, day, "DN-1", "delivery", False, day, day)
        self.assertEqual(
            (confirmation.service_period, confirmation.to_row()["service_period_end"]), ((day, day), "2026-03-01")
        )
        # A purchase-order line states the service period it orders with both ends or neither (SPEC 3.4.3, P51).
        ordered = (identifier, identifier, 1, identifier, 12, "MO", 45_000, False)
        with self.assertRaisesRegex(ValueError, "both ends or neither"):
            PurchaseOrderLine(*ordered, service_period_end=day)
        with self.assertRaisesRegex(ValueError, "ends on or after its start"):
            PurchaseOrderLine(*ordered, day, day - timedelta(days=1))
        term = PurchaseOrderLine(*ordered, day, date(2027, 2, 28))
        row = term.to_row()
        self.assertEqual(
            (term.service_period, row["service_period_start"], row["service_period_end"]),
            ((day, date(2027, 2, 28)), "2026-03-01", "2027-02-28"),
        )
        goods = PurchaseOrderLine(identifier, identifier, 1, identifier, 10, "EA", 250, True)
        self.assertEqual((goods.service_period, goods.to_row()["service_period_start"]), (None, None))
        with self.assertRaisesRegex(ValueError, "not blank"):
            Shipment(identifier, "V001", "PO-1", "DN-1", day, " ")
        self.assertEqual(Shipment(identifier, "V001", "PO-1", "DN-1", day).to_row()["invoice_number"], None)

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
        received = ledger.add_goods_receipt(
            order,
            received_on=date(2025, 1, 3),
            delivery_note_number="DN-10000001",
            lines=[ReceivedLine(order.lines[0], 10, "EA")],
        )
        ledger.add_goods_receipt(
            order,
            received_on=date(2025, 1, 4),
            delivery_note_number="DN-10000002",
            lines=[ReceivedLine(order.lines[0], -1, "EA")],
            receipt_kind="return",
        )
        other = ledger.add_purchase_order(
            vendor,
            "PO-10000002",
            ordered_on=date(2025, 1, 1),
            status="closed",
            contract_reference=None,
            lines=[OrderLine(item, 5, "EA", 250)],
        )
        ledger.add_goods_receipt(
            other,
            received_on=date(2025, 1, 3),
            delivery_note_number="DN-10000003",
            lines=[ReceivedLine(other.lines[0], 5, "EA")],
        )
        # A posted line names deliveries of its own order line only (contract 11.6): no unknown note, no return,
        # no delivery of the same item on another order line.
        for notes, message in (
            (("DN-19999999",), "DN-19999999, which is no delivery of this ledger"),
            (("DN-10000002",), "DN-10000002, which is no delivery of this ledger"),
            (("DN-10000001", "DN-10000003"), "DN-10000003 does not count the order line its invoice line bills"),
        ):
            with self.subTest(notes=notes), self.assertRaisesRegex(ValueError, message):
                ledger.add_invoice(
                    vendor,
                    "INV-000009",
                    invoice_date=date(2025, 1, 5),
                    due_date=date(2025, 2, 4),
                    po_number_as_billed=None,
                    lines=[BilledLine.goods(item, 10, "EA", 250, po_line=order.lines[0], delivery_note_numbers=notes)],
                    discount_cents=0,
                    posted_on=date(2025, 1, 6),
                )
        lines = [
            BilledLine.goods(
                item,
                10,
                "EA",
                250,
                po_line=order.lines[0],
                delivery_note_numbers=(received.receipt.delivery_note_number,),
            ),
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
        self.assertEqual([row.to_row()["delivery_note_numbers"] for row in invoice.lines], [["DN-10000001"], []])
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


# The database refuses what the model refuses: service periods and shipment invoices ------


def _probe_id(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"a4-schema-probe/{name}"))


class SchemaCheckLiveTests(unittest.TestCase):
    """The CHECK constraints of the service periods and of vendor.shipments.invoice_number, live.

    A fresh database (db/apply.py fresh: bootstrap, schema files, grants, no
    world) takes a few parent rows, then each probe row in a transaction of
    its own: a row that breaks a rule must fail with SQLSTATE 23514
    (check_violation), and each control row must be stored. The rules are
    those the row model repeats in __post_init__: a service period, on a
    purchase-order line, a goods receipt or an invoice line, has both ends or
    neither and ends on or after its start; only a delivery receipt (a service
    confirmation) and only an item line state one; a shipment's invoice number
    is null or not empty (test-set specification 3.4.3, P51, and 6.9). The
    database is dropped afterwards.
    """

    def test_the_new_check_constraints_refuse_what_the_model_refuses(self) -> None:
        url = os.environ.get(DATABASE_VARIABLE)
        required = os.environ.get(REQUIRE_DATABASE) == "1"
        if not url or importlib.util.find_spec("psycopg") is None:
            if required:
                self.fail(f"{REQUIRE_DATABASE}=1 but {DATABASE_VARIABLE} or psycopg is missing")
            self.skipTest(f"{DATABASE_VARIABLE} is not set or psycopg is not installed")
        import psycopg

        from db import apply

        database = apply.fresh(url)
        try:
            with apply.connect(database.url) as conn:
                self.probe(conn, psycopg.errors.CheckViolation)
        finally:
            apply.drop_database(url, database.name)

    def probe(self, conn: Any, refused: type[Exception]) -> None:
        vendor, item, order, invoice = (_probe_id(name) for name in ("vendor", "item", "order", "invoice"))
        start, end = date(2026, 2, 1), date(2026, 2, 28)
        parents: tuple[tuple[str, tuple[object, ...]], ...] = (
            ("INSERT INTO erp.vendors VALUES (%s, 'V001', 'Testvane Services', 'active')", (vendor,)),
            (
                "INSERT INTO erp.items VALUES (%s, '1000001', 'Calibration service, per month', 'MO', 'Services')",
                (item,),
            ),
            ("INSERT INTO erp.purchase_orders VALUES (%s, 'PO-1', %s, 'open', %s, NULL)", (order, vendor, start)),
            (
                "INSERT INTO erp.invoices VALUES (%s, %s, 'INV-1', %s, %s, 'PO-1', 'USD', 1000, 0, 1000, %s, 'paid')",
                (invoice, vendor, end, end + timedelta(days=30), end),
            ),
        )
        for statement, parameters in parents:
            conn.execute(statement, parameters)
        receipt = (
            "INSERT INTO erp.goods_receipts (receipt_id, po_id, received_on, delivery_note_number, receipt_kind,"
            " delivered_in_full, service_period_start, service_period_end) VALUES (%s, %s, %s, %s, %s, false, %s, %s)"
        )
        line = (
            "INSERT INTO erp.invoice_lines (invoice_line_id, invoice_id, line_no, line_kind, item_id, description,"
            " quantity, uom, unit_price_cents, amount_cents, service_period_start, service_period_end)"
            " VALUES (%s, %s, %s, %s, %s, 'Calibration service, per month', %s, %s, %s, %s, %s, %s)"
        )
        shipment = (
            "INSERT INTO vendor.shipments (shipment_id, vendor_code, buyer_po_number, delivery_note_number,"
            " shipped_on, invoice_number) VALUES (%s, 'V001', 'PO-1', %s, %s, %s)"
        )
        order_line = (
            "INSERT INTO erp.purchase_order_lines (po_line_id, po_id, line_no, item_id, quantity, uom,"
            " unit_price_cents, closed_for_receiving, service_period_start, service_period_end)"
            " VALUES (%s, %s, %s, %s, 12, 'MO', 1000, false, %s, %s)"
        )
        order_lines = (
            ("service order line", start, date(2027, 1, 31), True),
            ("order line without a period", None, None, True),
            ("period start only", start, None, False),
            ("period end only", None, end, False),
            ("period ends before it starts", end, start, False),
        )
        receipts = (
            ("service confirmation", "delivery", start, end, True),
            ("delivery without a period", "delivery", None, None, True),
            ("return without a period", "return", None, None, True),
            ("period start only", "delivery", start, None, False),
            ("period end only", "delivery", None, end, False),
            ("period ends before it starts", "delivery", end, start, False),
            ("period on a return", "return", start, end, False),
        )
        lines = (
            ("service line", "goods", item, 1, "MO", start, end, True),
            ("item line without a period", "goods", item, 1, "MO", None, None, True),
            ("period start only", "goods", item, 1, "MO", start, None, False),
            ("period ends before it starts", "goods", item, 1, "MO", end, start, False),
            ("period on a freight line", "freight", None, None, None, start, end, False),
        )
        shipments = (("unbilled", None, True), ("billed", "INV-1", True), ("empty invoice number", "", False))
        probes: list[tuple[str, str, tuple[object, ...], bool]] = []
        for index, (label, kind, first, last, accepted) in enumerate(receipts):
            received = (_probe_id(f"receipt/{index}"), order, end, f"DN-{9100 + index}", kind, first, last)
            probes.append((f"goods receipt: {label}", receipt, received, accepted))
        for index, (label, kind, item_id, quantity, uom, first, last, accepted) in enumerate(lines, start=1):
            price = None if quantity is None else 1000
            billed = (_probe_id(f"line/{index}"), invoice, index, kind, item_id, quantity, uom, price, 1000)
            probes.append((f"invoice line: {label}", line, (*billed, first, last), accepted))
        for index, (label, number, accepted) in enumerate(shipments):
            shipped = (_probe_id(f"shipment/{index}"), f"DN-{9200 + index}", start, number)
            probes.append((f"shipment: {label}", shipment, shipped, accepted))
        for index, (label, first, last, accepted) in enumerate(order_lines, start=1):
            ordered = (_probe_id(f"order-line/{index}"), order, index, item, first, last)
            probes.append((f"purchase-order line: {label}", order_line, ordered, accepted))
        for label, statement, row, accepted in probes:
            with self.subTest(probe=label):
                if accepted:
                    with conn.transaction():
                        conn.execute(statement, row)
                else:
                    with self.assertRaises(refused), conn.transaction():
                        conn.execute(statement, row)
        stored = conn.execute(
            "SELECT (SELECT count(*) FROM erp.goods_receipts), (SELECT count(*) FROM erp.invoice_lines),"
            " (SELECT count(*) FROM vendor.shipments), (SELECT count(*) FROM erp.purchase_order_lines)"
        ).fetchone()
        self.assertEqual(tuple(stored), (3, 2, 2, 2))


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
        # The unsigned Amendment 2 restates Schedule B, so the registry names it as Amendment 1's successor; it
        # never governs, so Amendment 1 is superseded on no date (specification 3.4.3, version 3).
        self.assertEqual(self.corpus.registry[first].superseded_by, unsigned)
        self.assertIsNone(self.corpus.registry[first].effective_to)
        self.assertTrue(self.corpus.governs(first, date(2026, 7, 1)))
        self.assertFalse(self.corpus.superseded(first, date(2026, 7, 1)))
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
        self.assertIn(("Price List 2025", "List prices"), tagged)
        self.assertNotIn(("Amendment 1", "Replacement of Schedule B"), tagged)
        topics = {
            (self.corpus.document(s.document_id).label, s.heading)
            for s in self.corpus.sections_tagged("payment_terms", "V001")
        }
        self.assertEqual(topics, {("Master Agreement", "Payment terms"), ("Amendment 3", "Payment terms")})
        self.assertTrue(self.corpus.is_decoy(self.label("Price List 2025")))
        self.assertTrue(self.corpus.is_decoy(self.label("Amendment 9")))
        self.assertNotIn(self.label("Amendment 9"), self.corpus.registry)
        self.assertEqual(self.corpus.policy_section("receipts").heading, "Receipts and receiving status")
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


# Coordinator rulings D36 (credit memos) and D37 (amendment prices) ------------------


def priced_plan(
    amendments: tuple[AmendmentPlan, ...] = (),
    decoys: tuple[DraftAmendmentDecoy, ...] = (),
    tier_table: TierTable | None = None,
) -> ContractPlan:
    """A one-schedule contract of ITEM_A (10.00 USD) and ITEM_B (5.00 USD), maybe with an item tier table of ITEM_A."""
    party = ContractParty(
        entity_uuid(world_namespace(SEED), "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-100001"
    )
    rows: tuple[PriceRow | TierRow, ...] = (PriceRow(ITEM_A, 1000), PriceRow(ITEM_B, 500))
    if tier_table is not None:
        rows = (*rows, TierRow(tier_table))
    schedule = SchedulePlan("B", date(2024, 1, 1), rows)
    agreement = AgreementTerms(
        date(2024, 1, 1), "as_amended", PaymentTerms(30), FreightTerms("included"), TaxTerms("exempt")
    )
    return ContractPlan(party, (ITEM_A, ITEM_B), agreement, (schedule,), amendments, decoys)


def item_price_change(number: int, day: date, countersigned: bool, cents: int) -> AmendmentPlan:
    """An amendment that replaces ITEM_A's line of Schedule B with a new price."""
    return AmendmentPlan(number, day, countersigned, (ItemPriceChange("B", (PriceRow(ITEM_A, cents),)),))


class AmendmentPriceTests(unittest.TestCase):
    """Ruling D37 on hand-built contracts: the draft pricing pass and the world check's comparison."""

    def test_a_draft_price_lies_three_to_thirty_percent_below_and_avoids_registered_prices(self) -> None:
        self.assertEqual(_draft_price(1000, 2000, ()), 970)
        self.assertEqual(_draft_price(1000, 100, ()), 700)
        self.assertEqual(_draft_price(1001, 0, ()), 701)
        self.assertEqual(_draft_price(1000, 800, {800}), 799)
        self.assertEqual(_draft_price(1000, 800, {800, 799}), 801)
        with self.assertRaises(ValueError):
            _draft_price(1000, 800, set(range(700, 971)))
        with self.assertRaises(ValueError):
            _draft_price(1, 1, ())

    def test_a_raise_is_judged_on_the_stated_date_or_against_the_text_a_governing_amendment_replaced(self) -> None:
        cases = (
            ("countersigned raise", item_price_change(1, date(2025, 3, 1), True, 1100), "2025-02-28"),
            ("unsigned raise", item_price_change(1, date(2025, 3, 1), False, 1100), "2025-03-01"),
            ("countersigned cut", item_price_change(1, date(2025, 3, 1), True, 900), None),
        )
        for label, amendment, day in cases:
            plan = priced_plan((amendment,))
            corpus = build(plan)
            problems = price_raise_problems(corpus, [plan])
            with self.subTest(case=label):
                if day is None:
                    self.assertEqual(problems, [])
                else:
                    self.assertEqual(len(problems), 1, problems)
                    self.assertIn("V001: Amendment 1 states for item 1000001 a price above", problems[0])
                    self.assertIn(f"on {day}", problems[0])
                    exempt = {corpus.document_by_label("V001", "Amendment 1").document_id}
                    self.assertEqual(price_raise_problems(corpus, [plan], exempt), [])

    def test_a_tier_table_or_a_flat_price_above_a_governing_tier_table_is_a_raise(self) -> None:
        table = TierTable("item", ITEM_A.item_number, "EA", (Tier(1, 1000), Tier(100, 800)), *self.rules())
        lower = replace(table, tiers=(Tier(1, 950), Tier(100, 760)))
        deeper = replace(table, tiers=(Tier(1, 950), Tier(100, 820)))
        cases = (
            (
                "tier table cut",
                ScheduleReplacement("B", (PriceRow(ITEM_A, 950), PriceRow(ITEM_B, 500), TierRow(lower)), False),
                0,
            ),
            (
                "tier table raised at one quantity",
                ScheduleReplacement("B", (PriceRow(ITEM_A, 950), PriceRow(ITEM_B, 500), TierRow(deeper)), False),
                1,
            ),
            ("flat price above the deeper tier", ItemPriceChange("B", (PriceRow(ITEM_A, 900),)), 1),
        )
        for label, change, raised in cases:
            plan = priced_plan((AmendmentPlan(1, date(2025, 3, 1), True, (change,)),), tier_table=table)
            with self.subTest(case=label):
                self.assertEqual(len(price_raise_problems(build(plan), [plan])), raised)

    @staticmethod
    def rules() -> tuple[str, str, str]:
        return PERIODS[0], PRICING_RULES[0], COUNTING_RULES[0]

    def test_a_draft_is_priced_against_the_price_an_amendment_set_before_its_stated_date(self) -> None:
        lowered = item_price_change(1, date(2025, 3, 1), True, 700)
        late = DraftAmendmentDecoy(2, date(2025, 6, 1), (PriceRow(ITEM_A, 900),), False)
        early = DraftAmendmentDecoy(3, date(2025, 2, 1), (PriceRow(ITEM_A, 880),), True)
        plan = priced_plan((lowered,), (late, early))
        drawn = price_raise_problems(build(plan), [plan])
        self.assertEqual(len(drawn), 2, drawn)
        self.assertIn("the unregistered draft Amendment 2 states for item 1000001 a price above", drawn[0])
        self.assertIn("not 3 to 30 percent below its price in force of 700 cents", drawn[1])
        [priced] = price_draft_decoys(SEED, CONSTANTS, CALENDAR, (plan,))
        rows = {decoy.number: decoy.rows for decoy in priced.decoys if isinstance(decoy, DraftAmendmentDecoy)}
        # The drawn cut (900 of 1,000) kept on the lowered price: 630 of 700; the early draft keeps its price.
        self.assertEqual(rows, {2: (PriceRow(ITEM_A, 630),), 3: (PriceRow(ITEM_A, 880),)})
        self.assertEqual(price_raise_problems(build(priced), [priced]), [])
        self.assertEqual(price_draft_decoys(SEED, CONSTANTS, CALENDAR, (priced,)), (priced,))

    def test_a_draft_moves_off_a_tiered_item_and_off_registered_prices(self) -> None:
        table = TierTable("item", ITEM_A.item_number, "EA", (Tier(1, 1000), Tier(100, 800)), *self.rules())
        draft = DraftAmendmentDecoy(3, date(2025, 6, 1), (PriceRow(ITEM_A, 900),), False)
        plan = priced_plan((), (draft,), tier_table=table)
        [priced] = price_draft_decoys(SEED, CONSTANTS, CALENDAR, (plan,))
        [moved] = [decoy for decoy in priced.decoys if isinstance(decoy, DraftAmendmentDecoy)]
        # ITEM_B (5.00 USD) takes the drawn ratio: 450 cents.
        self.assertEqual(moved.rows, (PriceRow(ITEM_B, 450),))
        self.assertEqual(price_raise_problems(build(priced), [priced]), [])
        # A drawn price inside the range that a registered document states moves to the nearest free cent, the
        # lower one first: the unsigned Amendment 2 states 800 cents.
        governing = item_price_change(1, date(2025, 3, 1), True, 900)
        unsigned = item_price_change(2, date(2025, 9, 1), False, 800)
        plan = priced_plan((governing, unsigned), (replace(draft, rows=(PriceRow(ITEM_A, 800),)),))
        [priced] = price_draft_decoys(SEED, CONSTANTS, CALENDAR, (plan,))
        [kept] = [decoy for decoy in priced.decoys if isinstance(decoy, DraftAmendmentDecoy)]
        self.assertEqual(kept.rows, (PriceRow(ITEM_A, 799),))
        self.assertEqual(price_raise_problems(build(priced), [priced]), [])

    def test_a_draft_that_restates_a_schedule_is_left_to_its_class_module(self) -> None:
        restated = ScheduleReplacement("B", (PriceRow(ITEM_A, 1200), PriceRow(ITEM_B, 500)), True)
        draft = DraftAmendmentDecoy(
            2, date(2025, 6, 1), (PriceRow(ITEM_A, 1200), PriceRow(ITEM_B, 500)), False, restated
        )
        plan = priced_plan((), (draft,))
        self.assertEqual(price_draft_decoys(SEED, CONSTANTS, CALENDAR, (plan,)), (plan,))
        [problem] = price_raise_problems(build(plan), [plan])
        self.assertIn("the unregistered draft Amendment 2 states for item 1000001 a price above", problem)


ITEM_C = CatalogItem("1000003", "Lock washer M8 zinc plated", "TST-10003", "EA", "Fasteners")
NO_DECOYS = ContractFeatures("none", "", 0, False, "included", "exempt", "as_amended", (), False, False)


def range_plan(
    prices: dict[CatalogItem, int],
    amendments: tuple[AmendmentPlan, ...] = (),
    decoys: tuple[DraftAmendmentDecoy, ...] = (),
) -> ContractPlan:
    """A one-schedule contract of the given items at the given prices (cents), effective 2024-01-01."""
    party = ContractParty(
        entity_uuid(world_namespace(SEED), "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-100001"
    )
    schedule = SchedulePlan("B", date(2024, 1, 1), tuple(PriceRow(item, cents) for item, cents in prices.items()))
    agreement = AgreementTerms(
        date(2024, 1, 1), "as_amended", PaymentTerms(30), FreightTerms("included"), TaxTerms("exempt")
    )
    return ContractPlan(party, tuple(prices), agreement, (schedule,), amendments, decoys)


class UnitPriceRangeTests(unittest.TestCase):
    """Ruling D55 in foundations: no price it states falls below 1.00 USD or above 2,000.00 USD."""

    def test_the_range_is_spec_5_1s_unit_price_range(self) -> None:
        self.assertEqual((PRICE_FLOOR_CENTS, PRICE_TOP_CENTS), (100, 200_000))

    def test_a_draft_price_never_falls_below_one_dollar(self) -> None:
        self.assertEqual(_draft_range(1000), range(700, 971))
        self.assertEqual(_draft_range(130), range(100, 127))
        self.assertEqual(_draft_range(104), range(100, 101))
        self.assertFalse(_draft_range(103))
        self.assertEqual(_draft_price(130, 80, ()), 100)
        self.assertEqual(_draft_price(130, 95, {100}), 101)
        self.assertEqual(_draft_price(104, 0, ()), 100)
        for in_force, taken in ((103, ()), (104, {100}), (100, ())):
            with self.subTest(in_force=in_force), self.assertRaises(ValueError):
                _draft_price(in_force, in_force, taken)

    def test_a_tier_table_keeps_every_tier_at_or_above_one_dollar(self) -> None:
        counts: dict[int, set[int]] = collections.defaultdict(set)
        for base in (101, 102, 103, 104, 110, 150, 1_000, 200_000):
            for index in range(60):
                table = _draw_tier_table(Stream(SEED, f"test/tiers/{base}/{index}"), "item", "1000001", "EA", base)
                prices = [tier.unit_price_cents for tier in table.tiers]
                with self.subTest(base=base, index=index):
                    self.assertEqual(prices[0], base)
                    self.assertTrue(all(later < earlier for earlier, later in itertools.pairwise(prices)), prices)
                    self.assertGreaterEqual(min(prices), PRICE_FLOOR_CENTS, prices)
                    self.assertTrue(2 <= len(prices) <= min(4, base - 99), prices)
                counts[base].add(len(prices))
        self.assertEqual(counts[101], {2})
        self.assertEqual(counts[102], {2, 3})
        self.assertEqual(counts[110], {2, 3, 4})
        with self.assertRaises(ValueError):
            _draw_tier_table(Stream(SEED, "test/tiers/100"), "item", "1000001", "EA", 100)

    def test_a_tier_table_takes_an_item_whose_price_leaves_room(self) -> None:
        items = [ITEM_A, ITEM_B, ITEM_C]
        low = {ITEM_A.item_number: 100, ITEM_B.item_number: 5_000, ITEM_C.item_number: 100}
        roomy = {ITEM_A.item_number: 101, ITEM_B.item_number: 5_000, ITEM_C.item_number: 100_000}
        for index in range(40):
            path = f"test/tier-item/{index}"
            self.assertEqual(_tier_item(Stream(SEED, path), items, low), ITEM_B)
            # When the first draw leaves room, it is the item: the draw is the plain choice, nothing more.
            self.assertEqual(_tier_item(Stream(SEED, path), items, roomy), Stream(SEED, path).choice(items))
        with self.assertRaises(ValueError):
            _tier_item(Stream(SEED, "test/tier-item/none"), [ITEM_A, ITEM_C], low)

    def test_an_amendment_cut_stops_at_one_dollar(self) -> None:
        self.assertEqual(_cut_price(1_000, -3_000), 700)
        self.assertEqual(_cut_price(120, -3_000), 100)
        self.assertEqual(_cut_price(104, -300), 100)
        self.assertEqual(_cut_price(100, -300), 100)
        table = TierTable(
            "item", ITEM_A.item_number, "EA", (Tier(1, 104), Tier(10, 102), Tier(100, 101)), *self.rules()
        )
        rows = (PriceRow(ITEM_A, 102), PriceRow(ITEM_B, 1_000), TierRow(table))
        repriced = _repriced(rows, -3_000)
        self.assertEqual(repriced[:2], (PriceRow(ITEM_A, 100), PriceRow(ITEM_B, 700)))
        cut = repriced[2]
        assert isinstance(cut, TierRow)
        self.assertEqual([tier.unit_price_cents for tier in cut.table.tiers], [102, 101, 100])
        wide = replace(table, tiers=(Tier(1, 2_000), Tier(10, 1_500)))
        [kept] = _repriced((TierRow(wide),), -300)
        assert isinstance(kept, TierRow)
        self.assertEqual([tier.unit_price_cents for tier in kept.table.tiers], [1_940, 1_455])

    @staticmethod
    def rules() -> tuple[str, str, str]:
        return PERIODS[0], PRICING_RULES[0], COUNTING_RULES[0]

    def test_an_item_price_amendment_never_prices_an_item_below_one_dollar(self) -> None:
        """An item-price change cuts 3 to 30 percent, stopping at 1.00 USD; an item below 1.04 USD keeps its price."""
        [profile] = draw_vendor_profiles(
            SEED, IdentifierRegistry(), draw_banks(SEED, IdentifierRegistry()), CALENDAR, slots=1
        )
        profile = replace(profile, catalog=(ITEM_A, ITEM_B, ITEM_C))
        agreement = AgreementTerms(
            date(2024, 1, 1), "as_amended", PaymentTerms(30), FreightTerms("included"), TaxTerms("exempt")
        )
        features = replace(NO_DECOYS, amendments=(AmendmentFeature("item_prices"),))
        prices = {ITEM_A: 110, ITEM_B: 103, ITEM_C: 142}
        named: set[CatalogItem] = set()
        for index in range(60):
            draft = _PlanDraft(profile)
            rows = tuple(PriceRow(item, cents) for item, cents in prices.items())
            draft.schedules["B"] = SchedulePlan("B", date(2024, 1, 1), rows)
            draft.current_rows["B"] = rows
            [amendment] = _draw_amendments(draft, agreement, features, CALENDAR, Stream(SEED, f"test/cut/{index}"))
            [change] = amendment.changes
            assert isinstance(change, ItemPriceChange)
            for row in change.rows:
                old = prices[row.item]
                with self.subTest(index=index, item=row.item.item_number):
                    self.assertNotEqual(row.item, ITEM_B)
                    self.assertTrue(
                        row.unit_price_cents >= PRICE_FLOOR_CENTS and 100 * row.unit_price_cents <= 97 * old
                    )
                    self.assertGreaterEqual(100 * row.unit_price_cents, 70 * old)
                named.add(row.item)
        self.assertEqual(named, {ITEM_A, ITEM_C})

    def test_drawn_decoys_name_only_items_with_room(self) -> None:
        """A draft never names an item below 1.04 USD, nor a price list one whose 5 percent passes 2,000.00 USD."""
        plan = range_plan({ITEM_A: 1_000, ITEM_B: 103, ITEM_C: 195_000})
        features = replace(NO_DECOYS, draft_decoy=True, price_list_decoy=True)
        drafted: collections.Counter[CatalogItem] = collections.Counter()
        listed: collections.Counter[CatalogItem] = collections.Counter()
        for index in range(60):
            decoys = _draw_decoys(plan, features, CALENDAR, Stream(SEED, f"test/decoys/{index}"))
            [draft] = [decoy for decoy in decoys if isinstance(decoy, DraftAmendmentDecoy)]
            [price_list] = [decoy for decoy in decoys if isinstance(decoy, PriceListDecoy)]
            with self.subTest(index=index):
                self.assertTrue(draft.rows)
                for row in draft.rows:
                    self.assertNotEqual(row.item, ITEM_B)
                    self.assertGreaterEqual(row.unit_price_cents, PRICE_FLOOR_CENTS)
                for row in price_list.rows:
                    self.assertNotEqual(row.item, ITEM_C)
                    self.assertLessEqual(row.unit_price_cents, PRICE_TOP_CENTS)
            drafted.update(row.item for row in draft.rows)
            listed.update(row.item for row in price_list.rows)
        self.assertEqual(set(drafted), {ITEM_A, ITEM_C})
        self.assertEqual(set(listed), {ITEM_A, ITEM_B})

    def test_a_list_price_stops_at_two_thousand_dollars(self) -> None:
        self.assertEqual(_list_price(5_000, 4_000, ()), 5_000)
        self.assertEqual(_list_price(5_000, 4_000, {5_000}), 5_001)
        self.assertEqual(_list_price(210_000, 190_000, ()), PRICE_TOP_CENTS)
        self.assertEqual(_list_price(200_500, 199_000, {200_000}), 199_999)
        with self.assertRaises(ValueError):
            _list_price(200_000, 199_999, {200_000})

    def test_the_pricing_pass_moves_a_draft_off_an_item_with_no_room(self) -> None:
        """An amendment lowers ITEM_B to 1.03 USD before the draft's date: the row moves to ITEM_A."""
        lowered = AmendmentPlan(1, date(2025, 3, 1), True, (ItemPriceChange("B", (PriceRow(ITEM_B, 103),)),))
        draft = DraftAmendmentDecoy(2, date(2025, 6, 1), (PriceRow(ITEM_B, 450),), False)
        plan = range_plan({ITEM_A: 1_000, ITEM_B: 500}, (lowered,), (draft,))
        [priced] = price_draft_decoys(SEED, CONSTANTS, CALENDAR, (plan,))
        [moved] = [decoy for decoy in priced.decoys if isinstance(decoy, DraftAmendmentDecoy)]
        # The drawn ratio (450 of 500) on ITEM_A's 1,000 cents.
        self.assertEqual(moved.rows, (PriceRow(ITEM_A, 900),))
        # Lowered to 1.30 USD instead, ITEM_B keeps the row; a drawn 0.95 USD (in the cut range) stops at 1.00 USD.
        lowered = replace(lowered, changes=(ItemPriceChange("B", (PriceRow(ITEM_B, 130),)),))
        plan = range_plan({ITEM_A: 1_000, ITEM_B: 500}, (lowered,), (replace(draft, rows=(PriceRow(ITEM_B, 95),)),))
        [priced] = price_draft_decoys(SEED, CONSTANTS, CALENDAR, (plan,))
        [kept] = [decoy for decoy in priced.decoys if isinstance(decoy, DraftAmendmentDecoy)]
        self.assertEqual(kept.rows, (PriceRow(ITEM_B, 100),))
        self.assertEqual(price_raise_problems(build(priced), [priced]), [])

    def test_the_corrected_invoice_bills_at_most_two_thousand_dollars(self) -> None:
        self.assertEqual(_correction_excess(1_000, 100), 10)
        self.assertEqual(_correction_excess(100, 100), 1)
        self.assertEqual(_correction_excess(150_000, 800), 12_000)
        self.assertEqual(_correction_excess(199_990, 800), 10)
        self.assertEqual(_correction_excess(199_999, 100), 1)
        with self.assertRaises(ValueError):
            _correction_excess(PRICE_TOP_CENTS, 100)


# Ruling D65 (SPEC 5.1 "drawn log-uniform"; ruling D31): the decades of 1.00 to 2,000.00 USD in cents, the last one
# cut at the top of the range, and the seeds whose catalog prices the distribution test reads.
PRICE_DECADES = ((100, 1_000), (1_000, 10_000), (10_000, 100_000), (100_000, 200_001))
DISTRIBUTION_SEEDS = (SEED, OTHER_SEED, 7, 1784, 5057, 1000014)


def drawn_catalog_prices(seeds: Iterable[int]) -> list[int]:
    """The goods prices that draw_contract_plan states in each vendor's schedules, one draw per catalog item.

    Tier tables are left out of the features, since a group tier table gives
    its whole group one shared price (one draw for many items).
    """
    found: list[int] = []
    for seed in seeds:
        numbers = IdentifierRegistry()
        profiles = draw_vendor_profiles(seed, numbers, draw_banks(seed, numbers), CALENDAR)
        for profile, feature in zip(profiles, deal_contract_features(seed, VENDOR_SLOTS), strict=True):
            plan = draw_contract_plan(
                profile,
                replace(feature, tier_placement="none", tier_scope=""),
                CALENDAR,
                Stream(seed, f"contracts/{profile.vendor_code}"),
                entity_uuid(world_namespace(seed), f"erp.vendors/{profile.vendor_code}"),
            )
            found += [
                row.unit_price_cents
                for schedule in plan.schedules
                for row in schedule.rows
                if isinstance(row, PriceRow) and not row.item.is_service
            ]
    return found


class CatalogPriceDistributionTests(unittest.TestCase):
    """Ruling D65: catalog and contract prices are log-uniform over 1.00 to 2,000.00 USD, judged by decade."""

    prices: ClassVar[list[int]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.prices = drawn_catalog_prices(DISTRIBUTION_SEEDS)

    @staticmethod
    def share(low: int, high: int) -> float:
        """The probability of [low, high) under P(x) proportional to 1 / x on whole cents 100 to 200,000."""

        def weight(start: int, stop: int) -> float:
            return sum(1 / x for x in range(start, stop))

        return weight(low, high) / weight(100, 200_001)

    def test_the_prices_fall_in_each_decade_as_a_log_uniform_draw_does(self) -> None:
        prices = self.prices
        count = len(prices)
        self.assertGreater(count, 2_000)
        self.assertTrue(all(PRICE_FLOOR_CENTS <= cents <= PRICE_TOP_CENTS for cents in prices))
        chi_square = 0.0
        for low, high in PRICE_DECADES:
            expected = count * self.share(low, high)
            observed = sum(low <= cents < high for cents in prices)
            spread = (expected * (1 - expected / count)) ** 0.5
            with self.subTest(decade=(low, high)):
                # About 30.3 percent in each full decade and 9.1 percent from 1,000.00 to 2,000.00 USD; a uniform
                # draw would put about half of all prices in that last decade.
                self.assertLess(abs(observed - expected), 4.5 * spread, (observed, expected))
            chi_square += (observed - expected) ** 2 / expected
        # Three degrees of freedom: 16.27 is the 0.1 percent point.
        self.assertLess(chi_square, 16.27)
        # Within each full decade the two halves (by the square root of ten) hold equal shares, so a draw that is
        # uniform inside each decade fails too.
        for low, high in PRICE_DECADES[:3]:
            middle = round(low * 10**0.5)
            lower = sum(low <= cents < middle for cents in prices)
            upper = sum(middle <= cents < high for cents in prices)
            with self.subTest(decade_halves=(low, high)):
                self.assertLess(abs(lower - upper), 4.5 * (lower + upper) ** 0.5, (lower, upper))

    def test_the_prices_are_whole_cents_not_rounded_to_dollars(self) -> None:
        """About 1 percent of log-uniform cents are whole dollars and 10 percent end in 0; rounded draws fail."""
        count = len(self.prices)
        dollars = sum(cents % 100 == 0 for cents in self.prices)
        tens = sum(cents % 10 == 0 for cents in self.prices)
        self.assertLess(dollars, 0.04 * count)
        self.assertTrue(0.06 * count < tens < 0.14 * count, tens)
        self.assertGreater(len({cents % 100 for cents in self.prices}), 90)


class CreditMemoItemTests(unittest.TestCase):
    """Ruling D36: the credit-memo item of each vendor, drawn and held from the tasks."""

    world: ClassVar[FoundationsWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.world = build_foundations_world(OTHER_SEED)

    def test_the_item_is_free_untiered_and_priced_by_its_schedule_or_the_attempt_stops(self) -> None:
        corpus = self.world.corpus
        for profile in self.world.profiles:
            code = profile.vendor_code
            item = credit_memo_item(profile, corpus, frozenset(), OTHER_SEED)
            with self.subTest(vendor=code):
                self.assertIn(item, profile.catalog)
                self.assertFalse(corpus.statements(code, Term("tiers", item.item_number)))
                statement = corpus.term_in_force(code, Term("price", item.item_number), CALENDAR.history_start)
                assert statement is not None
                self.assertEqual(statement.document.doc_kind, "price_schedule")
                others = frozenset(other.item_number for other in profile.catalog if other != item)
                self.assertEqual(credit_memo_item(profile, corpus, others, OTHER_SEED), item)
                # Every goods item taken: the service item takes its place; with it taken too, the attempt stops.
                held = frozenset(other.item_number for other in profile.catalog)
                self.assertEqual(credit_memo_item(profile, corpus, held, OTHER_SEED), profile.services[0])
                services = frozenset(service.item_number for service in profile.services)
                with self.assertRaisesRegex(GenerationError, f"{code}: no goods or service item is free"):
                    credit_memo_item(profile, corpus, held | services, OTHER_SEED)
                # An item that only a planted order names is left out while another goods or service item qualifies.
                self.assertEqual(credit_memo_item(profile, corpus, frozenset(), OTHER_SEED, ordered=others), item)
                self.assertEqual(
                    credit_memo_item(profile, corpus, frozenset(), OTHER_SEED, ordered=held), profile.services[0]
                )
                # With all of them ordered, the same pools are drawn with only the held items left out, goods first.
                everything = held | services
                self.assertEqual(credit_memo_item(profile, corpus, frozenset(), OTHER_SEED, ordered=everything), item)
                self.assertEqual(credit_memo_item(profile, corpus, others, OTHER_SEED, ordered=everything), item)
                self.assertEqual(
                    credit_memo_item(profile, corpus, held, OTHER_SEED, ordered=everything), profile.services[0]
                )
                with self.assertRaisesRegex(GenerationError, f"{code}: no goods or service item is free"):
                    credit_memo_item(profile, corpus, everything, OTHER_SEED, ordered=everything)

    def test_an_item_priced_at_the_top_of_the_range_carries_no_memo(self) -> None:
        """Ruling D55: the corrected invoice bills above the order price within 2,000.00 USD, so not at the top."""
        corpus = self.world.corpus
        profile = self.world.profiles[0]
        item = credit_memo_item(profile, corpus, frozenset(), OTHER_SEED)
        [goods, services] = credit_memo_pools(profile, corpus, frozenset())
        self.assertIn(item, goods)
        self.assertEqual(services, profile.services)
        real = foundations_module._schedule_price

        def top_price(corpus_: Corpus, vendor: str, entry: CatalogItem, day: date) -> int | None:
            """Every goods item of the first pool priced at exactly 2,000.00 USD."""
            return PRICE_TOP_CENTS if entry in goods else real(corpus_, vendor, entry, day)

        with mock.patch.object(foundations_module, "_schedule_price", top_price):
            self.assertEqual(credit_memo_pools(profile, corpus, frozenset()), ((), profile.services))
            self.assertEqual(credit_memo_item(profile, corpus, frozenset(), OTHER_SEED), profile.services[0])

    def test_a_drawn_draft_names_untiered_items_three_to_thirty_percent_below_their_schedule_price(self) -> None:
        """Ruling D37 at draw time: before any amendment, the schedule price is the price in force.

        The cut is drawn over the whole range, not pinned to one end of it.
        """
        cuts: list[float] = []
        features = deal_contract_features(OTHER_SEED, VENDOR_SLOTS)
        for profile, feature, built in zip(self.world.profiles, features, self.world.plans, strict=True):
            plan = draw_contract_plan(
                profile,
                replace(feature, draft_decoy=True, amendments=()),
                CALENDAR,
                Stream(OTHER_SEED, f"test/contracts/{profile.vendor_code}"),
                built.party.vendor_id,
            )
            prices = {
                row.item: row.unit_price_cents for s in plan.schedules for row in s.rows if isinstance(row, PriceRow)
            }
            tables = [*plan.agreement.tier_tables]
            tables += [row.table for s in plan.schedules for row in s.rows if isinstance(row, TierRow)]
            [draft] = [decoy for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy)]
            for row in draft.rows:
                with self.subTest(vendor=profile.vendor_code, item=row.item.item_number):
                    self.assertFalse(any(table.covers(row.item) for table in tables))
                    price = prices[row.item]
                    self.assertTrue(70 * price <= 100 * row.unit_price_cents <= 97 * price, (row, price))
                cuts.append(100 * (price - row.unit_price_cents) / price)
        self.assertGreaterEqual(len(cuts), 50)
        self.assertLess(min(cuts), 8)
        self.assertGreater(max(cuts), 25)

    def histories(self) -> tuple[LedgerBuilder, list[HistoryContext]]:
        """The background history of the world rebuilt on a fresh ledger, without its credit memos."""
        world = self.world
        ledger = LedgerBuilder(world_namespace(OTHER_SEED))
        ledger.set_company(CONSTANTS)
        vendor_side = VendorSideBuilder(world_namespace(OTHER_SEED))
        add_vendor_master(ledger, vendor_side, world.profiles)
        numbers = IdentifierRegistry()
        histories = []
        for profile, plan in zip(world.profiles, world.plans, strict=True):
            history = HistoryContext(
                ledger,
                vendor_side,
                world.corpus,
                numbers,
                CONSTANTS,
                CALENDAR,
                profile,
                plan,
                ledger.vendor(profile.vendor_code),
            )
            add_background_history(history, Stream(OTHER_SEED, f"history/{profile.vendor_code}"))
            histories.append(history)
        return ledger, histories

    def test_the_memos_leave_out_every_item_a_case_bills_or_a_later_order_names(self) -> None:
        """add_credit_memos skips the items of case invoices and of order lines planted after the history."""
        ledger, histories = self.histories()
        first = histories[0]
        code, corpus = first.profile.vendor_code, first.corpus
        eligible = []
        for item in first.profile.catalog:
            statement = corpus.term_in_force(code, Term("price", item.item_number), CALENDAR.history_start)
            tiered = corpus.statements(code, Term("tiers", item.item_number))
            if not tiered and statement is not None and statement.document.doc_kind == "price_schedule":
                eligible.append(item)
        self.assertGreaterEqual(len(eligible), 3)
        kept, ordered, *billed = eligible
        lines = order_line_ids(ledger)
        later = ledger.add_purchase_order(
            first.vendor,
            "PO-9990001",
            ordered_on=CALENDAR.tasks_start,
            status="open",
            contract_reference=first.plan.party.agreement_number,
            lines=[OrderLine(ledger.item(ordered.item_number), 5, ordered.base_uom, 100)],
        )
        self.assertTrue(later.lines)
        cases: list[tuple[str, JsonObject]] = [(code, {"lines": [{"item_number": i.item_number} for i in billed]})]
        found = add_credit_memos(histories, cases, OTHER_SEED, lines)
        self.assertEqual(found[code], kept)
        self.assertEqual(set(found), {profile.vendor_code for profile in self.world.profiles})
        memos = [row for row in first.vendor_side.rows() if isinstance(row, CreditMemo)]
        self.assertEqual(sorted(memo.vendor_code for memo in memos), sorted(found))
        # Every eligible goods item billed: the memo corrects a service line of the vendor's service item.
        ledger, histories = self.histories()
        cases = [(code, {"lines": [{"item_number": item.item_number} for item in eligible]})]
        [service] = first.profile.services
        found = add_credit_memos(histories[:1], cases, OTHER_SEED, order_line_ids(ledger))
        self.assertEqual(found, {code: service})
        rows = ledger.rows()
        [memo] = [row for row in histories[0].vendor_side.rows() if isinstance(row, CreditMemo)]
        [invoice] = [
            row for row in rows if isinstance(row, Invoice) and row.vendor_invoice_number == memo.invoice_reference
        ]
        [line] = [row for row in rows if isinstance(row, InvoiceLine) and row.invoice_id == invoice.invoice_id]
        [po_line] = [row for row in rows if isinstance(row, PurchaseOrderLine) and row.po_line_id == line.po_line_id]
        [receipt] = [
            row
            for row in rows
            if isinstance(row, GoodsReceipt) and row.delivery_note_number in line.delivery_note_numbers
        ]
        [payment] = [row for row in rows if isinstance(row, PaymentHistory) and row.invoice_id == invoice.invoice_id]
        period = (line.service_period_start, line.service_period_end)
        self.assertEqual(ledger.item(service.item_number).item_id, line.item_id)
        self.assertIsNotNone(period[0])
        self.assertEqual(period, (po_line.service_period_start, po_line.service_period_end))
        self.assertEqual(period, (receipt.service_period_start, receipt.service_period_end))
        assert line.unit_price_cents is not None and line.quantity is not None
        self.assertEqual((line.unit_price_cents - po_line.unit_price_cents) * line.quantity, memo.amount_cents)
        self.assertEqual(payment.amount_cents + memo.amount_cents, invoice.total_cents)
        # Every other eligible goods item and the service item billed: the item that only a later order names is
        # corrected, since no case bills it (seed 484168's vendor V031 needed this); billed too, the attempt stops.
        for also_billed, expected in ((False, ordered), (True, None)):
            ledger, histories = self.histories()
            lines = order_line_ids(ledger)
            ledger.add_purchase_order(
                histories[0].vendor,
                "PO-9990002",
                ordered_on=CALENDAR.tasks_start,
                status="open",
                contract_reference=first.plan.party.agreement_number,
                lines=[OrderLine(ledger.item(ordered.item_number), 5, ordered.base_uom, 100)],
            )
            taken = [item for item in (*eligible, service) if also_billed or item != ordered]
            cases = [(code, {"lines": [{"item_number": item.item_number} for item in taken]})]
            with self.subTest(also_billed=also_billed):
                if expected is None:
                    with self.assertRaisesRegex(GenerationError, f"{code}: no goods or service item is free"):
                        add_credit_memos(histories[:1], cases, OTHER_SEED, lines)
                    continue
                self.assertEqual(add_credit_memos(histories[:1], cases, OTHER_SEED, lines), {code: expected})
                [memo] = [row for row in histories[0].vendor_side.rows() if isinstance(row, CreditMemo)]
                [invoice] = [
                    row
                    for row in ledger.rows()
                    if isinstance(row, Invoice) and row.vendor_invoice_number == memo.invoice_reference
                ]
                [line] = [
                    row
                    for row in ledger.rows()
                    if isinstance(row, InvoiceLine) and row.invoice_id == invoice.invoice_id
                ]
                self.assertEqual(line.item_id, ledger.item(ordered.item_number).item_id)
                self.assertLess(invoice.invoice_date, CALENDAR.history_end)
        # Goods and service item taken: the attempt stops.
        ledger, histories = self.histories()
        cases = [(code, {"lines": [{"item_number": item.item_number} for item in (*eligible, service)]})]
        with self.assertRaisesRegex(GenerationError, f"{code}: no goods or service item is free"):
            add_credit_memos(histories[:1], cases, OTHER_SEED, order_line_ids(ledger))


class BuiltWorldRulingTests(unittest.TestCase):
    """Rulings D36 and D37 on a world of the class layer (a development run of some classes) and its world checks."""

    SEED = 403017
    CLASSES = ("C01", "C02", "C04", "C09", "S-POS")
    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", cls.SEED, classes=cls.CLASSES)

    @staticmethod
    def view(generated: GeneratedWorld) -> WorldView:
        return WorldView(generated.rows, generated.corpus, CONSTANTS)

    def credit_items(self) -> dict[str, str]:
        return corrected_items(self.generated)

    def test_each_vendor_corrects_an_item_that_no_case_bills_and_no_task_holds(self) -> None:
        generated, view = self.generated, self.view(self.generated)
        corrected = self.credit_items()
        self.assertEqual(set(corrected), set(generated.world.profiles))
        billed = {
            (case.params.vendor_code, line["item_number"])
            for case in built_cases(generated)
            for line in case.invoice["lines"]
            if line["kind"] == "goods"
        }
        for code, number in corrected.items():
            self.assertNotIn((code, number), billed)
            self.assertNotIn(number, generated.world.reservations.get(code, {}))
            self.assertFalse(generated.corpus.statements(code, Term("tiers", number)))
        self.assertTrue(
            any(isinstance(row, CreditMemo) and row.reason_code == "returned_goods" for row in generated.rows)
        )
        check_credit_memos(generated, view)

    def test_the_build_adds_the_memos_last_with_the_background_order_lines_alone(self) -> None:
        """The build passes add_credit_memos every case and only the order lines of the background history."""
        calls: list[tuple[list[Any], frozenset[str] | None]] = []
        real = add_credit_memos

        def spy(histories: Any, cases: Any, master_seed: int, history_lines: frozenset[str] | None = None) -> Any:
            cases = list(cases)
            calls.append((cases, history_lines))
            return real(histories, cases, master_seed, history_lines)

        with mock.patch.object(build_module, "add_credit_memos", spy):
            generated = build_world("dev", self.SEED, classes=self.CLASSES)
        [(cases, history_lines)] = calls[-1:]
        assert history_lines is not None
        self.assertEqual(len(cases), len(built_cases(generated)))
        view = self.view(generated)
        compared = {built.case.scenario.compared_po for built in generated.tasks} - {None}
        self.assertTrue(compared)
        for number in sorted(n for n in compared if n is not None):
            for order in view.orders_by_number(number):
                for line in view.order_lines(order.po_id):
                    self.assertNotIn(line.po_line_id, history_lines, number)

    def test_check_world_runs_both_checks(self) -> None:
        view = self.view(self.generated)
        with (
            mock.patch("evals.world.invariants.check_credit_memos") as memos,
            mock.patch("evals.world.invariants.check_price_raises") as prices,
            mock.patch("evals.world.invariants.check_stated_prices") as stated,
        ):
            check_world(self.generated, view)
        memos.assert_called_once_with(self.generated, view)
        prices.assert_called_once_with(self.generated, view)
        stated.assert_called_once_with(self.generated)

    def broken(self, rows: Iterable[Any]) -> GeneratedWorld:
        return replace(self.generated, rows=tuple(rows))

    def test_the_credit_memo_check_refuses_a_vendor_without_one(self) -> None:
        code = sorted(self.generated.world.profiles)[0]
        broken = self.broken(
            r for r in self.generated.rows if not (isinstance(r, CreditMemo) and r.vendor_code == code)
        )
        with self.assertRaisesRegex(GenerationError, f"vendor {code} holds no price-correction credit memo"):
            check_credit_memos(broken, self.view(broken))

    def test_the_credit_memo_check_refuses_a_memo_the_ledger_does_not_show(self) -> None:
        memo = next(r for r in self.generated.rows if isinstance(r, CreditMemo) and r.reason_code == "price_correction")
        [invoice] = [
            row
            for row in self.view(self.generated).invoices(memo.vendor_code)
            if row.vendor_invoice_number == memo.invoice_reference
        ]
        payment = next(
            row
            for row in self.generated.rows
            if isinstance(row, PaymentHistory) and row.invoice_id == invoice.invoice_id
        )
        changes: tuple[tuple[Any, Any, str], ...] = (
            (memo, replace(memo, amount_cents=memo.amount_cents + 1), "do not add up to the total"),
            (memo, replace(memo, issued_on=payment.paid_on - timedelta(days=1)), "before the payment"),
            (memo, replace(memo, invoice_reference="NO-SUCH-INVOICE"), "which is 0 posted invoices"),
            (
                invoice,
                replace(invoice, invoice_date=CALENDAR.tasks_start, due_date=CALENDAR.tasks_end),
                "not a background",
            ),
            # Payment and memo still add up, but the memo no longer credits the excess the invoice billed.
            (
                payment,
                replace(payment, amount_cents=payment.amount_cents + 1),
                "do not add up to the total",
            ),
        )
        for original, changed, message in changes:
            broken = self.broken(changed if row is original else row for row in self.generated.rows)
            with self.subTest(message=message), self.assertRaisesRegex(GenerationError, message):
                check_credit_memos(broken, self.view(broken))
        both = self.broken(
            replace(memo, amount_cents=memo.amount_cents + 1)
            if row is memo
            else replace(payment, amount_cents=payment.amount_cents - 1)
            if row is payment
            else row
            for row in self.generated.rows
        )
        with self.assertRaisesRegex(GenerationError, "not the .* cents billed above the order price per unit"):
            check_credit_memos(both, self.view(both))

    def test_the_credit_memo_check_refuses_an_item_that_a_case_or_a_tier_table_touches(self) -> None:
        generated, view = self.generated, self.view(self.generated)
        held = self.credit_items()
        built = generated.tasks[0]
        code = built.task.vendor_code
        number = held[code]
        item = next(entry for entry in generated.world.profiles[code].catalog if entry.item_number == number)
        invoice: dict[str, Any] = copy.deepcopy(dict(built.case.invoice))
        line = next(line for line in invoice["lines"] if line["kind"] == "goods")
        line["item_number"], line["vendor_part_number"] = item.item_number, item.vendor_part_number
        task = replace(built, case=replace(built.case, invoice=invoice))
        broken = replace(generated, tasks=(task, *generated.tasks[1:]))
        with self.assertRaisesRegex(GenerationError, f"a task or session invoice bills the corrected item {number}"):
            check_credit_memos(broken, view)
        corpus, statements = generated.corpus, generated.corpus.statements

        def tiered(vendor_code: str, term: Term) -> tuple[Any, ...]:
            return (object(),) if term == Term("tiers", number) else statements(vendor_code, term)

        with (
            mock.patch.object(corpus, "statements", side_effect=tiered),
            self.assertRaisesRegex(GenerationError, f"a tier table covers the corrected item {number}"),
        ):
            check_credit_memos(generated, view)

    def memo_rows(self) -> tuple[CreditMemo, Invoice, InvoiceLine, PaymentHistory]:
        """The first price-correction memo of the world, its invoice, that invoice's one line and its one payment."""
        memo = next(r for r in self.generated.rows if isinstance(r, CreditMemo) and r.reason_code == "price_correction")
        view = self.view(self.generated)
        [invoice] = [i for i in view.invoices(memo.vendor_code) if i.vendor_invoice_number == memo.invoice_reference]
        [line] = view.invoice_lines(invoice.invoice_id)
        [payment] = [
            r for r in self.generated.rows if isinstance(r, PaymentHistory) and r.invoice_id == invoice.invoice_id
        ]
        return memo, invoice, line, payment

    def test_the_credit_memo_check_refuses_a_vendor_whose_only_memo_is_a_return(self) -> None:
        """Ruling D54: every vendor holds a price-correction memo; a return memo does not count."""
        generated = self.generated
        reasons: dict[str, set[str]] = collections.defaultdict(set)
        for row in generated.rows:
            if isinstance(row, CreditMemo):
                reasons[row.vendor_code].add(row.reason_code)
        # A vendor that holds a return memo beside its price correction passes.
        self.assertTrue([code for code, held in reasons.items() if {"price_correction", "returned_goods"} <= held])
        check_credit_memos(generated, self.view(generated))
        memo = self.memo_rows()[0]
        broken = self.broken(
            replace(row, reason_code="returned_goods") if row is memo else row for row in generated.rows
        )
        with self.assertRaisesRegex(
            GenerationError, f"vendor {memo.vendor_code} holds no price-correction credit memo.*D54"
        ):
            check_credit_memos(broken, self.view(broken))

    def test_the_credit_memo_check_wants_exactly_one_line_above_its_order_price(self) -> None:
        """Ruling D36: the corrected invoice bills one line above its order price; none or two are refused."""
        memo, invoice, line, payment = self.memo_rows()
        view = self.view(self.generated)
        assert line.po_line_id is not None
        ordered = view.line(line.po_line_id).unit_price_cents
        self.assertGreater(line.unit_price_cents or 0, ordered)
        # Two lines above: the corrected line again, with the invoice total and the payment raised to match.
        second = replace(line, invoice_line_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "test/second")), line_no=2)
        raised = line.amount_cents
        two = self.broken(
            [
                *(
                    replace(row, subtotal_cents=row.subtotal_cents + raised, total_cents=row.total_cents + raised)
                    if row is invoice
                    else replace(row, amount_cents=row.amount_cents + raised)
                    if row is payment
                    else row
                    for row in self.generated.rows
                ),
                second,
            ]
        )
        with self.assertRaisesRegex(GenerationError, "bills 2 lines above their order price, not one"):
            check_credit_memos(two, self.view(two))
        # No line above: the line at its order price, the invoice total lowered and the payment set to match.
        assert line.quantity is not None
        at_order = replace(line, unit_price_cents=ordered, amount_cents=ordered * line.quantity)
        lowered = line.amount_cents - at_order.amount_cents
        total = invoice.total_cents - lowered
        none = self.broken(
            at_order
            if row is line
            else replace(row, subtotal_cents=row.subtotal_cents - lowered, total_cents=total)
            if row is invoice
            else replace(row, amount_cents=total - memo.amount_cents)
            if row is payment
            else row
            for row in self.generated.rows
        )
        with self.assertRaisesRegex(GenerationError, "bills 0 lines above their order price, not one"):
            check_credit_memos(none, self.view(none))

    def test_the_credit_memo_check_wants_one_payment_of_the_invoice(self) -> None:
        _, _, _, payment = self.memo_rows()
        missing = self.broken(row for row in self.generated.rows if row is not payment)
        with self.assertRaisesRegex(GenerationError, "has 0 payments, not one"):
            check_credit_memos(missing, self.view(missing))
        again = replace(payment, history_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "test/payment")))
        twice = self.broken([*self.generated.rows, again])
        with self.assertRaisesRegex(GenerationError, "has 2 payments, not one"):
            check_credit_memos(twice, self.view(twice))

    def test_every_stated_unit_price_lies_in_the_unit_price_range(self) -> None:
        """Ruling D55 on a built world: plans and ledger lines, counted here independently of the check."""
        generated = self.generated
        self.assertEqual(stated_price_problems(generated), [])
        check_stated_prices(generated)
        kinds: collections.Counter[str] = collections.Counter()
        for plan in generated.world.plans.values():
            for kind, cents in contract_prices(plan):
                with self.subTest(vendor=plan.party.vendor_code, kind=kind):
                    self.assertTrue(PRICE_FLOOR_CENTS <= cents <= PRICE_TOP_CENTS, cents)
                kinds[kind] += 1
        # This world's classes register no amendment that states a price; the foundations world has them. Stage I's
        # near-duplicates and decoys (distractors.py) state prices too, and D55 binds them (stage I row).
        self.assertLessEqual({"schedule row", "tier", "draft row", "price list row", "stage I row"}, set(kinds))
        lines = [row for row in generated.rows if isinstance(row, PurchaseOrderLine | InvoiceLine)]
        priced = [row.unit_price_cents for row in lines if row.unit_price_cents is not None]
        self.assertTrue(priced and all(PRICE_FLOOR_CENTS <= cents <= PRICE_TOP_CENTS for cents in priced))

    def test_the_stated_price_check_refuses_a_price_outside_the_range(self) -> None:
        generated = self.generated
        plans = generated.world.plans

        def with_plan(code: str, plan: ContractPlan) -> GeneratedWorld:
            return replace(generated, world=replace(generated.world, plans={**plans, code: plan}))

        def with_decoy(code: str, old: Any, new: Any) -> GeneratedWorld:
            plan = plans[code]
            return with_plan(code, replace(plan, decoys=tuple(new if d is old else d for d in plan.decoys)))

        draft_code, draft = next(
            (code, decoy)
            for code, plan in sorted(plans.items())
            for decoy in plan.decoys
            if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is None
        )
        list_code, price_list = next(
            (code, decoy)
            for code, plan in sorted(plans.items())
            for decoy in plan.decoys
            if isinstance(decoy, PriceListDecoy)
        )
        schedule_code, schedule, row = next(
            (code, schedule, row)
            for code, plan in sorted(plans.items())
            for schedule in plan.schedules
            for row in schedule.rows
            if isinstance(row, PriceRow)
        )
        tier_code, tier_schedule, tier_row = next(
            (code, schedule, row)
            for code, plan in sorted(plans.items())
            for schedule in plan.schedules
            for row in schedule.rows
            if isinstance(row, TierRow)
        )

        def with_row(code: str, old_schedule: SchedulePlan, old: Any, new: Any) -> GeneratedWorld:
            rows = tuple(new if r is old else r for r in old_schedule.rows)
            schedules = tuple(replace(s, rows=rows) if s is old_schedule else s for s in plans[code].schedules)
            return with_plan(code, replace(plans[code], schedules=schedules))

        # Stage I documents (distractors.py): one stating a price of its own vendor's item, one stating another price.
        stage_code, stage_document = next(
            (code, decoy)
            for code, plan in sorted(plans.items())
            for decoy in plan.decoys
            if isinstance(decoy, StageIDocument) and decoy.rows
        )
        other_code, other_document = next(
            (code, decoy)
            for code, plan in sorted(plans.items())
            for decoy in plan.decoys
            if isinstance(decoy, StageIDocument) and decoy.other_prices
        )
        stage_row, other_row = stage_document.rows[0], other_document.other_prices[0]
        table = tier_row.table
        low_tier = replace(table, tiers=(*table.tiers[:-1], replace(table.tiers[-1], unit_price_cents=99)))
        order_line = next(r for r in generated.rows if isinstance(r, PurchaseOrderLine))
        order = next(r for r in generated.rows if isinstance(r, PurchaseOrder) and r.po_id == order_line.po_id)
        invoice_line = next(r for r in generated.rows if isinstance(r, InvoiceLine) and r.line_kind == "goods")
        invoice = next(r for r in generated.rows if isinstance(r, Invoice) and r.invoice_id == invoice_line.invoice_id)
        assert invoice_line.quantity is not None
        high_line = replace(invoice_line, unit_price_cents=200_001, amount_cents=200_001 * invoice_line.quantity)
        draft_row, list_row = draft.rows[0], price_list.rows[0]
        cases = (
            (
                with_decoy(
                    draft_code, draft, replace(draft, rows=(replace(draft_row, unit_price_cents=99), *draft.rows[1:]))
                ),
                f"{draft_code}: the unregistered draft Amendment {draft.number} states 99 cents for item "
                f"{draft_row.item.item_number}",
            ),
            (
                with_decoy(
                    list_code,
                    price_list,
                    replace(price_list, rows=(replace(list_row, unit_price_cents=200_001), *price_list.rows[1:])),
                ),
                f"{list_code}: the unregistered Price List {price_list.year} states 200001 cents for item "
                f"{list_row.item.item_number}",
            ),
            (
                with_row(schedule_code, schedule, row, replace(row, unit_price_cents=99)),
                f"{schedule_code}: Schedule {schedule.letter} rev 1 states 99 cents for item {row.item.item_number}",
            ),
            (
                with_row(tier_code, tier_schedule, tier_row, replace(tier_row, table=low_tier)),
                f"{tier_code}: Schedule {tier_schedule.letter} rev 1 states 99 cents for the tier table of "
                f"{table.scope}",
            ),
            (
                self.broken(replace(r, unit_price_cents=99) if r is order_line else r for r in generated.rows),
                f"order {order.po_number} line {order_line.line_no} states 99 cents",
            ),
            (
                self.broken(high_line if r is invoice_line else r for r in generated.rows),
                f"posted invoice {invoice.vendor_invoice_number} line {invoice_line.line_no} bills 200001 cents",
            ),
            (
                with_decoy(
                    stage_code,
                    stage_document,
                    replace(
                        stage_document,
                        rows=(replace(stage_row, unit_price_cents=99), *stage_document.rows[1:]),
                    ),
                ),
                f"{stage_code}: the unregistered stage I {stage_document.label} states 99 cents for item "
                f"{stage_row.item.item_number}",
            ),
            (
                with_decoy(
                    other_code,
                    other_document,
                    replace(
                        other_document,
                        other_prices=(replace(other_row, unit_price_cents=200_001), *other_document.other_prices[1:]),
                    ),
                ),
                f"{other_code}: the unregistered stage I {other_document.label} states 200001 cents for item "
                f"{other_row.item.item_number}",
            ),
        )
        for broken, message in cases:
            with self.subTest(message=message):
                self.assertIn(message, stated_price_problems(broken))
                with self.assertRaisesRegex(
                    GenerationError, re.escape(message) + r", outside 100 to 200000 cents \(SPEC 5.1; ruling D55\)"
                ):
                    check_stated_prices(broken)
        # Both ends of the range are inside it.
        edges = with_decoy(
            draft_code,
            draft,
            replace(draft, rows=(replace(draft_row, unit_price_cents=PRICE_FLOOR_CENTS), *draft.rows[1:])),
        )
        edges = replace(
            edges,
            world=replace(
                edges.world,
                plans={
                    **edges.world.plans,
                    list_code: replace(
                        edges.world.plans[list_code],
                        decoys=tuple(
                            replace(d, rows=(replace(list_row, unit_price_cents=PRICE_TOP_CENTS), *d.rows[1:]))
                            if isinstance(d, PriceListDecoy) and d.year == price_list.year
                            else d
                            for d in edges.world.plans[list_code].decoys
                        ),
                    ),
                },
            ),
        )
        self.assertEqual(stated_price_problems(edges), [])

    def test_no_amendment_raises_a_price_and_each_draft_cuts_three_to_thirty_percent(self) -> None:
        generated = self.generated
        self.assertEqual(price_raise_problems(generated.corpus, generated.world.plans.values()), [])
        check_price_raises(generated, self.view(generated))
        rows = plain_draft_rows(generated)
        for code, _, row, price, text in rows:
            number = row.item.item_number
            with self.subTest(vendor=code, item=number):
                self.assertTrue(70 * price <= 100 * row.unit_price_cents <= 97 * price)
                self.assertFalse(generated.corpus.statements(code, Term("tiers", number)))
                # The corpus renders the plan the build keeps (the drafts priced before the corpus).
                self.assertIn(money(row.unit_price_cents), text)
        self.assertGreaterEqual(len(rows), 12)

    def test_the_amendment_check_refuses_a_draft_above_or_outside_the_range(self) -> None:
        generated, view = self.generated, self.view(self.generated)
        code, plan, decoy = next(
            (code, plan, decoy)
            for code, plan in sorted(generated.world.plans.items())
            for decoy in plan.decoys
            if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is None
        )
        row = decoy.rows[0]
        statement = generated.corpus.term_in_force(
            code, Term("price", row.item.item_number), decoy.stated_effective_from
        )
        assert statement is not None and isinstance(statement.value, Price)
        price = statement.value.unit_price_cents
        for cents, message in (
            (price + 1, "a price above its price in force"),
            (price * 97 // 100 + 1, "not 3 to 30 percent below"),
            (price * 70 // 100 - 1, "not 3 to 30 percent below"),
        ):
            changed = replace(decoy, rows=(replace(row, unit_price_cents=cents), *decoy.rows[1:]))
            plans = {
                **generated.world.plans,
                code: replace(plan, decoys=tuple(changed if d is decoy else d for d in plan.decoys)),
            }
            broken = replace(generated, world=replace(generated.world, plans=plans))
            with self.subTest(cents=cents), self.assertRaisesRegex(GenerationError, f"{code}: .*{message}.*ruling D37"):
                check_price_raises(broken, view)


class CreditMemoFallbackWorldTests(unittest.TestCase):
    """Rulings D36 and D54 on complete world 484168: each vendor's memo item comes from its first non-empty pool.

    The pools are worked out here from the world itself, independently of
    foundations: the plainly priced items (no tier table on any date, priced
    by a price schedule on the first day of the history year, below 2,000.00
    USD), first those that no case bills, no task holds and no planted order
    names (goods, then the service item), then those that no case bills and
    no task holds (goods, then the service item). Each world must exercise
    the fallback it is built for, or the test fails:

    - as built (ruling D54's lever: near miss N5 declares a second product
      group), the cases of some vendors take every plainly priced goods item,
      and the vendor's service item is corrected (the second pool);
    - with wave D's plan (N5 without a second group, patched here as
      tests/test_world_framework.py does), the cases of vendor V031 bill or
      hold every plainly priced item but one that only a task's open order
      names, the service item included. That build attempt stopped in wave D
      for want of a credit-memo item; the build now corrects that item, which
      no case bills (the third pool), at attempt 0.

    The constructed fallback cases are CreditMemoItemTests'.
    """

    SEED = 484168
    VENDOR = "V031"
    SERVICE_POOL, ORDERED_POOL = 1, 2
    built: ClassVar[GeneratedWorld]
    built_planted: ClassVar[list[tuple[str, str]]]
    wave_d: ClassVar[GeneratedWorld]
    wave_d_planted: ClassVar[list[tuple[str, str]]]

    @classmethod
    def build(cls) -> tuple[GeneratedWorld, list[tuple[str, str]]]:
        """The complete world and the (vendor code, item number) of every order line a task or session planted."""
        planted: list[tuple[str, str]] = []
        real = add_credit_memos

        def spy(histories: Any, cases: Any, master_seed: int, history_lines: frozenset[str] | None = None) -> Any:
            histories = list(histories)
            assert history_lines is not None
            rows = histories[0].ledger.rows()
            numbers = {row.item_id: row.item_number for row in rows if isinstance(row, Item)}
            codes = {row.vendor_id: row.vendor_code for row in rows if isinstance(row, Vendor)}
            vendors = {row.po_id: codes[row.vendor_id] for row in rows if isinstance(row, PurchaseOrder)}
            planted.clear()
            planted.extend(
                (vendors[row.po_id], numbers[row.item_id])
                for row in rows
                if isinstance(row, PurchaseOrderLine) and row.po_line_id not in history_lines
            )
            return real(histories, cases, master_seed, history_lines)

        with mock.patch.object(build_module, "add_credit_memos", spy):
            generated = build_world("dev", cls.SEED)
        return generated, planted

    @classmethod
    def setUpClass(cls) -> None:
        cls.built, cls.built_planted = cls.build()
        wave_d_n5 = replace(c01.NEAR_MISS_NEEDS["N5"], second_group=False)
        with mock.patch.dict(c01.NEAR_MISS_NEEDS, {"N5": wave_d_n5}):
            cls.wave_d, cls.wave_d_planted = cls.build()

    def pools(
        self, generated: GeneratedWorld, planted: list[tuple[str, str]]
    ) -> dict[str, tuple[list[set[str]], set[str], set[str], set[str]]]:
        """Each vendor's four pools, worked out from the world, and the items its cases bill, hold and order."""
        corpus = generated.corpus
        found: dict[str, tuple[list[set[str]], set[str], set[str], set[str]]] = {}
        for code, profile in sorted(generated.world.profiles.items()):
            billed = {
                line["item_number"]
                for case in built_cases(generated)
                if case.params.vendor_code == code
                for line in case.invoice["lines"]
                if line["kind"] == "goods"
            }
            held = set(generated.world.reservations.get(code, {}))
            ordered = {item for vendor, item in planted if vendor == code}

            def plain(item: CatalogItem, vendor: str = code) -> bool:
                statement = corpus.term_in_force(vendor, Term("price", item.item_number), CALENDAR.history_start)
                return (
                    statement is not None
                    and statement.document.doc_kind == "price_schedule"
                    and isinstance(statement.value, Price)
                    and statement.value.unit_price_cents < PRICE_TOP_CENTS
                    and not corpus.statements(vendor, Term("tiers", item.item_number))
                )

            pools = [
                {item.item_number for item in group if plain(item) and item.item_number not in taken}
                for taken in (billed | held | ordered, billed | held)
                for group in (profile.catalog, profile.services)
            ]
            found[code] = (pools, billed, held, ordered)
        return found

    def chosen_pools(self, generated: GeneratedWorld, planted: list[tuple[str, str]]) -> dict[str, int]:
        """The pool each vendor's memo item comes from, asserting it is the vendor's first non-empty pool."""
        view = WorldView(generated.rows, generated.corpus, CONSTANTS)
        check_credit_memos(generated, view)
        self.assertEqual((generated.attempt, generated.rejected), (0, ()))
        corrected = corrected_items(generated)
        self.assertEqual(set(corrected), set(generated.world.profiles))
        chosen: dict[str, int] = {}
        for code, (pools, billed, held, _) in self.pools(generated, planted).items():
            index = next(position for position, pool in enumerate(pools) if pool)
            with self.subTest(vendor=code):
                self.assertIn(corrected[code], pools[index])
                self.assertNotIn(corrected[code], billed | held)
            chosen[code] = index
        self.assertEqual(set(chosen), set(generated.world.profiles))
        return chosen

    def test_each_vendor_corrects_an_item_of_its_first_non_empty_pool(self) -> None:
        chosen = self.chosen_pools(self.built, self.built_planted)
        # Ruling D54's lever binds on V031 (its near miss N5 takes a second product group): goods are left free.
        self.assertTrue(any(plan.second_group for plan in self.built.plan.vendors if plan.vendor_code == self.VENDOR))
        self.assertEqual(chosen[self.VENDOR], 0)
        # The premise: some vendor's cases take every plainly priced goods item, so its service item is corrected.
        service = sorted(code for code, index in chosen.items() if index == self.SERVICE_POOL)
        self.assertTrue(service, "seed 484168 no longer exercises the service-item pool")
        corrected = corrected_items(self.built)
        for code in service:
            services = {item.item_number for item in self.built.world.profiles[code].services}
            self.assertIn(corrected[code], services)

    def test_a_vendor_whose_cases_take_every_other_item_corrects_one_that_only_a_planted_order_names(self) -> None:
        """Wave D's plan of seed 484168: V031's cases take every plainly priced item but one a planted order names."""
        generated = self.wave_d
        self.assertFalse(
            any(plan.second_group for plan in generated.plan.vendors if plan.vendor_code == self.VENDOR),
            "the patched plan gives V031 no second product group",
        )
        chosen = self.chosen_pools(generated, self.wave_d_planted)
        pools, billed, held, ordered = self.pools(generated, self.wave_d_planted)[self.VENDOR]
        number = corrected_items(generated)[self.VENDOR]
        # The premise: the first two pools are empty, so the build falls back to an item a planted order names.
        self.assertEqual(pools[0] | pools[1], set(), "seed 484168 no longer exercises the fallback")
        self.assertEqual(chosen[self.VENDOR], self.ORDERED_POOL)
        self.assertEqual(pools[2] | pools[3], {number})
        self.assertIn(number, ordered)
        self.assertNotIn(number, billed | held)


class C05LaterAmendmentTests(unittest.TestCase):
    """Ruling D37 on a world of class C05, whose amendments lower prices that drafts may name.

    The world is built with every world check, so the check of amendment
    prices also judges the unregistered near-duplicate drafts of class C05
    (priced by the class module, 3 to 30 percent below the price in force).
    """

    SEED = 403033
    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", cls.SEED, classes=("C05",))

    def test_only_the_later_amendments_of_c05_b_raise_a_registered_price(self) -> None:
        generated = self.generated
        corpus, plans = generated.corpus, generated.world.plans.values()
        later = c05b_later_amendments(generated)
        self.assertEqual(len(later), sum(built.task.variant == "C05-b" for built in generated.tasks))
        self.assertEqual(len(later), 2)
        judged = price_raise_problems(corpus, plans)
        for document_id in later:
            entry = corpus.registry[document_id]
            self.assertTrue(entry.countersigned)
            label, vendor = corpus.document(document_id).label, corpus.vendor_code_of(document_id)
            self.assertTrue(any(problem.startswith(f"{vendor}: {label} states") for problem in judged), judged)
        # With the exemption, no amendment document raises a price, registered or not: class C05 prices its
        # near-duplicate drafts below the price in force too, so the world check passes on the world as built.
        self.assertEqual(price_raise_problems(corpus, plans, later), [])
        view = WorldView(generated.rows, corpus, CONSTANTS)
        check_price_raises(generated, view)
        # The check judges those near-duplicate drafts: one that raised a price would stop the build.
        code, plan, decoy, index, price = next(
            (code, plan, decoy, index, statement.value.unit_price_cents)
            for code, plan in sorted(generated.world.plans.items())
            for decoy in plan.decoys
            if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is not None
            for index, row in enumerate(decoy.replacement.rows)
            if isinstance(row, PriceRow)
            and (
                statement := corpus.term_in_force(
                    code, Term("price", row.item.item_number), decoy.stated_effective_from
                )
            )
            is not None
            and isinstance(statement.value, Price)
        )
        assert decoy.replacement is not None
        rows = list(decoy.replacement.rows)
        changed = rows[index]
        assert isinstance(changed, PriceRow)
        rows[index] = replace(changed, unit_price_cents=price + 1)
        # A near-duplicate's rows are its replacement's rows, every one a price row (contracts.DraftAmendmentDecoy).
        price_rows = tuple(row for row in rows if isinstance(row, PriceRow))
        self.assertEqual(len(price_rows), len(rows))
        raised = replace(decoy, rows=price_rows, replacement=replace(decoy.replacement, rows=tuple(rows)))
        plans_raised = {
            **generated.world.plans,
            code: replace(plan, decoys=tuple(raised if each is decoy else each for each in plan.decoys)),
        }
        broken = replace(generated, world=replace(generated.world, plans=plans_raised))
        with self.assertRaisesRegex(
            GenerationError, f"{code}: the unregistered draft Amendment {decoy.number} states .* a price above"
        ):
            check_price_raises(broken, view)

    def test_a_draft_on_an_item_an_amendment_lowered_is_priced_again_before_the_corpus(self) -> None:
        generated = self.generated
        drawn = build_module._contracts(generated.plan, build_module.attempt_seed(self.SEED, generated.attempt)).plans
        repriced = 0
        for code, decoy, row, price, text in plain_draft_rows(generated):
            number = row.item.item_number
            with self.subTest(vendor=code, item=number):
                self.assertTrue(70 * price <= 100 * row.unit_price_cents <= 97 * price, (row, price))
                self.assertIn(money(row.unit_price_cents), text)
            [before] = [
                d for d in drawn[code].decoys if isinstance(d, DraftAmendmentDecoy) and d.number == decoy.number
            ]
            repriced += before.rows != decoy.rows
        self.assertGreaterEqual(repriced, 1)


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
            generate(5, fresh)
            with contextlib.redirect_stdout(io.StringIO()):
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
