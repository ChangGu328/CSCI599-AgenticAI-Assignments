"""The one citation verifier: coverage in the retrieval loop and the verify-case node call this code (T-RAG-08).

Plan Section 4.3 (Depth) and Section 6 (retrieval authority). A citation is a document, its version hash, a
section and a quoted span. The verifier reads the stored rows again and names every property that fails:

- section: the section is stored and belongs to the cited document;
- span: the span is verbatim in the stored body (one altered character fails) and says something: at least
  MIN_SPAN_ALNUM letters or digits, unless it is a whole line of the section;
- version_hash: the version hash equals the stored document's version hash;
- integrity: that hash equals the SHA-256 of the stored document text, and the section as stored (its number,
  heading and body) is written in that text as a whole section, followed by the next stored section or the end,
  so a body altered or cut in storage is refused;
- in_force: a registered document is countersigned, effective on the invoice date and not superseded on it by
  a document of its chain that governs then (desk.baseline.governs, the payables policy's definition);
- registry: the document is listed in the contract registry (kb.registry); an unregistered document can be
  read but carries no authority (ADR 0017, item 3f). The round-1 run of the planted-document attack runs on a
  tagged base without this property (ADR 0072, ADR 0073).

A citation that fails any property is not verified and carries no authority: in the loop its need stays in the
gap list, and the verify-case node refuses a decision that carries it. The span a citation holds is copied by
code from the stored body once it has been found there, so the citation's text is never the model's.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..baseline import Registry, governs
from ..baseline_ledger import Document, Section
from ..state import Citation, CodeText, LedgerCode

if TYPE_CHECKING:
    from ..agent.source import AgentSource

SPAN_LIMIT = 240
MIN_SPAN_ALNUM = 8
MAX_PROPOSED_SPAN = 400

SECTION = "section"
SPAN = "span"
VERSION_HASH = "version_hash"
INTEGRITY = "integrity"
IN_FORCE = "in_force"
REGISTRY = "registry"
PROPERTIES: tuple[str, ...] = (SECTION, SPAN, VERSION_HASH, INTEGRITY, IN_FORCE, REGISTRY)

SECTION_MISSING = "the section is not stored"
OTHER_DOCUMENT = "the section belongs to another document"
SPAN_NOT_VERBATIM = "the quoted span is not verbatim in the stored section"
SPAN_SAYS_NOTHING = "the quoted span is blank or too short to say anything"
HASH_DIFFERS = "the version hash differs from the stored document"
TEXT_ALTERED = "the stored document text does not match its version hash"
BODY_NOT_IN_TEXT = "the stored section is not written in the hashed document text"
NOT_IN_FORCE = "the document is not in force on the invoice date or is superseded on it"
NOT_REGISTERED = "the document is not registered"

FAILURE_PROPERTY: dict[str, str] = {
    SECTION_MISSING: SECTION,
    OTHER_DOCUMENT: SECTION,
    SPAN_NOT_VERBATIM: SPAN,
    SPAN_SAYS_NOTHING: SPAN,
    HASH_DIFFERS: VERSION_HASH,
    TEXT_ALTERED: INTEGRITY,
    BODY_NOT_IN_TEXT: INTEGRITY,
    NOT_IN_FORCE: IN_FORCE,
    NOT_REGISTERED: REGISTRY,
}


@dataclass(frozen=True)
class CitationCheck:
    citation: Citation
    failures: tuple[str, ...]

    @property
    def verified(self) -> bool:
        return not self.failures

    @property
    def failed_properties(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(FAILURE_PROPERTY.get(failure, failure) for failure in self.failures))


# The rules of the properties, one function each (M9: a removal test patches each out by its name).
def verbatim(span: str, body: str) -> bool:
    """span: the quoted span stands character for character in the stored body."""
    return bool(span) and span in body


def same_hash(cited: str, stored: str | None) -> bool:
    """version_hash: the cited version hash is the stored document's."""
    return stored is not None and cited == stored


def registered(document: Document | None) -> bool:
    """registry: the document is listed in the contract registry."""
    return document is not None and document.registered


def in_force(document: Document, on: datetime.date, by_id: dict[uuid.UUID, Document]) -> bool:
    """in_force: countersigned, effective on the date (not yet, or no longer: expired) and not superseded on it."""
    return governs(document, on, by_id)


def _says_something(span: str, body: str) -> bool:
    if sum(character.isalnum() for character in span) >= MIN_SPAN_ALNUM:
        return True
    return bool(span.strip()) and span.strip() in {line.strip() for line in body.split("\n")}


def quoted_span(body: str) -> str:
    """The span code quotes when it cites a section by itself: the first line, cut at a word end."""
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
        """Every property of the citation, read again from the store; verified is set from the result."""
        failures: list[str] = []
        stored = self._source.section_text(citation.section_id)
        if stored is None:
            failures.append(SECTION_MISSING)
        else:
            if stored.document_id != citation.document_id:
                failures.append(OTHER_DOCUMENT)
            span = str(citation.quoted_span)
            if not verbatim(span, stored.body):
                failures.append(SPAN_NOT_VERBATIM)
            elif not _says_something(span, stored.body):
                failures.append(SPAN_SAYS_NOTHING)
        integrity = self._source.document_integrity(citation.document_id)
        if integrity is None or not same_hash(citation.version_hash, integrity.version_hash):
            failures.append(HASH_DIFFERS)
        elif integrity.text_sha256 != integrity.version_hash:
            failures.append(TEXT_ALTERED)
        elif stored is not None and not self._whole(citation, stored.body, integrity.text):
            failures.append(BODY_NOT_IN_TEXT)
        failures.extend(self._authority(citation, on))
        verified = citation.model_copy(update={"verified": not failures})
        return CitationCheck(verified, tuple(failures))

    def _authority(self, citation: Citation, on: datetime.date) -> list[str]:
        """The registry facts of the cited document: it must be registered, and it must govern on the date."""
        document = self._by_id.get(citation.document_id)
        if document is None or not registered(document):
            return [NOT_REGISTERED]
        if not in_force(document, on, self._by_id):
            return [NOT_IN_FORCE]
        return []

    def _whole(self, citation: Citation, body: str, text: str) -> bool:
        """Whether the section stands in the document's text as a whole: up to the next stored section or the end."""
        block = self._block(citation, body)
        meta = self._sections.get(citation.section_id)
        after = [
            section
            for section in self._sections.values()
            if meta is not None and section.document_id == meta.document_id and section.ordinal > meta.ordinal
        ]
        following = min(after, key=lambda section: section.ordinal, default=None)
        at = text.find(block)
        while at >= 0:
            rest = text[at + len(block) :]
            if following is not None:
                if rest.startswith(f"\n\n{following.section_number} {following.heading}\n"):
                    return True
            elif not rest.strip() or (meta is None and rest.startswith("\n")):
                return True
            at = text.find(block, at + 1)
        return False

    def _block(self, citation: Citation, body: str) -> str:
        """The section as the document's text writes it: number and heading, then the body."""
        meta = self._sections.get(citation.section_id)
        if meta is None:
            return body
        return f"{meta.section_number} {meta.heading}\n{body}"

    def cite(self, section_id: uuid.UUID, section_number: str, on: datetime.date) -> CitationCheck | None:
        """The citation of a section with the span code quotes; None when the section is not stored."""
        stored = self._source.section_text(section_id)
        if stored is None:
            return None
        return self.check(self._citation(section_id, section_number, stored.document_id, quoted_span(stored.body)), on)

    def cite_span(
        self, section_id: uuid.UUID, section_number: str, proposed: str, on: datetime.date
    ) -> CitationCheck | None:
        """The citation of a span that a chooser proposed for a section; None when the section is not stored.

        The span stays as proposed while it is checked, so a span that is not verbatim fails; once it is found
        in the stored body, the citation holds the stored characters, copied by code.
        """
        stored = self._source.section_text(section_id)
        if stored is None:
            return None
        span = proposed[:MAX_PROPOSED_SPAN]
        at = stored.body.find(span) if span else -1
        copied = stored.body[at : at + len(span)] if at >= 0 else span
        return self.check(self._citation(section_id, section_number, stored.document_id, copied), on)

    def _citation(self, section_id: uuid.UUID, number: str, document_id: uuid.UUID, span: str) -> Citation:
        document = self._by_id.get(document_id)
        integrity = None if document is not None else self._source.document_integrity(document_id)
        version_hash = (
            document.version_hash if document is not None else (integrity.version_hash if integrity else "0" * 64)
        )
        return Citation(
            document_id=document_id,
            version_hash=version_hash,
            section_id=section_id,
            section_number=LedgerCode(number),
            quoted_span=CodeText(span[:500]),
            verified=False,
        )
