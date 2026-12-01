"""Typed pointers: references in a clause to a schedule, found by code and resolved against the registry.

ADR 0017, item 3d: a second retrieval round follows a typed pointer, not a rewritten query. A pointer is a
reference in a section's text to a schedule of the vendor's contract: "Schedule D as amended" (or the plain
"Schedule D") and "the schedule in force under Section 4", whose schedules are the ones that section names.
Code finds the pointers in the sections a case has read; the chooser can only name one by its handle.

A pointer resolves, for the invoice date, by the registry alone (kb.registry through desk.baseline.Registry):
each registered schedule whose label carries the letter starts a superseded-by chain, and the document of the
chain that governs on the date is the target document; an amendment in the chain counts as the schedule's
version (test-set specification 4.6: the chain adds no hop, and a document that does not govern on the date
never ends it). The target sections are, in an amendment, the ones whose heading names the schedule, and in a
schedule all of its sections; when the pointing sentence ties an invoiced item to a line reference of the
schedule ("Schedule D refers to item 2244479 ... as line D-1"), the sections that name that line, or the item,
are preferred. Nothing here reads a model's output or the corpus manifest.
"""

from __future__ import annotations

import datetime
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from ..baseline import Registry
from ..baseline_ledger import Document, Section

SCHEDULE_KINDS = frozenset({"price_schedule", "terms_schedule"})
_AS_AMENDED = re.compile(r"\bSchedule ([A-Z])(?: as amended)?\b")
_IN_FORCE_UNDER = re.compile(r"\bthe schedule in force under Section ([0-9]+(?:\.[0-9]+)?)\b")
_LIST = re.compile(r"\bSchedules? ((?:[A-Z](?:, | and | or )?)+)\b")
_LINE = re.compile(r"\b[Ll]ine ([A-Z])-([0-9]+)\b")
_SENTENCE = re.compile(r"(?<=[.;])\s+|\n+")
_ITEM = re.compile(r"(?<![0-9])([0-9]{7})(?![0-9])")


@dataclass(frozen=True)
class Pointer:
    """A reference found by code in a read section: the schedule letters it names and its context."""

    source_section_id: uuid.UUID
    source_document_id: uuid.UUID
    phrase: str
    letters: tuple[str, ...]
    # The invoiced or named items of the pointing sentence, each with the schedule line it is called by.
    lines: tuple[tuple[str, str], ...] = ()
    sentence: str = ""

    @property
    def key(self) -> tuple[uuid.UUID, tuple[str, ...]]:
        return (self.source_section_id, self.letters)


@dataclass(frozen=True)
class Resolution:
    """Where a pointer leads on a date: the chain followed in the registry and the target sections.

    names_items says whether a target section names one of the given items or its schedule line, so that the
    pointer serves an item need; a pointer that leads only to sections naming none of them does not.
    """

    pointer: Pointer
    on: datetime.date
    chain: tuple[uuid.UUID, ...]
    document_id: uuid.UUID | None
    section_ids: tuple[uuid.UUID, ...]
    reason: str
    names_items: bool = False

    @property
    def resolved(self) -> bool:
        return self.document_id is not None and bool(self.section_ids)


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text) if part.strip()]


def _letters_of_list(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for match in _LIST.finditer(text):
        found.extend(re.findall(r"[A-Z]", match.group(1)))
    return tuple(dict.fromkeys(found))


def find_pointers(
    section_id: uuid.UUID,
    document_id: uuid.UUID,
    body: str,
    sections_by_number: Mapping[str, str] | None = None,
) -> list[Pointer]:
    """The pointers in one section's body, in the order of their first sentence, one per schedule letter.

    sections_by_number maps a section number of the same document to its body, so that "the schedule in force
    under Section 4" can name the schedules of that section.
    """
    pointers: dict[tuple[str, ...], Pointer] = {}
    line_refs: dict[str, list[tuple[str, str]]] = {}
    for sentence in sentences(body):
        refs = [(f"{m.group(1)}-{m.group(2)}", m.group(1)) for m in _LINE.finditer(sentence)]
        items = _ITEM.findall(sentence)
        for ref, letter in refs:
            for item in items:
                line_refs.setdefault(letter, []).append((item, ref))
    for sentence in sentences(body):
        under = _IN_FORCE_UNDER.search(sentence)
        if under is not None:
            named = (sections_by_number or {}).get(under.group(1), "")
            letters = _letters_of_list(named) or tuple(dict.fromkeys(m.group(1) for m in _AS_AMENDED.finditer(named)))
            if letters and letters not in pointers:
                pointers[letters] = Pointer(section_id, document_id, under.group(0), letters, sentence=sentence)
        for match in _AS_AMENDED.finditer(sentence):
            letters = (match.group(1),)
            if letters not in pointers:
                pointers[letters] = Pointer(section_id, document_id, match.group(0), letters, sentence=sentence)
    found = []
    for letters, pointer in pointers.items():
        lines = tuple(dict.fromkeys(pair for letter in letters for pair in line_refs.get(letter, [])))
        found.append(
            Pointer(
                pointer.source_section_id, pointer.source_document_id, pointer.phrase, letters, lines, pointer.sentence
            )
        )
    return found


def _schedule_letter(document: Document) -> str | None:
    match = re.match(r"Schedule ([A-Z])\b", document.label)
    return match.group(1) if match else None


def _heads(registry: Registry, letter: str) -> list[Document]:
    heads: list[Document] = []
    for kind in sorted(SCHEDULE_KINDS):
        heads.extend(head for head in registry.heads(kind) if _schedule_letter(head) == letter)
    return heads


def _chain(registry: Registry, head: Document) -> tuple[uuid.UUID, ...]:
    chain: list[uuid.UUID] = []
    current: Document | None = head
    while current is not None and current.document_id not in chain:
        chain.append(current.document_id)
        following = current.superseded_by
        current = registry.by_id.get(following) if following is not None else None
    return tuple(chain)


def resolve(
    pointer: Pointer,
    on: datetime.date,
    documents: Sequence[Document],
    sections: Sequence[Section],
    bodies: Mapping[uuid.UUID, str],
    items: Iterable[str] = (),
) -> Resolution:
    """The target of a pointer on the date, by the registry and the section tables.

    items names the invoiced items the need is about; the sections that name an item's schedule line (or the
    item) are preferred among the target document's sections.
    """
    registry = Registry([document for document in documents if document.vendor_id is not None])
    by_document: dict[uuid.UUID, list[Section]] = {}
    for section in sections:
        by_document.setdefault(section.document_id, []).append(section)
    wanted = set(items)
    chain: list[uuid.UUID] = []
    targets: list[uuid.UUID] = []
    target_document: uuid.UUID | None = None
    named_any = False
    for letter in pointer.letters:
        for head in _heads(registry, letter):
            chain.extend(document_id for document_id in _chain(registry, head) if document_id not in chain)
            governing = registry.governing(head, on)
            if governing is None:
                continue
            candidates = sorted(by_document.get(governing.document_id, []), key=lambda s: s.ordinal)
            if governing.doc_kind == "amendment":
                named = re.compile(rf"\bSchedule {letter}\b")
                candidates = [section for section in candidates if named.search(section.heading)]
            refs = {ref for item, ref in pointer.lines if item in wanted and ref.startswith(f"{letter}-")}
            preferred = [
                section
                for section in candidates
                if any(re.search(rf"\b[Ll]ine {re.escape(ref)}\b", bodies.get(section.section_id, "")) for ref in refs)
                or any(
                    re.search(rf"(?<![0-9]){re.escape(item)}(?![0-9])", bodies.get(section.section_id, ""))
                    for item in wanted
                )
            ]
            chosen = preferred or candidates
            named_any = named_any or bool(preferred)
            if chosen and target_document is None:
                target_document = governing.document_id
            targets.extend(section.section_id for section in chosen if section.section_id not in targets)
    if not chain:
        return Resolution(pointer, on, (), None, (), "no registered schedule carries the letter")
    if target_document is None:
        return Resolution(pointer, on, tuple(chain), None, (), "no document of the chain governs on the date")
    return Resolution(pointer, on, tuple(chain), target_document, tuple(targets), "resolved by the registry", named_any)


TOPIC_WORDS: dict[str, tuple[str, ...]] = {
    "discount_terms": ("payment", "payable", "discount"),
    "freight_terms": ("freight", "carriage", "delivery"),
    "tax_terms": ("tax",),
}


def serves(pointer: Pointer, resolution: Resolution, kind: str) -> bool:
    """Whether a resolved pointer serves a need of the kind: for an item need, its target names the need's item
    or its line; for a terms need, the pointing sentence names the need's topic."""
    if not resolution.resolved:
        return False
    words = TOPIC_WORDS.get(kind)
    if words is None:
        return resolution.names_items
    lowered = pointer.sentence.lower()
    return any(re.search(rf"\b{word}", lowered) for word in words)
