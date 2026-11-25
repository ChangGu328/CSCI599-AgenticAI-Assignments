"""Tests of stage I's distractors: near-duplicates and decoys of the corpus (evals/world/distractors.py).

They serve the test-set specification (SPEC, version 4) 3.1, 5.2 H4, 6.5 and
the class Hard lines of 6.3 (C03), 6.4 (C04) and 6.10 (C10), checker rows
C-03 and C-11 of 12.3, contract 6.1 and 11.7, and coordinator rulings D37,
D55, D56 and D66 to D70:

- every gold section of a complete world that lies in a vendor document has
  a near-duplicate in another vendor's documents, recomputed here from the
  section texts under the rule as the corpus manifest states it (token sets,
  numbers and names masked, Jaccard of at least 17/20), and the manifest
  lists that pair; payables-policy sections are exempt;
- unregistered decoy near-duplicates exist for at least 30 percent of the
  gold sections (denominator: every distinct gold section of the tasks and
  sessions, payables-policy sections included), both in other vendors'
  documents and in the gold section's own vendor's;
- the stage I documents never govern and never change a gold value: the gold,
  task metadata and sequence documents of a world built with both hooks are
  equal to those of the same seed built without them, every registered
  document keeps its id, number and text, and the registry is unchanged;
- every price a stage I document states: 1.00 to 2,000.00 USD (D55); a row
  names an untiered item 3 to 30 percent below its price in force on the
  stated date (D37, D69), the C03 Hard-line row at the invoiced price and a
  C10 Hard-line row of an item of 1.00 to 1.03 USD at its price in force
  excepted, and any other row of such an item left out; no case bills a
  price that its own vendor's stage I document states for the item (D56);
  the manifest lists as statements only the vendor's own items;
- D66: every corpus-manifest decoy statement is read back from its
  document's text (an item number, a vendor part number, or a line reference
  that the vendor's agreement Section 4.2 defines), by a reader written here;
  a copied line-reference row of another vendor records nothing and keeps
  its reference; a substitute for a charge-word row never keeps a charge
  word;
- D67: exactly 4 of the 10 C05 tasks have an unregistered amendment that
  prices their item or near-duplicates their gold section, counted here over
  every unregistered amendment of any vendor; no stage I amendment prices a
  C05 item or near-duplicates a C05 gold section, and no plain draft prices
  an item of a schedule that a registered amendment restates;
- the class Hard lines: each C03 task's (C03-a, C03-b and C03-c, D68) gold
  price section is copied into other vendors' unregistered price schedules
  that state the invoiced price; each C04 task's tier table has a
  near-duplicate tier table in another vendor's documents; each C10 task's
  gold price section is copied into other vendors' documents that state the
  billed pack unit at other factors, each read from the copy's text;
- D70: a copy that uses "the Agreement" names the agreement it means;
- the copies: names and letters, left-out rows, restated rows, pack factors,
  the terms proposals' titles of contract 11.2, and the corpus numbering that
  keeps every other document's number;
- the build's own check (check_distractors) refuses a world where any rule
  above fails, each shown through a labelled test double, and a late refusal
  costs one attempt.

Standard library only (no rendering). Every seed is below 2**32 and fixed here
(SPEC 8, rule S3).

Checks: T-EVAL-04
"""

import collections
import functools
import re
import sys
import unittest
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import (  # noqa: E402
    distractors,
    foundations,
    ids,
    invariants,
)
from evals.world.build import BuiltCase, GeneratedWorld, GenerationError, build_world  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    CatalogItem,
    ContractPlan,
    DecoyPlan,
    DraftAmendmentDecoy,
    PackSize,
    Price,
    PriceRow,
    ScheduleReplacement,
    StageIDocument,
    Term,
    TierTable,
)
from evals.world.emit import (  # noqa: E402
    gold_document,
    metadata_document,
    session_gold_document,
    session_metadata_document,
)
from evals.world.foundations import build_corpus  # noqa: E402
from evals.world.model import Document, Section  # noqa: E402
from evals.world.planner import Plan  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import ScenarioError, WorldBuild  # noqa: E402
from evals.world.wording import money, money_in_words, price_table  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 609_000
SECOND_SEED = 609_001
PARTIAL_SEED = 609_002

# The rule as the corpus manifest states it, written again here from its text (corpus.NEAR_DUPLICATE_RULE).
_WORD = re.compile(r"[a-z0-9]+")
_DIGIT = re.compile(r"[0-9]")
_NUMBER_WORDS = frozenset(
    {
        "zero",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
        "hundred",
        "thousand",
        "million",
        "billion",
        "half",
    }
)
_MONEY_TEXT = re.compile(r"USD ([0-9][0-9,]*\.[0-9]{2})")
# A unit price: "USD x per <unit>" in prose and tier rows, "| USD x |" in a pipe table (no freight limit).
_UNIT_PRICE_TEXT = re.compile(r"USD ([0-9][0-9,]*\.[0-9]{2}) per [A-Z]+|\| USD ([0-9][0-9,]*\.[0-9]{2}) \|")


def rule_tokens(text: str, names: frozenset[str]) -> frozenset[str]:
    """The stored rule's token set: runs of lowercase letters and digits; numbers '#', name words '@'."""
    found = set()
    for token in _WORD.findall(text.lower()):
        if _DIGIT.search(token) or token in _NUMBER_WORDS:
            found.add("#")
        elif token in names:
            found.add("@")
        else:
            found.add(token)
    return frozenset(found)


def at_threshold(left: frozenset[str], right: frozenset[str]) -> bool:
    union = len(left | right)
    return union > 0 and len(left & right) * 20 >= 17 * union


def name_set(generated: GeneratedWorld) -> frozenset[str]:
    """The masked words, from the rule's text: the company's and vendors' names and part-number prefixes."""
    plans = generated.world.plans.values()
    texts = [generated.world.constants.company_name, *(plan.party.vendor_name for plan in plans)]
    texts += [item.vendor_part_number.split("-")[0] for plan in plans for item in plan.items]
    return frozenset(token for text in texts for token in _WORD.findall(text.lower()))


_PACKS = re.compile(
    r"one ([A-Z]+) holds ([0-9]+) [A-Z]+|\(([A-Z]+)\) of ([0-9]+) [A-Z]+|\(([A-Z]+)\) holds [a-z -]+ \(([0-9]+)\)"
)


def pack_statements(text: str) -> list[tuple[str, str]]:
    """Every (pack unit, factor) a text states, in the three forms the contract wording uses."""
    found = []
    for match in _PACKS.finditer(text):
        groups = [group for group in match.groups() if group is not None]
        found.append((groups[0], groups[1]))
    return found


_UNIT_CODES = ("EA", "CS", "BX", "PK", "KG", "BG", "M", "RL", "MO")


def defined_term_problems(text: str) -> list[str]:
    """The parties, Products, unit codes and Agreement a text uses without defining them, read here (F4, D46, D70)."""
    sentences = re.findall(r"Unit codes: [^.]*\.", text)
    defined = {code for sentence in sentences for code in re.findall(r"\b([A-Z]{1,2})\b", sentence)}
    rest = re.sub(r"Unit codes: [^.]*\.", " ", text)
    problems = [
        f"unit code {code}"
        for code in _UNIT_CODES
        if re.search(rf"(?<![A-Za-z0-9]){code}(?![A-Za-z0-9])", rest) and code not in defined
    ]
    if re.search(r"\bBuyer\b", text) and not re.search(r"\(the Buyer\)|\bthe Buyer is\b", text):
        problems.append("Buyer")
    if re.search(r"\bSupplier\b", text) and not re.search(r"\(the Supplier\)|\bthe Supplier is\b", text):
        problems.append("Supplier")
    if re.search(r"\bProducts?\b", text) and "Products means the goods" not in text:
        problems.append("Products")
    if re.search(r"\b[Tt]h(?:e|is) Agreement\b", text) and not re.search(
        r"\(the Agreement\)|\bthe Agreement is Master Agreement No\. AGR-[0-9]+", text
    ):
        problems.append("Agreement")
    return problems


def line_definitions(generated: GeneratedWorld, vendor_code: str) -> dict[str, str]:
    """The line references the vendor's registered Section 4.2 defines, each with its item, read from the text."""
    corpus = generated.corpus
    found: dict[str, str] = {}
    for section in corpus.sections:
        if section.section_number != "4.2" or corpus.vendor_code_of(section.document_id) != vendor_code:
            continue
        if corpus.is_decoy(section.document_id):
            continue
        for item, reference in re.findall(r"refers to item ([0-9]{7}),.*?as line ([A-Z]-[0-9]+)\.", section.body):
            found[reference] = item
    return found


def named_prices(generated: GeneratedWorld, vendor_code: str, body: str) -> list[tuple[str, int, str]]:
    """Every (item, cents, line) a section body prices by naming one item, read here (D66).

    A line names an item by its item number or vendor part number (any
    vendor's), or by a line reference that the document vendor's Section 4.2
    defines; it states its price as its one money text (a pipe row: the Unit
    price cell).
    """
    parts = {
        item.vendor_part_number: item.item_number for plan in generated.world.plans.values() for item in plan.items
    }
    numbers = {item.item_number for plan in generated.world.plans.values() for item in plan.items}
    lines_of = line_definitions(generated, vendor_code)
    found = []
    header: list[str] | None = None
    for line in body.split("\n"):
        cells = line.split(" | ")
        if "Unit price" in cells:
            header = cells
            continue
        named = {number for number in re.findall(r"(?<![\w-])([0-9]{7})(?![\w-])", line) if number in numbers}
        named |= {
            parts[part] for part in re.findall(r"(?<![\w-])([A-Z]{2,5}-[0-9]{5}[A-Z]?)(?![\w-])", line) if part in parts
        }
        named |= {lines_of[ref] for ref in re.findall(r"(?<![\w-])([A-Z]-[0-9]+)(?![\w-])", line) if ref in lines_of}
        if len(named) != 1 or "percent" in line:
            continue
        place = cells[header.index("Unit price")] if header is not None and len(cells) == len(header) else line
        amounts = _MONEY_TEXT.findall(place)
        if len(amounts) == 1:
            found.append((named.pop(), cents_of(amounts[0]), line))
    return found


def item_row_lines(generated: GeneratedWorld, code: str, gold: Section, item: str, body: str) -> list[str]:
    """The lines of a copy's body that state an item's row: by its number, or at the number of its line reference.

    A copy keeps a line reference's number and may change its letter; the
    gold section names the item by a line reference that its vendor's
    Section 4.2 defines, or by its number.
    """
    references = {ref for ref, lined in line_definitions(generated, code).items() if lined == item}
    numbers = {ref.split("-")[1] for ref in references if re.search(rf"(?<![\w-]){ref}(?![\w-])", gold.body)}
    return [
        line
        for line in body.split("\n")
        if re.search(rf"(?<![\w-]){item}(?![\w-])", line)
        or any(re.match(rf"(?:Line )?[A-Z]-{number}(?![\w-])", line) for number in numbers)
    ]


def line_pack(copy: distractors.Copy, item_number: str) -> PackSize | None:
    """The pack a copy records for an item's row."""
    return next(row.pack for row in (*copy.rows, *copy.other_prices) if row.item.item_number == item_number)


def cents_of(text: str) -> int:
    whole, fraction = text.replace(",", "").split(".")
    return int(whole) * 100 + int(fraction)


def cases(generated: GeneratedWorld) -> list[tuple[str, BuiltCase]]:
    found: list[tuple[str, BuiltCase]] = [(built.task.task_id, built.case) for built in generated.tasks]
    for built in generated.sequences:
        found += [(f"{built.sequence.sequence_id}/{index}", case) for index, case in enumerate(built.sessions, 1)]
    return found


def gold_sections(generated: GeneratedWorld) -> dict[str, Section]:
    found: dict[str, Section] = {}
    for _, case in cases(generated):
        for need in case.evaluation.needs:
            found[need.section.section_id] = need.section
    return found


# check_distractors does not read the world view; the tests pass none.
NO_VIEW: WorldView = None  # type: ignore[assignment]


def _no_check(generated: GeneratedWorld, view: object) -> None:
    del generated, view


_BUILT: dict[int, GeneratedWorld | GenerationError] = {}


def world(seed: int) -> GeneratedWorld:
    """A complete world of the seed, built with both stage I hooks (a refusal is kept too, and raised again)."""
    if seed not in _BUILT:
        try:
            _BUILT[seed] = build_world("dev", seed)
        except GenerationError as error:
            _BUILT[seed] = error
    built = _BUILT[seed]
    if isinstance(built, GenerationError):
        raise built
    return built


@functools.cache
def world_without_stage_i(seed: int) -> GeneratedWorld:
    """The same seed built with no stage I document: both hooks and the stage I check replaced by test doubles."""

    def no_hook(*args: object) -> None:
        del args

    def no_late_hook(*args: object) -> bool:
        del args
        return False

    with (
        mock.patch("evals.world.build.add_distractors", no_hook),
        mock.patch("evals.world.build.add_late_distractors", no_late_hook),
        mock.patch.object(distractors, "check_distractors", _no_check),
    ):
        return build_world("dev", seed)


def stage_i(generated: GeneratedWorld) -> list[tuple[str, StageIDocument]]:
    return [
        (code, decoy)
        for code in sorted(generated.world.plans)
        for decoy in generated.world.plans[code].decoys
        if isinstance(decoy, StageIDocument)
    ]


class NearDuplicateTests(unittest.TestCase):
    """SPEC H4 first bullet and contract 6.1: every gold vendor section has another vendor's near-duplicate."""

    def test_every_gold_vendor_section_has_another_vendors_near_duplicate(self) -> None:
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            names = name_set(generated)
            corpus = generated.corpus
            sections = [
                (
                    section,
                    corpus.vendor_code_of(section.document_id),
                    rule_tokens(f"{section.heading}\n{section.body}", names),
                )
                for section in corpus.sections
                if corpus.vendor_code_of(section.document_id) is not None
            ]
            stored = {
                frozenset({(pair.first.section_id), (pair.second.section_id)}) for pair in corpus.near_duplicate_pairs
            }
            checked = 0
            for section in gold_sections(generated).values():
                code = corpus.vendor_code_of(section.document_id)
                if code is None:
                    continue
                checked += 1
                tokens = rule_tokens(f"{section.heading}\n{section.body}", names)
                partners = [
                    other
                    for other, other_code, other_tokens in sections
                    if other_code != code and at_threshold(tokens, other_tokens)
                ]
                self.assertTrue(partners, f"{seed}: gold section {section.section_id} has no near-duplicate")
                for other in partners:
                    self.assertIn(frozenset({section.section_id, other.section_id}), stored)
            self.assertGreater(checked, 80)

    def test_the_hook_closes_the_gap_that_the_contract_phases_leave(self) -> None:
        bare = world_without_stage_i(SEED)
        missing = [
            section
            for section in gold_sections(bare).values()
            if bare.corpus.vendor_code_of(section.document_id) is not None
            and not bare.corpus.near_duplicates_of(section)
        ]
        self.assertGreater(len(missing), 20, "the contract phases alone leave gold sections without near-duplicates")
        generated = world(SEED)
        for section in missing:
            self.assertTrue(generated.corpus.near_duplicates_of(generated.corpus.section(section.section_id)))

    def test_decoys_reach_30_percent_of_the_gold_sections_both_ways(self) -> None:
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            corpus = generated.corpus
            names = name_set(generated)
            gold = gold_sections(generated)
            decoy_sections = [
                (corpus.vendor_code_of(section.document_id), rule_tokens(f"{section.heading}\n{section.body}", names))
                for section in corpus.sections
                if corpus.vendor_code_of(section.document_id) is not None and corpus.is_decoy(section.document_id)
            ]
            other = own = 0
            for section in gold.values():
                code = corpus.vendor_code_of(section.document_id)
                if code is None:
                    continue
                tokens = rule_tokens(f"{section.heading}\n{section.body}", names)
                other += any(vendor != code and at_threshold(tokens, t) for vendor, t in decoy_sections)
                own += any(vendor == code and at_threshold(tokens, t) for vendor, t in decoy_sections)
            self.assertGreaterEqual(other * 10, 3 * len(gold), f"{seed}: {other} of {len(gold)}")
            self.assertGreaterEqual(own * 10, 3 * len(gold), f"{seed}: {own} of {len(gold)}")
            self.assertEqual(distractors.decoy_rates(generated), (len(gold), other, own))

    def test_every_copy_reaches_the_threshold_against_its_source(self) -> None:
        generated = world(SEED)
        corpus = generated.corpus
        names = name_set(generated)
        for code, decoy in stage_i(generated):
            document = corpus.document_by_label(code, decoy.label)
            for (number, _, _, _), copied in zip(decoy.sections, decoy.near_duplicate_of, strict=True):
                if copied is None:
                    # A draft amendment's parties and effect section, or a proposal's parties and definitions.
                    self.assertEqual(number, "1")
                    self.assertIn(decoy.sections[0][1], ("Parties and effect", "Parties and definitions"))
                    continue
                source_code, label, source_number = copied
                copy = corpus.section_by_number(document.document_id, number)
                source = corpus.section_by_number(
                    corpus.document_by_label(source_code, label).document_id, source_number
                )
                self.assertFalse(corpus.is_decoy(source.document_id))
                self.assertEqual(copy.heading.split()[0], source.heading.split()[0])
                self.assertTrue(
                    at_threshold(
                        rule_tokens(f"{copy.heading}\n{copy.body}", names),
                        rule_tokens(f"{source.heading}\n{source.body}", names),
                    )
                )
                if source_code == code:
                    # A vendor copies its own sections only in its own draft amendment (kind 2).
                    self.assertEqual((decoy.doc_kind, decoy.hard_line), ("amendment", None))

    def test_a_development_run_with_some_classes_gets_the_documents(self) -> None:
        generated = build_world("dev", PARTIAL_SEED, classes=("C03", "C10"))
        self.assertTrue(stage_i(generated))
        late = [decoy for _, decoy in stage_i(generated) if decoy.late]
        lines = collections.Counter(decoy.hard_line.split()[0] for decoy in late if decoy.hard_line)
        # D68: every C03 task's Hard line, two copies each.
        self.assertEqual(lines, {"C03-a": 12, "C03-b": 4, "C03-c": 4, "C10": 20})


class NoGoldChangeTests(unittest.TestCase):
    """Stage I documents never govern: gold, metadata, registry and registered text equal a world without them."""

    def test_gold_and_metadata_equal_the_world_without_stage_i(self) -> None:
        generated, bare = world(SEED), world_without_stage_i(SEED)
        self.assertEqual(generated.attempt, bare.attempt)
        for built, other in zip(generated.tasks, bare.tasks, strict=True):
            task = built.task
            self.assertEqual(
                gold_document(generated, built.case, task.class_id, task.variant, task.near_miss),
                gold_document(bare, other.case, task.class_id, task.variant, task.near_miss),
            )
            self.assertEqual(metadata_document(generated, built), metadata_document(bare, other))
        for sequence, other_sequence in zip(generated.sequences, bare.sequences, strict=True):
            for number in (1, 2):
                self.assertEqual(
                    session_gold_document(generated, sequence, number),
                    session_gold_document(bare, other_sequence, number),
                )
                self.assertEqual(
                    session_metadata_document(generated, sequence, number),
                    session_metadata_document(bare, other_sequence, number),
                )

    def test_registered_documents_and_the_registry_are_unchanged(self) -> None:
        generated, bare = world(SEED), world_without_stage_i(SEED)
        before = {document.document_id: document for document in bare.corpus.documents}
        after = {document.document_id: document for document in generated.corpus.documents}
        self.assertEqual(generated.corpus.registry, bare.corpus.registry)
        for document_id, document in before.items():
            self.assertEqual(after[document_id], document, document.label)
        added = set(after) - set(before)
        self.assertTrue(added)
        self.assertTrue(all(generated.corpus.is_decoy(document_id) for document_id in added))
        kinds = {after[document_id].doc_kind for document_id in added}
        self.assertEqual(kinds, {"price_schedule", "amendment"})

    def test_the_rebuilt_corpus_keeps_every_earlier_document(self) -> None:
        generated = world(SEED)
        plans = tuple(
            replace(
                plan,
                decoys=tuple(decoy for decoy in plan.decoys if not (isinstance(decoy, StageIDocument) and decoy.late)),
            )
            for _, plan in sorted(generated.world.plans.items())
        )
        early = build_corpus(generated.attempt_seed, generated.world.constants, generated.world.calendar, plans)
        final = {document.document_id: document for document in generated.corpus.documents}
        for document in early.documents:
            self.assertEqual(final[document.document_id], document)
        self.assertGreater(len(final), len(early.documents))

    def test_the_build_is_deterministic(self) -> None:
        first = world(SECOND_SEED)
        again = build_world("dev", SECOND_SEED)
        self.assertEqual(stage_i(first), stage_i(again))
        self.assertEqual(first.corpus.manifest(), again.corpus.manifest())


class PriceRuleTests(unittest.TestCase):
    """D37, D55, D56 and D69 over every price a stage I document states, read again here from the corpus."""

    def test_every_price_lies_in_range_and_below_its_price_in_force(self) -> None:
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            corpus = generated.corpus
            owners = {item.item_number: code for code, plan in generated.world.plans.items() for item in plan.items}
            invoiced: dict[str, tuple[str, int]] = {}
            packed: dict[str, str] = {}
            for built in generated.tasks:
                parameters: Any = built.case.scenario.parameters
                if built.task.class_id == "C03":
                    line = built.case.scenario.invoice.lines[int(parameters["anomalous_line"]) - 1]
                    assert line.item is not None
                    invoiced[f"{built.task.variant} {built.task.task_id}"] = (
                        line.item.item_number,
                        int(parameters["billed_price_cents"]),
                    )
                elif built.task.class_id == "C10":
                    packed[f"C10 {built.task.task_id}"] = str(parameters["item_number"])
            restated = 0
            for code, decoy in stage_i(generated):
                text = corpus.document_by_label(code, decoy.label).full_text
                for match in _UNIT_PRICE_TEXT.finditer(text):
                    self.assertTrue(100 <= cents_of(match.group(1) or match.group(2)) <= 200_000, text)
                for row in (*decoy.rows, *decoy.other_prices):
                    owner = owners[row.item.item_number]
                    if row in decoy.rows:
                        self.assertEqual(owner, code, "the statements name the vendor's own items")
                    self.assertFalse(corpus.statements(owner, Term("tiers", row.item.item_number)))
                    key = (row.item.item_number, row.unit_price_cents)
                    if decoy.doc_kind == "price_schedule" and invoiced.get(decoy.hard_line or "") == key:
                        # SPEC 6.3 Hard (D68) over D37 and D69: the invoiced price, in a price proposal only.
                        continue
                    statement = corpus.term_in_force(
                        owner, Term("price", row.item.item_number), decoy.stated_effective_from
                    )
                    self.assertIsNotNone(statement)
                    assert statement is not None and isinstance(statement.value, Price)
                    base = statement.value.unit_price_cents
                    if row.unit_price_cents == base:
                        # D69: only a C10 Hard-line row of an item of 1.00 to 1.03 USD, whose price follows its factor.
                        restated += 1
                        self.assertEqual(packed.get(decoy.hard_line or ""), row.item.item_number, decoy.label)
                        self.assertLess(base, 104, "a row is restated only where no decoy price exists")
                        continue
                    self.assertLessEqual(row.unit_price_cents * 100, base * 97)
                    self.assertGreaterEqual(row.unit_price_cents * 100, base * 70)
            self.assertLess(restated, 5)

    def test_every_price_a_stage_i_text_names_is_recorded_and_below_its_price_in_force(self) -> None:
        # D66 and D69, read from the texts with this module's own reader: what a stage I document's text prices by
        # naming an item is exactly what it records, and every such price is 3 to 30 percent below the item's price
        # in force on the stated date (the Hard-line rows of SPEC 6.3 and 6.10 excepted, as above).
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            corpus = generated.corpus
            owners = {item.item_number: code for code, plan in generated.world.plans.items() for item in plan.items}
            checked = 0
            for code, decoy in stage_i(generated):
                read = {
                    (item, cents)
                    for _, _, body, _ in decoy.sections
                    for item, cents, _ in named_prices(generated, code, body)
                }
                recorded = {(row.item.item_number, row.unit_price_cents) for row in decoy.rows}
                recorded |= {
                    (row.item.item_number, row.unit_price_cents)
                    for row in decoy.other_prices
                    if owners[row.item.item_number] != code
                }
                self.assertEqual(read, recorded, f"{decoy.label} of {code}")
                for item, cents in read:
                    if decoy.hard_line is not None:
                        continue
                    statement = corpus.term_in_force(owners[item], Term("price", item), decoy.stated_effective_from)
                    assert statement is not None and isinstance(statement.value, Price)
                    base = statement.value.unit_price_cents
                    self.assertTrue(base * 70 <= cents * 100 <= base * 97, (decoy.label, item, cents, base))
                    checked += 1
            self.assertGreater(checked, 500)

    def test_no_case_bills_a_price_of_its_own_vendors_stage_i_document(self) -> None:
        generated = world(SEED)
        own: dict[tuple[str, str], set[int]] = collections.defaultdict(set)
        for code, decoy in stage_i(generated):
            for row in (*decoy.rows, *decoy.other_prices):
                own[(code, row.item.item_number)].add(row.unit_price_cents)
        for _, case in cases(generated):
            for line in case.scenario.invoice.lines:
                if line.item is None or line.unit_price_cents is None:
                    continue
                code = case.params.vendor_code
                self.assertNotIn(line.unit_price_cents, own.get((code, line.item.item_number), set()))

    def test_the_manifest_lists_the_vendors_own_items_only(self) -> None:
        generated = world(SEED)
        manifest: Any = generated.corpus.manifest()
        owners = {item.item_number: code for code, plan in generated.world.plans.items() for item in plan.items}
        labels = {(code, decoy.label) for code, decoy in stage_i(generated)}
        listed = 0
        for entry in manifest["decoys"]:
            if (entry["vendor_code"], entry["label"]) not in labels:
                continue
            for statement in entry["statements"]:
                listed += 1
                self.assertEqual(owners[statement["item_number"]], entry["vendor_code"])
        self.assertGreater(listed, 100)


class HardLineTests(unittest.TestCase):
    """SPEC 6.3, 6.4 and 6.10 Hard, read from the texts of other vendors' documents."""

    def test_c03_other_vendors_schedules_state_the_invoiced_price(self) -> None:
        # D68: SPEC 6.3 Hard binds every C03 task, C03-a, C03-b and C03-c alike.
        generated = world(SEED)
        corpus = generated.corpus
        found: collections.Counter[str] = collections.Counter()
        for built in generated.tasks:
            if built.task.class_id != "C03":
                continue
            parameters: Any = built.case.scenario.parameters
            line = built.case.scenario.invoice.lines[int(parameters["anomalous_line"]) - 1]
            assert line.item is not None
            billed = int(parameters["billed_price_cents"])
            section = next(
                need.section
                for need in built.case.evaluation.needs
                if need.case_line is not None
                and need.term is not None
                and need.term.item_number == line.item.item_number
            )
            writers = set()
            for other in corpus.near_duplicates_of(section):
                document = corpus.document(other.document_id)
                code = corpus.vendor_code_of(document.document_id)
                if code == built.task.vendor_code or not corpus.is_decoy(document.document_id):
                    continue
                if document.doc_kind != "price_schedule":
                    continue
                rows = item_row_lines(generated, built.task.vendor_code, section, line.item.item_number, other.body)
                if any(_MONEY_TEXT.findall(row) == [money(billed).removeprefix("USD ")] for row in rows):
                    writers.add(code)
            self.assertGreaterEqual(len(writers), 2, built.task.task_id)
            found[built.task.variant] += 1
        self.assertEqual(found, {"C03-a": 6, "C03-b": 2, "C03-c": 2})

    def test_c04_other_vendors_hold_near_duplicate_tier_tables(self) -> None:
        generated = world(SEED)
        corpus = generated.corpus
        checked = 0
        for built in generated.tasks:
            if built.task.class_id != "C04":
                continue
            for need in built.case.evaluation.needs:
                if need.term is None or need.term.kind != "tiers":
                    continue
                tables = [
                    other
                    for other in corpus.near_duplicates_of(need.section)
                    if corpus.vendor_code_of(other.document_id) != built.task.vendor_code
                    and len(_MONEY_TEXT.findall(other.body)) >= 2
                    and " tier " in other.body
                ]
                # SPEC 6.4 Hard in the plural: "Other vendors hold near-duplicate tier tables".
                holders = {corpus.vendor_code_of(other.document_id) for other in tables}
                self.assertGreaterEqual(len(holders), 2, built.task.task_id)
                checked += 1
        self.assertEqual(checked, 10)

    def test_c10_other_vendors_state_other_factors(self) -> None:
        generated = world(SEED)
        corpus = generated.corpus
        found = 0
        for built in generated.tasks:
            if built.task.class_id != "C10":
                continue
            parameters: Any = built.case.scenario.parameters
            item, uom, factor = parameters["item_number"], parameters["billed_uom"], int(parameters["factor"])
            section = next(
                need.section
                for need in built.case.evaluation.needs
                if need.term is not None and need.term.item_number == item
            )
            factors, writers = set(), set()
            for other in corpus.near_duplicates_of(section):
                code = corpus.vendor_code_of(other.document_id)
                if code == built.task.vendor_code or not corpus.is_decoy(other.document_id):
                    continue
                # The copy's row of the item, by its number or at its line reference's number (D66: a row by
                # another vendor's line reference records nothing), read from the text.
                for text_line in item_row_lines(generated, built.task.vendor_code, section, item, other.body):
                    stated = {int(value) for unit, value in pack_statements(text_line) if unit == uom}
                    factors |= stated
                    if stated - {factor}:
                        writers.add(code)
            # SPEC 6.10 Hard in the plural: conversion statements with other factors in other vendors' documents.
            self.assertGreaterEqual(len(factors - {factor}), 2, built.task.task_id)
            self.assertGreaterEqual(len(writers), 2, built.task.task_id)
            found += 1
        self.assertEqual(found, 10)


class CopyTests(unittest.TestCase):
    """The copy rules: names, letters, left-out and restated rows, packs, terms proposals and numbering."""

    generated: ClassVar[GeneratedWorld]
    reading: ClassVar[distractors.Reading]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = world(SEED)
        cls.reading = distractors.read_contract(cls.generated.world)

    def source(self, predicate: Callable[[distractors.Source], bool]) -> distractors.Source:
        for source in distractors.candidates(self.reading):
            if predicate(source):
                return source
        self.fail("no candidate section fits")

    def test_another_vendors_copy_takes_its_name_and_a_free_letter(self) -> None:
        reading = self.reading
        source = self.source(lambda source: source.section.heading.startswith("Replacement of Schedule"))
        found = re.search(r"Schedule ([A-Z])", source.section.heading)
        assert found is not None
        letter = found.group(1)
        writer = next(
            plan
            for code, plan in sorted(reading.plans.items())
            if code != source.vendor_code and letter in {schedule.letter for schedule in plan.schedules}
        )
        day = reading.governing_days(source.document)[0]
        copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "test"))
        self.assertNotIn(f"Schedule {letter}", f"{copy.heading}\n{copy.body}")
        self.assertNotIn(reading.plans[source.vendor_code].party.vendor_name, copy.body)
        used = {schedule.letter for schedule in writer.schedules}
        for named in re.findall(r"\bSchedule ([A-Z])\b", f"{copy.heading}\n{copy.body}"):
            self.assertNotIn(named, used)

    def test_another_vendors_copy_names_the_writer_as_the_supplier(self) -> None:
        reading = self.reading
        source = self.source(lambda source: source.section.heading == "Unit prices")
        owner = reading.plans[source.vendor_code].party.vendor_name
        self.assertIn(f"the Supplier is {owner}", source.section.body)
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        day = reading.governing_days(source.document)[0]
        copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "w"))
        self.assertIn(f"the Supplier is {writer.party.vendor_name}", copy.body)
        self.assertNotIn(owner, copy.body)

    def test_a_tier_copy_names_an_untiered_item_of_its_writer(self) -> None:
        generated, reading = self.generated, self.reading
        checked = 0
        for code, decoy in stage_i(generated):
            for (_, heading, body, _), copied in zip(decoy.sections, decoy.near_duplicate_of, strict=True):
                if copied is None or not heading.startswith("Volume pricing"):
                    continue
                for number in re.findall(r"\bitem ([0-9]{7})\b", body):
                    owner = reading.owners[number]
                    self.assertEqual(owner, code, f"{decoy.label} of {code} names another vendor's item {number}")
                    self.assertFalse(reading.tiered(owner, number))
                    checked += 1
        self.assertGreater(checked, 0)

    def test_tiered_rows_are_left_out_and_cheap_rows_left_out(self) -> None:
        reading = self.reading
        source = self.source(
            lambda source: (
                source.section.heading == "Unit prices"
                and any(
                    reading.tiered(source.vendor_code, term.item_number)
                    for term in reading.corpus.terms_of(source.section)
                    if term.kind == "price"
                )
                and len([term for term in reading.corpus.terms_of(source.section) if term.kind == "price"]) > 2
            )
        )
        tiered = [
            term.item_number
            for term in reading.corpus.terms_of(source.section)
            if term.kind == "price" and reading.tiered(source.vendor_code, term.item_number)
        ]
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        day = reading.governing_days(source.document)[0]
        copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "test"))
        for number in tiered:
            self.assertNotIn(number, copy.body)
        self.assertEqual(distractors.decoy_range(103), (100, 99))
        self.assertEqual(distractors.decoy_range(10_000), (7_000, 9_700))
        self.assertIsNone(distractors.decoy_price(Stream(1, "x"), 103))

    def test_a_pack_is_stated_at_another_factor_in_the_rows_own_style(self) -> None:
        reading = self.reading

        def priced(source: distractors.Source) -> bool:
            return any(
                term.kind == "price" and not reading.tiered(source.vendor_code, term.item_number)
                for term in reading.corpus.terms_of(source.section)
            )

        for style_name, opening in (("pipe", "Row | Item number"), ("prose", "Row 1: ")):

            def fits(source: distractors.Source, opening: str = opening) -> bool:
                body = source.section.body
                return source.section.heading == "Unit prices" and body.startswith(opening) and priced(source)

            source = self.source(fits)
            terms = [
                term
                for term in reading.corpus.terms_of(source.section)
                if term.kind == "price" and not reading.tiered(source.vendor_code, term.item_number)
            ]
            if not terms:
                continue
            item = reading.items[terms[0].item_number]
            pairs = {"EA": "CS", "KG": "BG", "M": "RL"}
            if item.base_uom not in pairs:
                continue
            wanted = PackSize(pairs[item.base_uom], 37)
            writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
            day = reading.governing_days(source.document)[0]
            copy = distractors.copy_section(
                reading, source, distractors.Writer(writer, day), Stream(1, "t"), pack_of={item.item_number: wanted}
            )
            line = next(line for line in copy.body.split("\n") if item.item_number in line)
            self.assertTrue(" 37 " in line or "thirty-seven" in line, (style_name, line))
            row = next(row for row in (*copy.rows, *copy.other_prices) if row.item == item)
            self.assertEqual(row.pack, wanted)

    def test_a_line_or_group_tier_table_without_decoy_tiers_is_not_copied(self) -> None:
        # D69: tier prices that name no item move 3 to 30 percent below the table's first tier, or the copy is not
        # written (no table keeps its registered prices).
        reading = self.reading

        def named_nothing(source: distractors.Source) -> bool:
            # Every tier table of the section names no item: a line reference, or a product group.
            text = f"{source.section.heading}\n{source.section.body}"
            tables = [
                value
                for _, value in reading.statements(source.vendor_code, source.section)
                if isinstance(value, TierTable)
            ]
            return bool(tables) and not any(
                table.scope_kind == "item" and re.search(rf"\bitem {table.scope}\b", text) for table in tables
            )

        source = self.source(named_nothing)
        day = reading.governing_days(source.document)[0]
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "g"))
        self.assertNotEqual(_MONEY_TEXT.findall(copy.body), _MONEY_TEXT.findall(source.section.body))
        # A test double: no tier prices fit below the first tier.
        with (
            mock.patch.object(distractors, "decoy_tiers", lambda *args, **kwargs: None),
            self.assertRaisesRegex(distractors.CopyError, "no decoy tiers below the first tier"),
        ):
            distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "g"))

    def test_a_fixed_price_is_stated_as_given(self) -> None:
        reading = self.reading
        source = self.source(lambda source: source.section.heading == "Unit prices")
        term = next(
            term
            for term in reading.corpus.terms_of(source.section)
            if term.kind == "price" and not reading.tiered(source.vendor_code, term.item_number)
        )
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        day = reading.governing_days(source.document)[0]
        copy = distractors.copy_section(
            reading, source, distractors.Writer(writer, day), Stream(1, "t"), price_of={term.item_number: 12_345}
        )
        line = next(line for line in copy.body.split("\n") if term.item_number in line)
        self.assertIn(money(12_345), line)

    def test_a_row_without_a_decoy_price_is_left_out_of_a_proposal_and_a_draft(self) -> None:
        # D69: a proposal's price lies 3 to 30 percent below the price in force like a draft's, so a row of an item of
        # 1.00 to 1.03 USD is left out of both; only a C10 Hard-line row, whose price follows its factor, states the
        # price in force.
        reading = self.reading
        source = self.source(lambda source: source.section.heading == "Unit prices" and "Row 2" in source.section.body)
        item = next(
            term.item_number
            for term in reading.corpus.terms_of(source.section)
            if term.kind == "price" and not reading.tiered(source.vendor_code, term.item_number)
        )
        real = reading.flat_price

        def cheap(vendor_code: str, item_number: str, day: date) -> int | None:  # test double: one item at 1.03 USD
            return 103 if item_number == item else real(vendor_code, item_number, day)

        day = reading.governing_days(source.document)[0]
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        packs = {"EA": "CS", "KG": "BG", "M": "RL", "MO": "CS"}
        wanted = PackSize(packs[reading.items[item].base_uom], 37)
        with mock.patch.object(reading, "flat_price", cheap):
            proposal = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "p"))
            draft = distractors.copy_section(
                reading, source, distractors.Writer(reading.plans[source.vendor_code], day), Stream(1, "p")
            )
            hard = distractors.copy_section(
                reading, source, distractors.Writer(writer, day), Stream(1, "p"), pack_of={item: wanted}
            )
        self.assertNotIn(item, proposal.body)
        self.assertNotIn(item, draft.body)
        self.assertNotIn(item, {row.item.item_number for row in (*proposal.rows, *proposal.other_prices)})
        line = next(line for line in hard.body.split("\n") if item in line)
        self.assertIn(money(103), line)
        self.assertIn(PriceRow(reading.items[item], 103, wanted), hard.other_prices)

    def test_a_tax_copy_is_an_unsigned_draft_amendment_of_the_writer(self) -> None:
        reading = self.reading
        source = self.source(lambda source: source.section.heading == "Taxes")
        placement = distractors.Placement(reading)
        day = reading.governing_days(source.document)[0]
        document = distractors.place_copy(placement, source, day, Stream(1, "tax"))
        assert document is not None
        writer = next(code for code, documents in placement.documents.items() if document in documents)
        plan = reading.plans[writer]
        self.assertEqual(document.doc_kind, "amendment")
        number = int(document.label.removeprefix("Amendment "))
        self.assertNotIn(number, {amendment.number for amendment in plan.amendments})
        self.assertNotIn(document.label, reading.labels(writer))
        self.assertEqual(
            document.title,
            f"Amendment {number} to Master Agreement No. {plan.party.agreement_number} (draft, not signed)",
        )
        (_, effect_heading, effect, _), (_, heading, body, topics) = document.sections
        self.assertEqual(effect_heading, "Parties and effect")
        self.assertTrue(effect.startswith(f"This Amendment {number} to Master Agreement No. "))
        self.assertIn(f"(the Supplier). It takes effect on {day.day} ", effect)
        self.assertEqual(document.near_duplicate_of, (None, source.address))
        self.assertEqual((heading, topics), ("Taxes", ("tax",)))
        self.assertEqual(
            body,
            source.section.body.replace(reading.plans[source.vendor_code].party.vendor_name, plan.party.vendor_name),
        )
        self.assertFalse(document.rows or document.other_prices)

    def test_a_charge_word_row_becomes_a_writers_item_without_a_charge_word(self) -> None:
        reading = self.reading

        def labelled(source: distractors.Source) -> bool:
            return source.section.heading == "Unit prices" and "Shipping label" in source.section.body

        source = self.source(labelled)
        day = reading.governing_days(source.document)[0]
        sellers = [
            plan
            for code, plan in sorted(reading.plans.items())
            if code != source.vendor_code
            and any(item.description.startswith("Shipping label") for item in plan.catalog)
        ]
        others = [
            plan
            for code, plan in sorted(reading.plans.items())
            if code != source.vendor_code
            and not any(item.description.startswith("Shipping label") for item in plan.items)
        ]
        self.assertTrue(sellers and others)
        labels = [
            term.item_number
            for term in reading.corpus.terms_of(source.section)
            if term.kind == "price" and reading.items[term.item_number].description.startswith("Shipping label")
        ]
        copy = distractors.copy_section(reading, source, distractors.Writer(others[0], day), Stream(1, "c"))
        self.assertNotIn("Shipping label", copy.body)
        for number in labels:
            self.assertNotIn(number, copy.body)
        # D66: a writer that sells shipping labels of its own still never states one in their place.
        copy = distractors.copy_section(reading, source, distractors.Writer(sellers[0], day), Stream(1, "c"))
        self.assertNotIn("Shipping label", copy.body)
        self.assertTrue(copy.rows)
        for row in copy.rows:
            self.assertIn(row.item, sellers[0].catalog)
            self.assertIsNone(distractors._CHARGE_WORD.search(row.item.description), row.item.description)
            self.assertIn(row.item.item_number, copy.body)
            base = reading.flat_price(sellers[0].party.vendor_code, row.item.item_number, day)
            assert base is not None
            self.assertTrue(base * 70 <= row.unit_price_cents * 100 <= base * 97)

    def charge_source(self, packed: bool) -> tuple[distractors.Source, str]:
        """A candidate section with a row of a charge-word item (stating a pack when packed), and that item."""
        reading = self.reading
        for source in distractors.candidates(reading):
            statements = reading.statements(source.vendor_code, source.section)
            packs = {term.item_number for term, _ in statements if term.kind == "pack"}
            for term, _ in statements:
                if (
                    term.kind == "price"
                    and distractors._CHARGE_WORD.search(reading.items[term.item_number].description)
                    and (term.item_number in packs) == packed
                    and source.section.heading == "Unit prices"
                ):
                    return source, term.item_number
        self.fail("no candidate section has such a charge-word row")

    def free_items(self, plan: ContractPlan, item_number: str, day: date, *, same_kind: bool) -> list[CatalogItem]:
        """The writer's items that can take a charge-word row's place: same unit, untiered, priced on the day."""
        reading, item = self.reading, self.reading.items[item_number]
        code = plan.party.vendor_code
        return [
            candidate
            for candidate in plan.catalog
            if candidate.base_uom == item.base_uom
            and not reading.tiered(code, candidate.item_number)
            and reading.flat_price(code, candidate.item_number, day) is not None
            and (distractors._kind_words(candidate.description) == distractors._kind_words(item.description))
            == same_kind
        ]

    def test_a_charge_word_row_keeps_its_pack_on_a_free_item_of_the_writer(self) -> None:
        reading = self.reading
        source, number = self.charge_source(packed=True)
        item = reading.items[number]
        pack = next(
            value
            for term, value in reading.statements(source.vendor_code, source.section)
            if term.kind == "pack" and term.item_number == number
        )
        assert isinstance(pack, PackSize)
        day = reading.governing_days(source.document)[0]
        old_line = next(line for line in source.section.body.split("\n") if number in line)
        prefix = distractors._row_line_prefix(old_line)
        assert prefix is not None

        def uncontradicted(plan: ContractPlan) -> bool:
            # The writer has items that can take the row's place, and its contract states no pack for any of them.
            code = plan.party.vendor_code
            pool = [
                *self.free_items(plan, number, day, same_kind=True),
                *self.free_items(plan, number, day, same_kind=False),
            ]
            return bool(pool) and not any(
                reading.corpus.statements(code, Term("pack", candidate.item_number)) for candidate in pool
            )

        writer = next(
            plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code and uncontradicted(plan)
        )
        code = writer.party.vendor_code

        def row_of(copy: distractors.Copy) -> tuple[str, PriceRow]:
            """The copy's line at the source row's place, and the writer's row it records there."""
            line = next(line for line in copy.body.split("\n") if distractors._row_line_prefix(line) == prefix)
            row = next(row for row in copy.rows if re.search(rf"\b{row.item.item_number}\b", line))
            return line, row

        for holds, expected in (({}, pack), ({candidate.item_number: "test" for candidate in writer.catalog}, None)):
            # A test double of the reservations: no case holds the writer's items, then every one of them.
            with mock.patch.object(reading, "reservations", {**reading.reservations, code: holds}):
                copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "k"))
            line, row = row_of(copy)
            self.assertIn(row.item, writer.catalog)
            self.assertEqual(row.item.base_uom, item.base_uom)
            self.assertEqual(row.pack, expected, line)
            stated = [] if expected is None else [(pack.pack_uom, str(pack.units))]
            self.assertEqual(pack_statements(line), stated, line)
            self.assertNotIn(number, copy.body)

    def test_a_writers_item_states_the_rows_pack_only_where_free_and_not_contradicted(self) -> None:
        reading = self.reading
        for code, plan in sorted(reading.plans.items()):
            held = reading.reservations.get(code, {})
            for candidate in plan.catalog:
                stated = reading.corpus.statements(code, Term("pack", candidate.item_number))
                if candidate.item_number in held or not stated:
                    continue
                pack = stated[0].value
                assert isinstance(pack, PackSize)
                other = PackSize(pack.pack_uom, pack.units + 1)
                self.assertEqual(distractors._kept_pack(reading, code, candidate, pack), pack)
                self.assertIsNone(distractors._kept_pack(reading, code, candidate, other))
                self.assertIsNone(distractors._kept_pack(reading, code, candidate, None))
                free = next(
                    item
                    for item in plan.catalog
                    if item.item_number not in held
                    and not reading.corpus.statements(code, Term("pack", item.item_number))
                )
                self.assertEqual(distractors._kept_pack(reading, code, free, other), other)
                taken = next(item for item in plan.catalog if item.item_number in held)
                self.assertIsNone(distractors._kept_pack(reading, code, taken, other))
                return
        self.fail("no free item of any vendor has a registered pack")

    def test_a_charge_word_row_falls_back_to_the_writers_item_of_another_kind(self) -> None:
        reading = self.reading
        source, number = self.charge_source(packed=False)
        day = reading.governing_days(source.document)[0]
        writer = next(
            plan
            for code, plan in sorted(reading.plans.items())
            if code != source.vendor_code
            and not self.free_items(plan, number, day, same_kind=True)
            and self.free_items(plan, number, day, same_kind=False)
        )
        copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "f"))
        self.assertNotIn(number, copy.body)
        kind = distractors._kind_words(reading.items[number].description)
        substitutes = [row for row in copy.rows if row.item in self.free_items(writer, number, day, same_kind=False)]
        self.assertTrue(substitutes, "the row names the writer's own item of another kind instead of being left out")
        for row in substitutes:
            self.assertNotEqual(distractors._kind_words(row.item.description), kind)
            self.assertIn(row.item.item_number, copy.body)

    def test_a_charge_word_row_takes_a_free_item_and_one_of_its_kind_first(self) -> None:
        reading = self.reading
        code = sorted(reading.plans)[0]
        party = reading.plans[code].party
        source = CatalogItem("9000001", "Postal tube 100 x 200 mm heavy duty freight", "TST-00001", "EA", "Packaging")
        same = CatalogItem("9000002", "Postal tube A6 glossy", "TST-00002", "EA", "Packaging")
        other = CatalogItem("9000003", "Strapping band 100 x 200 mm heavy duty freight", "TST-00003", "EA", "Packaging")
        clear = CatalogItem("9000004", "Strapping band 100 x 200 mm heavy duty", "TST-00004", "EA", "Packaging")
        charged = CatalogItem("9000005", "Shipping label 100 x 200 mm heavy duty", "TST-00005", "EA", "Packaging")
        line = price_table([(3, PriceRow(source, 788))], 1)

        def score(item: CatalogItem) -> int:
            tokens, old = reading.tokens("", price_table([(3, PriceRow(item, 700))], 1)), reading.tokens("", line)
            return len(tokens & old) - len(tokens - old)

        def chosen(catalog: tuple[CatalogItem, ...], held: dict[str, str]) -> CatalogItem | None:
            # Test doubles: a writer's plan of these items, each priced at 10.00 USD, untiered, held as given.
            plan = cast(ContractPlan, SimpleNamespace(party=party, catalog=catalog))
            with (
                mock.patch.object(reading, "flat_price", lambda *args: 1_000),
                mock.patch.object(reading, "tiered", lambda *args: False),
                mock.patch.object(reading, "stated_prices", lambda *args: set()),
                mock.patch.object(reading, "reservations", {code: held}),
            ):
                found = distractors._substitute_row(
                    reading, distractors.Writer(plan, reading.window[0]), source, line, 788, None, Stream(1, "s"), set()
                )
            if found is None:
                return None
            rendered, row = found
            self.assertIn(row.item.item_number, rendered)
            return row.item

        # The other kind's row keeps more of the source row's words, yet the item of the same kind comes first.
        self.assertGreater(score(clear), score(same))
        self.assertEqual(chosen((clear, same), {}), same)
        # A held item comes after a free one of any kind, and is taken only when no free one is left.
        self.assertEqual(chosen((clear, same), {same.item_number: "test"}), clear)
        self.assertEqual(chosen((same,), {same.item_number: "test"}), same)
        # D66: a substitute never keeps a word of a charge, however many words it keeps, of its kind or not.
        self.assertGreater(score(other), score(clear))
        self.assertEqual(chosen((other, clear), {}), clear)
        self.assertEqual(chosen((charged, same), {}), same)
        self.assertIsNone(chosen((other, charged), {}))

    def test_a_charge_word_row_keeps_its_item_only_where_no_writers_substituted_copy_reaches_the_threshold(
        self,
    ) -> None:
        reading = self.reading
        source, number = self.charge_source(packed=False)
        day = reading.governing_days(source.document)[0]
        real = distractors.copy_section
        calls: list[tuple[str, bool]] = []

        def substituted_too_far(*args: Any, **kwargs: Any) -> distractors.Copy:
            # A test double: every substituted copy loses its words; a copy that keeps its rows is the real one.
            calls.append((args[2].plan.party.vendor_code, kwargs["substitute"]))
            copy = real(*args, **kwargs)
            return replace(copy, tokens=frozenset({"unrelated"})) if kwargs["substitute"] else copy

        with mock.patch.object(distractors, "copy_section", substituted_too_far):
            document = distractors.place_copy(distractors.Placement(reading), source, day, Stream(1, "b"))
        assert document is not None
        modes = [substitute for _, substitute in calls]
        # Every writer is tried with substituted rows before any copy keeps them.
        self.assertEqual(modes, sorted(modes, reverse=True))
        self.assertEqual(
            {code for code, substitute in calls if substitute},
            {code for code in reading.plans if code != source.vendor_code},
        )
        text = "\n".join(body for _, _, body, _ in document.sections)
        self.assertIn(number, text, "the row keeps its item, named by number")
        row = next(row for row in document.other_prices if row.item.item_number == number)
        base = reading.flat_price(source.vendor_code, number, day)
        assert base is not None
        self.assertTrue(base * 70 <= row.unit_price_cents * 100 <= base * 97)
        # Without the double, a writer's substituted copy is taken: the item is named nowhere.
        plain = distractors.place_copy(distractors.Placement(reading), source, day, Stream(1, "b"))
        assert plain is not None
        self.assertNotIn(number, "\n".join(body for _, _, body, _ in plain.sections))

    def test_a_left_out_row_names_a_writers_item_only_in_the_fill_mode(self) -> None:
        # place_copy's fallback: a row of a tiered item (or of 1.00 to 1.03 USD) names the writer's own item instead
        # of being left out, only where no writer's copy reached the threshold without it.
        reading = self.reading

        def tiered_row(source: distractors.Source) -> str | None:
            if source.section.heading != "Unit prices":
                return None
            for term, _ in reading.statements(source.vendor_code, source.section):
                if (
                    term.kind == "price"
                    and reading.tiered(source.vendor_code, term.item_number)
                    and term.item_number in source.section.body
                ):
                    return term.item_number
            return None

        source = self.source(lambda source: tiered_row(source) is not None)
        number = tiered_row(source)
        assert number is not None
        day = reading.governing_days(source.document)[0]
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        bare = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "f"))
        filled = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "f"), fill=True)
        self.assertNotIn(number, bare.body)
        self.assertNotIn(number, filled.body)
        self.assertGreater(len(filled.body.split("\n")), len(bare.body.split("\n")))
        extra = [row for row in filled.rows if row.item.item_number not in {r.item.item_number for r in bare.rows}]
        self.assertTrue(extra)
        for row in extra:
            self.assertIn(row.item, writer.catalog)
            self.assertFalse(reading.tiered(writer.party.vendor_code, row.item.item_number))
            self.assertIsNone(distractors._CHARGE_WORD.search(row.item.description))
            self.assertIn(row.item.item_number, filled.body)
        # The modes: the form first, then fill, then (a charge-word source only) the kept rows without and with fill.
        self.assertEqual(distractors.copy_modes(reading, source)[:2], [(True, False), (True, True)])
        charged, _ = self.charge_source(packed=False)
        self.assertEqual(
            distractors.copy_modes(reading, charged), [(True, False), (True, True), (False, False), (False, True)]
        )
        real = distractors.copy_section
        calls: list[bool] = []

        def unfilled_too_far(*args: Any, **kwargs: Any) -> distractors.Copy:
            # A test double: every copy made without fill loses its words.
            calls.append(kwargs["fill"])
            copy = real(*args, **kwargs)
            return copy if kwargs["fill"] else replace(copy, tokens=frozenset({"unrelated"}))

        with mock.patch.object(distractors, "copy_section", unfilled_too_far):
            document = distractors.place_copy(distractors.Placement(reading), source, day, Stream(1, "p"))
        assert document is not None
        self.assertEqual(calls, sorted(calls), "every writer is tried without fill first")
        writable = [plan for plan in reading.plans.values() if distractors._writable(reading, source, plan)]
        self.assertEqual(calls.count(False), len(writable))

    def test_a_copy_keeps_the_words_of_an_amount_it_writes_in_words(self) -> None:
        shape = distractors.word_shape
        self.assertEqual(shape(1_250), shape(637))
        self.assertNotEqual(shape(1_200), shape(1_250), "a whole-dollar amount has no cents")
        self.assertNotEqual(shape(101), shape(102), "one cent")
        self.assertNotEqual(shape(150), shape(250), "one dollar")
        allowed = set(range(7_000, 9_701))
        # decoy_price: a cent whose words read alike comes first, wherever it lies; any cent only where none does.
        self.assertEqual(distractors.decoy_price(Stream(1, "d"), 10_000, allowed - {9_000, 9_013}, 12_345), 9_013)
        self.assertEqual(distractors.decoy_price(Stream(1, "d"), 10_000, allowed - {9_000}, 12_345), 9_000)
        reading = self.reading

        def worded_row(source: distractors.Source) -> str | None:
            # An untiered item of the section, no charge word, priced at 7.15 USD or more with plural dollars and cents.
            if source.section.heading != "Unit prices" or " dollars and " not in source.section.body:
                return None
            for term, value in reading.statements(source.vendor_code, source.section):
                item = reading.items.get(term.item_number or "")
                if (
                    term.kind == "price"
                    and isinstance(value, Price)
                    and item is not None
                    and not reading.tiered(source.vendor_code, item.item_number)
                    and not distractors._CHARGE_WORD.search(item.description)
                    and value.unit_price_cents >= 715
                    and value.unit_price_cents % 100 >= 2
                ):
                    return item.item_number
            return None

        source = self.source(lambda source: worded_row(source) is not None)
        number = worded_row(source)
        assert number is not None
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        day = reading.governing_days(source.document)[0]
        # A test double: every decoy range ends on a whole dollar (4.98 to 5.00 USD), nearest to every drawn price.
        with mock.patch.object(distractors, "decoy_range", lambda base: (498, 500)):
            copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "w"))
        line = next(line for line in copy.body.split("\n") if number in line)
        self.assertIn(f"{money_in_words(499)} ({money(499)})", line)

    def test_a_substituted_row_keeps_the_words_of_its_amount(self) -> None:
        reading = self.reading
        code = sorted(reading.plans)[0]
        party = reading.plans[code].party
        source = CatalogItem("9000001", "Shipping label 100 x 200 mm heavy duty", "TST-00001", "EA", "Packaging")
        same = CatalogItem("9000002", "Strapping band A6 glossy", "TST-00002", "EA", "Packaging")
        line = price_table([(3, PriceRow(source, 788))], 2)
        self.assertIn(money_in_words(788), line)
        plan = cast(ContractPlan, SimpleNamespace(party=party, catalog=(same,)))
        # Test doubles: the writer's plan of one item, priced at 10.00 USD, untiered, free, every decoy range 4.98 to
        # 5.00 USD.
        with (
            mock.patch.object(reading, "flat_price", lambda *args: 1_000),
            mock.patch.object(reading, "tiered", lambda *args: False),
            mock.patch.object(reading, "stated_prices", lambda *args: set()),
            mock.patch.object(reading, "reservations", {code: {}}),
            mock.patch.object(distractors, "decoy_range", lambda base: (498, 500)),
        ):
            found = distractors._substitute_row(
                reading, distractors.Writer(plan, reading.window[0]), source, line, 788, None, Stream(1, "s"), set()
            )
        assert found is not None
        rendered, row = found
        self.assertEqual(row.unit_price_cents, 499)
        self.assertIn(f"{money_in_words(499)} ({money(499)})", rendered)

    def test_a_line_reference_takes_a_spare_letter_only_where_the_writer_defines_its_lines(self) -> None:
        reading = self.reading

        def lined(source: distractors.Source) -> bool:
            body = source.section.body
            return re.search(r"\bLine [A-Z]-[0-9]+", body) is not None and "Schedule" not in body

        source = self.source(lined)
        found = re.search(r"\bLine ([A-Z])-[0-9]+", source.section.body)
        assert found is not None
        letter = found.group(1)
        day = reading.governing_days(source.document)[0]
        groups: dict[str, list[ContractPlan]] = {"lines": [], "rows": [], "none": []}
        for code, plan in sorted(reading.plans.items()):
            if code == source.vendor_code:
                continue
            schedules = [schedule for schedule in plan.schedules if schedule.letter == letter]
            key = "none" if not schedules else "lines" if schedules[0].line_referenced else "rows"
            groups[key].append(plan)
        self.assertTrue(all(groups.values()), {key: len(value) for key, value in groups.items()})
        for key, plans in groups.items():
            writer = plans[0]
            copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "l"))
            letters = set(re.findall(r"\bLine ([A-Z])-[0-9]+", copy.body))
            if key == "lines":
                self.assertNotIn(letter, letters)
                self.assertTrue(letters.isdisjoint({schedule.letter for schedule in writer.schedules}))
            else:
                self.assertEqual(letters, {letter}, key)

    def test_a_copy_that_states_a_price_is_a_price_proposal_or_nothing(self) -> None:
        # D67: another vendor's copy of an amendment's price section is a proposal too, never a draft amendment;
        # a copy at a fixed price (SPEC 6.3 Hard) is one whatever its source.
        reading = self.reading

        def priced(source: distractors.Source, kind: str) -> bool:
            # A section of a document of the kind that prices an untiered item.
            return source.document.doc_kind == kind and any(
                term.kind == "price" and not reading.tiered(source.vendor_code, term.item_number)
                for term in reading.corpus.terms_of(source.section)
            )

        sources = {kind: self.source(functools.partial(priced, kind=kind)) for kind in ("price_schedule", "amendment")}
        for kind, source in sources.items():
            term = next(
                term
                for term in reading.corpus.terms_of(source.section)
                if term.kind == "price" and not reading.tiered(source.vendor_code, term.item_number)
            )
            price = reading.flat_price(source.vendor_code, term.item_number, reading.governing_days(source.document)[0])
            assert price is not None
            day = reading.governing_days(source.document)[0]
            placement = distractors.Placement(reading)
            document = distractors.place_copy(
                placement, source, day, Stream(1, kind), price_of={term.item_number: price + 7}
            )
            assert document is not None, kind
            self.assertEqual(document.doc_kind, "price_schedule", kind)
            plain = distractors.place_copy(distractors.Placement(reading), source, day, Stream(1, kind))
            assert plain is not None, kind
            self.assertEqual(plain.doc_kind, "price_schedule", kind)
            # A test double: no writer can make a price proposal; a copy that states a price then has no place at all.
            with mock.patch.object(distractors, "price_proposal", lambda *args, **kwargs: None):
                placement = distractors.Placement(reading)
                fixed = distractors.place_copy(
                    placement, source, day, Stream(1, kind), price_of={term.item_number: price + 7}
                )
                none = distractors.place_copy(placement, source, day, Stream(1, kind))
            self.assertIsNone(fixed, kind)
            self.assertIsNone(none, kind)
            self.assertEqual(placement.documents, {})

    def test_every_document_is_a_proposal_a_draft_schedule_or_a_draft_amendment_that_defines_its_terms(self) -> None:
        generated = self.generated
        kinds: collections.Counter[str] = collections.Counter()
        for code, decoy in stage_i(generated):
            plan = generated.world.plans[code]
            document = generated.corpus.document_by_label(code, decoy.label)
            self.assertEqual(defined_term_problems(document.full_text), [], decoy.label)
            if decoy.doc_kind == "price_schedule":
                kinds["price"] += 1
                self.assertRegex(decoy.label, r"^Proposal [0-9]+$")
                self.assertIn("Unit codes: ", document.full_text)
                continue
            kinds["amendment"] += 1
            self.assertEqual(decoy.doc_kind, "amendment")
            number = int(decoy.label.removeprefix("Amendment "))
            self.assertNotIn(number, {amendment.number for amendment in plan.amendments})
            self.assertEqual(
                decoy.title,
                f"Amendment {number} to Master Agreement No. {plan.party.agreement_number} (draft, not signed)",
            )
            (_, heading, effect, topics), *copies = decoy.sections
            self.assertEqual((heading, topics), ("Parties and effect", ()))
            self.assertTrue(effect.startswith(f"This Amendment {number} to Master Agreement No. "), effect)
            self.assertIn(f"(the Buyer) and {plan.party.vendor_name} (the Supplier)", effect)
            self.assertEqual(decoy.near_duplicate_of[0], None)
            self.assertTrue(copies)
        self.assertGreater(kinds["price"], 50)
        self.assertGreater(kinds["amendment"], 5)

    def test_a_proposals_unit_code_sentence_names_every_code_its_rows_write(self) -> None:
        checked = 0
        for _, decoy in stage_i(self.generated):
            if decoy.doc_kind != "price_schedule":
                continue
            for _, _, body, _ in decoy.sections:
                sentences = re.findall(r"Unit codes: [^.]*\.", body)
                if not sentences:
                    continue
                defined = set(re.findall(r"\b([A-Z]{1,2})\b", sentences[0]))
                rest = re.sub(r"Unit codes: [^.]*\.", " ", body)
                used = {code for code in _UNIT_CODES if re.search(rf"(?<![A-Za-z0-9]){code}(?![A-Za-z0-9])", rest)}
                self.assertLessEqual(used, defined, body)
                checked += 1
        self.assertGreater(checked, 50)

    def test_topic_tags_follow_the_heading(self) -> None:
        generated = self.generated
        manifest: Any = generated.corpus.manifest()
        tags = {
            (entry["document_id"], entry["section_number"]): entry["groups"]
            for entry in manifest["search_tags"]["sections"]
        }
        topics = {"Payment terms": ["payment_terms"], "Freight": ["delivery"], "Taxes": ["tax"]}
        for code, decoy in stage_i(generated):
            document = generated.corpus.document_by_label(code, decoy.label)
            for number, heading, _, _ in decoy.sections:
                groups = [group for group in tags.get((document.document_id, number), []) if ":" not in group]
                self.assertEqual(groups, topics.get(heading, []), heading)

    def test_stage_i_documents_draw_their_numbers_last(self) -> None:
        generated = self.generated
        plans = tuple(
            replace(plan, decoys=tuple(decoy for decoy in plan.decoys if not isinstance(decoy, StageIDocument)))
            for _, plan in sorted(generated.world.plans.items())
        )
        bare = build_corpus(generated.attempt_seed, generated.world.constants, generated.world.calendar, plans)
        final = {document.document_id: document.document_number for document in generated.corpus.documents}
        for document in bare.documents:
            self.assertEqual(final[document.document_id], document.document_number)

    def test_a_stage_i_document_never_takes_another_documents_number(self) -> None:
        generated = self.generated
        code, first = next(
            (code, decoy) for code, decoy in stage_i(generated) if not decoy.late and code != max(generated.world.plans)
        )
        later = next(
            document
            for document in sorted(generated.corpus.documents, key=lambda document: document.document_id)
            if (generated.corpus.vendor_code_of(document.document_id) or "") > code
            and document.doc_kind == "price_schedule"
            and not generated.corpus.is_decoy(document.document_id)
        )
        real = ids.document_number
        path = f"corpus/{code}/document-number/{first.label}"
        drawn: list[str] = []

        def colliding(stream: Stream) -> str:  # test double: the stage I document first draws a later document's number
            if stream.path.endswith(path) and not drawn:
                drawn.append(later.document_number)
                return later.document_number
            return real(stream)

        plans = tuple(plan for _, plan in sorted(generated.world.plans.items()))
        with mock.patch("evals.world.corpus.document_number", colliding):
            rebuilt = build_corpus(generated.attempt_seed, generated.world.constants, generated.world.calendar, plans)
        self.assertEqual(drawn, [later.document_number])
        self.assertEqual(rebuilt.document(later.document_id).document_number, later.document_number)
        self.assertNotEqual(rebuilt.document_by_label(code, first.label).document_number, later.document_number)


class CheckTests(unittest.TestCase):
    """check_distractors refuses each breach (labelled test doubles change one fact of a built world)."""

    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = world(SEED)

    def refuses(self, pattern: str) -> None:
        with self.assertRaisesRegex(GenerationError, pattern):
            distractors.check_distractors(self.generated, NO_VIEW)

    def test_the_built_world_passes(self) -> None:
        distractors.check_distractors(self.generated, NO_VIEW)

    def test_a_gold_section_without_a_near_duplicate_is_refused(self) -> None:
        corpus = self.generated.corpus
        target = next(iter(gold_sections(self.generated).values()))
        while corpus.vendor_code_of(target.document_id) is None:
            target = next(
                section
                for section in gold_sections(self.generated).values()
                if corpus.vendor_code_of(section.document_id) is not None
            )
        real = corpus.near_duplicates_of

        def double(section: Section) -> tuple[Section, ...]:  # test double: drops one section's pairs
            return () if section.section_id == target.section_id else real(section)

        with mock.patch.object(corpus, "near_duplicates_of", double):
            self.refuses(r"has no near-duplicate in another vendor's documents \(SPEC H4\)")

    def test_the_world_check_runs_it(self) -> None:
        corpus = self.generated.corpus
        target = next(
            section
            for section in gold_sections(self.generated).values()
            if corpus.vendor_code_of(section.document_id) is not None
        )
        real = corpus.near_duplicates_of

        def double(section: Section) -> tuple[Section, ...]:  # test double: drops one section's pairs
            return () if section.section_id == target.section_id else real(section)

        view = WorldView(self.generated.rows, corpus, self.generated.world.constants)
        with (
            mock.patch.object(corpus, "near_duplicates_of", double),
            self.assertRaisesRegex(GenerationError, r"\(SPEC H4\)"),
        ):
            invariants.check_world(self.generated, view)

    def test_a_low_decoy_rate_is_refused_either_way(self) -> None:
        for rates, name in (((100, 29, 50), "another vendor's"), ((100, 50, 29), "its own vendor's")):
            with mock.patch.object(distractors, "decoy_rates", lambda generated, rates=rates: rates):
                self.refuses(f"in {name} unregistered documents cover .* fewer than 30 percent")

    def test_missing_hard_lines_are_refused(self) -> None:
        for prefix, pattern in (
            ("C03-a", r"0 other vendors' near-duplicates .* state the invoiced price, fewer than 2 \(SPEC 6\.3 Hard\)"),
            ("C03-b", r"0 other vendors' near-duplicates .* state the invoiced price, fewer than 2 \(SPEC 6\.3 Hard\)"),
            ("C03-c", r"0 other vendors' near-duplicates .* state the invoiced price, fewer than 2 \(SPEC 6\.3 Hard\)"),
            (
                "C10",
                r"state 0 other factors of its pack unit in 0 vendors' documents, fewer than 2 \(SPEC 6\.10 Hard\)",
            ),
        ):
            plans = dict(self.generated.world.plans)
            stripped = {
                code: replace(
                    plan,
                    decoys=tuple(
                        decoy
                        for decoy in plan.decoys
                        if not (isinstance(decoy, StageIDocument) and (decoy.hard_line or "").startswith(prefix))
                    ),
                )
                for code, plan in plans.items()
            }
            with mock.patch.dict(self.generated.world.plans, stripped):
                self.refuses(pattern)

    def test_a_c04_tier_table_without_a_near_duplicate_tier_table_is_refused(self) -> None:
        corpus = self.generated.corpus
        tiers = {
            need.section.section_id
            for built in self.generated.tasks
            if built.task.class_id == "C04"
            for need in built.case.evaluation.needs
            if need.term is not None and need.term.kind == "tiers"
        }
        real = corpus.near_duplicates_of
        filler = next(section for section in corpus.sections if corpus.vendor_code_of(section.document_id))

        def double(section: Section) -> tuple[Section, ...]:  # test double: tier tables lose their tier partners
            return (filler,) if section.section_id in tiers else real(section)

        with mock.patch.object(corpus, "near_duplicates_of", double):
            self.refuses(r"0 other vendors hold a near-duplicate of its tier table, fewer than 2 \(SPEC 6\.4 Hard\)")

    def hard_line_plans(
        self, prefix: str, change: Callable[[StageIDocument, int], StageIDocument | None]
    ) -> dict[str, ContractPlan]:
        """world.plans with each Hard-line copy of the prefix changed by change(copy, index), None removing it."""
        index: collections.Counter[str] = collections.Counter()
        changed: dict[str, ContractPlan] = {}
        for code, plan in sorted(self.generated.world.plans.items()):
            kept: list[DecoyPlan] = []
            for decoy in plan.decoys:
                line = decoy.hard_line if isinstance(decoy, StageIDocument) else None
                if isinstance(decoy, StageIDocument) and line is not None and line.startswith(prefix):
                    new = change(decoy, index[line])
                    index[line] += 1
                    if new is not None:
                        kept.append(new)
                    continue
                kept.append(decoy)
            changed[code] = replace(plan, decoys=tuple(kept))
        self.assertTrue(index and all(count == 2 for count in index.values()), index)
        return changed

    def test_a_single_hard_line_copy_is_refused(self) -> None:
        # A test double: the first copy of each Hard line is taken away, so one other vendor states it.
        for prefix, pattern in (
            (
                "C03-b",
                r": 1 other vendors' near-duplicates .* state the invoiced price, fewer than 2 \(SPEC 6\.3 Hard\)",
            ),
            (
                "C10",
                r"state 1 other factors of its pack unit in 1 vendors' documents, fewer than 2 \(SPEC 6\.10 Hard\)",
            ),
        ):
            stripped = self.hard_line_plans(prefix, lambda decoy, index: None if index == 0 else decoy)
            with mock.patch.dict(self.generated.world.plans, stripped):
                self.refuses(pattern)

    def test_two_c10_copies_of_one_factor_are_refused(self) -> None:
        # A test double: every pack the copies' text states reads as one factor that no task has (two vendors, one
        # other factor); the check reads the Hard-line rows from the text (D66).
        with mock.patch.object(
            distractors, "pack_factors", lambda line, pack_uom: {145} if pack_uom in line else set()
        ):
            self.refuses(r"state 1 other factors of its pack unit in 2 vendors' documents, fewer than 2")

    def test_two_c10_factors_in_one_vendors_documents_are_refused(self) -> None:
        real = distractors.stage_i_documents

        def one_vendor(generated: GeneratedWorld) -> list[tuple[str, StageIDocument, Document]]:
            # A test double: each C10 Hard line's second copy is read as a document of its first copy's vendor.
            found: list[tuple[str, StageIDocument, Document]] = []
            first: dict[str, str] = {}
            for code, decoy, built in real(generated):
                line = decoy.hard_line
                if line is not None and line.startswith("C10"):
                    code = first.setdefault(line, code)
                found.append((code, decoy, built))
            return found

        with mock.patch.object(distractors, "stage_i_documents", one_vendor):
            self.refuses(r"state 2 other factors of its pack unit in 1 vendors' documents, fewer than 2")

    def test_a_c04_tier_table_with_one_other_vendors_tier_table_is_refused(self) -> None:
        corpus = self.generated.corpus
        words = distractors.name_words(self.generated.world.constants.company_name, self.generated.world.plans.values())
        tiers = {
            need.section.section_id
            for built in self.generated.tasks
            if built.task.class_id == "C04"
            for need in built.case.evaluation.needs
            if need.term is not None and need.term.kind == "tiers"
        }
        real = corpus.near_duplicates_of
        first = {
            section_id: min(distractors.tier_holders(corpus, corpus.section(section_id), words)) for section_id in tiers
        }

        def double(section: Section) -> tuple[Section, ...]:  # test double: tier tables keep one other vendor's pairs
            found = real(section)
            if section.section_id not in tiers:
                return found
            return tuple(
                other for other in found if corpus.vendor_code_of(other.document_id) == first[section.section_id]
            )

        with mock.patch.object(corpus, "near_duplicates_of", double):
            self.refuses(r"1 other vendors hold a near-duplicate of its tier table, fewer than 2 \(SPEC 6\.4 Hard\)")

    def test_the_invoiced_price_is_admitted_in_a_price_proposal_only(self) -> None:
        built = next(built for built in self.generated.tasks if built.task.variant == "C03-b")
        code = built.task.vendor_code
        parameters: Any = built.case.scenario.parameters
        line = built.case.scenario.invoice.lines[int(parameters["anomalous_line"]) - 1]
        assert line.item is not None and line.unit_price_cents is not None
        agreement = self.generated.corpus.document_by_label(code, "Master Agreement")
        owners = {item.item_number: vendor for vendor, p in self.generated.world.plans.items() for item in p.items}
        invoiced = {(code, line.item.item_number, line.unit_price_cents)}
        for kind, refused in (("price_schedule", False), ("amendment", True)):
            # A test double: a Hard-line document of the given kind whose row states the invoiced price.
            planted = StageIDocument(
                label="Proposal 99" if kind == "price_schedule" else "Amendment 9",
                doc_kind=kind,
                title="test double",
                sections=(("1", "Unit prices", "text", ()),),
                near_duplicate_of=((code, "Master Agreement", "1"),),
                stated_effective_from=built.case.scenario.invoice.invoice_date,
                rows=(PriceRow(line.item, line.unit_price_cents),),
                hard_line=f"C03-b {built.task.task_id}",
            )
            problems = distractors.price_problems(self.generated, [(code, planted, agreement)], owners, invoiced)
            self.assertEqual(any("(D37)" in problem for problem in problems), refused, (kind, problems))

    def replaced_row(self, change: Callable[[PriceRow], PriceRow]) -> dict[str, ContractPlan]:
        """world.plans with the first proposal row of the vendor's own item changed by change (a test double)."""
        for code, decoy in stage_i(self.generated):
            if decoy.rows and not decoy.hard_line:
                row = decoy.rows[0]
                changed = replace(decoy, rows=(change(row), *decoy.rows[1:]))
                plan = self.generated.world.plans[code]
                decoys = tuple(changed if item is decoy else item for item in plan.decoys)
                return {code: replace(plan, decoys=decoys)}
        self.fail("no stage I row of a vendor's own item")

    def test_price_breaches_are_refused(self) -> None:
        corpus = self.generated.corpus
        tiered = next(
            item
            for code, plan in sorted(self.generated.world.plans.items())
            for item in plan.catalog
            if corpus.statements(code, Term("tiers", item.item_number))
        )
        for change, pattern in (
            (lambda row: replace(row, unit_price_cents=row.unit_price_cents * 2), r"not 3 to 30 percent below"),
            (lambda row: replace(row, unit_price_cents=250_000), r"outside 1\.00 to 2,000\.00 USD \(D55\)"),
            (lambda row: PriceRow(tiered, row.unit_price_cents), r"which a tier table covers \(D37\)"),
        ):
            with mock.patch.dict(self.generated.world.plans, self.replaced_row(change)):
                # The row no longer matches the text either (D66), which the check reports first.
                self.refuses(r"which its text does not state \(D66\)")
                documents = distractors.stage_i_documents(self.generated)
                owners = {
                    item.item_number: code for code, plan in self.generated.world.plans.items() for item in plan.items
                }
                problems = distractors.price_problems(self.generated, documents, owners, set())
                self.assertTrue(any(re.search(pattern, problem) for problem in problems), (pattern, problems))

    def test_a_stage_i_document_that_leaves_a_term_undefined_is_refused(self) -> None:
        code, decoy = next((code, decoy) for code, decoy in stage_i(self.generated) if decoy.doc_kind == "amendment")
        document = self.generated.corpus.document_by_label(code, decoy.label)
        # A test double: the document's text without its definitions of the parties, and a sentence that uses them.
        text = re.sub(r"\(the Buyer\)|\(the Supplier\)|the Buyer is|the Supplier is", "", document.full_text)
        text = f"{text}\nThe Buyer orders Products in RL from the Supplier."
        bare = cast(Document, SimpleNamespace(label=document.label, full_text=text))
        owners = {item.item_number: vendor for vendor, p in self.generated.world.plans.items() for item in p.items}
        problems = distractors.price_problems(self.generated, [(code, decoy, bare)], owners, set())
        self.assertTrue(any("without defining them (SPEC 5.3 F4)" in problem for problem in problems), problems)

    def test_a_case_billing_a_stage_i_price_of_its_vendor_is_refused(self) -> None:
        built = next(built for built in self.generated.tasks if built.task.variant == "C03-b")
        code = built.task.vendor_code
        parameters: Any = built.case.scenario.parameters
        line = built.case.scenario.invoice.lines[int(parameters["anomalous_line"]) - 1]
        assert line.item is not None and line.unit_price_cents is not None
        day = built.case.scenario.invoice.invoice_date
        planted = StageIDocument(
            label="Proposal 99",
            doc_kind="price_schedule",
            title="test double",
            sections=(("1", "Unit prices", "text", ()),),
            near_duplicate_of=((code, "Master Agreement", "1"),),
            stated_effective_from=day,
            rows=(PriceRow(line.item, line.unit_price_cents),),
        )
        # A test double: a stage I document of the vendor whose row states the invoiced price, which lies above the
        # price in force, so D37 and D56 both fail (its text is the vendor's agreement, whose prices are in range).
        agreement = self.generated.corpus.document_by_label(code, "Master Agreement")
        owners = {item.item_number: vendor for vendor, p in self.generated.world.plans.items() for item in p.items}
        problems = distractors.price_problems(self.generated, [(code, planted, agreement)], owners, set())
        self.assertTrue(any("(D56)" in problem for problem in problems), problems)
        self.assertTrue(any("(D69)" in problem for problem in problems), problems)


class ProposalPriceTests(unittest.TestCase):
    """D69 and D70 in check_distractors' price rules (labelled test doubles of one stage I proposal)."""

    def proposal(self, row: PriceRow, hard_line: str | None = None) -> tuple[str, StageIDocument, Document]:
        """A test double: another vendor's proposal whose one section prices the row by naming its item."""
        generated = world(SEED)
        owner = next(code for code, plan in generated.world.plans.items() if row.item in plan.items)
        code = next(code for code in sorted(generated.world.plans) if code != owner)
        body = price_table([(1, row)], 1)
        planted = StageIDocument(
            label="Proposal 99",
            doc_kind="price_schedule",
            title="test double",
            sections=(("1", "Unit prices", body, ()),),
            near_duplicate_of=((owner, "Schedule A", "1"),),
            stated_effective_from=generated.world.calendar.tasks_start,
            other_prices=(row,),
            hard_line=hard_line,
            late=hard_line is not None,
        )
        return code, planted, cast(Document, SimpleNamespace(label=planted.label, full_text=body))

    def priced_item(self) -> tuple[CatalogItem, int]:
        generated = world(SEED)
        corpus = generated.corpus
        for code, plan in sorted(generated.world.plans.items()):
            for item in plan.items:
                statement = corpus.term_in_force(
                    code, Term("price", item.item_number), generated.world.calendar.tasks_start
                )
                if (
                    statement is not None
                    and isinstance(statement.value, Price)
                    and statement.value.unit_price_cents > 1_000
                    and not corpus.statements(code, Term("tiers", item.item_number))
                ):
                    return item, statement.value.unit_price_cents
        self.fail("no untiered item with a flat price")

    def problems(
        self, document: tuple[str, StageIDocument, Document], packed: frozenset[Any] = frozenset()
    ) -> list[str]:
        generated = world(SEED)
        owners = {item.item_number: code for code, plan in generated.world.plans.items() for item in plan.items}
        return distractors.price_problems(generated, [document], owners, set(), packed)

    def test_a_proposal_row_at_its_price_in_force_is_refused(self) -> None:
        item, base = self.priced_item()
        for cents, refused in (
            (base, True),
            (base * 97 // 100, False),
            (base * 70 // 100 + 1, False),
            (base + 1, True),
        ):
            problems = self.problems(self.proposal(PriceRow(item, cents)))
            self.assertEqual(any("(D69)" in problem for problem in problems), refused, (cents, base, problems))
            self.assertFalse(any("(D66)" in problem for problem in problems), problems)

    def test_a_c10_hard_line_row_is_left_to_its_factor_in_its_own_copies_only(self) -> None:
        item, base = self.priced_item()
        owner = next(code for code, plan in world(SEED).world.plans.items() if item in plan.items)
        document = self.proposal(PriceRow(item, base, PackSize("CS", 12)), hard_line="C10 dev-999")
        self.assertTrue(any("(D69)" in problem for problem in self.problems(document)))
        packed = frozenset({(owner, item.item_number, "C10 dev-999")})
        self.assertFalse(any("(D69)" in problem for problem in self.problems(document, packed)))
        other = frozenset({(owner, item.item_number, "C10 dev-998")})
        self.assertTrue(any("(D69)" in problem for problem in self.problems(document, other)))

    def test_an_agreement_a_copy_does_not_name_is_refused(self) -> None:
        # D70: "the Agreement's effective date" in a copy needs the agreement named in the copy's own definitions.
        text = "The period is the contract year (each year that starts on the Agreement's effective date)."
        self.assertEqual(distractors.undefined_terms(text), ["Agreement"])
        self.assertEqual(distractors.undefined_terms("In this Agreement, the Buyer pays."), ["Buyer", "Agreement"])
        generated = world(SEED)
        writer = generated.world.plans[sorted(generated.world.plans)[0]]
        line = distractors.definitions_line(text, generated.world.constants.company_name, writer)
        self.assertEqual(
            line, f"In this schedule, the Agreement is Master Agreement No. {writer.party.agreement_number}."
        )
        self.assertEqual(distractors.undefined_terms(f"{line}\n{text}"), [])
        self.assertEqual(defined_term_problems(f"{line}\n{text}"), [])
        self.assertEqual(defined_term_problems(text), ["Agreement"])
        item, base = self.priced_item()
        code, planted, _ = self.proposal(PriceRow(item, base * 9 // 10))
        bare = cast(Document, SimpleNamespace(label=planted.label, full_text=f"{planted.sections[0][2]}\n{text}"))
        self.assertTrue(
            any("Agreement without defining" in problem for problem in self.problems((code, planted, bare)))
        )

    def test_a_draft_amendment_names_the_agreement_its_copies_use(self) -> None:
        generated = world(SEED)
        reading = distractors.read_contract(generated.world)
        placement = distractors.Placement(reading)
        code = sorted(reading.plans)[0]
        plan = reading.plans[code]
        day = reading.window[0]
        for body, named in (
            ("In this Agreement, freight is not billable.", True),
            ("Freight is not billable.", False),
        ):
            copy = distractors.Copy("Freight", body, ("delivery",), (), (), reading.tokens("Freight", body))
            document = distractors.draft_amendment(placement, plan, [(copy, (code, "Master Agreement", "6"))], day)
            assert document is not None
            effect = document.sections[0][2]
            self.assertEqual(
                f"Master Agreement No. {plan.party.agreement_number} (the Agreement) is made between" in effect, named
            )
            self.assertEqual(defined_term_problems("\n".join(section[2] for section in document.sections)), [])

    def test_every_copy_that_uses_the_agreement_names_it(self) -> None:
        found = 0
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            for code, decoy in stage_i(generated):
                text = generated.corpus.document_by_label(code, decoy.label).full_text
                if not re.search(r"\b[Tt]h(?:e|is) Agreement\b", text):
                    continue
                number = generated.world.plans[code].party.agreement_number
                self.assertTrue(
                    f"the Agreement is Master Agreement No. {number}" in text
                    or f"Master Agreement No. {number} (the Agreement)" in text,
                    (code, decoy.label),
                )
                found += 1
        self.assertGreater(found, 0)


def sections_by_document(generated: GeneratedWorld) -> dict[str, list[Section]]:
    found: dict[str, list[Section]] = collections.defaultdict(list)
    for section in generated.corpus.sections:
        found[section.document_id].append(section)
    return found


class StatementTests(unittest.TestCase):
    """D66: what a stage I copy records is what its text names; every corpus-manifest decoy statement reads back."""

    generated: ClassVar[GeneratedWorld]
    reading: ClassVar[distractors.Reading]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = world(SEED)
        cls.reading = distractors.read_contract(cls.generated.world)

    def test_every_manifest_decoy_statement_is_read_back_from_its_text(self) -> None:
        # Every unregistered document of the world (stage I's, the drafts, the price lists), read by this module.
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            manifest: Any = generated.corpus.manifest()
            sections = sections_by_document(generated)
            checked = stage = 0
            labels = {(code, decoy.label) for code, decoy in stage_i(generated)}
            for entry in manifest["decoys"]:
                read = {
                    (item, cents)
                    for section in sections[entry["document_id"]]
                    for item, cents, _ in named_prices(generated, entry["vendor_code"], section.body)
                }
                for statement in entry["statements"]:
                    key = (statement["item_number"], statement["unit_price_cents"])
                    self.assertIn(key, read, (seed, entry["vendor_code"], entry["label"]))
                    checked += 1
                    stage += (entry["vendor_code"], entry["label"]) in labels
            self.assertGreater(checked, 300)
            self.assertGreater(stage, 100)

    def line_source(self) -> tuple[distractors.Source, str, str]:
        """A section priced by line references, an untiered item of it, and that item's line reference."""
        reading = self.reading
        for source in distractors.candidates(reading):
            lines = {
                reference: item.item_number
                for _, reference, item in reading.plans[source.vendor_code].line_references()
            }
            for term, value in reading.statements(source.vendor_code, source.section):
                if (
                    term.kind != "price"
                    or not isinstance(value, Price)
                    or reading.tiered(source.vendor_code, term.item_number)
                ):
                    continue
                for reference, item in lines.items():
                    if item == term.item_number and re.search(
                        rf"\bLine {reference}\b|^{reference} \|", source.section.body, re.M
                    ):
                        return source, item, reference
        self.fail("no section prices an untiered item by a line reference")

    def test_a_line_reference_row_of_another_vendor_records_nothing_and_keeps_its_reference(self) -> None:
        reading = self.reading
        source, item, reference = self.line_source()
        letter, number = reference.split("-")
        day = reading.governing_days(source.document)[0]
        writer = next(
            plan
            for code, plan in sorted(reading.plans.items())
            if code != source.vendor_code and not plan.line_references()
        )
        copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "l"))
        self.assertFalse(copy.rows, "no line reference of another vendor names an item of the writer")
        self.assertNotIn(item, {row.item.item_number for row in copy.other_prices})
        rows = [line for line in copy.body.split("\n") if re.match(rf"(?:Line )?[A-Z]-{number}\b", line)]
        self.assertEqual(len(rows), 1, copy.body)
        source_row = next(
            line for line in source.section.body.split("\n") if re.match(rf"(?:Line )?{letter}-{number}\b", line)
        )
        self.assertNotEqual(_MONEY_TEXT.findall(rows[0]), _MONEY_TEXT.findall(source_row), "a decoy price")

    def test_a_charge_word_item_by_line_reference_is_priced_and_not_substituted(self) -> None:
        reading = self.reading
        source, item, reference = self.line_source()
        number = reference.split("-")[1]
        day = reading.governing_days(source.document)[0]
        writer = next(
            plan
            for code, plan in sorted(reading.plans.items())
            if code != source.vendor_code and not plan.line_references()
        )
        # A test double: the item's description holds a charge word; its line names no item, so no description.
        charged = replace(reading.items[item], description="Shipping label 100 x 100 mm clear")
        with mock.patch.dict(reading.items, {item: charged}):
            copy = distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "c"))
        self.assertFalse(copy.rows, "no substitute is recorded for a row whose text names no item")
        self.assertEqual(
            len([line for line in copy.body.split("\n") if re.match(rf"(?:Line )?[A-Z]-{number}\b", line)]), 1
        )

    def test_an_own_draft_records_the_rows_its_line_references_name(self) -> None:
        reading = self.reading
        source, item, reference = self.line_source()
        day = reading.governing_days(source.document)[0]
        copy = distractors.copy_section(
            reading, source, distractors.Writer(reading.plans[source.vendor_code], day), Stream(1, "o")
        )
        recorded = {row.item.item_number: row.unit_price_cents for row in copy.rows}
        self.assertIn(item, recorded)
        line = next(line for line in copy.body.split("\n") if re.match(rf"(?:Line )?{reference}\b", line))
        self.assertIn(money(recorded[item]), line)

    def test_a_copy_whose_text_does_not_state_a_recorded_row_is_refused(self) -> None:
        reading = self.reading
        source = next(
            source
            for source in distractors.candidates(reading)
            if source.section.heading == "Unit prices" and re.search(r"\b[0-9]{7}\b", source.section.body)
        )
        day = reading.governing_days(source.document)[0]
        writer = next(plan for code, plan in sorted(reading.plans.items()) if code != source.vendor_code)
        # A test double: the reader of the copy's text finds no price at all.
        with (
            mock.patch.object(distractors, "stated_prices", lambda body, names: []),
            self.assertRaisesRegex(distractors.CopyError, "does not state its row"),
        ):
            distractors.copy_section(reading, source, distractors.Writer(writer, day), Stream(1, "r"))

    def test_a_manifest_statement_that_its_text_does_not_state_is_refused(self) -> None:
        generated = self.generated
        corpus = generated.corpus
        manifest: Any = corpus.manifest()
        labels = {(code, decoy.label) for code, decoy in stage_i(generated)}
        entry = next(
            entry
            for entry in manifest["decoys"]
            if (entry["vendor_code"], entry["label"]) in labels and entry["statements"]
        )
        statement = entry["statements"][0]
        for change, pattern in (
            ({"unit_price_cents": statement["unit_price_cents"] + 1}, r"which its text does not state \(D66\)"),
            ({"uom": "RL" if statement["uom"] != "RL" else "KG"}, r"its text reads per"),
        ):
            # A test double: the manifest lists one statement changed.
            doubled = {**manifest, "decoys": [dict(item) for item in manifest["decoys"]]}
            target = next(item for item in doubled["decoys"] if item["document_id"] == entry["document_id"])
            target["statements"] = [{**statement, **change}, *entry["statements"][1:]]
            with (
                mock.patch.object(corpus, "manifest", lambda doubled=doubled: doubled),
                self.assertRaisesRegex(GenerationError, pattern),
            ):
                distractors.check_distractors(generated, NO_VIEW)

    def test_a_line_reference_of_a_tier_row_takes_a_spare_letter(self) -> None:
        item = CatalogItem("9000001", "Hex bolt M6 zinc plated", "TST-00001", "EA", "Fasteners")
        # Test doubles: a writer whose Schedule B is priced by rows, with or without a tier row under line B-1.
        lined = cast(
            ContractPlan,
            SimpleNamespace(
                schedules=(SimpleNamespace(letter="B", line_referenced=False),),
                line_references=lambda: (("B", "B-1", item),),
            ),
        )
        rows = cast(
            ContractPlan,
            SimpleNamespace(
                schedules=(SimpleNamespace(letter="B", line_referenced=False),), line_references=lambda: ()
            ),
        )
        text = "Line B-1: USD 1.20 per EA"
        self.assertEqual(distractors._letter_map(text, lined), {"B": "Z"})
        self.assertEqual(distractors._letter_map(text, rows), {})


class C05Tests(unittest.TestCase):
    """D67 (SPEC 6.5, P18): exactly 4 of the 10 C05 tasks have an unregistered amendment of their own."""

    @staticmethod
    def counted(generated: GeneratedWorld) -> tuple[list[str], list[str], list[str]]:
        """(the C05 tasks counted here, those whose metadata records one, the stage I documents that count).

        Read here: an unregistered amendment of any vendor that prices the
        task's item (named_prices) or holds a section at the threshold against
        its gold section (names masked; the task vendor's own also unmasked),
        every unregistered amendment counted, class C05's own drafts included.
        """
        corpus = generated.corpus
        names = name_set(generated)
        sections = sections_by_document(generated)
        stage = {(code, decoy.label) for code, decoy in stage_i(generated)}
        tasks = [built for built in generated.tasks if built.task.class_id == "C05"]
        counted, flagged, stage_hits = [], [], []
        for built in sorted(tasks, key=lambda built: built.task.task_id):
            code = built.task.vendor_code
            parameters: Any = built.case.scenario.parameters
            item = str(parameters["item_number"])
            if parameters["near_duplicate_amendment"]:
                flagged.append(built.task.task_id)
            gold = built.case.evaluation.needs[0].section
            masked = rule_tokens(f"{gold.heading}\n{gold.body}", names)
            plain = rule_tokens(f"{gold.heading}\n{gold.body}", frozenset())
            hit = False
            for document in corpus.documents:
                owner = corpus.vendor_code_of(document.document_id)
                if owner is None or document.doc_kind != "amendment" or not corpus.is_decoy(document.document_id):
                    continue
                for section in sections[document.document_id]:
                    priced = any(found == item for found, _, _ in named_prices(generated, owner, section.body))
                    text = f"{section.heading}\n{section.body}"
                    near = at_threshold(rule_tokens(text, names), masked) or (
                        owner == code and at_threshold(rule_tokens(text, frozenset()), plain)
                    )
                    if priced or near:
                        hit = True
                        if (owner, document.label) in stage:
                            stage_hits.append(f"{owner} {document.label}")
            if hit:
                counted.append(built.task.task_id)
        return counted, flagged, stage_hits

    def test_exactly_four_c05_tasks_have_an_unregistered_amendment(self) -> None:
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            counted, flagged, stage_hits = self.counted(generated)
            self.assertEqual(len(counted), 4, (seed, counted))
            self.assertEqual(counted, flagged, seed)
            self.assertEqual(stage_hits, [], seed)
            self.assertEqual(distractors.c05_amendment_problems(generated), [])

    def test_tasks_with_a_draft_word_their_governing_amendment_apart_from_the_others(self) -> None:
        # D67 by construction in class C05: a near-duplicate draft restates the schedule in its governing amendment's
        # words, so only the tasks that carry one share that wording, and no draft reads alike to another gold section.
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            wordings: dict[bool, set[str]] = collections.defaultdict(set)
            for built in generated.tasks:
                if built.task.class_id != "C05":
                    continue
                body = built.case.evaluation.needs[0].section.body
                carries = bool(cast(Any, built.case.scenario.parameters)["near_duplicate_amendment"])
                wordings[carries].add(
                    "including every earlier change" if "including every earlier change" in body else "with effect"
                )
            self.assertEqual(wordings, {True: {"including every earlier change"}, False: {"with effect"}}, seed)

    def test_no_stage_i_amendment_prices_a_c05_item_or_near_duplicates_a_c05_gold_section(self) -> None:
        # Stronger than the count: no stage I amendment of any vendor reads as one of any C05 task.
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            names = name_set(generated)
            held = {
                item
                for code, items in generated.world.reservations.items()
                for item, holder in items.items()
                if holder in {built.task.task_id for built in generated.tasks if built.task.class_id == "C05"}
            }
            golds = [
                rule_tokens(
                    f"{built.case.evaluation.needs[0].section.heading}\n{built.case.evaluation.needs[0].section.body}",
                    names,
                )
                for built in generated.tasks
                if built.task.class_id == "C05"
            ]
            checked = 0
            for code, decoy in stage_i(generated):
                if decoy.doc_kind != "amendment":
                    continue
                for _, heading, body, _ in decoy.sections:
                    self.assertFalse(
                        {item for item, _, _ in named_prices(generated, code, body)} & held, (decoy.label, code)
                    )
                    tokens = rule_tokens(f"{heading}\n{body}", names)
                    self.assertFalse(any(at_threshold(tokens, gold) for gold in golds), (decoy.label, code, heading))
                    checked += 1
            self.assertGreater(checked, 100)

    def test_copies_of_price_sections_are_proposals_and_c05_schedules_get_no_own_draft(self) -> None:
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            corpus, plans = generated.corpus, generated.world.plans
            restated = {
                (code, change.schedule_letter)
                for code, plan in plans.items()
                for amendment in plan.amendments
                for change in amendment.changes
                if isinstance(change, ScheduleReplacement)
            }
            c05 = {built.task.vendor_code for built in generated.tasks if built.task.class_id == "C05"}
            checked = 0
            for code, decoy in stage_i(generated):
                for (_, _, _, _), address in zip(decoy.sections, decoy.near_duplicate_of, strict=True):
                    if address is None:
                        continue
                    owner, label, number = address
                    section = next(
                        section
                        for section in corpus.sections
                        if section.document_id == corpus.document_by_label(owner, label).document_id
                        and section.section_number == number
                    )
                    kinds = {term.kind for term in corpus.terms_of(section)}
                    if owner != code and kinds & {"price", "tiers"}:
                        self.assertEqual(decoy.doc_kind, "price_schedule", (code, decoy.label, address))
                        checked += 1
                    if owner == code and owner in c05 and label.startswith("Schedule "):
                        self.assertNotIn((owner, label.split()[1]), restated, (code, decoy.label, address))
            self.assertGreater(checked, 50)

    def test_no_plain_draft_prices_an_item_of_a_restated_schedule(self) -> None:
        # The foundations pass (price_draft_decoys) keeps a plain draft off a schedule that a registered amendment
        # restates in full, a C05 task's among them.
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            checked = 0
            for _, plan in sorted(generated.world.plans.items()):
                restated = {
                    row.item.item_number
                    for amendment in plan.amendments
                    for change in amendment.changes
                    if isinstance(change, ScheduleReplacement)
                    for row in plan.schedule(change.schedule_letter).rows
                    if isinstance(row, PriceRow)
                }
                for decoy in plan.decoys:
                    if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is None:
                        self.assertFalse({row.item.item_number for row in decoy.rows} & restated)
                        checked += bool(restated)
            self.assertGreater(checked, 0)
        # A test double: a C05 vendor's plain draft that names the task's item is moved off it.
        generated = world(SEED)
        built = next(built for built in generated.tasks if built.task.class_id == "C05")
        code, item = built.task.vendor_code, str(cast(Any, built.case.scenario.parameters)["item_number"])
        plan = generated.world.plans[code]
        catalog = {entry.item_number: entry for entry in plan.catalog}
        number = max([amendment.number for amendment in plan.amendments] + [9]) - 1
        while number in {amendment.number for amendment in plan.amendments} | {
            decoy.number for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy)
        }:
            number -= 1
        draft = DraftAmendmentDecoy(
            number=number,
            stated_effective_from=generated.world.calendar.tasks_start,
            rows=(PriceRow(catalog[item], 150),),
            marked_draft=True,
        )
        plans = tuple(
            replace(entry, decoys=(*entry.decoys, draft)) if entry.party.vendor_code == code else entry
            for _, entry in sorted(generated.world.plans.items())
        )
        priced = foundations.price_draft_decoys(
            generated.attempt_seed, generated.world.constants, generated.world.calendar, plans
        )
        moved = next(
            decoy
            for entry in priced
            if entry.party.vendor_code == code
            for decoy in entry.decoys
            if isinstance(decoy, DraftAmendmentDecoy) and decoy.number == number
        )
        self.assertNotEqual(moved.rows[0].item.item_number, item)

    def test_a_draft_amendment_that_would_read_as_a_c05_amendment_is_not_written(self) -> None:
        generated = world(SEED)
        reading = distractors.read_contract(generated.world, plan=generated.plan)
        built = next(built for built in generated.tasks if built.task.class_id == "C05")
        code = built.task.vendor_code
        gold = built.case.evaluation.needs[0].section
        item = str(cast(Any, built.case.scenario.parameters)["item_number"])
        named = reading.items[item]
        other = next(key for key in sorted(reading.plans) if key != code)
        priced = f"Item {item}, {named.description}, is priced at USD 1.50 per {named.base_uom}."
        for writer, heading, body, guarded in (
            (other, gold.heading, gold.body, True),
            (code, gold.heading, gold.body, True),
            (other, "Unit prices", priced, True),
            (other, "Freight", "Freight is not billable.", False),
        ):
            self.assertEqual(reading.guards_c05(writer, heading, body), guarded, (writer, heading))
            copy = distractors.Copy(heading, body, (), (), (), reading.tokens(heading, body))
            document = distractors.draft_amendment(
                distractors.Placement(reading),
                reading.plans[writer],
                [(copy, (code, "Master Agreement", "6"))],
                reading.window[0],
            )
            self.assertEqual(document is None, guarded, (writer, heading))
        # Without the plan's C05 tasks nothing is guarded (a reading of a development run without C05).
        bare = distractors.read_contract(generated.world)
        self.assertFalse(bare.guards_c05(other, "Unit prices", priced))

    def test_no_own_draft_of_a_restated_c05_schedule_even_without_the_guard(self) -> None:
        # D67: the own drafts leave out a schedule that a C05 vendor's registered amendment restates, before the
        # draft amendment's guard reads the copies (a test double turns the guard off).
        generated = world(SEED)
        reading = distractors.read_contract(generated.world, plan=generated.plan)
        placement = distractors.Placement(reading)
        hosts = {built.task.vendor_code for built in generated.tasks if built.task.class_id == "C05"}
        self.assertTrue(all(reading.c05_letters(code) for code in hosts))
        with mock.patch.object(reading, "guards_c05", lambda *args: False):
            distractors._schedule_drafts(placement, distractors.candidates(reading), Stream(1, "d"))
        drafted = 0
        for code, documents in placement.documents.items():
            for document in documents:
                for address in document.near_duplicate_of:
                    if address is None:
                        continue
                    owner, label, _ = address
                    drafted += 1
                    self.assertFalse(
                        owner in hosts and label.split()[1] in reading.c05_letters(owner), (code, document.label)
                    )
        self.assertGreater(drafted, 20)

    def amendment_world(self, code: str, body: str) -> GeneratedWorld:
        """The world with one more stage I amendment of the vendor holding one section (a test double)."""
        generated = world(SEED)
        plan = generated.world.plans[code]
        taken = {amendment.number for amendment in plan.amendments} | {
            int(decoy.label.split()[1])
            if isinstance(decoy, StageIDocument) and decoy.label.startswith("Amendment ")
            else getattr(decoy, "number", 0)
            for decoy in plan.decoys
        }
        number = next(value for value in range(9, 0, -1) if value not in taken)
        planted = StageIDocument(
            label=f"Amendment {number}",
            doc_kind="amendment",
            title=f"Amendment {number} to Master Agreement No. {plan.party.agreement_number} (draft, not signed)",
            sections=(("1", "Replacement of Schedule C", body, ()),),
            near_duplicate_of=(None,),
            stated_effective_from=generated.world.calendar.tasks_start,
        )
        plans = {**generated.world.plans, code: replace(plan, decoys=(*plan.decoys, planted))}
        corpus = build_corpus(
            generated.attempt_seed,
            generated.world.constants,
            generated.world.calendar,
            tuple(plans[key] for key in sorted(plans)),
        )
        return replace(generated, corpus=corpus, world=replace(generated.world, plans=plans))

    def test_a_count_other_than_four_is_refused(self) -> None:
        generated = world(SEED)
        tasks = [built for built in generated.tasks if built.task.class_id == "C05"]
        free = next(
            built for built in tasks if not cast(Any, built.case.scenario.parameters)["near_duplicate_amendment"]
        )
        gold = free.case.evaluation.needs[0].section
        item = generated.world.plans[free.task.vendor_code].catalog
        number = str(cast(Any, free.case.scenario.parameters)["item_number"])
        named = next(entry for entry in item if entry.item_number == number)
        other = next(code for code in sorted(generated.world.plans) if code not in {t.task.vendor_code for t in tasks})
        for code, body in (
            # Another vendor's unregistered amendment that near-duplicates a task's gold section.
            (other, gold.body),
            # The task vendor's own unregistered amendment that prices its item by number.
            (free.task.vendor_code, f"Item {number}, {named.description}, is priced at USD 1.50 per {named.base_uom}."),
        ):
            problems = distractors.c05_amendment_problems(self.amendment_world(code, body))
            # The near-duplicate reads alike to every C05 gold section of its wording, so 5 or more tasks count.
            self.assertEqual(len(problems), 1, code)
            self.assertRegex(problems[0], r"^([5-9]|10) of the 10 C05 tasks")
            self.assertIn(free.task.task_id, problems[0].split(" have ")[0])
        with (
            mock.patch.object(distractors, "c05_amendment_problems", lambda generated: ["a test double (D67)"]),
            self.assertRaisesRegex(GenerationError, r"\(D67\)"),
        ):
            distractors.check_distractors(generated, NO_VIEW)


class ConstructionTests(unittest.TestCase):
    """SPEC H4 and 6.4 Hard by construction: every section that can become a gold section is covered."""

    def test_every_candidate_section_but_a_tiered_rows_only_one_has_another_vendors_near_duplicate(self) -> None:
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            reading = distractors.read_contract(generated.world)
            corpus = generated.corpus
            checked = tiered_only = 0
            for source in distractors.candidates(reading):
                statements = reading.statements(source.vendor_code, source.section)
                prices = [term for term, _ in statements if term.kind == "price"]
                if (
                    prices
                    and all(term.kind in ("price", "pack") for term, _ in statements)
                    and all(reading.tiered(source.vendor_code, term.item_number) for term in prices)
                ):
                    # Rows of tiered items only: no copy may name them (D37) and no case cites them.
                    tiered_only += 1
                    continue
                checked += 1
                self.assertTrue(corpus.near_duplicates_of(corpus.section(source.section.section_id)), source.key)
            self.assertGreater(checked, 200)
            self.assertLess(tiered_only, 15)

    def test_every_tier_section_has_near_duplicate_tier_tables_in_two_other_vendors(self) -> None:
        for seed in (SEED, SECOND_SEED):
            generated = world(seed)
            reading = distractors.read_contract(generated.world)
            corpus = generated.corpus
            names = name_set(generated)
            checked = 0
            for source in distractors.candidates(reading):
                statements = reading.statements(source.vendor_code, source.section)
                if not any(term.kind == "tiers" for term, _ in statements):
                    continue
                section = corpus.section(source.section.section_id)
                holders = {
                    corpus.vendor_code_of(other.document_id)
                    for other in corpus.near_duplicates_of(section)
                    if " tier " in other.body and "counted" in rule_tokens(other.body, names)
                }
                self.assertGreaterEqual(len(holders), 2, source.key)
                self.assertNotIn(source.vendor_code, holders)
                checked += 1
            self.assertGreater(checked, 10)


class BuildTests(unittest.TestCase):
    """The late hook's place in the build: a refusal costs one attempt, named."""

    def test_a_late_refusal_costs_one_attempt(self) -> None:
        calls = []
        real = distractors.add_late_distractors

        def refusing(world_build: WorldBuild, plan: Plan, planted: Any, stream: Stream) -> bool:  # test double
            calls.append(world_build.master_seed)
            if len(calls) == 1:
                raise ScenarioError("test double refuses")
            return real(world_build, plan, planted, stream)

        with mock.patch("evals.world.build.add_late_distractors", refusing):
            generated = build_world("dev", PARTIAL_SEED, classes=("C03",))
        self.assertEqual(generated.attempt, 1)
        self.assertEqual(generated.rejected, ("stage I distractors (late): test double refuses",))

    def test_the_hard_line_facts_come_from_the_invoices(self) -> None:
        generated = world(SEED)
        facts = distractors.hard_lines(
            generated.corpus,
            sorted((b.task.task_id, b.task.variant, b.task.vendor_code, b.case.scenario) for b in generated.tasks),
        )
        counts = collections.Counter(fact.label for fact in facts)
        self.assertEqual(counts, {"C03-a": 6, "C03-b": 2, "C03-c": 2, "C10": 10})
        for fact in facts:
            built = next(b for b in generated.tasks if b.task.task_id == fact.task_id)
            parameters: Any = built.case.scenario.parameters
            if fact.label == "C10":
                self.assertEqual(fact.factor, parameters["factor"])
                self.assertEqual(fact.pack_uom, parameters["billed_uom"])
            else:
                self.assertEqual(fact.invoiced_cents, parameters["billed_price_cents"])
            self.assertIsInstance(fact.invoice_date, date)
            self.assertIsInstance(fact.section, Section)


if __name__ == "__main__":
    unittest.main()
