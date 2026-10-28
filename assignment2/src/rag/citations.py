"""Citation post-check: map `[S#]` markers to retrieved chunk IDs.

The augmentation prompt numbers the retrieved chunks `[S1]..[Sk]`. After
generation, every marker group is checked:

- a marker that names a retrieved source is kept and resolved to its chunk ID;
- a marker outside `S1..Sk` (or `S0`) is removed and recorded as invalid;
- grouped markers such as `[S1, S3]` are normalized to `[S1][S3]`.

An answer with no valid marker is flagged `uncited` unless it is the explicit
"not in sources" reply. Markers of other kinds (for example `[W1]` for web
results added later) are left untouched.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from src.rag.retriever import RetrievedChunk

NOT_IN_SOURCES = "The retrieved PEP sources do not answer this question."
# An item after a separator never starts with whitespace (an optional "S" with its
# own spaces, then digits), and a spaced match starts only where a run of spaces or
# tabs starts, so no two whitespace runs compete and the patterns stay linear on any
# input (the ADR 0031 shape; M4 input, ADR 0040 P9).
_GROUP = re.compile(r"\[\s*S\s*(\d+)((?:\s*[,;]\s*(?:S\s*)?\d+)*)\s*\]")
_SPACE_GROUP = re.compile(r"(?<![ \t])[ \t]*+" + _GROUP.pattern)
_PARTIAL = re.compile(r"\[\s*(?:S\s*(?:\d+\s*)?(?:[,;]\s*(?:S\s*)?(?:\d+\s*)?)*)?")
_MAX_PARTIAL = 48

STATUS_CITED = "cited"
STATUS_UNCITED = "uncited"
STATUS_NOT_IN_SOURCES = "not_in_sources"


@dataclass(frozen=True)
class Citation:
    marker: str
    chunk_id: str
    pep_number: int
    title: str
    section_path: str
    url: str


@dataclass
class CitationCheck:
    answer: str
    citations: list[Citation] = field(default_factory=list)
    invalid_markers: list[str] = field(default_factory=list)
    status: str = STATUS_UNCITED

    @property
    def chunk_ids(self) -> list[str]:
        return [citation.chunk_id for citation in self.citations]


def _numbers(match: re.Match[str]) -> list[int]:
    return [int(match.group(1)), *(int(n) for n in re.findall(r"\d+", match.group(2) or ""))]


def _rewrite(
    text: str,
    source_count: int,
    seen: list[int],
    invalid: list[str],
    pattern: re.Pattern[str],
) -> str:
    def replace(match: re.Match[str]) -> str:
        kept: list[int] = []
        for number in _numbers(match):
            if 1 <= number <= source_count:
                if number not in kept:
                    kept.append(number)
                if number not in seen:
                    seen.append(number)
            else:
                invalid.append(f"S{number}")
        if not kept:
            return ""
        lead = match.group(0)[: len(match.group(0)) - len(match.group(0).lstrip(" \t"))]
        return lead + "".join(f"[S{n}]" for n in kept)

    return pattern.sub(replace, text)


def check_citations(answer: str, sources: Sequence[RetrievedChunk]) -> CitationCheck:
    seen: list[int] = []
    invalid: list[str] = []
    cleaned = _rewrite(answer, len(sources), seen, invalid, _SPACE_GROUP)
    citations = [
        Citation(
            marker=f"S{n}",
            chunk_id=sources[n - 1].chunk_id,
            pep_number=sources[n - 1].pep_number,
            title=sources[n - 1].title,
            section_path=sources[n - 1].section_path,
            url=sources[n - 1].url,
        )
        for n in seen
    ]
    if citations:
        status = STATUS_CITED
    elif NOT_IN_SOURCES.lower().rstrip(".") in " ".join(cleaned.lower().split()):
        status = STATUS_NOT_IN_SOURCES
    else:
        status = STATUS_UNCITED
    return CitationCheck(cleaned.strip(), citations, invalid, status)


class CitationStreamFilter:
    """Apply the same marker rules to a token stream without leaking bad markers.

    Text is released as soon as it cannot be part of a marker; a possible marker
    prefix at the end of the buffer (such as `[S1, S`) is held until it completes.
    Call `flush()` at the end of the stream.
    """

    def __init__(self, source_count: int) -> None:
        self.source_count = source_count
        self.seen: list[int] = []
        self.invalid_markers: list[str] = []
        self._buffer = ""

    def _hold_from(self) -> int:
        start = self._buffer.rfind("[")
        if start == -1:
            return len(self._buffer)
        tail = self._buffer[start:]
        if len(tail) <= _MAX_PARTIAL and _PARTIAL.fullmatch(tail):
            return start
        return len(self._buffer)

    def feed(self, delta: str) -> str:
        self._buffer += delta
        cut = self._hold_from()
        ready, self._buffer = self._buffer[:cut], self._buffer[cut:]
        return _rewrite(ready, self.source_count, self.seen, self.invalid_markers, _GROUP)

    def flush(self) -> str:
        ready, self._buffer = self._buffer, ""
        return _rewrite(ready, self.source_count, self.seen, self.invalid_markers, _GROUP)
