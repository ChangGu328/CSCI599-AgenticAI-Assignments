"""Build the PEP metadata database that the Data Agent queries.

The same ingestion run that builds the vector index writes this SQLite file, so
both describe one corpus at one commit. Every PEP file at the pinned commit gets
a `peps` row with its header facts. Only PEPs admitted by the license gate have
their text in the vector index; `in_text_corpus` says which. Author e-mail
addresses are never stored.

The file is written to a temporary path and moved into place when complete.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from uuid import uuid4

from src.rag.chunking import Chunk, is_excluded, section_label
from src.rag.pep import PepDocument

SCHEMA = """
CREATE TABLE peps (
    number INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    type TEXT NOT NULL,
    created TEXT NOT NULL,
    created_date TEXT,
    created_year INTEGER,
    discussions_to TEXT,
    resolution TEXT,
    sponsor TEXT,
    delegate TEXT,
    author_count INTEGER NOT NULL,
    license TEXT NOT NULL,
    in_text_corpus INTEGER NOT NULL CHECK (in_text_corpus IN (0, 1)),
    section_count INTEGER,
    chunk_count INTEGER,
    word_count INTEGER,
    url TEXT NOT NULL
);
CREATE TABLE pep_authors (
    pep_number INTEGER NOT NULL REFERENCES peps(number),
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (pep_number, position)
);
CREATE TABLE pep_topics (
    pep_number INTEGER NOT NULL REFERENCES peps(number),
    topic TEXT NOT NULL,
    PRIMARY KEY (pep_number, topic)
);
CREATE TABLE pep_python_versions (
    pep_number INTEGER NOT NULL REFERENCES peps(number),
    version TEXT NOT NULL,
    PRIMARY KEY (pep_number, version)
);
CREATE TABLE pep_relations (
    pep_number INTEGER NOT NULL REFERENCES peps(number),
    relation TEXT NOT NULL CHECK (relation IN ('requires', 'replaces', 'superseded_by')),
    other_pep INTEGER NOT NULL,
    PRIMARY KEY (pep_number, relation, other_pep)
);
CREATE TABLE sections (
    pep_number INTEGER NOT NULL REFERENCES peps(number),
    section_index INTEGER NOT NULL,
    heading TEXT NOT NULL,
    path TEXT NOT NULL,
    level INTEGER NOT NULL,
    char_count INTEGER NOT NULL,
    PRIMARY KEY (pep_number, section_index)
);
CREATE TABLE chunks (
    chunk_id TEXT PRIMARY KEY,
    pep_number INTEGER NOT NULL REFERENCES peps(number),
    section_index INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    section_path TEXT NOT NULL,
    char_count INTEGER NOT NULL
);
CREATE TABLE corpus_info (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX peps_status ON peps(status);
CREATE INDEX peps_type ON peps(type);
CREATE INDEX peps_year ON peps(created_year);
CREATE INDEX authors_name ON pep_authors(name);
CREATE INDEX chunks_pep ON chunks(pep_number);
"""

# Column meanings, shown to the Data Agent by `describe_schema`.
COLUMN_NOTES = {
    "peps.status": "Draft, Active, Accepted, Provisional, Final, Deferred, Rejected, "
    "Withdrawn, Superseded, or April Fool!",
    "peps.type": "Standards Track, Informational, or Process",
    "peps.created": "Created header as written, for example 05-Jul-2001",
    "peps.created_date": "Created date as ISO YYYY-MM-DD",
    "peps.license": "license class of the Copyright section: public-domain, "
    "public-domain-or-cc0, cc0, other, or missing",
    "peps.in_text_corpus": "1 when the PEP text is in the vector index (license admitted)",
    "pep_relations.relation": "requires, replaces, or superseded_by",
    "sections.path": "heading path joined with ' > '",
    "chunks.chunk_id": "the citation ID used by retrieval, for example pep-0008#s04-c02",
    "chunk_fts": "FTS5 full-text index of chunk title, section_path, and body; query with "
    "WHERE chunk_fts MATCH '<terms>' ORDER BY rank (shadow tables chunk_fts_* are internal)",
}


def _rows_for(
    document: PepDocument, chunks: Sequence[Chunk]
) -> tuple[tuple[object, ...], Sequence[tuple[object, ...]]]:
    header = document.header
    admitted = document.admitted
    year = int(header.created_iso[:4]) if header.created_iso else None
    words = sum(len(section.text.split()) for section in document.sections) if admitted else None
    pep_row = (
        header.number,
        header.title,
        header.status,
        header.type,
        header.created,
        header.created_iso,
        year,
        header.discussions_to,
        header.resolution,
        header.sponsor,
        header.delegate,
        len(header.authors),
        document.license_class,
        1 if admitted else 0,
        len(document.sections) if admitted else None,
        len(chunks) if admitted else None,
        words,
        header.url,
    )
    sections = [
        (
            header.number,
            section.index,
            section.heading or "Preamble",
            section_label(section),
            section.level,
            len(section.text),
        )
        for section in document.sections
        if admitted and not is_excluded(section)
    ]
    return pep_row, sections


def build_metadata_db(
    path: Path,
    documents: Iterable[PepDocument],
    chunks: Sequence[Chunk],
    info: Mapping[str, str],
) -> dict[str, int]:
    """Write a new database at `path` atomically and return table row counts."""
    by_pep: dict[int, list[Chunk]] = {}
    for chunk in chunks:
        by_pep.setdefault(chunk.pep_number, []).append(chunk)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex[:8]}.tmp")
    connection = sqlite3.connect(temporary)
    try:
        connection.executescript(SCHEMA)
        for document in sorted(documents, key=lambda d: d.header.number):
            header = document.header
            pep_row, sections = _rows_for(document, by_pep.get(header.number, []))
            connection.execute(
                f"INSERT INTO peps VALUES ({', '.join('?' * len(pep_row))})", pep_row
            )
            connection.executemany(
                "INSERT INTO pep_authors VALUES (?, ?, ?)",
                [(header.number, i, name) for i, name in enumerate(header.authors, start=1)],
            )
            connection.executemany(
                "INSERT OR IGNORE INTO pep_topics VALUES (?, ?)",
                [(header.number, topic) for topic in header.topics],
            )
            connection.executemany(
                "INSERT OR IGNORE INTO pep_python_versions VALUES (?, ?)",
                [(header.number, version) for version in header.python_versions],
            )
            relations = [
                (header.number, name, other)
                for name, values in (
                    ("requires", header.requires),
                    ("replaces", header.replaces),
                    ("superseded_by", header.superseded_by),
                )
                for other in values
            ]
            connection.executemany(
                "INSERT OR IGNORE INTO pep_relations VALUES (?, ?, ?)", relations
            )
            connection.executemany("INSERT INTO sections VALUES (?, ?, ?, ?, ?, ?)", sections)
        connection.executemany(
            "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    c.chunk_id,
                    c.pep_number,
                    c.section_index,
                    c.chunk_index,
                    c.section_path,
                    len(c.body),
                )
                for c in chunks
            ],
        )
        from src.rag.lexical import FTS_TABLE, create_fts, fts5_available

        lexical = "fts5" if fts5_available() else "unavailable: SQLite was built without FTS5"
        if lexical == "fts5":
            create_fts(connection, chunks)
        rows = dict(info)
        rows["lexical_index"] = lexical
        connection.executemany("INSERT INTO corpus_info VALUES (?, ?)", sorted(rows.items()))
        connection.commit()
        counts = {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in (
                "peps",
                "pep_authors",
                "pep_topics",
                "pep_python_versions",
                "pep_relations",
                "sections",
                "chunks",
                "corpus_info",
            )
        }
        if lexical == "fts5":
            counts[FTS_TABLE] = int(
                connection.execute(f"SELECT COUNT(*) FROM {FTS_TABLE}").fetchone()[0]
            )
    except BaseException:
        connection.close()
        temporary.unlink(missing_ok=True)
        raise
    connection.close()
    temporary.replace(path)
    return counts
