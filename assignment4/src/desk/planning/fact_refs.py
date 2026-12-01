"""The planner's read side of the recall seam. A recalled UUID is a candidate, not authority.

Only a current vendor fact with a matching gate decision in the same transaction can be offered from the M3
schema. The planner sees typed identifiers, affected invoice line numbers and, for a matching unit convention,
its numeric factor. Neither an attribute string, an example, a claim nor a payment instruction enters the prompt.
A citation is provenance of a planning choice; the dispatcher, payable rules, verifier and gate do not use it
as permission. M8 owns recall/ranking, memory writes and any additional provenance source it introduces.

M8 at the merge (ADR 0105): a fact counts from its valid_from on, only an approve decision makes a trusted fact (ADR
0103), a draft names each conversion that fits an invoice line in a step, and a recalled precedent reaches the planner
as a typed reference: its id, exception code, decision and cited section, and no text.
"""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from ..state import CodeText, ExceptionCode, InvoiceFacts, LineKind, PlanStep, ProposedDecision

if TYPE_CHECKING:
    from servicekit.pg import Database


@dataclass(frozen=True)
class PlanningFact:
    fact_id: UUID
    source_decision_id: UUID
    line_numbers: tuple[int, ...] = ()
    base_units_per_billed_unit: int | None = None

    def fields(self) -> dict[CodeText, Any]:
        return {
            CodeText("fact_id"): self.fact_id,
            CodeText("source_decision_id"): self.source_decision_id,
            CodeText("line_numbers"): list(self.line_numbers),
            CodeText("base_units_per_billed_unit"): self.base_units_per_billed_unit,
        }


@dataclass(frozen=True)
class PlanningPrecedent:
    """A recalled precedent as the planner sees it: how a controller settled an earlier case of this vendor."""

    precedent_id: UUID
    exception_code: ExceptionCode
    decision: ProposedDecision
    section_id: UUID

    def fields(self) -> dict[CodeText, Any]:
        return {
            CodeText("precedent_id"): self.precedent_id,
            CodeText("exception_code"): self.exception_code,
            CodeText("decision"): self.decision,
            CodeText("section_id"): self.section_id,
        }


def uncited_conversions(facts: Sequence[PlanningFact], steps: Sequence[PlanStep]) -> tuple[UUID, ...]:
    """The offered conversions that fit an invoice line and that no step names: the payable may use each of them,
    so a plan that leaves one out does not say what it rests on."""
    named = {ref for step in steps for ref in step.memory_refs}
    return tuple(
        fact.fact_id
        for fact in facts
        if fact.base_units_per_billed_unit is not None and fact.line_numbers and fact.fact_id not in named
    )


# Derive the D40 conversion key from this invoice and the current vendor's item catalog, never from model text.
# Item-specific facts must concern a billed item. Other vendor-wide facts are exposed as references only.
_FACTS = """
WITH billed AS (
    SELECT b.line_no, i.item_id,
           regexp_replace(lower('conversion_' || i.product_group || '_' || b.unit || '_' || i.base_uom),
                          '[^a-z0-9]+', '_', 'g') AS conversion_key
    FROM unnest(%s::integer[], %s::text[], %s::text[], %s::text[]) b(line_no, item_no, vendor_part, unit)
    JOIN erp.vendor_items vi ON vi.vendor_id = %s
    JOIN erp.items i ON i.item_id = vi.item_id AND
        (i.item_number = b.item_no OR (b.item_no IS NULL AND vi.vendor_part_number = b.vendor_part))
)
SELECT DISTINCT named.fact_id AS named_id, f.fact_id, f.source_decision_id,
       f.item_id, starts_with(f.attribute, 'conversion_') AS is_conversion,
       CASE WHEN starts_with(f.attribute, 'conversion_') THEN f.value_integer END AS factor,
       ARRAY(SELECT DISTINCT b.line_no FROM billed b
             WHERE (f.item_id IS NULL OR f.item_id = b.item_id)
               AND (NOT starts_with(f.attribute, 'conversion_') OR f.attribute = b.conversion_key)
             ORDER BY b.line_no) AS line_numbers
FROM memory.vendor_facts named
JOIN memory.vendor_facts f ON (f.vendor_id, f.attribute) = (named.vendor_id, named.attribute)
JOIN approvals.decisions d ON (d.decision_id, d.case_id, d.vendor_id, d.xact_id) =
                              (f.source_decision_id, f.case_id, f.vendor_id, f.xact_id)
JOIN cases.cases origin ON origin.case_id = d.case_id AND origin.vendor_id = d.vendor_id
JOIN cases.approval_requests r ON (r.request_id, r.case_id, r.vendor_id, r.packet_hash) =
                                   (d.request_id, d.case_id, d.vendor_id, d.packet_hash) AND r.status = 'decided'
WHERE f.vendor_id = %s AND named.fact_id = ANY(%s::uuid[]) AND f.trust_level = 'trusted'
  AND f.superseded_by IS NULL AND f.superseded_at IS NULL
  AND f.writer_role = 'gate_rw' AND d.writer_role = 'gate_rw' AND d.outcome = 'approve'
  AND (%s::date IS NULL OR f.valid_from <= %s::date)
"""


def confirmed_facts(
    database: Database,
    vendor: UUID,
    candidates: Sequence[UUID],
    invoice: InvoiceFacts,
    on: datetime.date | None = None,
) -> tuple[PlanningFact, ...]:
    ids = tuple(dict.fromkeys(ref for ref in candidates if isinstance(ref, UUID)))
    if not ids:
        return ()
    lines = [line for line in invoice.lines if line.line_kind == LineKind.GOODS]
    params = (
        [line.line_number for line in lines],
        [line.item_number for line in lines],
        [line.vendor_part_number for line in lines],
        [str(line.unit) for line in lines],
        vendor,
        vendor,
        list(ids),
        on,
        on,
    )
    with database.connect(autocommit=True) as connection:
        rows = connection.execute(_FACTS, params).fetchall()
    found = {}
    for row in rows:
        scoped = row["is_conversion"] or row["item_id"] is not None
        if scoped and not row["line_numbers"]:
            continue
        if row["is_conversion"] and (row["factor"] is None or row["factor"] <= 0):
            continue
        found[row["fact_id"]] = PlanningFact(
            row["fact_id"], row["source_decision_id"], tuple(row["line_numbers"]) if scoped else (), row["factor"]
        )
    # A fact superseded while the case waits is followed to its successor, as the payable does (desk.memory.recall).
    current = {row["named_id"]: row["fact_id"] for row in rows}
    ordered = dict.fromkeys(current[ref] for ref in ids if ref in current)
    return tuple(found[ref] for ref in ordered if ref in found)


class FactReferenceError(ValueError):
    """Model output cited something outside the closed reference offer."""


def parse_refs(raw: Any, offered: Sequence[UUID]) -> tuple[UUID, ...]:
    by_id = {str(ref): ref for ref in offered}
    if not isinstance(raw, list) or len(raw) > len(by_id) or any(not isinstance(v, str) or v not in by_id for v in raw):
        raise FactReferenceError("memory_refs must list only the trusted fact ids offered for this case")
    if len(set(raw)) != len(raw):
        raise FactReferenceError("memory_refs cannot repeat a fact id on one step")
    return tuple(by_id[value] for value in raw)


def refs_schema(offered: Sequence[UUID]) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string", "enum": [str(ref) for ref in offered]}}
