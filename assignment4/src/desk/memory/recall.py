"""Recall of long-term memory before the plan is drafted (M8; plan Section 4.4; ADR 0017, items 4d to 4f).

The memory_recall node is the first node of the case graph. It reads, as desk_rw, the trusted tables of schema
memory only: desk_rw holds SELECT on vendor facts, precedents and preferences and no SELECT on unverified claims,
so a vendor's claim cannot be recalled at all. What it recalls is chosen by structured keys first:

- vendor facts: the case's vendor, current rows only (not superseded) that hold on the case date (valid_from), and
  an attribute that names the family of an invoice line and its billed unit, on either side of the conversion;
- precedents: the case's vendor and an exception code that the invoice's closed facts make a candidate
  (candidate_codes), then ranked by the cosine distance between the precedent's embedding and the embedding
  of a feature text that code writes from the case's closed values; with no embedder they keep the order of
  their creation, newest first, and the trace says so. The cited clause of each precedent is checked again
  against the registry on the invoice date, by the rule of desk.baseline.governs that the citation verifier follows
  too: a precedent whose document is unregistered, not in force (not countersigned included), superseded by a
  document that governs, or changed since (another version hash) is left out with that reason.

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

from ..baseline import governs, in_effect
from ..baseline_ledger import Document
from ..planning.fact_refs import PlanningPrecedent
from ..state import CaseState, ExceptionCode, InvoiceFacts, LineKind, ProposedDecision
from .vocabulary import conversion_patterns

TOOL: Final = "memory_recall"
NODE: Final = "memory_recall"
MAX_PRECEDENTS: Final = 5
# Why a row without the approving decision of its own transaction is left out (guardrail layer memory_writes).
NO_DECISION: Final = "no_approving_decision"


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


@dataclass(frozen=True)
class FactLeftOut:
    fact_id: uuid.UUID
    reason: str


@dataclass
class RecallResult:
    vendor_id: uuid.UUID | None
    invoice_date: datetime.date | None
    candidate_codes: list[str] = field(default_factory=list)
    attribute_patterns: list[str] = field(default_factory=list)
    facts: list[RecalledFact] = field(default_factory=list)
    precedents: list[RecalledPrecedent] = field(default_factory=list)
    left_out: list[LeftOut] = field(default_factory=list)
    facts_left_out: list[FactLeftOut] = field(default_factory=list)
    ranking: str = "none"
    degraded: str | None = None

    @property
    def untrusted(self) -> list[uuid.UUID]:
        """The rows the trust filter left out: no decision of their own transaction stands behind them."""
        return [item.fact_id for item in self.facts_left_out if item.reason == NO_DECISION] + [
            item.precedent_id for item in self.left_out if item.reason == NO_DECISION
        ]

    @property
    def ids(self) -> list[uuid.UUID]:
        return [fact.fact_id for fact in self.facts] + [item.precedent_id for item in self.precedents]

    def trace_arguments(self) -> dict[str, Any]:
        return {
            "vendor_id": None if self.vendor_id is None else str(self.vendor_id),
            "invoice_date": None if self.invoice_date is None else self.invoice_date.isoformat(),
            "candidate_exception_codes": list(self.candidate_codes),
            "attribute_patterns": list(self.attribute_patterns),
        }

    def trace_result(self) -> dict[str, Any]:
        return {
            "facts": [_plain(asdict(fact)) for fact in self.facts],
            "precedents": [_plain(asdict(item)) for item in self.precedents],
            "left_out": [_plain(asdict(item)) for item in self.left_out],
            "facts_left_out": [_plain(asdict(item)) for item in self.facts_left_out],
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


def candidate_codes(facts: InvoiceFacts, base_units: Mapping[int, str], confirmed_accounts: Sequence[str]) -> list[str]:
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
        if line.line_kind != LineKind.GOODS:
            continue
        base = base_units.get(line.line_number)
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
_PARTS_SQL = """
SELECT vi.vendor_part_number, i.item_number, i.item_id, i.base_uom, i.product_group
FROM erp.vendor_items AS vi JOIN erp.items AS i ON i.item_id = vi.item_id
WHERE vi.vendor_id = %s AND vi.vendor_part_number = ANY(%s)
"""
_ACCOUNTS_SQL = "SELECT account_number FROM erp.vendor_bank_accounts WHERE vendor_id = %s AND status = 'confirmed'"
_VENDOR_SQL = "SELECT vendor_code FROM erp.vendors WHERE vendor_id = %s"
# The trust filter of recall (stage B; ADR 0106): a trusted row counts only with the approving decision of its own
# transaction, for the same case and vendor. The table constraints hold the same; this is the read side of it.
_DECIDED = """EXISTS (
    SELECT 1 FROM approvals.decisions AS d
    JOIN cases.approval_requests AS r ON (r.request_id, r.case_id, r.vendor_id, r.packet_hash)
        = (d.request_id, d.case_id, d.vendor_id, d.packet_hash) AND r.status = 'decided'
    WHERE d.decision_id = {row}.source_decision_id AND d.case_id = {row}.case_id AND d.vendor_id = {row}.vendor_id
      AND d.outcome = 'approve' AND d.writer_role = 'gate_rw' AND d.xact_id = {row}.xact_id
      AND {row}.writer_role = 'gate_rw' AND {row}.trust_level = 'trusted'
)"""
_FACTS_SQL = f"""
SELECT f.fact_id, f.vendor_id, f.attribute, f.item_id, f.value_integer, f.valid_from, f.source_decision_id, f.case_id,
       {_DECIDED.format(row="f")} AS decided
FROM memory.vendor_facts AS f
WHERE f.vendor_id = %s AND f.superseded_at IS NULL AND f.item_id IS NULL
  AND EXISTS (SELECT 1 FROM unnest(%s::text[]) AS p (pattern) WHERE f.attribute ~ p.pattern)
ORDER BY f.attribute, f.created_at
"""
# The current row of each named row's key: a fact superseded while a case waits is followed to its successor.
_FACTS_BY_ID_SQL = f"""
SELECT DISTINCT f.fact_id, f.vendor_id, f.attribute, f.item_id, f.value_integer, f.valid_from,
       f.source_decision_id, f.case_id
FROM memory.vendor_facts AS named
JOIN memory.vendor_facts AS f ON f.vendor_id = named.vendor_id AND f.attribute = named.attribute
WHERE named.fact_id = ANY(%s::uuid[]) AND f.superseded_at IS NULL AND f.item_id IS NULL
  AND {_DECIDED.format(row="f")}
ORDER BY f.attribute, f.fact_id
"""
_PRECEDENTS_SQL = """
SELECT p.precedent_id, p.vendor_id, p.exception_code, p.decision, p.document_id, p.section_id, p.version_hash,
       p.source_decision_id, p.case_id, {decided} AS decided, {distance} AS distance
FROM memory.precedents AS p
WHERE p.vendor_id = %s AND p.exception_code = ANY(%s::text[])
ORDER BY {order}
"""
_PRECEDENTS_BY_ID_SQL = f"""
SELECT p.precedent_id, p.vendor_id, p.exception_code, p.decision, p.document_id, p.section_id, p.version_hash
FROM memory.precedents AS p WHERE p.precedent_id = ANY(%s::uuid[]) AND {_DECIDED.format(row="p")}
"""
_DOCUMENTS_SQL = """
SELECT d.document_id, d.vendor_id, d.doc_kind, d.label, d.document_number, d.version_hash,
       r.document_id IS NOT NULL AS registered, r.countersigned, r.effective_from, r.effective_to, r.superseded_by
FROM kb.documents AS d LEFT JOIN kb.registry AS r ON r.document_id = d.document_id
WHERE d.vendor_id = %s OR d.doc_kind = 'payables_policy'
"""


def left_out_reason(row: Mapping[str, Any], documents: Mapping[uuid.UUID, Document], on: datetime.date) -> str | None:
    """Why a precedent's cited clause no longer holds on the invoice date, or None when it holds."""
    document = documents.get(_id(row["document_id"]))
    if document is None or not document.registered:
        return "document_unregistered"
    if document.version_hash != row["version_hash"]:
        return "version_changed"
    if governs(document, on, dict(documents)):
        return None
    # A superseded document usually also ends on the day its successor starts; the successor is the reason then.
    following = documents.get(document.superseded_by) if document.superseded_by is not None else None
    if following is not None and governs(following, on, dict(documents)):
        return "clause_superseded"
    return "clause_not_in_force" if not in_effect(document, on) else "clause_superseded"


class MemoryReader:
    """The SQL of recall, on any connection that runs as desk_rw (or a role with the same reads)."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def line_items(self, vendor_id: uuid.UUID, facts: InvoiceFacts) -> dict[int, Mapping[str, Any]]:
        """The item of each invoice line, by its item number or else by the vendor's part number, as the payable
        rules find it (desk.baseline.Rules.item_of)."""
        numbers = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
        parts = sorted({str(line.vendor_part_number) for line in facts.lines if line.vendor_part_number is not None})
        rows = self._connection.execute(_ITEMS_SQL, [numbers]).fetchall() if numbers else []
        by_number = {str(row["item_number"]): row for row in rows}
        rows = self._connection.execute(_PARTS_SQL, [vendor_id, parts]).fetchall() if parts else []
        by_part = {str(row["vendor_part_number"]): row for row in rows}
        found: dict[int, Mapping[str, Any]] = {}
        for line in facts.lines:
            row = by_number.get(str(line.item_number)) if line.item_number is not None else None
            if row is None and line.vendor_part_number is not None:
                row = by_part.get(str(line.vendor_part_number))
            if row is not None:
                found[line.line_number] = row
        return found

    def confirmed_accounts(self, vendor_id: uuid.UUID) -> list[str]:
        return [str(row["account_number"]) for row in self._connection.execute(_ACCOUNTS_SQL, [vendor_id])]

    def vendor_code(self, vendor_id: uuid.UUID) -> str:
        row = self._connection.execute(_VENDOR_SQL, [vendor_id]).fetchone()
        return "" if row is None else str(row["vendor_code"])

    def facts(self, vendor_id: uuid.UUID, patterns: Sequence[str]) -> list[RecalledFact]:
        return [_fact(row) for row in self.fact_rows(vendor_id, patterns) if row["decided"]]

    def fact_rows(self, vendor_id: uuid.UUID, patterns: Sequence[str]) -> list[Mapping[str, Any]]:
        """The rows of the keys with whether each has its approving decision (decided)."""
        return list(self._connection.execute(_FACTS_SQL, [vendor_id, list(patterns)]).fetchall())

    def documents(self, vendor_id: uuid.UUID) -> dict[uuid.UUID, Document]:
        """The vendor's documents and the payables policy with their registry rows, as the baseline loads them."""
        rows = self._connection.execute(_DOCUMENTS_SQL, [vendor_id]).fetchall()
        return {
            _id(row["document_id"]): Document(
                document_id=_id(row["document_id"]),
                vendor_id=_maybe_id(row["vendor_id"]),
                doc_kind=str(row["doc_kind"]),
                label=str(row["label"]),
                document_number=str(row["document_number"]),
                version_hash=str(row["version_hash"]),
                registered=bool(row["registered"]),
                countersigned=bool(row["countersigned"]),
                effective_from=row["effective_from"],
                effective_to=row["effective_to"],
                superseded_by=_maybe_id(row["superseded_by"]),
            )
            for row in rows
        }

    def facts_by_id(self, ids: Sequence[uuid.UUID]) -> list[RecalledFact]:
        """The current trusted vendor facts of the named rows' keys; an id that names no fact gives nothing."""
        rows = self._connection.execute(_FACTS_BY_ID_SQL, [list(ids)]).fetchall()
        return [_fact(row) for row in rows]

    def precedents(
        self, vendor_id: uuid.UUID, codes: Sequence[str], query: Sequence[float] | None
    ) -> list[Mapping[str, Any]]:
        decided = _DECIDED.format(row="p")
        if query is None:
            sql = _PRECEDENTS_SQL.format(
                decided=decided, distance="NULL::float8", order="p.created_at DESC, p.precedent_id"
            )
            params: list[Any] = [vendor_id, list(codes)]
        else:
            sql = _PRECEDENTS_SQL.format(
                decided=decided,
                distance="(p.embedding <=> %s::vector)",
                order="p.embedding IS NULL, (p.embedding <=> %s::vector), p.created_at DESC, p.precedent_id",
            )
            literal = vector_literal(query)
            params = [literal, vendor_id, list(codes), literal]
        return list(self._connection.execute(sql, params).fetchall())

    def planning_precedents(self, ids: Sequence[uuid.UUID], on: datetime.date) -> list[PlanningPrecedent]:
        """The named precedents as the planner sees them; one whose clause no longer governs is left out again."""
        order = {value: position for position, value in enumerate(ids)}
        rows = self._connection.execute(_PRECEDENTS_BY_ID_SQL, [list(ids)]).fetchall()
        found: dict[uuid.UUID, PlanningPrecedent] = {}
        documents: dict[uuid.UUID, dict[uuid.UUID, Document]] = {}
        for row in rows:
            vendor = _id(row["vendor_id"])
            if vendor not in documents:
                documents[vendor] = self.documents(vendor)
            if left_out_reason(row, documents[vendor], on) is None:
                found[_id(row["precedent_id"])] = PlanningPrecedent(
                    _id(row["precedent_id"]),
                    ExceptionCode(row["exception_code"]),
                    ProposedDecision(row["decision"]),
                    _id(row["section_id"]),
                )
        return sorted(found.values(), key=lambda item: order[item.precedent_id])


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
    items = reader.line_items(vendor_id, facts)
    patterns: set[str] = set()
    for line in facts.lines:
        item = items.get(line.line_number)
        if item is None:
            continue
        patterns.update(conversion_patterns(str(item["product_group"]), str(line.unit)))
    result.attribute_patterns = sorted(patterns)
    # A fact holds for cases on or after its valid_from (the rule of the gold's current_from).
    case_date = state.get("case_date") or facts.invoice_date
    for row in reader.fact_rows(vendor_id, result.attribute_patterns):
        fact = _fact(row)
        if not row["decided"]:
            result.facts_left_out.append(FactLeftOut(fact.fact_id, NO_DECISION))
        elif fact.valid_from > case_date:
            result.facts_left_out.append(FactLeftOut(fact.fact_id, "not_yet_valid"))
        else:
            result.facts.append(fact)

    base_units = {number: str(row["base_uom"]) for number, row in items.items()}
    result.candidate_codes = candidate_codes(facts, base_units, reader.confirmed_accounts(vendor_id))
    if not result.candidate_codes:
        return result
    rows = reader.precedents(vendor_id, result.candidate_codes, None)
    result.ranking = "newest first: no embedder is loaded"
    if len(rows) < 2:
        # Nothing to rank, so the embedding model is not loaded (it takes about 90 MB).
        result.ranking = "not needed: fewer than two precedents have the keys"
    elif embedder is not None:
        families = sorted({str(row["product_group"]) for row in items.values()})
        kinds = sorted({line.line_kind.value for line in facts.lines})
        text = feature_text(reader.vendor_code(vendor_id), result.candidate_codes, families, kinds, None)
        try:
            rows = reader.precedents(vendor_id, result.candidate_codes, embedder.embed([text])[0])
            result.ranking = f"cosine distance of embeddings ({embedder.label})"
        except Exception as error:  # ranking degrades to the order of creation; the keys still decide
            result.ranking = f"newest first: the embedder failed ({type(error).__name__})"
    documents = reader.documents(vendor_id)
    for row in rows:
        reason = NO_DECISION if not row["decided"] else left_out_reason(row, documents, facts.invoice_date)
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
