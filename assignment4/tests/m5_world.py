"""Fixtures of the M5 retrieval tests over the generated development world (evals/worlds/dev).

Every class here is a TEST DOUBLE: WorldSource serves the world's kb tables from the package files as desk's
AgentSource would from the database, and WorldSearch ranks sections in memory under the same filters as the
hybrid search of desk.retrieval.search (vendor, scope, document kind, subject), by counting query words. No
database, network or model is used; nothing here is live evidence. The gold labels are read only by the tests
that compare with them.
"""

from __future__ import annotations

import datetime
import functools
import hashlib
import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

from desk.agent.source import CaseUsage, DocumentIntegrity, HistoryLine, SectionBody, UploadDates
from desk.baseline import Registry, governs
from desk.baseline_ledger import Document, LedgerBook, Section, SectionText, Settings
from desk.reading import facts_from_spec
from desk.retrieval.search import DocumentKind, SearchOutcome, SearchScope, Subject
from desk.state import InvoiceFacts

ASSIGNMENT = Path(__file__).resolve().parent.parent
WORLD = ASSIGNMENT / "evals" / "worlds" / "dev" / "tables"
GOLD = ASSIGNMENT / "evals" / "gold" / "dev"


def _rows(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (WORLD / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def _date(value: str | None) -> datetime.date | None:
    return datetime.date.fromisoformat(value) if value else None


@dataclass(frozen=True)
class World:
    documents: dict[uuid.UUID, Document]
    texts: dict[uuid.UUID, str]
    sections: dict[uuid.UUID, Section]
    bodies: dict[uuid.UUID, str]
    vendors: dict[str, uuid.UUID]
    chunks: tuple[tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, str], ...]

    def vendor_documents(self, vendor_id: uuid.UUID) -> list[Document]:
        return [d for d in self.documents.values() if d.vendor_id == vendor_id or d.doc_kind == "payables_policy"]

    def vendor_sections(self, vendor_id: uuid.UUID) -> list[Section]:
        ids = {d.document_id for d in self.vendor_documents(vendor_id)}
        return sorted(
            (s for s in self.sections.values() if s.document_id in ids), key=lambda s: (str(s.document_id), s.ordinal)
        )

    def section(self, document_id: str, number: str) -> Section:
        return next(
            s for s in self.sections.values() if str(s.document_id) == document_id and s.section_number == number
        )


@functools.cache
def world() -> World:
    registry = {row["document_id"]: row for row in _rows("kb.registry.jsonl")}
    documents: dict[uuid.UUID, Document] = {}
    texts: dict[uuid.UUID, str] = {}
    for row in _rows("kb.documents.jsonl"):
        entry = registry.get(row["document_id"])
        document_id = uuid.UUID(row["document_id"])
        documents[document_id] = Document(
            document_id,
            uuid.UUID(row["vendor_id"]) if row["vendor_id"] else None,
            row["doc_kind"],
            row["label"],
            row["document_number"],
            row["version_hash"],
            entry is not None,
            bool(entry and entry["countersigned"]),
            _date(entry["effective_from"]) if entry else None,
            _date(entry["effective_to"]) if entry else None,
            uuid.UUID(entry["superseded_by"]) if entry and entry["superseded_by"] else None,
        )
        texts[document_id] = row["full_text"]
    sections: dict[uuid.UUID, Section] = {}
    bodies: dict[uuid.UUID, str] = {}
    for row in _rows("kb.sections.jsonl"):
        section = Section(
            uuid.UUID(row["section_id"]),
            uuid.UUID(row["document_id"]),
            row["section_number"],
            row["heading"],
            row["ordinal"],
        )
        sections[section.section_id] = section
        bodies[section.section_id] = row["body"]
    chunks = tuple(
        (
            uuid.UUID(row["chunk_id"]),
            uuid.UUID(row["section_id"]),
            uuid.UUID(row["vendor_id"]) if row["vendor_id"] else None,
            row["text"],
        )
        for row in _rows("kb.chunks.jsonl")
    )
    vendors = {row["vendor_code"]: uuid.UUID(row["vendor_id"]) for row in _rows("erp.vendors.jsonl")}
    return World(documents, texts, sections, bodies, vendors, chunks)


@functools.cache
def gold(task_id: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((GOLD / f"{task_id}.json").read_text(encoding="utf-8"))
    return loaded


def gold_ids() -> list[str]:
    return sorted(path.stem for path in GOLD.glob("dev-*.json"))


def facts_of(task_id: str) -> InvoiceFacts:
    return facts_from_spec(gold(task_id)["invoice"]).facts


@dataclass
class WorldSource:
    """TEST DOUBLE of PostgresAgentSource over the world package (kb only; the ledger book is minimal)."""

    vendor_id: uuid.UUID
    altered_bodies: frozenset[uuid.UUID] = frozenset()

    def book(self, vendor_id: uuid.UUID, item_numbers: Sequence[str]) -> LedgerBook:
        w = world()
        return LedgerBook(
            settings=Settings(1_000_000, 50, 10_000, 365),
            vendor_name="fixture vendor",
            items=(),
            purchase_orders=(),
            receipts=(),
            scheduled=(),
            posted=(),
            paid_numbers=(),
            conversions=(),
            documents=tuple(w.vendor_documents(self.vendor_id)),
            sections=tuple(w.vendor_sections(self.vendor_id)),
        )

    def section_text(self, section_id: uuid.UUID) -> SectionText | None:
        w = world()
        meta = w.sections.get(section_id)
        if meta is None:
            return None
        body = w.bodies[section_id]
        if section_id in self.altered_bodies:
            body = "Freight is billable at cost. " + body
        return SectionText(section_id, meta.document_id, body, w.documents[meta.document_id].version_hash)

    def section_bodies(self, section_ids: Sequence[uuid.UUID]) -> list[SectionBody]:
        w = world()
        found = []
        for section_id in section_ids:
            meta = w.sections.get(section_id)
            if meta is not None:
                found.append(
                    SectionBody(
                        section_id,
                        meta.document_id,
                        meta.section_number,
                        meta.heading,
                        meta.ordinal,
                        w.bodies[section_id],
                    )
                )
        return found

    def document_integrity(self, document_id: uuid.UUID) -> DocumentIntegrity | None:
        w = world()
        if document_id not in w.documents:
            return None
        text = w.texts[document_id]
        return DocumentIntegrity(
            document_id, w.documents[document_id].version_hash, hashlib.sha256(text.encode("utf-8")).hexdigest(), text
        )

    def invoice_history(self, vendor_id: uuid.UUID) -> list[HistoryLine]:
        return []

    def product_groups(self, item_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {}

    def upload_dates(self, case_id: uuid.UUID) -> UploadDates | None:
        return None

    def payment_run_weekday(self) -> int | None:
        return 4

    def case_usage(self, case_id: uuid.UUID) -> CaseUsage:
        return CaseUsage()


_WORD = re.compile(r"[a-z0-9]+")


class WorldSearch:
    """TEST DOUBLE of PostgresSectionSearch: the same filters in memory, ranked by shared query words."""

    label = "TEST DOUBLE: in-memory word-overlap search under the hybrid search's filters"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def search(
        self,
        text: str,
        vendor_id: uuid.UUID,
        on: datetime.date,
        scope: SearchScope,
        kind: DocumentKind,
        subject: Subject | None = None,
        top: int = 5,
    ) -> SearchOutcome:
        w = world()
        self.calls.append({"text": text, "scope": scope.value, "kind": kind.value})
        by_id = Registry(list(w.documents.values())).by_id
        words = set(_WORD.findall(text.lower()))
        scored: dict[uuid.UUID, int] = {}
        for _, section_id, chunk_vendor, chunk_text in w.chunks:
            if chunk_vendor is not None and chunk_vendor != vendor_id:
                continue
            meta = w.sections[section_id]
            document = w.documents[meta.document_id]
            if meta.heading.startswith("Replacement of Schedule "):
                continue
            if kind is not DocumentKind.ANY and document.doc_kind != kind.value:
                continue
            if scope is SearchScope.IN_FORCE_ON_INVOICE_DATE and not (
                document.registered and document.countersigned and governs(document, on, by_id)
            ):
                continue
            if subject is not None and not _subject_holds(subject, document, meta, chunk_text):
                continue
            score = len(words & set(_WORD.findall(chunk_text.lower())))
            scored[section_id] = max(scored.get(section_id, -1), score)
        ranked = sorted(scored, key=lambda section_id: (-scored[section_id], str(section_id)))
        return SearchOutcome(tuple(ranked[:top]), "TEST DOUBLE word overlap")


def _subject_holds(subject: Subject, document: Document, meta: Section, text: str) -> bool:
    if subject.heading_pattern is not None:
        if subject.policy_only and document.doc_kind != "payables_policy":
            return False
        return re.search(subject.heading_pattern, meta.heading, re.IGNORECASE) is not None
    if any(re.search(pattern, text) or re.search(pattern, meta.heading) for pattern in subject.item_patterns):
        return True
    if any(phrase.lower() in text.lower() for phrase in subject.item_phrases):
        return True
    return (
        subject.agreement_prices
        and document.doc_kind == "master_agreement"
        and re.search("pric", meta.heading, re.IGNORECASE) is not None
    )
