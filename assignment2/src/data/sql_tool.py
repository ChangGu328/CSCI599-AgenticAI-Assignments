"""Read-only, single-statement, time- and row-bounded SQL over the metadata DB.

Layers of protection (SEC-02):

1. The database is opened through a `mode=ro` URI, so SQLite itself refuses
   writes, and a missing file is never created.
2. `PRAGMA query_only` is set, then an authorizer allows only SELECT, column
   reads, function calls, and recursive CTEs. Writes, DDL, ATTACH, PRAGMA,
   transactions, and everything else are denied when the statement is prepared.
   The one exception is the read form of `PRAGMA data_version`, a read-only
   counter that SQLite's FTS5 full-text index queries internally.
3. Exactly one statement is accepted.
4. A progress handler stops a query that runs past the time limit, and SQLite
   limits bound statement length and the size of any single value.
5. At most `max_rows` rows are returned; a notice says when more existed.

Any SELECT over the schema is allowed: the tool is scoped to reading, not
narrowed to fixed queries.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from src.data.metadata_db import COLUMN_NOTES

DEFAULT_MAX_ROWS = 200
DEFAULT_TIME_LIMIT_SECONDS = 3.0
MAX_SQL_CHARS = 10_000
MAX_VALUE_BYTES = 1_000_000
_PROGRESS_STEPS = 1_000

_ALLOWED_ACTIONS = frozenset(
    {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }
)
# Functions that could reach outside the database file even if enabled.
_DENIED_FUNCTIONS = frozenset({"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"})


class SqlToolError(Exception):
    """A query was rejected or failed. `str(error)` is safe to show to a model or user."""


@dataclass
class SqlResult:
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    notice: str | None
    elapsed_ms: float
    limits: dict[str, float | int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
            "notice": self.notice,
            "elapsed_ms": self.elapsed_ms,
            "limits": self.limits,
        }


def _authorizer(
    action: int, arg1: str | None, arg2: str | None, db: str | None, src: str | None
) -> int:
    if action == sqlite3.SQLITE_PRAGMA:
        # FTS5 reads `PRAGMA data_version` (a read-only change counter) during a
        # MATCH query. Only that pragma, only in its read form, is allowed.
        return sqlite3.SQLITE_OK if arg1 == "data_version" and arg2 is None else sqlite3.SQLITE_DENY
    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _DENIED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def connect_readonly(path: Path) -> sqlite3.Connection:
    """Open the database read-only. Raises SqlToolError when it is unavailable."""
    if not path.is_file():
        raise SqlToolError("The metadata database is not available.")
    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, check_same_thread=False)
        connection.execute("PRAGMA query_only = ON")
    except sqlite3.Error:
        raise SqlToolError("The metadata database could not be opened.") from None
    connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MAX_SQL_CHARS)
    connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
    connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    connection.set_authorizer(_authorizer)
    return connection


def _plain(value: Any) -> Any:
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return value


def run_query(
    db_path: Path,
    sql: str,
    max_rows: int = DEFAULT_MAX_ROWS,
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
) -> SqlResult:
    """Run one read-only SELECT. Raises SqlToolError with a clear message."""
    statement = (sql or "").strip()
    if not statement:
        raise SqlToolError("The SQL statement is empty.")
    if len(statement) > MAX_SQL_CHARS:
        raise SqlToolError(f"The SQL statement is longer than {MAX_SQL_CHARS} characters.")
    if max_rows <= 0 or time_limit_seconds <= 0:
        raise ValueError("Row and time limits must be positive.")
    connection = connect_readonly(db_path)
    started = time.monotonic()
    deadline = started + time_limit_seconds
    connection.set_progress_handler(lambda: int(time.monotonic() > deadline), _PROGRESS_STEPS)
    try:
        cursor = connection.execute(statement)
        rows = cursor.fetchmany(max_rows + 1)
        columns = [item[0] for item in cursor.description or []]
    except sqlite3.ProgrammingError as error:
        if "one statement" in str(error):
            raise SqlToolError("Only one SQL statement is allowed per call.") from None
        raise SqlToolError(f"The query could not run: {error}") from None
    except sqlite3.DatabaseError as error:
        message = str(error)
        if "authoriz" in message or "prohibited" in message:
            raise SqlToolError(
                "Only read-only SELECT queries are allowed; writes, schema changes, "
                "ATTACH, PRAGMA, and transactions are blocked."
            ) from None
        if "interrupted" in message:
            raise SqlToolError(
                f"The query was stopped after {time_limit_seconds:g} seconds. "
                "Add filters or aggregate to make it cheaper."
            ) from None
        if "readonly" in message or "read-only" in message:
            raise SqlToolError("The database is read-only.") from None
        raise SqlToolError(f"The query failed: {message}") from None
    finally:
        connection.close()
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    notice = (
        f"Only the first {max_rows} rows are shown; the query matched more. "
        "Use COUNT(*), GROUP BY, or a narrower WHERE clause for complete figures."
        if truncated
        else None
    )
    return SqlResult(
        columns=columns,
        rows=[[_plain(value) for value in row] for row in rows],
        row_count=len(rows),
        truncated=truncated,
        notice=notice,
        elapsed_ms=round((time.monotonic() - started) * 1000, 2),
        limits={"max_rows": max_rows, "time_limit_seconds": time_limit_seconds},
    )


async def arun_query(
    db_path: Path,
    sql: str,
    max_rows: int = DEFAULT_MAX_ROWS,
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
) -> SqlResult:
    return await asyncio.to_thread(run_query, db_path, sql, max_rows, time_limit_seconds)


def describe_schema(db_path: Path) -> str:
    """Table definitions plus column notes, read through the same read-only path."""
    result = run_query(
        db_path,
        "SELECT name, sql FROM sqlite_schema WHERE type = 'table' ORDER BY name",
        max_rows=100,
    )
    lines = [f"{row[1]};" for row in result.rows]
    lines.append("")
    lines.append("Column notes:")
    lines.extend(f"- {name}: {note}" for name, note in sorted(COLUMN_NOTES.items()))
    return "\n".join(lines)
