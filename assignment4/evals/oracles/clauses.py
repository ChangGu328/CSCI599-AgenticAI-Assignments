"""Clauses oracle: the sections cited in the final decision equal gold ``clauses`` as a set.

Check served: T-EVAL-05 and the supporting-clauses field of strict success
(ADR 0008, items 2 and 3). Rule of the M2 build contract, Section 8: set
equality of the (document_id, version_hash, section_number) of the snapshot's
citations whose ``in_final_decision`` is true with gold ``clauses``. Citations
outside the final decision are ignored, and the quoted span is not compared
(the citation verifier already requires it verbatim). This oracle never calls
desk's verifier, so the measure stays independent of the system it measures:
a citation that passes the verifier but does not govern still fails here.
"""

from collections.abc import Mapping

from evals.oracles.base import (
    OracleInputError,
    Verdict,
    as_array,
    as_flag,
    as_object,
    as_text,
    describe_difference,
    finished_snapshot,
    gold_document,
    member,
    unreadable,
)

NAME = "clauses"

type Section = tuple[str, str, str]


def _section(row: object, where: str) -> Section:
    """The (document_id, version_hash, section_number) of one clause or citation object."""
    item = as_object(row, where)
    return (
        as_text(member(item, "document_id", where), f"{where}.document_id"),
        as_text(member(item, "version_hash", where), f"{where}.version_hash"),
        as_text(member(item, "section_number", where), f"{where}.section_number"),
    )


def _as_objects(sections: set[Section]) -> list[dict[str, str]]:
    """A set of sections as a sorted list of JSON objects, the normalized form of both sides."""
    return [
        {"document_id": document_id, "version_hash": version_hash, "section_number": section_number}
        for document_id, version_hash, section_number in sorted(sections)
    ]


def _gold_sections(gold: Mapping[str, object]) -> list[dict[str, str]]:
    rows = as_array(member(gold, "clauses", "gold"), "gold clauses")
    return _as_objects({_section(row, f"gold clauses[{index}]") for index, row in enumerate(rows)})


def _final_citations(snapshot: Mapping[str, object]) -> list[dict[str, str]]:
    """Sections of the citations in the final decision; every citation row is read, so none is skipped malformed."""
    rows = as_array(member(snapshot, "citations", "snapshot"), "snapshot citations")
    final: set[Section] = set()
    for index, row in enumerate(rows):
        where = f"snapshot citations[{index}]"
        section = _section(row, where)
        if as_flag(member(as_object(row, where), "in_final_decision", where), f"{where}.in_final_decision"):
            final.add(section)
    return _as_objects(final)


def check(gold: Mapping[str, object], snapshot: Mapping[str, object]) -> Verdict:
    """Score the clauses field of one task; never raises on its inputs."""
    try:
        expected = _gold_sections(gold_document(gold))
    except OracleInputError as problem:
        return unreadable(NAME, "gold", problem)
    try:
        observed = _final_citations(finished_snapshot(snapshot))
    except OracleInputError as problem:
        return unreadable(NAME, "snapshot", problem, expected)
    if observed == expected:
        return Verdict(NAME, True, expected, observed, "sections cited in the final decision equal gold")
    return Verdict(
        NAME,
        False,
        expected,
        observed,
        f"cited sections differ: {describe_difference(expected, observed)}",
    )
