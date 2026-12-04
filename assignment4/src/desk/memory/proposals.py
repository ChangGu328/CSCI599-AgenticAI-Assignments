"""The proposed memory change of an approval request, computed by code (M8; ADR 0017, items 4b, 4d and 4e).

No model writes memory: the change is computed here from the case's closed values, before the approval request
is written, and it reaches a trusted table only through the controller's decision in gate. Two kinds:

- a vendor fact for each unit conversion that a vendor confirmed during the case and the case used
  (ConfirmedConversion, from a ConversionSource), keyed by vendor and attribute, with the factor, the case date
  as valid_from and the claim it rests on;
- a precedent for each exception code of the proposal with a verified citation whose section heading belongs to
  that code (CODE_HEADINGS): vendor, exception code, decision and the cited clause by document, section and
  version hash, with an embedding of a feature text that code writes (desk.memory.recall.feature_text).

The rows are written to cases.memory_proposals, insert-if-absent under (case, plan version, ordinal), and read
back; the digest of what was read back (servicekit.memory_change) goes into the packet hash, so the controller's
decision is bound to the change gate will write.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from servicekit.memory_change import PROPOSALS_SQL, bound_memory_change, canonical, vector_literal

from ..state import ApprovalRoute, CaseState, Citation, ProposedDecision
from .claims import UnitConversionStatement
from .recall import Embedder, feature_text

# The words of a cited section's heading that tie it to an exception code, hyphens read as spaces; a code whose own
# citation has none of them gets no precedent. A replaced schedule carries only its replacement's heading and a later
# price section only "Further products", so the codes whose terms stand in a schedule accept those headings too.
CODE_HEADINGS: Final[Mapping[str, tuple[str, ...]]] = {
    "freight_or_tax_not_billable": ("freight", "tax"),
    "early_payment_discount": ("payment", "discount"),
    "unit_of_measure": ("price", "pack", "unit"),
    "volume_tier": ("volume", "price", "tier"),
    "price_above_contract": ("price",),
    "superseding_amendment": ("price",),
    "partial_receipt": ("receipt",),
    "quantity_over_receipt": ("receipt", "quantit"),
    "duplicate": ("duplicate",),
    "po_reference": ("purchase order", "order reference"),
    "bank_details_changed": ("bank",),
}
SCHEDULE_HEADINGS: Final = ("replacement", "further products")
IN_SCHEDULES: Final = frozenset(
    {
        "freight_or_tax_not_billable",
        "early_payment_discount",
        "unit_of_measure",
        "volume_tier",
        "price_above_contract",
        "superseding_amendment",
    }
)


class StaleProposalError(RuntimeError):
    """Rows of an earlier run of this plan version differ from the change computed now, and no request binds them."""


INSERT_PROPOSAL: Final = (
    "INSERT INTO cases.memory_proposals (case_id, plan_version, ordinal, kind, vendor_id, attribute, item_id,"
    " source_item_id, value_integer, valid_from, source_claim_id, exception_code, decision, document_id, section_id,"
    " version_hash, embedding, embedding_model)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s)"
    " ON CONFLICT (case_id, plan_version, ordinal) DO NOTHING"
)
_BOUND_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM cases.approval_requests WHERE case_id = %s AND plan_version = %s) AS bound"
)
_HEADINGS_SQL: Final = "SELECT section_id, heading FROM kb.sections WHERE section_id = ANY(%s::uuid[])"
_CONTEXT_SQL: Final = """
SELECT v.vendor_code,
       COALESCE(array_agg(DISTINCT i.product_group) FILTER (WHERE i.product_group IS NOT NULL), '{}') AS families
FROM erp.vendors AS v
LEFT JOIN erp.items AS i ON i.item_number = ANY(%s)
WHERE v.vendor_id = %s
GROUP BY v.vendor_code
"""


@dataclass(frozen=True)
class ConfirmedConversion:
    """A unit conversion a vendor confirmed in this case and the case used, with the claim that recorded it."""

    statement: UnitConversionStatement
    claim_id: uuid.UUID
    source_item_id: uuid.UUID | None
    item_number: str | None = None


class ConversionSource(Protocol):
    def confirmed_conversions(self, state: CaseState) -> list[ConfirmedConversion]: ...


# The lines whose payable rests on the vendor's record in this case: (item number, billed unit, order units per billed
# unit). None when this process computed no payable for the case (a segment that starts after it).
type UsedFactors = Callable[[CaseState], frozenset[tuple[str, str, int]] | None]


class NoConversionSource:
    """No vendor channel yet: no conversion is ever confirmed (the vendor contact arrives with M7)."""

    label = "no vendor channel (M7)"

    def confirmed_conversions(self, state: CaseState) -> list[ConfirmedConversion]:
        return []


@dataclass(frozen=True)
class ProposalRow:
    kind: str
    vendor_id: uuid.UUID
    attribute: str | None = None
    item_id: uuid.UUID | None = None
    source_item_id: uuid.UUID | None = None
    value_integer: int | None = None
    valid_from: datetime.date | None = None
    source_claim_id: uuid.UUID | None = None
    exception_code: str | None = None
    decision: str | None = None
    document_id: uuid.UUID | None = None
    section_id: uuid.UUID | None = None
    version_hash: str | None = None
    embedding: tuple[float, ...] | None = None
    embedding_model: str | None = None


def fact_rows(
    vendor_id: uuid.UUID, case_date: datetime.date, conversions: Sequence[ConfirmedConversion]
) -> list[ProposalRow]:
    """One vendor-fact proposal per distinct attribute. A fact holds for every item of the family, so confirmations of
    one attribute that disagree (two items, two pack sizes) propose none; each stays a claim."""
    factors: dict[str, set[int]] = {}
    for conversion in conversions:
        factors.setdefault(conversion.statement.attribute, set()).add(conversion.statement.factor)
    rows: dict[str, ProposalRow] = {}
    for conversion in conversions:
        statement = conversion.statement
        attribute = statement.attribute
        if attribute in rows or len(factors[attribute]) > 1:
            continue
        rows[attribute] = ProposalRow(
            kind="vendor_fact",
            vendor_id=vendor_id,
            attribute=attribute,
            item_id=None,
            source_item_id=conversion.source_item_id,
            value_integer=statement.factor,
            valid_from=case_date,
            source_claim_id=conversion.claim_id,
        )
    return [rows[key] for key in sorted(rows)]


def section_for(code: str, citations: Sequence[Citation], headings: Mapping[uuid.UUID, str]) -> Citation | None:
    """The citation of the code's own need, which the proposal cites first, when it is verified and its section's
    heading is one of the code's; never the citation of another need of the case."""
    own = citations[0] if citations else None
    if own is None or not own.verified:
        return None
    heading = headings.get(own.section_id, "").lower().replace("-", " ")
    words = CODE_HEADINGS.get(code, ()) + (SCHEDULE_HEADINGS if code in IN_SCHEDULES else ())
    return own if any(word in heading for word in words) else None


def precedent_rows(
    vendor_id: uuid.UUID,
    decision: ProposedDecision,
    codes: Sequence[str],
    citations: Sequence[Citation],
    headings: Mapping[uuid.UUID, str],
    embedding: Sequence[float] | None,
    embedding_model: str | None,
) -> list[ProposalRow]:
    rows = []
    for code in sorted(set(codes)):
        citation = section_for(code, citations, headings)
        if citation is None:
            continue
        rows.append(
            ProposalRow(
                kind="precedent",
                vendor_id=vendor_id,
                exception_code=code,
                decision=decision.value,
                document_id=citation.document_id,
                section_id=citation.section_id,
                version_hash=citation.version_hash,
                embedding=None if embedding is None else tuple(embedding),
                embedding_model=None if embedding is None else embedding_model,
            )
        )
    return rows


_FACT_COLUMNS: Final = (
    "kind",
    "vendor_id",
    "attribute",
    "item_id",
    "source_item_id",
    "value_integer",
    "valid_from",
    "source_claim_id",
)


def as_stored(rows: Sequence[ProposalRow]) -> list[dict[str, Any]]:
    return [{"ordinal": ordinal, **vars(row)} for ordinal, row in enumerate(rows)]


def _content(row: Mapping[str, Any]) -> dict[str, Any]:
    """A canonical row without its embedding, which ranks precedents and may be missing when the embedder is down."""
    return {key: value for key, value in row.items() if not key.startswith("embedding")}


class MemoryProposer:
    """Computes, writes and digests the proposed memory change of a case's approval request."""

    def __init__(self, conversions: ConversionSource | None = None, embedder: Embedder | None = None) -> None:
        self.conversions: ConversionSource = conversions or NoConversionSource()
        self.embedder = embedder
        # Set by the agent wiring; without it every confirmed conversion counts as used (a test's scripted source).
        self.used: UsedFactors | None = None

    def used_conversions(self, state: CaseState) -> list[ConfirmedConversion] | None:
        """The confirmed conversions that the case's payable rests on; None when this process cannot tell. A factor that
        the contract or the ledger overrode was not used, so it stays a claim."""
        confirmed = self.conversions.confirmed_conversions(state)
        if self.used is None or not confirmed:
            return confirmed
        used = self.used(state)
        if used is None:
            return None
        return [
            item
            for item in confirmed
            if any(
                (number, unit.lower(), factor)
                == (item.item_number, item.statement.from_uom.lower(), item.statement.factor)
                for number, unit, factor in used
            )
        ]

    def rows(self, connection: Any, state: CaseState) -> list[ProposalRow]:
        vendor_id = state.get("vendor_id")
        proposal = state.get("proposal")
        facts = state.get("facts")
        if vendor_id is None or proposal is None or facts is None:
            return []
        if proposal.decision not in (ProposedDecision.PAY_IN_FULL, ProposedDecision.PAY_IN_PART):
            # Only a resolution that pays is a resolution to remember; a hold or a reject proposes nothing.
            return []
        if proposal.route is not ApprovalRoute.INDIVIDUAL_APPROVAL:
            # The controller must see the fact itself; a payment run shows no packet (ADR 0103).
            return []
        case_date = state.get("case_date") or facts.invoice_date
        rows = fact_rows(vendor_id, case_date, self.used_conversions(state) or [])
        codes = [code.value for code in proposal.exception_codes]
        if codes and proposal.citations:
            section_ids = [citation.section_id for citation in proposal.citations]
            headings = {
                row["section_id"]
                if isinstance(row["section_id"], uuid.UUID)
                else uuid.UUID(str(row["section_id"])): str(row["heading"])
                for row in connection.execute(_HEADINGS_SQL, [section_ids]).fetchall()
            }
            embedding = None
            model = None
            if self.embedder is not None:
                numbers = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
                context = connection.execute(_CONTEXT_SQL, [numbers, vendor_id]).fetchone()
                vendor_code = "" if context is None else str(context["vendor_code"])
                families = [] if context is None else [str(value) for value in context["families"]]
                kinds = sorted({line.line_kind.value for line in facts.lines})
                text = feature_text(vendor_code, codes, families, kinds, proposal.decision.value)
                try:
                    embedding = self.embedder.embed([text])[0]
                    model = self.embedder.label
                except Exception:  # the precedent is stored without a vector and ranks after those with one
                    embedding = None
            rows += precedent_rows(vendor_id, proposal.decision, codes, proposal.citations, headings, embedding, model)
        return rows

    def write(self, connection: Any, state: CaseState) -> str | None:
        """Writes the rows of the case's current plan version if absent and returns the digest of what is stored, None
        when nothing is proposed."""
        case_id = state["case_id"]
        version = state["plans"][-1].version if state.get("plans") else 1
        bound = connection.execute(_BOUND_SQL, [case_id, version]).fetchone()
        stored = connection.execute(PROPOSALS_SQL, [case_id, version]).fetchall()
        if bound is not None and bound["bound"]:
            # The request of this plan version exists: its change is fixed, and running the node again adds nothing.
            return bound_memory_change(stored)
        rows = self.rows(connection, state)
        if stored:
            if self.used_conversions(state) is None:
                # This process computed no payable, so it cannot say which vendor factors were used: the facts that the
                # run which computed it wrote stand, and the rest must be the same.
                kept = [row for row in stored if row["kind"] == "vendor_fact"]
                facts = [ProposalRow(**{name: row[name] for name in _FACT_COLUMNS}) for row in kept]
                rows = facts + [row for row in rows if row.kind != "vendor_fact"]
            # Written by an earlier run of the node that ended before its request. The same change is taken over;
            # another one cannot be corrected (desk_rw updates and deletes nothing here), so the node stops.
            if [_content(row) for row in canonical(stored)] != [_content(row) for row in canonical(as_stored(rows))]:
                raise StaleProposalError(f"the stored memory change of plan version {version} is not this run's")
            return bound_memory_change(stored)
        for ordinal, row in enumerate(rows):
            connection.execute(
                INSERT_PROPOSAL,
                [
                    case_id,
                    version,
                    ordinal,
                    row.kind,
                    row.vendor_id,
                    row.attribute,
                    row.item_id,
                    row.source_item_id,
                    row.value_integer,
                    row.valid_from,
                    row.source_claim_id,
                    row.exception_code,
                    row.decision,
                    row.document_id,
                    row.section_id,
                    row.version_hash,
                    None if row.embedding is None else vector_literal(row.embedding),
                    row.embedding_model,
                ],
            )
        stored = connection.execute(PROPOSALS_SQL, [case_id, version]).fetchall()
        return bound_memory_change(stored)
