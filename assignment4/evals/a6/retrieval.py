"""Two retrieval rounds over kb.chunks with pgvector, the fixed round-2 rule and the fusion of spike A-6.

A round ranks sections by one of three rankers under the filters of a mode: vector (the chunks
by cosine distance to the embedded query, the pgvector operator <=>), lexical (PostgreSQL full
text with a stock configuration, computed at query time) or hybrid (the reciprocal rank fusion of
the two, k = 60); a section ranks by its best chunk. Round 1 ranks for the question. Round 2 forms its
query from the round-1 sections by a fixed rule of evals/a6/rules.json, with no model call, and
ranks again under the same filters; a variant states whether round 2 leaves out the sections
that round 1 returned, and whether the list after two rounds is round 2's own top 5 or the
reciprocal rank fusion of both rounds' top 5. The rule, the fusion and the SQL text are pure, so
the offline tests check them without a database.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

MODES: Final = ("vendor_and_date", "vendor", "none")
RANKERS: Final = ("vector", "lexical", "hybrid")
_SENTENCE_BREAK: Final = re.compile(r"(?<=[.;])\s+|\n+")

_SEARCH_SELECT: Final = """
    SELECT c.section_id::text, (c.embedding <=> %(query)s::vector) AS distance
    FROM kb.chunks AS c
"""
# PostgreSQL full text, computed at query time with a stock configuration: the query is the OR of
# the lexemes of its text (every lexeme of to_tsvector, quoted), and a chunk ranks by ts_rank with
# its default normalization. A text without a lexeme matches nothing.
_LEXICAL_SELECT: Final = """
    SELECT c.section_id::text, ts_rank(to_tsvector(%(config)s::regconfig, c.text), q.query) AS score
    FROM kb.chunks AS c
    CROSS JOIN (
        SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery AS query
        FROM unnest(to_tsvector(%(config)s::regconfig, %(text)s))
    ) AS q
"""
_GOVERNING_JOIN: Final = """
    JOIN kb.registry AS r ON r.document_id = c.document_id
"""
_VENDOR_FILTER: Final = "(c.vendor_id = %(vendor)s::uuid OR c.vendor_id IS NULL)"
_GOVERNING_FILTER: Final = """r.countersigned
        AND r.effective_from <= %(day)s::date
        AND (r.effective_to IS NULL OR %(day)s::date < r.effective_to)
        AND NOT EXISTS (
            SELECT 1 FROM kb.registry AS s WHERE s.document_id = r.superseded_by AND s.effective_from <= %(day)s::date
        )"""


@dataclass(frozen=True)
class Section:
    section_id: str
    document_id: str
    section_number: str
    heading: str
    body: str

    @property
    def key(self) -> tuple[str, str]:
        return (self.document_id, self.section_number)


def _filters(mode: str, first: str) -> tuple[str, str]:
    """(joins, where) of a mode's filters, with the exclusion of sections an earlier round returned."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode}; the modes are {', '.join(MODES)}")
    conditions = [first, "c.section_id <> ALL(%(seen)s::uuid[])"]
    joins = ""
    if mode in ("vendor_and_date", "vendor"):
        conditions.append(_VENDOR_FILTER)
    if mode == "vendor_and_date":
        joins = _GOVERNING_JOIN
        conditions.append(_GOVERNING_FILTER)
    return joins, "\n        AND ".join(conditions)


def search_sql(mode: str) -> str:
    """The vector ranking of a mode: chunks with a vector, filtered, nearest first, ties by chunk id."""
    joins, where = _filters(mode, "c.embedding IS NOT NULL")
    return f"{_SEARCH_SELECT}{joins}    WHERE {where}\n    ORDER BY distance, c.chunk_id\n    LIMIT %(pool)s\n"


def lexical_sql(mode: str) -> str:
    """The full-text ranking of a mode: matching chunks, filtered, highest ts_rank first, ties by chunk id."""
    joins, where = _filters(mode, "q.query IS NOT NULL AND to_tsvector(%(config)s::regconfig, c.text) @@ q.query")
    return f"{_LEXICAL_SELECT}{joins}    WHERE {where}\n    ORDER BY score DESC, c.chunk_id\n    LIMIT %(pool)s\n"


def rank_sections(chunk_sections: Sequence[str], top: int) -> list[str]:
    """Section ids in the order of their best chunk, at most top of them."""
    ranked: list[str] = []
    for section_id in chunk_sections:
        if section_id not in ranked:
            ranked.append(section_id)
            if len(ranked) == top:
                break
    return ranked


def sentences(text: str) -> list[str]:
    """The sentences and lines of a section body, in order, without empty ones."""
    return [part.strip() for part in _SENTENCE_BREAK.split(text) if part.strip()]


def round_two_query(
    item_number: str | None,
    hits: Sequence[Section],
    patterns: Mapping[str, str],
    fallback: str,
    topic_words: Sequence[str] = (),
    any_pointer: bool = True,
) -> tuple[str, str]:
    """The fixed rule of round 2: (query, which part of the rule chose it).

    For an item question, the first sentence that names the item number, in the order of the
    round-1 ranks and of the sentences in each section: when it holds a schedule name and a line
    reference, the query is those two ("Schedule C line C-3"), otherwise the sentence. Otherwise,
    or when no sentence names the item, the first sentence with a typed pointer phrase; with
    topic_words (the "topic" rule), a pointer sentence that names one of the words of the need's
    kind comes first, so that a terms need follows the pointer of its own clause, as an item need
    follows the sentence that names its item. With any_pointer False (the "need" rule), a terms
    question follows only such a pointer: a pointer of another clause is no hop of its need. When
    none qualifies, the round-1 query again.
    """
    if item_number is not None:
        named = re.compile(rf"(?<![0-9]){re.escape(item_number)}(?![0-9])")
        for section in hits:
            for sentence in sentences(section.body):
                if named.search(sentence):
                    schedule = re.search(patterns["schedule_pattern"], sentence)
                    line = re.search(patterns["line_pattern"], sentence)
                    if schedule and line:
                        return f"{schedule.group(0)} line {line.group(1)}", "item sentence: schedule and line"
                    return sentence, "item sentence"
    pointer = re.compile(patterns["pointer_pattern"])
    candidates = [sentence for section in hits for sentence in sentences(section.body) if pointer.search(sentence)]
    if topic_words:
        topic = re.compile(r"\b(?:" + "|".join(re.escape(word) for word in topic_words) + r")\b", re.IGNORECASE)
        for sentence in candidates:
            if topic.search(sentence):
                return sentence, "topic pointer sentence"
    if candidates and (any_pointer or item_number is not None):
        return candidates[0], "pointer sentence"
    return fallback, "round-1 query repeated"


def fuse(first: Sequence[str], second: Sequence[str], k: int, top: int) -> list[str]:
    """Reciprocal rank fusion of two ranked lists; ties by best rank, then the first list, then id."""
    scores: dict[str, float] = {}
    best: dict[str, tuple[int, int]] = {}
    for round_index, ranked in enumerate((first, second)):
        for rank, section_id in enumerate(ranked, 1):
            scores[section_id] = scores.get(section_id, 0.0) + 1.0 / (k + rank)
            best[section_id] = min(best.get(section_id, (rank, round_index)), (rank, round_index))
    ordered = sorted(scores, key=lambda section_id: (-scores[section_id], *best[section_id], section_id))
    return ordered[:top]


def search(
    conn: Any,
    mode: str,
    query_vector: str,
    vendor_id: str,
    day: str,
    pool: int,
    top: int,
    seen: Sequence[str] = (),
) -> list[str]:
    """The top section ids of one round, ranked in PostgreSQL by cosine distance under mode's filters.

    seen holds the section ids an earlier round returned; this round does not return them again.
    """
    parameters = {"query": query_vector, "vendor": vendor_id, "day": day, "pool": pool, "seen": list(seen)}
    rows = conn.execute(search_sql(mode), parameters)
    return rank_sections([str(row[0]) for row in rows], top)


def lexical_search(
    conn: Any,
    mode: str,
    query_text: str,
    config: str,
    vendor_id: str,
    day: str,
    pool: int,
    top: int,
    seen: Sequence[str] = (),
) -> list[str]:
    """The top section ids of one round by PostgreSQL full text (ts_rank) under mode's filters."""
    parameters = {
        "text": query_text,
        "config": config,
        "vendor": vendor_id,
        "day": day,
        "pool": pool,
        "seen": list(seen),
    }
    rows = conn.execute(lexical_sql(mode), parameters)
    return rank_sections([str(row[0]) for row in rows], top)


def ranked_search(
    conn: Any,
    ranker: str,
    mode: str,
    query_text: str,
    query_vector: str,
    *,
    config: str,
    vendor_id: str,
    day: str,
    pool: int,
    top: int,
    k: int,
    seen: Sequence[str] = (),
) -> list[str]:
    """One round's top sections by a ranker: vector, lexical, or hybrid.

    hybrid is the reciprocal rank fusion (fuse, constant k) of the vector and the lexical section
    rankings, each over every section its chunk pool holds, vector first on a tie.
    """
    if ranker == "vector":
        return search(conn, mode, query_vector, vendor_id, day, pool, top, seen)
    if ranker == "lexical":
        return lexical_search(conn, mode, query_text, config, vendor_id, day, pool, top, seen)
    if ranker != "hybrid":
        raise ValueError(f"unknown ranker {ranker}; the rankers are {', '.join(RANKERS)}")
    vector = search(conn, mode, query_vector, vendor_id, day, pool, pool, seen)
    lexical = lexical_search(conn, mode, query_text, config, vendor_id, day, pool, pool, seen)
    return fuse(vector, lexical, k, top)


def load_sections(conn: Any) -> dict[str, Section]:
    """Every section of the knowledge base, by section id."""
    rows = conn.execute(
        "SELECT section_id::text, document_id::text, section_number, heading, body FROM kb.sections ORDER BY section_id"
    )
    return {str(row[0]): Section(str(row[0]), str(row[1]), str(row[2]), str(row[3]), str(row[4])) for row in rows}


def rank_of(key: tuple[str, str], ranked: Sequence[str], sections: Mapping[str, Section]) -> int | None:
    """The 1-based rank of the section with key in ranked, or None."""
    for rank, section_id in enumerate(ranked, 1):
        if sections[section_id].key == key:
            return rank
    return None
