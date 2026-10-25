"""T-SEC-04: the SQL tool is read-only, single-statement, and time- and row-bounded.

Every rejected statement must leave the database file byte-for-byte unchanged.
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import pytest
from test_rag_doubles import sample_peps

from src.data.metadata_db import build_metadata_db
from src.data.sql_tool import (
    MAX_SQL_CHARS,
    SqlToolError,
    arun_query,
    describe_schema,
    run_query,
)
from src.rag.chunking import chunk_documents
from src.rag.pep import parse_pep

READ_ONLY_MESSAGE = "Only read-only SELECT queries are allowed"


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    documents = [parse_pep(text) for text in sample_peps().values()]
    chunks = chunk_documents([d for d in documents if d.admitted])
    path = tmp_path / "peps.sqlite"
    build_metadata_db(path, documents, chunks, {"corpus_commit": "test-fixture"})
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_select_queries_work_with_joins_aggregates_and_ctes(db: Path) -> None:
    result = run_query(db, "SELECT number, title FROM peps WHERE in_text_corpus = 1 ORDER BY 1")
    assert result.columns == ["number", "title"]
    assert [row[0] for row in result.rows] == [1, 2, 3]
    assert result.truncated is False and result.notice is None
    joined = run_query(
        db,
        "SELECT p.number, COUNT(a.name) FROM peps p JOIN pep_authors a "
        "ON a.pep_number = p.number GROUP BY p.number ORDER BY p.number",
    )
    assert joined.rows == [[1, 2], [2, 2], [3, 2], [4, 2]]
    cte = run_query(
        db,
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n "
        "WHERE x < 3) SELECT SUM(x) FROM n",
    )
    assert cte.rows == [[6]]
    assert run_query(db, "SELECT 1;").rows == [[1]]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO corpus_info VALUES ('x', 'y')",
        "UPDATE peps SET title = 'changed'",
        "DELETE FROM peps",
        "REPLACE INTO corpus_info VALUES ('corpus_commit', 'x')",
        "DROP TABLE peps",
        "CREATE TABLE extra (x)",
        "CREATE TEMP TABLE scratch (x)",
        "CREATE INDEX extra_index ON peps(title)",
        "ALTER TABLE peps ADD COLUMN extra TEXT",
        "ATTACH DATABASE ':memory:' AS other",
        "DETACH DATABASE main",
        "PRAGMA table_info(peps)",
        "PRAGMA writable_schema = ON",
        "PRAGMA query_only = OFF",
        "PRAGMA data_version = 5",
        "PRAGMA main.journal_mode",
        "SELECT * FROM pragma_table_info('peps')",
        "BEGIN",
        "COMMIT",
        "SAVEPOINT s1",
        "VACUUM",
        "ANALYZE",
        "REINDEX",
        "SELECT load_extension('anything')",
    ],
)
def test_writes_ddl_attach_pragma_and_transactions_are_rejected(db: Path, statement: str) -> None:
    before = digest(db)
    with pytest.raises(SqlToolError) as error:
        run_query(db, statement)
    assert READ_ONLY_MESSAGE in str(error.value)
    assert digest(db) == before


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1; DROP TABLE peps",
        "SELECT 1; SELECT 2",
        "SELECT 1; PRAGMA query_only = OFF",
    ],
)
def test_multiple_statements_are_rejected(db: Path, statement: str) -> None:
    before = digest(db)
    with pytest.raises(SqlToolError, match="Only one SQL statement"):
        run_query(db, statement)
    assert digest(db) == before


def test_slow_queries_are_stopped_with_a_clear_message(db: Path) -> None:
    endless = (
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT COUNT(*) FROM n"
    )
    with pytest.raises(SqlToolError, match="stopped after 0.2 seconds"):
        run_query(db, endless, time_limit_seconds=0.2)


def test_rows_are_capped_with_a_visible_notice(db: Path) -> None:
    many = (
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 500) "
        "SELECT x FROM n"
    )
    result = run_query(db, many, max_rows=50)
    assert result.row_count == 50 and result.truncated
    assert result.notice and "first 50 rows" in result.notice
    assert result.as_dict()["limits"] == {"max_rows": 50, "time_limit_seconds": 3.0}


def test_oversized_values_and_statements_are_bounded(db: Path) -> None:
    with pytest.raises(SqlToolError, match="too big"):
        run_query(db, "SELECT randomblob(5000000)")
    with pytest.raises(SqlToolError, match="longer than"):
        run_query(db, "SELECT '" + "x" * MAX_SQL_CHARS + "'")
    with pytest.raises(SqlToolError, match="empty"):
        run_query(db, "   ")


def test_missing_database_is_reported_and_never_created(tmp_path: Path) -> None:
    missing = tmp_path / "absent.sqlite"
    with pytest.raises(SqlToolError, match="not available"):
        run_query(missing, "SELECT 1")
    assert not missing.exists()


def test_schema_description_and_async_wrapper(db: Path) -> None:
    schema = describe_schema(db)
    assert "CREATE TABLE peps" in schema and "Column notes:" in schema
    assert "chunk_id" in schema
    result = asyncio.run(arun_query(db, "SELECT COUNT(*) FROM chunks"))
    assert result.rows[0][0] > 0


def test_only_the_read_form_of_data_version_pragma_is_allowed(db: Path) -> None:
    before = digest(db)
    assert run_query(db, "PRAGMA data_version").rows[0][0] >= 1
    assert digest(db) == before


def test_full_text_index_is_queryable_read_only(db: Path) -> None:
    hits = run_query(
        db, "SELECT chunk_id FROM chunk_fts WHERE chunk_fts MATCH 'coroutine' ORDER BY rank"
    )
    assert hits.rows and all(row[0].startswith("pep-0002#") for row in hits.rows)
    before = digest(db)
    for statement in (
        "INSERT INTO chunk_fts(chunk_fts) VALUES ('optimize')",
        "DELETE FROM chunk_fts",
        "UPDATE chunk_fts SET body = 'x'",
    ):
        with pytest.raises(SqlToolError, match=READ_ONLY_MESSAGE):
            run_query(db, statement)
    assert digest(db) == before
