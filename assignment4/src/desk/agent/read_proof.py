"""A model-free receipt for a completed fetch-terms step: closed statements and a digest of their context.

Only accepted statements are encoded, not the response, raw contract text or a prompt. On resume they must
pass the same value-in-section validator and the registry/citation verifier against current rows. Old drops
remain gaps; rechecking an old observation may never silently remove a hold.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from ..baseline_ledger import LedgerBook
from ..planning.wait import digest
from ..state import ExceptionCode, InvoiceFacts
from .retrieval import RetrievalRound
from .terms import GoverningTerms, ReaderStatements, governing_terms


def context_digest(facts: InvoiceFacts, found: RetrievalRound, groups: Mapping[uuid.UUID, str]) -> str:
    rows = []
    for candidate in found.candidates:
        s, d = candidate.section, candidate.document
        rows.append(
            [
                str(s.section_id),
                s.section_number,
                s.ordinal,
                s.heading,
                digest(s.body),
                str(d.document_id),
                d.version_hash,
                d.doc_kind,
                str(d.effective_from),
                [n.value for n in candidate.needs],
            ]
        )
    return digest(
        [
            facts.model_dump(mode="json"),
            [n.value for n in found.needs],
            rows,
            sorted((str(k), v) for k, v in groups.items()),
        ]
    )


def closed_answer(statements: ReaderStatements) -> dict[str, Any]:
    """Serialize the validator's retained subset back to the six closed input lists for fresh validation."""
    wire = {
        name: [s.model_dump(mode="json") for s in entries]
        for name, entries in (
            ("item_prices", statements.prices),
            ("item_packs", statements.packs),
            ("tier_tables", statements.tiers),
            ("freight_terms", statements.freight),
            ("tax_terms", statements.tax),
        )
    }
    wire["payment_terms"] = [
        {
            "section_id": str(p.section_id),
            "refers_elsewhere": False,
            "net_days": p.net_days,
            "discount_basis_points": p.discount.rate_basis_points if p.discount else None,
            "discount_window_days": p.discount.window_days if p.discount else None,
            "discount_basis": p.discount.basis.value if p.discount else None,
            "discount_base": p.discount.base.value if p.discount else None,
        }
        for p in statements.payment
    ]
    return wire


def select_terms(
    statements: ReaderStatements,
    found: RetrievalRound,
    book: LedgerBook,
    groups: Mapping[uuid.UUID, str],
    needs: Sequence[ExceptionCode] | None,
) -> GoverningTerms:
    ranks = {candidate.section.section_id: candidate.rank() for candidate in found.candidates}
    item_groups = {item.item_number: groups[item.item_id] for item in book.items if item.item_id in groups}
    terms = governing_terms(statements, ranks, item_groups)
    return replace(terms, packs={}) if needs is not None and ExceptionCode.UNIT_OF_MEASURE not in needs else terms
