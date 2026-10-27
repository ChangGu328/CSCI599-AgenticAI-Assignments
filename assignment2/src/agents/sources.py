"""The turn's source registry and the citation check for `[S#]` and `[W#]` markers.

Every source any agent reads in a turn gets one turn-wide marker:

- `S1, S2, ...` for corpus chunks (from `search_corpus` or `get_document`),
  each tied to its chunk ID;
- `W1, W2, ...` for web results (from `tavily_search` or `tavily_extract`), each
  tied to its URL.

A source keeps its marker for the whole turn, so agent answers and the final
answer cite the same sources with the same markers. Corpus sources are rendered
with the M2 augmentation format (`src.rag.chain.format_sources`), and the
registry order matches its `S1..Sn` numbering.

The check keeps a marker only if it names a source in the registry; anything
else is removed and reported in `invalid_markers` (RAG-04). Grouped markers such
as `[S1, W2]` are normalized to `[S1][W2]`. A group still open where the answer
ends (`[W2`) is checked the same way if it follows the group grammar exactly
without its closing bracket; any other unclosed `[` is plain text (ADR 0031).
`MarkerStreamFilter` applies the same rules to a token stream: a group that has
begun (`[`, a source letter, and a number), or a prefix of one, is held until it
closes or the stream ends, however long it is, so no marker reaches the user
unchecked (ADR 0029). The filter also holds trailing whitespace, so the streamed
text equals the stored answer.

Every pattern here runs in linear time: a group item cannot start with whitespace,
so a run of whitespace between items has one parse (ADR 0031, review finding B1).
Markers are ASCII: the letters S and W in either case, ASCII digits, and ASCII
whitespace, the same in every pattern (ADR 0032). The stream filter classifies a
held tail incrementally, so its cost is linear in the length of the answer.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final, Literal

from src.mcp.tavily import WebResult
from src.rag.chain import format_sources
from src.rag.citations import NOT_IN_SOURCES
from src.rag.retriever import RetrievedChunk

SourceKind = Literal["chunk", "web"]
CitationStatus = Literal["cited", "uncited", "not_in_sources"]

# Marker groups, case-insensitive (review finding C1): [S1], [s1], [S1, W2], [S1; S3],
# [S1 S3], [S1 and S3], and ranges [S1-S4], [S1-4], [S1\u2013S4], [S1 to S4]. An item
# never starts with whitespace, so the patterns cannot backtrack exponentially (B1).
# re.ASCII keeps \s, \d, and case folding ASCII in every pattern, so no character is a
# marker character in one pattern and not in another (ADR 0032).
_FLAGS: Final = re.IGNORECASE | re.ASCII
_SEPARATOR: Final = r"(?:\s*(?:[,;&]|and|to|-|\u2013|\u2014)\s*|\s+)"
_ITEM: Final = r"(?:[SW]\s*)?\d+"
_GROUP_ITEMS: Final = rf"\[\s*[SW]\s*\d+(?:{_SEPARATOR}{_ITEM})*"
_GROUP: Final = re.compile(_GROUP_ITEMS + r"\s*\]", _FLAGS)
# A group left open at the end: complete items, then at most one dangling separator
# and/or letter cut off by the end of the answer ("[S9, S", "[S9 to", "[S1, S9,").
_DANGLING: Final = r"(?:\s*(?:[,;&]|and|to|-|\u2013|\u2014)(?:\s*[SW])?|\s+[SW])"
_OPEN_GROUP: Final = re.compile(_GROUP_ITEMS + rf"(?:{_DANGLING})?\s*", _FLAGS)
# Leading spaces or tabs go with a removed group; a match starts only where a run starts.
_SPACED_GROUP: Final = re.compile(r"(?<![ \t])[ \t]*+" + _GROUP.pattern, _FLAGS)
_TOKEN: Final = re.compile(
    r"(?:(?P<sep>[,;&]|and|to|-|\u2013|\u2014)\s*)?(?:(?P<letter>[SW])\s*)?(?P<number>\d+)",
    _FLAGS,
)
_RANGE_SEPARATORS: Final = frozenset({"-", "\u2013", "\u2014", "to"})
# Characters that can follow "[" in a marker still being streamed.
_SPACE: Final = frozenset(" \t\n\r\f\v")
_DIGITS: Final = frozenset("0123456789")
_LETTERS: Final = frozenset("SsWw")
_HOLD_CHARS: Final = _SPACE | _DIGITS | _LETTERS | frozenset(",;&-\u2013\u2014AaNnDdTtOo")
_PARTIAL: Final = re.compile(r"\[[ \t\n\r\f\v0-9SsWw,;&\-\u2013\u2014AaNnDdTtOo]*", re.ASCII)
# A marker group that has begun, or a prefix of one ("[", "[ ", "[S", "[S "); both are
# held until the group closes or the stream ends, however much whitespace they hold.
_OPENED: Final = re.compile(r"\[\s*[SW]\s*\d", _FLAGS)
_GROUP_PREFIX: Final = re.compile(r"\[\s*(?:[SW]\s*)?", _FLAGS)
# Hold limit for other text after "[" that could still be part of a marker.
_MAX_PARTIAL: Final = 48
# Longest range expanded marker by marker; a longer one is invalid as a whole.
MAX_MARKER_RANGE: Final = 50


@dataclass
class SourceEntry:
    """One source of the turn, as stored in graph state (plain JSON values)."""

    marker: str
    kind: SourceKind
    agent: str
    tool: str
    url: str
    title: str
    text: str
    chunk_id: str | None = None
    pep_number: int | None = None
    section_path: str | None = None
    published_date: str | None = None
    retrieval: dict[str, Any] = field(default_factory=dict)

    def as_state(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_state(cls, value: Mapping[str, Any]) -> SourceEntry:
        return cls(**{k: value[k] for k in cls.__dataclass_fields__ if k in value})

    def citation(self) -> dict[str, Any]:
        """The citation record shown to the user (no source text)."""
        record: dict[str, Any] = {
            "marker": self.marker,
            "source_kind": self.kind,
            "title": self.title,
            "url": self.url,
            "agent": self.agent,
            "tool": self.tool,
        }
        if self.kind == "chunk":
            record.update(
                chunk_id=self.chunk_id, pep_number=self.pep_number, section_path=self.section_path
            )
        return record


def _web_attribute(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


_CLOSING_WEB: Final = re.compile(r"</\s*web\s*>", re.IGNORECASE)
NOTES_HEADING: Final = "\n\nNotes:\n"


def safe_web_url(url: str) -> str:
    """Keep only http and https URLs; anything else (javascript:, data:) is dropped."""
    from urllib.parse import urlsplit

    try:
        scheme = urlsplit(url.strip()).scheme.lower()
    except ValueError:
        return ""
    return url.strip() if scheme in ("http", "https") else ""


def strip_markers(text: str) -> str:
    """Remove every [S#] and [W#] marker group; markers are only valid in their turn."""
    return _SPACED_GROUP.sub("", text)


def without_notes(text: str) -> str:
    """The answer without the Notes section the finalize step appends."""
    return text.split(NOTES_HEADING, 1)[0]


class SourceRegistry:
    """All sources of one turn, numbered in the order they were first read."""

    def __init__(self, entries: Iterable[Mapping[str, Any]] = ()) -> None:
        self.entries: list[SourceEntry] = [SourceEntry.from_state(e) for e in entries]
        self._loaded = len(self.entries)

    def _of(self, kind: SourceKind) -> list[SourceEntry]:
        return [entry for entry in self.entries if entry.kind == kind]

    @property
    def chunk_entries(self) -> list[SourceEntry]:
        return self._of("chunk")

    @property
    def web_entries(self) -> list[SourceEntry]:
        return self._of("web")

    def new_entries(self) -> list[SourceEntry]:
        return self.entries[self._loaded :]

    def by_marker(self) -> dict[str, SourceEntry]:
        return {entry.marker: entry for entry in self.entries}

    def add_chunk(
        self,
        chunk: RetrievedChunk,
        *,
        agent: str,
        tool: str,
        retrieval: Mapping[str, Any] | None = None,
    ) -> SourceEntry:
        for entry in self.chunk_entries:
            if entry.chunk_id == chunk.chunk_id:
                return entry
        entry = SourceEntry(
            marker=f"S{len(self.chunk_entries) + 1}",
            kind="chunk",
            agent=agent,
            tool=tool,
            url=chunk.url,
            title=chunk.title,
            text=chunk.text,
            chunk_id=chunk.chunk_id,
            pep_number=chunk.pep_number,
            section_path=chunk.section_path,
            retrieval=dict(retrieval or {}),
        )
        self.entries.append(entry)
        return entry

    def add_web(self, result: WebResult, *, agent: str, tool: str) -> SourceEntry:
        url = safe_web_url(result.url)
        for entry in self.web_entries:
            if url and entry.url == url:
                if len(result.content) > len(entry.text):
                    entry.text = result.content  # an extracted page replaces a snippet
                return entry
        entry = SourceEntry(
            marker=f"W{len(self.web_entries) + 1}",
            kind="web",
            agent=agent,
            tool=tool,
            url=url,
            title=result.title,
            text=result.content,
            published_date=result.published_date,
        )
        self.entries.append(entry)
        return entry

    def chunks(self) -> list[RetrievedChunk]:
        """Corpus sources as retrieval chunks, in `S1..Sn` order."""
        return [
            RetrievedChunk(
                rank=index,
                chunk_id=entry.chunk_id or "",
                pep_number=entry.pep_number or 0,
                title=entry.title,
                section_path=entry.section_path or "",
                url=entry.url,
                text=entry.text,
                distance=0.0,
            )
            for index, entry in enumerate(self.chunk_entries, start=1)
        ]

    def render(self, entries: Sequence[SourceEntry] | None = None) -> str:
        """Numbered sources for a prompt: M2 `<source>` blocks, then `<web>` blocks."""
        chosen = list(entries) if entries is not None else self.entries
        if not chosen:
            return "(No sources yet.)"
        blocks: list[str] = []
        chunk_blocks = [e for e in chosen if e.kind == "chunk"]
        if chunk_blocks:
            # format_sources numbers from S1, so render each block with its own marker.
            for entry in chunk_blocks:
                block = format_sources(self._as_chunks([entry]))
                blocks.append(block.replace('id="S1"', f'id="{entry.marker}"', 1))
        for entry in (e for e in chosen if e.kind == "web"):
            body = _CLOSING_WEB.sub("</ web>", entry.text)
            date = (
                f' published="{_web_attribute(entry.published_date)}"'
                if entry.published_date
                else ""
            )
            blocks.append(
                f'<web id="{entry.marker}" url="{_web_attribute(entry.url)}" '
                f'title="{_web_attribute(entry.title)}"{date}>\n{body}\n</web>'
            )
        return "\n\n".join(blocks)

    @staticmethod
    def _as_chunks(entries: Sequence[SourceEntry]) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                rank=1,
                chunk_id=e.chunk_id or "",
                pep_number=e.pep_number or 0,
                title=e.title,
                section_path=e.section_path or "",
                url=e.url,
                text=e.text,
                distance=0.0,
            )
            for e in entries
        ]


@dataclass
class CitationResult:
    answer: str
    markers: list[str]
    invalid_markers: list[str]
    status: CitationStatus

    def citations(self, registry: SourceRegistry) -> list[dict[str, Any]]:
        known = registry.by_marker()
        return [known[marker].citation() for marker in self.markers if marker in known]


def _rewrite_group(whole: str, valid: set[str], seen: list[str], invalid: list[str]) -> str:
    """One marker group (closed, or open at the end of the text) as `[S1][W2]`, or ""."""
    kept: list[str] = []

    def consider(marker: str) -> None:
        if marker in valid:
            if marker not in kept:
                kept.append(marker)
            if marker not in seen:
                seen.append(marker)
        else:
            invalid.append(marker)

    body = whole[whole.index("[") + 1 :]
    body = body[:-1] if body.endswith("]") else body
    letter = "S"
    previous: tuple[str, int] | None = None
    for token in _TOKEN.finditer(body):
        separator = (token.group("sep") or "").lower()
        letter = (token.group("letter") or letter).upper()
        number = int(token.group("number"))
        if separator in _RANGE_SEPARATORS and previous and previous[0] == letter:
            start = previous[1] + 1
            if number < start or number - start >= MAX_MARKER_RANGE:
                invalid.append(f"{letter}{previous[1]}-{letter}{number}")
            else:
                for value in range(start, number + 1):
                    consider(f"{letter}{value}")
        else:
            consider(f"{letter}{number}")
        previous = (letter, number)
    if not kept:
        return ""
    lead = whole[: len(whole) - len(whole.lstrip(" \t"))]
    return lead + "".join(f"[{m}]" for m in kept)


def _rewrite(
    text: str, valid: set[str], seen: list[str], invalid: list[str], pattern: re.Pattern[str]
) -> str:
    return pattern.sub(lambda match: _rewrite_group(match.group(0), valid, seen, invalid), text)


def _open_tail(text: str) -> int | None:
    """Where a marker group still open at the end of `text` starts (its `[`), if any.

    The tail must follow the group grammar exactly, without its closing bracket
    (`[W2`, `[S1, S9`), so ordinary words after a `[` stay text (ADR 0031, L1)."""
    start = text.rfind("[")
    if start == -1 or _OPEN_GROUP.fullmatch(text, start) is None:
        return None
    return start


def _rewrite_end(text: str, valid: set[str], seen: list[str], invalid: list[str]) -> str:
    """Check a marker group left open at the very end of the text, like a closed one.

    Trailing whitespace of any kind (a no-break space too) is ignored first, as
    `check_markers` does, so the streamed and the stored answer agree (M4 input,
    ADR 0040 P4)."""
    start = _open_tail(text.rstrip())
    if start is None:
        return text
    text = text.rstrip()
    head = text[:start]
    lead = len(head) - len(head.rstrip(" \t"))
    return head[: len(head) - lead] + _rewrite_group(text[start - lead :], valid, seen, invalid)


def _status(answer: str, markers: Sequence[str]) -> CitationStatus:
    if markers:
        return "cited"
    if NOT_IN_SOURCES.lower().rstrip(".") in " ".join(answer.lower().split()):
        return "not_in_sources"
    return "uncited"


def check_markers(answer: str, registry: SourceRegistry) -> CitationResult:
    """Keep only markers that name a source of this turn; report the rest.

    A group left open at the end is found in the answer as written, before any closed
    group is removed, as the stream filter does (ADR 0032)."""
    valid = set(registry.by_marker())
    seen: list[str] = []
    invalid: list[str] = []
    text = answer.rstrip()
    start = _open_tail(text)
    head, tail = (text, "") if start is None else (text[:start], text[start:])
    cleaned = _rewrite(head, valid, seen, invalid, _SPACED_GROUP)
    if tail:
        lead = len(cleaned) - len(cleaned.rstrip(" \t"))
        cleaned = cleaned[: len(cleaned) - lead] + _rewrite_group(
            cleaned[len(cleaned) - lead :] + tail, valid, seen, invalid
        )
    cleaned = cleaned.strip()
    return CitationResult(cleaned, seen, invalid, _status(cleaned, seen))


class MarkerStreamFilter:
    """The same marker rule for a token stream. Call `flush()` at the end."""

    def __init__(self, registry: SourceRegistry) -> None:
        self.valid = set(registry.by_marker())
        self.seen: list[str] = []
        self.invalid_markers: list[str] = []
        self._parts: list[str] = []
        self._buffer = ""
        # Released whitespace not streamed yet: it waits for the next kept text, so a
        # marker removed at the very end leaves no trailing space (ADR 0031, L2). Kept
        # as a list, so a long whitespace run costs linear time (M4 input, ADR 0040 P4).
        self._pending: list[str] = []
        # How the held tail (then the whole buffer) was classified, so a long held
        # group is never rescanned: "opened", "prefix", "short", or None (ADR 0032).
        self._held: str | None = None
        self._prefix_letter = False

    @staticmethod
    def _classify(tail: str) -> str | None:
        """Whether a tail that starts with "[" may still be a marker, and how.

        Trailing whitespace of any kind is held like ASCII spaces, so a group left
        open before a no-break space at the end is checked as `check_markers` does
        (M4 input, ADR 0040 P4)."""
        stripped = tail.rstrip()
        if stripped != tail and stripped:
            tail = stripped
        if _PARTIAL.fullmatch(tail) is None:
            return None
        if _OPENED.match(tail):
            return "opened"
        if _GROUP_PREFIX.fullmatch(tail):
            return "prefix"
        return "short" if len(tail) <= _MAX_PARTIAL else None

    def _extend(self, delta: str) -> str | None:
        """Classify the held "opened" or "prefix" tail plus `delta` (with no "[")."""
        if any(ch not in _HOLD_CHARS and not ch.isspace() for ch in delta):
            return None
        if self._held == "opened":
            return "opened"
        for ch in delta:
            if ch in _SPACE or ch.isspace():
                continue
            if ch in _LETTERS and not self._prefix_letter:
                self._prefix_letter = True
                continue
            if ch in _DIGITS and self._prefix_letter:
                return "opened"
            return None
        return "prefix"

    def _hold_from(self, delta: str) -> int:
        buffer = self._buffer
        if self._held in ("opened", "prefix") and "[" not in delta:
            # The buffer is the held tail plus delta: only delta is scanned.
            kind = self._extend(delta)
            if kind is None and len(buffer) <= _MAX_PARTIAL:
                kind = self._classify(buffer)
            start = 0
        else:
            # The tail starts in delta or within the last _MAX_PARTIAL characters.
            start = buffer.rfind("[")
            kind = None if start == -1 else self._classify(buffer[start:])
            if kind == "prefix":
                self._prefix_letter = any(ch in _LETTERS for ch in buffer[start:])
        self._held = kind
        return len(buffer) if kind is None else start

    @property
    def text(self) -> str:
        """The text released so far."""
        return "".join(self._parts)

    def _release(self, ready: str, *, final: bool = False) -> str:
        out = _rewrite(ready, self.valid, self.seen, self.invalid_markers, _GROUP)
        if final:
            out = _rewrite_end(out, self.valid, self.seen, self.invalid_markers)
        body = out.rstrip()
        if not body:
            # Whitespace only: it waits for the next kept text (never rescanned).
            if final:
                self._pending.clear()
            elif out:
                self._pending.append(out)
            return ""
        kept = "".join(self._pending) + body
        self._pending = [] if final else [out[len(body) :]]
        if not self._parts:
            kept = kept.lstrip()
        if kept:
            self._parts.append(kept)
        return kept

    def feed(self, delta: str) -> str:
        self._buffer += delta
        cut = self._hold_from(delta)
        ready, self._buffer = self._buffer[:cut], self._buffer[cut:]
        return self._release(ready)

    def flush(self) -> str:
        """Release the held text at the end of the stream; an open group is checked."""
        ready, self._buffer = self._buffer, ""
        self._held = None
        return self._release(ready, final=True)

    def result(self) -> CitationResult:
        return CitationResult(
            self.text,
            list(self.seen),
            list(self.invalid_markers),
            _status(self.text, self.seen),
        )
