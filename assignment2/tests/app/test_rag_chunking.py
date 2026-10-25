"""T-RAG-03: section boundaries, size and overlap limits, and stable chunk IDs."""

from __future__ import annotations

import re

import pytest
from test_rag_doubles import PUBLIC_DOMAIN, make_pep

from src.rag.chunking import (
    PREAMBLE_LABEL,
    chunk_document,
    chunk_documents,
    chunk_id,
    ids_digest,
    make_splitter,
    section_anchor,
)
from src.rag.parameters import CHUNK_OVERLAP, CHUNK_SIZE
from src.rag.pep import parse_pep, split_sections

LONG_PARAGRAPH = " ".join(f"word{n:04d}" for n in range(1500))  # about 13,500 characters

NESTED = f"""PEP: 42
Title: Nested Sections
Author: Ada Example
Status: Draft
Type: Informational
Created: 01-Jan-2020

.. contents::
   :depth: 2

Text before any heading.

*********
Top Level
*********

Intro paragraph.

First Child
===========

{LONG_PARAGRAPH}

Second Child
============

Short text.

Grandchild
----------

Deep text.

Copyright
=========

{PUBLIC_DOMAIN}

..
   Local Variables:
   mode: indented-text
   End:
"""


def overlap(left: str, right: str) -> int:
    """Length of the longest suffix of `left` that is a prefix of `right`."""
    for size in range(min(len(left), len(right)), 0, -1):
        if left.endswith(right[:size]):
            return size
    return 0


def test_headings_define_sections_and_levels() -> None:
    sections = split_sections(NESTED.split("\n\n", 1)[1])
    headings = [(s.index, s.heading, s.level, s.path) for s in sections]
    assert headings[0][:3] == (0, "", 0)
    assert headings[1] == (1, "Top Level", 1, ("Top Level",))
    assert headings[2] == (2, "First Child", 2, ("Top Level", "First Child"))
    assert headings[4] == (4, "Grandchild", 3, ("Top Level", "Second Child", "Grandchild"))
    assert headings[5][1] == "Copyright"
    assert "contents::" not in sections[0].text
    assert "Local Variables" not in sections[-1].text


def test_chunks_respect_section_boundaries_and_size() -> None:
    document = parse_pep(NESTED)
    chunks = chunk_document(document)
    by_index = {section.index: section for section in document.sections}
    for chunk in chunks:
        assert chunk.body in by_index[chunk.section_index].text
        assert len(chunk.body) <= CHUNK_SIZE
        assert chunk.text.startswith(f"PEP 42: Nested Sections\nSection: {chunk.section_path}\n\n")
    assert {c.section_path for c in chunks} == {
        PREAMBLE_LABEL,
        "Top Level",
        "Top Level > First Child",
        "Top Level > Second Child",
        "Top Level > Second Child > Grandchild",
    }
    assert not any("public domain" in c.text for c in chunks)  # Copyright is not embedded


def test_overlap_stays_within_configuration() -> None:
    chunks = [c for c in chunk_document(parse_pep(NESTED)) if c.section_index == 2]
    assert len(chunks) >= 5
    for left, right in zip(chunks, chunks[1:], strict=False):
        shared = overlap(left.body, right.body)
        assert 0 < shared <= CHUNK_OVERLAP


def test_chunk_ids_are_stable_and_unique() -> None:
    first = chunk_documents([parse_pep(NESTED)])
    second = chunk_documents([parse_pep(NESTED)])
    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]
    assert ids_digest(first) == ids_digest(second)
    assert len({c.chunk_id for c in first}) == len(first)
    for chunk in first:
        assert re.fullmatch(r"pep-\d{4}#s\d{2,}-c\d{2,}", chunk.chunk_id)
    assert chunk_id(8, 4, 2) == "pep-0008#s04-c02"
    assert first[0].chunk_id == "pep-0042#s00-c01"


def test_editing_one_section_keeps_ids_in_other_sections() -> None:
    edited = NESTED.replace("Short text.", "Short text, now a little longer.")
    before = {c.chunk_id for c in chunk_documents([parse_pep(NESTED)])}
    after = {c.chunk_id for c in chunk_documents([parse_pep(edited)])}
    assert before == after


def test_duplicate_pep_numbers_are_rejected() -> None:
    document = parse_pep(make_pep(7, "Dup", [("Body", "text")]))
    with pytest.raises(ValueError):
        chunk_documents([document, document])


def test_splitter_parameters_are_validated() -> None:
    assert make_splitter()._chunk_size == CHUNK_SIZE
    assert make_splitter()._chunk_overlap == CHUNK_OVERLAP
    with pytest.raises(ValueError):
        make_splitter(100, 100)
    with pytest.raises(ValueError):
        make_splitter(0, 0)


def test_section_anchor_matches_docutils_style() -> None:
    assert section_anchor("Code Lay-out") == "code-lay-out"
    assert section_anchor("Tabs or Spaces?") == "tabs-or-spaces"
    assert section_anchor("What is a PEP?") == "what-is-a-pep"
