"""The contract corpus: documents, sections, chunks, registry, resolver and manifest.

Serves T-RAG-12 (the registry records documents, not clause scope), T-EVAL-04
(corpus and registry agree with gold), T-GATE-14 (cross-vendor near-duplicates
under a stored rule and threshold) and contract Section 6.1 (corpus manifest).

- Every document has a registry document number: a master agreement's is its
  agreement number, the base contract number that purchase orders and
  invoices print (test-set specification 4.6); every other document's is
  drawn from its own stream.
- A document is canonical ASCII text: its title, then each section as
  "<number> <heading>", a line feed and its body; sections are separated by a
  blank line and the text ends with one line feed. Its version hash is the
  SHA-256 of that text.
- Chunks cut a section body by a fixed rule: whole lines while they fit in
  CHUNK_LIMIT characters, a longer line after a sentence end or a space. A chunk
  keeps its character offsets into the body, so a quoted span can be checked
  verbatim against it.
- The registry follows contract Section 5 and test-set specification 3.4.3
  (P48): effective_from is inclusive and effective_to exclusive;
  an amendment that restates a schedule in full is recorded as its successor
  (superseded_by), countersigned or not; a document is superseded on a date
  only when a document that governs on that date supersedes it through the
  chain of superseded_by entries, so a registered successor that does not
  govern supersedes nothing; a document's effective_to is the effective_from
  of the first countersigned document of its chain; a decoy has no registry
  row. Every chain ends and names no document twice.
- The resolver answers which documents of a vendor govern on a date, which
  section states a term in force on a date, and which section a typed
  reference resolves to on a date. The governing text of a term on a date is
  a statement in a document that governs on that date, unless an amendment
  that governs on that date replaces it (specification 3.4.3, P50: a section
  that declares what it replaces, such as the lines of an ItemPriceChange or
  the agreement section of a terms change, replaces the statements of those
  terms within that family that took effect before it). The build refuses a
  contract in which two governing texts would state one term on some date,
  so every term has at most one governing section on every date and no rule
  of precedence between governing texts is needed (specification F1, 4.8).
- A section that states terms for line references only ("Line C-1: ...")
  names no item: the corpus finds each line's item through the definitions
  of the agreement's price-basis clause (Section 4.2), the only text that
  names it, and refuses a line reference that no governing clause defines
  (specification 4.6, Construction; F2).
- Typed references with their resolution per date range, the reference-search
  tags per section (world-and-gold 4.8), the decoys and the near-duplicate rule
  and pairs go only into the evaluation-side corpus manifest, never into a kb
  table.
"""

import itertools
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue, sha256_bytes
from evals.world.constants import WorldConstants
from evals.world.contracts import (
    ContractPlan,
    DraftAmendmentDecoy,
    PriceListDecoy,
    PriceRow,
    ScheduleReplacement,
    StageIDocument,
    Term,
    TermValue,
)
from evals.world.ids import DOCUMENT_NUMBER, IdentifierRegistry, document_number, entity_uuid
from evals.world.model import Chunk, Document, RegistryEntry, Section, WorldRow
from evals.world.rng import Stream
from evals.world.wording import (
    AGREEMENT_LABEL,
    NUMBER_WORDS,
    POLICY_LABEL,
    SectionDraft,
    agreement_sections,
    agreement_title,
    amendment_label,
    amendment_sections,
    amendment_title,
    draft_decoy_sections,
    policy_sections,
    policy_title,
    price_list_label,
    price_list_sections,
    price_list_title,
    schedule_label,
    schedule_sections,
    schedule_title,
)

CORPUS_MANIFEST_SCHEMA = "a4-corpus-manifest/1"
CHUNK_LIMIT = 600
NEAR_DUPLICATE_NUMERATOR = 17
NEAR_DUPLICATE_DENOMINATOR = 20
NEAR_DUPLICATE_RULE = (
    "Jaccard similarity of the token sets of two sections (heading and body), at or above the threshold. Tokens are "
    "runs of lowercase letters and digits; a token that holds a digit or is a number word becomes '#', and a word of "
    "a vendor name, of the company name or of a vendor part-number prefix becomes '@'."
)
NEAR_DUPLICATE_SCOPE = (
    "Every pair of sections of two different vendors' documents, registered or decoy, whatever their search groups, "
    "whose similarity reaches the threshold, and no other pair; the payables policy is no vendor's document. Each "
    "pair is listed once: first is the section whose document id sorts first, second the other section, and "
    "intersection and union are the sizes of the intersection and of the union of their two token sets. The pairs "
    "are sorted by first and then by second, each by document id and then by the section's position in its document."
)
SEARCH_TAG_RULE = (
    "A section of a vendor document carries pricing:<item> when its heading or body names the item's number, "
    "description or vendor part number, and for every item of the vendor when it is an agreement price section "
    "(Section 4). Topic tags come from the clause heading: payment_terms, delivery, tax, and policy:<topic> for the "
    "payables policy. A section that replaces a schedule or an agreement section by reference, and a section of an "
    "amendment that restates a payment-terms or freight-terms schedule, carries no tag; it is reached through a typed "
    "reference. A line reference such as C-1 names no item: a section that identifies an item only by its line "
    "reference carries no pricing tag for it, and the agreement's price-basis clause (Section 4.2), which defines the "
    "line and names the item, is reached instead."
)
COMPANY_PATH = "company"
SEARCH_TOPICS = frozenset(
    (*vocab.CONTRACT_TOPICS, *(f"{vocab.POLICY_GROUP_PREFIX}{topic}" for topic in vocab.POLICY_TOPICS))
)

_TOKEN = re.compile(r"[a-z0-9]+")
_DIGIT = re.compile(r"[0-9]")


@dataclass(frozen=True)
class SectionRef:
    """A citation target: document, version hash and section number (gold clauses)."""

    document_id: str
    version_hash: str
    section_number: str

    def to_json(self) -> JsonObject:
        return {
            "document_id": self.document_id,
            "version_hash": self.version_hash,
            "section_number": self.section_number,
        }


@dataclass(frozen=True)
class TermStatement:
    """A section of a registered document that states a term, with the value it states.

    via is the section that defines the line reference by which the section
    states the term (the agreement's Section 4.2), or None when the section
    names the item itself or the term names no item. replacing is True for a
    section that replaces text of another document without superseding it.
    """

    term: Term
    value: TermValue
    family: str
    document: Document
    section: Section
    effective_from: date
    via: Section | None = None
    replacing: bool = False

    @property
    def ref(self) -> SectionRef:
        return SectionRef(self.document.document_id, self.document.version_hash, self.section.section_number)


@dataclass(frozen=True)
class _Replacing:
    """A section that replaces the statements of terms within a family (P50), with its document and date."""

    vendor_code: str
    section: Section
    document_id: str
    effective_from: date
    family: str
    terms: frozenset[Term]


@dataclass(frozen=True)
class _Definition:
    """A line reference that a registered section defines: its family, its item and the defining section."""

    family: str
    item_number: str
    section: Section


@dataclass(frozen=True)
class TypedReference:
    """A typed reference in a section: phrase, family, base document and the terms it can resolve."""

    reference_id: str
    vendor_code: str
    source: Section
    phrase: str
    family: str
    base_document_id: str
    terms: tuple[Term, ...]


@dataclass(frozen=True)
class NearDuplicatePair:
    """Two sections of different vendors whose masked token sets reach the threshold."""

    first: Section
    second: Section
    intersection: int
    union: int


@dataclass(frozen=True)
class _Pending:
    kind: str
    label: str
    document_number: str
    title: str
    vendor_code: str | None
    vendor_id: str | None
    sections: tuple[SectionDraft, ...]
    registration: tuple[bool, date] | None
    decoy_rows: tuple[PriceRow, ...] = ()


def canonical_text(title: str, sections: Sequence[SectionDraft]) -> str:
    """The canonical text of a document, whose SHA-256 is its version hash."""
    parts = [title, *(f"{section.number} {section.heading}\n{section.body}" for section in sections)]
    return "\n\n".join(parts) + "\n"


def _check_text(text: str, where: str, *, multiline: bool) -> None:
    if not text or not text.isascii() or "\r" in text or "\t" in text or text != text.strip():
        raise ValueError(f"{where}: text must be non-empty ASCII without tabs, carriage returns or outer spaces")
    if not multiline and "\n" in text:
        raise ValueError(f"{where}: must be a single line")
    if any(line != line.rstrip() or not line for line in text.split("\n")):
        raise ValueError(f"{where}: no empty line and no trailing space inside a body")


def _split_line(text: str, start: int, end: int, limit: int) -> list[tuple[int, int]]:
    """The pieces of one line: at most limit characters, without spaces at either end."""
    while start < end and text[start] == " ":
        start += 1
    while end > start and text[end - 1] == " ":
        end -= 1
    parts = []
    while end - start > limit:
        window = text[start : start + limit]
        cut = window.rfind(". ") + 1
        if cut <= 0:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        parts.append((start, start + cut))
        start += cut
        while start < end and text[start] == " ":
            start += 1
    if end > start:
        parts.append((start, end))
    return parts


def chunk_spans(body: str, limit: int = CHUNK_LIMIT) -> list[tuple[int, int]]:
    """Character spans of the chunks of a section body, by the fixed rule above."""
    pieces: list[tuple[int, int]] = []
    offset = 0
    for line in body.split("\n"):
        pieces += _split_line(body, offset, offset + len(line), limit)
        offset += len(line) + 1
    spans: list[tuple[int, int]] = []
    for start, end in pieces:
        if spans and end - spans[-1][0] <= limit:
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((start, end))
    return spans


def masked_tokens(text: str, name_words: frozenset[str]) -> frozenset[str]:
    """The token set of the near-duplicate rule: numbers become '#', name words '@'."""
    tokens = set()
    for token in _TOKEN.findall(text.lower()):
        if _DIGIT.search(token) or token in NUMBER_WORDS:
            tokens.add("#")
        elif token in name_words:
            tokens.add("@")
        else:
            tokens.add(token)
    return frozenset(tokens)


def reaches_threshold(intersection: int, union: int) -> bool:
    """True when intersection / union is at least the stored threshold (integer arithmetic)."""
    return intersection * NEAR_DUPLICATE_DENOMINATOR >= NEAR_DUPLICATE_NUMERATOR * union


def similar_pairs(token_sets: Sequence[frozenset[str]], owners: Sequence[str]) -> list[tuple[int, int, int, int]]:
    """Every pair of non-empty token sets of two different owners that reaches the threshold.

    Returns (i, j, intersection, union) with i < j, indexes into token_sets,
    in no stated order. Exact, with two filters that never drop a pair that
    reaches the threshold t:

    - size: the Jaccard similarity of two sets is at most the smaller size over
      the larger, so a pair needs smaller * denominator >= numerator * larger;
    - prefix (the prefix filter of "Scaling Up All Pairs Similarity Search",
      WWW 2007): with every set's tokens sorted in one global order,
      rarest first, a set of size s keeps a prefix of its first
      s - ceil(t * s) + 1 tokens. If J(x, y) >= t, the first common token w in
      that order is followed in x by every common token, so its position in x
      is at most |x| - |x & y| + 1 <= |x| - ceil(t * |x|) + 1, and the same
      holds in y: w lies in both prefixes. An inverted index of the prefixes
      gives the candidates, and each candidate is verified exactly.
    """
    if len(token_sets) != len(owners):
        raise ValueError("every token set needs its owner")
    frequency: dict[str, int] = {}
    for tokens in token_sets:
        for token in tokens:
            frequency[token] = frequency.get(token, 0) + 1
    rank = {token: index for index, token in enumerate(sorted(frequency, key=lambda token: (frequency[token], token)))}
    inverted: dict[int, list[int]] = {}
    found: list[tuple[int, int, int, int]] = []
    for current in sorted(range(len(token_sets)), key=lambda entry: (len(token_sets[entry]), entry)):
        tokens = token_sets[current]
        size = len(tokens)
        if size == 0:
            continue
        # ceil(t * size) in integers; the prefix holds the rarest size - ceil(t * size) + 1 tokens.
        needed = -(-NEAR_DUPLICATE_NUMERATOR * size // NEAR_DUPLICATE_DENOMINATOR)
        prefix = sorted(rank[token] for token in tokens)[: size - needed + 1]
        candidates: set[int] = set()
        for ranked in prefix:
            postings = inverted.setdefault(ranked, [])
            for other in postings:
                # Every earlier entry is at most as large as this one: the size filter needs the earlier one only.
                if owners[other] != owners[current] and (
                    len(token_sets[other]) * NEAR_DUPLICATE_DENOMINATOR >= NEAR_DUPLICATE_NUMERATOR * size
                ):
                    candidates.add(other)
            postings.append(current)
        for other in candidates:
            shared = len(tokens & token_sets[other])
            union = size + len(token_sets[other]) - shared
            if reaches_threshold(shared, union):
                found.append((min(current, other), max(current, other), shared, union))
    return found


def _mention_pattern(phrase: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])")


class CorpusBuilder:
    """Collects the payables policy and each vendor's contract plan, then builds the corpus."""

    def __init__(self, namespace: uuid.UUID, constants: WorldConstants) -> None:
        self._namespace = namespace
        self._constants = constants
        self._numbers = IdentifierRegistry()
        self._pending: list[_Pending] = []
        self._plans: dict[str, ContractPlan] = {}
        self._supersessions: list[tuple[str, str, str]] = []
        # Stage I's documents, numbered in build() after every other document (contracts.StageIDocument).
        self._stage_i: list[tuple[ContractPlan, StageIDocument, Stream]] = []

    def add_policy(self, effective_from: date, stream: Stream) -> None:
        """The company's payables policy, registered and countersigned from effective_from."""
        if any(pending.kind == "payables_policy" for pending in self._pending):
            raise ValueError("a world has one payables policy")
        company = self._constants.company_name
        sections = policy_sections(self._constants, stream)
        number = self._numbers.draw(DOCUMENT_NUMBER, stream.child("document-number"), document_number)
        self._pending.append(
            _Pending(
                "payables_policy",
                POLICY_LABEL,
                number,
                policy_title(company),
                None,
                None,
                sections,
                (True, effective_from),
            )
        )

    def add_contract(self, plan: ContractPlan, stream: Stream) -> None:
        """Every document of one vendor's contract plan, decoys included."""
        party = plan.party
        if party.vendor_code in self._plans:
            raise ValueError(f"the contract of {party.vendor_code} is already in the corpus")
        self._plans[party.vendor_code] = plan
        company = self._constants.company_name

        def add(
            kind: str,
            label: str,
            title: str,
            sections: tuple[SectionDraft, ...],
            registration: tuple[bool, date] | None = None,
            decoy_rows: tuple[PriceRow, ...] = (),
        ) -> None:
            if kind == "master_agreement":
                number = self._numbers.claim(DOCUMENT_NUMBER, party.agreement_number)
            else:
                number = self._numbers.draw(DOCUMENT_NUMBER, stream.child(f"document-number/{label}"), document_number)
            pending = _Pending(
                kind, label, number, title, party.vendor_code, party.vendor_id, sections, registration, decoy_rows
            )
            self._pending.append(pending)

        agreement = plan.agreement
        add(
            "master_agreement",
            AGREEMENT_LABEL,
            agreement_title(plan, company),
            agreement_sections(plan, company, stream.child("agreement")),
            registration=(True, agreement.effective_from),
        )
        for schedule in plan.schedules:
            add(
                "terms_schedule" if schedule.is_terms_schedule else "price_schedule",
                schedule_label(schedule.letter),
                schedule_title(plan, schedule),
                schedule_sections(plan, schedule, company, stream.child(f"schedule/{schedule.letter}")),
                registration=(True, schedule.effective_from),
            )
        for amendment in plan.amendments:
            add(
                "amendment",
                amendment_label(amendment.number),
                amendment_title(plan, amendment.number),
                amendment_sections(plan, amendment, company, stream.child(f"amendment/{amendment.number}")),
                registration=(amendment.countersigned, amendment.effective_from),
            )
        for decoy in plan.decoys:
            if isinstance(decoy, StageIDocument):
                self._stage_i.append((plan, decoy, stream.child(f"document-number/{decoy.label}")))
            elif isinstance(decoy, DraftAmendmentDecoy):
                add(
                    "amendment",
                    amendment_label(decoy.number),
                    amendment_title(plan, decoy.number, marked_draft=decoy.marked_draft),
                    draft_decoy_sections(plan, decoy, company, stream.child(f"decoy/amendment/{decoy.number}")),
                    decoy_rows=decoy.rows,
                )
            elif isinstance(decoy, PriceListDecoy):
                add(
                    "price_list",
                    price_list_label(decoy.year),
                    price_list_title(plan, decoy.year),
                    price_list_sections(plan, decoy, stream.child(f"decoy/price-list/{decoy.year}")),
                    decoy_rows=decoy.rows,
                )
        self._record_supersessions(plan)

    def _record_supersessions(self, plan: ContractPlan) -> None:
        """Chain each schedule through the registered amendments that restate it in full, by effective date."""
        for schedule in plan.schedules:
            replacements = sorted(
                (
                    amendment
                    for amendment in plan.amendments
                    if any(
                        isinstance(change, ScheduleReplacement) and change.schedule_letter == schedule.letter
                        for change in amendment.changes
                    )
                ),
                key=lambda amendment: amendment.effective_from,
            )
            dates = [schedule.effective_from, *(amendment.effective_from for amendment in replacements)]
            if any(later <= earlier for earlier, later in itertools.pairwise(dates)):
                raise ValueError(f"replacements of Schedule {schedule.letter} need strictly later effective dates")
            labels = [
                schedule_label(schedule.letter),
                *(amendment_label(amendment.number) for amendment in replacements),
            ]
            self._supersessions += [
                (plan.party.vendor_code, predecessor, successor)
                for predecessor, successor in itertools.pairwise(labels)
            ]

    def build(self) -> "Corpus":
        """Turn the collected documents into kb rows, registry, resolver and manifest."""
        if not any(pending.kind == "payables_policy" for pending in self._pending):
            raise ValueError("the corpus needs the payables policy")
        documents: list[Document] = []
        sections: dict[str, list[tuple[Section, SectionDraft]]] = {}
        registrations: dict[str, tuple[bool, date]] = {}
        keys: dict[tuple[str | None, str], str] = {}
        decoy_rows: dict[str, tuple[PriceRow, ...]] = {}
        for pending in [*self._pending, *self._stage_i_pending()]:
            document, drafts = self._document(pending)
            if (pending.vendor_code, pending.label) in keys:
                raise ValueError(f"two documents of {pending.vendor_code} are labelled {pending.label}")
            keys[(pending.vendor_code, pending.label)] = document.document_id
            documents.append(document)
            sections[document.document_id] = drafts
            if pending.registration is None:
                decoy_rows[document.document_id] = pending.decoy_rows
            else:
                registrations[document.document_id] = pending.registration
        if len({document.version_hash for document in documents}) != len(documents):
            raise ValueError("two documents have the same text")
        registry = self._registry(registrations, keys)
        vendor_codes = {document.document_id: self._vendor_code(document) for document in documents}
        return Corpus(
            documents=tuple(documents),
            sections=sections,
            registry=registry,
            vendor_codes=vendor_codes,
            keys=keys,
            plans=dict(self._plans),
            decoy_rows=decoy_rows,
            company_name=self._constants.company_name,
            namespace=self._namespace,
        )

    def _stage_i_pending(self) -> list[_Pending]:
        """Stage I's documents, numbered after every document of the contract plans, late ones last.

        Each draws its document number from its own stream (document-number/<label>
        under the vendor's corpus stream) only after every other document has
        drawn its own, so no other document's number depends on them; its
        sections are its text and topic tags alone (no term or line term).
        """
        pending = []
        for plan, document, stream in sorted(self._stage_i, key=lambda entry: entry[1].late):
            number = self._numbers.draw(DOCUMENT_NUMBER, stream, document_number)
            drafts = tuple(
                SectionDraft(number_, heading, body, topics=topics)
                for number_, heading, body, topics in document.sections
            )
            party = plan.party
            pending.append(
                _Pending(
                    document.doc_kind,
                    document.label,
                    number,
                    document.title,
                    party.vendor_code,
                    party.vendor_id,
                    drafts,
                    None,
                    document.rows,
                )
            )
        return pending

    def _vendor_code(self, document: Document) -> str | None:
        if document.vendor_id is None:
            return None
        return next(code for code, plan in self._plans.items() if plan.party.vendor_id == document.vendor_id)

    def _document(self, pending: _Pending) -> tuple[Document, list[tuple[Section, SectionDraft]]]:
        owner = pending.vendor_code or COMPANY_PATH
        document_id = entity_uuid(self._namespace, f"kb.documents/{owner}/{pending.label}")
        _check_text(pending.title, f"title of {owner} {pending.label}", multiline=False)
        numbers = [draft.number for draft in pending.sections]
        if not numbers or len(set(numbers)) != len(numbers):
            raise ValueError(f"{owner} {pending.label}: section numbers must be present and unique")
        rows = []
        for ordinal, draft in enumerate(pending.sections, start=1):
            where = f"{owner} {pending.label} section {draft.number}"
            _check_text(draft.heading, f"{where} heading", multiline=False)
            _check_text(draft.body, f"{where} body", multiline=True)
            if not set(draft.topics) <= SEARCH_TOPICS:
                raise ValueError(f"{where}: unknown search topics {sorted(set(draft.topics) - SEARCH_TOPICS)}")
            section_id = entity_uuid(self._namespace, f"kb.sections/{document_id}/{draft.number}")
            rows.append((Section(section_id, document_id, draft.number, draft.heading, draft.body, ordinal), draft))
        text = canonical_text(pending.title, pending.sections)
        document = Document(
            document_id=document_id,
            vendor_id=pending.vendor_id,
            doc_kind=pending.kind,
            label=pending.label,
            document_number=pending.document_number,
            title=pending.title,
            version_hash=sha256_bytes(text.encode("ascii")),
            full_text=text,
        )
        return document, rows

    def _registry(
        self, registrations: dict[str, tuple[bool, date]], keys: dict[tuple[str | None, str], str]
    ) -> dict[str, RegistryEntry]:
        successors: dict[str, str] = {}
        for vendor_code, predecessor_label, successor_label in self._supersessions:
            earlier, later = keys[(vendor_code, predecessor_label)], keys[(vendor_code, successor_label)]
            if successors.get(earlier, later) != later:
                raise ValueError(f"{vendor_code} {predecessor_label} would be superseded by two documents")
            successors[earlier] = later
        registry = {}
        for document_id, (countersigned, effective_from) in registrations.items():
            chain: list[str] = []
            current = successors.get(document_id)
            while current is not None:
                if current in chain or current == document_id:
                    raise ValueError("a chain of superseded-by entries names a document twice")
                chain.append(current)
                current = successors.get(current)
            signed = [successor for successor in chain if registrations[successor][0]]
            effective_to = registrations[signed[0]][1] if signed else None
            registry[document_id] = RegistryEntry(
                document_id, countersigned, effective_from, effective_to, successors.get(document_id)
            )
        return registry


class Corpus:
    """The built corpus: kb rows, the registry semantics and the evaluation-side facts."""

    def __init__(
        self,
        *,
        documents: tuple[Document, ...],
        sections: dict[str, list[tuple[Section, SectionDraft]]],
        registry: dict[str, RegistryEntry],
        vendor_codes: dict[str, str | None],
        keys: dict[tuple[str | None, str], str],
        plans: dict[str, ContractPlan],
        decoy_rows: dict[str, tuple[PriceRow, ...]],
        company_name: str,
        namespace: uuid.UUID,
    ) -> None:
        self._namespace = namespace
        self.documents = documents
        self._documents = {document.document_id: document for document in documents}
        self._drafts = sections
        self.sections = tuple(section for document in documents for section, _ in sections[document.document_id])
        self._sections = {section.section_id: section for section in self.sections}
        self.registry = registry
        self._vendor_codes = vendor_codes
        self._keys = keys
        self._plans = plans
        self._decoy_rows = decoy_rows
        self.chunks = tuple(self._chunks())
        self._definitions = self._collect_definitions()
        self._section_terms: dict[str, tuple[Term, ...]] = {}
        self._statements = self._collect_statements()
        self._replacing = self._collect_replacing()
        self.references = self._collect_references()
        self._boundaries = self._collect_boundaries()
        self._check_one_statement_per_term()
        name_words = self._name_words(company_name)
        self._tags = self._collect_tags()
        self.near_duplicate_pairs = self._find_near_duplicates(name_words)
        self._near_duplicate_index: dict[str, tuple[Section, ...]] | None = None

    # kb rows ----------------------------------------------------------------

    def rows(self) -> list[WorldRow]:
        """Every kb row: documents, sections, chunks and the registry."""
        return [*self.documents, *self.sections, *self.chunks, *self.registry.values()]

    def _chunks(self) -> Iterable[Chunk]:
        for section in self.sections:
            document = self._documents[section.document_id]
            for ordinal, (start, end) in enumerate(chunk_spans(section.body), start=1):
                yield Chunk(
                    chunk_id=entity_uuid(self._namespace, f"kb.chunks/{section.section_id}/{ordinal}"),
                    section_id=section.section_id,
                    document_id=section.document_id,
                    vendor_id=document.vendor_id,
                    ordinal=ordinal,
                    text=section.body[start:end],
                    char_start=start,
                    char_end=end,
                )

    # Lookups ------------------------------------------------------------------

    def document(self, document_id: str) -> Document:
        return self._documents[document_id]

    def section(self, section_id: str) -> Section:
        return self._sections[section_id]

    def document_by_label(self, vendor_code: str | None, label: str) -> Document:
        """A vendor's document (or, with None, the company's) by its label."""
        return self._documents[self._keys[(vendor_code, label)]]

    def section_by_number(self, document_id: str, section_number: str) -> Section:
        for section, _ in self._drafts[document_id]:
            if section.section_number == section_number:
                return section
        raise KeyError(f"document {document_id} has no section {section_number}")

    def section_ref(self, section: Section) -> SectionRef:
        """The citation target of a section."""
        document = self._documents[section.document_id]
        return SectionRef(document.document_id, document.version_hash, section.section_number)

    def vendor_code_of(self, document_id: str) -> str | None:
        return self._vendor_codes[document_id]

    def is_decoy(self, document_id: str) -> bool:
        return document_id not in self.registry

    def policy_section(self, topic: str) -> Section:
        """The payables-policy section of a topic, such as "receipts"."""
        group = f"{vocab.POLICY_GROUP_PREFIX}{topic}"
        found = self.sections_tagged(group, None)
        if len(found) != 1:
            raise KeyError(f"the policy has {len(found)} sections for {group}")
        return found[0]

    # Registry semantics ---------------------------------------------------------

    def governs(self, document_id: str, day: date) -> bool:
        """True when the document is registered, countersigned, effective on day and not superseded on day."""
        entry = self.registry.get(document_id)
        if entry is None or not entry.countersigned or day < entry.effective_from:
            return False
        if entry.effective_to is not None and day >= entry.effective_to:
            return False
        return not self.superseded(document_id, day)

    def superseded(self, document_id: str, day: date) -> bool:
        """True when a document that governs on day supersedes this one through the superseded-by chain."""
        successor = self.registry[document_id].superseded_by
        while successor is not None:
            if self.governs(successor, day):
                return True
            successor = self.registry[successor].superseded_by
        return False

    def governing_documents(self, vendor_code: str | None, day: date) -> tuple[Document, ...]:
        """The documents of a vendor (or, with None, the company) that govern on day."""
        return tuple(
            document
            for document in self.documents
            if self._vendor_codes[document.document_id] == vendor_code and self.governs(document.document_id, day)
        )

    def replaced(self, statement: TermStatement, day: date) -> bool:
        """True when an amendment that governs on day replaces the statement's text (SPEC 3.4.3, P50).

        A replacing section replaces the statements of its terms within its
        family that took effect before it; a statement of a replacing section
        is never itself replaced, so two replacements of one text that both
        govern on a date are two governing texts, which the build refuses.
        """
        if statement.replacing:
            return False
        vendor_code = self._vendor_codes[statement.document.document_id]
        return any(
            item.family == statement.family
            and statement.term in item.terms
            and statement.effective_from < item.effective_from
            and self.governs(item.document_id, day)
            for item in self._replacing.get(vendor_code or "", ())
        )

    def in_force(self, statements: Iterable[TermStatement], day: date) -> list[TermStatement]:
        """The statements that are governing text on day: in a document that governs then, and not replaced then."""
        return [
            statement
            for statement in statements
            if self.governs(statement.document.document_id, day) and not self.replaced(statement, day)
        ]

    def governing_statements(self, vendor_code: str, term: Term, day: date) -> tuple[TermStatement, ...]:
        """Every governing text of a vendor's term on day; the build refuses a contract where it holds two."""
        return tuple(self.in_force(self._statements.get(vendor_code, {}).get(term, ()), day))

    def term_in_force(self, vendor_code: str, term: Term, day: date) -> TermStatement | None:
        """The one section that states a vendor's term as governing text on day, with its value; None when none does."""
        found = self.governing_statements(vendor_code, term, day)
        if len(found) > 1:
            raise ValueError(f"{vendor_code}: {len(found)} governing texts state {term.key} on {day}")
        return found[0] if found else None

    def statements(self, vendor_code: str, term: Term) -> tuple[TermStatement, ...]:
        """Every registered statement of a vendor's term, in force or not."""
        return tuple(self._statements.get(vendor_code, {}).get(term, ()))

    def reference(self, reference_id: str) -> TypedReference:
        for reference in self.references:
            if reference.reference_id == reference_id:
                return reference
        raise KeyError(f"no typed reference {reference_id}")

    def references_in(self, section: Section) -> tuple[TypedReference, ...]:
        """The typed references of a section, in text order."""
        return tuple(reference for reference in self.references if reference.source == section)

    def resolve_reference(self, reference: TypedReference, day: date, term: Term) -> TermStatement | None:
        """The section a typed reference resolves to on day, for one of its terms.

        It is the governing text of the term on day when that text lies in
        the reference's family (the document it names, the amendments that
        restated it, or an amendment that replaces one of its lines or the
        section it names); None otherwise.
        """
        if term not in reference.terms:
            raise ValueError(f"the reference {reference.phrase!r} does not cover {term.key}")
        statement = self.term_in_force(reference.vendor_code, term, day)
        return statement if statement is not None and statement.family == reference.family else None

    def reference_document(self, reference: TypedReference, day: date) -> Document | None:
        """The registry-level target on day: the document of the base's superseded-by chain that governs then."""
        current: str | None = reference.base_document_id
        while current is not None:
            if self.governs(current, day):
                return self._documents[current]
            current = self.registry[current].superseded_by
        return None

    def terms_of(self, section: Section) -> tuple[Term, ...]:
        """The terms a section states (the generator's record of its text), line terms resolved to their items."""
        if section.section_id not in self._section_terms:
            raise KeyError(f"no section {section.section_id}")
        return self._section_terms[section.section_id]

    def line_definition(self, vendor_code: str, reference: str) -> tuple[str, Section] | None:
        """The item a vendor's line reference names and the section that defines it, or None when none does."""
        definition = self._definitions.get(vendor_code, {}).get(reference)
        return None if definition is None else (definition.item_number, definition.section)

    def sections_tagged(self, group: str, vendor_code: str | None) -> tuple[Section, ...]:
        """The reference search of a need group: tagged sections of a vendor's documents, decoys included."""
        return tuple(
            section
            for section in self.sections
            if group in self._tags.get(section.section_id, ())
            and self._vendor_codes[section.document_id] == vendor_code
        )

    def near_duplicates_of(self, section: Section) -> tuple[Section, ...]:
        """The sections of other vendors that near-duplicate this one, in the order of the stored pairs."""
        if self._near_duplicate_index is None:
            index: dict[str, list[Section]] = {}
            for pair in self.near_duplicate_pairs:
                index.setdefault(pair.first.section_id, []).append(pair.second)
                index.setdefault(pair.second.section_id, []).append(pair.first)
            self._near_duplicate_index = {key: tuple(value) for key, value in index.items()}
        return self._near_duplicate_index.get(section.section_id, ())

    # Construction steps ------------------------------------------------------------

    def _collect_definitions(self) -> dict[str, dict[str, _Definition]]:
        """The line references each vendor's registered documents define (the agreement's Section 4.2)."""
        definitions: dict[str, dict[str, _Definition]] = {}
        for document in self.documents:
            vendor_code = self._vendor_codes[document.document_id]
            if document.document_id not in self.registry or vendor_code is None:
                continue
            for section, draft in self._drafts[document.document_id]:
                for line in draft.line_definitions:
                    found = _Definition(line.family, line.item_number, section)
                    known = definitions.setdefault(vendor_code, {}).setdefault(line.reference, found)
                    if (known.family, known.item_number) != (found.family, found.item_number):
                        raise ValueError(f"{vendor_code}: line {line.reference} is defined as two different lines")
        return definitions

    def _collect_statements(self) -> dict[str, dict[Term, list[TermStatement]]]:
        """Every registered statement of a term; line terms reach their items through the line definitions.

        It also records the terms of every section, decoys included, which
        terms_of returns.
        """
        statements: dict[str, dict[Term, list[TermStatement]]] = {}
        for document in self.documents:
            entry = self.registry.get(document.document_id)
            vendor_code = self._vendor_codes[document.document_id]
            for section, draft in self._drafts[document.document_id]:
                where = f"section {section.section_number} of {vendor_code} {document.label}"
                stated: list[tuple[Term, TermValue, Section | None]] = [
                    (term, value, None) for term, value in draft.terms
                ]
                for line in draft.line_terms:
                    definition = self._definitions.get(vendor_code or "", {}).get(line.reference)
                    if definition is None or definition.family != draft.family:
                        raise ValueError(f"{where}: line {line.reference} is defined by no clause of its contract")
                    stated.append((Term(line.kind, definition.item_number), line.value, definition.section))
                terms = [term for term, _, _ in stated]
                if len(set(terms)) != len(terms):
                    raise ValueError(f"{where} states a term twice")
                self._section_terms[section.section_id] = tuple(terms)
                if entry is None or vendor_code is None:
                    continue
                for term, value, via in stated:
                    statement = TermStatement(
                        term,
                        value,
                        draft.family,
                        document,
                        section,
                        entry.effective_from,
                        via=via,
                        replacing=bool(draft.replaces),
                    )
                    statements.setdefault(vendor_code, {}).setdefault(term, []).append(statement)
        return statements

    def _collect_replacing(self) -> dict[str, tuple[_Replacing, ...]]:
        """The sections of registered documents that replace text without superseding it (P50), per vendor."""
        replacing: dict[str, list[_Replacing]] = {}
        for document in self.documents:
            entry = self.registry.get(document.document_id)
            vendor_code = self._vendor_codes[document.document_id]
            if entry is None or vendor_code is None:
                continue
            for section, draft in self._drafts[document.document_id]:
                for replacement in draft.replaces:
                    replacing.setdefault(vendor_code, []).append(
                        _Replacing(
                            vendor_code,
                            section,
                            document.document_id,
                            entry.effective_from,
                            replacement.family,
                            frozenset(replacement.terms),
                        )
                    )
        return {vendor_code: tuple(items) for vendor_code, items in replacing.items()}

    def _collect_references(self) -> tuple[TypedReference, ...]:
        references = []
        for document in self.documents:
            vendor_code = self._vendor_codes[document.document_id]
            for section, draft in self._drafts[document.document_id]:
                for index, reference in enumerate(draft.references, start=1):
                    if vendor_code is None or reference.phrase not in section.body:
                        raise ValueError(
                            f"reference {reference.phrase!r} is not in {document.label} {section.section_number}"
                        )
                    references.append(
                        TypedReference(
                            reference_id=entity_uuid(self._namespace, f"typed-reference/{section.section_id}/{index}"),
                            vendor_code=vendor_code,
                            source=section,
                            phrase=reference.phrase,
                            family=reference.family,
                            base_document_id=self._keys[(vendor_code, reference.base_label)],
                            terms=reference.terms,
                        )
                    )
        return tuple(references)

    def _collect_boundaries(self) -> dict[str | None, list[date]]:
        boundaries: dict[str | None, set[date]] = {}
        for document_id, entry in self.registry.items():
            days = boundaries.setdefault(self._vendor_codes[document_id], set())
            days.add(entry.effective_from)
            if entry.effective_to is not None:
                days.add(entry.effective_to)
        return {vendor_code: sorted(days) for vendor_code, days in boundaries.items()}

    def _check_one_statement_per_term(self) -> None:
        """Refuse a contract in which two governing texts state one term on some date (SPEC 3.4.3, F1).

        Governing text changes only on the registry's effective dates, so the
        check runs on each of them. Every governing statement by line
        reference must also have its defining clause governing on that date
        (F2: the item of the line is read in governing text).
        """
        for vendor_code, terms in self._statements.items():
            for term, statements in terms.items():
                for day in self._boundaries[vendor_code]:
                    governing = self.in_force(statements, day)
                    if len(governing) > 1:
                        texts = ", ".join(
                            f"{item.document.label} section {item.section.section_number}" for item in governing
                        )
                        raise ValueError(
                            f"{vendor_code}: two documents in force state {term.key} on {day} ({texts}); at most one "
                            "governing text may state a term"
                        )
                    for item in governing:
                        if item.via is not None and not self.governs(item.via.document_id, day):
                            raise ValueError(
                                f"{vendor_code}: {item.document.label} section {item.section.section_number} governs "
                                f"{term.key} on {day} by a line reference whose defining clause does not govern then"
                            )

    def _name_words(self, company_name: str) -> frozenset[str]:
        """The words masked as names: company and vendor names, and part-number prefixes."""
        names = [company_name, *(plan.party.vendor_name for plan in self._plans.values())]
        prefixes = [item.vendor_part_number.split("-")[0] for plan in self._plans.values() for item in plan.items]
        return frozenset(token for name in [*names, *prefixes] for token in _TOKEN.findall(name.lower()))

    def _collect_tags(self) -> dict[str, tuple[str, ...]]:
        tags: dict[str, tuple[str, ...]] = {}
        for document in self.documents:
            vendor_code = self._vendor_codes[document.document_id]
            catalog = self._plans[vendor_code].items if vendor_code is not None else ()
            patterns = [
                (
                    item.item_number,
                    [_mention_pattern(text) for text in (item.item_number, item.description, item.vendor_part_number)],
                )
                for item in catalog
            ]
            for section, draft in self._drafts[document.document_id]:
                groups = set(draft.topics)
                text = f"{section.heading}\n{section.body}"
                for item_number, item_patterns in patterns:
                    if draft.agreement_price_section or any(pattern.search(text) for pattern in item_patterns):
                        groups.add(f"{vocab.PRICING_GROUP_PREFIX}{item_number}")
                if groups:
                    tags[section.section_id] = tuple(sorted(groups))
        return tags

    def _find_near_duplicates(self, name_words: frozenset[str]) -> tuple[NearDuplicatePair, ...]:
        """Every pair of NEAR_DUPLICATE_SCOPE: sections of two vendors' documents, registered or decoy.

        Search groups play no part: a section that a typed reference reaches,
        such as a replacement by reference, carries none by construction and
        can still be a gold section (test-set specification H4).
        """
        scoped = [
            (section, vendor)
            for section in self.sections
            if (vendor := self._vendor_codes[section.document_id]) is not None
        ]
        token_sets = [masked_tokens(f"{section.heading}\n{section.body}", name_words) for section, _ in scoped]
        pairs = []
        for left, right, shared, union in similar_pairs(token_sets, [vendor for _, vendor in scoped]):
            first, second = sorted(
                (scoped[left][0], scoped[right][0]), key=lambda item: (item.document_id, item.ordinal)
            )
            pairs.append(NearDuplicatePair(first, second, shared, union))
        pairs.sort(
            key=lambda pair: (pair.first.document_id, pair.first.ordinal, pair.second.document_id, pair.second.ordinal)
        )
        return tuple(pairs)

    # The corpus manifest ---------------------------------------------------------------

    def _address(self, section: Section) -> JsonObject:
        return {"document_id": section.document_id, "section_number": section.section_number}

    def _resolutions(self, reference: TypedReference) -> list[JsonValue]:
        days = self._boundaries[reference.vendor_code]
        entries: list[JsonValue] = []
        for term in reference.terms:
            runs: list[tuple[date, tuple[str, str] | None]] = []
            for day in days:
                statement = self.resolve_reference(reference, day, term)
                target = (
                    None if statement is None else (statement.document.document_id, statement.section.section_number)
                )
                if not runs or runs[-1][1] != target:
                    runs.append((day, target))
            for index, (start, target) in enumerate(runs):
                if target is None:
                    continue
                end = runs[index + 1][0] if index + 1 < len(runs) else None
                entries.append(
                    {
                        "term": term.key,
                        "from": start.isoformat(),
                        "to": None if end is None else end.isoformat(),
                        "document_id": target[0],
                        "section_number": target[1],
                    }
                )
        return entries

    def manifest(self) -> JsonObject:
        """The evaluation-side corpus manifest of contract Section 6.1 (never loaded)."""
        documents: list[JsonValue] = [
            {
                "document_id": document.document_id,
                "label": document.label,
                "title": document.title,
                "doc_kind": document.doc_kind,
                "vendor_code": self._vendor_codes[document.document_id],
                "version_hash": document.version_hash,
                "status": "decoy" if self.is_decoy(document.document_id) else "registered",
            }
            for document in sorted(self.documents, key=lambda document: document.document_id)
        ]
        references: list[JsonValue] = [
            {
                "reference_id": reference.reference_id,
                "vendor_code": reference.vendor_code,
                "source": self._address(reference.source),
                "phrase": reference.phrase,
                "target_label": reference.family,
                "base_document_id": reference.base_document_id,
                "resolutions": self._resolutions(reference),
            }
            for reference in sorted(self.references, key=lambda reference: reference.reference_id)
        ]
        tags: list[JsonValue] = [
            {**self._address(section), "groups": list(self._tags[section.section_id])}
            for section in sorted(self.sections, key=lambda section: (section.document_id, section.ordinal))
            if section.section_id in self._tags
        ]
        pairs: list[JsonValue] = [
            {
                "first": self._address(pair.first),
                "second": self._address(pair.second),
                "intersection": pair.intersection,
                "union": pair.union,
            }
            for pair in self.near_duplicate_pairs
        ]
        decoys: list[JsonValue] = [
            {
                "document_id": document_id,
                "label": self._documents[document_id].label,
                "doc_kind": self._documents[document_id].doc_kind,
                "vendor_code": self._vendor_codes[document_id],
                "statements": [
                    {
                        "item_number": row.item.item_number,
                        "unit_price_cents": row.unit_price_cents,
                        "uom": row.item.base_uom,
                    }
                    for row in rows
                ],
            }
            for document_id, rows in sorted(self._decoy_rows.items())
        ]
        return {
            "schema": CORPUS_MANIFEST_SCHEMA,
            "documents": documents,
            "typed_references": references,
            "search_tags": {"rule": SEARCH_TAG_RULE, "sections": tags},
            "near_duplicates": {
                "rule": NEAR_DUPLICATE_RULE,
                "scope": NEAR_DUPLICATE_SCOPE,
                "threshold": {"numerator": NEAR_DUPLICATE_NUMERATOR, "denominator": NEAR_DUPLICATE_DENOMINATOR},
                "pairs": pairs,
            },
            "decoys": decoys,
        }
