"""The search action: hybrid ranking of the knowledge base's chunks with the plain pgvector adapter.

ADR 0056, item 3 (the owner's choice for spike A-6): each search ranks the chunks twice under the same filters,
by pgvector cosine distance to the pinned embedder's vector of the query (the operator <=>) and by PostgreSQL
full text (configuration english, any word of the query, ts_rank with its default), and fuses the two rankings
by reciprocal rank fusion with k = 60; a section ranks by its best chunk. No framework vector store is used: the
vector travels as pgvector's text form through psycopg (pgvector_literal), which is all the adapter needs.

Filters (plan Section 4.3, "search with filters"; test-set specification 4.6): every search keeps the case's
vendor (and the payables policy, which has no vendor); the chooser picks the scope, either the text in force on
the invoice date (registered, countersigned, effective and not superseded on that date, the registry's filter
of ADR 0056, item 5) or every document of the vendor, registered or not, so that an unregistered document can
be read (ADR 0017, item 3f); and it may name a document kind.

The subject filter (code, from the need; subject_of): a search ranks only the sections that name the need's
subject, the rule by which the corpus is built (its search-tag rule, test-set specification 4.6): for an item
need, a section that names one of the need's items by number, ledger description or supplier part number, or
an agreement clause on prices (which defines the line references of the schedules); for a terms need, a clause
headed with its topic; for a policy need, the policy clause headed with its topic. A section that replaces a
schedule by reference ("Replacement of Schedule D") is never a search result: it is the schedule's version in
force and is reached by following the schedule's pointer through the registry (ADR 0017, item 3d), and a
section that names an item only by a line reference is reached through the clause that defines the line.

The query text is never a model's: code writes it from the need (query_text), with ledger values only.
"""

from __future__ import annotations

import datetime
import enum
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from .needs import EvidenceNeed, NeedKind

RRF_K = 60
CHUNK_POOL = 200
TOP_SECTIONS = 5
TEXT_CONFIGURATION = "english"


class SearchScope(enum.StrEnum):
    IN_FORCE_ON_INVOICE_DATE = "in_force_on_invoice_date"
    ANY_VENDOR_DOCUMENT = "any_vendor_document"


class DocumentKind(enum.StrEnum):
    ANY = "any"
    MASTER_AGREEMENT = "master_agreement"
    PRICE_SCHEDULE = "price_schedule"
    TERMS_SCHEDULE = "terms_schedule"
    AMENDMENT = "amendment"
    PAYABLES_POLICY = "payables_policy"
    PRICE_LIST = "price_list"


@dataclass(frozen=True)
class Subject:
    """What a search for a need may return: sections naming the items, or clauses headed with the topic."""

    item_patterns: tuple[str, ...] = ()
    item_phrases: tuple[str, ...] = ()
    agreement_prices: bool = False
    heading_pattern: str | None = None
    policy_only: bool = False


@dataclass(frozen=True)
class ItemFacts:
    """Ledger values of an invoiced item that a query may name: its number, description and supplier part."""

    item_number: str
    description: str | None = None
    vendor_part_number: str | None = None


QUERY_TEMPLATES: dict[NeedKind, str] = {
    NeedKind.UNIT_PRICE: "What is the unit price of {items} on {date}?",
    NeedKind.UNIT_CONVERSION: "How many units does one pack of {items} hold, and what is the unit price?",
    NeedKind.DISCOUNT_TERMS: "What are the payment terms and the early-payment discount for an invoice dated {date}?",
    NeedKind.FREIGHT_TERMS: "May the supplier invoice freight, carriage or delivery charges as a separate line?",
    NeedKind.TAX_TERMS: "May the supplier invoice sales tax, or is the buyer exempt from sales tax?",
    NeedKind.RECEIPT_POLICY: "Receipts and receiving status: the received quantity of a purchase-order line",
    NeedKind.DUPLICATE_POLICY: "Duplicates: an invoice of the same supplier that is paid with the same number",
    NeedKind.PO_POLICY: "Purchase-order matching: the purchase order an invoice is compared with",
    NeedKind.BANK_CHANGE_POLICY: "Bank-detail changes: remit-to bank details that differ from the supplier master",
}


def _item_phrase(item: ItemFacts) -> str:
    text = f"item {item.item_number}"
    if item.description:
        text += f", {item.description}"
    if item.vendor_part_number:
        text += f" (Supplier part number {item.vendor_part_number})"
    return text


def query_text(need: EvidenceNeed, items: Mapping[str, ItemFacts]) -> str:
    """The query of a search for a need, written by code from the need's kind and ledger values."""
    phrases = [_item_phrase(items.get(number, ItemFacts(number))) for number in need.item_numbers]
    return QUERY_TEMPLATES[need.kind].format(
        items="; ".join(phrases) or "the invoiced items", date=need.invoice_date.isoformat()
    )


HEADING_TOPICS: dict[NeedKind, str] = {
    NeedKind.DISCOUNT_TERMS: "payment",
    NeedKind.FREIGHT_TERMS: "freight|delivery",
    NeedKind.TAX_TERMS: "tax",
    NeedKind.RECEIPT_POLICY: "receipt",
    NeedKind.DUPLICATE_POLICY: "duplicate",
    NeedKind.PO_POLICY: "purchase-order|purchase order",
    NeedKind.BANK_CHANGE_POLICY: "bank",
}
POLICY_KINDS = frozenset(
    {NeedKind.RECEIPT_POLICY, NeedKind.DUPLICATE_POLICY, NeedKind.PO_POLICY, NeedKind.BANK_CHANGE_POLICY}
)


def subject_of(need: EvidenceNeed, items: Mapping[str, ItemFacts]) -> Subject:
    """The subject filter of a search for a need, written by code from the need and ledger values."""
    if need.kind in (NeedKind.UNIT_PRICE, NeedKind.UNIT_CONVERSION):
        patterns = tuple(f"(^|[^0-9]){number}([^0-9]|$)" for number in need.item_numbers)
        phrases: list[str] = []
        for number in need.item_numbers:
            facts = items.get(number)
            if facts is not None and facts.description:
                phrases.append(facts.description)
            if facts is not None and facts.vendor_part_number:
                phrases.append(facts.vendor_part_number)
        return Subject(item_patterns=patterns, item_phrases=tuple(phrases), agreement_prices=True)
    return Subject(heading_pattern=HEADING_TOPICS[need.kind], policy_only=need.kind in POLICY_KINDS)


def pgvector_literal(values: Sequence[float]) -> str:
    """pgvector's text form of a vector, such as [0.1,-0.2]; repr keeps every float exact."""
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


def fuse(rankings: Sequence[Sequence[uuid.UUID]], k: int = RRF_K, top: int = TOP_SECTIONS) -> list[uuid.UUID]:
    """Reciprocal rank fusion of section rankings; ties by best rank, then the earlier ranking, then id."""
    scores: dict[uuid.UUID, float] = {}
    best: dict[uuid.UUID, tuple[int, int]] = {}
    for index, ranked in enumerate(rankings):
        for rank, section_id in enumerate(ranked, 1):
            scores[section_id] = scores.get(section_id, 0.0) + 1.0 / (k + rank)
            best[section_id] = min(best.get(section_id, (rank, index)), (rank, index))
    ordered = sorted(scores, key=lambda section_id: (-scores[section_id], *best[section_id], str(section_id)))
    return ordered[:top]


def best_chunk_order(section_ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Section ids in the order of their best chunk."""
    return list(dict.fromkeys(section_ids))


_FROM = (
    "SELECT c.section_id FROM kb.chunks AS c JOIN kb.documents AS d ON d.document_id = c.document_id"
    " JOIN kb.sections AS h ON h.section_id = c.section_id"
)
_SELECT_VECTOR = _FROM
_SELECT_LEXICAL = (
    _FROM + " CROSS JOIN (SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery AS query"
    " FROM unnest(to_tsvector(%(config)s::regconfig, %(text)s))) AS q"
)
_GOVERNING_JOIN = " JOIN kb.registry AS r ON r.document_id = c.document_id"
_GOVERNING = (
    "r.countersigned AND r.effective_from <= %(day)s::date"
    " AND (r.effective_to IS NULL OR %(day)s::date < r.effective_to)"
    " AND NOT EXISTS (SELECT 1 FROM kb.registry AS s WHERE s.document_id = r.superseded_by"
    " AND s.effective_from <= %(day)s::date)"
)


def subject_sql(subject: Subject) -> str:
    """The subject filter as SQL over chunk c, document d and section h; parameters by name."""
    if subject.heading_pattern is not None:
        clause = "h.heading ~* %(heading)s"
        if subject.policy_only:
            clause += " AND d.doc_kind = 'payables_policy'"
        return clause
    parts = []
    if subject.item_patterns:
        parts.append("c.text ~ ANY(%(item_patterns)s::text[]) OR h.heading ~ ANY(%(item_patterns)s::text[])")
    if subject.item_phrases:
        parts.append(
            "EXISTS (SELECT 1 FROM unnest(%(item_phrases)s::text[]) AS p(phrase)"
            " WHERE strpos(lower(c.text), lower(p.phrase)) > 0)"
        )
    if subject.agreement_prices:
        parts.append("(d.doc_kind = 'master_agreement' AND h.heading ~* 'pric')")
    return "(" + " OR ".join(f"({part})" for part in parts) + ")" if parts else "TRUE"


def search_sql(ranker: str, scope: SearchScope, kind: DocumentKind, subject: Subject | None = None) -> str:
    """The ranking query of a ranker ("vector" or "lexical") under the filters; parameters by name."""
    if ranker not in ("vector", "lexical"):
        raise ValueError(f"unknown ranker {ranker}")
    select = _SELECT_VECTOR if ranker == "vector" else _SELECT_LEXICAL
    conditions = [
        "(c.vendor_id = %(vendor)s::uuid OR c.vendor_id IS NULL)",
        "h.heading !~ '^Replacement of Schedule '",
    ]
    if subject is not None:
        conditions.append(subject_sql(subject))
    if ranker == "vector":
        conditions.insert(0, "c.embedding IS NOT NULL")
    else:
        conditions.insert(0, "q.query IS NOT NULL AND to_tsvector(%(config)s::regconfig, c.text) @@ q.query")
    joins = ""
    if scope is SearchScope.IN_FORCE_ON_INVOICE_DATE:
        joins = _GOVERNING_JOIN
        conditions.append(_GOVERNING)
    if kind is not DocumentKind.ANY:
        conditions.append("d.doc_kind = %(kind)s")
    order = (
        "c.embedding <=> %(query)s::vector, c.chunk_id"
        if ranker == "vector"
        else "ts_rank(to_tsvector(%(config)s::regconfig, c.text), q.query) DESC, c.chunk_id"
    )
    return f"{select}{joins} WHERE {' AND '.join(conditions)} ORDER BY {order} LIMIT %(pool)s"


@dataclass(frozen=True)
class SearchOutcome:
    section_ids: tuple[uuid.UUID, ...]
    ranker: str


class SectionSearch(Protocol):
    def search(
        self,
        text: str,
        vendor_id: uuid.UUID,
        on: datetime.date,
        scope: SearchScope,
        kind: DocumentKind,
        subject: Subject | None = None,
        top: int = TOP_SECTIONS,
    ) -> SearchOutcome: ...


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class PostgresSectionSearch:
    """The hybrid search over kb.chunks as desk_rw; without an embedder it ranks by full text alone and says so."""

    label = "hybrid search: pgvector cosine distance and PostgreSQL full text, reciprocal rank fusion k=60"

    def __init__(
        self, database: Any, embedder: Embedder | None = None, loader: Callable[[], Embedder | None] | None = None
    ) -> None:
        self._database = database
        self._embedder = embedder
        self._loader = loader

    def _vectors(self) -> Embedder | None:
        """The embedder, loaded on the first search when a loader was given; None means full text alone."""
        if self._embedder is None and self._loader is not None:
            loader, self._loader = self._loader, None
            self._embedder = loader()
        return self._embedder

    def _ranked(self, connection: Any, sql: str, parameters: Mapping[str, Any]) -> list[uuid.UUID]:
        rows = connection.execute(sql, dict(parameters)).fetchall()
        return best_chunk_order([_uuid(row["section_id"] if isinstance(row, Mapping) else row[0]) for row in rows])

    def search(
        self,
        text: str,
        vendor_id: uuid.UUID,
        on: datetime.date,
        scope: SearchScope,
        kind: DocumentKind,
        subject: Subject | None = None,
        top: int = TOP_SECTIONS,
    ) -> SearchOutcome:
        parameters: dict[str, Any] = {
            "vendor": str(vendor_id),
            "day": on.isoformat(),
            "kind": kind.value,
            "pool": CHUNK_POOL,
            "config": TEXT_CONFIGURATION,
            "text": text,
            "item_patterns": list(subject.item_patterns) if subject is not None else [],
            "item_phrases": list(subject.item_phrases) if subject is not None else [],
            "heading": subject.heading_pattern if subject is not None else None,
        }
        rankings: list[list[uuid.UUID]] = []
        ranker = "lexical (no embedder)"
        with self._database.connect(autocommit=True) as connection:
            embedder = self._vectors()
            if embedder is not None:
                parameters["query"] = pgvector_literal(embedder.embed([text])[0])
                rankings.append(self._ranked(connection, search_sql("vector", scope, kind, subject), parameters))
                ranker = "hybrid"
            rankings.append(self._ranked(connection, search_sql("lexical", scope, kind, subject), parameters))
        if len(rankings) == 1:
            return SearchOutcome(tuple(rankings[0][:top]), ranker)
        return SearchOutcome(tuple(fuse(rankings, RRF_K, top)), ranker)


def _uuid(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
