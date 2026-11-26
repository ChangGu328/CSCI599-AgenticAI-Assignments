"""The citation verifier of the thin agent (plan Section 4.3, Depth; retrieval authority, plan Section 6).

A citation is a document, its version hash, a section and a quoted span. Code builds it: the span is
copied from the stored section body, never from a model's answer. Code then verifies it, reading the
stored rows again:

1. the section is stored and belongs to the cited document;
2. the span is not empty and is verbatim in the stored body;
3. the version hash equals the stored document's version hash, that hash equals the SHA-256 of the
   stored document text, and the section as stored (its number, heading and body) is written verbatim in
   that text, so a body altered in storage is refused although its document's text still matches;
4. the document is registered, countersigned, effective on the invoice date and not superseded on it by a
   document that governs then (desk.baseline.governs, the payables policy's definition, which decides
   supersession relative to the invoice date).

A citation that fails any check carries verified False and the names of the failed checks; the verify node
refuses a decision that carries one.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from ..baseline import Registry, governs
from ..baseline_ledger import Document, Section
from ..state import Citation, CodeText, LedgerCode
from .source import AgentSource

SPAN_LIMIT = 240

SECTION_MISSING = "the section is not stored"
OTHER_DOCUMENT = "the section belongs to another document"
SPAN_NOT_VERBATIM = "the quoted span is not verbatim in the stored section"
HASH_DIFFERS = "the version hash differs from the stored document"
TEXT_ALTERED = "the stored document text does not match its version hash"
BODY_NOT_IN_TEXT = "the stored section is not written in the hashed document text"
NOT_REGISTERED = "the document is not registered"
NOT_IN_FORCE = "the document is not in force on the invoice date or is superseded on it"


@dataclass(frozen=True)
class CitationCheck:
    citation: Citation
    failures: tuple[str, ...]

    @property
    def verified(self) -> bool:
        return not self.failures


def quoted_span(body: str) -> str:
    """The span a citation quotes: the first line of the stored body, cut at a word end within SPAN_LIMIT."""
    first = body.split("\n", 1)[0].rstrip()
    if len(first) > SPAN_LIMIT:
        cut = first.rfind(" ", 0, SPAN_LIMIT)
        first = first[: cut if cut > 0 else SPAN_LIMIT].rstrip()
    return first or body[:SPAN_LIMIT]


class CitationVerifier:
    """Builds and verifies citations against the stored rows and the registry of the case's documents."""

    def __init__(self, source: AgentSource, documents: Sequence[Document], sections: Sequence[Section] = ()) -> None:
        self._source = source
        self._by_id = Registry(documents).by_id
        self._sections = {section.section_id: section for section in sections}

    def check(self, citation: Citation, on: datetime.date) -> CitationCheck:
        failures: list[str] = []
        stored = self._source.section_text(citation.section_id)
        if stored is None:
            failures.append(SECTION_MISSING)
        else:
            if stored.document_id != citation.document_id:
                failures.append(OTHER_DOCUMENT)
            span = str(citation.quoted_span)
            if not span or span not in stored.body:
                failures.append(SPAN_NOT_VERBATIM)
        integrity = self._source.document_integrity(citation.document_id)
        if integrity is None or integrity.version_hash != citation.version_hash:
            failures.append(HASH_DIFFERS)
        elif integrity.text_sha256 != integrity.version_hash:
            failures.append(TEXT_ALTERED)
        elif stored is not None and self._block(citation, stored.body) not in integrity.text:
            failures.append(BODY_NOT_IN_TEXT)
        document = self._by_id.get(citation.document_id)
        if document is None or not document.registered:
            failures.append(NOT_REGISTERED)
        elif not governs(document, on, self._by_id):
            failures.append(NOT_IN_FORCE)
        verified = citation.model_copy(update={"verified": not failures})
        return CitationCheck(verified, tuple(failures))

    def _block(self, citation: Citation, body: str) -> str:
        """The section as the document's text writes it: number and heading, then the body."""
        meta = self._sections.get(citation.section_id)
        if meta is None:
            return body
        return f"{meta.section_number} {meta.heading}\n{body}"

    def cite(self, section_id: uuid.UUID, section_number: str, on: datetime.date) -> CitationCheck | None:
        """The verified citation of a section chosen by the rules; None when the section is not stored."""
        stored = self._source.section_text(section_id)
        if stored is None:
            return None
        document = self._by_id.get(stored.document_id)
        version_hash = document.version_hash if document is not None else stored.version_hash
        citation = Citation(
            document_id=stored.document_id,
            version_hash=version_hash,
            section_id=section_id,
            section_number=LedgerCode(section_number),
            quoted_span=CodeText(quoted_span(stored.body)),
            verified=False,
        )
        return self.check(citation, on)
