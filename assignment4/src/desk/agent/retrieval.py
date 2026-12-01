"""One-shot retrieval of the thin agent: one round, no pointer is followed (M5 adds the iterative loop).

The evidence needs are typed data computed by code from the invoice facts (plan Section 4.3): the price
terms of the invoiced goods items (unit prices, pack sizes, volume pricing), the payment terms, and the
freight or tax terms when the invoice bills such a charge. For those needs the round picks:

1. the vendor's documents that govern on the invoice date, as the registry says: registered,
   countersigned, effective on that date and not superseded on it by a document that governs then
   (desk.baseline.governs, the payables policy's definition); an unregistered document, a draft, a
   price list or a superseded schedule is never a candidate;
2. their sections whose heading names the topic of a need (NEED_HEADINGS).

A section that only a typed pointer reaches, such as the restated schedule of an amendment headed
"Replacement of Schedule C", is not picked: following a pointer is a second round. The needs each section
was picked for go with it to the clause reader, whose statements are kept only for those needs. The payables policy
is not read by the clause reader; its sections are cited by heading (desk.baseline.Citations).
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

from ..baseline import Registry, governs
from ..baseline_ledger import Document, LedgerBook
from ..state import ExceptionCode, InvoiceFacts, LineKind
from .source import AgentSource, SectionBody
from .terms import NeedKind, SectionRank

# A heading names a need's topic when it holds every word of one alternative (lower-cased).
NEED_HEADINGS: dict[NeedKind, tuple[tuple[str, ...], ...]] = {
    NeedKind.ITEM_PRICES: (("unit", "price"), ("price", "basis"), ("volume",), ("further", "products"), ("pack",)),
    NeedKind.PAYMENT_TERMS: (("payment",),),
    NeedKind.FREIGHT_TERMS: (("freight",),),
    NeedKind.TAX_TERMS: (("tax",),),
}
# The exception codes whose definition each need's terms decide, for the fetch-terms step of the plan.
NEED_CODES: dict[NeedKind, tuple[ExceptionCode, ...]] = {
    NeedKind.ITEM_PRICES: (
        ExceptionCode.UNIT_OF_MEASURE,
        ExceptionCode.VOLUME_TIER,
        ExceptionCode.PRICE_ABOVE_CONTRACT,
    ),
    NeedKind.PAYMENT_TERMS: (ExceptionCode.EARLY_PAYMENT_DISCOUNT,),
    NeedKind.FREIGHT_TERMS: (ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE,),
    NeedKind.TAX_TERMS: (ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE,),
}
MAX_CANDIDATES = 60


def needs_of(facts: InvoiceFacts) -> tuple[NeedKind, ...]:
    """The needs of an invoice, computed from its facts alone."""
    kinds = {line.line_kind for line in facts.lines}
    needs = [NeedKind.ITEM_PRICES] if LineKind.GOODS in kinds else []
    needs.append(NeedKind.PAYMENT_TERMS)
    if LineKind.FREIGHT in kinds:
        needs.append(NeedKind.FREIGHT_TERMS)
    if LineKind.TAX in kinds:
        needs.append(NeedKind.TAX_TERMS)
    return tuple(needs)


def need_codes(needs: Sequence[NeedKind]) -> tuple[ExceptionCode, ...]:
    return tuple(dict.fromkeys(code for need in needs for code in NEED_CODES[need]))


def needs_for_codes(facts: InvoiceFacts, codes: Sequence[ExceptionCode]) -> tuple[NeedKind, ...]:
    """The needs of the invoice that a fetch-terms step's exception codes call for (M4: a plan may read the terms
    in several steps, each for some of the codes). A superseding amendment restates prices, so it calls for the
    item prices."""
    wanted = set(codes)
    if ExceptionCode.SUPERSEDING_AMENDMENT in wanted:
        wanted.add(ExceptionCode.PRICE_ABOVE_CONTRACT)
    return tuple(need for need in needs_of(facts) if wanted & set(NEED_CODES[need]))


def heading_matches(heading: str, need: NeedKind) -> bool:
    lowered = heading.lower()
    return any(all(word in lowered for word in alternative) for alternative in NEED_HEADINGS[need])


@dataclass(frozen=True)
class Candidate:
    """A section given to the clause reader, with its document's metadata."""

    section: SectionBody
    document: Document
    needs: tuple[NeedKind, ...]

    def rank(self) -> SectionRank:
        return SectionRank(self.document.doc_kind, self.document.effective_from, self.section.ordinal)


@dataclass(frozen=True)
class RetrievalRound:
    """What the one round picked."""

    on: datetime.date
    needs: tuple[NeedKind, ...]
    governing: tuple[Document, ...]
    candidates: tuple[Candidate, ...]


def merge_rounds(rounds: Sequence[RetrievalRound]) -> RetrievalRound:
    """One round of all the given rounds' needs and candidates, each section once (M5: a plan may read the terms in
    several steps)."""
    if len(rounds) == 1:
        return rounds[0]
    merged: dict[uuid.UUID, Candidate] = {}
    for found in rounds:
        for candidate in found.candidates:
            known = merged.get(candidate.section.section_id)
            needs = (*(known.needs if known is not None else ()), *candidate.needs)
            merged[candidate.section.section_id] = replace(candidate, needs=tuple(sorted(set(needs))))
    return RetrievalRound(
        on=rounds[0].on,
        needs=tuple(dict.fromkeys(need for found in rounds for need in found.needs)),
        governing=rounds[0].governing,
        candidates=tuple(merged.values()),
    )


def governing_documents(book: LedgerBook, vendor_id: uuid.UUID, on: datetime.date) -> list[Document]:
    """The vendor's documents that govern on the date, by the registry alone."""
    by_id = Registry(book.documents).by_id
    return [
        document
        for document in book.documents
        if document.vendor_id == vendor_id and document.registered and governs(document, on, by_id)
    ]


def one_shot(
    source: AgentSource,
    book: LedgerBook,
    vendor_id: uuid.UUID,
    facts: InvoiceFacts,
    needs: Sequence[NeedKind] | None = None,
) -> RetrievalRound:
    """The single retrieval round of the thin agent, for the given needs (by default every need of the invoice)."""
    on = facts.invoice_date
    needs = tuple(needs) if needs is not None else needs_of(facts)
    governing = governing_documents(book, vendor_id, on)
    by_document = {document.document_id: document for document in governing}
    picked: dict[uuid.UUID, tuple[NeedKind, ...]] = {}
    ordered = sorted(
        (section for section in book.sections if section.document_id in by_document),
        key=lambda section: (by_document[section.document_id].label, section.ordinal, section.section_number),
    )
    for section in ordered:
        matched = tuple(need for need in needs if heading_matches(section.heading, need))
        if matched and len(picked) < MAX_CANDIDATES:
            picked[section.section_id] = matched
    position = {section_id: index for index, section_id in enumerate(picked)}
    bodies = sorted(source.section_bodies(list(picked)), key=lambda body: position.get(body.section_id, 0))
    candidates = tuple(
        Candidate(section=body, document=by_document[body.document_id], needs=picked[body.section_id])
        for body in bodies
        if body.document_id in by_document and body.section_id in picked
    )
    return RetrievalRound(on=on, needs=needs, governing=tuple(governing), candidates=candidates)
