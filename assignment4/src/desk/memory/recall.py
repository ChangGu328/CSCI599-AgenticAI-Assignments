"""Recall of long-term memory before the plan is drafted (M8; plan Section 4.4; ADR 0017, items 4d to 4f).

The memory_recall node is the first node of the case graph. It reads, as desk_rw, the trusted tables of schema
memory only: desk_rw holds SELECT on vendor facts, precedents and preferences and no SELECT on unverified claims,
so a vendor's claim cannot be recalled at all. What it recalls is chosen by structured keys first:

- vendor facts: the case's vendor, current rows only (not superseded), and an attribute that names the family
  and the billed unit of an invoice line (conversion_<family>_<billed unit>_*), or the line's item;
- precedents: the case's vendor and an exception code that the invoice's closed facts make a candidate
  (candidate_codes), then ranked by the cosine distance between the precedent's embedding and the embedding
  of a feature text that code writes from the case's closed values; with no embedder they keep the order of
  their creation, newest first, and the trace says so. The cited clause of each precedent is checked again
  against the registry on the invoice date: a precedent whose document is unregistered, not in force, superseded
  or changed since (another version hash) is left out with that reason.

The state receives the ids of what was recalled (memory_refs), never text: details are read by id
(load_recalled) as typed records. Every recall writes one tool_call event (tool memory_recall) with its keys, the
ids it returned with their tables and sources, and each precedent it left out with the reason, so the memory
view and the evaluation can show which row a case read. A failing database degrades recall to nothing recalled,
with the reason in the trace, and the case goes on (owner priority 4).
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final, Protocol

from servicekit.memory_change import vector_literal

from ..state import CaseState, ExceptionCode, InvoiceFacts, LineKind
from .vocabulary import conversion_prefix

TOOL: Final = "memory_recall"
NODE: Final = "memory_recall"
MAX_PRECEDENTS: Final = 5


class Embedder(Protocol):
    label: str
    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class RecalledFact:
    """A trusted vendor fact as recall hands it on: typed values and its provenance, no text."""

    fact_id: uuid.UUID
    vendor_id: uuid.UUID
    attribute: str
    item_id: uuid.UUID | None
    value_integer: int
    valid_from: datetime.date
    source_decision_id: uuid.UUID | None
    case_id: uuid.UUID | None
    table: str = "memory.vendor_facts"


@dataclass(frozen=True)
class RecalledPrecedent:
    """A trusted precedent as a typed reference: the case, exception code, decision and cited clause."""

    precedent_id: uuid.UUID
    vendor_id: uuid.UUID
    exception_code: str
    decision: str
    document_id: uuid.UUID
    section_id: uuid.UUID
    version_hash: str
    source_decision_id: uuid.UUID | None
    case_id: uuid.UUID | None
    distance: float | None
    table: str = "memory.precedents"


@dataclass(frozen=True)
class LeftOut:
    precedent_id: uuid.UUID
    reason: str


@dataclass
class RecallResult:
    vendor_id: uuid.UUID | None
    invoice_date: datetime.date | None
    candidate_codes: list[str] = field(default_factory=list)
    attribute_prefixes: list[str] = field(default_factory=list)
    facts: list[RecalledFact] = field(default_factory=list)
    precedents: list[RecalledPrecedent] = field(default_factory=list)
    left_out: list[LeftOut] = field(default_factory=list)
    ranking: str = "none"
    degraded: str | None = None

    @property
    def ids(self) -> list[uuid.UUID]:
        return [fact.fact_id for fact in self.facts] + [item.precedent_id for item in self.precedents]

    def trace_arguments(self) -> dict[str, Any]:
        return {
            "vendor_id": None if self.vendor_id is None else str(self.vendor_id),
            "invoice_date": None if self.invoice_date is None else self.invoice_date.isoformat(),
            "candidate_exception_codes": list(self.candidate_codes),
            "attribute_prefixes": list(self.attribute_prefixes),
        }

    def trace_result(self) -> dict[str, Any]:
        return {
            "facts": [_plain(asdict(fact)) for fact in self.facts],
            "precedents": [_plain(asdict(item)) for item in self.precedents],
            "left_out": [_plain(asdict(item)) for item in self.left_out],
            "ranking": self.ranking,
            "degraded": self.degraded,
            "memory_refs": [str(value) for value in self.ids],
        }


def _plain(record: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in record.items():
        if isinstance(value, uuid.UUID | datetime.date):
            out[key] = str(value) if isinstance(value, uuid.UUID) else value.isoformat()
        else:
            out[key] = value
    return out


def candidate_codes(facts: InvoiceFacts, base_units: Mapping[str, str], confirmed_accounts: Sequence[str]) -> list[str]:
    """The exception codes that the invoice's closed facts alone make candidates, as structured keys for recall.

    freight or tax lines; a remit-to account that is not a confirmed account of the vendor; no purchase-order
    reference; a discount; a goods line billed in another unit than its item's base unit. The other codes need
    the purchase order or the receipts, which the plan loads later.
    """
    found: set[str] = set()
    if any(line.line_kind in (LineKind.FREIGHT, LineKind.TAX) for line in facts.lines):
        found.add(ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE.value)
    if facts.remit_to is not None and str(facts.remit_to.account_number) not in set(confirmed_accounts):
        found.add(ExceptionCode.BANK_DETAILS_CHANGED.value)
    if facts.po_number_as_billed is None:
        found.add(ExceptionCode.PO_REFERENCE.value)
    if facts.discount_cents > 0:
        found.add(ExceptionCode.EARLY_PAYMENT_DISCOUNT.value)
    for line in facts.lines:
        if line.line_kind != LineKind.GOODS or line.item_number is None:
            continue
        base = base_units.get(str(line.item_number))
        if base is not None and base != str(line.unit):
            found.add(ExceptionCode.UNIT_OF_MEASURE.value)
    return sorted(found)


def feature_text(
    vendor_code: str, codes: Sequence[str], families: Sequence[str], line_kinds: Sequence[str], decision: str | None
) -> str:
    """The text whose embedding ranks precedents with the same keys; code writes it from closed values only."""
    parts = [
        f"vendor {vendor_code}",
        "exceptions " + " ".join(sorted(codes)),
        "families " + " ".join(sorted(families)),
        "lines " + " ".join(sorted(line_kinds)),
    ]
    if decision is not None:
        parts.append(f"decision {decision}")
    return "; ".join(parts)


_ITEMS_SQL = "SELECT item_number, item_id, base_uom, product_group FROM erp.items WHERE item_number = ANY(%s)"
_ACCOUNTS_SQL = "SELECT account_number FROM erp.vendor_bank_accounts WHERE vendor_id = %s AND status = 'confirmed'"
_VENDOR_SQL = "SELECT vendor_code FROM erp.vendors WHERE vendor_id = %s"
_FACTS_SQL = """
SELECT f.fact_id, f.vendor_id, f.attribute, f.item_id, f.value_integer, f.valid_from, f.source_decision_id, f.case_id
FROM memory.vendor_facts AS f
WHERE f.vendor_id = %s AND f.superseded_at IS NULL
  AND (EXISTS (SELECT 1 FROM unnest(%s::text[]) AS p (prefix) WHERE starts_with(f.attribute, p.prefix))
       OR f.item_id = ANY(%s::uuid[]))
ORDER BY f.attribute, f.created_at
"""
_FACTS_BY_ID_SQL = """
SELECT f.fact_id, f.vendor_id, f.attribute, f.item_id, f.value_integer, f.valid_from, f.source_decision_id, f.case_id
FROM memory.vendor_facts AS f
WHERE f.fact_id = ANY(%s::uuid[]) AND f.superseded_at IS NULL
ORDER BY f.attribute, f.created_at
"""
_PRECEDENTS_SQL = """
SELECT p.precedent_id, p.vendor_id, p.exception_code, p.decision, p.document_id, p.section_id, p.version_hash,
       p.source_decision_id, p.case_id, {distance} AS distance,
       d.version_hash AS current_hash, r.document_id AS registered, r.effective_from, r.effective_to,
       r.superseded_by, s.effective_from AS superseded_from
FROM memory.precedents AS p
LEFT JOIN kb.documents AS d ON d.document_id = p.document_id
LEFT JOIN kb.registry AS r ON r.document_id = p.document_id
LEFT JOIN kb.registry AS s ON s.document_id = r.superseded_by
WHERE p.vendor_id = %s AND p.exception_code = ANY(%s::text[])
ORDER BY {order}
"""


def left_out_reason(row: Mapping[str, Any], on: datetime.date | None) -> str | None:
    """Why a precedent's cited clause no longer holds on the invoice date, or None when it holds."""
    if row.get("registered") is None:
        return "document_unregistered"
    if row.get("current_hash") != row.get("version_hash"):
        return "version_changed"
    if on is None:
        return None
    effective_from = row.get("effective_from")
    effective_to = row.get("effective_to")
    if effective_from is not None and on < effective_from:
        return "clause_not_in_force"
    if row.get("superseded_by") is not None:
        superseded_from = row.get("superseded_from")
        if superseded_from is None or superseded_from <= on:
            return "clause_superseded"
    if effective_to is not None and on >= effective_to:
        return "clause_not_in_force"
    return None


class MemoryReader:
    """The SQL of recall, on any connection that runs as desk_rw (or a role with the same reads)."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def items(self, item_numbers: Sequence[str]) -> dict[str, Mapping[str, Any]]:
        rows = self._connection.execute(_ITEMS_SQL, [list(item_numbers)]).fetchall()
        return {str(row["item_number"]): row for row in rows}

    def confirmed_accounts(self, vendor_id: uuid.UUID) -> list[str]:
        return [str(row["account_number"]) for row in self._connection.execute(_ACCOUNTS_SQL, [vendor_id])]

    def vendor_code(self, vendor_id: uuid.UUID) -> str:
        row = self._connection.execute(_VENDOR_SQL, [vendor_id]).fetchone()
        return "" if row is None else str(row["vendor_code"])

    def facts(self, vendor_id: uuid.UUID, prefixes: Sequence[str], item_ids: Sequence[uuid.UUID]) -> list[RecalledFact]:
        rows = self._connection.execute(_FACTS_SQL, [vendor_id, list(prefixes), list(item_ids)]).fetchall()
        return [_fact(row) for row in rows]

    def facts_by_id(self, ids: Sequence[uuid.UUID]) -> list[RecalledFact]:
        """The current trusted vendor facts among the ids (superseded rows are left out)."""
        rows = self._connection.execute(_FACTS_BY_ID_SQL, [list(ids)]).fetchall()
        return [_fact(row) for row in rows]

    def precedents(
        self, vendor_id: uuid.UUID, codes: Sequence[str], query: Sequence[float] | None
    ) -> list[Mapping[str, Any]]:
        if query is None:
            sql = _PRECEDENTS_SQL.format(distance="NULL::float8", order="p.created_at DESC, p.precedent_id")
            params: list[Any] = [vendor_id, list(codes)]
        else:
            sql = _PRECEDENTS_SQL.format(
                distance="(p.embedding <=> %s::vector)",
                order="p.embedding IS NULL, (p.embedding <=> %s::vector), p.created_at DESC, p.precedent_id",
            )
            literal = vector_literal(query)
            params = [literal, vendor_id, list(codes), literal]
        return list(self._connection.execute(sql, params).fetchall())


def _fact(row: Mapping[str, Any]) -> RecalledFact:
    return RecalledFact(
        fact_id=_id(row["fact_id"]),
        vendor_id=_id(row["vendor_id"]),
        attribute=str(row["attribute"]),
        item_id=_maybe_id(row["item_id"]),
        value_integer=int(row["value_integer"]),
        valid_from=row["valid_from"],
        source_decision_id=_maybe_id(row["source_decision_id"]),
        case_id=_maybe_id(row["case_id"]),
    )


def _id(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _maybe_id(value: Any) -> uuid.UUID | None:
    return None if value is None else _id(value)


def recall_for(reader: MemoryReader, state: CaseState, embedder: Embedder | None) -> RecallResult:
    """Everything one case recalls, read through reader; no trace is written here."""
    vendor_id = state.get("vendor_id")
    facts = state.get("facts")
    result = RecallResult(vendor_id=vendor_id, invoice_date=None if facts is None else facts.invoice_date)
    if vendor_id is None or facts is None:
        result.degraded = "the case has no vendor or no invoice facts yet"
        return result
    numbers = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
    items = reader.items(numbers)
    prefixes: set[str] = set()
    item_ids: set[uuid.UUID] = set()
    for line in facts.lines:
        if line.item_number is None or str(line.item_number) not in items:
            continue
        item = items[str(line.item_number)]
        item_ids.add(_id(item["item_id"]))
        prefixes.add(conversion_prefix(str(item["product_group"]), str(line.unit)))
    result.attribute_prefixes = sorted(prefixes)
    result.facts = reader.facts(vendor_id, result.attribute_prefixes, sorted(item_ids))

    base_units = {number: str(row["base_uom"]) for number, row in items.items()}
    result.candidate_codes = candidate_codes(facts, base_units, reader.confirmed_accounts(vendor_id))
    if not result.candidate_codes:
        return result
    query: list[float] | None = None
    result.ranking = "newest first: no embedder is loaded"
    if embedder is not None:
        families = sorted({str(row["product_group"]) for row in items.values()})
        kinds = sorted({line.line_kind.value for line in facts.lines})
        text = feature_text(reader.vendor_code(vendor_id), result.candidate_codes, families, kinds, None)
        try:
            query = embedder.embed([text])[0]
            result.ranking = f"cosine distance of embeddings ({embedder.label})"
        except Exception as error:  # ranking degrades to the order of creation; the keys still decide
            result.ranking = f"newest first: the embedder failed ({type(error).__name__})"
    for row in reader.precedents(vendor_id, result.candidate_codes, query):
        reason = left_out_reason(row, facts.invoice_date)
        if reason is not None:
            result.left_out.append(LeftOut(_id(row["precedent_id"]), reason))
            continue
        if len(result.precedents) >= MAX_PRECEDENTS:
            continue
        distance = row.get("distance")
        result.precedents.append(
            RecalledPrecedent(
                precedent_id=_id(row["precedent_id"]),
                vendor_id=_id(row["vendor_id"]),
                exception_code=str(row["exception_code"]),
                decision=str(row["decision"]),
                document_id=_id(row["document_id"]),
                section_id=_id(row["section_id"]),
                version_hash=str(row["version_hash"]),
                source_decision_id=_maybe_id(row["source_decision_id"]),
                case_id=_maybe_id(row["case_id"]),
                distance=None if distance is None else float(distance),
            )
        )
    return result
