"""T-RAG-05: valid markers map to retrieved chunks; invalid ones are removed and
recorded; answers without citations are flagged (RAG-06)."""

from __future__ import annotations

from src.rag.citations import (
    NOT_IN_SOURCES,
    STATUS_CITED,
    STATUS_NOT_IN_SOURCES,
    STATUS_UNCITED,
    CitationStreamFilter,
    check_citations,
)
from src.rag.retriever import RetrievedChunk


def sources(count: int = 3) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            rank=n,
            chunk_id=f"pep-{n:04d}#s01-c01",
            pep_number=n,
            title=f"Title {n}",
            section_path="Section",
            url=f"https://peps.python.org/pep-{n:04d}/#section",
            text=f"text {n}",
            distance=0.1 * n,
        )
        for n in range(1, count + 1)
    ]


def test_valid_markers_map_to_chunk_ids_in_first_use_order() -> None:
    result = check_citations("B is true [S2]. A is true [S1][S2].", sources())
    assert result.status == STATUS_CITED
    assert result.chunk_ids == ["pep-0002#s01-c01", "pep-0001#s01-c01"]
    assert result.invalid_markers == []
    assert result.answer == "B is true [S2]. A is true [S1][S2]."


def test_invalid_markers_are_removed_and_recorded() -> None:
    result = check_citations("Claim [S4]. Other [S0]. Fine [S3].", sources())
    assert result.answer == "Claim. Other. Fine [S3]."
    assert result.invalid_markers == ["S4", "S0"]
    assert result.chunk_ids == ["pep-0003#s01-c01"]


def test_grouped_markers_are_normalized() -> None:
    result = check_citations("Both [S1, S3]. Semi [S2; S9]. Bare [S1,2].", sources())
    assert result.answer == "Both [S1][S3]. Semi [S2]. Bare [S1][S2]."
    assert result.invalid_markers == ["S9"]


def test_missing_markers_are_flagged_uncited() -> None:
    result = check_citations("A confident answer with no sources.", sources())
    assert result.status == STATUS_UNCITED
    assert result.citations == []


def test_not_in_sources_reply_is_recognized() -> None:
    result = check_citations(NOT_IN_SOURCES, sources())
    assert result.status == STATUS_NOT_IN_SOURCES


def test_other_marker_kinds_are_left_alone() -> None:
    result = check_citations("Web fact [W1]. Corpus fact [S1].", sources())
    assert result.answer == "Web fact [W1]. Corpus fact [S1]."


def test_no_sources_makes_every_marker_invalid() -> None:
    result = check_citations("Claim [S1].", [])
    assert result.answer == "Claim."
    assert result.invalid_markers == ["S1"]
    assert result.status == STATUS_UNCITED


def test_stream_filter_holds_partial_markers_and_drops_invalid_ones() -> None:
    stream = CitationStreamFilter(source_count=2)
    pieces = ["Spaces are", " used [S", "1", "] and tabs [S", "5]", " too [S2, S", "8]."]
    emitted = "".join(stream.feed(piece) for piece in pieces) + stream.flush()
    assert emitted == "Spaces are used [S1] and tabs  too [S2]."
    assert stream.invalid_markers == ["S5", "S8"]
    assert stream.seen == [1, 2]


def test_stream_filter_releases_ordinary_brackets() -> None:
    stream = CitationStreamFilter(source_count=1)
    assert stream.feed("list[int] and [x") == "list[int] and [x"
    assert stream.feed(" [S") == " "
    assert stream.flush() == "[S"
