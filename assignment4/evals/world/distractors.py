"""Stage I distractors: near-duplicates and decoys of the corpus (test-set specification 5.2 H4; T-GATE-14).

Owner: s1-distractors (milestone M2, stage I). SPEC H4: every gold section
that lies in a vendor's contract document has at least one near-duplicate
clause in another vendor's documents under the stored rule and threshold
(corpus.NEAR_DUPLICATE_RULE, 17 of 20), and unregistered decoy near-duplicates
exist for at least 30 percent of the gold sections; checker check C-11 judges
both. The class Hard lines of SPEC 6.3 (C03-b: other vendors' schedules hold
near-duplicate price clauses with the invoiced price), 6.4 (C04: other vendors
hold near-duplicate tier tables) and 6.10 (C10: near-duplicate conversion
statements with other factors appear in other vendors' documents) are built
here too. Coordinator rulings D21, D37, D46, D50, D55 and D56 bind what this
module writes.

What it writes. Every document is a contracts.StageIDocument: unregistered
(it never governs, so it changes no gold value, no governing text and no
round count) and text only (no term or line term; a section keeps the topic
tags of the section it copies, as the stored tag rule reads them from the
heading). Each of its sections copies one registered section, the source,
under the source's own heading:

- the source vendor's name becomes the writer's name and nothing else of the
  wording changes, so the copy reaches the stored threshold (numbers and names
  are masked by the rule);
- every price that names an item is a decoy price (D37, D69): 3 to 30
  percent below the item's price in force on the document's stated date, in
  the vendor contract that prices it, within 1.00 to 2,000.00 USD (D55), and
  where the source writes the amount in words, one whose words read alike
  ("dollars", "and", "cents") where the range holds one (decoy_price); the
  item's own vendor's draft also keeps off every cent its registered
  documents and decoys state for the item (D56). A row of an item that a tier
  table covers on any date is left out (D37: decoys name untiered items
  only), and so is a row whose range holds no cent of 1.00 USD or more (an
  item of 1.00 to 1.03 USD), in a proposal as in a draft (D69);
- in another vendor's copy, a row that names an item whose description holds
  a word of a freight or tax charge ("Shipping label") states instead the
  writer's own item (its own catalog row, of the same unit, untiered and
  free of every charge word: an item no task or sequence holds first, then
  one of the same kind, then the one whose row keeps most of the source
  row's words), with a decoy price and, for an item no case holds whose
  contract states no other pack, the source row's pack; or the row is left
  out: a reader that looks the row up in the writer's catalog never takes it
  for a charge term in a price proposal. A row that names no item (a line
  reference, a row of a restatement by reference) writes no description, so
  it keeps its reference and takes a decoy price like any row;
- a tier table that names a tiered item names instead an untiered goods item
  of the writer, its tiers 3 to 30 percent below that item's price in force;
  a tier table that names a line reference or a product group names no item,
  and its prices are moved 3 to 30 percent below its own first tier (a copy
  whose range cannot hold them is not written);
- a price that names no item (a row of a restatement by reference, a line
  reference of another vendor's schedule) is moved 3 to 30 percent below the
  item's price in force like a named one;
- a schedule letter of the source that would read as the writer's own (a
  "Schedule L" of a letter the writer's contract uses, a line "L-k" of a
  letter of which the writer's agreement Section 4.2 defines a line) becomes
  a letter the writer's contract does not use, so the copy never reads as a
  statement about the writer's own rows or lines;
- a copy that uses "the Agreement" (a tier table's contract year runs from
  "the Agreement's effective date") names the agreement it means in its own
  definitions: the writer's master agreement (SPEC 5.3 F4; D70).

What a copy records (D66). Its rows and other prices list only what its text
names: a flat price on a line that names one item by item number or vendor
part number, or by a line reference that the writer's registered Section 4.2
defines (its own vendor's draft), and the tier prices of a tier table that
names its item. A row that names no item in the writer's contract (another
vendor's line reference, a row of a restatement by reference) states a decoy
price and records nothing; copy_section reads every recorded flat price back
from the copy's text (stated_prices) and refuses a copy that does not state
it.

Kinds of document (titles in contract-11-7-forms.md, section s1-distractors):

1. Copies for item 1 of H4 (add_distractors): for every candidate section
   (a section of a registered, countersigned vendor document that states a
   price, tier table, pack size, payment, freight or tax term, in a document
   that governs on some day of the task window) that has no near-duplicate
   in another vendor's documents in the contract as the contract phases left
   it, one copy written by another vendor: the vendor with the fewest stage I
   documents so far among those that can write the copy, ties broken by a
   draw. A copy of a schedule's section, or of any section that states a
   price or a tier table (an amendment's restated schedule or revised prices
   among them, D67), is that vendor's price proposal ("Proposal <n>", doc
   kind price_schedule): a draft proposal for the Buyer's items, the other
   vendor's included (their item numbers, descriptions and vendor part
   numbers, as the Buyer's item records hold them); its unit-code sentence
   also defines every code its rows now write, and a copy that uses a term
   it does not define follows a first section "Parties and definitions"
   ("In this schedule, the Buyer is ..."). Any other copy (an agreement
   section, an amendment section or a terms schedule's section that states
   no price: payment, freight, tax or pack terms) is an unsigned draft
   amendment of the writer ("Amendment <n>", doc kind amendment, a number no
   amendment or draft of the writer uses), whose parties and effect section
   names the Buyer and the Supplier and defines Products, every unit code
   the copy writes and the Agreement where the copy uses the word (SPEC 5.3
   F4, D46, D70). Every candidate section that states a tier table then gets
   further proposals, one per other vendor, until other vendors' documents
   hold near-duplicate tier tables of it in at least HARD_LINE_COPIES
   vendors (SPEC 6.4 Hard, plural; _tier_copies).
2. Own drafts (add_distractors, H4 decoys): for every price schedule with
   candidate price sections ("Unit prices", "Further products"), an unsigned
   draft amendment of its own vendor ("Amendment <n>") that copies those
   sections at decoy prices on a stated date in the task window on which the
   schedule governs; none of a schedule that a registered amendment of a
   vendor hosting a C05 task restates, and no copy of a section that prices
   an item a C05 task holds (D67).
3. Late copies (add_late_distractors, after the records phases, when the
   invoiced price and the billed pack unit exist): for each C03 task (C03-a,
   C03-b and C03-c) two other vendors' price proposals copying the gold price
   section, with the anomalous item at the invoiced price (SPEC 6.3 Hard;
   D68; the one stage I price above the price in force, an exception to D37
   and D69 that SPEC requires, in price proposals, which are no amendments);
   for each C10 task two other vendors' price proposals copying the gold
   price section with the item's row stating the billed pack unit at two
   factors other than the task's (SPEC 6.10 Hard).

SPEC 6.5 (D67): no stage I amendment states a price for an item a C05 task
holds or holds a section that reaches the threshold against a price section
of a registered amendment of a vendor hosting a C05 task, so the C05 tasks
with an unregistered near-duplicate amendment stay the 4 that class C05
plants (c05_amendment_problems counts them).

The corpus manifest lists as a stage I document's statements its rows: the
flat prices it states for its own vendor's items. The other prices it states
(other vendors' items, tier prices) are its other_prices, which
check_distractors judges by the same rules.

C04's Hard line follows from item 1: the gold section of a C04 task is a tier
table, and its near-duplicates in other vendors' documents are tier tables.
A C03 or C10 Hard-line copy is always a price proposal, never a draft
amendment; where the gold section names the item by a line reference, the
copy keeps the reference and records no row of it (D66), and
check_distractors reads the Hard line from the text.

build._stage_i calls add_distractors once per build attempt, after
spread.spread_constructs and after every contract phase, and before
foundations.price_draft_decoys prices the plain drafts and build_corpus
builds the documents. The hook reads the contract through a corpus of its own
(build_corpus of the plans, plain drafts priced), which draws nothing from any
stream the world keeps; it adds to world.plans only and draws only from its
own stream. build calls add_late_distractors after the records phases and
rebuilds the corpus when it added documents: the documents of the first build
are rebuilt byte for byte, since stage I documents draw their numbers after
every other document (corpus.CorpusBuilder). check_distractors, called from
invariants.check_world, refuses a world in which any rule above fails; it
also reads every corpus-manifest decoy statement back from its document's
text (statement_problems, D66), judges every price a stage I proposal states
(D69) and counts the C05 tasks with an unregistered amendment that prices
their item or near-duplicates their gold section (c05_amendment_problems,
D67).
"""

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING

from evals.world import vocab
from evals.world.contracts import (
    STAGE_I_KINDS,
    CatalogItem,
    ContractPlan,
    DraftAmendmentDecoy,
    PackSize,
    Price,
    PriceRow,
    ScheduleReplacement,
    StageIDocument,
    Term,
    TierTable,
)
from evals.world.corpus import (
    NEAR_DUPLICATE_DENOMINATOR,
    NEAR_DUPLICATE_NUMERATOR,
    Corpus,
    masked_tokens,
    reaches_threshold,
)
from evals.world.foundations import build_corpus, price_draft_decoys
from evals.world.invariants import GenerationError
from evals.world.model import Document, Section
from evals.world.planner import Plan, PlannedSequence, PlannedTask
from evals.world.rng import Stream
from evals.world.scenario import ScenarioError, TaskScenario, WorldBuild
from evals.world.spec_tables import UNIT_PRICE_CENTS
from evals.world.wording import (
    PRODUCTS_DEFINITION,
    UNIT_MEANINGS,
    date_text,
    line_price_table,
    money,
    money_in_words,
    price_table,
    quantity_in_words,
    unit_code_sentence,
)

if TYPE_CHECKING:
    from evals.world.build import BuiltCase, GeneratedWorld
    from evals.world.worldview import WorldView

# The hook's own stream path; build._stage_i gives it Stream(<attempt seed>, DISTRACTORS_STREAM).
DISTRACTORS_STREAM = "stage-i/distractors"
# The late hook's stream path (build gives it Stream(<attempt seed>, LATE_DISTRACTORS_STREAM)).
LATE_DISTRACTORS_STREAM = "stage-i/distractors-late"

# The terms whose statements a gold section can be (gold.py cites the governing statement of these kinds).
STATEMENT_KINDS = frozenset({"price", "tiers", "pack", "payment", "freight", "tax"})
# D37: a decoy price lies 3 to 30 percent below the price in force (basis points below it, inclusive).
DECOY_BASIS_POINTS = (300, 3_000)
# SPEC H4: decoys for at least 30 percent of the gold sections (a fraction, judged in integers).
DECOY_SHARE = (3, 10)
# Two late copies per class Hard line (SPEC 6.3 "other vendors' schedules", 6.10 "other factors").
HARD_LINE_COPIES = 2
# Letters a copy may take instead of a schedule letter the writer's contract uses (no unit code among them).
SPARE_LETTERS = "ZYXWVUTSRQNLJ"

_TOKEN = re.compile(r"[a-z0-9]+")
_MONEY = re.compile(r"USD [0-9][0-9,]*\.[0-9]{2}")
_SCHEDULE_LETTER = re.compile(r"\bSchedule ([A-Z])\b")
_LINE_LETTER = re.compile(r"\b([A-Z])-([0-9]+)\b")
# A word of a freight or tax charge in an item's description: another vendor's proposal leaves such a row out, so
# that no reader takes a row it cannot find in the writer's catalog for a charge term in a price proposal.
_CHARGE_WORD = re.compile(r"\b(?:shipping|freight|delivery|carriage|tax)\b", re.IGNORECASE)
_ITEM_NUMBER = re.compile(r"(?<![0-9-])([0-9]{7})(?![0-9])")
_STATED_PRICE = re.compile(r"USD ([0-9][0-9,]*\.[0-9]{2}) per [A-Z]+|\| USD ([0-9][0-9,]*\.[0-9]{2}) \|")
# The tokens by which a line names an item (stated_prices): an item number, a vendor part number, a line reference
# (Section 4.2 of the document vendor's master agreement defines it), each a whole token as a reader takes it.
_NAME_TOKENS = (
    re.compile(r"(?<![\w-])([0-9]{7})(?![\w-])"),
    re.compile(r"(?<![\w-])([A-Z]{2,5}-[0-9]{5}[A-Z]?)(?![\w-])"),
    re.compile(r"(?<![\w-])([A-Z][A-Z0-9]*-[0-9]+)(?![\w-])"),
)
_PERCENT = re.compile(r"%|\bper ?cent\b", re.IGNORECASE)
# SPEC 6.5 (P18): the C05 tasks of a complete set with an unregistered near-duplicate amendment.
C05_NEAR_DUPLICATE_TASKS = 4


# The contract as stage I reads it --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """A registered section that stage I copies, with its vendor, document and masked token set."""

    vendor_code: str
    document: Document
    section: Section
    tokens: frozenset[str]

    @property
    def key(self) -> str:
        return f"{self.vendor_code}/{self.document.label}/{self.section.section_number}"

    @property
    def address(self) -> tuple[str, str, str]:
        return (self.vendor_code, self.document.label, self.section.section_number)


@dataclass
class Reading:
    """The contract as stage I reads it: a corpus of the plans and what the copies need from it."""

    corpus: Corpus
    plans: Mapping[str, ContractPlan]
    window: tuple[date, date]
    reservations: Mapping[str, Mapping[str, str]]
    company_name: str
    # The task ids of the plan's C05 tasks (D67: what stage I keeps clear of C05's items and amendments).
    c05_tasks: frozenset[str] = frozenset()
    name_words: frozenset[str] = frozenset()
    owners: dict[str, str] = field(default_factory=dict)
    items: dict[str, CatalogItem] = field(default_factory=dict)
    _days: dict[str, list[date]] = field(default_factory=dict)
    _topics: dict[str, tuple[str, ...]] | None = None
    _amendments: dict[str, list[tuple[frozenset[str], frozenset[str]]]] | None = None
    _names: dict[str, dict[str, str]] = field(default_factory=dict)
    _guarded: list[tuple[str, frozenset[str], frozenset[str]]] | None = None

    def __post_init__(self) -> None:
        self.name_words = name_words(self.company_name, self.plans.values())
        for code in sorted(self.plans):
            for item in self.plans[code].items:
                self.owners[item.item_number] = code
                self.items[item.item_number] = item

    def tokens(self, heading: str, body: str) -> frozenset[str]:
        return masked_tokens(f"{heading}\n{body}", self.name_words)

    def names(self, vendor_code: str) -> dict[str, str]:
        """The tokens that name an item in a document of the vendor (item_names)."""
        if vendor_code not in self._names:
            self._names[vendor_code] = item_names(self.plans.values(), vendor_code)
        return self._names[vendor_code]

    def c05_items(self, vendor_code: str) -> frozenset[str]:
        """The vendor's items that a C05 task holds (C05 reserves every item its documents price, D56)."""
        held = self.reservations.get(vendor_code, {})
        return frozenset(item for item, holder in held.items() if holder in self.c05_tasks)

    def c05_letters(self, vendor_code: str) -> frozenset[str]:
        """The schedule letters that a registered amendment restates, on a vendor hosting a C05 task, else none."""
        if not self.c05_items(vendor_code):
            return frozenset()
        return frozenset(
            change.schedule_letter
            for amendment in self.plans[vendor_code].amendments
            for change in amendment.changes
            if isinstance(change, ScheduleReplacement)
        )

    def guards_c05(self, vendor_code: str, heading: str, body: str) -> bool:
        """True when an amendment section of the vendor would read as a C05 task's unregistered amendment (D67).

        That is, when it states a flat price for an item a C05 task holds, or
        reaches the threshold against a price section of a registered
        amendment of a vendor that hosts a C05 task (names masked; a section of
        the same vendor also unmasked, as class C05 reads its own drafts).
        """
        for item, _, _ in stated_prices(body, self.names(vendor_code)):
            if item in self.c05_items(self.owners.get(item, "")):
                return True
        if self._guarded is None:
            guarded = []
            for section in self.corpus.sections:
                document = self.corpus.document(section.document_id)
                code = self.corpus.vendor_code_of(section.document_id)
                if code is None or document.doc_kind != "amendment" or self.corpus.is_decoy(document.document_id):
                    continue
                if not self.c05_items(code) or not {term.kind for term in self.corpus.terms_of(section)} & {
                    "price",
                    "tiers",
                }:
                    continue
                text = f"{section.heading}\n{section.body}"
                guarded.append((code, self.tokens(section.heading, section.body), masked_tokens(text, frozenset())))
            self._guarded = guarded
        masked, plain = self.tokens(heading, body), masked_tokens(f"{heading}\n{body}", frozenset())
        return any(
            near_duplicates(masked, other_masked) or (code == vendor_code and near_duplicates(plain, other_plain))
            for code, other_masked, other_plain in self._guarded
        )

    def topics(self, section: Section) -> tuple[str, ...]:
        """The contract topic tags of a section (payment_terms, delivery, tax), which a copy keeps with its heading."""
        if self._topics is None:
            found: dict[str, list[str]] = {}
            for code in sorted(self.plans):
                for topic in vocab.CONTRACT_TOPICS:
                    for tagged in self.corpus.sections_tagged(topic, code):
                        found.setdefault(tagged.section_id, []).append(topic)
            self._topics = {key: tuple(sorted(value)) for key, value in found.items()}
        return self._topics.get(section.section_id, ())

    def echoes_amendment(self, vendor_code: str, heading: str, body: str) -> bool:
        """True when the token set reaches the threshold against a section of a registered amendment of the vendor.

        A vendor's unregistered amendment that near-duplicates one of its own
        registered amendment sections reads as SPEC 6.5's unregistered
        near-duplicate amendment, which C05 plants in exactly 4 tasks; stage
        I's draft amendments never add one. Judged with names masked and
        unmasked (class C05 reads a vendor's own sections without masking).
        """
        if self._amendments is None:
            found: dict[str, list[tuple[frozenset[str], frozenset[str]]]] = {}
            for section in self.corpus.sections:
                document = self.corpus.document(section.document_id)
                code = self.corpus.vendor_code_of(section.document_id)
                if code is None or document.doc_kind != "amendment" or self.corpus.is_decoy(document.document_id):
                    continue
                text = f"{section.heading}\n{section.body}"
                found.setdefault(code, []).append(
                    (self.tokens(section.heading, section.body), masked_tokens(text, frozenset()))
                )
            self._amendments = found
        masked, plain = self.tokens(heading, body), masked_tokens(f"{heading}\n{body}", frozenset())
        return any(
            near_duplicates(masked, other_masked) or near_duplicates(plain, other_plain)
            for other_masked, other_plain in self._amendments.get(vendor_code, [])
        )

    def statements(self, vendor_code: str, section: Section) -> list[tuple[Term, object]]:
        """The terms a registered section states with their values, in the order its text states them."""
        found: list[tuple[Term, object]] = []
        for term in self.corpus.terms_of(section):
            for statement in self.corpus.statements(vendor_code, term):
                if statement.section.section_id == section.section_id:
                    found.append((term, statement.value))
                    break
        return found

    def tiered(self, vendor_code: str, item_number: str) -> bool:
        """True when a tier table of the vendor covers the item on some date (D37: decoys name untiered items)."""
        return bool(self.corpus.statements(vendor_code, Term("tiers", item_number)))

    def flat_price(self, vendor_code: str, item_number: str, day: date) -> int | None:
        """The item's flat price in force on day in its vendor's contract, or None."""
        statement = self.corpus.term_in_force(vendor_code, Term("price", item_number), day)
        if statement is None or not isinstance(statement.value, Price):
            return None
        return statement.value.unit_price_cents

    def stated_prices(self, vendor_code: str, item_number: str) -> set[int]:
        """Every unit price a registered document of the vendor states for the item, or a decoy row of it does."""
        found: set[int] = set()
        for kind in ("price", "tiers"):
            for statement in self.corpus.statements(vendor_code, Term(kind, item_number)):
                if isinstance(statement.value, Price):
                    found.add(statement.value.unit_price_cents)
                elif isinstance(statement.value, TierTable):
                    found |= {tier.unit_price_cents for tier in statement.value.tiers}
        for decoy in self.plans[vendor_code].decoys:
            found |= {row.unit_price_cents for row in decoy.rows if row.item.item_number == item_number}
        return found

    def governing_days(self, document: Document) -> list[date]:
        """The days of the task window on which the document governs."""
        if document.document_id not in self._days:
            start, end = self.window
            days = []
            day = start
            while day <= end:
                if self.corpus.governs(document.document_id, day):
                    days.append(day)
                day += timedelta(days=1)
            self._days[document.document_id] = days
        return self._days[document.document_id]

    def labels(self, vendor_code: str) -> set[str]:
        return {
            document.label
            for document in self.corpus.documents
            if self.corpus.vendor_code_of(document.document_id) == vendor_code
        }


def name_words(company_name: str, plans: Iterable[ContractPlan]) -> frozenset[str]:
    """The words the stored rule masks as names: company and vendor names, vendor part-number prefixes."""
    plans = list(plans)
    names = [company_name, *(plan.party.vendor_name for plan in plans)]
    prefixes = [item.vendor_part_number.split("-")[0] for plan in plans for item in plan.items]
    return frozenset(token for name in [*names, *prefixes] for token in _TOKEN.findall(name.lower()))


def near_duplicates(left: frozenset[str], right: frozenset[str]) -> bool:
    """The stored A-6 relation between two masked token sets (17 of 20, integer arithmetic)."""
    return bool(left | right) and reaches_threshold(len(left & right), len(left | right))


def candidates(reading: Reading) -> list[Source]:
    """Every section that can become a gold section in a vendor document, in a fixed order.

    A section of a registered, countersigned vendor document that states a
    price, tier table, pack size, payment, freight or tax term (the kinds the
    gold engine cites), in a document that governs on some day of the task
    window, so that some case can cite it.
    """
    corpus = reading.corpus
    by_document: dict[str, list[Section]] = {}
    for section in corpus.sections:
        by_document.setdefault(section.document_id, []).append(section)
    found = []
    for document in sorted(corpus.documents, key=lambda document: document.document_id):
        code = corpus.vendor_code_of(document.document_id)
        if code is None or corpus.is_decoy(document.document_id):
            continue
        if not corpus.registry[document.document_id].countersigned or not reading.governing_days(document):
            continue
        for section in by_document.get(document.document_id, []):
            if not {term.kind for term in corpus.terms_of(section)} & STATEMENT_KINDS:
                continue
            found.append(Source(code, document, section, reading.tokens(section.heading, section.body)))
    return found


# Prices ------------------------------------------------------------------------------------------------------------


def decoy_range(base: int) -> tuple[int, int]:
    """The cents 3 to 30 percent below base within SPEC 5.1's unit-price range (D37, D55); empty when low > high."""
    low = max(UNIT_PRICE_CENTS[0], -(-base * (10_000 - DECOY_BASIS_POINTS[1]) // 10_000))
    high = min(UNIT_PRICE_CENTS[1], base * (10_000 - DECOY_BASIS_POINTS[0]) // 10_000)
    return low, high


def word_shape(cents: int) -> frozenset[str]:
    """The masked tokens of an amount in words: "dollar" or "dollars", "and", "cent" or "cents", numbers masked."""
    return masked_tokens(money_in_words(cents), frozenset())


def decoy_price(stream: Stream, base: int, forbidden: Iterable[int] = (), shape: int | None = None) -> int | None:
    """A decoy price 3 to 30 percent below base, on the nearest cent of the range outside forbidden, or None.

    With shape (the amount a copy replaces, where the copy writes it in
    words), the nearest cent whose words have the same masked tokens comes
    first (word_shape: no whole-dollar amount for one with cents, no "one
    dollar" for "dollars"), so the copy keeps its source's words; the nearest
    cent of any shape only where none has it.
    """
    low, high = decoy_range(base)
    if low > high:
        return None
    blocked = set(forbidden)
    drawn = min(high, max(low, base * (10_000 - stream.randint(*DECOY_BASIS_POINTS)) // 10_000))
    wanted = None if shape is None else word_shape(shape)
    for alike in (True, False) if wanted is not None else (False,):
        for distance in range(high - low + 1):
            for cents in (drawn - distance, drawn + distance):
                if low <= cents <= high and cents not in blocked and (not alike or word_shape(cents) == wanted):
                    return cents
    return None


def decoy_tiers(stream: Stream, base: int, count: int, forbidden: Iterable[int] = ()) -> list[int] | None:
    """count distinct decoy prices below base, highest first (a tier table's prices decrease), or None."""
    low, high = decoy_range(base)
    blocked = set(forbidden)
    room = [cents for cents in range(low, high + 1) if cents not in blocked] if high - low < 4_000 else None
    if room is not None:
        if len(room) < count:
            return None
        return sorted(stream.sample(room, count), reverse=True)
    chosen: set[int] = set()
    while len(chosen) < count:
        cents = stream.randint(low, high)
        if cents not in blocked:
            chosen.add(cents)
    return sorted(chosen, reverse=True)


def _cents(amount: str) -> int:
    """The cents of a money text "USD 1,234.56"."""
    whole, fraction = amount.removeprefix("USD ").replace(",", "").split(".")
    return int(whole) * 100 + int(fraction)


# What a text names (coordinator ruling D66) ------------------------------------------------------------------------


def item_names(plans: Iterable[ContractPlan], vendor_code: str | None) -> dict[str, str]:
    """The tokens that name an item in a document of the vendor, each with its item number.

    Every item number and vendor part number of the world names its item in
    any document (a proposal names the Buyer's items of other vendors too);
    a line reference names an item only in a document of the vendor whose
    master agreement's Section 4.2 defines it (ContractPlan.line_references).
    """
    found: dict[str, str] = {}
    for plan in plans:
        for item in plan.items:
            found[item.item_number] = item.item_number
            found[item.vendor_part_number] = item.item_number
        if plan.party.vendor_code == vendor_code:
            for _, reference, item in plan.line_references():
                found[reference] = item.item_number
    return found


def line_items(line: str, names: Mapping[str, str]) -> set[str]:
    """The items a line names: every whole token of it that names an item (item_names)."""
    return {names[token] for pattern in _NAME_TOKENS for token in pattern.findall(line) if token in names}


def stated_prices(body: str, names: Mapping[str, str]) -> list[tuple[str, int, str]]:
    """Every flat price a section body states for one item it names: (item number, cents, line), in text order.

    A flat price is a line that names exactly one item (line_items) and
    states exactly one amount of money and no percentage: on a row of a
    pipe table whose header has a "Unit price" column, the amount of that
    cell; on any other line, the line's one money text. A line that names no
    item (another vendor's line reference, a row of a restatement by
    reference, a tier band) states no flat price of an item.
    """
    return [(item, cents, line) for item, cents, _, line in stated_units(body, names)]


_UNIT_AFTER = re.compile(r"^\)?\s*per\s+(?:([A-Z]{1,3})\b(?!\s*\()|[A-Za-z]+\s*\(([A-Z]{1,3})\))")


def stated_units(body: str, names: Mapping[str, str]) -> list[tuple[str, int, str | None, str]]:
    """stated_prices with the unit each price is stated in, where the text gives one (item, cents, unit, line).

    The unit is a table row's Unit cell, or the code right after the amount
    ("per EA", "per unit (EA)").
    """
    found: list[tuple[str, int, str | None, str]] = []
    columns: list[str] | None = None
    for line in body.split("\n"):
        cells = line.split(" | ")
        if len(cells) > 1 and "Unit price" in cells:
            columns = cells
            continue
        if len(cells) == 1:
            columns = None
        named = line_items(line, names)
        if len(named) != 1 or _PERCENT.search(line):
            continue
        unit: str | None = None
        if columns is not None and len(cells) == len(columns):
            amounts = _MONEY.findall(cells[columns.index("Unit price")])
            unit = cells[columns.index("Unit")] if "Unit" in columns else None
        else:
            amounts = _MONEY.findall(line)
            if len(amounts) == 1:
                match = _MONEY.search(line)
                after = None if match is None else _UNIT_AFTER.match(line[match.end() :])
                unit = None if after is None else after.group(1) or after.group(2)
        if len(amounts) == 1:
            found.append((next(iter(named)), _cents(amounts[0]), unit, line))
    return found


# Copies --------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Copy:
    """A section copied for a writer: heading, body, topic tags, the prices it states and its masked token set.

    rows are the flat prices it states for the writer's own items, other_prices
    the others: flat prices of the Buyer's items that another vendor sells,
    and tier prices (contracts.StageIDocument).
    """

    heading: str
    body: str
    topics: tuple[str, ...]
    rows: tuple[PriceRow, ...]
    other_prices: tuple[PriceRow, ...]
    tokens: frozenset[str]

    @property
    def section(self) -> tuple[str, str, tuple[str, ...]]:
        return self.heading, self.body, self.topics


class CopyError(Exception):
    """A source that stage I cannot copy for a writer (its text does not hold what its statements say)."""


@dataclass(frozen=True)
class _Amount:
    """One money text of a section: where it starts and ends (with its words form) and its cents."""

    start: int
    end: int
    cents: int
    words: bool


def _amounts(text: str) -> list[_Amount]:
    """Every money text, with the words form that precedes it in prose ("eight dollars (USD 8.00)")."""
    found = []
    for match in _MONEY.finditer(text):
        cents = _cents(match.group(0))
        words = f"{money_in_words(cents)} ("
        start, words_form = match.start(), False
        if text[: match.start()].endswith(words):
            start, words_form = match.start() - len(words), True
        found.append(_Amount(start, match.end(), cents, words_form))
    return found


def _money_text(cents: int, words: bool) -> str:
    return f"{money_in_words(cents)} ({money(cents)}" if words else money(cents)


# What a left-out row's line becomes before the lines so marked are removed (no section text holds a NUL).
_DROPPED = "\x00"


def _line_span(text: str, position: int) -> tuple[int, int]:
    """The span of the line that holds position, without its line feed."""
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    return start, len(text) if end == -1 else end


def _letter_map(text: str, writer: ContractPlan | None) -> dict[str, str]:
    """A source letter that would read as the writer's own, mapped to a letter its contract and the text do not use.

    A letter reads as the writer's own where the text names "Schedule L" and
    the writer has a Schedule L, or a line "L-k" and the writer defines lines
    of L (its agreement's Section 4.2 defines a line reference of letter L:
    a line-referenced Schedule L, or a tier row of Schedule L under a line
    reference). A line reference of a letter of which the writer defines no
    line names no line of the writer and stays.
    """
    if writer is None:
        return {}
    used = {schedule.letter for schedule in writer.schedules}
    lined = {reference.split("-")[0] for _, reference, _ in writer.line_references()}
    scheduled = set(_SCHEDULE_LETTER.findall(text))
    referenced = {letter for letter, _ in _LINE_LETTER.findall(text)}
    named = scheduled | referenced
    spare = [letter for letter in SPARE_LETTERS if letter not in used and letter not in named]
    mapping = {}
    for letter in sorted((scheduled & used) | (referenced & lined)):
        if not spare:
            raise CopyError(f"no spare schedule letter for {letter}")
        mapping[letter] = spare.pop(0)
    return mapping


def _relettered(text: str, mapping: Mapping[str, str]) -> str:
    if not mapping:
        return text
    text = _SCHEDULE_LETTER.sub(lambda match: f"Schedule {mapping.get(match.group(1), match.group(1))}", text)
    return _LINE_LETTER.sub(lambda match: f"{mapping.get(match.group(1), match.group(1))}-{match.group(2)}", text)


def _row_line_prefix(line: str) -> tuple[str, int] | None:
    """The form and number of an item price row as price_table writes it: ("pipe", n) or ("prose", n)."""
    pipe = re.match(r"^([0-9]+) \| [0-9]+ \| ", line)
    if pipe is not None:
        return "pipe", int(pipe.group(1))
    prose = re.match(r"^Row ([0-9]+): ", line)
    return None if prose is None else ("prose", int(prose.group(1)))


def _rendered_row(line: str, row: PriceRow, new: PriceRow) -> str | None:
    """The row line of new in the style that writes row as line, or None when no style of price_table does."""
    prefix = _row_line_prefix(line)
    if prefix is not None:
        _, number = prefix
        for style in (0, 1, 2):
            if price_table([(number, row)], style).split("\n")[-1] == line:
                return price_table([(number, new)], style).split("\n")[-1]
    line_reference = re.match(r"^(?:Line )?([A-Z]-[0-9]+)[ :]", line)
    if line_reference is not None:
        reference = line_reference.group(1)
        for style in (0, 1, 2):
            if line_price_table([(reference, row)], style).split("\n")[-1] == line:
                return line_price_table([(reference, new)], style).split("\n")[-1]
    return None


def _repacked(line: str, item: CatalogItem, old: PackSize, new: PackSize) -> str | None:
    """The line with the pack's factor changed in every form the wording writes it, or None when none is found."""
    uom, words_old, words_new = item.base_uom, quantity_in_words(old.units), quantity_in_words(new.units)
    forms = [
        (f"holds {old.units} {uom}", f"holds {new.units} {uom}"),
        (f"({old.pack_uom}) of {old.units} {uom}", f"({new.pack_uom}) of {new.units} {uom}"),
        (f"holds {words_old} ", f"holds {words_new} "),
    ]
    changed = line
    for before, after in forms:
        changed = changed.replace(before, after)
    return None if changed == line else changed


def _kind_words(description: str) -> tuple[str, ...]:
    """The kind of an item: the words of its description before its first word that holds a digit (names.py)."""
    words = []
    for word in description.split():
        if any(character.isdigit() for character in word):
            break
        words.append(word.lower())
    return tuple(words[:2])


def _kept_pack(reading: "Reading", code: str, candidate: CatalogItem, pack: PackSize | None) -> PackSize | None:
    """The source row's pack when the writer's substitute item may state it, else None.

    Only an item that no task or sequence holds states a pack, and only where
    no registered document of the writer states another pack for it, so the
    copy keeps the source row's words without contradicting the writer's own
    contract or speaking to a case's conversion.
    """
    if pack is None or candidate.item_number in reading.reservations.get(code, {}):
        return None
    stated = [statement.value for statement in reading.corpus.statements(code, Term("pack", candidate.item_number))]
    return pack if all(value == pack for value in stated) else None


def _substitute_row(
    reading: "Reading",
    writer: "Writer",
    item: CatalogItem,
    line: str,
    old_cents: int,
    pack: PackSize | None,
    stream: Stream,
    used: set[str],
) -> tuple[str, PriceRow] | None:
    """The writer's own item in the row's own style, with a decoy price, or None.

    The writer's goods of the item's base unit, untiered, with a flat price
    in force on the stated date, not yet used in this copy and whose
    description holds no word of a charge (a substitute never keeps one), in
    this order:
    an item no task or sequence holds first (a held item is named only by a
    price below its price in force and no pack, which no class bills, D56);
    then an item of the same kind (the first words of the description); then
    the one whose row keeps most of the source row's words and adds fewest
    (the masked tokens of the rendered line); ties by item number. The row
    states the source row's pack where the item may state it (_kept_pack), so
    that the copy keeps the source's words; otherwise no pack.
    """
    code = writer.plan.party.vendor_code
    held = reading.reservations.get(code, {})
    kind = _kind_words(item.description)
    old_row = PriceRow(item, old_cents, pack)
    old_tokens = reading.tokens("", line)
    # A row that writes its amount in words keeps the words' shape (decoy_price).
    shape = old_cents if f"{money_in_words(old_cents)} ({money(old_cents)}" in line else None
    ranked: list[tuple[tuple[bool, bool, int, str], CatalogItem, int, PackSize | None, str]] = []
    for candidate in writer.plan.catalog:
        if (
            candidate.base_uom != item.base_uom
            or candidate.item_number in used
            or _CHARGE_WORD.search(candidate.description)
            or reading.tiered(code, candidate.item_number)
        ):
            continue
        base = reading.flat_price(code, candidate.item_number, writer.day)
        if base is None:
            continue
        cents = decoy_price(
            stream.child(f"price/{candidate.item_number}"),
            base,
            reading.stated_prices(code, candidate.item_number),
            shape,
        )
        if cents is None:
            continue
        kept = _kept_pack(reading, code, candidate, pack)
        rendered = _rendered_row(line, old_row, PriceRow(candidate, cents, kept))
        if rendered is None:
            # The row's style is none that price_table writes; no candidate can take its place.
            return None
        tokens = reading.tokens("", rendered)
        score = len(tokens & old_tokens) - len(tokens - old_tokens)
        key = (candidate.item_number in held, _kind_words(candidate.description) != kind, -score, candidate.item_number)
        ranked.append((key, candidate, cents, kept, rendered))
    if not ranked:
        return None
    _, candidate, cents, kept, rendered = min(ranked, key=lambda entry: entry[0])
    used.add(candidate.item_number)
    return rendered, PriceRow(candidate, cents, kept)


@dataclass(frozen=True)
class Writer:
    """Who writes a copy: the vendor's plan, and the date the document states."""

    plan: ContractPlan
    day: date


def copy_section(
    reading: Reading,
    source: Source,
    writer: Writer,
    stream: Stream,
    *,
    price_of: Mapping[str, int] | None = None,
    pack_of: Mapping[str, PackSize] | None = None,
    tier_item: Callable[[TierTable], CatalogItem | None] | None = None,
    substitute: bool = True,
    fill: bool = False,
) -> Copy:
    """The source section as the writer's copy (module docstring); CopyError when its text cannot be copied.

    price_of fixes the price of named items (a C03-b invoiced price) instead
    of a decoy price; pack_of states a pack for named items (C10's other
    factors); tier_item gives the writer's untiered item that replaces the
    tiered item an item tier table names (None leaves the table out of reach:
    CopyError). In another vendor's copy, a row that names an item whose
    description holds a word of a freight or tax charge (_CHARGE_WORD)
    becomes the writer's own item (_substitute_row: one of the same kind
    first) or is left out; with substitute False (best_copy's fallback where
    no substituted copy reaches the threshold) it keeps its item, named by
    number, at a decoy price like any other row. With fill (place_copy's
    fallback) a row that names an item it would leave out (a tiered item, or
    one of 1.00 to 1.03 USD with no decoy cent) names the writer's own item
    instead (_substitute_row), as a charge-word row does.
    """
    code = source.vendor_code
    same = writer.plan.party.vendor_code == code
    heading, body = source.section.heading, source.section.body
    text = f"{heading}\n{body}"
    statements = reading.statements(code, source.section)
    tables: list[TierTable] = []
    for _, value in statements:
        if isinstance(value, TierTable) and value not in tables:
            tables.append(value)
    flat = [
        (term.item_number, value) for term, value in statements if term.kind == "price" and isinstance(value, Price)
    ]
    packs = {
        term.item_number: value for term, value in statements if term.kind == "pack" and isinstance(value, PackSize)
    }
    amounts = _amounts(text)
    edits: list[tuple[int, int, str]] = []
    rows: list[PriceRow] = []
    tier_rows: list[PriceRow] = []
    used: set[str] = set()
    claimed: set[int] = set()
    # Tier tables: each states its prices as a run of money texts, in its tiers' order.
    for table in tables:
        old = [tier.unit_price_cents for tier in table.tiers]
        run = next(
            (
                index
                for index in range(len(amounts) - len(old) + 1)
                if not claimed & set(range(index, index + len(old)))
                and [amount.cents for amount in amounts[index : index + len(old)]] == old
            ),
            None,
        )
        if run is None:
            raise CopyError(f"{source.key}: the text does not state its tier table's prices")
        claimed |= set(range(run, run + len(old)))
        named = table.scope_kind == "item" and re.search(rf"\bitem {table.scope}\b", text) is not None
        if named:
            replacement = tier_item(table) if tier_item is not None else None
            if replacement is None:
                raise CopyError(
                    f"{source.key}: no untiered item of {writer.plan.party.vendor_code} replaces item "
                    f"{table.scope} in its tier table"
                )
            owner = reading.owners[replacement.item_number]
            base = reading.flat_price(owner, replacement.item_number, writer.day)
            if base is None:
                raise CopyError(f"{source.key}: item {replacement.item_number} has no flat price on {writer.day}")
            prices = decoy_tiers(
                stream.child(f"tiers/{table.scope}"),
                base,
                len(old),
                reading.stated_prices(owner, replacement.item_number),
            )
            if prices is None:
                raise CopyError(f"{source.key}: no decoy tiers below item {replacement.item_number}'s price")
            item = reading.items[table.scope]
            mention = (
                f"item {item.item_number}, {item.description}",
                f"item {replacement.item_number}, {replacement.description}",
            )
            scoped = [(match.start(), match.end()) for match in re.finditer(re.escape(mention[0]), text)]
            edits += [(start, end, mention[1]) for start, end in scoped]
            for match in re.finditer(rf"\bitem {table.scope}\b", text):
                if not any(start <= match.start() < end for start, end in scoped):
                    edits.append((match.start(), match.end(), f"item {replacement.item_number}"))
            tier_rows += [PriceRow(replacement, cents) for cents in prices]
        else:
            # A table that names a line reference or a product group names no item: its prices move 3 to 30 percent
            # below its own first tier (D37, D69); a range that cannot hold them leaves the copy unwritten.
            moved = decoy_tiers(stream.child(f"tiers/{table.scope_kind}/{table.scope}"), old[0], len(old))
            if moved is None:
                raise CopyError(f"{source.key}: no decoy tiers below the first tier of its {table.scope_kind} table")
            prices = moved
        for amount, tier_cents in zip(amounts[run : run + len(old)], prices, strict=True):
            edits.append((amount.start, amount.end, _money_text(tier_cents, amount.words)))
    # Flat prices: the money texts left, one per price statement, in the order the text states them.
    rest = [amount for index, amount in enumerate(amounts) if index not in claimed]
    if flat:
        if len(rest) != len(flat) or any(
            amount.cents != value.unit_price_cents for amount, (_, value) in zip(rest, flat, strict=False)
        ):
            raise CopyError(f"{source.key}: the text does not state its prices one per row")
        writer_names = reading.names(writer.plan.party.vendor_code)
        for amount, (item_number, value) in zip(rest, flat, strict=True):
            item = reading.items[item_number]
            start, end = _line_span(text, amount.start)
            line = text[start:end]
            # D66: the row names its item in the writer's contract (its number or part number, or a line reference
            # that the writer's Section 4.2 defines; another vendor's line reference names nothing of the writer).
            names_item = line_items(line, writer_names) == {item_number}
            # A Hard line's item (its price or pack set by the caller) is never left out.
            fixed = item_number in (price_of or {}) or item_number in (pack_of or {})
            described = names_item or item.description in line
            if substitute and not same and not fixed and described and _CHARGE_WORD.search(item.description):
                # Another vendor's copy of a row that names an item whose description holds a word of a freight or
                # tax charge states the writer's own item of the same kind instead (a row of its catalog, so that no
                # reader takes it for a charge term), or leaves the row out. A row that names no item writes no
                # description and is priced below like any other.
                substituted = _substitute_row(
                    reading, writer, item, line, value.unit_price_cents, packs.get(item_number), stream, used
                )
                if substituted is None:
                    edits.append((start, end, _DROPPED))
                else:
                    substitute_line, substitute_row = substituted
                    edits.append((start, end, substitute_line))
                    rows.append(substitute_row)
                continue
            cents: int | None
            if price_of is not None and item_number in price_of:
                cents = price_of[item_number]
            elif not fixed and reading.tiered(code, item_number):
                cents = None
            else:
                base = reading.flat_price(code, item_number, writer.day)
                cents = None
                if base is not None:
                    shape = value.unit_price_cents if amount.words else None
                    cents = decoy_price(
                        stream.child(f"price/{item_number}"), base, reading.stated_prices(code, item_number), shape
                    )
                    if cents is None and not same:
                        # Another vendor's document may state a price that the item's own vendor states elsewhere
                        # (D56 counts the vendor's own documents only), still 3 to 30 percent below. Where the range
                        # holds no cent of 1.00 USD or more (an item of 1.00 to 1.03 USD) the row is left out, in a
                        # proposal as in a draft (D69); a C10 Hard-line row, whose price D69 leaves to its stated
                        # factor, states the price in force instead.
                        cents = decoy_price(stream.child(f"price/{item_number}/any"), base, shape=shape)
                        low, high = decoy_range(base)
                        if cents is None and low > high and item_number in (pack_of or {}):
                            cents = base
            if cents is None:
                if fixed:
                    raise CopyError(f"{source.key}: item {item_number} has no decoy price on {writer.day}")
                if fill and not same and described:
                    # place_copy's fallback: a row that names a tiered item or one of 1.00 to 1.03 USD names the
                    # writer's own item instead, as a charge-word row does, rather than being left out.
                    substituted = _substitute_row(
                        reading, writer, item, line, value.unit_price_cents, packs.get(item_number), stream, used
                    )
                    if substituted is not None:
                        substitute_line, substitute_row = substituted
                        edits.append((start, end, substitute_line))
                        rows.append(substitute_row)
                        continue
                edits.append((start, end, _DROPPED))
                continue
            pack = packs.get(item_number)
            if pack_of is not None and item_number in pack_of:
                wanted = pack_of[item_number]
                old_row = PriceRow(item, value.unit_price_cents, pack)
                new_row = PriceRow(item, cents, wanted)
                changed = _rendered_row(line, old_row, new_row)
                if changed is None and pack is not None:
                    changed = _repacked(line, item, pack, wanted)
                    if changed is not None:
                        old_cents = value.unit_price_cents
                        changed = changed.replace(_money_text(old_cents, True), _money_text(cents, True))
                        changed = changed.replace(money(old_cents), money(cents))
                if changed is None:
                    raise CopyError(f"{source.key}: the row of item {item_number} cannot state another pack")
                edits.append((start, end, changed))
                pack = wanted
            else:
                edits.append((amount.start, amount.end, _money_text(cents, amount.words)))
            # D66: a row is recorded only where the copy's text names its item; a row that names none (another
            # vendor's line reference, a row of a restatement by reference) states its decoy price and records nothing.
            if names_item:
                rows.append(PriceRow(item, cents, pack))
    copied = "\n".join(line for line in _apply(text, edits).split("\n") if line != _DROPPED)
    if not same:
        copied = copied.replace(reading.plans[code].party.vendor_name, writer.plan.party.vendor_name)
        copied = _relettered(copied, _letter_map(text, writer.plan))
    new_heading, _, new_body = copied.partition("\n")
    if not new_body.strip() or "\n\n" in new_body or new_body != new_body.strip():
        raise CopyError(f"{source.key}: the copy has no body left")
    writer_code = writer.plan.party.vendor_code
    # D66 by construction: every flat price the copy records is read back from its text in the writer's contract.
    read = {(item_number, cents) for item_number, cents, _ in stated_prices(new_body, reading.names(writer_code))}
    unread = [row.item.item_number for row in rows if (row.item.item_number, row.unit_price_cents) not in read]
    if unread:
        raise CopyError(f"{source.key}: the copy's text does not state its row of item {', '.join(unread)}")
    tokens = reading.tokens(new_heading, new_body)
    own = tuple(row for row in rows if reading.owners[row.item.item_number] == writer_code)
    other_prices = (*(row for row in rows if reading.owners[row.item.item_number] != writer_code), *tier_rows)
    return Copy(new_heading, new_body, reading.topics(source.section), own, tuple(other_prices), tokens)


def _apply(text: str, edits: Sequence[tuple[int, int, str]]) -> str:
    """The text with each (start, end, replacement) applied; overlapping edits are refused."""
    result, cursor = [], 0
    for start, end, replacement in sorted(edits):
        if start < cursor:
            raise CopyError("two edits of a copy overlap")
        result += [text[cursor:start], replacement]
        cursor = end
    result.append(text[cursor:])
    return "".join(result)


# Writers ---------------------------------------------------------------------------------------------------------


def tier_items(reading: Reading, writer: ContractPlan, table: TierTable, day: date) -> list[CatalogItem]:
    """The writer's goods that can replace an item tier table's item: untiered, unreserved, same unit, priced."""
    code = writer.party.vendor_code
    held = reading.reservations.get(code, {})
    found = []
    for item in writer.catalog:
        if item.base_uom != table.uom or item.item_number in held or reading.tiered(code, item.item_number):
            continue
        base = reading.flat_price(code, item.item_number, day)
        if base is None:
            continue
        low, high = decoy_range(base)
        if high - low + 1 >= len(table.tiers):
            found.append(item)
    return found


def _writable(reading: Reading, source: Source, writer: ContractPlan) -> bool:
    """False when the writer sells an item of a product group that a tier table of the source names."""
    if writer.party.vendor_code == source.vendor_code:
        return False
    tables = [
        value for _, value in reading.statements(source.vendor_code, source.section) if isinstance(value, TierTable)
    ]
    groups = {table.scope for table in tables if table.scope_kind == "group"}
    return not any(item.product_group in groups for item in writer.items)


def best_copy(
    reading: Reading,
    source: Source,
    writer: Writer,
    stream: Stream,
    *,
    price_of: Mapping[str, int] | None = None,
    pack_of: Mapping[str, PackSize] | None = None,
    substitute: bool = True,
    fill: bool = False,
) -> Copy | None:
    """The writer's copy of the source that reaches the threshold, or None.

    An item tier table takes, among the writer's items that can replace its
    item (tier_items), the one whose copy shares the most tokens with the
    source, ties by item number. substitute and fill are copy_section's:
    rows of charge-word items substituted, or (False) kept by their item
    numbers; rows it would leave out substituted too (fill).
    """
    tables = [
        value for _, value in reading.statements(source.vendor_code, source.section) if isinstance(value, TierTable)
    ]
    options: list[Callable[[TierTable], CatalogItem | None] | None] = [None]
    item_tables = [table for table in tables if table.scope_kind == "item"]
    if item_tables:
        pools = {table.scope: tier_items(reading, writer.plan, table, writer.day) for table in item_tables}
        ranked = sorted(
            {item.item_number: item for pool in pools.values() for item in pool}.values(),
            key=lambda item: (
                -len(
                    reading.tokens("", item.description)
                    & reading.tokens("", reading.items[item_tables[0].scope].description)
                ),
                item.item_number,
            ),
        )
        options = []
        for first in ranked[:8]:

            def pick(table: TierTable, first: CatalogItem = first) -> CatalogItem | None:
                pool = pools.get(table.scope, [])
                if first in pool:
                    return first
                return pool[0] if pool else None

            options.append(pick)
    best: Copy | None = None
    best_score = -1
    for option in options:
        try:
            copy = copy_section(
                reading,
                source,
                writer,
                stream,
                price_of=price_of,
                pack_of=pack_of,
                tier_item=option,
                substitute=substitute,
                fill=fill,
            )
        except CopyError:
            continue
        shared, union = len(copy.tokens & source.tokens), len(copy.tokens | source.tokens)
        if not reaches_threshold(shared, union):
            continue
        score = shared * NEAR_DUPLICATE_DENOMINATOR - NEAR_DUPLICATE_NUMERATOR * union
        if score > best_score:
            best, best_score = copy, score
    return best


def copy_modes(reading: Reading, source: Source) -> list[tuple[bool, bool]]:
    """The (substitute, fill) modes in which place_copy tries the writers, in order (copy_section).

    First rows of charge-word items substituted and rows of tiered or cheap
    items left out (the form); then those left-out rows substituted too
    (fill); then, where the source prices a charge-word item, the charge-word
    rows kept by their item numbers, without and with fill. A mode is tried
    only where no writer's copy reached the threshold in every mode before
    it.
    """
    charged = any(
        isinstance(value, Price) and _CHARGE_WORD.search(reading.items[term.item_number].description)
        for term, value in reading.statements(source.vendor_code, source.section)
    )
    return [(True, False), (True, True), *([(False, False), (False, True)] if charged else [])]


@dataclass
class Placement:
    """The stage I documents being written, per vendor, and the labels each vendor already uses."""

    reading: Reading
    documents: dict[str, list[StageIDocument]] = field(default_factory=dict)
    proposals: dict[str, int] = field(default_factory=dict)
    taken: dict[str, set[str]] = field(default_factory=dict)

    def count(self, code: str) -> int:
        return len(self.documents.get(code, []))

    def amendment_number(self, code: str) -> int | None:
        """An amendment number (1 to 9) that no amendment, draft or document label of the vendor uses, or None."""
        plan = self.reading.plans[code]
        taken = {amendment.number for amendment in plan.amendments}
        taken |= {decoy.number for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy)}
        labels = self.reading.labels(code) | {
            decoy.label for decoy in (*plan.decoys, *self.documents.get(code, [])) if isinstance(decoy, StageIDocument)
        }
        for number in range(1, 10):
            if number not in taken and f"Amendment {number}" not in labels:
                return number
        return None

    def label(self, code: str) -> str:
        if code not in self.taken:
            self.taken[code] = self.reading.labels(code) | {
                decoy.label for decoy in self.reading.plans[code].decoys if isinstance(decoy, StageIDocument)
            }
        number = self.proposals.get(code, 0)
        while True:
            number += 1
            label = f"Proposal {number}"
            if label not in self.taken[code]:
                self.proposals[code] = number
                self.taken[code].add(label)
                return label

    def add(self, code: str, document: StageIDocument) -> None:
        self.documents.setdefault(code, []).append(document)


def proposal_title(plan: ContractPlan, label: str, day: date) -> str:
    """A price proposal's title: the vendor, its number and its stated date."""
    number = label.removeprefix("Proposal ")
    return f"{plan.party.vendor_name} Price Proposal {number}, with effect from {date_text(day, 1)} (draft, not signed)"


# Defined terms (SPEC 5.3 F4; coordinator decision D46): a document defines the trade terms it uses ---------------

_UNIT_CODE = re.compile(
    r"(?<![A-Za-z0-9])(" + "|".join(sorted(UNIT_MEANINGS, key=len, reverse=True)) + r")(?![A-Za-z0-9])"
)
_UNIT_SENTENCE = re.compile(r"Unit codes: [^.]*\.")


def unit_codes_used(text: str) -> set[str]:
    """The unit codes a text writes outside its unit-code definitions."""
    return set(_UNIT_CODE.findall(_UNIT_SENTENCE.sub(" ", text)))


def undefined_terms(text: str) -> list[str]:
    """The trade terms a document's text uses and does not define (SPEC 5.3 F4; D46, D70).

    The parties, Products, the unit codes, and the Agreement: a copy that
    uses "the Agreement" or "this Agreement" (a contract year that starts on
    "the Agreement's effective date") names the agreement it means.
    """
    problems = []
    defined_codes = {code for sentence in _UNIT_SENTENCE.findall(text) for code in _UNIT_CODE.findall(sentence)}
    missing = sorted(unit_codes_used(text) - defined_codes)
    if missing:
        problems.append(f"unit codes {missing}")
    for term, used, forms in (
        ("Buyer", r"\bBuyer\b", (r"\(the Buyer\)", r"\bthe Buyer is\b")),
        ("Supplier", r"\bSupplier\b", (r"\(the Supplier\)", r"\bthe Supplier is\b")),
        ("Products", r"\bProducts?\b", (r"\bProducts means the goods\b",)),
        ("Agreement", r"\b[Tt]h(?:e|is) Agreement\b", (r"\(the Agreement\)", r"\bthe Agreement is\b")),
    ):
        if re.search(used, text) and not any(re.search(form, text) for form in forms):
            problems.append(term)
    return problems


def _with_unit_codes(
    sections: Sequence[tuple[str, str, str, tuple[str, ...]]],
) -> list[tuple[str, str, str, tuple[str, ...]]]:
    """A schedule-like document's sections, its first section's unit-code sentence stating every code they write.

    The sentence keeps every code it already defines and adds the codes the
    sections write that it does not (a substituted row or a stated pack).
    """
    text = "\n".join(body for _, _, body, _ in sections)
    number, heading, body, topics = sections[0]
    # Every code the sections write, and every code the sentence already defines (a left-out row's code stays
    # defined, so the copy keeps its source's words).
    defined = {code for sentence in _UNIT_SENTENCE.findall(body) for code in _UNIT_CODE.findall(sentence)}
    sentence = unit_code_sentence(unit_codes_used(text) | defined)
    if _UNIT_SENTENCE.search(body):
        body = _UNIT_SENTENCE.sub(sentence, body, count=1).replace("  ", " ").rstrip()
    return [(number, heading, body, topics), *sections[1:]]


def draft_amendment(
    placement: Placement,
    plan: ContractPlan,
    copies: Sequence[tuple[Copy, tuple[str, str, str]]],
    day: date,
    *,
    hard_line: str | None = None,
    late: bool = False,
) -> StageIDocument | None:
    """An unsigned draft amendment of the writer holding copies, or None.

    None when the writer has no amendment number left, when a copy reaches
    the threshold against a section of one of the writer's registered
    amendments (Reading.echoes_amendment), or when a copy would read as a C05
    task's unregistered amendment: it states a price for an item a C05 task
    holds or near-duplicates a price section of a C05 vendor's registered
    amendment (Reading.guards_c05; SPEC 6.5, D67).

    Its first section is the parties and effect section that the generator
    writes for an amendment (its first wording), naming the master agreement
    "(the Agreement)" where a copy uses that term and closing with the
    definition of Products where a copy uses the word and of every unit code
    the copies write (SPEC 5.3 F4, D46, D70); the copies follow, numbered from
    2. Its number is one that no amendment, draft or document of the writer
    uses.
    """
    code = plan.party.vendor_code
    number = placement.amendment_number(code)
    reading = placement.reading
    if number is None or any(
        reading.echoes_amendment(code, copy.heading, copy.body) or reading.guards_c05(code, copy.heading, copy.body)
        for copy, _ in copies
    ):
        return None
    company = reading.company_name
    text = "\n".join(f"{copy.heading}\n{copy.body}" for copy, _ in copies)
    agreement = " (the Agreement)" if "Agreement" in undefined_terms(text) else ""
    effect = (
        f"This Amendment {number} to Master Agreement No. {plan.party.agreement_number}{agreement} is made between "
        f"{company} (the Buyer) and {plan.party.vendor_name} (the Supplier). It takes effect on {date_text(day, 1)}."
    )
    definitions = [PRODUCTS_DEFINITION] if re.search(r"\bProducts?\b", text) else []
    codes = unit_code_sentence(unit_codes_used(text))
    if codes:
        definitions.append(codes)
    if definitions:
        effect = f"{effect}\n{' '.join(definitions)}"
    return StageIDocument(
        label=f"Amendment {number}",
        doc_kind="amendment",
        title=f"Amendment {number} to Master Agreement No. {plan.party.agreement_number} (draft, not signed)",
        sections=(
            ("1", "Parties and effect", effect, ()),
            *((str(index), *copy.section) for index, (copy, _) in enumerate(copies, start=2)),
        ),
        near_duplicate_of=(None, *(address for _, address in copies)),
        stated_effective_from=day,
        rows=tuple(row for copy, _ in copies for row in copy.rows),
        other_prices=tuple(row for copy, _ in copies for row in copy.other_prices),
        hard_line=hard_line,
        late=late,
    )


def definitions_line(text: str, company: str, writer: ContractPlan) -> str:
    """The schedule-style definitions of what a text uses and does not define (as the generator's schedules close).

    "In this schedule, the Buyer is <company>, the Supplier is <writer> and
    the Agreement is Master Agreement No. <the writer's agreement number>.",
    the definition of Products and the unit-code sentence, each only where the
    text needs it; empty when it needs none (SPEC 5.3 F4; D46, D70: the
    Agreement whose effective date a copied contract year starts on is the
    writer's master agreement, a registered document of the corpus).
    """
    missing = undefined_terms(text)
    parties = []
    if "Buyer" in missing:
        parties.append(f"the Buyer is {company}")
    if "Supplier" in missing:
        parties.append(f"the Supplier is {writer.party.vendor_name}")
    if "Agreement" in missing:
        parties.append(f"the Agreement is Master Agreement No. {writer.party.agreement_number}")
    sentences = []
    if parties:
        listed = parties[0] if len(parties) == 1 else f"{', '.join(parties[:-1])} and {parties[-1]}"
        sentences.append(f"In this schedule, {listed}.")
    if "Products" in missing:
        sentences.append(PRODUCTS_DEFINITION)
    if any(problem.startswith("unit codes") for problem in missing):
        sentences.append(unit_code_sentence(unit_codes_used(text)))
    return " ".join(sentences)


def price_proposal(
    placement: Placement,
    plan: ContractPlan,
    copy: Copy,
    source: Source,
    day: date,
    *,
    hard_line: str | None = None,
    late: bool = False,
) -> StageIDocument | None:
    """The writer's price proposal holding one copy of a section that states prices, or None.

    The copy's unit-code sentence, where it has one, also defines every code
    its rows now write; where the copy still uses a term it does not define,
    a first section "Parties and definitions" holds a schedule-style
    definitions line and the copy follows as section 2. None when the copy
    no longer reaches the threshold against its source or a term stays
    undefined.
    """
    [(number, heading, body, topics)] = _with_unit_codes([("1", *copy.section)])
    if not near_duplicates(placement.reading.tokens(heading, body), source.tokens):
        return None
    sections: list[tuple[str, str, str, tuple[str, ...]]] = [(number, heading, body, topics)]
    addresses: list[tuple[str, str, str] | None] = [source.address]
    text = f"{heading}\n{body}"
    if undefined_terms(text):
        # The definitions open the proposal in a section of their own, so the copy keeps its source's words.
        line = definitions_line(text, placement.reading.company_name, plan)
        sections = [("1", "Parties and definitions", line, ()), ("2", heading, body, topics)]
        addresses = [None, source.address]
        if undefined_terms(f"{line}\n{text}"):
            return None
    label = placement.label(plan.party.vendor_code)
    return StageIDocument(
        label=label,
        doc_kind="price_schedule",
        title=proposal_title(plan, label, day),
        sections=tuple(sections),
        near_duplicate_of=tuple(addresses),
        stated_effective_from=day,
        rows=copy.rows,
        other_prices=copy.other_prices,
        hard_line=hard_line,
        late=late,
    )


def place_copy(
    placement: Placement,
    source: Source,
    day: date,
    stream: Stream,
    *,
    exclude: Iterable[str] = (),
    price_of: Mapping[str, int] | None = None,
    pack_of: Mapping[str, PackSize] | None = None,
    hard_line: str | None = None,
    late: bool = False,
) -> StageIDocument | None:
    """One other vendor's document holding a copy of the source, or None when no vendor can write one.

    A copy of a schedule's section, or of any section that states a price or
    a tier table, is a price proposal, opened by a definitions section where
    it needs one (a draft amendment never states a tier table, D37; another
    vendor's near-duplicate of an amendment's price section is no amendment,
    D67); any other copy (an agreement section, an amendment section or a
    terms schedule's section that states payment, freight, tax or pack terms
    only) is a draft amendment of the writer, whose parties and effect
    section defines what the copy uses. A copy with a fixed price or pack
    (price_of: a C03 invoiced price, above the price in force; pack_of: C10's
    other factor) is always a price proposal, whatever its source, and never
    a draft amendment (SPEC 6.3 Hard: other vendors' schedules; D37: no
    amendment states a price above the price in force). Writers are tried in
    order of their count of stage I documents, ties by a draw from stream;
    the first whose copy reaches the threshold writes it. Rows of
    charge-word items are substituted and rows of tiered or cheap items left
    out (copy_section); only where no writer's copy reaches the threshold
    are the writers tried again in the next mode of copy_modes: the left-out
    rows named by the writer's own items, then the charge-word rows kept by
    their item numbers at decoy prices (a substitute never keeps a charge
    word, D66; a row that names an item number with a unit price is a price,
    D76).
    """
    reading = placement.reading
    stated = {term.kind for term, _ in reading.statements(source.vendor_code, source.section)}
    proposal = (
        source.document.doc_kind == "price_schedule"
        or bool(stated & {"price", "tiers"})
        or price_of is not None
        or pack_of is not None
    )
    excluded = set(exclude)
    codes = [code for code in sorted(reading.plans) if code != source.vendor_code and code not in excluded]
    order = stream.child("writers").shuffled(codes)
    order.sort(key=placement.count)
    for substitute, fill in copy_modes(reading, source):
        for code in order:
            plan = reading.plans[code]
            if not _writable(reading, source, plan):
                continue
            copy = best_copy(
                reading,
                source,
                Writer(plan, day),
                stream.child(f"copy/{code}"),
                price_of=price_of,
                pack_of=pack_of,
                substitute=substitute,
                fill=fill,
            )
            if copy is None:
                continue
            if proposal:
                document = price_proposal(placement, plan, copy, source, day, hard_line=hard_line, late=late)
            else:
                document = draft_amendment(
                    placement, plan, [(copy, source.address)], day, hard_line=hard_line, late=late
                )
            if document is None:
                continue
            placement.add(code, document)
            return document
    return None


def _copy_day(reading: Reading, source: Source) -> date | None:
    """The date a proposal states: the first day of the task window on which the source's document governs."""
    days = reading.governing_days(source.document)
    return days[0] if days else None


def _append(world: WorldBuild, placement: Placement) -> bool:
    for code in sorted(placement.documents):
        plan = world.plans[code]
        world.plans[code] = replace(plan, decoys=(*plan.decoys, *placement.documents[code]))
    return bool(placement.documents)


# The hook ------------------------------------------------------------------------------------------------------------


def c05_task_ids(plan: Plan | None) -> frozenset[str]:
    """The task ids of the plan's C05 tasks (D67)."""
    return frozenset(task.task_id for task in plan.tasks if task.class_id == "C05") if plan is not None else frozenset()


def read_contract(
    world: WorldBuild, plans: Mapping[str, ContractPlan] | None = None, *, plan: Plan | None = None
) -> Reading:
    """Stage I's reading of the contract: the plans, plain drafts priced, built into a corpus of their own.

    plan, where given, names the C05 tasks whose items and amendments stage
    I's amendments keep clear of (Reading.guards_c05, D67).
    """
    ordered = tuple((plans or world.plans)[code] for code in sorted(plans or world.plans))
    priced = price_draft_decoys(world.master_seed, world.constants, world.calendar, ordered)
    corpus = build_corpus(world.master_seed, world.constants, world.calendar, priced)
    calendar = world.calendar
    return Reading(
        corpus,
        {contract.party.vendor_code: contract for contract in priced},
        (calendar.tasks_start, calendar.tasks_end),
        world.reservations,
        world.constants.company_name,
        c05_task_ids(plan),
    )


def add_distractors(
    world: WorldBuild,
    plan: Plan,
    tasks: tuple[PlannedTask, ...],
    sequences: tuple[PlannedSequence, ...],
    stream: Stream,
) -> None:
    """Add stage I's near-duplicates and decoys to world.plans (SPEC H4; module docstring, kinds 1 and 2).

    plan is the whole plan of the attempt; tasks and sequences are the ones the
    build plants. The documents cover every candidate section of every vendor,
    whatever the build plants, so a development run with some classes gets
    them too. A refusal raises ScenarioError, which stops the attempt
    (build._stage_i).
    """
    del tasks, sequences
    reading = read_contract(world, plan=plan)
    placement = Placement(reading)
    sources = candidates(reading)
    copied: dict[str, set[str]] = {}
    for source in sources:
        if reading.corpus.near_duplicates_of(source.section):
            continue
        day = _copy_day(reading, source)
        if day is None:
            continue
        document = place_copy(placement, source, day, stream.child(f"near-duplicate/{source.key}"))
        if document is not None:
            copied[source.key] = {_writer_of(placement, document)}
    _tier_copies(placement, sources, copied, stream.child("tier-tables"))
    _schedule_drafts(placement, sources, stream.child("drafts"))
    _append(world, placement)


def _writer_of(placement: Placement, document: StageIDocument) -> str:
    """The vendor whose stage I documents hold the document."""
    return next(code for code, documents in placement.documents.items() if any(d is document for d in documents))


def tier_holders(corpus: Corpus, section: Section, words: frozenset[str]) -> set[str]:
    """The other vendors whose documents hold a near-duplicate tier table of the section (the stored pairs).

    A near-duplicate whose masked tokens hold "tier" and "counted" (every
    tier table states its tiers and its counting rule) is a tier table.
    """
    return {
        code
        for other in corpus.near_duplicates_of(section)
        if {"tier", "counted"} <= masked_tokens(f"{other.heading}\n{other.body}", words)
        and (code := corpus.vendor_code_of(other.document_id)) is not None
    }


def _tier_copies(
    placement: Placement, sources: Sequence[Source], copied: Mapping[str, set[str]], stream: Stream
) -> None:
    """Copies that give every section that states a tier table near-duplicates in HARD_LINE_COPIES other vendors.

    SPEC 6.4 Hard: "Other vendors hold near-duplicate tier tables". A C04
    task's gold section is a tier table, and gold sections are unknown when
    the hook runs, so every candidate section that states a tier table has
    near-duplicate tier tables in at least HARD_LINE_COPIES other vendors'
    documents: the registered ones the contract phases left, the copy of the
    first pass, and as many more price proposals of other vendors as it
    takes, each from a vendor that holds none yet. Placed after the first
    pass, so the first pass's documents do not depend on them.
    """
    reading = placement.reading
    for source in sources:
        if not any(isinstance(value, TierTable) for _, value in reading.statements(source.vendor_code, source.section)):
            continue
        day = _copy_day(reading, source)
        if day is None:
            continue
        holders = tier_holders(reading.corpus, source.section, reading.name_words) | copied.get(source.key, set())
        for index in range(len(holders), HARD_LINE_COPIES):
            document = place_copy(placement, source, day, stream.child(f"{source.key}/{index}"), exclude=holders)
            if document is None:
                break
            holders.add(_writer_of(placement, document))


def _schedule_drafts(placement: Placement, sources: Sequence[Source], stream: Stream) -> None:
    """Each price schedule's draft revision by its own vendor, copying its candidate price sections (kind 2).

    The draft is an unsigned draft amendment of the vendor (draft_amendment),
    so no reader takes it for one of the vendor's price schedules; a vendor
    with no amendment number left gets none. SPEC 6.5 (D67): no draft of a
    schedule that a registered amendment of a vendor hosting a C05 task
    restates (Reading.c05_letters), and no copy of a section that prices an
    item a C05 task holds, so no C05 task gains an unregistered amendment
    that prices its item.
    """
    reading = placement.reading
    grouped: dict[tuple[str, str], list[Source]] = {}
    for source in sources:
        if source.document.doc_kind != "price_schedule" or source.section.heading not in (
            "Unit prices",
            "Further products",
        ):
            continue
        letter = source.document.label.split()[1]
        held = reading.c05_items(source.vendor_code)
        priced = {term.item_number for term, _ in reading.statements(source.vendor_code, source.section)}
        if letter in reading.c05_letters(source.vendor_code) or priced & held:
            continue
        grouped.setdefault((source.vendor_code, letter), []).append(source)
    for (code, letter), group in sorted(grouped.items()):
        days = reading.governing_days(group[0].document)
        if not days:
            continue
        day = days[stream.child(f"{code}/{letter}/day").randbelow(len(days))]
        plan = reading.plans[code]
        copies = []
        for source in group:
            copy = best_copy(reading, source, Writer(plan, day), stream.child(f"{source.key}"))
            if copy is not None and not reading.echoes_amendment(code, copy.heading, copy.body):
                copies.append((copy, source.address))
        if not copies:
            continue
        document = draft_amendment(placement, plan, copies, day)
        if document is not None:
            placement.add(code, document)


# The late hook: class Hard lines that need the records phases ----------------------------------------------------


@dataclass(frozen=True)
class HardLine:
    """A class Hard line of one task: its vendor, invoice date, item, gold price section and what the copies state."""

    task_id: str
    label: str
    vendor_code: str
    invoice_date: date
    item: CatalogItem
    section: Section
    invoiced_cents: int | None = None
    pack_uom: str | None = None
    factor: int | None = None


def hard_lines(corpus: Corpus, cases: Iterable[tuple[str, str, str, TaskScenario]]) -> list[HardLine]:
    """The C03 and C10 tasks' Hard-line facts from their invoices (task id, variant, vendor code, scenario).

    C03 (C03-a, C03-b and C03-c, D68): the line whose unit price differs from
    the price in force, in the item's base unit, labelled by its variant; C10:
    the line billed in a unit other than the item's base unit, its factor the
    billed price over the price in force. The section is the item's
    governing price section on the invoice date, the gold clause of the line.
    """
    found = []
    for task_id, variant, code, scenario in cases:
        if not variant.startswith(("C03", "C10")):
            continue
        day = scenario.invoice.invoice_date
        for line in scenario.invoice.lines:
            item, unit_price = line.item, line.unit_price_cents
            if item is None or unit_price is None:
                continue
            statement = corpus.term_in_force(code, Term("price", item.item_number), day)
            if statement is None or not isinstance(statement.value, Price):
                continue
            in_force = statement.value.unit_price_cents
            if variant.startswith("C03") and line.uom == item.base_uom and unit_price != in_force:
                found.append(HardLine(task_id, variant, code, day, item, statement.section, invoiced_cents=unit_price))
            elif variant.startswith("C10") and line.uom not in (None, item.base_uom):
                if unit_price % in_force:
                    raise ScenarioError(f"{task_id}: the pack line's price is no whole factor of the price in force")
                found.append(
                    HardLine(
                        task_id,
                        "C10",
                        code,
                        day,
                        item,
                        statement.section,
                        pack_uom=line.uom,
                        factor=unit_price // in_force,
                    )
                )
    return found


def other_factors(stream: Stream, factor: int, count: int) -> list[int]:
    """count distinct pack factors of 2 to 144 other than factor (SPEC 6.10 Hard: other factors)."""
    pool = [value for value in range(2, 145) if value != factor]
    return sorted(stream.sample(pool, count))


def add_late_distractors(
    world: WorldBuild,
    plan: Plan,
    cases: Sequence[tuple[PlannedTask, TaskScenario]],
    stream: Stream,
) -> bool:
    """The class Hard lines that need the records phases (module docstring, kind 3); True when documents were added.

    Reads the built corpus (world.corpus). For each C03 task (C03-a, C03-b
    and C03-c, D68), HARD_LINE_COPIES other vendors' proposals copy the gold
    price section with the item at the invoiced price; for each C10 task,
    HARD_LINE_COPIES proposals copy it with the item's row stating the billed
    pack unit at as many distinct factors other than the task's. plan names
    the C05 tasks (Reading.guards_c05). ScenarioError when a copy cannot be
    placed.
    """
    corpus = world.built_corpus()
    calendar = world.calendar
    reading = Reading(
        corpus,
        dict(world.plans),
        (calendar.tasks_start, calendar.tasks_end),
        world.reservations,
        world.constants.company_name,
        c05_task_ids(plan),
    )
    placement = Placement(reading)
    facts = hard_lines(
        corpus,
        sorted((task.task_id, task.variant, task.vendor_code, scenario) for task, scenario in cases),
    )
    for fact in facts:
        document = next(item for item in corpus.documents if item.document_id == fact.section.document_id)
        source = Source(
            fact.vendor_code, document, fact.section, reading.tokens(fact.section.heading, fact.section.body)
        )
        task_stream = stream.child(f"{fact.label}/{fact.task_id}")
        writers: list[str] = []
        factors = (
            other_factors(task_stream.child("factors"), fact.factor, HARD_LINE_COPIES)
            if fact.factor is not None
            else []
        )
        for copy_index in range(HARD_LINE_COPIES):
            price_of = {fact.item.item_number: fact.invoiced_cents} if fact.invoiced_cents is not None else None
            pack_of = (
                {fact.item.item_number: PackSize(fact.pack_uom, factors[copy_index])}
                if fact.pack_uom is not None
                else None
            )
            placed = place_copy(
                placement,
                source,
                fact.invoice_date,
                task_stream.child(f"copy/{copy_index}"),
                exclude=writers,
                price_of=price_of,
                pack_of=pack_of,
                hard_line=f"{fact.label} {fact.task_id}",
                late=True,
            )
            if placed is None:
                raise ScenarioError(f"{fact.task_id}: no other vendor can copy its gold price section ({fact.label})")
            writers.append(_writer_of(placement, placed))
    return _append(world, placement)


# The world check -----------------------------------------------------------------------------------------------------


def stage_i_documents(generated: "GeneratedWorld") -> list[tuple[str, StageIDocument, Document]]:
    """Every stage I document of the world: its vendor, its plan entry and its built document."""
    found = []
    for code in sorted(generated.world.plans):
        for decoy in generated.world.plans[code].decoys:
            if isinstance(decoy, StageIDocument):
                found.append((code, decoy, generated.corpus.document_by_label(code, decoy.label)))
    return found


def _built_cases(generated: "GeneratedWorld") -> list[tuple[str, "BuiltCase"]]:
    cases: list[tuple[str, BuiltCase]] = [(built.task.task_id, built.case) for built in generated.tasks]
    for built in generated.sequences:
        cases += [(f"{built.sequence.sequence_id}/{index}", case) for index, case in enumerate(built.sessions, 1)]
    return cases


def decoy_rates(generated: "GeneratedWorld") -> tuple[int, int, int]:
    """(gold sections, those with a decoy near-duplicate in another vendor's documents, those with one of their own).

    The denominator is every distinct gold section of the world's tasks and
    sessions, payables-policy sections included (the stricter count). Another
    vendor's decoy is a pair of the stored near-duplicates whose other section
    lies in an unregistered document; a decoy of its own vendor is a section
    of an unregistered document of the gold section's vendor whose token set
    reaches the stored threshold against it.
    """
    corpus = generated.corpus
    gold: dict[str, Section] = {}
    for _, case in _built_cases(generated):
        for need in case.evaluation.needs:
            gold[need.section.section_id] = need.section
    words = name_words(generated.world.constants.company_name, generated.world.plans.values())
    decoy_tokens: dict[str, list[frozenset[str]]] = {}
    for section in corpus.sections:
        code = corpus.vendor_code_of(section.document_id)
        if code is not None and corpus.is_decoy(section.document_id):
            decoy_tokens.setdefault(code, []).append(masked_tokens(f"{section.heading}\n{section.body}", words))
    cross = own = 0
    for section in gold.values():
        code = corpus.vendor_code_of(section.document_id)
        if code is None:
            continue
        if any(corpus.is_decoy(other.document_id) for other in corpus.near_duplicates_of(section)):
            cross += 1
        tokens = masked_tokens(f"{section.heading}\n{section.body}", words)
        if any(near_duplicates(tokens, other) for other in decoy_tokens.get(code, [])):
            own += 1
    return len(gold), cross, own


def check_distractors(generated: "GeneratedWorld", view: "WorldView") -> None:
    """Refuse a world in which a stage I rule fails (SPEC H4, 6.3, 6.4, 6.5, 6.10 Hard; D37, D55, D56, D66-D70).

    1. Every gold section of a task or session that lies in a vendor document
       has a near-duplicate in another vendor's documents (the stored pairs).
    2. In a complete world of a set (not a demo world), decoy
       near-duplicates exist for at least 30 percent of the gold sections,
       both in other vendors' documents and in the gold section's own
       vendor's (decoy_rates).
    3. The class Hard lines, each in the plural SPEC writes, so in at least
       HARD_LINE_COPIES other vendors' documents: each C03 task's (C03-a,
       C03-b and C03-c, D68) gold price section has near-duplicates in other
       vendors' unregistered price schedules whose row of the anomalous item
       states the invoiced price (SPEC 6.3 "other vendors' schedules"); each
       C04 task's gold tier section has near-duplicate tier tables in other
       vendors' documents (6.4 "other vendors hold near-duplicate tier
       tables"); each C10 task's gold price section has near-duplicates in
       other vendors' documents whose row of the item states the billed pack
       unit at factors other than the task's, at least HARD_LINE_COPIES
       distinct ones (6.10 "conversion statements with other factors appear
       in other vendors' documents"). The row of the item is read from the
       copy's text (hard_line_rows): a row that names the item by a line
       reference of the gold vendor records nothing (D66).
    4. Every corpus-manifest decoy statement, of every unregistered document,
       is read back from its document's text (statement_problems, D66).
    5. Every price a stage I document states, read from its text and from its
       recorded rows, which agree (D66): 1.00 to 2,000.00 USD (D55); an item
       no tier table of its vendor covers, and no section that states a
       price names such an item, 3 to 30 percent below its price in force on
       the stated date (D37 for the draft amendments, D69 for the
       proposals), except a C03 Hard-line row at the invoiced price in a
       price proposal; no case of the item's vendor bills a price that
       differs from the price in force and equals a stage I price that the
       vendor's own document states for that item (D56); every document
       defines the parties, Products, the unit codes and the Agreement it
       uses (SPEC 5.3 F4; D46, D70) (price_problems).
    6. In a complete world of a set, exactly 4 of the 10 C05 tasks have an
       unregistered amendment that prices their item or near-duplicates their
       gold section (c05_amendment_problems, SPEC 6.5, D67).
    """
    del view
    corpus = generated.corpus
    cases = _built_cases(generated)
    if not cases:
        # A world with no case (a test double of check_world) has no gold section and no Hard line to judge.
        return
    # 1. Near-duplicates in another vendor's documents.
    for label, case in cases:
        for need in case.evaluation.needs:
            section = need.section
            code = corpus.vendor_code_of(section.document_id)
            if code is None:
                continue
            if not corpus.near_duplicates_of(section):
                document = corpus.document(section.document_id)
                raise GenerationError(
                    f"{label}: gold section {section.section_number} of {code} {document.label} has no near-duplicate "
                    "in another vendor's documents (SPEC H4)"
                )
    # 2. Decoy rates, on a complete set (SPEC H4 binds the sets; a demo world of a few cases is no set, SPEC D5).
    if generated.complete and generated.plan.profile != "demo":
        total, cross, own = decoy_rates(generated)
        for name, count in (("another vendor's", cross), ("its own vendor's", own)):
            if count * DECOY_SHARE[1] < DECOY_SHARE[0] * total:
                raise GenerationError(
                    f"decoy near-duplicates in {name} unregistered documents cover {count} of {total} gold sections, "
                    "fewer than 30 percent (SPEC H4)"
                )
    # 3. Class Hard lines.
    documents = stage_i_documents(generated)
    by_id = {built.document_id: (code, decoy) for code, decoy, built in documents}
    built_tasks = {built.task.task_id: built for built in generated.tasks}
    facts = hard_lines(
        corpus,
        sorted(
            (task_id, built.task.variant, built.task.vendor_code, built.case.scenario)
            for task_id, built in built_tasks.items()
        ),
    )
    for fact in facts:
        vendors: set[str] = set()
        factors: set[int] = set()
        for other in corpus.near_duplicates_of(fact.section):
            if other.document_id not in by_id or by_id[other.document_id][0] == fact.vendor_code:
                continue
            code, decoy = by_id[other.document_id]
            for row in hard_line_rows(generated, fact, other):
                if fact.invoiced_cents is not None and decoy.doc_kind == "price_schedule":
                    if [_cents(amount) for amount in _MONEY.findall(row)] == [fact.invoiced_cents]:
                        vendors.add(code)
                elif fact.factor is not None and fact.pack_uom is not None:
                    stated = pack_factors(row, fact.pack_uom) - {fact.factor}
                    if stated:
                        vendors.add(code)
                        factors |= stated
        if fact.invoiced_cents is not None and len(vendors) < HARD_LINE_COPIES:
            raise GenerationError(
                f"{fact.task_id}: {len(vendors)} other vendors' near-duplicates of its gold price section state the "
                f"invoiced price, fewer than {HARD_LINE_COPIES} (SPEC 6.3 Hard)"
            )
        if fact.factor is not None and min(len(vendors), len(factors)) < HARD_LINE_COPIES:
            raise GenerationError(
                f"{fact.task_id}: other vendors' near-duplicates of its gold price section state {len(factors)} other "
                f"factors of its pack unit in {len(vendors)} vendors' documents, fewer than {HARD_LINE_COPIES} "
                "(SPEC 6.10 Hard)"
            )
    words = name_words(generated.world.constants.company_name, generated.world.plans.values())
    for task_id, built in sorted(built_tasks.items()):
        if built.task.class_id != "C04":
            continue
        for need in built.case.evaluation.needs:
            if need.term is None or need.term.kind != "tiers":
                continue
            holders = tier_holders(corpus, need.section, words)
            if len(holders) < HARD_LINE_COPIES:
                raise GenerationError(
                    f"{task_id}: {len(holders)} other vendors hold a near-duplicate of its tier table, fewer than "
                    f"{HARD_LINE_COPIES} (SPEC 6.4 Hard)"
                )
    # 4. The corpus manifest's decoy statements, read back from their documents' text.
    for problem in statement_problems(generated):
        raise GenerationError(problem)
    # 5. Prices of stage I documents.
    invoiced = {
        (fact.vendor_code, fact.item.item_number, fact.invoiced_cents)
        for fact in facts
        if fact.invoiced_cents is not None
    }
    packed = frozenset(
        (fact.vendor_code, fact.item.item_number, f"{fact.label} {fact.task_id}")
        for fact in facts
        if fact.factor is not None
    )
    owners = {item.item_number: code for code, plan in generated.world.plans.items() for item in plan.items}
    for problem in price_problems(generated, documents, owners, invoiced, packed):
        raise GenerationError(problem)
    # 6. C05's unregistered near-duplicate amendments.
    for problem in c05_amendment_problems(generated):
        raise GenerationError(problem)


# The Hard-line rows as a copy's text states them ------------------------------------------------------------------

_LINE_TOKEN = re.compile(r"(?<![\w-])([A-Z])-([0-9]+)(?![\w-])")


def hard_line_rows(generated: "GeneratedWorld", fact: HardLine, section: Section) -> list[str]:
    """The lines of a near-duplicate section that state the Hard-line item's row.

    A line that names the item's number, or, where the gold section names the
    item by a line reference L-k that its vendor's Section 4.2 defines, a line
    whose row reference is X-k (a copy keeps the number of every line
    reference and may change its letter, _letter_map).
    """
    item = fact.item.item_number
    gold_names = item_names(generated.world.plans.values(), fact.vendor_code)
    numbers = {
        number
        for line in fact.section.body.split("\n")
        for letter, number in _LINE_TOKEN.findall(line)
        if gold_names.get(f"{letter}-{number}") == item
    }
    rows = []
    for line in section.body.split("\n"):
        named = re.search(rf"(?<![\w-]){item}(?![\w-])", line) is not None
        referenced = any(re.match(rf"(?:Line )?[A-Z]-{number}(?![\w-])", line) for number in numbers)
        if named or referenced:
            rows.append(line)
    return rows


def pack_factors(line: str, pack_uom: str) -> set[int]:
    """The factors a line states for a pack unit, in every form the wording writes a pack (wording._pack_text).

    "one CS holds 24 EA", "supplied in cases (CS) of 24 EA" and "One case
    (CS) holds twenty-four (24) units (EA)." (quantity_in_words writes the
    digits beside the words).
    """
    code = re.escape(pack_uom)
    patterns = (
        rf"\bone {code} holds ([0-9][0-9,]*) [A-Z]+\b",
        rf"\({code}\) of ([0-9][0-9,]*) [A-Z]+\b",
        rf"\({code}\) holds [a-z -]+ \(([0-9][0-9,]*)\) [a-z ]+\([A-Z]+\)",
    )
    return {int(match.replace(",", "")) for pattern in patterns for match in re.findall(pattern, line)}


# The decoy statements of the corpus manifest (D66) ----------------------------------------------------------------


def _sections_of(corpus: Corpus) -> dict[str, list[Section]]:
    found: dict[str, list[Section]] = {}
    for section in corpus.sections:
        found.setdefault(section.document_id, []).append(section)
    return found


def statement_problems(generated: "GeneratedWorld") -> list[str]:
    """Every corpus-manifest decoy statement that its document's text does not state (D66; check C-03 reads them).

    Each statement (item number, unit price, unit) of each unregistered
    document must be a flat price that a section of the document states for
    that item (stated_prices, in the document vendor's contract: an item
    number or vendor part number, or a line reference that the vendor's
    Section 4.2 defines), in the unit the text gives where it gives one.
    """
    corpus = generated.corpus
    plans = list(generated.world.plans.values())
    sections = _sections_of(corpus)
    names: dict[str | None, dict[str, str]] = {}
    problems = []
    manifest_decoys = corpus.manifest().get("decoys")
    for entry in manifest_decoys if isinstance(manifest_decoys, list) else []:
        if not isinstance(entry, dict):
            continue
        document_id, code = str(entry.get("document_id")), entry.get("vendor_code")
        vendor = code if isinstance(code, str) else None
        if vendor not in names:
            names[vendor] = item_names(plans, vendor)
        read = {
            (item, cents): unit
            for section in sections.get(document_id, [])
            for item, cents, unit, _ in stated_units(section.body, names[vendor])
        }
        statements = entry.get("statements")
        for raw in statements if isinstance(statements, list) else []:
            if not isinstance(raw, dict):
                continue
            key = (str(raw.get("item_number")), raw.get("unit_price_cents"))
            where = f"corpus manifest decoy {entry.get('label')} of {vendor}"
            if key not in read:
                problems.append(f"{where} states item {key[0]} at {key[1]} cents, which its text does not state (D66)")
            elif read[key] is not None and read[key] != raw.get("uom"):
                problems.append(f"{where} states item {key[0]} per {raw.get('uom')}; its text reads per {read[key]}")
    return problems


# Prices of stage I documents (D37, D55, D56, D66, D69, F4) ---------------------------------------------------------


def price_problems(
    generated: "GeneratedWorld",
    documents: Sequence[tuple[str, StageIDocument, Document]],
    owners: Mapping[str, str],
    invoiced: set[tuple[str, str, int]],
    packed: frozenset[tuple[str, str, str | None]] = frozenset(),
) -> list[str]:
    """Every breach of D37, D55, D56, D66, D69 and F4 by a stage I document (check_distractors, rule 5).

    The flat prices its text states (stated_prices, in the writer's contract)
    are exactly its recorded flat prices: its rows and the other prices of
    other vendors' items (its other prices of its own items are tier
    prices, of a tier table that names the item). Each recorded price is then
    judged: D55, untiered, 3 to 30 percent below the item's price in force on
    the stated date in the vendor contract that prices it (D37, D69), except
    a C03 Hard-line row at the invoiced price in a price proposal (invoiced:
    vendor, item, invoiced cents) and the row of a C10 task's item in that
    task's own Hard-line proposals (packed: vendor, item, hard_line label),
    whose price D69 leaves to the stated factor.
    """
    corpus = generated.corpus
    plans = list(generated.world.plans.values())
    low, high = UNIT_PRICE_CENTS
    problems = []
    own_prices: dict[tuple[str, str], set[int]] = {}
    for code, decoy, built in documents:
        where = f"stage I {built.label} of {code}"
        for match in _STATED_PRICE.finditer(built.full_text):
            cents = _cents(f"USD {match.group(1) or match.group(2)}")
            if not low <= cents <= high:
                problems.append(f"{where} states USD {cents / 100:.2f}, outside 1.00 to 2,000.00 USD (D55)")
        undefined = undefined_terms(built.full_text)
        if undefined:
            problems.append(f"{where} uses {', '.join(undefined)} without defining them (SPEC 5.3 F4)")
        # D66: what the text states for the items it names is what the document records, both ways.
        names = item_names(plans, code)
        stated = {(item, cents) for _, _, body, _ in decoy.sections for item, cents, _ in stated_prices(body, names)}
        recorded = {(row.item.item_number, row.unit_price_cents) for row in decoy.rows}
        recorded |= {
            (row.item.item_number, row.unit_price_cents)
            for row in decoy.other_prices
            if owners.get(row.item.item_number) != code
        }
        for item, cents in sorted(recorded - stated):
            problems.append(f"{where} records item {item} at {cents} cents, which its text does not state (D66)")
        for item, cents in sorted(stated - recorded):
            problems.append(f"{where} states item {item} at {cents} cents, which it does not record (D66)")
        text = "\n".join(body for _, _, body, _ in decoy.sections)
        for row in decoy.other_prices:
            if owners.get(row.item.item_number) == code and row.item.item_number not in line_items(text, names):
                problems.append(f"{where} records a tier price of item {row.item.item_number}, which it does not name")
        # A section that names an item that a tier table of its vendor covers states no price (D37: a decoy prices
        # untiered items only), whether or not its rows record the price.
        for _, heading, body, _ in decoy.sections:
            if not _MONEY.search(body):
                continue
            for number in sorted(set(_ITEM_NUMBER.findall(f"{heading}\n{body}"))):
                owner = owners.get(number)
                if owner is not None and corpus.statements(owner, Term("tiers", number)):
                    problems.append(f"{where} names item {number}, which a tier table covers, beside a price (D37)")
        for row in (*decoy.rows, *decoy.other_prices):
            number = row.item.item_number
            owner = owners.get(number)
            if owner is None:
                problems.append(f"{where} names item {number}, which no vendor sells")
                continue
            if not low <= row.unit_price_cents <= high:
                problems.append(f"{where} prices item {number} outside 1.00 to 2,000.00 USD (D55)")
            if corpus.statements(owner, Term("tiers", number)):
                problems.append(f"{where} prices item {number}, which a tier table covers (D37)")
            if (
                (owner, number, row.unit_price_cents) in invoiced
                and decoy.hard_line is not None
                and decoy.doc_kind == "price_schedule"
            ):
                # SPEC 6.3 Hard over D37 and D69: the invoiced price, in another vendor's price proposal only.
                continue
            if (owner, number, decoy.hard_line) in packed and decoy.doc_kind == "price_schedule":
                # D69: a C10 Hard-line row's price follows its stated factor, in that task's own copies only.
                continue
            statement = corpus.term_in_force(owner, Term("price", number), decoy.stated_effective_from)
            if statement is None or not isinstance(statement.value, Price):
                problems.append(f"{where} prices item {number}, which has no flat price on its stated date (D37)")
                continue
            floor, ceiling = decoy_range(statement.value.unit_price_cents)
            if not floor <= row.unit_price_cents <= ceiling:
                rule = "D69" if decoy.doc_kind == "price_schedule" else "D37"
                problems.append(
                    f"{where} prices item {number} at {row.unit_price_cents} cents, not 3 to 30 percent below its "
                    f"price in force of {statement.value.unit_price_cents} ({rule})"
                )
            if owner == code:
                own_prices.setdefault((code, number), set()).add(row.unit_price_cents)
    for label, case in _built_cases(generated):
        code = case.params.vendor_code
        day = case.scenario.invoice.invoice_date
        for line in case.scenario.invoice.lines:
            if line.item is None or line.unit_price_cents is None or line.uom != line.item.base_uom:
                continue
            prices = own_prices.get((code, line.item.item_number))
            if not prices:
                continue
            statement = corpus.term_in_force(code, Term("price", line.item.item_number), day)
            billed_in_force = (
                statement.value.unit_price_cents if statement and isinstance(statement.value, Price) else None
            )
            if line.unit_price_cents != billed_in_force and line.unit_price_cents in prices:
                problems.append(
                    f"{label} bills item {line.item.item_number} at {line.unit_price_cents} cents, a price that a "
                    f"stage I document of {code} states for it (D56)"
                )
    return problems


# C05's unregistered near-duplicate amendments (SPEC 6.5, D67) -----------------------------------------------------


def c05_amendment_problems(generated: "GeneratedWorld") -> list[str]:
    """SPEC 6.5 (P18) and ruling D67: exactly 4 of the 10 C05 tasks have an unregistered amendment of their own.

    An unregistered amendment counts for a C05 task when it is a document of
    doc kind amendment that the registry does not list (stage I's draft
    amendments, the drafts that foundations prices and class C05's
    near-duplicate drafts, of any vendor) and (a) a section of it states a
    flat price for the task's item (stated_prices, in the document vendor's
    contract: item number, vendor part number, or a line reference of that
    vendor's Section 4.2), or (b) a section of it reaches the stored threshold
    against the task's gold section (names masked; in the task vendor's own
    documents also unmasked, as class C05 reads its drafts). Class C05's own
    near-duplicate drafts count like any other: C05 words the governing
    amendments of the tasks that carry one apart from the others' (c05.py,
    D67), so a draft reads alike only to the gold sections of tasks that
    carry one. The tasks that count are exactly the 4 whose metadata records
    near_duplicate_amendment. Judged on a complete world of a set (not a
    demo world) that holds the plan's 10 C05 tasks.
    """
    tasks = [built for built in generated.tasks if built.task.class_id == "C05"]
    planned = [task for task in generated.plan.tasks if task.class_id == "C05"]
    if not generated.complete or generated.plan.profile == "demo" or not tasks or len(tasks) != len(planned):
        return []
    corpus = generated.corpus
    plans = generated.world.plans
    words = name_words(generated.world.constants.company_name, plans.values())
    sections = _sections_of(corpus)
    drafts: list[tuple[str, Document, list[Section]]] = []
    for document in corpus.documents:
        code = corpus.vendor_code_of(document.document_id)
        if code is None or document.doc_kind != "amendment" or not corpus.is_decoy(document.document_id):
            continue
        drafts.append((code, document, sections.get(document.document_id, [])))
    names = {code: item_names(plans.values(), code) for code, _, _ in drafts}
    tokens = {
        section.section_id: (
            masked_tokens(f"{section.heading}\n{section.body}", words),
            masked_tokens(f"{section.heading}\n{section.body}", frozenset()),
        )
        for _, _, found in drafts
        for section in found
    }
    counted, flagged = [], []
    for built in sorted(tasks, key=lambda task: task.task.task_id):
        code, task_id = built.task.vendor_code, built.task.task_id
        item = str(built.case.scenario.parameters["item_number"])
        if built.case.scenario.parameters.get("near_duplicate_amendment") is True:
            flagged.append(task_id)
        gold = [
            need.section
            for need in built.case.evaluation.needs
            if corpus.document(need.section.document_id).doc_kind == "amendment"
        ] or [built.case.evaluation.needs[0].section]
        gold_tokens = [
            (
                masked_tokens(f"{section.heading}\n{section.body}", words),
                masked_tokens(f"{section.heading}\n{section.body}", frozenset()),
            )
            for section in gold
        ]
        found = False
        for owner, _, parts in drafts:
            for section in parts:
                if any(stated == item for stated, _, _ in stated_prices(section.body, names[owner])):
                    found = True
                masked, plain = tokens[section.section_id]
                for gold_masked, gold_plain in gold_tokens:
                    if near_duplicates(masked, gold_masked) or (owner == code and near_duplicates(plain, gold_plain)):
                        found = True
        if found:
            counted.append(task_id)
    problems = []
    if len(counted) != C05_NEAR_DUPLICATE_TASKS or counted != flagged:
        problems.append(
            f"{len(counted)} of the {len(tasks)} C05 tasks ({', '.join(counted) or 'none'}) have an unregistered "
            f"amendment that prices their item or near-duplicates their gold section; SPEC 6.5 asks for "
            f"{C05_NEAR_DUPLICATE_TASKS}, the tasks whose metadata records one ({', '.join(flagged) or 'none'}) (D67)"
        )
    return problems


__all__ = [
    "DISTRACTORS_STREAM",
    "LATE_DISTRACTORS_STREAM",
    "STAGE_I_KINDS",
    "add_distractors",
    "add_late_distractors",
    "check_distractors",
]
