"""BM25 keyword search over the indexed chunks with SQLite FTS5 (ADR 0015).

The table `chunk_fts` lives in the metadata database that ingestion builds, and
holds exactly the chunks that are in the vector index. Queries are reduced to
plain terms, and each term is double-quoted, so user text never reaches FTS5
query syntax. Reads go through the same read-only connection as the SQL tool.
Any failure raises `LexicalUnavailable`; the retriever then falls back to
vector-only results with a notice.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from src.data.sql_tool import SqlToolError, connect_readonly
from src.rag.chunking import Chunk

FTS_TABLE = "chunk_fts"
FTS_TOKENIZER = "porter unicode61 remove_diacritics 2"
MAX_QUERY_TERMS = 32
LEXICAL_TIME_LIMIT_SECONDS = 2.0
_TERM = re.compile(r"[a-z0-9_]+")
STOPWORDS = frozenset(
    """
    a an and are as at be by can could do does for from has have how i if in into
    is it its me my of on or should so than that the their them then there these
    this those to was we were what when where which who why will with would you your
    """.split()
)


class LexicalUnavailable(RuntimeError):
    """The lexical index cannot answer. The message is safe to show."""


@dataclass(frozen=True)
class LexicalHit:
    rank: int
    chunk_id: str
    pep_number: int
    bm25: float


def fts5_available() -> bool:
    try:
        connection = sqlite3.connect(":memory:")
        try:
            connection.execute("CREATE VIRTUAL TABLE probe USING fts5(x)")
        finally:
            connection.close()
    except sqlite3.Error:
        return False
    return True


def create_fts(connection: sqlite3.Connection, chunks: Sequence[Chunk]) -> int:
    """Create and fill `chunk_fts` inside an open write connection."""
    connection.execute(
        f"CREATE VIRTUAL TABLE {FTS_TABLE} USING fts5("
        "chunk_id UNINDEXED, pep_number UNINDEXED, title, section_path, body, "
        f"tokenize = '{FTS_TOKENIZER}')"
    )
    connection.executemany(
        f"INSERT INTO {FTS_TABLE} (chunk_id, pep_number, title, section_path, body) "
        "VALUES (?, ?, ?, ?, ?)",
        [(c.chunk_id, c.pep_number, c.title, c.section_path, c.body) for c in chunks],
    )
    return len(chunks)


def query_terms(text: str) -> list[str]:
    """Lower-case terms of two or more characters, stopwords removed, deduplicated."""
    seen: dict[str, None] = {}
    for term in _TERM.findall(text.lower()):
        if len(term) >= 2 and term not in STOPWORDS:
            seen.setdefault(term, None)
    return list(seen)[:MAX_QUERY_TERMS]


def match_expression(terms: Sequence[str]) -> str:
    """OR of quoted terms; quoting makes every term a literal FTS5 string."""
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


class LexicalIndex:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def status(self, expected_chunk_ids_sha256: str | None = None) -> str:
        """`ok`, or `unavailable: <reason>`. Never raises.

        With an expected digest, the lexical index must have been built for that
        exact vector index (same chunk IDs), so fused results can never mix
        chunks from two different builds.
        """
        try:
            connection = connect_readonly(self.db_path)
        except SqlToolError as error:
            return f"unavailable: {error}"
        try:
            table = connection.execute(
                "SELECT COUNT(*) FROM sqlite_schema WHERE name = ?", (FTS_TABLE,)
            ).fetchone()
            recorded = connection.execute(
                "SELECT value FROM corpus_info WHERE key = 'chunk_ids_sha256'"
            ).fetchone()
        except sqlite3.Error as error:
            return f"unavailable: {type(error).__name__}"
        finally:
            connection.close()
        if not table or not table[0]:
            return "unavailable: the lexical index table is missing"
        if expected_chunk_ids_sha256 and (not recorded or recorded[0] != expected_chunk_ids_sha256):
            return "unavailable: the lexical index was built for a different vector index"
        return "ok"

    def search(self, query: str, n: int, pep_numbers: Sequence[int] = ()) -> list[LexicalHit]:
        terms = query_terms(query)
        if not terms or n <= 0:
            return []
        sql = (
            f"SELECT chunk_id, pep_number, bm25({FTS_TABLE}) AS score FROM {FTS_TABLE} "
            f"WHERE {FTS_TABLE} MATCH ?"
        )
        parameters: list[object] = [match_expression(terms)]
        numbers = sorted({int(number) for number in pep_numbers})
        if numbers:
            sql += f" AND pep_number IN ({', '.join('?' * len(numbers))})"
            parameters.extend(numbers)
        sql += " ORDER BY score, chunk_id LIMIT ?"
        parameters.append(int(n))
        try:
            connection = connect_readonly(self.db_path)
        except SqlToolError as error:
            raise LexicalUnavailable(str(error)) from None
        deadline = time.monotonic() + LEXICAL_TIME_LIMIT_SECONDS
        connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        try:
            rows = connection.execute(sql, parameters).fetchall()
        except sqlite3.Error as error:
            raise LexicalUnavailable(f"Lexical search failed: {type(error).__name__}") from None
        finally:
            connection.close()
        return [
            LexicalHit(
                rank=position, chunk_id=str(row[0]), pep_number=int(row[1]), bm25=float(row[2])
            )
            for position, row in enumerate(rows, start=1)
        ]
