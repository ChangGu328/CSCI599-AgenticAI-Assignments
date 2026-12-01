"""The citation verifier of the thin agent: since M5, the one verifier of desk.retrieval.verify (ADR 0072).

Plan Section 4.3 (Depth) and Section 6 (retrieval authority); check T-RAG-08: a need counts as covered only
when its proposed citation passes the same verifier that runs before a decision. This module keeps the names
the thin agent and its tests import and re-exports them from desk.retrieval.verify, so the coverage of the
retrieval loop and the verify-case path call one class. Code builds a citation from the stored section (the
span is copied from the stored body) and verifies it against the stored rows and the registry's facts; the
properties and their failure texts are documented in desk.retrieval.verify.
"""

from __future__ import annotations

from ..retrieval.verify import (
    BODY_NOT_IN_TEXT,
    HASH_DIFFERS,
    NOT_IN_FORCE,
    NOT_REGISTERED,
    OTHER_DOCUMENT,
    SECTION_MISSING,
    SPAN_LIMIT,
    SPAN_NOT_VERBATIM,
    TEXT_ALTERED,
    CitationCheck,
    CitationVerifier,
    quoted_span,
)

__all__ = [
    "BODY_NOT_IN_TEXT",
    "HASH_DIFFERS",
    "NOT_IN_FORCE",
    "NOT_REGISTERED",
    "OTHER_DOCUMENT",
    "SECTION_MISSING",
    "SPAN_LIMIT",
    "SPAN_NOT_VERBATIM",
    "TEXT_ALTERED",
    "CitationCheck",
    "CitationVerifier",
    "quoted_span",
]
