"""Tests of classes C05 (superseding amendment) and C12 (freight or tax not billable) of the world generator.

They serve T-EVAL-04 and the test-set specification (SPEC, version 4) 5.1,
6.0, 6.5 and 6.12, read with the coordinator decisions of stage D (D1 line
references, D2 terms schedules, D5 included freight, D11 open orders, D16 line
buckets, D20 unit prices) and the rulings after wave B (D22 line quantities,
D24 restatement headings, D27 sequence vendors), after wave C (D34 one-line
anchors, D37 price-raising amendments) and after wave D (D51 date moves by
the fewest days, D55 unit prices of every document and record, D56 prices
that neighbours bill, D65 test gaps):

- every variant is built with its quota, next to the classes and sequence
  kinds that share their vendors (C05 next to near miss N7 and C04, which
  claim a tier table as C05 now does; C05 and C12 on the vendors of
  sequences, C05 never on an S-OTHER vendor), in partial and complete worlds,
  and no seed of a fixed list stops the build;
- the gold of each task is re-derived here by a small independent
  calculation from the world's rows and the text of its documents: the
  registry semantics of SPEC 3.4.3 are written again here, line references
  are resolved through the agreement's Section 4.2 as a reader would (F2),
  prices and charge rules are read from section text, and nothing is taken
  from the gold engine or the class modules;
- the parameters of SPEC 6.5 and 6.12 lie in their ranges, and the
  set-level splits hold: in C05-b the later amendment is in effect by the
  case date in exactly one of the two tasks; C05-d's registered decoy is not
  countersigned in one task, and then in effect on the invoice date, and not
  yet effective in the other; exactly 4 of the 10 C05 tasks carry an
  unregistered near-duplicate amendment, by the stored A-6 rule (heading and
  body) as read here and by the module's own measure; every C12 invoice bills
  one charge;
- SPEC 6.5 Parameters and F8 over every case of the world, tasks and
  sessions: no case of a C05-b vendor bills an item that the later
  amendment prices with an invoice date on or after its effective date,
  every item of a restated schedule is reserved for its task, and no
  billed line's price is governed on its invoice date by a registered
  amendment that raises a price (SPEC 12.3 C-08); in complete worlds the
  later amendments of C05-b are the only registered amendments that raise
  a price (coordinator decision D37);
- C05's near-duplicate drafts price the item 3 to 30 percent below its
  price in force on the draft's stated effective date (D37), and C05's
  amendment dates admit two consecutive invoice dates (wave-C integration
  failure 5), which always leave a date with a closed discount window;
- every C05 and C12 task's world dates are the planned ones or the move of
  fewest days that meets its date rule (D51): the order of the moves and
  each class's rule are written again here and checked on every task the
  module builds, also on worlds whose vendors a labelled test double gives a
  discount window that the planned dates often leave open, and the metadata
  records the planned and the actual parameters;
- every unit price that a C05 task's documents (its schedule in every
  version, registered or draft) and either class's invoices and compared
  orders state lies in 1.00 to 2,000.00 USD (D55); no case of another class
  bills an item that a C05 document prices (D56); C05-b draws 1 or 2
  governing amendments and no attempt of the module's worlds is refused for
  a C05 or C12 task (D65); the module guards and world-check clauses behind
  these refuse what breaks them, each shown through a labelled test double;
- a one-line upper-band C12 task reserves its line's item in its contract
  phase and bills it (coordinator decision D34);
- every amendment section that restates a whole schedule, in full or by
  reference, is headed "Replacement of Schedule X" and carries no search tag
  in the corpus manifest (coordinator decision D24): C05's registered
  restatements in both forms, C05's near-duplicate drafts and C12-d's
  restatement in full of its freight-terms schedule; no section of a C05
  vendor's registered amendment is headed "Revised prices";
- C12's charge at a rate (D22): its rate is drawn first, the goods amounts
  that land with it form one interval, read here by enumeration, and the
  quantities follow the shared draw conditioned on the band at the drawn
  rate, also for goods that barely reach the band (a chi-square test and
  labelled test doubles of the context and of the charge's stream);
- C05's own schedule when another task holds an item of the vendor's second
  schedule, and the refusals of the world checks the two modules add
  (invariants.CLASS_CHECKS), each through a labelled test double;
- the shared additions: a replacement's fixed wording and the unregistered
  draft that repeats it (with row numbers and with line references),
  TaskContext.dates with and without accept, which takes the least move in
  D51's order that closes the window (through a labelled test double of a
  class module), and the revision rule of SPEC 4.7, which an amendment that
  restates a row at the same price does not trigger;
- the rendered invoices extract back to their gold invoice spec, and the
  package loads into a fresh database (T-SAFE-01).

The generator tests use the standard library only. The file tests need
reportlab and pdfplumber and skip without them, unless
A4_REQUIRE_WORLD_PACKAGES=1; the database test needs psycopg and
A4_TEST_DATABASE_URL and skips without them, unless A4_REQUIRE_DATABASE=1.
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import copy
import importlib.util
import itertools
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_cues  # noqa: E402

from evals.world import invariants, spread, vocab, wording  # noqa: E402
from evals.world.build import BuiltTask, GeneratedWorld, GenerationError, build_world  # noqa: E402
from evals.world.classes import CLASSES, c05, c12, needs_of, sequence_needs_of  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AgreementTerms,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    ItemPriceChange,
    PaymentTerms,
    Price,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    TaxTerms,
    Term,
    Tier,
    TierTable,
)
from evals.world.corpus import CorpusBuilder  # noqa: E402
from evals.world.emit import emit_world, gold_document, metadata_document  # noqa: E402
from evals.world.gold import CaseFacts, GoodsFact, evaluate  # noqa: E402
from evals.world.ids import entity_uuid, world_namespace  # noqa: E402
from evals.world.ledger import LedgerBuilder, OrderLine, ReceivedLine  # noqa: E402
from evals.world.planner import PlannedTask, VariantNeeds, draw_plan  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import (  # noqa: E402
    DATE_SHIFTS,
    ClassModule,
    ContractDraft,
    ScenarioError,
    TaskContext,
    TaskScenario,
)
from evals.world.spec_tables import VARIANT_ROWS, VARIANT_TABLE  # noqa: E402
from evals.world.vendor_side import VendorSideBuilder  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 20261122
# A seed whose C12-only plan holds a one-line upper-band task (D34), for the blocked-anchor test double.
ANCHOR_SEED = SEED
SWEEP_SEEDS = (3, 17, 60, 271, 4096, 65537, 1000003, 2**32 - 5)
# Seeds of this module's range whose plans draw near miss N7 (SPEC 6.1), for C05 next to N7 and C04.
NEIGHBOUR_SEEDS = (440001, 440002, 440003)
SEQUENCE_SEEDS = (440021, 440022)
COMPLETE_SEEDS = (440041, 440042)
PLAN_SEEDS = range(440100, 440200)
CLASSES_UNDER_TEST = ("C05", "C12")
SEQUENCE_KINDS = ("S-POS", "S-OTHER", "S-STALE")
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
NEAR_DUPLICATE_THRESHOLD = (17, 20)
# The stored A-6 rule maps a token that holds a digit, or a number word, to '#' (corpus manifest, near_duplicates).
NUMBER_WORDS = frozenset(
    (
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
    )
)
# The intros of a line-referenced schedule's restatement (CONTRACT 11.1): by reference, and in full.
BY_REFERENCE_INTROS = ("Each line keeps its line reference and reads as follows:", "The references below are the line")
IN_FULL_INTROS = ("Every line of the new schedule follows, under the line", "is replaced in full by the lines")
# SPEC 5.1 total bands for the approval threshold of 10,000.00 USD (SPEC 3.3), in cents.
LOWER_BAND = (200_000, 950_000)
UPPER_BAND = (1_000_000, 4_000_000)
# SPEC 5.1: the buckets of 1, 2 to 3 and 4 to 6 goods and service lines.
LINE_BUCKETS = ((1, 1), (2, 3), (4, 6))
# The variants and near misses that set a tier table (SPEC 6.4, 6.10, 6.1), which no C05 vendor may host.
TIER_CLASSES = ("C04", "C10")
TIER_NEAR_MISSES = ("N2", "N5", "N7")

type Row = dict[str, Any]

_MONEY = re.compile(r"USD ([0-9,]+)\.([0-9]{2})")
_ITEM = re.compile(r"(?<![\w-])([0-9]{7})(?![\w-])")
_LINE = re.compile(r"^(?:Line )?([A-Z]-[0-9]+)(?=[: ])")
_DEFINITION = re.compile(
    r"Schedule ([A-Z]) refers to item ([0-9]{7}), (.+?) \(Supplier part number ([A-Z0-9-]+)\), as line ([A-Z]-[0-9]+)\."
)
_POINTER = re.compile(r"Schedule ([A-Z]) as amended")
_STATED_DATE = re.compile(
    r"(?:takes effect on|Effective date:) ([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2} [A-Z][a-z]+ [0-9]{4})"
)
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_TOKEN = re.compile(r"[a-z0-9]+")


def cents(match: re.Match[str]) -> int:
    return int(match.group(1).replace(",", "")) * 100 + int(match.group(2))


def priced_lines(body: str) -> dict[str, int]:
    """Line reference -> unit price of a price section written by line reference, read from its text."""
    found: dict[str, int] = {}
    for line in body.split("\n"):
        head, money = _LINE.match(line), _MONEY.search(line)
        if head is not None and money is not None:
            found[head.group(1)] = cents(money)
    return found


def line_definitions(body: str) -> dict[str, tuple[str, str, str, str]]:
    """Line reference -> (schedule letter, item number, description, part number) that Section 4.2 defines."""
    return {
        match.group(5): (match.group(1), match.group(2), match.group(3), match.group(4))
        for match in _DEFINITION.finditer(body)
    }


def names_line(body: str, reference: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(reference)}(?![\w-])", body) is not None


def strings(value: object) -> list[str]:
    """Every text value of a JSON tree (not its keys): what a document prints (SPEC H3 scans values, not names)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    return []


def tokens(text: str) -> frozenset[str]:
    """A token set for comparing two sections of one vendor: lowercase words, a number ('#' for a digit or a word).

    Both sections are the vendor's own, so the vendor-name masking of the
    stored A-6 rule changes nothing between them and is left out.
    """
    return frozenset(
        "#" if any(ch.isdigit() for ch in token) or token in NUMBER_WORDS else token
        for token in _TOKEN.findall(text.lower())
    )


def section_tokens(section: Row) -> frozenset[str]:
    """The token set of a section under the stored A-6 rule: its heading and its body."""
    return tokens(f"{section['heading']}\n{section['body']}")


def restatement_form(body: str) -> str:
    """'by_reference' or 'in_full': the form a restatement of a line-referenced schedule names in its intro."""
    intro = body.split("\n", 1)[0]
    forms = [
        form
        for form, intros in (("by_reference", BY_REFERENCE_INTROS), ("in_full", IN_FULL_INTROS))
        if any(text in intro for text in intros)
    ]
    assert len(forms) == 1, intro
    return forms[0]


def similar(left: frozenset[str], right: frozenset[str]) -> bool:
    numerator, denominator = NEAR_DUPLICATE_THRESHOLD
    return len(left & right) * denominator >= numerator * len(left | right)


def changed_by(old: int, new: int) -> bool:
    """True when new differs from old by 3 to 30 percent of old (SPEC 6.5)."""
    return 300 * old <= 10_000 * abs(new - old) <= 3_000 * old


def bucket_of(count: int) -> tuple[int, int]:
    return next(bucket for bucket in LINE_BUCKETS if bucket[0] <= count <= bucket[1])


def stated_date(body: str) -> date:
    """The effective date an amendment's first section states ("takes effect on ...", "Effective date: ...")."""
    match = _STATED_DATE.search(body)
    assert match is not None, body
    text = match.group(1)
    if "-" in text:
        return date.fromisoformat(text)
    day, month, year = text.split(" ")
    return date(int(year), MONTH_NAMES.index(month) + 1, int(day))


def all_cases(generated: GeneratedWorld) -> list[Any]:
    """Every built invoice case of a world: the tasks, then both sessions of every sequence."""
    return [
        *(built.case for built in generated.tasks),
        *(case for each in generated.sequences for case in each.sessions),
    ]


def billed_items(invoice: Mapping[str, Any]) -> list[str]:
    """The item numbers of an invoice spec's goods and service lines (every line but a charge)."""
    return [str(line["item_number"]) for line in invoice["lines"] if line["kind"] == "goods"]


def price_steps(value: object) -> tuple[str, list[tuple[int, int]]] | None:
    """A flat price or a tier table as (unit, steps of (counted quantity from, unit price)); None otherwise."""
    if isinstance(value, Price):
        return value.uom, [(1, value.unit_price_cents)]
    if isinstance(value, TierTable):
        return value.uom, [(tier.from_quantity, tier.unit_price_cents) for tier in value.tiers]
    return None


def raises_over(new: object, old: object) -> bool:
    """True when a price is above another of the same unit at some counted quantity (a raise, SPEC 6.5, F8)."""
    stated, replaced = price_steps(new), price_steps(old)
    if stated is None or replaced is None or stated[0] != replaced[0]:
        return False
    for quantity in sorted({start for start, _ in stated[1] + replaced[1]}):
        high = [price for start, price in sorted(stated[1]) if start <= quantity]
        low = [price for start, price in sorted(replaced[1]) if start <= quantity]
        if high and low and high[-1] > low[-1]:
            return True
    return False


def governing_price_text(corpus: Any, vendor_code: str, item_number: str, day: date) -> Any:
    """The section that states an item's price as governing text on a day: its tier table, else its flat price."""
    return corpus.term_in_force(vendor_code, Term("tiers", item_number), day) or corpus.term_in_force(
        vendor_code, Term("price", item_number), day
    )


def raising_amendments(generated: GeneratedWorld) -> dict[str, list[str]]:
    """Registered amendment id -> the items whose price it states above the price in force the day before it starts.

    Read from the corpus statements here, apart from the module's world
    check. Every price or tier table of a registered amendment is compared
    with the item's governing price text on the day before the amendment
    takes effect (registry).
    """
    corpus = generated.corpus
    found: dict[str, list[str]] = {}
    for document in corpus.documents:
        entry = corpus.registry.get(document.document_id)
        if document.doc_kind != "amendment" or entry is None:
            continue
        code = corpus.vendor_code_of(document.document_id)
        assert code is not None, "an amendment belongs to a vendor's contract"
        before = entry.effective_from - timedelta(days=1)
        for section in corpus.sections:
            if section.document_id != document.document_id:
                continue
            for term in corpus.terms_of(section):
                if term.kind not in ("price", "tiers"):
                    continue
                for statement in corpus.statements(code, term):
                    if statement.document.document_id != document.document_id:
                        continue
                    old = governing_price_text(corpus, code, term.item_number, before)
                    if old is not None and raises_over(statement.value, old.value):
                        found.setdefault(document.document_id, []).append(term.item_number)
    return found


_CLASS_REFUSAL = re.compile(r"\((?:C05|C12)(?:-[a-d])?\)")


def class_refusals(generated: GeneratedWorld) -> list[str]:
    """The rejected attempts of a world that name a C05 or C12 task ("dev-071 (C05-b): ...")."""
    return [message[:200] for message in generated.rejected if _CLASS_REFUSAL.search(message)]


DateChoice = tuple[date, int, int]


def d51_order(planned: DateChoice, choice: DateChoice) -> tuple[int, int, int, int, date, int, int]:
    """Coordinator decision D51's order of a choice (invoice date, case offset, received offset), computed here.

    The size of the move first, |invoice-date change| + |case-offset change|
    + |received-offset change| in days; ties go to the smaller invoice-date
    change, then the smaller case-offset change, then the smaller
    received-offset change, then the earlier invoice date, the smaller case
    offset and the smaller received offset.
    """
    invoice = abs((choice[0] - planned[0]).days)
    case = abs(choice[1] - planned[1])
    received = abs(choice[2] - planned[2])
    return (invoice + case + received, invoice, case, received, *choice)


def every_date_choice(planned: DateChoice) -> list[DateChoice]:
    """Every choice of the three date parameters within the ranges: D25's shift, SPEC 5.1 and 3.5 (computed here).

    The invoice date lies within DATE_SHIFTS days of the planned one and
    inside the task window, the case offset is 1 to 20 days, the received
    offset from 0 to the case offset.
    """
    first = max(planned[0] - timedelta(days=DATE_SHIFTS), CALENDAR.tasks_start)
    last = min(planned[0] + timedelta(days=DATE_SHIFTS), CALENDAR.tasks_end)
    return [
        (first + timedelta(days=day), case, received)
        for day in range((last - first).days + 1)
        for case in range(1, 21)
        for received in range(case + 1)
    ]


def window_closed_on_run(terms: PaymentTerms, choice: DateChoice) -> bool:
    """SPEC 3.4.3: the early-payment window is closed on the first payment run on or after the case date."""
    discount = terms.discount
    if discount is None:
        return True
    invoice_date, case_offset, received_offset = choice
    basis = invoice_date if discount.basis == "invoice_date" else invoice_date + timedelta(days=received_offset)
    run = CONSTANTS.next_payment_run(invoice_date + timedelta(days=case_offset))
    return not basis <= run <= basis + timedelta(days=discount.window_days)


def date_rule(world: World, built: BuiltTask, facts: Mapping[str, Any]) -> Any:
    """The date rule of a C05 or C12 task, written again here, as a predicate on a choice.

    Every task: the window closed under the payment terms in force on the
    choice's invoice date. C05 (SPEC 6.5): the dates of the governing
    amendment and of C05-b's later amendment or C05-d's decoy, read from the
    registry, keep their relations to the invoice date (admitted_by_spec),
    and in C05-b on or before the case date the case date is on or after the
    later amendment's. C12-d (SPEC 6.12, 5.1): the freight amendment takes
    effect 0 to 3 days (near an effective date) or 4 to 180 days before the
    invoice date.
    """
    code, variant, near = built.task.vendor_code, built.task.variant, built.task.near_effective_date
    corpus = world.generated.corpus
    terms: dict[date, PaymentTerms] = {}

    def closed(choice: DateChoice) -> bool:
        if choice[0] not in terms:
            statement = corpus.term_in_force(code, Term("payment"), choice[0])
            assert statement is not None and isinstance(statement.value, PaymentTerms)
            terms[choice[0]] = statement.value
        return window_closed_on_run(terms[choice[0]], choice)

    if built.task.class_id == "C05":
        chain: list[PriceDocument] = facts["chain"]
        position = chain.index(facts["governing"])
        extra = chain[position + 1] if position + 1 < len(chain) else None
        facet = built.task.facet or c05.DEFAULT_FACETS[variant]
        relations = c05._Dates((chain[position].effective_from,), None if extra is None else extra.effective_from)
        earliest = extra.effective_from if extra is not None and facet == c05.ON_OR_BEFORE_CASE_DATE else None

        def c05_rule(choice: DateChoice) -> bool:
            if not admitted_by_spec(variant, facet, near, relations, choice[0]):
                return False
            if earliest is not None and choice[0] + timedelta(days=choice[1]) < earliest:
                return False
            return closed(choice)

        return c05_rule
    if variant == "C12-d":
        effective_from = date.fromisoformat(world.registry[facts["document"]["document_id"]]["effective_from"])
        low, high = (0, 3) if near else (4, 180)

        def c12_d_rule(choice: DateChoice) -> bool:
            return low <= (choice[0] - effective_from).days <= high and closed(choice)

        return c12_d_rule
    return closed


class World:
    """The rows of a generated world, read the way a reader of its tables would."""

    def __init__(self, generated: GeneratedWorld) -> None:
        self.generated = generated
        tables: dict[str, list[Row]] = collections.defaultdict(list)
        for world_row in generated.rows:
            tables[world_row.table].append(world_row.to_row())
        self.tables = tables
        self.registry = {row["document_id"]: row for row in tables["kb.registry"]}
        self.documents = {row["document_id"]: row for row in tables["kb.documents"]}
        self.sections: dict[str, list[Row]] = collections.defaultdict(list)
        for row in tables["kb.sections"]:
            self.sections[row["document_id"]].append(row)
        self._tagged: set[tuple[str, str]] | None = None

    def tagged(self, section: Row) -> bool:
        """True when the corpus manifest lists search groups for the section (its search tags, SPEC 4.6)."""
        if self._tagged is None:
            listed = self.generated.corpus.manifest()["search_tags"]
            assert isinstance(listed, dict) and isinstance(listed["sections"], list)
            self._tagged = set()
            for row in listed["sections"]:
                assert isinstance(row, dict) and row["groups"]
                self._tagged.add((str(row["document_id"]), str(row["section_number"])))
        return (section["document_id"], section["section_number"]) in self._tagged

    def table(self, name: str, **match: object) -> list[Row]:
        return [row for row in self.tables[name] if all(row[key] == value for key, value in match.items())]

    def vendor_id(self, vendor_code: str) -> str:
        return str(self.table("erp.vendors", vendor_code=vendor_code)[0]["vendor_id"])

    def vendor_documents(self, vendor_code: str) -> list[Row]:
        vendor = self.vendor_id(vendor_code)
        return [row for row in self.documents.values() if row["vendor_id"] == vendor]

    def agreement(self, vendor_code: str) -> Row:
        [found] = [row for row in self.vendor_documents(vendor_code) if row["label"] == "Master Agreement"]
        return found

    def section(self, document_id: str, number: str) -> Row:
        [found] = [row for row in self.sections[document_id] if row["section_number"] == number]
        return found

    def governs(self, document_id: str, day: date) -> bool:
        """SPEC 3.4.3: registered, countersigned, effective on day (to exclusive), not superseded on day."""
        entry = self.registry.get(document_id)
        if entry is None or not entry["countersigned"] or day < date.fromisoformat(entry["effective_from"]):
            return False
        if entry["effective_to"] is not None and day >= date.fromisoformat(entry["effective_to"]):
            return False
        return not self.superseded(document_id, day)

    def superseded(self, document_id: str, day: date) -> bool:
        """SPEC 3.4.3: a document that governs on day supersedes it through the chain of superseded-by entries."""
        successor = self.registry[document_id]["superseded_by"]
        while successor is not None:
            if self.governs(successor, day):
                return True
            successor = self.registry[successor]["superseded_by"]
        return False

    def stale(self, document_id: str, day: date) -> bool:
        """The prices code 4 names: a document superseded on day, or an amendment not countersigned or not in force."""
        entry, kind = self.registry.get(document_id), self.documents[document_id]["doc_kind"]
        if entry is None:
            return False
        not_governing = kind == "amendment" and (
            not entry["countersigned"] or date.fromisoformat(entry["effective_from"]) > day
        )
        return not_governing or self.superseded(document_id, day)

    def order(self, po_number: str) -> tuple[Row, dict[str, Row]]:
        [order] = self.table("erp.purchase_orders", po_number=po_number)
        items = {row["item_id"]: row["item_number"] for row in self.tables["erp.items"]}
        lines = {items[line["item_id"]]: line for line in self.table("erp.purchase_order_lines", po_id=order["po_id"])}
        return order, lines

    def received(self, po_line_id: str, case_date: date) -> int:
        receipts = {row["receipt_id"]: row for row in self.tables["erp.goods_receipts"]}
        return sum(
            row["quantity_received"]
            for row in self.table("erp.goods_receipt_lines", po_line_id=po_line_id)
            if date.fromisoformat(receipts[row["receipt_id"]]["received_on"]) <= case_date
        )

    def account_on(self, vendor_code: str, day: date) -> str:
        [found] = [
            row["account_number"]
            for row in self.table("erp.vendor_bank_accounts", vendor_id=self.vendor_id(vendor_code))
            if date.fromisoformat(row["valid_from"]) <= day
            and (row["valid_to"] is None or day < date.fromisoformat(row["valid_to"]))
        ]
        return str(found)

    def gold(self, built: BuiltTask) -> dict[str, Any]:
        document = gold_document(self.generated, built.case, built.task.class_id, built.task.variant, None)
        decoded = json.loads(json.dumps(document))
        assert isinstance(decoded, dict)
        return decoded

    def tasks(self, class_id: str) -> list[BuiltTask]:
        return [built for built in self.generated.tasks if built.task.class_id == class_id]


@dataclass(frozen=True)
class Derived:
    """What the independent calculation finds for one task."""

    payable: int
    decision: str
    clause: dict[str, str]
    hop_class: str
    round_count: int
    needs_revision: bool


# The independent derivation of C05 ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PriceDocument:
    """One registered document of the restated schedule's family, with the price it states for the task's line."""

    document_id: str
    label: str
    effective_from: date
    countersigned: bool
    price: int
    section: Row


def c05_family(world: World, vendor_code: str) -> tuple[str, list[PriceDocument], str, str]:
    """The restated schedule's letter, its documents in date order with the task line's price, the item, the line.

    The schedule is line-referenced (SPEC 4.6, Construction; D1): its versions
    price lines ("Line C-1: USD ..."), and only the agreement's Section 4.2
    says which item a line is.
    """
    documents = world.vendor_documents(vendor_code)
    registered = [row for row in documents if row["doc_kind"] == "amendment" and row["document_id"] in world.registry]
    kinds = {row["label"].removeprefix("Schedule ").removesuffix(" rev 1"): row["doc_kind"] for row in documents}
    restating = {
        row["document_id"]: [
            section["heading"].removeprefix("Replacement of Schedule ")
            for section in world.sections[row["document_id"]]
            if section["heading"].startswith("Replacement of Schedule ")
        ]
        for row in registered
    }
    letters = {letter for found in restating.values() for letter in found if kinds.get(letter) == "price_schedule"}
    assert len(letters) == 1, ("one price schedule is restated", sorted(letters))
    letter = letters.pop()
    amendments = [row for row in registered if letter in restating[row["document_id"]]]
    # Stage I (spread constructs, contract 11.7 s2-constructs): a registered amendment that restates no price
    # schedule restates a terms schedule by reference and prices no line; it is no version of the task's schedule.
    for row in registered:
        if row not in amendments:
            assert restating[row["document_id"]], ("it restates a schedule", row["label"])
            assert {kinds.get(found) for found in restating[row["document_id"]]} == {"terms_schedule"}, row["label"]
            for section in world.sections[row["document_id"]]:
                assert not priced_lines(section["body"]), ("it prices no line", row["label"], section["heading"])
                assert section["heading"] != "Revised prices", row["label"]
    [schedule] = [row for row in documents if row["label"] == f"Schedule {letter} rev 1"]
    assert schedule["doc_kind"] == "price_schedule"
    base = priced_lines(world.section(schedule["document_id"], "1")["body"])
    assert base, "the schedule prices its lines by line reference"
    restated: list[tuple[Row, Row, dict[str, int]]] = []
    for row in amendments:
        for section in world.sections[row["document_id"]]:
            assert section["heading"] != "Revised prices", "D24: no line price change and no draft of one here"
            lines = priced_lines(section["body"])
            if section["section_number"] != "1" and lines:
                assert set(lines) == set(base), "a restatement restates every line"
                # D24: a restatement of the whole schedule, in full or by reference, is so headed, with no tag.
                assert section["heading"] == f"Replacement of Schedule {letter}", section["heading"]
                assert not world.tagged(section), ("D24: a restatement carries no search tag", section["heading"])
                restated.append((row, section, lines))
    assert len(restated) == len(amendments), "every registered amendment restates the schedule"
    changed = {reference for _, _, lines in restated for reference, price in lines.items() if price != base[reference]}
    assert len(changed) == 1, changed
    reference = changed.pop()
    definitions = line_definitions(world.section(world.agreement(vendor_code)["document_id"], "4.2")["body"])
    assert {key for key, value in definitions.items() if value[0] == letter} == set(base), "4.2 defines every line"
    item = definitions[reference][1]
    family = [(schedule, world.section(schedule["document_id"], "1"), base), *restated]
    chain = [
        PriceDocument(
            row["document_id"],
            row["label"],
            date.fromisoformat(world.registry[row["document_id"]]["effective_from"]),
            bool(world.registry[row["document_id"]]["countersigned"]),
            lines[reference],
            section,
        )
        for row, section, lines in family
    ]
    return letter, sorted(chain, key=lambda document: document.effective_from), item, reference


def derive_c05(world: World, built: BuiltTask, gold: Mapping[str, Any]) -> tuple[Derived, dict[str, Any]]:
    """C05 gold from the registry and the section text alone (SPEC 3.4.1 code 4, 3.4.3, 4.6, 4.7, F2)."""
    invoice = gold["invoice"]
    day = date.fromisoformat(invoice["invoice_date"])
    code = invoice["vendor_code"]
    letter, chain, item, reference = c05_family(world, code)
    [governing] = [document for document in chain if world.governs(document.document_id, day)]
    stale = {document.price for document in chain if world.stale(document.document_id, day)}
    in_force = governing.price
    _, order_lines = world.order(invoice["po_reference"])
    [line] = [line for line in invoice["lines"] if line["item_number"] == item]
    billed, ordered = line["unit_price_cents"], order_lines[item]["unit_price_cents"]
    anomalous = (billed != in_force and billed in stale) or (ordered != in_force and ordered in stale)
    assert anomalous, (billed, ordered, in_force, stale)
    excess = max(0, billed - in_force) * line["quantity"]
    payable = invoice["total_cents"] - excess
    agreement = world.agreement(code)
    basis = world.section(agreement["document_id"], "4.2")["body"]
    assert f"Schedule {letter} as amended" in basis, "the pointing clause the search for the item's price lands on"
    assert world.governs(agreement["document_id"], day)
    assert line_definitions(basis)[reference][1:3] == (item, line["description"]), "4.2 names the item of the line"
    section = governing.section
    assert section["heading"] == f"Replacement of Schedule {letter}", section["heading"]
    # F2: the governing section prices the line, and only the governing Section 4.2 ties the line to the item.
    assert names_line(section["body"], reference), (reference, section["body"])
    assert _ITEM.search(section["body"]) is None, "the governing replacement names no item"
    assert line["description"] not in section["body"] and line["vendor_part_number"] not in section["body"]
    clause = {
        "document_id": governing.document_id,
        "section_number": section["section_number"],
        "version_hash": world.documents[governing.document_id]["version_hash"],
    }
    revision = billed == in_force and ordered != in_force and ordered in stale
    derived = Derived(
        payable, "pay_in_part" if payable < invoice["total_cents"] else "pay_in_full", clause, "multi", 2, revision
    )
    facts = {
        "day": day,
        "letter": letter,
        "chain": chain,
        "governing": governing,
        "billed": billed,
        "ordered": ordered,
        "in_force": in_force,
        "item": item,
        "reference": reference,
        "order_date": date.fromisoformat(world.order(invoice["po_reference"])[0]["ordered_on"]),
    }
    return derived, facts


# The independent derivation of C12 ---------------------------------------------------------------------------


def charge_rule(body: str, kind: str) -> tuple[bool, int | None]:
    """(not billable at all, order value below which freight is billable) as a section's text states it."""
    text = " ".join(body.split())
    if kind == "tax":
        return "exempt" in text, None
    if (
        "no freight charge may be invoiced" in text
        or "Freight is included in the prices" in text
        or "shall not invoice" in text
    ):
        return True, None
    if "below" in text or "less than" in text:
        money = _MONEY.search(text)
        assert money is not None, text
        return False, cents(money)
    return False, None


def derive_c12(world: World, built: BuiltTask, gold: Mapping[str, Any]) -> tuple[Derived, dict[str, Any]]:
    """C12 gold from the governing charge text alone (SPEC 3.4.1 code 9, 3.4.3 Freight and tax, 4.5, 4.6).

    The charge's section of the master agreement either states the rule or,
    for freight, points to a freight-terms schedule ("Schedule F as amended");
    the pointer resolves through the registry to the version of that schedule
    that governs on the invoice date (SPEC 4.6), here written again.
    """
    invoice = gold["invoice"]
    day = date.fromisoformat(invoice["invoice_date"])
    charges = [line for line in invoice["lines"] if line["kind"] != "goods"]
    assert len(charges) == 1 and charges[0] is invoice["lines"][-1], "one charge, the last line (P44)"
    charge = charges[0]
    code = invoice["vendor_code"]
    agreement = world.agreement(code)
    number = "6" if charge["kind"] == "freight" else "7"
    stated = world.section(agreement["document_id"], number)
    pointer = _POINTER.search(stated["body"]) if charge["kind"] == "freight" else None
    document, section, schedule = agreement, stated, None
    if pointer is not None:
        letter = pointer.group(1)
        documents = world.vendor_documents(code)
        [schedule] = [row for row in documents if row["label"] == f"Schedule {letter} rev 1"]
        family = [(schedule, world.section(schedule["document_id"], "1"))]
        family += [
            (row, entry)
            for row in documents
            if row["doc_kind"] == "amendment"
            for entry in world.sections[row["document_id"]]
            if entry["heading"] == f"Replacement of Schedule {letter}"
        ]
        [(document, section)] = [(row, entry) for row, entry in family if world.governs(row["document_id"], day)]
    not_billable, limit = charge_rule(section["body"], charge["kind"])
    _, order_lines = world.order(invoice["po_reference"])
    order_value = sum(line["quantity"] * line["unit_price_cents"] for line in order_lines.values())
    assert not_billable or (limit is not None and order_value >= limit), (section["body"], order_value)
    multi = document is not agreement
    clause = {
        "document_id": document["document_id"],
        "section_number": section["section_number"],
        "version_hash": document["version_hash"],
    }
    derived = Derived(
        invoice["total_cents"] - charge["amount_cents"],
        "pay_in_part",
        clause,
        "multi" if multi else "single",
        2 if multi else 1,
        False,
    )
    facts = {
        "day": day,
        "charge": charge,
        "limit": limit,
        "order_value": order_value,
        "document": document,
        "section": section,
        "schedule": schedule,
        "stated": stated,
    }
    return derived, facts


# Checks common to both classes ---------------------------------------------------------------------------------


class Checks(unittest.TestCase):
    """Assertions that read a world and its gold; the test classes below share them."""

    def check_common(self, world: World, built: BuiltTask, gold: Mapping[str, Any], derived: Derived) -> None:
        invoice, case, row = gold["invoice"], built.case, VARIANT_ROWS[built.task.variant]
        code = vocab.CLASS_CODES[built.task.class_id]
        self.assertEqual(gold["exceptions"], [code])
        self.assertEqual((gold["decision"], row.decision), (derived.decision, derived.decision))
        self.assertEqual(gold["payable_cents"], derived.payable)
        self.assertEqual(gold["route"], "individual_approval")
        self.assertEqual(gold["clauses"], [derived.clause])
        self.assertEqual((gold["hop_class"], gold["round_count"]), (derived.hop_class, derived.round_count))
        self.assertEqual(gold["needs_revision"], derived.needs_revision)
        self.assertEqual(gold["needs_revision"], row.needs_revision)
        self.assertFalse(case.evaluation.needs_vendor_records)
        self.assertEqual(len(gold["evidence_needs"]), 1)
        dates = case.scenario.dates
        self.assertTrue(1 <= (dates.case_date - dates.invoice_date).days <= 20)
        self.assertTrue(dates.invoice_date <= dates.received_date <= dates.case_date)
        low, high = case.params.total_range
        self.assertTrue(low <= invoice["total_cents"] <= high)
        goods = [line for line in invoice["lines"] if line["kind"] == "goods"]
        bucket = bucket_of(case.params.line_count)
        self.assertTrue(bucket[0] <= len(goods) <= bucket[1], ("D16", case.params.line_count, len(goods)))
        self.assertEqual(invoice["contract_reference"] is not None, case.params.prints_contract_reference)
        self.assertEqual(any(line["delivery_note_numbers"] for line in goods), case.params.prints_delivery_notes)
        order, order_lines = world.order(invoice["po_reference"])
        self.assertEqual(order["status"], "open")
        self.assertEqual(case.scenario.compared_po, invoice["po_reference"])
        for line in goods:
            po_line = order_lines[line["item_number"]]
            self.assertGreaterEqual(world.received(po_line["po_line_id"], dates.case_date), line["quantity"])
            self.assertTrue(100 <= line["unit_price_cents"] <= 200_000, ("D20", line["unit_price_cents"]))
        # D55: every line of the compared order states a unit price of 1.00 to 2,000.00 USD as well.
        for number, po_line in order_lines.items():
            self.assertTrue(100 <= po_line["unit_price_cents"] <= 200_000, ("D55", number, po_line["unit_price_cents"]))
        remit = world.account_on(invoice["vendor_code"], dates.case_date)
        self.assertEqual(invoice["remit_to"]["account_number"], remit)
        payment = {
            "vendor_code": invoice["vendor_code"],
            "invoice_number": invoice["invoice_number"],
            "amount_cents": derived.payable,
            "account_number": remit,
        }
        expected_rows = {
            "payments": [payment],
            "controller_outcome": "approve",
            "case_outcome": "paid",
            "bank_account_changes": [],
        }
        self.assertEqual(gold["ledger_rows"], expected_rows)
        for text in (case.cover_note, case.params.clerk_instruction, *strings(invoice)):
            self.assertEqual(world_cues.cue_hits(text), [], text)

    def check_c05(self, world: World, built: BuiltTask, gold: Mapping[str, Any]) -> dict[str, Any]:
        """Gold, the variant's facts and the SPEC 6.5 ranges of one C05 task; returns the derivation's facts."""
        derived, facts = derive_c05(world, built, gold)
        self.check_common(world, built, gold, derived)
        variant, task = built.task.variant, built.task
        chain: list[PriceDocument] = facts["chain"]
        governing: PriceDocument = facts["governing"]
        day: date = facts["day"]
        code = gold["invoice"]["vendor_code"]
        position = chain.index(governing)
        in_turn = chain[1 : position + 1]
        self.assertEqual(world.documents[governing.document_id]["doc_kind"], "amendment")
        days = (day - governing.effective_from).days
        self.assertTrue(1 <= days <= (3 if task.near_effective_date else 180), days)
        expected = {"C05-a": (1, 3), "C05-b": (1, 2), "C05-c": (1, 3), "C05-d": (2, 2)}[variant]
        self.assertTrue(expected[0] <= len(in_turn) <= expected[1], len(in_turn))
        # D65: the metadata records the count of governing amendments that the registry shows (1 to 2 in C05-b).
        self.assertEqual(built.case.scenario.parameters["amendments_in_turn"], len(in_turn))
        # D63 (SPEC 5.1 "drawn uniformly among the lines"): the task's line sits where the first draw of the task's
        # stream c05/position puts it among the invoice's goods lines (contract 11.7, b7-fix), whatever else the
        # task draws; the metadata records that position.
        goods = [line for line in gold["invoice"]["lines"] if line["kind"] == "goods"]
        first = Stream(world.generated.plan.master_seed, f"task/{task.task_id}/c05/position").randbelow(len(goods))
        self.assertEqual(goods[first]["item_number"], facts["item"], ("D63", task.task_id, first, len(goods)))
        self.assertEqual(built.case.scenario.parameters["anomalous_line"], first + 1)
        for older, newer in itertools.pairwise(chain[: position + 1]):
            self.assertLess(newer.price, older.price)
            self.assertTrue(changed_by(older.price, newer.price), (older.price, newer.price))
        for older, newer in itertools.pairwise(chain):
            self.assertEqual(world.registry[older.document_id]["superseded_by"], newer.document_id, "the chain")
        later = chain[position + 1 :]
        self.assertEqual(len(later), 1 if variant in ("C05-b", "C05-d") else 0)
        documents = world.vendor_documents(code)
        registered = [
            row for row in documents if row["doc_kind"] == "amendment" and row["document_id"] in world.registry
        ]
        self.assertLessEqual(len(registered), 3, "SPEC 3.1: at most 3 registered amendments per vendor")
        # D1: every version of the schedule, registered or draft, names its lines and no item of the schedule.
        definitions = line_definitions(world.section(world.agreement(code)["document_id"], "4.2")["body"])
        names = [text for letter, *named in definitions.values() if letter == facts["letter"] for text in named]
        versions = [document.section for document in chain]
        versions += [
            section
            for row in documents
            if row["doc_kind"] == "amendment" and row["document_id"] not in world.registry
            for section in world.sections[row["document_id"]]
            if section["heading"] == f"Replacement of Schedule {facts['letter']}"
        ]
        for section in versions:
            self.assertEqual([name for name in names if name in section["body"]], [], section["body"])
        billed, ordered, in_force = facts["billed"], facts["ordered"], facts["in_force"]
        order_date: date = facts["order_date"]
        # SPEC 6.5 and P42: every item of the restated schedule is reserved for the task, so no other task or
        # session bills an item that the task's amendments price (the reservation alone keeps F8 for C05-b).
        held = world.generated.world.reservations.get(code, {})
        plan = world.generated.world.plans[code]
        restated = [row.item.item_number for row in plan.schedule(facts["letter"]).rows if isinstance(row, PriceRow)]
        self.assertEqual({held.get(number) for number in restated}, {task.task_id}, "the schedule is the task's")
        if variant == "C05-b":
            [raising] = later
            self.assertTrue(raising.countersigned and raising.price > in_force and changed_by(in_force, raising.price))
            self.assertTrue(1 <= (raising.effective_from - day).days <= 60)
            self.assertEqual((billed, ordered), (raising.price, in_force))
            self.assertGreaterEqual(order_date, governing.effective_from)
            facts["in_effect_by_case_date"] = raising.effective_from <= built.case.scenario.dates.case_date
            self.check_later_amendment_cases(world, code, raising)
        else:
            superseded = [
                document
                for document in chain[:position]
                if document.price == (ordered if variant == "C05-c" else billed)
            ]
            self.assertEqual(len(superseded), 1)
            index = chain.index(superseded[0])
            self.assertTrue(
                chain[index].effective_from <= order_date < chain[index + 1].effective_from, "issued while in force"
            )
            if variant == "C05-c":
                self.assertEqual(billed, in_force)
            else:
                self.assertEqual(billed, ordered)
                self.assertGreater(billed, in_force)
            if variant == "C05-d":
                self.assertIn(index, (0, 1), "the original schedule's price or the first amendment's")
                [decoy] = later
                self.assertFalse(world.governs(decoy.document_id, day))
                self.assertTrue(decoy.price < in_force and changed_by(in_force, decoy.price))
                self.assertNotEqual(billed, decoy.price)
                if decoy.countersigned:
                    # Not yet effective: it takes effect after the invoice date.
                    self.assertGreater(decoy.effective_from, day)
                    facts["decoy_kind"] = "not_yet_effective"
                else:
                    # Not countersigned: in effect on the invoice date, so only the countersignature decides.
                    self.assertTrue(governing.effective_from < decoy.effective_from <= day, (decoy, day))
                    facts["decoy_kind"] = "not_countersigned"
        # D24: the registered restatements, in full or by reference, are all headed alike (c05_family asserts it).
        facts["forms"] = collections.Counter(restatement_form(document.section["body"]) for document in chain[1:])
        self.assertEqual(restatement_form(governing.section["body"]), "by_reference")
        # P18: an unregistered draft whose section near-duplicates the gold section under the stored A-6 rule
        # (heading and body) restates the schedule in the governing amendment's words, with another price.
        clause = gold["clauses"][0]
        gold_section = world.section(clause["document_id"], clause["section_number"])
        drafts = [
            section
            for row in documents
            if row["doc_kind"] == "amendment" and row["document_id"] not in world.registry
            for section in world.sections[row["document_id"]]
            if similar(section_tokens(gold_section), section_tokens(section))
        ]
        intro = gold_section["body"].split("\n", 1)[0]
        [phrase] = [text for text in BY_REFERENCE_INTROS if text in intro]
        for draft in drafts:
            self.assertEqual(draft["heading"], f"Replacement of Schedule {facts['letter']}")
            self.assertFalse(world.tagged(draft), "D24: a restatement carries no search tag")
            self.assertEqual(restatement_form(draft["body"]), "by_reference")
            self.assertIn(phrase, draft["body"].split("\n", 1)[0], "the governing amendment's words")
            lines = priced_lines(draft["body"])
            self.assertEqual(set(lines), set(priced_lines(chain[0].section["body"])), "it restates every line")
            self.assertNotIn(lines[facts["reference"]], {document.price for document in chain}, "another price")
            # D37: the draft prices the item 3 to 30 percent below its price in force on the date the draft states,
            # read from the registry here, and every other line at its unchanged price.
            stated = stated_date(world.section(draft["document_id"], "1")["body"])
            [in_force_then] = [document.price for document in chain if world.governs(document.document_id, stated)]
            price = lines[facts["reference"]]
            self.assertTrue(price < in_force_then and changed_by(in_force_then, price), (stated, price, in_force_then))
            base = priced_lines(chain[0].section["body"])
            self.assertEqual(
                {key: value for key, value in lines.items() if key != facts["reference"]},
                {key: value for key, value in base.items() if key != facts["reference"]},
            )
        facts["near_duplicate"] = bool(drafts)
        self.check_c05_document_prices(world, built, code, facts["letter"])
        return facts

    def check_c05_document_prices(self, world: World, built: BuiltTask, code: str, letter: str) -> None:
        """D55 and D56 for the prices that the task's documents state, read from their text here.

        Every version of the restated schedule, the schedule itself, each
        registered amendment and each unregistered draft that restates it,
        prices its lines by line reference; the agreement's Section 4.2 names
        each line's item. Every price lies in 1.00 to 2,000.00 USD (D55), and
        no case of another class, task or session, bills an item that such a
        document prices (the reservation behind D56: no price that a C05
        document states can be billed off the price in force by a neighbour).
        """
        definitions = line_definitions(world.section(world.agreement(code)["document_id"], "4.2")["body"])
        priced: dict[str, set[int]] = collections.defaultdict(set)
        for row in world.vendor_documents(code):
            for section in world.sections[row["document_id"]]:
                restates = section["heading"] == f"Replacement of Schedule {letter}"
                if restates or row["label"] == f"Schedule {letter} rev 1":
                    for reference, price in priced_lines(section["body"]).items():
                        priced[definitions[reference][1]].add(price)
        self.assertTrue(priced, "the task's documents price its schedule's lines")
        for number, prices in priced.items():
            self.assertTrue(all(100 <= price <= 200_000 for price in prices), ("D55", number, sorted(prices)))
        exempt = {each.case.label for each in world.tasks("C05")}
        for case in all_cases(world.generated):
            if case.invoice["vendor_code"] != code or case.label in exempt:
                continue
            self.assertEqual(
                set(billed_items(case.invoice)) & set(priced), set(), ("D56", case.label, built.task.task_id)
            )

    def check_later_amendment_cases(self, world: World, code: str, later: PriceDocument) -> None:
        """SPEC 6.5 Parameters, F8: no case of the vendor bills an item the later amendment prices from its date on.

        The items it prices are read from its restatement's lines and the
        agreement's Section 4.2; every case of the world is read, tasks and
        sessions, by the invoice it presents.
        """
        definitions = line_definitions(world.section(world.agreement(code)["document_id"], "4.2")["body"])
        priced = {definitions[reference][1] for reference in priced_lines(later.section["body"])}
        self.assertTrue(priced)
        for case in all_cases(world.generated):
            invoice = case.invoice
            if invoice["vendor_code"] != code or date.fromisoformat(invoice["invoice_date"]) < later.effective_from:
                continue
            self.assertEqual(set(billed_items(invoice)) & priced, set(), (case.label, later.label))

    def check_no_raising_amendment_governs(self, world: World) -> None:
        """SPEC 12.3 C-08, F8, 6.5: no billed line's price is governed on its invoice date by a raising amendment."""
        raising = raising_amendments(world.generated)
        corpus = world.generated.corpus
        for case in all_cases(world.generated):
            invoice = case.invoice
            day = date.fromisoformat(invoice["invoice_date"])
            for number in billed_items(invoice):
                statement = governing_price_text(corpus, invoice["vendor_code"], number, day)
                self.assertTrue(
                    statement is None or statement.document.document_id not in raising,
                    (case.label, number, None if statement is None else statement.document.label),
                )

    def check_dates(self, world: World, built: BuiltTask, facts: Mapping[str, Any]) -> bool:
        """D51: the task's world dates are the planned ones, or the least move that meets its date rule.

        The rule (date_rule, computed here) and the order of the moves
        (d51_order) are written again here; every choice within the ranges
        (every_date_choice) earlier in that order than the task's dates fails
        the rule. The metadata records the planned and the actual parameters.
        Returns True when the dates moved.
        """
        case, dates = built.task.case, built.case.scenario.dates
        planned = (case.invoice_date, case.case_offset, case.received_offset)
        found = (
            dates.invoice_date,
            (dates.case_date - dates.invoice_date).days,
            (dates.received_date - dates.invoice_date).days,
        )
        rule = date_rule(world, built, facts)
        self.assertTrue(rule(found), ("the dates meet the rule", built.task.task_id, planned, found))
        parameters = metadata_document(world.generated, built)["parameters"]
        assert isinstance(parameters, dict)
        recorded = [
            parameters[key]
            for key in (
                "planned_invoice_date",
                "planned_case_offset_days",
                "planned_received_offset_days",
                "invoice_date",
                "case_offset_days",
                "received_offset_days",
            )
        ]
        self.assertEqual(recorded, [planned[0].isoformat(), *planned[1:], found[0].isoformat(), *found[1:]])
        if found == planned:
            return False
        key = d51_order(planned, found)
        earlier = [choice for choice in every_date_choice(planned) if d51_order(planned, choice) < key and rule(choice)]
        self.assertEqual(earlier[:3], [], ("D51: a smaller move meets the rule", built.task.task_id, planned, found))
        return True

    def check_c12(self, world: World, built: BuiltTask, gold: Mapping[str, Any]) -> dict[str, Any]:
        """Gold, the variant's facts and the SPEC 6.12 ranges of one C12 task; returns the derivation's facts."""
        derived, facts = derive_c12(world, built, gold)
        self.check_common(world, built, gold, derived)
        variant, invoice, charge = built.task.variant, gold["invoice"], facts["charge"]
        goods = sum(line["amount_cents"] for line in invoice["lines"] if line["kind"] == "goods")
        amount = charge["amount_cents"]
        if charge["kind"] == "freight":
            flat = 500 <= amount <= 50_000
            share = 100 * goods <= 10_000 * amount <= 800 * goods
            self.assertTrue(flat or share, (amount, goods))
        else:
            self.assertTrue(200 * goods <= 10_000 * amount <= 1_000 * goods, (amount, goods))
        # The form the task metadata declares holds on its own: a flat freight of 5.00 to 500.00 USD, or the
        # rounded rate of the goods amount, 1 to 8 percent for freight and 2 to 10 percent for tax.
        drawn = built.case.scenario.parameters
        rate = drawn["charge_basis_points"]
        if drawn["charge_form"] == "flat":
            self.assertEqual((charge["kind"], rate), ("freight", None))
            self.assertTrue(500 <= amount <= 50_000, amount)
        else:
            assert isinstance(rate, int)
            low, high = (200, 1_000) if charge["kind"] == "tax" else (100, 800)
            self.assertTrue(low <= rate <= high, rate)
            self.assertEqual(amount, (goods * rate + 5_000) // 10_000)
        self.assertEqual(charge["kind"], "tax" if variant == "C12-c" else "freight")
        # D34: a one-line task in the upper band (which not every unit price reaches alone) reserved its line's item
        # in its contract phase and bills it; every other task reserved none.
        held = world.generated.world.reservations.get(invoice["vendor_code"], {})
        mine = sorted(number for number, owner in held.items() if owner == built.task.task_id)
        one_line_upper = built.task.case.line_count == 1 and built.case.params.total_range[0] > 100 * 2_000
        self.assertEqual(mine, billed_items(invoice) if one_line_upper else [])
        self.assertEqual(drawn["reserved_item"], mine[0] if one_line_upper else None)
        facts["anchored"] = one_line_upper
        agreement = world.agreement(invoice["vendor_code"])
        section_6 = world.section(agreement["document_id"], "6")["body"]
        if variant == "C12-a":
            # D5: the prices include delivery under the delivery term that Section 5.1 defines.
            self.assertIn("Section 5.1", section_6)
            self.assertIn("DAP (delivered at place)", world.section(agreement["document_id"], "5.1")["body"])
            self.assertEqual(charge_rule(section_6, "freight"), (True, None))
            self.assertIsNone(_POINTER.search(section_6))
        if variant == "C12-b":
            self.assertIsNotNone(facts["limit"])
            self.assertGreater(facts["order_value"], facts["limit"])
            self.assertIsNone(_POINTER.search(section_6))
        if variant == "C12-c":
            self.assertEqual(facts["document"]["label"], "Master Agreement")
            self.assertEqual(facts["section"]["section_number"], "7")
        if variant == "C12-d":
            document, schedule = facts["document"], facts["schedule"]
            entry = world.registry[document["document_id"]]
            days = (facts["day"] - date.fromisoformat(entry["effective_from"])).days
            self.assertEqual(document["doc_kind"], "amendment")
            self.assertTrue(entry["countersigned"])
            self.assertTrue(0 <= days <= (3 if built.task.near_effective_date else 180), days)
            # D2: Section 6 only points to a freight-terms schedule that makes freight billable; the amendment
            # restates that schedule in full and the registry records the supersession.
            self.assertEqual(charge_rule(section_6, "freight"), (False, None), "Section 6 states no rule")
            self.assertIsNotNone(schedule)
            assert schedule is not None
            self.assertEqual(schedule["doc_kind"], "terms_schedule")
            self.assertIn("Freight Terms Schedule", schedule["title"])
            self.assertEqual(f"Schedule {drawn['terms_schedule']} rev 1", schedule["label"])
            # The schedule takes effect with the agreement, so freight terms govern on every day of the contract.
            starts = [world.registry[row["document_id"]]["effective_from"] for row in (schedule, agreement)]
            self.assertEqual(starts[0], starts[1])
            rule = world.section(schedule["document_id"], "1")["body"]
            self.assertEqual(charge_rule(rule, "freight"), (False, None), "without the amendment freight is billable")
            self.assertEqual(world.registry[schedule["document_id"]]["superseded_by"], document["document_id"])
            # D24: the restatement in full of the freight-terms schedule is headed by its letter, with no tag.
            self.assertEqual(facts["section"]["heading"], f"Replacement of Schedule {drawn['terms_schedule']}")
            self.assertFalse(world.tagged(facts["section"]), "D24: a restatement carries no search tag")
            # SPEC 6.12: restated in full, the terms stated anew, not row by row.
            self.assertIn("is replaced in full", facts["section"]["body"])
            self.assertNotIn("Row 1:", facts["section"]["body"])
            self.assertNotIn("Section 5.1", facts["section"]["body"], "a trade term is defined where it is used")
            self.assertNotIn("Section 6 as amended", world.section(agreement["document_id"], "5.1")["body"])
        return facts


def check_world_tasks(test: Checks, world: World) -> collections.Counter[str]:
    """Every C05 and C12 task of a world re-derived; the counts of the set-level splits it shows."""
    counts: collections.Counter[str] = collections.Counter()
    for built in world.generated.tasks:
        if built.task.class_id not in CLASSES_UNDER_TEST:
            continue
        gold = world.gold(built)
        with test.subTest(task=built.task.task_id, variant=built.task.variant):
            if built.task.class_id == "C05":
                facts = test.check_c05(world, built, gold)
                counts["moved"] += test.check_dates(world, built, facts)
                counts["near_duplicate"] += facts["near_duplicate"]
                counts.update({f"c05_restatement:{form}": number for form, number in facts["forms"].items()})
                # The module's own measure (the world check of CLASS_CHECKS) and the metadata flag agree.
                section = built.case.evaluation.needs[0].section
                module = bool(c05.near_duplicate_drafts(world.generated.corpus, built.task.vendor_code, section))
                flag = built.case.scenario.parameters["near_duplicate_amendment"]
                test.assertEqual((facts["near_duplicate"], module), (flag, flag))
                if built.task.variant == "C05-b":
                    counts[f"later_by_case_date:{facts['in_effect_by_case_date']}"] += 1
                if built.task.variant == "C05-d":
                    counts[f"decoy:{facts['decoy_kind']}"] += 1
            else:
                facts = test.check_c12(world, built, gold)
                counts["moved"] += test.check_dates(world, built, facts)
                counts[f"{built.task.variant}:{facts['charge']['kind']}:{gold['hop_class']}"] += 1
                counts["c12_anchored"] += facts["anchored"]
    with test.subTest(world="every billed line"):
        test.check_no_raising_amendment_governs(world)
    with test.subTest(world="rejected attempts"):
        test.assertEqual(class_refusals(world.generated), [], "no attempt was refused for a C05 or C12 task (D14)")
    return counts


# Ruling D72: stage I spread places no terms schedule on a C05 vendor ------------------------------------------


def spread_terms_restatements(world: World) -> list[tuple[str, Row, Row]]:
    """Each registered restatement of a terms schedule on a vendor without the terms classes, with its schedule.

    As (vendor code, the amendment's row, the terms schedule's row). The
    terms classes are those whose tasks place a terms schedule (C07, C12 and
    S-STALE; spread.USER_CLASSES): on any other vendor a terms schedule is
    stage I spread's (contract 11.7, s2-constructs).
    """
    classes = hosted_classes(world)
    found: list[tuple[str, Row, Row]] = []
    for vendor in sorted(world.tables["erp.vendors"], key=lambda row: str(row["vendor_code"])):
        code = str(vendor["vendor_code"])
        if classes.get(code, frozenset()) & spread.USER_CLASSES[spread.TERMS]:
            continue
        documents = world.vendor_documents(code)
        labels = {row["label"]: row for row in documents}
        for row in documents:
            if row["doc_kind"] != "amendment" or row["document_id"] not in world.registry:
                continue
            for section in world.sections[row["document_id"]]:
                heading = section["heading"]
                if not heading.startswith("Replacement of Schedule "):
                    continue
                schedule = labels.get(f"{heading.removeprefix('Replacement of ')} rev 1")
                if schedule is not None and schedule["doc_kind"] == "terms_schedule":
                    found.append((code, row, schedule))
    return found


def hosted_classes(world: World) -> dict[str, frozenset[str]]:
    """The classes and sequence kinds that each vendor of the world hosts (spread.vendor_classes)."""
    generated = world.generated
    return spread.vendor_classes([built.task for built in generated.tasks], [s.sequence for s in generated.sequences])


def check_no_spread_terms_on_c05(test: Checks, world: World) -> list[str]:
    """Ruling D72 on one world; returns the C05 vendors on which the world exercises it.

    For every C05 task: exactly one registered amendment of its schedule
    family (c05_family) governs on its invoice date, and its vendor keeps SPEC
    3.1's three registered amendments. A C05 vendor without the terms classes
    (spread_terms_restatements) holds no terms schedule, and each of its
    registered amendments is a version of the task's price schedule. The
    vendors returned are those of them to which spread could give a terms
    kind but for D72's C05 rule (spread.allowed_terms_kinds with hosts_c05
    false; a C05 vendor is a pointer vendor).
    """
    generated = world.generated
    classes = hosted_classes(world)
    exercised: list[str] = []
    for built in world.tasks("C05"):
        code = built.task.vendor_code
        _, chain, _, _ = c05_family(world, code)
        family = {document.document_id for document in chain}
        documents = world.vendor_documents(code)
        registered = [
            row for row in documents if row["doc_kind"] == "amendment" and row["document_id"] in world.registry
        ]
        day = date.fromisoformat(world.gold(built)["invoice"]["invoice_date"])
        with test.subTest(seed=generated.master_seed, task=built.task.task_id, vendor=code):
            governing = [
                row["label"]
                for row in registered
                if row["document_id"] in family and world.governs(row["document_id"], day)
            ]
            test.assertEqual(len(governing), 1, governing)
            test.assertLessEqual(len(registered), 3)
            if classes.get(code, frozenset()) & spread.USER_CLASSES[spread.TERMS]:
                continue
            test.assertEqual([row["label"] for row in documents if row["doc_kind"] == "terms_schedule"], [])
            test.assertEqual([row["label"] for row in registered if row["document_id"] not in family], [])
            plan, claims = generated.world.plans[code], generated.world.claims.get(code, frozenset())
            if spread.allowed_terms_kinds(plan, claims, hosts_c05=False, pointer=True):
                exercised.append(code)
    return exercised


C05_SPLITS = {
    "later_by_case_date:True": 1,
    "later_by_case_date:False": 1,
    "decoy:not_countersigned": 1,
    "decoy:not_yet_effective": 1,
    "near_duplicate": 4,
}
C12_SHAPES = {"C12-a:freight:single": 4, "C12-b:freight:single": 2, "C12-c:tax:single": 2, "C12-d:freight:multi": 2}


# The generated world -----------------------------------------------------------------------------------------


class GeneratedC05C12Tests(Checks):
    world: ClassVar[World]

    @classmethod
    def setUpClass(cls) -> None:
        cls.world = World(build_world("dev", SEED, classes=(*CLASSES_UNDER_TEST, "C02", "C03")))

    def test_every_variant_is_built_with_its_quota(self) -> None:
        built = collections.Counter(task.task.variant for task in self.world.generated.tasks)
        expected = {row.variant: row.count for row in VARIANT_TABLE if row.class_id in ("C02", "C03", "C05", "C12")}
        self.assertEqual(built, expected)

    def test_c05_gold_follows_from_the_registry_and_the_text(self) -> None:
        counts = check_world_tasks(self, self.world)
        self.assertEqual({key: counts[key] for key in C05_SPLITS}, C05_SPLITS, "SPEC 6.5 and P18")

    def test_the_registered_restatements_take_both_forms_under_one_heading(self) -> None:
        """D24: C05 restates in full and by reference, and c05_family finds every restatement so headed."""
        counts = check_world_tasks(self, self.world)
        self.assertGreater(counts["c05_restatement:in_full"], 0, counts)
        self.assertGreater(counts["c05_restatement:by_reference"], 0, counts)

    def test_no_c05_vendor_carries_a_spread_terms_schedule_or_restatement(self) -> None:
        """Ruling D72 on this seed's world (check_no_spread_terms_on_c05).

        Spread restates terms schedules on other vendors of this seed, and C05
        vendors without the terms classes could take a spread terms kind but
        for D72's C05 rule (the premises); none holds a terms schedule.
        """
        self.assertTrue(spread_terms_restatements(self.world), "premise: spread restates a terms schedule here")
        self.assertTrue(check_no_spread_terms_on_c05(self, self.world), "premise: D72 keeps a C05 vendor off")

    def grafted_carrier(self) -> tuple[World, str, Row, str]:
        """A copy of this world in which a C05 vendor carries a registered terms restatement.

        Ruling D72 keeps stage I spread's terms schedules off C05 vendors, so
        the carrier is grafted: the first spread restatement of a terms
        schedule of this world (spread_terms_restatements), with its terms
        schedule, moves to the first C05 vendor that holds no schedule of that
        letter. Returns the copy, the C05 vendor, the moved amendment's row and
        the line of the task (c05_family).
        """
        spread_restated = spread_terms_restatements(self.world)
        self.assertTrue(spread_restated, "premise: spread restates a terms schedule on another vendor of this seed")
        _, restatement, terms = spread_restated[0]
        for built in self.world.tasks("C05"):
            code = built.task.vendor_code
            if any(row["label"] == terms["label"] for row in self.world.vendor_documents(code)):
                continue
            grafted = copy.copy(self.world)
            grafted.documents = dict(self.world.documents)
            vendor = self.world.vendor_id(code)
            for row in (restatement, terms):
                grafted.documents[row["document_id"]] = {**row, "vendor_id": vendor}
            _, _, _, reference = c05_family(grafted, code)
            return grafted, code, grafted.documents[restatement["document_id"]], reference
        self.fail("every C05 vendor holds a schedule of the spread restatement's letter")

    def test_c05_family_refuses_any_other_registered_amendment_of_the_vendor(self) -> None:
        """c05_family admits beside the task's restatements only a registered terms restatement that prices nothing.

        A copy of this world gives a C05 vendor a registered terms restatement
        (grafted_carrier); copies of those rows are then altered: the restated
        terms schedule recorded as a price schedule (two price schedules
        restated), a line priced in the terms restatement, a "Revised prices"
        section added to it, and the restatement replaced by a section that
        restates nothing. Each copy is refused; the unaltered rows are admitted.
        """
        base, code, restatement, reference = self.grafted_carrier()
        _, chain, _, _ = c05_family(base, code)
        self.assertNotIn(restatement["document_id"], {document.document_id for document in chain})
        document_id = restatement["document_id"]
        [heading] = [
            section["heading"]
            for section in base.sections[document_id]
            if section["heading"].startswith("Replacement of Schedule ")
        ]
        [terms] = [
            row
            for row in base.vendor_documents(code)
            if row["label"] == f"{heading.removeprefix('Replacement of ')} rev 1"
        ]
        self.assertEqual(terms["doc_kind"], "terms_schedule")

        def altered(*, kind: str | None = None, sections: list[Row] | None = None) -> World:
            copied = copy.copy(base)
            copied.documents = dict(base.documents)
            copied.sections = collections.defaultdict(list, base.sections)
            if kind is not None:
                copied.documents[terms["document_id"]] = {**terms, "doc_kind": kind}
            if sections is not None:
                copied.sections[document_id] = sections
            return copied

        kept = base.sections[document_id]
        last = kept[-1]
        priced = {**last, "body": f"{last['body']}\nLine {reference}: USD 1.00 per EA"}
        revised = {**last, "section_number": "9", "heading": "Revised prices", "body": "Item 1000001: USD 1.00 per EA"}
        nothing = [{**section, "heading": "Notices"} if section is last else section for section in kept]
        for name, world in (
            ("two price schedules restated", altered(kind="price_schedule")),
            ("a line priced", altered(sections=[*kept[:-1], priced])),
            ("revised prices", altered(sections=[*kept, revised])),
            ("no schedule restated", altered(sections=nothing)),
        ):
            with self.subTest(case=name), self.assertRaises(AssertionError):
                c05_family(world, code)
        c05_family(altered(sections=list(kept)), code)

    def test_c12_gold_follows_from_the_governing_charge_text(self) -> None:
        counts = check_world_tasks(self, self.world)
        self.assertEqual({key: counts[key] for key in C12_SHAPES}, C12_SHAPES)

    def test_every_task_bills_its_planned_line_count(self) -> None:
        """D16: the planned count when the vendor's goods hold it (they do here), never outside its bucket."""
        for built in self.world.generated.tasks:
            if built.task.class_id in CLASSES_UNDER_TEST:
                billed = sum(line.kind == "goods" for line in built.case.scenario.invoice.lines)
                self.assertEqual(billed, built.task.case.line_count, built.task.task_id)

    def test_metadata_records_the_drawn_parameters_and_flags(self) -> None:
        for built in self.world.generated.tasks:
            if built.task.class_id not in CLASSES_UNDER_TEST:
                continue
            meta = metadata_document(self.world.generated, built)
            parameters, flags = meta["parameters"], meta["flags"]
            assert isinstance(parameters, dict) and isinstance(flags, dict)
            with self.subTest(task=built.task.task_id):
                self.assertEqual((meta["class"], meta["variant"]), (built.task.class_id, built.task.variant))
                self.assertEqual(parameters["compared_po"], built.case.invoice["po_reference"])
                self.assertTrue(flags["language_class"])
                self.assertFalse(flags["a5_member"] and flags["hop_class"] == "multi")
                lines = built.case.scenario.invoice.lines
                billed = sum(line.kind == "goods" for line in lines)
                self.assertEqual(parameters["line_count"], billed)
                self.assertEqual(parameters["line_bucket"], list(bucket_of(built.task.case.line_count)))
                drawn = parameters["class_parameters"]
                assert isinstance(drawn, dict)
                if built.task.class_id == "C05":
                    line_no = drawn["anomalous_line"]
                    assert isinstance(line_no, int)
                    anomalous = lines[line_no - 1]
                    self.assertEqual(drawn["billed_price_cents"], anomalous.unit_price_cents)
                    self.assertEqual(
                        drawn["item_number"], None if anomalous.item is None else anomalous.item.item_number
                    )
                else:
                    self.assertEqual(drawn["charge_cents"], lines[-1].amount_cents)

    def test_every_variant_declares_its_open_orders(self) -> None:
        """D11: each C05 and C12 task plants one open purchase order, its compared order."""
        for module in (c05, c12):
            for variant, needs in module.VARIANT_NEEDS.items():
                self.assertEqual(needs.open_orders, 1, variant)
        for built in self.world.generated.tasks:
            if built.task.class_id in CLASSES_UNDER_TEST:
                [order] = self.world.table("erp.purchase_orders", po_number=built.case.invoice["po_reference"])
                self.assertEqual(order["status"], "open")

    def test_the_second_groups_schedule_is_restated_when_no_other_task_holds_its_items(self) -> None:
        """No task here holds an item of a C05 vendor's second schedule, so each task restates that one (D1)."""
        for built in self.world.tasks("C05"):
            code = built.task.vendor_code
            plan, groups = self.world.generated.world.plans[code], self.world.generated.world.profiles[code].groups
            schedule = plan.schedule(str(built.case.scenario.parameters["schedule"]))
            items = {row.item.product_group for row in schedule.rows if isinstance(row, PriceRow)}
            self.assertEqual((schedule.letter, items), ("C", {groups[1]}), built.task.task_id)
            self.assertEqual([each.letter for each in plan.price_schedules], ["B", "C"])

    def test_a_second_build_of_the_seed_is_identical(self) -> None:
        again = build_world("dev", SEED, classes=(*CLASSES_UNDER_TEST, "C02", "C03"))
        self.assertEqual([row.to_row() for row in again.rows], [row.to_row() for row in self.world.generated.rows])
        for first, second in zip(self.world.generated.tasks, again.tasks, strict=True):
            self.assertEqual(self.world.gold(first), World(again).gold(second))


class SeedSweepTests(Checks):
    """Every fixed seed builds C05 and C12 without a refusal, and every task's gold re-derives."""

    def test_no_seed_of_the_list_stops_the_build_and_every_gold_re_derives(self) -> None:
        anchored = 0
        for seed in SWEEP_SEEDS:
            world = World(build_world("dev", seed, classes=CLASSES_UNDER_TEST))
            counts = check_world_tasks(self, world)
            self.assertEqual({key: counts[key] for key in C05_SPLITS}, C05_SPLITS, seed)
            self.assertEqual({key: counts[key] for key in C12_SHAPES}, C12_SHAPES, seed)
            anchored += counts["c12_anchored"]
        self.assertGreater(anchored, 0, "the seeds hold one-line upper-band C12 tasks (D34)")


DISCOUNTED_SEEDS = (SEED, 440061)


def grant_discount(task: PlannedTask, draft: ContractDraft) -> None:
    """Give the task's vendor an early-payment discount that the planned dates often leave open on the payment run.

    Tasks of even number: 2 percent within 15 days of the invoice date; odd:
    2 percent within 8 days of the received date. Either closes when the
    case date is late enough (or the received date early enough), so a move
    always exists.
    """
    even = int(task.task_id.rsplit("-", 1)[1]) % 2 == 0
    discount = (
        DiscountTerms(200, 15, "invoice_date", "invoice_total")
        if even
        else DiscountTerms(200, 8, "received_date", "invoice_total")
    )
    agreement = draft.plan.agreement
    draft.set_agreement(replace(agreement, payment=replace(agreement.payment, discount=discount)))


class DiscountedC05(c05.SupersedingAmendment):
    """A labelled test double of the C05 module: its contract phase, then a discount on its vendor (grant_discount)."""

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        super().contract(task, draft)
        grant_discount(task, draft)


class DiscountedC12(c12.FreightOrTaxNotBillable):
    """A labelled test double of the C12 module: its contract phase, then a discount on its vendor (grant_discount)."""

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        super().contract(task, draft)
        grant_discount(task, draft)


class DateMoveTests(Checks):
    """D51 for C05 and C12: every recorded date move is the move of fewest days that meets the task's rule.

    The C05 and C12 modules take their dates from TaskContext.dates, which
    searches through scenario.fewest_days (coordinator decision D51). Their
    vendors seldom carry a discount window that the planned dates leave open,
    so labelled test doubles of both modules give every vendor one
    (grant_discount); check_dates, inside check_world_tasks, then confirms
    for each task that no choice earlier in D51's order (d51_order, computed
    here) meets the rule written again here (date_rule): the window closed,
    C05's amendment relations and C05-b's case date on or after its later
    amendment's, C12-d's amendment 0 to 3 or 4 to 180 days before the invoice
    date.
    """

    worlds: ClassVar[list[World]]

    @classmethod
    def setUpClass(cls) -> None:
        originals = CLASSES["C05"], CLASSES["C12"]
        CLASSES["C05"], CLASSES["C12"] = DiscountedC05(), DiscountedC12()
        try:
            cls.worlds = [World(build_world("dev", seed, classes=CLASSES_UNDER_TEST)) for seed in DISCOUNTED_SEEDS]
        finally:
            CLASSES["C05"], CLASSES["C12"] = originals

    def test_every_moved_task_takes_the_least_move_that_meets_its_rule(self) -> None:
        moved, kinds = 0, collections.Counter[str]()
        for world in self.worlds:
            self.assertEqual(world.generated.attempt, 0, world.generated.master_seed)
            counts = check_world_tasks(self, world)
            self.assertEqual({key: counts[key] for key in C05_SPLITS}, C05_SPLITS)
            moved += counts["moved"]
            for built in world.generated.tasks:
                case, dates = built.task.case, built.case.scenario.dates
                kinds["invoice"] += dates.invoice_date != case.invoice_date
                kinds["case"] += (dates.case_date - dates.invoice_date).days != case.case_offset
                kinds["received"] += (dates.received_date - dates.invoice_date).days != case.received_offset
                kinds[f"{built.task.class_id}:moved"] += dates != replace(
                    dates,
                    invoice_date=case.invoice_date,
                    received_date=case.invoice_date + timedelta(days=case.received_offset),
                    case_date=case.invoice_date + timedelta(days=case.case_offset),
                )
        # Premises: the doubles make moves of every parameter, in both classes.
        self.assertGreaterEqual(moved, 10, kinds)
        for kind in ("invoice", "case", "received", "C05:moved", "C12:moved"):
            self.assertGreater(kinds[kind], 0, (kind, kinds))


class DateRuleWiringTests(unittest.TestCase):
    """D51: each C05 and C12 task asks TaskContext.dates, the one D51 mover, for its dates with its whole rule.

    A spy wraps TaskContext.dates (the real one runs) and records the
    arguments of every call in a build of both classes. Each task calls it
    once, with the closed window; C05 with an accept that admits exactly the
    invoice dates SPEC 6.5 admits (admitted_by_spec, from the amendment
    dates the registry records) and, in C05-b on or before the case date,
    the later amendment's date as the earliest case date; C12-d with an
    accept of 0 to 3 or 4 to 180 days after its freight amendment, the other
    C12 variants with none. A move that drops a part of the rule would only
    show where a smaller move breaks that part, so the wiring is pinned here.
    """

    calls: ClassVar[dict[str, list[dict[str, Any]]]]
    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.calls = collections.defaultdict(list)
        original = TaskContext.dates

        def spy(ctx: TaskContext, **arguments: Any) -> Any:
            cls.calls[ctx.label].append(arguments)
            return original(ctx, **arguments)

        with mock.patch.object(TaskContext, "dates", spy):
            cls.generated = build_world("dev", SEED, classes=CLASSES_UNDER_TEST)

    def test_each_task_passes_its_whole_date_rule(self) -> None:
        world = World(self.generated)
        for built in self.generated.tasks:
            variant, task_id = built.task.variant, built.task.task_id
            calls = self.calls[built.case.label]
            with self.subTest(task=task_id, variant=variant):
                self.assertEqual(len(calls), 1, calls)
                [arguments] = calls
                self.assertEqual(arguments.get("discount_window", "closed"), "closed")
                accept = arguments.get("accept")
                planned = built.task.case.invoice_date
                days = [planned + timedelta(days=shift) for shift in range(-200, 200)]
                if built.task.class_id == "C05":
                    _, chain, _, _ = c05_family(world, built.task.vendor_code)
                    count = int(str(built.case.scenario.parameters["amendments_in_turn"]))
                    extra = chain[count + 1] if count + 1 < len(chain) else None
                    facet = built.task.facet or c05.DEFAULT_FACETS[variant]
                    relations = c05._Dates(
                        (chain[count].effective_from,), None if extra is None else extra.effective_from
                    )
                    near = built.task.near_effective_date
                    assert accept is not None
                    expected = [day for day in days if admitted_by_spec(variant, facet, near, relations, day)]
                    self.assertEqual([day for day in days if accept(day)], expected)
                    self.assertTrue(expected)
                    on_or_before = variant == "C05-b" and facet == c05.ON_OR_BEFORE_CASE_DATE
                    earliest = extra.effective_from if on_or_before and extra is not None else None
                    self.assertEqual(arguments.get("earliest_case_date"), earliest)
                elif variant == "C12-d":
                    gold = world.gold(built)
                    _, facts = derive_c12(world, built, gold)
                    effective_from = date.fromisoformat(
                        world.registry[facts["document"]["document_id"]]["effective_from"]
                    )
                    low, high = (0, 3) if built.task.near_effective_date else (4, 180)
                    assert accept is not None
                    expected = [day for day in days if low <= (day - effective_from).days <= high]
                    self.assertEqual([day for day in days if accept(day)], expected)
                    self.assertIsNone(arguments.get("earliest_case_date"))
                else:
                    self.assertIsNone(accept)
                    self.assertIsNone(arguments.get("earliest_case_date"))
        facets = [built.task.facet for built in self.generated.tasks if built.task.variant == "C05-b"]
        self.assertIn(c05.ON_OR_BEFORE_CASE_DATE, facets, "premise: a C05-b task on or before its case date")


class NeighbourTests(Checks):
    """C05 next to the classes that share its kind of vendor: near miss N7 and C04 (both claim a tier table)."""

    worlds: ClassVar[list[World]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds = [World(build_world("dev", seed, classes=("C01", "C04", "C05"))) for seed in NEIGHBOUR_SEEDS]

    def test_c05_builds_and_re_derives_next_to_n7_and_c04(self) -> None:
        for world in self.worlds:
            self.assertIn("N7", {built.task.near_miss for built in world.generated.tasks})
            counts = check_world_tasks(self, world)
            self.assertEqual({key: counts[key] for key in C05_SPLITS}, C05_SPLITS)

    def test_no_tier_table_prices_an_item_of_a_c05_vendor(self) -> None:
        """C05 claims the tier table: no C04, N7 or background tier table on its vendor (verify problem 2)."""
        for world in self.worlds:
            corpus = world.generated.corpus
            for built in world.tasks("C05"):
                plan = world.generated.world.plans[built.task.vendor_code]
                code = built.task.vendor_code
                tiered = [item for item in plan.items if corpus.statements(code, Term("tiers", item.item_number))]
                self.assertEqual(tiered, [], built.task.task_id)

    def test_the_planner_never_puts_a_tier_table_task_on_a_c05_vendor(self) -> None:
        for seed in PLAN_SEEDS:
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            hosts = collections.defaultdict(list)
            for task in plan.tasks:
                hosts[task.vendor_code].append(task)
            for tasks in hosts.values():
                if any(task.class_id == "C05" for task in tasks):
                    others = [task for task in tasks if task.class_id != "C05"]
                    self.assertFalse(
                        any(task.class_id in TIER_CLASSES or task.near_miss in TIER_NEAR_MISSES for task in others),
                        (seed, [(task.class_id, task.near_miss) for task in tasks]),
                    )


class SequenceNeighbourTests(Checks):
    """C12 next to the sequences, whose S-STALE kind also restates a freight-terms schedule (SPEC 7.1)."""

    worlds: ClassVar[list[World]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds = [
            World(build_world("dev", seed, classes=("C05", "C12", *SEQUENCE_KINDS))) for seed in SEQUENCE_SEEDS
        ]

    def test_c05_and_c12_build_and_re_derive_next_to_the_sequences(self) -> None:
        for world in self.worlds:
            self.assertEqual(world.generated.built_sequence_kinds, tuple(sorted(SEQUENCE_KINDS)))
            counts = check_world_tasks(self, world)
            self.assertEqual({key: counts[key] for key in C12_SHAPES}, C12_SHAPES)
            self.assertEqual({key: counts[key] for key in C05_SPLITS}, C05_SPLITS)

    def test_the_seeds_put_c05_and_c12_on_sequence_vendors(self) -> None:
        """The worlds exercise what the class says: C05 and C12 tasks share their vendors with sequences.

        No C05 vendor hosts an S-OTHER sequence: both claim the vendor's price
        document (coordinator decision D27).
        """
        for seed, world in zip(SEQUENCE_SEEDS, self.worlds, strict=True):
            kinds: collections.defaultdict[str, set[str]] = collections.defaultdict(set)
            for built in world.generated.sequences:
                for code in built.sequence.vendors:
                    kinds[code].add(built.sequence.kind)
            shared = {
                class_id: [kind for built in world.tasks(class_id) for kind in kinds[built.task.vendor_code]]
                for class_id in CLASSES_UNDER_TEST
            }
            with self.subTest(seed=seed):
                self.assertTrue(shared["C05"] and shared["C12"], shared)
                self.assertNotIn("S-OTHER", shared["C05"])


class CompleteWorldTests(Checks):
    """C05 and C12 in complete worlds: every class and every sequence kind built (no --classes)."""

    worlds: ClassVar[list[World]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds = [World(build_world("dev", seed)) for seed in COMPLETE_SEEDS]

    def test_every_c05_and_c12_task_re_derives_in_a_complete_world(self) -> None:
        """Also: exactly 4 near-duplicate drafts (P18) and both restatement forms under one heading (D24)."""
        for world in self.worlds:
            self.assertTrue(world.generated.complete)
            counts = check_world_tasks(self, world)
            self.assertEqual({key: counts[key] for key in C12_SHAPES}, C12_SHAPES)
            self.assertEqual({key: counts[key] for key in C05_SPLITS}, C05_SPLITS)
            self.assertGreater(counts["c05_restatement:in_full"], 0, counts)
            self.assertGreater(counts["c05_restatement:by_reference"], 0, counts)

    def test_no_c05_vendor_carries_a_spread_terms_schedule_in_a_complete_world(self) -> None:
        """Ruling D72 in complete worlds (check_no_spread_terms_on_c05), each with C05 vendors it exercises."""
        for world in self.worlds:
            self.assertTrue(spread_terms_restatements(world), world.generated.master_seed)
            self.assertTrue(check_no_spread_terms_on_c05(self, world), world.generated.master_seed)

    def test_c05_b_draws_one_or_two_governing_amendments_and_no_attempt_refuses_a_c05_task(self) -> None:
        """D65 in complete worlds: each C05-b task's registry shows 1 or 2 amendments that govern in turn.

        The amendments that govern in turn are the registered, countersigned
        restatements of the task's schedule that take effect on or before its
        invoice date, read from the registry here; the metadata records the
        same count. A third one would exceed SPEC 3.1's three registered
        amendments with the later amendment, and the build would refuse the
        attempt: no attempt of these worlds was refused for a C05 or C12 task.
        """
        counts: collections.Counter[int] = collections.Counter()
        for world in self.worlds:
            self.assertEqual(class_refusals(world.generated), [], world.generated.master_seed)
            for built in world.tasks("C05"):
                if built.task.variant != "C05-b":
                    continue
                day = built.case.facts.invoice_date
                _, chain, _, _ = c05_family(world, built.task.vendor_code)
                in_turn = [
                    document for document in chain[1:] if document.countersigned and document.effective_from <= day
                ]
                counts[len(in_turn)] += 1
                self.assertEqual(built.case.scenario.parameters["amendments_in_turn"], len(in_turn))
        self.assertEqual(sum(counts.values()), 2 * len(self.worlds))
        self.assertTrue(set(counts) <= {1, 2}, counts)

    def test_the_later_amendments_of_c05_b_are_the_only_registered_amendments_that_raise_a_price(self) -> None:
        """D37 (registered amendments) and SPEC 6.5 Fair: a price-raising amendment appears only in C05-b."""
        for world in self.worlds:
            corpus = world.generated.corpus
            later = {
                corpus.registry[built.case.evaluation.needs[0].section.document_id].superseded_by
                for built in world.tasks("C05")
                if built.task.variant == "C05-b"
            }
            self.assertEqual(len(later), 2)
            self.assertEqual(set(raising_amendments(world.generated)), later)


# Labelled test doubles and the world checks ---------------------------------------------------------------------


class BlockedSecondSchedule(c05.SupersedingAmendment):
    """A labelled test double of the C05 module: another owner already holds one item of the second schedule.

    Before the real contract phase runs, it reserves the first goods item of
    the vendor's second price schedule for a stand-in task, as a C09 task's
    anchor reservation can (verify problem 2), and records that schedule's
    prices.
    """

    def __init__(self) -> None:
        self.blocked: dict[str, tuple[str, str, dict[str, int]]] = {}

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        plan = draft.plan
        second = [schedule for schedule in plan.price_schedules if schedule.letter != plan.price_schedules[0].letter]
        rows = [row for row in second[0].rows if isinstance(row, PriceRow)]
        draft.reserve("stand-in-task", [rows[0].item])
        prices = {row.item.item_number: row.unit_price_cents for row in rows}
        self.blocked[task.task_id] = (second[0].letter, rows[0].item.item_number, prices)
        super().contract(task, draft)


class CarvedScheduleTests(Checks):
    def test_a_task_gives_its_vendor_a_schedule_when_another_task_holds_an_item_of_the_second_one(self) -> None:
        probe, original = BlockedSecondSchedule(), CLASSES["C05"]
        CLASSES["C05"] = probe
        try:
            generated = build_world("dev", SEED, classes=("C05",))
        finally:
            CLASSES["C05"] = original
        world = World(generated)
        counts = check_world_tasks(self, world)
        self.assertEqual({key: counts[key] for key in C05_SPLITS}, C05_SPLITS)
        for built in world.tasks("C05"):
            letter, blocked, prices = probe.blocked[built.task.task_id]
            plan = generated.world.plans[built.task.vendor_code]
            carved = plan.schedule(str(built.case.scenario.parameters["schedule"]))
            with self.subTest(task=built.task.task_id):
                self.assertNotEqual(carved.letter, letter)
                self.assertTrue(carved.line_referenced)
                self.assertEqual(carved.effective_from, plan.schedule(letter).effective_from)
                kept = [row.item.item_number for row in plan.schedule(letter).rows if isinstance(row, PriceRow)]
                self.assertEqual(kept, [blocked], "the held item stays where it was, named by its schedule")
                moved = {row.item.item_number: row.unit_price_cents for row in carved.rows if isinstance(row, PriceRow)}
                self.assertEqual(set(moved), set(prices) - {blocked})
                # Every price moves unchanged, the task's item's original price aside (the module may restate it).
                item = str(built.case.scenario.parameters["item_number"])
                unchanged = {number: price for number, price in prices.items() if number not in (blocked, item)}
                self.assertEqual({number: price for number, price in moved.items() if number != item}, unchanged)
                priced = [row.item for schedule in plan.schedules for row in schedule.rows if isinstance(row, PriceRow)]
                self.assertEqual(
                    sorted(each.item_number for each in priced), sorted(each.item_number for each in plan.items)
                )


class BlockedMainSchedule(c05.SupersedingAmendment):
    """A labelled test double of the C05 module: other owners hold all but two goods of the vendor's main schedule.

    Before the real contract phase runs, it reserves for a stand-in task every
    goods item of the first price schedule but two, so that a C05 invoice of 4
    to 6 planned lines can hold them only with other items of the schedule the
    task restates (verify problem 7, D16).
    """

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        main = draft.plan.price_schedules[0]
        goods = [row.item for row in main.rows if isinstance(row, PriceRow) and not row.item.is_service]
        draft.reserve("stand-in-task", goods[2:])
        super().contract(task, draft)


class LineCountTests(Checks):
    def test_the_restated_schedule_fills_the_planned_line_count_when_the_main_schedule_cannot(self) -> None:
        probe, original = BlockedMainSchedule(), CLASSES["C05"]
        CLASSES["C05"] = probe
        try:
            generated = build_world("dev", SEED, classes=("C05",))
        finally:
            CLASSES["C05"] = original
        world = World(generated)
        check_world_tasks(self, world)
        owned = [built.case.scenario.parameters["restated_schedule_lines"] for built in world.tasks("C05")]
        planned = [built.task.case.line_count for built in world.tasks("C05")]
        self.assertTrue(any(count >= 4 for count in planned), planned)
        self.assertGreaterEqual(max(int(str(count)) for count in owned), 2, (owned, planned))


class FakeContext:
    """A labelled test double of TaskContext: the queries that choose an invoice's goods, over a fixed pool."""

    vendor_code = "V001"

    def __init__(self, pool: list[CatalogItem], chosen: list[CatalogItem]) -> None:
        self.pool, self.chosen = pool, chosen

    def items(self) -> tuple[CatalogItem, ...]:
        return tuple(self.pool)

    def plain_items(self, day: date) -> tuple[CatalogItem, ...]:
        return tuple(self.pool)

    def flat_items(self, day: date) -> tuple[CatalogItem, ...]:
        return tuple(self.pool)

    def price_in_force(self, item: CatalogItem, day: date) -> int:
        return 1_000

    def choose_items(self, candidates: Any, count: int, prices: Any, **_: Any) -> list[CatalogItem]:
        return list(self.chosen)


class BucketRefusalTests(unittest.TestCase):
    """D16: a module bills the planned bucket of SPEC 5.1 or refuses the task; it never bills another count."""

    ITEMS: ClassVar[list[CatalogItem]] = [
        CatalogItem(f"31000{index:02d}", f"Hex bolt M{index} zinc plated", f"TST-310{index:02d}", "EA", "Fasteners")
        for index in range(1, 7)
    ]

    def task(self, planned: int) -> Any:
        return mock.Mock(case=mock.Mock(line_count=planned))

    def test_c05_refuses_a_count_outside_the_planned_bucket(self) -> None:
        schedule = SchedulePlan("C", date(2024, 1, 1), tuple(PriceRow(item, 1_000) for item in self.ITEMS[:2]))
        chain: Any = mock.Mock(schedule=schedule, item=self.ITEMS[0])
        short: Any = FakeContext(self.ITEMS, self.ITEMS[:3])
        with self.assertRaisesRegex(ScenarioError, "outside the planned bucket 4 to 6"):
            c05._invoice_items(short, self.task(5), chain, DAY, 1_200)
        held: Any = FakeContext(self.ITEMS, self.ITEMS[:4])
        chosen, prices, owned = c05._invoice_items(held, self.task(5), chain, DAY, 1_200)
        self.assertEqual(
            (chosen, prices[self.ITEMS[0].item_number], owned), (self.ITEMS[:4], 1_200, set(self.ITEMS[:2]))
        )

    def test_c12_refuses_a_count_outside_the_planned_bucket(self) -> None:
        short: Any = FakeContext(self.ITEMS, self.ITEMS[:1])
        with self.assertRaisesRegex(ScenarioError, "outside the planned bucket 2 to 3"):
            c12._goods(short, self.task(3), DAY)
        held: Any = FakeContext(self.ITEMS, self.ITEMS[:2])
        self.assertEqual(c12._goods(held, self.task(3), DAY)[0], self.ITEMS[:2])


class DateRuleTests(unittest.TestCase):
    """The invoice dates the C05 and C12 contract relations admit, and C05-d's decoy dates (SPEC 6.5, 6.12)."""

    def chain(self, decoy_from: date, countersigned: bool) -> Any:
        rows = (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 500))
        change = ScheduleReplacement("C", rows, True)
        amendments = (
            AmendmentPlan(1, date(2025, 10, 1), True, (change,)),
            AmendmentPlan(2, date(2026, 2, 1), True, (change,)),
            AmendmentPlan(3, decoy_from, countersigned, (change,)),
        )
        schedule = SchedulePlan("C", date(2024, 1, 1), rows, line_referenced=True)
        return c05._Chain(schedule, ITEM_A, amendments, (1_000, 950, 900, 850), 2)

    def test_c05_d_admits_an_unsigned_decoy_in_effect_and_a_signed_one_not_yet_effective(self) -> None:
        task: Any = mock.Mock(variant="C05-d", near_effective_date=False)
        decoy = date(2026, 2, 10)
        unsigned, _ = c05._date_rules(self.chain(decoy, False), task, c05.NOT_COUNTERSIGNED)
        signed, _ = c05._date_rules(self.chain(decoy, True), task, c05.NOT_YET_EFFECTIVE)
        for day, expected in (
            (date(2026, 2, 9), (False, True)),
            (decoy, (True, False)),
            (date(2026, 3, 1), (True, False)),
        ):
            with self.subTest(day=day):
                self.assertEqual((unsigned(day), signed(day)), expected)
        self.assertEqual((unsigned(date(2026, 2, 1)), signed(date(2026, 2, 1))), (False, False), "governing from Feb 1")

    def test_c05_d_dates_its_unsigned_decoy_after_the_second_amendment_and_by_the_invoice_date(self) -> None:
        plan = small_contract()
        for near in (False, True):
            for index in range(60):
                task: Any = mock.Mock(variant="C05-d", near_effective_date=near)
                task.case = mock.Mock(invoice_date=DAY, case_offset=10)
                stream = Stream(SEED, f"c05-c12/decoy-dates/{near}/{index}")
                for facet in (c05.NOT_COUNTERSIGNED, c05.NOT_YET_EFFECTIVE):
                    dates = c05._amendment_dates(stream, task, plan, plan.schedules[0], 2, facet, CALENDAR)
                    assert dates.later is not None
                    with self.subTest(near=near, index=index, facet=facet):
                        if facet == c05.NOT_COUNTERSIGNED:
                            self.assertTrue(dates.governing[-1] < dates.later <= DAY, dates)
                        else:
                            self.assertTrue(1 <= (dates.later - DAY).days <= 60, dates)
                        self.assertTrue(1 <= (DAY - dates.governing[-1]).days <= (3 if near else 180))

    def test_c12_d_admits_the_dates_on_which_its_amendment_governs(self) -> None:
        amendment = AmendmentPlan(1, DAY, True, (ScheduleReplacement("F", (), False),))
        for near, admitted in ((True, (0, 3)), (False, (4, 180))):
            rule = c12._date_rule(amendment, mock.Mock(near_effective_date=near))
            assert rule is not None
            found = [days for days in range(-5, 200) if rule(DAY + timedelta(days=days))]
            self.assertEqual((found[0], found[-1], len(found)), (*admitted, admitted[1] - admitted[0] + 1))
        self.assertIsNone(c12._date_rule(None, mock.Mock()))


class StandInContext:
    """A labelled test double of TaskContext for c12._charged_quantities and the shared quantity draw.

    It holds only what they read: the task's total band (case.total_range)
    and its named streams; quantities is the real TaskContext.quantities over
    them.
    """

    def __init__(self, band: tuple[int, int], label: str) -> None:
        self.case = mock.Mock(total_range=band)
        self.label = label

    def stream(self, name: str) -> Stream:
        return Stream(SEED, f"task/{self.label}/{name}")

    def quantities(self, prices: list[int], **options: Any) -> list[int]:
        context: Any = self
        return TaskContext.quantities(context, prices, **options)


class RangeEndStream(Stream):
    """A labelled test double of a C12 charge's stream: every rate it draws is an end of the range, in turn."""

    def __init__(self, master_seed: int, path: str) -> None:
        super().__init__(master_seed, path)
        self.drawn = 0

    def randint(self, low: int, high: int) -> int:
        self.drawn += 1
        return low if self.drawn % 2 else high


def lands(band: tuple[int, int], goods: int, rate: int) -> bool:
    """True when goods plus their charge at rate basis points, rounded half up, lie in the band (SPEC 5.1, 6.12)."""
    return band[0] <= goods + (goods * rate + 5_000) // 10_000 <= band[1]


def in_rate_range(kind: str, goods: int, charge: int) -> bool:
    """SPEC 6.12: tax of 2 to 10 percent of the goods amount, freight of 1 to 8 percent (a charge at a rate)."""
    low, high = (200, 1_000) if kind == "tax" else (100, 800)
    return low * goods <= 10_000 * charge <= high * goods


def chi_square(observed: Mapping[int, int], expected: Mapping[int, float], bins: int) -> tuple[float, float]:
    """The chi-square statistic of observed counts against expected counts, and its upper 0.1 percent point.

    Consecutive values are grouped into about equal expected counts; the
    point is the Wilson-Hilferty approximation for the groups' degrees of
    freedom. An observed value outside the expected distribution fails.
    """
    outside = sorted(set(observed) - set(expected))
    if outside:
        raise AssertionError(f"values outside the distribution: {outside[:10]}")
    total = sum(expected.values())
    groups: list[list[int]] = [[]]
    mass = 0.0
    for value in sorted(expected):
        if mass >= len(groups) * total / bins and groups[-1]:
            groups.append([])
        groups[-1].append(value)
        mass += expected[value]
    statistic = 0.0
    for group in groups:
        wanted = sum(expected[value] for value in group)
        statistic += (sum(observed.get(value, 0) for value in group) - wanted) ** 2 / wanted
    degrees = len(groups) - 1
    point = degrees * (1 - 2 / (9 * degrees) + 3.090232 * (2 / (9 * degrees)) ** 0.5) ** 3
    return statistic, point


class RatedChargeTests(unittest.TestCase):
    """C12's charge at a rate (SPEC 5.1, 6.12; coordinator decision D22), through labelled test doubles.

    The rate is drawn first; the goods amounts that land with the charge at
    that rate form one interval (c12.goods_band), read here by enumeration;
    the quantities follow the shared draw conditioned on the band at the
    drawn rate, so that an item set that barely reaches the band takes a
    rated charge as readily as any other (the wave-B draw reserved the charge
    at the band's top and refused such sets, wave-C finding of c1-quantities).
    """

    def test_the_goods_band_holds_exactly_the_goods_amounts_that_land(self) -> None:
        for band in (LOWER_BAND, UPPER_BAND):
            for rate in (*range(100, 1_001, 37), 101, 199, 200, 799, 800, 999, 1_000):
                least, greatest = c12.goods_band(band, rate)
                with self.subTest(band=band, rate=rate):
                    self.assertTrue(lands(band, least, rate) and not lands(band, least - 1, rate))
                    self.assertTrue(lands(band, greatest, rate) and not lands(band, greatest + 1, rate))
        # A band of three dollars, enumerated: the interval holds every goods amount that lands, and no other.
        for rate in range(100, 1_001):
            least, greatest = c12.goods_band((1_000, 1_300), rate)
            found = [goods for goods in range(1_400) if lands((1_000, 1_300), goods, rate)]
            self.assertEqual(found, list(range(least, greatest + 1)), rate)

    def charged(
        self, band: tuple[int, int], label: str, stream: Stream, kind: str, prices: list[int]
    ) -> tuple[list[int], int, int]:
        """C12's rated charge drawn for prices through the labelled stand-in context, its facts checked.

        The facts: every quantity from 1 to 2,000 (SPEC 5.1), the charge the
        drawn rate of the goods amount rounded half up and within the rate's
        range (SPEC 6.12), and the goods plus the charge in the band.
        """
        context: Any = StandInContext(band, label)
        quantities, charge, rate = c12._charged_quantities(context, stream, kind, c12.PERCENT, prices)
        goods = sum(quantity * price for quantity, price in zip(quantities, prices, strict=True))
        with self.subTest(band=band, label=label, prices=prices):
            assert rate is not None
            self.assertTrue(all(1 <= quantity <= 2_000 for quantity in quantities), quantities)
            self.assertEqual(charge, (goods * rate + 5_000) // 10_000, "the rate of the goods, rounded half up")
            self.assertTrue(in_rate_range(kind, goods, charge), (rate, goods, charge))
            self.assertTrue(band[0] <= goods + charge <= band[1], (goods, charge, band))
        assert rate is not None
        return quantities, charge, rate

    def test_goods_that_barely_reach_the_band_take_a_rated_charge(self) -> None:
        """Items whose 2,000 units barely reach the band's bottom are billed, never refused (D22, D14)."""
        cases = (
            # 2,000 units of each total 10,040.00 USD, 0.4 percent above the upper band's bottom.
            (UPPER_BAND, [131, 182, 189], "freight"),
            (UPPER_BAND, [503], "freight"),
            (LOWER_BAND, [101], "tax"),
            # 2,000 units reach 9,800.00 USD: the goods carry a freight rate of 2.05 percent or more only.
            (UPPER_BAND, [490], "freight"),
        )
        for band, prices, kind in cases:
            for index in range(10):
                label = f"barely/{kind}/{len(prices)}/{prices[0]}/{index}"
                self.charged(band, label, Stream(SEED, f"c05-c12/{label}"), kind, prices)

    def test_one_line_follows_the_shared_draw_conditioned_on_the_band_at_the_drawn_rate(self) -> None:
        """Given its rate, a line's quantity is log-uniform (weight 1 / q) over exactly the quantities that land."""
        band, price, draws = UPPER_BAND, 1_999, 3_000
        observed: collections.Counter[int] = collections.Counter()
        expected: collections.defaultdict[int, float] = collections.defaultdict(float)
        feasible: dict[int, dict[int, float]] = {}
        for index in range(draws):
            label = f"one-line/{index}"
            [quantity], _, rate = self.charged(band, label, Stream(SEED, f"c05-c12/{label}"), "freight", [price])
            observed[quantity] += 1
            if rate not in feasible:
                weights = {
                    q: 1 / q
                    for q in range(1, 2_001)
                    if lands(band, q * price, rate)
                    and in_rate_range("freight", q * price, (q * price * rate + 5_000) // 10_000)
                }
                total = sum(weights.values())
                feasible[rate] = {q: weight / total for q, weight in weights.items()}
            for q, probability in feasible[rate].items():
                expected[q] += probability
        statistic, point = chi_square(observed, expected, 20)
        self.assertLess(statistic, point, (statistic, point))
        # Both ends of the feasible quantities are reached (464 to 496 at the bottom, 1,852 to 1,981 at the top, by
        # rate): a draw from the band's bottom itself starts at 501, and the wave-B draw stopped at 1,852 (the band's
        # top less the charge at 8 percent, divided by the price).
        self.assertLess(min(observed), 480)
        self.assertGreater(max(observed), 1_900)

    def test_a_rate_at_an_end_of_its_range_keeps_the_rounded_charge_in_the_range(self) -> None:
        """Rounding half up can move a charge at an end rate out of the range; such a draw is drawn again."""
        prices = [1_999, 37_517]
        for kind, ends in (("freight", (100, 800)), ("tax", (200, 1_000))):
            taken: collections.Counter[int] = collections.Counter()
            for index in range(40):
                label = f"ends/{kind}/{index}"
                stream = RangeEndStream(SEED, f"c05-c12/{label}")
                taken[self.charged(UPPER_BAND, label, stream, kind, prices)[2]] += 1
            self.assertEqual(set(taken), set(ends), taken)


class ClassCheckTests(unittest.TestCase):
    """The checks C05 and C12 add to invariants.CLASS_CHECKS refuse a world that breaks them."""

    def test_both_checks_are_registered(self) -> None:
        self.assertIs(invariants.CLASS_CHECKS["C05"], c05.check_c05_tasks)
        self.assertIs(invariants.CLASS_CHECKS["C12"], c12.check_c12_tasks)

    def test_a_world_without_the_four_near_duplicate_amendments_is_refused(self) -> None:
        with (
            mock.patch.object(c05, "_add_near_duplicate"),
            self.assertRaisesRegex(
                GenerationError, "0 of the 10 C05 tasks carry an unregistered near-duplicate amendment"
            ),
        ):
            build_world("dev", SEED, classes=("C05",))

    def test_a_decoy_that_is_not_countersigned_and_not_yet_effective_is_refused(self) -> None:
        dates, rules = c05._amendment_dates, c05._date_rules

        def late_decoy(*args: Any) -> Any:
            found = dates(*args)
            task, facet = args[1], args[5]
            if task.variant == "C05-d" and facet == c05.NOT_COUNTERSIGNED:
                return replace(found, later=task.case.invoice_date + timedelta(days=5))
            return found

        def any_date(chain: Any, task: Any, facet: str) -> Any:
            _, earliest = rules(chain, task, facet)
            return (lambda day: True), earliest

        with (
            mock.patch.object(c05, "_amendment_dates", late_decoy),
            mock.patch.object(c05, "_date_rules", any_date),
            self.assertRaisesRegex(GenerationError, "not countersigned is not yet effective on the invoice date"),
        ):
            build_world("dev", SEED, classes=("C05",))

    def test_a_restated_schedule_that_names_its_items_is_refused(self) -> None:
        restated = c05._restated_schedule

        def named(*args: Any) -> SchedulePlan:
            schedule = replace(restated(*args), line_referenced=False)
            draft = args[0]
            others = tuple(schedule if each.letter == schedule.letter else each for each in draft.plan.schedules)
            draft.update(replace(draft.plan, schedules=others))
            return schedule

        with (
            mock.patch.object(c05, "_restated_schedule", named),
            self.assertRaisesRegex(GenerationError, "names its items"),
        ):
            build_world("dev", SEED, classes=("C05",))

    def test_a_freight_charge_outside_the_ranges_is_refused(self) -> None:
        charged = c12._charged_quantities

        def one_cent(ctx: TaskContext, stream: Stream, kind: str, form: str, prices: list[int]) -> Any:
            if kind != "freight":
                return charged(ctx, stream, kind, form, prices)
            return ctx.quantities(prices, extra_cents=1, name="probe/quantities"), 1, None

        with (
            mock.patch.object(c12, "_charged_quantities", one_cent),
            self.assertRaisesRegex(GenerationError, "freight of 1 cents is neither"),
        ):
            build_world("dev", SEED, classes=("C12",))

    def test_an_invoice_with_a_second_charge_is_refused(self) -> None:
        build = c12.FreightOrTaxNotBillable.build

        def two_charges(module: c12.FreightOrTaxNotBillable, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
            scenario = build(module, task, ctx)
            extra = ctx.charge_line("freight" if task.variant == "C12-c" else "tax", "Handling", 1)
            return replace(scenario, invoice=replace(scenario.invoice, lines=(*scenario.invoice.lines, extra)))

        with (
            mock.patch.object(c12.FreightOrTaxNotBillable, "build", two_charges),
            self.assertRaisesRegex(GenerationError, "does not bill exactly one charge as its last line"),
        ):
            build_world("dev", SEED, classes=("C12",))

    def test_included_freight_that_does_not_rest_on_section_5_1_is_refused(self) -> None:
        sentence = wording.freight_sentence

        def standalone(terms: FreightTerms, stream: Stream, *, standalone: bool = False) -> str:
            return sentence(terms, stream, standalone=True)

        with (
            mock.patch.object(wording, "freight_sentence", standalone),
            self.assertRaisesRegex(GenerationError, "does not rest on the delivery term that Section 5.1 defines"),
        ):
            build_world("dev", SEED, classes=("C12",))


class LaterAmendmentCheckTests(unittest.TestCase):
    """CLASS_CHECKS["C05"] refuses a case billing an item that C05-b's later amendment prices, and a raised line.

    The world is a real C05 world; a labelled test double of one of its cases
    (a C05-a task's case moved to the C05-b vendor, billing that task's item)
    breaks the rule, and the world check is called on the world with that
    case.
    """

    generated: ClassVar[GeneratedWorld]
    view: ClassVar[WorldView]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=("C05",))
        cls.view = WorldView(cls.generated.rows, cls.generated.corpus, CONSTANTS)

    def later(self) -> tuple[BuiltTask, str, date]:
        """The first C05-b task, its later amendment's document id and effective date."""
        built = next(each for each in self.generated.tasks if each.task.variant == "C05-b")
        corpus = self.generated.corpus
        later = corpus.registry[built.case.evaluation.needs[0].section.document_id].superseded_by
        assert later is not None
        return built, later, corpus.registry[later].effective_from

    def moved_case(self, day: date) -> GeneratedWorld:
        """The world with a C05-a task's case moved to the C05-b vendor, billing the C05-b item on day."""
        built, _, _ = self.later()
        other = next(each for each in self.generated.tasks if each.task.variant == "C05-a")
        facts = other.case.facts
        line = replace(facts.goods[0], item_number=str(built.case.scenario.parameters["item_number"]))
        moved = replace(
            facts,
            vendor_code=built.task.vendor_code,
            invoice_date=day,
            goods=(line,),
            subtotal_cents=line.amount_cents,
            total_cents=line.amount_cents - facts.discount_cents,
        )
        double = replace(other, case=replace(other.case, facts=moved))
        tasks = tuple(double if each is other else each for each in self.generated.tasks)
        return replace(self.generated, tasks=tasks)

    def test_the_built_world_passes(self) -> None:
        c05.check_c05_tasks(self.generated, self.view)
        self.assertIsNone(c05.later_amendment_problem(self.generated))
        self.assertIsNone(c05.raising_amendment_problem(self.generated))

    def test_a_case_billing_an_item_the_later_amendment_prices_from_its_date_is_refused(self) -> None:
        built, _, effective_from = self.later()
        c05.check_c05_tasks(self.moved_case(effective_from - timedelta(days=1)), self.view)
        with self.assertRaisesRegex(
            GenerationError,
            rf"which the later amendment of {built.task.task_id} \(C05-b\) prices from {effective_from}",
        ):
            c05.check_c05_tasks(self.moved_case(effective_from), self.view)

    def test_a_line_whose_price_a_raising_amendment_governs_is_refused(self) -> None:
        built, later, effective_from = self.later()
        item = built.case.scenario.parameters["item_number"]
        label = self.generated.corpus.document(later).label
        with (
            mock.patch.object(c05, "later_amendment_problem", return_value=None),
            self.assertRaisesRegex(GenerationError, rf"{label} governs the price of item {item} on {effective_from}"),
        ):
            c05.check_c05_tasks(self.moved_case(effective_from), self.view)

    def test_a_draft_not_below_the_price_in_force_or_raising_another_line_is_refused(self) -> None:
        """D37 (c05._draft_problem): a labelled test double of one task's near-duplicate draft, priced again."""
        built = next(
            each
            for each in self.generated.tasks
            if each.task.class_id == "C05" and each.case.scenario.parameters["near_duplicate_amendment"]
        )
        code, parameters = built.task.vendor_code, built.case.scenario.parameters
        plan, item = self.generated.world.plans[code], str(parameters["item_number"])
        [decoy] = [
            each
            for each in plan.decoys
            if isinstance(each, DraftAmendmentDecoy)
            and each.replacement is not None
            and each.replacement.schedule_letter == parameters["schedule"]
        ]
        assert decoy.replacement is not None
        replacement = decoy.replacement
        statement = self.generated.corpus.term_in_force(code, Term("price", item), decoy.stated_effective_from)
        assert statement is not None and isinstance(statement.value, Price)
        in_force = statement.value.unit_price_cents

        def plans_with(number: str, price: int) -> dict[str, Any]:
            def row(each: Any) -> Any:
                found = isinstance(each, PriceRow) and each.item.item_number == number
                return replace(each, unit_price_cents=price) if found else each

            redrafted = replace(
                decoy,
                rows=tuple(row(each) for each in decoy.rows),
                replacement=replace(replacement, rows=tuple(row(each) for each in replacement.rows)),
            )
            decoys = tuple(redrafted if each is decoy else each for each in plan.decoys)
            return {**self.generated.world.plans, code: replace(plan, decoys=decoys)}

        def priced(number: str, price: int) -> Any:
            return mock.Mock(corpus=self.generated.corpus, world=mock.Mock(plans=plans_with(number, price)))

        self.assertIsNone(c05._draft_problem(priced(item, in_force * 90 // 100), built))
        for price in (in_force + in_force // 20, in_force, in_force * 60 // 100):
            with self.subTest(price=price, in_force=in_force):
                self.assertIn("not 3 to 30 percent below", c05._draft_problem(priced(item, price), built) or "")
        other = next(each for each in decoy.rows if each.item.item_number != item)
        raised = priced(other.item.item_number, other.unit_price_cents + 1)
        self.assertIn(f"raises the price of item {other.item.item_number}", c05._draft_problem(raised, built) or "")
        # The world check runs it for every C05 task (CLASS_CHECKS["C05"]).
        world = replace(self.generated, world=replace(self.generated.world, plans=plans_with(item, in_force)))
        task = rf"{built.task.task_id} \({built.task.variant}\)"
        with self.assertRaisesRegex(GenerationError, rf"{task}: a near-duplicate draft prices item {item}"):
            c05.check_c05_tasks(world, self.view)


class RaisingAmendmentTests(unittest.TestCase):
    """c05.raised_price and raising_amendment_problem on a small contract (SPEC 12.3 C-08, F8, 6.5)."""

    def corpus(self, price_a: int) -> tuple[Any, str]:
        rows = (PriceRow(ITEM_A, price_a), PriceRow(ITEM_B, 500))
        amendment = AmendmentPlan(1, date(2026, 1, 1), True, (ScheduleReplacement("C", rows, False),))
        corpus = corpus_of(small_contract(amendments=(amendment,)))
        return corpus, corpus.document_by_label("V001", "Amendment 1").document_id

    def world(self, corpus: Any, day: date, item: CatalogItem) -> Any:
        line = GoodsFact(1, item.item_number, 10, "EA", 500, 5_000, ())
        case = mock.Mock(label="probe-1", facts=mock.Mock(vendor_code="V001", invoice_date=day, goods=(line,)))
        return mock.Mock(corpus=corpus, tasks=(mock.Mock(case=case),), sequences=())

    def test_an_amendment_that_raises_one_item_raises_a_price(self) -> None:
        raised, document_id = self.corpus(1_100)
        self.assertIn(f"item {ITEM_A.item_number}", c05.raised_price(raised, "V001", document_id) or "")
        lowered, document_id = self.corpus(900)
        self.assertIsNone(c05.raised_price(lowered, "V001", document_id))

    def test_every_line_the_raising_amendment_governs_is_refused_its_unchanged_items_included(self) -> None:
        raised, _ = self.corpus(1_100)
        problem = c05.raising_amendment_problem(self.world(raised, date(2026, 2, 1), ITEM_B))
        self.assertIn(f"Amendment 1 governs the price of item {ITEM_B.item_number}", problem or "")
        self.assertIsNone(c05.raising_amendment_problem(self.world(raised, date(2025, 12, 31), ITEM_B)))
        lowered, _ = self.corpus(900)
        self.assertIsNone(c05.raising_amendment_problem(self.world(lowered, date(2026, 2, 1), ITEM_A)))

    def test_a_price_is_above_another_at_some_counted_quantity_in_the_same_unit(self) -> None:
        table = TierTable(
            "item", ITEM_A.item_number, "EA", (Tier(1, 1_000), Tier(100, 900)), "calendar_year", "all_units", "received"
        )
        self.assertTrue(c05._above(Price(950, "EA"), table), "above the second tier")
        self.assertFalse(c05._above(Price(900, "EA"), table))
        self.assertTrue(c05._above(table, Price(950, "EA")), "the first tier is above")
        self.assertFalse(c05._above(Price(950, "CS"), table), "another unit is not compared")


class NearDuplicatePriceTests(unittest.TestCase):
    """D37: a near-duplicate draft prices the item 3 to 30 percent below its price in force on its stated date."""

    def prices(self, extra: int | None = None, countersigned: bool = True) -> Any:
        dates = c05._Dates((date(2024, 1, 31), date(2024, 4, 1)), None if extra is None else date(2024, 6, 1))
        return c05._Prices(date(2024, 1, 1), (1_000, 900, 800), dates, extra, countersigned)

    def test_the_price_in_force_follows_the_registered_chain(self) -> None:
        prices = self.prices()
        for day, expected in (
            (date(2023, 12, 31), None),
            (date(2024, 1, 1), 1_000),
            (date(2024, 1, 31), 900),
            (date(2024, 4, 1), 800),
            (date(2024, 7, 1), 800),
        ):
            with self.subTest(day=day):
                self.assertEqual(prices.on(day), expected)
        self.assertEqual(self.prices(880).on(date(2024, 6, 1)), 880, "C05-b's later price governs from its date")
        self.assertEqual(self.prices(760, countersigned=False).on(date(2024, 6, 1)), 800, "an unsigned decoy never")
        self.assertEqual(self.prices(760).registered, (1_000, 900, 800, 760))

    def test_a_draft_states_a_date_with_a_price_in_force_and_prices_the_item_below_it(self) -> None:
        plan = small_contract(line_referenced=True)
        schedule = plan.schedules[0]
        found: list[DraftAmendmentDecoy] = []
        held = {ITEM_A.item_number: "dev-900", ITEM_B.item_number: "dev-900"}
        world = mock.Mock(reservations={"V001": held})
        draft: Any = mock.Mock(plan=plan, add_decoy=found.append, world=world, vendor_code="V001")
        # The governing amendment 30 days after the schedule: a stated date 45 days earlier would precede it.
        dates = c05._Dates((date(2024, 1, 31),), None)
        prices = c05._Prices(schedule.effective_from, (1_000, 900), dates, None, True)
        for index in range(200):
            stream = Stream(SEED, f"c05-c12/draft/{index}")
            c05._add_near_duplicate(stream, draft, schedule, ITEM_A, prices, 0, owner="dev-900")
        stated = collections.Counter(decoy.stated_effective_from < dates.governing[0] for decoy in found)
        self.assertEqual(set(stated), {True, False}, "drafts state dates on both sides of the governing amendment")
        for decoy in found:
            [row] = [row for row in decoy.rows if row.item == ITEM_A]
            in_force = 1_000 if decoy.stated_effective_from < dates.governing[0] else 900
            with self.subTest(stated=decoy.stated_effective_from, price=row.unit_price_cents):
                self.assertGreaterEqual(decoy.stated_effective_from, schedule.effective_from)
                self.assertLessEqual((decoy.stated_effective_from - dates.governing[0]).days, 45)
                self.assertTrue(row.unit_price_cents < in_force and changed_by(in_force, row.unit_price_cents))
                self.assertNotIn(row.unit_price_cents, prices.registered)
                self.assertIn(PriceRow(ITEM_B, 500), decoy.rows)

    def test_a_draft_that_would_price_an_item_not_reserved_for_the_task_is_refused(self) -> None:
        """D56: every item a near-duplicate draft prices is the task's, or the draft is not added."""
        plan = small_contract(line_referenced=True)
        schedule = plan.schedules[0]
        dates = c05._Dates((date(2024, 1, 31),), None)
        prices = c05._Prices(schedule.effective_from, (1_000, 900), dates, None, True)
        for held in ({ITEM_A.item_number: "dev-900"}, {ITEM_A.item_number: "dev-900", ITEM_B.item_number: "dev-001"}):
            found: list[DraftAmendmentDecoy] = []
            world = mock.Mock(reservations={"V001": held})
            draft: Any = mock.Mock(plan=plan, add_decoy=found.append, world=world, vendor_code="V001")
            with (
                self.subTest(held=held),
                self.assertRaisesRegex(ScenarioError, rf"item {ITEM_B.item_number}, which is not reserved.*D56"),
            ):
                c05._add_near_duplicate(
                    Stream(SEED, "c05-c12/loose"), draft, schedule, ITEM_A, prices, 0, owner="dev-900"
                )
            self.assertEqual(found, [])

    def test_a_task_that_carries_a_draft_keeps_every_price_a_draft_may_cut_in_the_unit_price_range(self) -> None:
        """The lowest price in force a draft may cut, the chain's last or C05-d's decoy, is 1.43 USD or more."""
        cheap = SchedulePlan(
            "C", date(2024, 1, 1), (PriceRow(ITEM_A, 150), PriceRow(ITEM_B, 160)), line_referenced=True
        )
        self.assertEqual(c05.DRAFT_FLOOR_CENTS, 143)
        for variant, count in (("C05-a", 3), ("C05-b", 2), ("C05-d", 2)):
            for carries in (True, False):
                lowest = []
                for index in range(40):
                    task: Any = mock.Mock(variant=variant, task_id="dev-900", case=mock.Mock(total_range=LOWER_BAND))
                    stream = Stream(SEED, f"c05-c12/floor/{variant}/{carries}/{index}")
                    found = c05._price_chain(stream, task, cheap, {}, count, carries)
                    assert found is not None
                    _, chain, extra = found
                    lowest.append(min(chain[-1], chain[-1] if extra is None else extra))
                with self.subTest(variant=variant, carries=carries):
                    if carries:
                        self.assertGreaterEqual(min(lowest), c05.DRAFT_FLOOR_CENTS)
                    else:
                        self.assertLess(min(lowest), c05.DRAFT_FLOOR_CENTS, "without a draft the floor does not apply")

    def test_a_world_whose_draft_is_not_below_the_price_in_force_is_refused(self) -> None:
        """Drafts priced against twice the price in force: the world refuses them (ruling D37).

        Either check may refuse first: the C05 world check (_draft_problem) or
        a world invariant that judges every draft amendment's prices.
        """
        on = c05._Prices.on

        def doubled(prices: Any, day: date) -> int | None:
            found = on(prices, day)
            return None if found is None else 2 * found

        with (
            mock.patch.object(c05._Prices, "on", doubled),
            self.assertRaisesRegex(GenerationError, r"price in force on [0-9]{4}-[0-9]{2}-[0-9]{2}\b.*D37\)"),
        ):
            build_world("dev", SEED, classes=("C05",))


class GoverningCountTests(unittest.TestCase):
    """D65 (wave-D verifier minor): the count of amendments that govern in turn, as SPEC 6.5 Parameters sets it."""

    def test_each_variant_draws_its_count_uniformly_and_c05_b_never_three(self) -> None:
        """1 to 3 in C05-a and C05-c, 1 to 2 in C05-b, exactly 2 in C05-d, uniform over 300 draws each."""
        expected = {"C05-a": (1, 2, 3), "C05-b": (1, 2), "C05-c": (1, 2, 3), "C05-d": (2,)}
        for variant, counts in expected.items():
            drawn = collections.Counter(
                c05._governing_count(variant, Stream(SEED, f"c05-c12/governing/{variant}/{index}"))
                for index in range(300)
            )
            with self.subTest(variant=variant, drawn=drawn):
                self.assertEqual(tuple(sorted(drawn)), counts)
                # Each count about 300 / len(counts) times; the bound is over 4.5 standard deviations away.
                self.assertGreaterEqual(min(drawn.values()), {1: 300, 2: 100, 3: 60}[len(counts)])


class RangeContext:
    """A labelled test double of TaskContext: a fixed pool with a price per item, choosing the first candidates."""

    vendor_code = "V001"

    def __init__(self, pool: list[CatalogItem], prices: Mapping[str, int]) -> None:
        self.pool, self.prices = pool, prices

    def items(self) -> tuple[CatalogItem, ...]:
        return tuple(self.pool)

    def plain_items(self, day: date) -> tuple[CatalogItem, ...]:
        return tuple(self.pool)

    def flat_items(self, day: date) -> tuple[CatalogItem, ...]:
        return tuple(self.pool)

    def price_in_force(self, item: CatalogItem, day: date) -> int:
        return self.prices.get(item.item_number, 1_000)

    def choose_items(self, candidates: Any, count: int, prices: Any, **_: Any) -> list[CatalogItem]:
        return list(candidates)[:count]


class StandInDraft:
    """A labelled test double of ContractDraft: a plan that update replaces."""

    def __init__(self, plan: ContractPlan) -> None:
        self.plan = plan

    def update(self, plan: ContractPlan) -> None:
        self.plan = plan


class PriceRangeGuardTests(unittest.TestCase):
    """D55 by construction: C05 and C12 state and bill only unit prices of 1.00 to 2,000.00 USD (SPEC 5.1).

    Every amendment and draft of a C05 task restates every row of its
    schedule, so the task restates only a schedule whose rows all lie in the
    range and carves only such rows; the other lines of either class bill
    only items whose price in force lies in it.
    """

    ITEMS: ClassVar[list[CatalogItem]] = BucketRefusalTests.ITEMS

    def test_c05_restates_only_a_schedule_whose_rows_lie_in_the_range(self) -> None:
        task: Any = mock.Mock(task_id="dev-900")
        plan = small_contract()
        self.assertTrue(c05._restatable(plan, plan.schedules[0], task, {}))
        for price_a, price_b in ((99, 500), (1_000, 200_001)):
            rows = (PriceRow(ITEM_A, price_a), PriceRow(ITEM_B, price_b))
            schedule = replace(plan.schedules[0], rows=rows)
            with self.subTest(prices=(price_a, price_b)):
                self.assertFalse(c05._restatable(replace(plan, schedules=(schedule,)), schedule, task, {}))

    def test_c05_carves_only_rows_that_lie_in_the_range(self) -> None:
        plan = small_contract()
        source = replace(plan.schedules[0], rows=(PriceRow(ITEM_A, 99), PriceRow(ITEM_B, 500)))
        draft = StandInDraft(replace(plan, schedules=(source,)))
        task: Any = mock.Mock(task_id="dev-900")
        carved = c05._carved_schedule(cast(Any, draft), task, {}, Stream(SEED, "c05-c12/carve"))
        self.assertEqual(carved.rows, (PriceRow(ITEM_B, 500),))
        self.assertEqual(draft.plan.schedule("C").rows, (PriceRow(ITEM_A, 99),), "the row outside stays")

    def test_c05_bills_and_orders_no_other_item_priced_outside_the_range(self) -> None:
        items = self.ITEMS
        schedule = SchedulePlan("C", date(2024, 1, 1), tuple(PriceRow(item, 1_000) for item in items[:2]))
        chain: Any = mock.Mock(schedule=schedule, item=items[0])
        ctx: Any = RangeContext(items, {items[2].item_number: 99, items[3].item_number: 200_001})
        task: Any = mock.Mock(case=mock.Mock(line_count=4))
        chosen, prices, _ = c05._invoice_items(ctx, task, chain, DAY, 1_200)
        self.assertEqual(chosen, [items[0], items[4], items[5], items[1]])
        self.assertTrue(all(100 <= prices[item.item_number] <= 200_000 for item in chosen))

    def test_c12_bills_no_item_priced_outside_the_range(self) -> None:
        items = self.ITEMS
        ctx: Any = RangeContext(items, {items[0].item_number: 99, items[2].item_number: 200_001})
        chosen, prices = c12._goods(ctx, mock.Mock(case=mock.Mock(line_count=2)), DAY)
        self.assertEqual(chosen, [items[1], items[3]])
        self.assertTrue(all(100 <= prices[item.item_number] <= 200_000 for item in chosen))

    def test_c12_refuses_an_anchor_priced_outside_the_range(self) -> None:
        items = self.ITEMS
        ctx: Any = RangeContext(items, {items[0].item_number: 200_001})
        task: Any = mock.Mock(task_id="dev-900", case=mock.Mock(line_count=1, total_range=UPPER_BAND))
        self.assertTrue(c12.reaches_alone(200_001, UPPER_BAND), "premise: only the range refuses it")
        with self.assertRaisesRegex(ScenarioError, "cannot total inside"):
            c12._goods(ctx, task, DAY, items[0])


def with_goods(facts: Any, goods: tuple[GoodsFact, ...], day: date | None = None, **changes: Any) -> Any:
    """Case facts with other goods lines (totals kept consistent), other fields, and, given day, dates moved to it."""
    charges = changes.get("charges", facts.charges)
    subtotal = sum(line.amount_cents for line in goods) + sum(line.amount_cents for line in charges)
    if day is not None:
        changes |= {
            "invoice_date": day,
            "received_date": day,
            "case_date": day + timedelta(days=1),
            "payment_run_date": CONSTANTS.next_payment_run(day + timedelta(days=1)),
        }
    return replace(facts, goods=goods, subtotal_cents=subtotal, total_cents=subtotal - facts.discount_cents, **changes)


def stand_in_view(price: int) -> Any:
    """A labelled test double of WorldView: one compared order with one line priced at price."""
    order = mock.Mock(po_id="po-1", po_number="PO-TEST-1")
    line = mock.Mock(line_no=1, unit_price_cents=price)
    return mock.Mock(orders_by_number=lambda number: (order,), order_lines=lambda po_id: (line,))


class PriceRangeCheckTests(unittest.TestCase):
    """D55 in the world checks: CLASS_CHECKS["C05"] and ["C12"] refuse a unit price outside 1.00 to 2,000.00 USD.

    A real world of both classes; labelled test doubles change one price in
    a C05 task's plan, in a task's invoice facts, or on its compared order
    (stand_in_view), and the clause or the world check is called.
    """

    generated: ClassVar[GeneratedWorld]
    view: ClassVar[WorldView]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=CLASSES_UNDER_TEST)
        cls.view = WorldView(cls.generated.rows, cls.generated.corpus, CONSTANTS)

    def task(self, class_id: str) -> BuiltTask:
        return next(each for each in self.generated.tasks if each.task.class_id == class_id)

    def test_the_built_world_passes(self) -> None:
        for built in self.generated.tasks:
            check = c05.price_range_problem if built.task.class_id == "C05" else None
            with self.subTest(task=built.task.task_id):
                if check is not None:
                    self.assertIsNone(check(self.generated, self.view, built))
                else:
                    self.assertIsNone(c12.price_range_problem(self.view, built))

    def test_c05_refuses_a_document_price_outside_the_range(self) -> None:
        built = self.task("C05")
        code, parameters = built.task.vendor_code, built.case.scenario.parameters
        plan = self.generated.world.plans[code]
        letter, item = str(parameters["schedule"]), str(parameters["item_number"])
        schedule = plan.schedule(letter)
        other = next(row for row in schedule.rows if isinstance(row, PriceRow) and row.item.item_number != item)
        for price in (99, 200_001):
            rows = tuple(replace(row, unit_price_cents=price) if row is other else row for row in schedule.rows)
            changed = replace(
                plan, schedules=tuple(replace(each, rows=rows) if each is schedule else each for each in plan.schedules)
            )
            world = replace(
                self.generated, world=replace(self.generated.world, plans={**self.generated.world.plans, code: changed})
            )
            message = f"a document of the task states {price} cents for item {other.item.item_number}"
            with self.subTest(price=price):
                self.assertIn(message, c05.price_range_problem(world, self.view, built) or "")
                with self.assertRaisesRegex(GenerationError, rf"{built.task.task_id} \(C05-.\): {message}.*\(D55\)"):
                    c05.check_c05_tasks(world, self.view)

    def test_both_classes_refuse_an_invoice_or_order_price_outside_the_range(self) -> None:
        for class_id in CLASSES_UNDER_TEST:
            built = self.task(class_id)
            facts = built.case.facts
            line = facts.goods[0]
            priced = replace(line, unit_price_cents=200_001, amount_cents=line.quantity * 200_001)
            double = replace(built, case=replace(built.case, facts=with_goods(facts, (priced, *facts.goods[1:]))))
            with self.subTest(class_id=class_id):
                if class_id == "C05":
                    invoice = c05.price_range_problem(self.generated, self.view, double)
                    order = c05.price_range_problem(self.generated, stand_in_view(99), built)
                else:
                    invoice = c12.price_range_problem(self.view, double)
                    order = c12.price_range_problem(stand_in_view(99), built)
                self.assertIn(f"invoice line {line.line_no} states 200001 cents", invoice or "")
                self.assertIn("order PO-TEST-1 line 1 states 99 cents", order or "")
        built = self.task("C12")
        with self.assertRaisesRegex(GenerationError, rf"{built.task.task_id} \(C12-.\): order PO-TEST-1 line 1"):
            c12.check_c12_tasks(self.generated, stand_in_view(200_001))


class NeighbourPriceTests(unittest.TestCase):
    """D56 for C05's neighbours: no case of another class bills off its price in force a price a C05 document states.

    A real world of C05 and C02; a labelled test double moves a C02 task's
    case to the vendor of a C05 task that carries a near-duplicate draft,
    billing the C05 task's item on the C05 task's invoice date, at the
    draft's price, at the price in force, or at a price no document states.
    """

    generated: ClassVar[GeneratedWorld]
    view: ClassVar[WorldView]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=("C02", "C05"))
        cls.view = WorldView(cls.generated.rows, cls.generated.corpus, CONSTANTS)

    def carrier(self) -> tuple[BuiltTask, int, int]:
        """A C05-a or C05-c task with a near-duplicate draft, the draft's price of its item, and the price in force."""
        built = next(
            each
            for each in self.generated.tasks
            if each.task.variant in ("C05-a", "C05-c") and each.case.scenario.parameters["near_duplicate_amendment"]
        )
        parameters = built.case.scenario.parameters
        plan, item = self.generated.world.plans[built.task.vendor_code], str(parameters["item_number"])
        [decoy] = [
            each
            for each in plan.decoys
            if isinstance(each, DraftAmendmentDecoy)
            and each.replacement is not None
            and each.replacement.schedule_letter == parameters["schedule"]
        ]
        [drafted] = [row.unit_price_cents for row in decoy.rows if row.item.item_number == item]
        return built, drafted, int(str(parameters["price_in_force_cents"]))

    def moved(self, price: int) -> GeneratedWorld:
        """The world with a C02 task's case moved to the carrier's vendor, billing its item at price."""
        built, _, _ = self.carrier()
        other = next(each for each in self.generated.tasks if each.task.class_id == "C02")
        facts = other.case.facts
        line = replace(
            facts.goods[0],
            item_number=str(built.case.scenario.parameters["item_number"]),
            unit_price_cents=price,
            amount_cents=facts.goods[0].quantity * price,
        )
        moved = with_goods(
            facts, (line,), built.case.facts.invoice_date, vendor_code=built.task.vendor_code, charges=()
        )
        double = replace(other, case=replace(other.case, facts=moved))
        return replace(self.generated, tasks=tuple(double if each is other else each for each in self.generated.tasks))

    def test_the_built_world_passes_and_the_documents_state_the_drafts_price(self) -> None:
        self.assertIsNone(c05.neighbour_price_problem(self.generated))
        built, drafted, in_force = self.carrier()
        plan = self.generated.world.plans[built.task.vendor_code]
        stated = c05._c05_prices(plan, str(built.case.scenario.parameters["schedule"]))
        prices = stated[str(built.case.scenario.parameters["item_number"])]
        self.assertIn(drafted, prices)
        self.assertIn(in_force, prices)
        self.assertNotEqual(drafted, in_force)

    def test_a_neighbour_billing_a_drafts_price_off_the_price_in_force_is_refused(self) -> None:
        built, drafted, in_force = self.carrier()
        other = next(each for each in self.generated.tasks if each.task.class_id == "C02")
        problem = c05.neighbour_price_problem(self.moved(drafted))
        self.assertIn(f"{other.case.label} line 1 bills item", problem or "")
        self.assertIn(f"a price that a document of {built.task.task_id} (C05) states for it", problem or "")
        self.assertIsNone(c05.neighbour_price_problem(self.moved(in_force)), "the price in force is no conflict")
        plan = self.generated.world.plans[built.task.vendor_code]
        stated = c05._c05_prices(plan, str(built.case.scenario.parameters["schedule"]))
        every = {price for prices in stated.values() for price in prices}
        unstated = next(price for price in range(drafted + 1, drafted + 50) if price not in every)
        self.assertIsNone(c05.neighbour_price_problem(self.moved(unstated)), "nor a price no C05 document states")
        with self.assertRaisesRegex(GenerationError, r"coordinator decision D56"):
            c05.check_c05_tasks(self.moved(drafted), self.view)


def admitted_by_spec(variant: str, facet: str, near: bool, dates: Any, day: date) -> bool:
    """SPEC 6.5, written again here: the invoice dates on which a task's amendment dates keep their relations."""
    governing: date = dates.governing[-1]
    later: date | None = dates.later
    if not 1 <= (day - governing).days <= (3 if near else 180):
        return False
    if later is None:
        return True
    ahead = (later - day).days
    if variant == "C05-b":
        return 1 <= ahead <= 60 and (ahead <= 20 if facet == c05.ON_OR_BEFORE_CASE_DATE else ahead > 20)
    return ahead >= 1 if facet == c05.NOT_YET_EFFECTIVE else ahead <= 0


class AmendmentDateTests(unittest.TestCase):
    """Wave-C integration failure 5: C05's amendment dates admit two consecutive invoice dates in the task window."""

    FACETS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("C05-a", c05.PLAIN),
        ("C05-b", c05.ON_OR_BEFORE_CASE_DATE),
        ("C05-b", c05.AFTER_CASE_DATE),
        ("C05-c", c05.NEAR_DUPLICATE),
        ("C05-d", c05.NOT_COUNTERSIGNED),
        ("C05-d", c05.NOT_YET_EFFECTIVE),
    )

    def test_the_planned_invoice_date_and_a_neighbour_meet_the_date_rule(self) -> None:
        """Every plan, the planned date at both ends of the task window included, but one.

        A C05-b task on or before the case date, planned on the window's first
        day with a case offset of 1, must have its later amendment the day
        after the invoice date and has no earlier day, so it keeps the planned
        date alone.
        """
        plan = small_contract()
        planned_dates = (CALENDAR.tasks_start, DAY, CALENDAR.tasks_end)
        for (variant, facet), near, planned, offset in itertools.product(
            self.FACETS, (True, False), planned_dates, (1, 2, 19, 20)
        ):
            task: Any = mock.Mock(variant=variant, near_effective_date=near, task_id="dev-900")
            task.case = mock.Mock(invoice_date=planned, case_offset=offset)
            for index in range(12):
                stream = Stream(SEED, f"c05-c12/dates/{variant}/{facet}/{near}/{planned}/{offset}/{index}")
                dates = c05._amendment_dates(stream, task, plan, plan.schedules[0], 2, facet, CALENDAR)
                days = [planned + timedelta(days=shift) for shift in (-1, 0, 1)]
                inside = [day for day in days if CALENDAR.tasks_start <= day <= CALENDAR.tasks_end]
                admitted = [day for day in inside if admitted_by_spec(variant, facet, near, dates, day)]
                alone = (variant, facet, planned, offset) == (
                    "C05-b",
                    c05.ON_OR_BEFORE_CASE_DATE,
                    CALENDAR.tasks_start,
                    1,
                )
                with self.subTest(variant=variant, facet=facet, near=near, planned=planned, offset=offset, index=index):
                    self.assertIn(planned, admitted, dates)
                    self.assertEqual(len(admitted) >= 2, not alone, dates)
                    self.assertTrue(1 <= (planned - dates.governing[-1]).days <= (3 if near else 180))
                    if variant == "C05-b" and facet == c05.ON_OR_BEFORE_CASE_DATE:
                        assert dates.later is not None
                        self.assertTrue(1 <= (dates.later - planned).days <= max(1, offset))

    def test_the_module_rule_is_the_rule_of_spec_6_5(self) -> None:
        governing = DAY - timedelta(days=2)
        for (variant, facet), near, later in itertools.product(self.FACETS, (True, False), (-3, 0, 1, 20, 21, 60, 61)):
            dates = c05._Dates((governing,), None if variant in ("C05-a", "C05-c") else DAY + timedelta(days=later))
            extra = None if dates.later is None else (dates.later, facet != c05.NOT_COUNTERSIGNED)
            for shift in range(-5, 200):
                day = governing + timedelta(days=shift)
                with self.subTest(variant=variant, facet=facet, near=near, later=later, day=day):
                    self.assertEqual(
                        c05._admits(variant, facet, near, governing, extra, day),
                        admitted_by_spec(variant, facet, near, dates, day),
                    )

    def test_of_two_consecutive_invoice_dates_one_closes_every_discount_window(self) -> None:
        """Every window of 7 to 20 days from the invoice date (or a received date on it) closes on one of two days.

        The case date 20 days after the invoice date is allowed on every date
        the rule admits (C05-b's later amendment, on or before the case date,
        lies at most 20 days after it); its payment run, the first Thursday
        on or after it, falls after the window unless that case date is
        itself a Thursday and the window lasts 20 days, which never holds on
        both of two consecutive days.
        """
        for window, start in itertools.product(range(7, 21), range(7)):
            pair = (DAY + timedelta(days=start), DAY + timedelta(days=start + 1))
            closed = [
                day
                for day in pair
                if not day <= CONSTANTS.next_payment_run(day + timedelta(days=20)) <= day + timedelta(days=window)
            ]
            with self.subTest(window=window, start=pair[0]):
                self.assertTrue(closed)


class AnchorTests(unittest.TestCase):
    """D34: a one-line upper-band C12 task reserves a plain item that reaches the band alone (c12.anchor_item)."""

    SEAL = CatalogItem("3100003", "O-ring seal 20 mm nitrile", "TST-31003", "EA", "Seals")
    WASHER = CatalogItem("3100004", "Spring washer M8 zinc plated", "TST-31004", "EA", "Fasteners")

    def draft(
        self,
        *,
        held: Mapping[str, str] | None = None,
        amended: bool = False,
        lined: bool = False,
        price_a: int = 1_000,
    ) -> Any:
        rows = (
            PriceRow(ITEM_A, price_a),
            PriceRow(ITEM_B, 400),
            PriceRow(self.WASHER, 1_500),
            PriceRow(self.SEAL, 2_000),
        )
        schedule = SchedulePlan("C", date(2024, 1, 1), rows, line_referenced=lined)
        agreement = AgreementTerms(
            date(2024, 1, 1), "as_amended", PaymentTerms(30), FreightTerms("included"), TaxTerms("exempt")
        )
        changes = (ItemPriceChange("C", (PriceRow(ITEM_A, 950),)),) if amended else ()
        amendments = (AmendmentPlan(1, date(2025, 1, 1), True, changes),) if amended else ()
        party = ContractParty(entity_uuid(NS, "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-310001")
        items = (ITEM_A, ITEM_B, self.WASHER, self.SEAL)
        plan = ContractPlan(party, items, agreement, (schedule,), amendments)
        world = mock.Mock(reservations={"V001": dict(held or {})})
        return mock.Mock(
            plan=plan,
            world=world,
            vendor_code="V001",
            profile=mock.Mock(groups=("Fasteners", "Seals")),
            stream=lambda task_id, name: Stream(SEED, f"task/{task_id}/contract/{name}"),
        )

    def task(self, lines: int = 1, band: tuple[int, int] = UPPER_BAND) -> Any:
        return mock.Mock(task_id="dev-900", case=mock.Mock(line_count=lines, total_range=band))

    def test_only_a_one_line_task_in_the_upper_band_needs_one(self) -> None:
        self.assertIsNone(c12.anchor_item(self.task(band=LOWER_BAND), self.draft()))
        self.assertIsNone(c12.anchor_item(self.task(lines=2), self.draft()))

    def test_it_is_drawn_among_the_free_plain_items_that_reach_the_band_main_group_first(self) -> None:
        drawn = {c12.anchor_item(self.task(), self.draft()) for _ in range(3)}
        self.assertEqual(len(drawn), 1)
        tasks = [mock.Mock(task_id=f"dev-9{index:02d}", case=self.task().case) for index in range(40)]
        pool = {c12.anchor_item(task, self.draft()) for task in tasks}
        self.assertEqual(pool, {ITEM_A, self.WASHER}, "the main group's items of 5.00 USD or more")
        held = {ITEM_A.item_number: "dev-001", self.WASHER.item_number: "dev-002"}
        self.assertEqual(c12.anchor_item(self.task(), self.draft(held=held)), self.SEAL, "then the other group")
        amended = {self.WASHER.item_number: "dev-002", self.SEAL.item_number: "dev-s01"}
        with self.assertRaisesRegex(ScenarioError, "coordinator decision D34"):
            c12.anchor_item(self.task(), self.draft(held=amended, amended=True))
        with self.assertRaisesRegex(ScenarioError, "on a line of its own"):
            c12.anchor_item(self.task(), self.draft(lined=True))

    def test_an_item_priced_outside_the_unit_price_range_is_never_the_anchor(self) -> None:
        """D55: an item whose schedule price lies above 2,000.00 USD reaches the band alone but is not drawn."""
        self.assertTrue(c12.reaches_alone(250_000, UPPER_BAND), "premise: it would reach the band")
        tasks = [mock.Mock(task_id=f"dev-9{index:02d}", case=self.task().case) for index in range(40)]
        pool = {c12.anchor_item(task, self.draft(price_a=250_000)) for task in tasks}
        self.assertEqual(pool, {self.WASHER})


class BlockedAfterAnchor(c12.FreightOrTaxNotBillable):
    """A labelled test double of the C12 module: a later reservation takes every other band-reaching item.

    After the real contract phase of a one-line upper-band task, a stand-in
    sequence reserves every goods item of the vendor that nobody holds and
    that reaches the task's band on a line of its own at its schedule price,
    as S-OTHER's vendor-B reservation took the last such item at seed 512635
    (wave-C integration failure 1). The vendor's other goods stay free (the
    background credit memo of ruling D36 needs one).
    """

    def __init__(self) -> None:
        self.blocked: list[str] = []

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        super().contract(task, draft)
        if c12.needs_anchor(task):
            held = draft.world.reservations.get(draft.vendor_code, {})
            band, plan = task.case.total_range, draft.plan
            reaching = [
                item
                for item in plan.catalog
                if item.item_number not in held and c12.reaches_alone(c12._schedule_price(plan, item), band)
            ]
            draft.reserve("stand-in-sequence", reaching)
            self.blocked.append(task.task_id)


class BlockedAnchorTests(Checks):
    def test_a_one_line_upper_band_task_keeps_its_item_when_later_reservations_take_the_rest(self) -> None:
        probe, original = BlockedAfterAnchor(), CLASSES["C12"]
        CLASSES["C12"] = probe
        try:
            generated = build_world("dev", ANCHOR_SEED, classes=("C12",))
        finally:
            CLASSES["C12"] = original
        self.assertEqual(generated.attempt, 0)
        self.assertTrue(probe.blocked, "the seed holds a one-line upper-band C12 task")
        world = World(generated)
        counts = check_world_tasks(self, world)
        self.assertEqual(counts["c12_anchored"], len(probe.blocked))


# The shared additions ------------------------------------------------------------------------------------------

NS = world_namespace(SEED)
ITEM_A = CatalogItem("3100001", "Hex bolt M8 zinc plated", "TST-31001", "EA", "Fasteners")
ITEM_B = CatalogItem("3100002", "Flat washer M8 zinc plated", "TST-31002", "EA", "Fasteners")
DAY = date(2026, 3, 2)


def small_contract(
    *,
    amendments: tuple[AmendmentPlan, ...] = (),
    decoys: tuple[DraftAmendmentDecoy, ...] = (),
    line_referenced: bool = False,
) -> ContractPlan:
    party = ContractParty(entity_uuid(NS, "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-310001")
    schedule = SchedulePlan(
        "C", date(2024, 1, 1), (PriceRow(ITEM_A, 1_000), PriceRow(ITEM_B, 500)), line_referenced=line_referenced
    )
    agreement = AgreementTerms(
        date(2024, 1, 1), "as_amended", PaymentTerms(30), FreightTerms("included"), TaxTerms("exempt")
    )
    return ContractPlan(party, (ITEM_A, ITEM_B), agreement, (schedule,), amendments, decoys)


def corpus_of(plan: ContractPlan) -> Any:
    builder = CorpusBuilder(NS, CONSTANTS)
    builder.add_policy(date(2023, 12, 1), Stream(SEED, "c05-c12/policy"))
    builder.add_contract(plan, Stream(SEED, "c05-c12/contract"))
    return builder.build()


class ReplacementWordingAndDraftTests(unittest.TestCase):
    def test_a_draft_with_a_replacement_repeats_the_registered_replacement(self) -> None:
        rows = (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 500))
        intros = {
            (False, 0): "Each row keeps its number",
            (False, 1): "The numbers below are the row numbers",
            (True, 0): "Each line keeps its line reference",
            (True, 1): "The references below are the line references",
        }
        for (lined, fixed), intro in intros.items():
            amendment = AmendmentPlan(1, date(2026, 1, 1), True, (ScheduleReplacement("C", rows, True, fixed),))
            draft_rows = (PriceRow(ITEM_A, 950), PriceRow(ITEM_B, 500))
            draft = DraftAmendmentDecoy(
                2, date(2026, 1, 20), draft_rows, False, ScheduleReplacement("C", draft_rows, True, fixed)
            )
            corpus = corpus_of(small_contract(amendments=(amendment,), decoys=(draft,), line_referenced=lined))
            registered = corpus.section_by_number(corpus.document_by_label("V001", "Amendment 1").document_id, "2")
            unregistered = corpus.section_by_number(corpus.document_by_label("V001", "Amendment 2").document_id, "2")
            with self.subTest(line_referenced=lined, wording=fixed):
                self.assertEqual((registered.heading, unregistered.heading), ("Replacement of Schedule C",) * 2)
                self.assertTrue(similar(tokens(registered.body), tokens(unregistered.body)))
                self.assertIn("USD 9.50 per EA", unregistered.body)
                self.assertNotIn(ITEM_A.item_number, unregistered.body)
                self.assertTrue(corpus.is_decoy(corpus.document_by_label("V001", "Amendment 2").document_id))
                self.assertIn(intro, registered.body)
                self.assertIn(intro, unregistered.body)
                if lined:
                    self.assertIn("Line C-1: USD 9.50 per EA", unregistered.body)
                    self.assertIn("Line C-1: USD 9.00 per EA", registered.body)

    def test_a_restatement_in_full_is_headed_as_one_by_reference_is(self) -> None:
        """D24: an amendment section that restates a whole schedule in full is headed "Replacement of Schedule X".

        So is an unregistered draft that restates it in full. Before wave C a
        price schedule's restatement in full was headed "Revised prices", the
        heading of a line price change, which no section here carries.
        """
        rows = (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 500))
        intros = {
            (False, 0): "Every row of the new schedule follows, under the row numbers",
            (False, 1): "is replaced in full by the rows below",
            (True, 0): "Every line of the new schedule follows, under the line references",
            (True, 1): "is replaced in full by the lines below",
        }
        for (lined, fixed), intro in intros.items():
            amendment = AmendmentPlan(1, date(2026, 1, 1), True, (ScheduleReplacement("C", rows, False, fixed),))
            draft_rows = (PriceRow(ITEM_A, 950), PriceRow(ITEM_B, 500))
            draft = DraftAmendmentDecoy(
                2, date(2026, 1, 20), draft_rows, False, ScheduleReplacement("C", draft_rows, False, fixed)
            )
            corpus = corpus_of(small_contract(amendments=(amendment,), decoys=(draft,), line_referenced=lined))
            registered = corpus.section_by_number(corpus.document_by_label("V001", "Amendment 1").document_id, "2")
            unregistered = corpus.section_by_number(corpus.document_by_label("V001", "Amendment 2").document_id, "2")
            with self.subTest(line_referenced=lined, wording=fixed):
                self.assertEqual((registered.heading, unregistered.heading), ("Replacement of Schedule C",) * 2)
                self.assertIn(intro, registered.body.split("\n", 1)[0])
                self.assertIn(intro, unregistered.body.split("\n", 1)[0])
                self.assertIn("USD 9.00", registered.body)
                self.assertIn("USD 9.50", unregistered.body)
                if lined:
                    self.assertEqual(restatement_form(registered.body), "in_full")
                    self.assertEqual(priced_lines(registered.body), {"C-1": 900, "C-2": 500})
                    self.assertEqual(priced_lines(unregistered.body), {"C-1": 950, "C-2": 500})
                    self.assertNotIn(ITEM_A.item_number, registered.body)
                for amended in (amendment, draft):
                    document = corpus.document_by_label("V001", f"Amendment {amended.number}")
                    headings = [each.heading for each in corpus.sections if each.document_id == document.document_id]
                    self.assertNotIn("Revised prices", headings)

    def test_a_draft_replacement_restates_every_row_with_the_drafts_rows(self) -> None:
        with self.assertRaises(ValueError):
            ScheduleReplacement("C", (PriceRow(ITEM_A, 900),), True, wording=2)
        short = (PriceRow(ITEM_A, 950),)
        with self.assertRaisesRegex(ValueError, "restates every row"):
            small_contract(decoys=(DraftAmendmentDecoy(2, DAY, short, False, ScheduleReplacement("C", short, True)),))
        rows = (PriceRow(ITEM_A, 950), PriceRow(ITEM_B, 500))
        other = (PriceRow(ITEM_A, 940), PriceRow(ITEM_B, 500))
        with self.assertRaisesRegex(ValueError, "rows are the draft's rows"):
            small_contract(decoys=(DraftAmendmentDecoy(2, DAY, rows, False, ScheduleReplacement("C", other, True)),))


class NearDuplicateDraftTests(unittest.TestCase):
    def test_near_duplicate_drafts_finds_the_vendors_unregistered_restatement_only(self) -> None:
        rows = (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 500))
        amendment = AmendmentPlan(1, date(2026, 1, 1), True, (ScheduleReplacement("C", rows, True, 0),))
        draft_rows = (PriceRow(ITEM_A, 950), PriceRow(ITEM_B, 500))
        replacement = ScheduleReplacement("C", draft_rows, True, 0)
        draft = DraftAmendmentDecoy(2, date(2026, 1, 20), draft_rows, True, replacement)
        corpus = corpus_of(small_contract(amendments=(amendment,), decoys=(draft,), line_referenced=True))
        governing = corpus.section_by_number(corpus.document_by_label("V001", "Amendment 1").document_id, "2")
        unregistered = corpus.section_by_number(corpus.document_by_label("V001", "Amendment 2").document_id, "2")
        self.assertEqual(c05.near_duplicate_drafts(corpus, "V001", governing), (unregistered,))
        bare = corpus_of(small_contract(amendments=(amendment,), line_referenced=True))
        alone = bare.section_by_number(bare.document_by_label("V001", "Amendment 1").document_id, "2")
        self.assertEqual(c05.near_duplicate_drafts(bare, "V001", alone), ())


class RevisionRuleTests(unittest.TestCase):
    """SPEC 4.7: an amendment that restates a row at the same price leaves no price difference to explain."""

    def evaluate(self, invoiced: int, ordered: int, item: CatalogItem) -> tuple[bool, tuple[str, ...]]:
        lowered = AmendmentPlan(
            1, date(2026, 1, 1), True, (ScheduleReplacement("C", (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 500)), True),)
        )
        plan = small_contract(amendments=(lowered,))
        corpus = corpus_of(plan)
        ledger = LedgerBuilder(NS)
        ledger.set_company(CONSTANTS)
        vendor = ledger.add_vendor("V001", "Testvane Fasteners")
        for each in plan.items:
            ledger.add_vendor_item(vendor, ledger.add_item(each), each.vendor_part_number)
        ledger.add_bank_account(
            vendor,
            "Testvale Bank",
            "990000001",
            "880000000001",
            status="confirmed",
            valid_from=date(2023, 1, 1),
            valid_to=None,
        )
        order = ledger.add_purchase_order(
            vendor,
            "PO-31000001",
            ordered_on=date(2025, 12, 1),
            status="open",
            contract_reference="AGR-310001",
            lines=[OrderLine(ledger.item(item.item_number), 10, "EA", ordered)],
        )
        ledger.add_goods_receipt(
            order,
            received_on=date(2026, 2, 1),
            delivery_note_number="DN-31000001",
            lines=[ReceivedLine(order.lines[0], 10, "EA")],
            delivered_in_full=True,
        )
        view = WorldView([*ledger.rows(), *corpus.rows(), *VendorSideBuilder(NS).rows()], corpus, CONSTANTS)
        case_date = DAY + timedelta(days=3)
        facts = CaseFacts(
            vendor_code="V001",
            invoice_number="TV-310001",
            invoice_date=DAY,
            po_reference="PO-31000001",
            remit_bank_name="Testvale Bank",
            remit_routing_number="990000001",
            remit_account_number="880000000001",
            goods=(GoodsFact(1, item.item_number, 10, "EA", invoiced, 10 * invoiced, ()),),
            charges=(),
            discount_cents=0,
            subtotal_cents=10 * invoiced,
            total_cents=10 * invoiced,
            case_date=case_date,
            received_date=DAY,
            payment_run_date=CONSTANTS.next_payment_run(case_date),
        )
        evaluation = evaluate(view, facts)
        return evaluation.needs_revision, evaluation.exceptions

    def test_a_row_restated_at_its_price_needs_no_revision(self) -> None:
        self.assertEqual(self.evaluate(500, 500, ITEM_B), (False, ()))

    def test_the_order_at_a_superseded_price_and_the_invoice_at_the_price_in_force_need_one(self) -> None:
        self.assertEqual(self.evaluate(900, 1_000, ITEM_A), (True, ("superseding_amendment",)))


class ProbeStopError(Exception):
    """Raised by the dates probe once it has seen what it checks."""


PROBE_WINDOW_DAYS = 8
PROBE_CASE_OFFSET = 20


class DatesProbe(ClassModule):
    """A labelled test double of a class module, plugged in as C07: a received-date discount, then ctx.dates.

    Its contract phase gives the vendor a discount of 2 percent within 8 days
    of the received date. Its records phase asks TaskContext.dates for a case
    planned with a late received date (20 days after the invoice date, on the
    case date), for the real case with accept (the day after the planned
    invoice date only) and with an accept that admits nothing, and records
    the payment terms in force on every invoice date a move may reach.
    """

    class_id = "C07"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = {
        variant: VariantNeeds() for variant in ("C07-a", "C07-b", "C07-c", "C07-d")
    }

    def __init__(self) -> None:
        self.seen: dict[str, Any] = {}

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        discount = DiscountTerms(200, PROBE_WINDOW_DAYS, "received_date", "invoice_total")
        draft.set_agreement(replace(draft.plan.agreement, payment=PaymentTerms(30, discount)))

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        late_case = replace(ctx.case, case_offset=PROBE_CASE_OFFSET, received_offset=PROBE_CASE_OFFSET)
        self.seen["late_case"] = late_case
        self.seen["late_dates"] = TaskContext(ctx.world, late_case, ctx.label).dates()
        planned = ctx.case.invoice_date
        self.seen["case"] = ctx.case
        self.seen["terms"] = {
            planned + timedelta(days=shift): ctx.payment_terms(planned + timedelta(days=shift))
            for shift in range(-DATE_SHIFTS, DATE_SHIFTS + 1)
        }
        self.seen["accepted"] = ctx.dates(accept=lambda day: day == planned + timedelta(days=1))
        try:
            ctx.dates(accept=lambda day: False)
        except ScenarioError:
            self.seen["refused"] = True
        raise ProbeStopError


def probe_choice(dates: Any) -> DateChoice:
    """The three date parameters of a case's world dates."""
    return (
        dates.invoice_date,
        (dates.case_date - dates.invoice_date).days,
        (dates.received_date - dates.invoice_date).days,
    )


class DatesTests(unittest.TestCase):
    def test_task_context_dates_take_the_least_move_that_closes_the_window_and_meets_accept(self) -> None:
        """TaskContext.dates, which C05 and C12 call, takes the move of fewest days (coordinator decision D51).

        Of every choice within the ranges (every_date_choice) that closes the
        window under the terms in force on its invoice date (and, with
        accept, has the one invoice date accept admits), the dates are the
        first in D51's order (d51_order), both computed here. The late case
        cannot keep its planned received date (premise), so its move changes
        the received offset; with accept, the invoice date moves by one day
        and the offsets by the fewest days that close the window then.
        """
        probe, original = DatesProbe(), CLASSES["C07"]
        CLASSES["C07"] = probe
        try:
            with self.assertRaises(ProbeStopError):
                build_world("dev", SEED, classes=("C07",))
        finally:
            CLASSES["C07"] = original
        terms: dict[date, PaymentTerms] = probe.seen["terms"]

        def closes(choice: DateChoice) -> bool:
            return window_closed_on_run(terms[choice[0]], choice)

        late = probe.seen["late_case"]
        planned = (late.invoice_date, late.case_offset, late.received_offset)
        choices = every_date_choice(planned)
        kept = [choice for choice in choices if choice[2] == min(planned[2], choice[1]) and closes(choice)]
        self.assertEqual(kept, [], "premise: no choice that keeps the planned received date closes the window")
        found = probe_choice(probe.seen["late_dates"])
        self.assertTrue(closes(found))
        expected = min((choice for choice in choices if closes(choice)), key=lambda choice: d51_order(planned, choice))
        self.assertEqual(found, expected, "the least move in D51's order")
        self.assertEqual(found[:2], planned[:2], "a received-offset move alone is the least here")
        case = probe.seen["case"]
        origin = (case.invoice_date, case.case_offset, case.received_offset)
        accepted = probe_choice(probe.seen["accepted"])
        admitted = [
            choice
            for choice in every_date_choice(origin)
            if choice[0] == origin[0] + timedelta(days=1) and closes(choice)
        ]
        self.assertEqual(accepted, min(admitted, key=lambda choice: d51_order(origin, choice)))
        self.assertEqual(probe.seen["refused"], True)


# Files and the database --------------------------------------------------------------------------------------


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


class GeneratedFilesTests(unittest.TestCase):
    temporary: ClassVar[tempfile.TemporaryDirectory[str]]
    out: ClassVar[Path]
    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.out = Path(cls.temporary.name) / "out"
        if MISSING_PACKAGES:
            return
        cls.generated = build_world("dev", SEED, classes=CLASSES_UNDER_TEST)
        emit_world(cls.generated, cls.out)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def setUp(self) -> None:
        require_packages(self)

    def test_every_invoice_renders_and_extracts_to_its_gold_spec(self) -> None:
        from evals.render.extract import extract_invoice

        tasks = sorted((self.out / "evals" / "tasks" / "dev").glob("*.json"))
        self.assertEqual(len(tasks), 20)
        for path in tasks:
            task = json.loads(path.read_text(encoding="ascii"))
            gold = json.loads((self.out / "evals" / "gold" / "dev" / path.name).read_text(encoding="ascii"))
            pdf = (self.out / task["invoice_file"]["path"]).read_bytes()
            with self.subTest(task=task["task_id"], variant=gold["variant"]):
                self.assertEqual(extract_invoice(pdf), gold["invoice"])

    def test_the_package_loads_into_a_fresh_database(self) -> None:
        url = os.environ.get(DATABASE_VARIABLE, "")
        missing = "" if url else f"{DATABASE_VARIABLE} is not set"
        if not missing and importlib.util.find_spec("psycopg") is None:
            missing = "psycopg cannot be imported"
        if missing:
            if os.environ.get(REQUIRE_DATABASE) == "1":
                self.fail(f"{missing}; {REQUIRE_DATABASE} is 1")
            self.skipTest(missing)
        from db import apply

        package = self.out / "evals" / "worlds" / "dev"
        database = apply.fresh(url, package)
        try:
            manifest = json.loads((package / "manifest.json").read_text(encoding="ascii"))
            self.assertEqual(database.steps["load"], manifest["counts"])
            self.assertGreater(manifest["counts"]["kb.registry"], 40)
        finally:
            apply.drop_database(url, database.name)


if __name__ == "__main__":
    unittest.main()
