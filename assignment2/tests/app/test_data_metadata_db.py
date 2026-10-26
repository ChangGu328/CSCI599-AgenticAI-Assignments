"""The metadata database built from the same parse as the vector index."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from test_rag_doubles import sample_peps

from src.data.metadata_db import build_metadata_db
from src.rag.chunking import chunk_documents
from src.rag.pep import parse_pep


def build(tmp_path: Path) -> tuple[Path, dict[str, int], list]:  # type: ignore[type-arg]
    documents = [parse_pep(text) for text in sample_peps().values()]
    chunks = chunk_documents([d for d in documents if d.admitted])
    path = tmp_path / "generated" / "peps.sqlite"
    counts = build_metadata_db(path, documents, chunks, {"corpus_commit": "test-fixture"})
    return path, counts, chunks


def test_every_pep_has_a_row_and_license_flags_match(tmp_path: Path) -> None:
    path, counts, chunks = build(tmp_path)
    assert counts["peps"] == 4 and counts["chunks"] == len(chunks)
    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT number, license, in_text_corpus, chunk_count FROM peps ORDER BY number"
        ).fetchall()
        assert rows[3] == (4, "other", 0, None)
        assert all(row[2] == 1 and row[3] for row in rows[:3])
        chunk_ids = {row[0] for row in connection.execute("SELECT chunk_id FROM chunks")}
        assert chunk_ids == {chunk.chunk_id for chunk in chunks}


def test_authors_are_names_only_and_relations_are_typed(tmp_path: Path) -> None:
    path, _, _ = build(tmp_path)
    with sqlite3.connect(path) as connection:
        names = [row[0] for row in connection.execute("SELECT name FROM pep_authors")]
        assert names and not any("@" in name or " at " in name for name in names)
        relations = connection.execute(
            "SELECT pep_number, relation, other_pep FROM pep_relations ORDER BY 1, 2"
        ).fetchall()
        assert relations == [(2, "requires", 1), (3, "replaces", 1), (3, "superseded_by", 2)]
        assert connection.execute("SELECT topic FROM pep_topics").fetchall() == [("Typing",)]
        assert connection.execute(
            "SELECT created_date, created_year FROM peps WHERE number = 1"
        ).fetchone() == ("2001-07-05", 2001)


def test_build_is_atomic_and_replaces_the_previous_file(tmp_path: Path) -> None:
    path, _, _ = build(tmp_path)
    first = path.stat().st_ino
    build(tmp_path)
    assert path.stat().st_ino != first  # a new file was moved into place
    assert sorted(p.name for p in path.parent.iterdir()) == ["peps.sqlite"]
