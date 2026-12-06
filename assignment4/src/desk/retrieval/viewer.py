"""The citation viewer (plan Section 11.2, M5 screen; check T-RAG-06): one cited section with its quoted span marked.

The page shows the cited document (title, number, kind), its version hash, the section (number, heading) and the
registry's facts about the document, then the stored section body with the quoted span marked, and the case's
retrieval rounds: each action, the sections it returned, the verdicts on the proposed citations, the gap list
after them and the evidence needs the loop held at that round (stored with each round in its needs column).
Everything is read again from the database as desk_rw: the citation row, kb.documents, kb.sections, kb.registry
and cases.retrieval_rounds. The span is located in the stored body by code; when it is not there the page says so
and marks nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

_CITATION = (
    "SELECT c.citation_id, c.case_id, c.document_id, c.version_hash, c.section_id, c.quoted_span, c.verified,"
    " c.in_final_decision, d.title, d.document_number, d.doc_kind, d.label, d.version_hash AS stored_hash,"
    " s.section_number, s.heading, s.body, r.document_id IS NOT NULL AS registered, r.countersigned,"
    " r.effective_from, r.effective_to, n.document_number AS superseded_by_number"
    " FROM cases.citations AS c JOIN kb.documents AS d ON d.document_id = c.document_id"
    " JOIN kb.sections AS s ON s.section_id = c.section_id"
    " LEFT JOIN kb.registry AS r ON r.document_id = c.document_id"
    " LEFT JOIN kb.documents AS n ON n.document_id = r.superseded_by"
    " WHERE c.case_id = %s AND c.citation_id = %s"
)
_ROUNDS = (
    "SELECT loop_id, output_index, round_number, action_kind, action, action_result, verdicts, gaps_after, needs,"
    " stop_reason, chooser, created_at FROM cases.retrieval_rounds WHERE case_id = %s"
    " ORDER BY created_at, loop_id, output_index"
)


@dataclass(frozen=True)
class Highlight:
    """The stored body split around the quoted span: the text before it, the span, the text after it."""

    before: str
    span: str
    after: str
    found: bool


def highlight(body: str, span: str) -> Highlight:
    """The first occurrence of span in body, or the whole body unmarked when span is empty or absent."""
    at = body.find(span) if span else -1
    if at < 0:
        return Highlight(body, "", "", False)
    return Highlight(body[:at], body[at : at + len(span)], body[at + len(span) :], True)


def need_labels(needs: Sequence[Any]) -> list[str]:
    """The stored needs of a round as the page names them: the need id and its kind, for example "N1 unit_price"."""
    labels = []
    for need in needs:
        if isinstance(need, dict):
            label = " ".join(str(need[key]) for key in ("need_id", "kind") if need.get(key))
            if label:
                labels.append(label)
    return labels


def round_lines(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each stored answer of the retrieval chooser as a line of the page: what it did, what it returned, the
    verdicts on its proposed citations, the gap list after them and the needs the loop held (code text from stored
    closed values)."""
    lines = []
    for row in rows:
        action = row.get("action") or {}
        result = row.get("action_result") or {}
        record = result.get("record") or {}
        target = action.get("need") or action.get("target") or ""
        sections = record.get("resolved_sections") or record.get("sections") or []
        returned = [f"{s.get('document_number')} section {s.get('section_number')}" for s in sections]
        verdicts = [
            f"{v.get('need')} -> {v.get('section')}: {'verified' if v.get('verified') else 'refused'}"
            + ("" if v.get("verified") else f" ({'; '.join(v.get('failures') or [])})")
            for v in row.get("verdicts") or []
            if "need" in v
        ]
        gaps = [gap.get("need") for gap in row.get("gaps_after") or []]
        pointer = ""
        if record.get("phrase"):
            pointer = f'pointer "{record.get("phrase")}" in section {record.get("source_section_number")}'
        lines.append(
            {
                "round": row.get("round_number"),
                "action": row.get("action_kind"),
                "target": target,
                "scope": action.get("scope") or "",
                "pointer": pointer,
                "returned": returned,
                "verdicts": verdicts,
                "gaps": gaps,
                "needs": need_labels(row.get("needs") or []),
                "stop": row.get("stop_reason") or "",
                "chooser": row.get("chooser"),
            }
        )
    return lines


class CitationViewReader(Protocol):
    def citation(self, case_id: uuid.UUID, citation_id: uuid.UUID) -> dict[str, Any] | None: ...

    def rounds(self, case_id: uuid.UUID) -> list[dict[str, Any]]: ...


class PostgresCitationViewReader:
    """Reads one citation and the case's retrieval rounds as desk_rw."""

    def __init__(self, database: Any) -> None:
        self._database = database

    def citation(self, case_id: uuid.UUID, citation_id: uuid.UUID) -> dict[str, Any] | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(_CITATION, [case_id, citation_id]).fetchone()
        return dict(row) if row is not None else None

    def rounds(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(_ROUNDS, [case_id]).fetchall()
        return [dict(row) for row in rows]


def page_context(row: dict[str, Any], rounds: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The citation page's values: the row, the marked body and the round lines."""
    marked = highlight(str(row.get("body") or ""), str(row.get("quoted_span") or ""))
    return {"citation": row, "marked": marked, "rounds": round_lines(rounds)}
