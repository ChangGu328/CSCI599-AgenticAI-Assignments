"""Validated public catalog sources and read-only SQLite access.

This module is original assignment code. Source URLs in the bundled records are
references for the original notes, not imported third-party source code.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Annotated, TypedDict
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

COLUMNS = ("id", "title", "topic", "summary", "note_path", "source_url")
RESOURCE_SQL = (
    "CREATE TABLE resources (id TEXT PRIMARY KEY, title TEXT NOT NULL, "
    "topic TEXT NOT NULL, summary TEXT NOT NULL, note_path TEXT NOT NULL, "
    "source_url TEXT NOT NULL)"
)
METADATA_SQL = (
    "CREATE TABLE metadata (source_sha256 TEXT NOT NULL, schema_version INTEGER NOT NULL)"
)
MAX_SOURCE_BYTES = 65_536
MAX_DATABASE_BYTES = 1_048_576
SOURCE_HOSTS = {
    "docs.langchain.com",
    "modelcontextprotocol.io",
    "www.sqlite.org",
    "fastapi.tiangolo.com",
    "docs.python.org",
    "gofastmcp.com",
}


class CatalogError(Exception):
    """A deliberate static diagnostic that never contains a private path."""


class Resource(BaseModel):
    """Public, bounded resource metadata returned by the MCP tools."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
    title: Annotated[str, Field(min_length=1, max_length=120)]
    topic: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
    summary: Annotated[str, Field(min_length=1, max_length=400)]
    note_path: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}\.md$")]
    source_url: Annotated[str, Field(min_length=1, max_length=300)]


class CatalogSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: int
    resources: Annotated[list[Resource], Field(min_length=1, max_length=100)]


class SearchResult(TypedDict):
    resources: list[Resource]
    count: int


class LookupResult(TypedDict):
    resource: Resource | None


def safe_path(root: Path, relative: str) -> Path:
    """Reject symbolic links and paths outside a caller-selected trusted root."""
    parts = Path(relative).parts
    if Path(relative).is_absolute() or ".." in parts or not parts or root.is_symlink():
        raise CatalogError("Catalog paths must be regular assignment-local paths.")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise CatalogError("Catalog paths must not contain symbolic links.")
    return current


def read_bounded(path: Path, limit: int) -> bytes:
    """Read a regular single-link file without following a final symbolic link."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                raise CatalogError("Catalog file type or size is invalid.")
            value = stream.read(limit + 1)
            if len(value) > limit:
                raise CatalogError("Catalog file exceeds its size limit.")
            return value
    except OSError:
        raise CatalogError("Catalog files are unavailable.") from None


def load_source(root: Path) -> tuple[list[Resource], str]:
    """Verify the ASCII source and every referenced note before trusting a cache."""
    source = read_bounded(safe_path(root, "data/resources.json"), MAX_SOURCE_BYTES)
    try:
        parsed = CatalogSource.model_validate_json(source.decode("ascii"))
        if parsed.schema_version != 1:
            raise ValueError
        records = sorted(parsed.resources, key=lambda item: item.id)
        if len({item.id for item in records}) != len(records):
            raise ValueError
        if len({item.note_path for item in records}) != len(records):
            raise ValueError
        digest = hashlib.sha256(source)
        for item in records:
            # Schema patterns alone do not reject all control characters in text.
            for value in item.model_dump().values():
                if not isinstance(value, str) or not value.isascii() or not value.isprintable():
                    raise ValueError
            url = urlsplit(item.source_url)
            if url.scheme != "https" or url.netloc not in SOURCE_HOSTS or url.fragment or url.query:
                raise ValueError
            note = read_bounded(safe_path(root, "data/notes/" + item.note_path), 16_384)
            note.decode("ascii")
            if not note or b"\x00" in note:
                raise ValueError
            digest.update(item.note_path.encode("ascii") + b"\x00")
            digest.update(len(note).to_bytes(8, "big") + note)
    except (ValueError, UnicodeError, ValidationError):
        raise CatalogError("Catalog sources do not match the public data schema.") from None
    return records, digest.hexdigest()


def database_path(root: Path) -> Path:
    return safe_path(root, ".artifacts/catalog/resources.sqlite")


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open only the fixed, previously validated immutable database."""
    connection = sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA trusted_schema = OFF")
    return connection


def validate_database(path: Path, records: list[Resource], source_digest: str) -> str:
    """Reject unknown, stale, corrupted, or modified database files."""
    raw = read_bounded(path, MAX_DATABASE_BYTES)
    try:
        with closing(open_readonly(path)) as connection:
            if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError
            schema = connection.execute(
                "SELECT name, type, sql FROM sqlite_schema "
                "WHERE name NOT GLOB 'sqlite_*' ORDER BY name"
            ).fetchall()
            expected = [("metadata", "table", METADATA_SQL), ("resources", "table", RESOURCE_SQL)]
            if schema != expected:
                raise ValueError
            if connection.execute("SELECT * FROM metadata").fetchall() != [(source_digest, 1)]:
                raise ValueError
            rows = connection.execute(
                "SELECT id, title, topic, summary, note_path, source_url FROM resources ORDER BY id"
            ).fetchall()
            expected_rows = [tuple(getattr(item, key) for key in COLUMNS) for item in records]
            if rows != expected_rows:
                raise ValueError
    except (sqlite3.Error, ValueError):
        raise CatalogError(
            "Existing catalog is invalid or stale. Move the generated cache aside and rebuild."
        ) from None
    return hashlib.sha256(raw).hexdigest()


def build_catalog(root: Path) -> Path:
    """Create a deterministic cache exclusively, or verify an existing cache.

    Existing files are never overwritten. A stale cache must be moved aside by
    the operator after review. Temporary output is linked into place atomically.
    """
    try:
        records, source_digest = load_source(root)
        output = database_path(root)
        if output.exists():
            validate_database(output, records, source_digest)
            return output
        output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Recheck the fixed path after directory creation.
        output = database_path(root)
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute(RESOURCE_SQL)
            connection.execute(METADATA_SQL)
            connection.execute("INSERT INTO metadata VALUES (?, ?)", (source_digest, 1))
            connection.executemany(
                "INSERT INTO resources VALUES (?, ?, ?, ?, ?, ?)",
                [tuple(getattr(item, key) for key in COLUMNS) for item in records],
            )
            connection.commit()
            serialized = connection.serialize()
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=output.parent, prefix=".building-", delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(serialized)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.chmod(0o400)
            try:
                os.link(temporary, output, follow_symlinks=False)
            except FileExistsError:
                pass  # Another builder won; validate its completed file below.
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        validate_database(output, records, source_digest)
        return output
    except OSError:
        raise CatalogError(
            "Catalog preparation failed without changing an existing file."
        ) from None


class Catalog:
    """Query a prebuilt catalog with fixed SQL and bounded parameters."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = database_path(root)
        records, source_digest = load_source(root)
        self._database_digest = validate_database(self.path, records, source_digest)

    def _connect(self) -> sqlite3.Connection:
        path = database_path(self.root)
        if (
            hashlib.sha256(read_bounded(path, MAX_DATABASE_BYTES)).hexdigest()
            != self._database_digest
        ):
            raise CatalogError("Catalog changed after startup; restart after a reviewed rebuild.")
        try:
            return open_readonly(path)
        except sqlite3.Error:
            raise CatalogError("Catalog lookup is unavailable.") from None

    def search(self, query: str, limit: int = 5) -> SearchResult:
        if not isinstance(query, str) or not 1 <= len(query) <= 200 or not query.strip():
            raise CatalogError("Search query must contain between 1 and 200 characters.")
        if type(limit) is not int or not 1 <= limit <= 10:
            raise CatalogError("Search limit must be an integer between 1 and 10.")
        if not query.isprintable():
            raise CatalogError("Search query must contain printable characters only.")
        try:
            with closing(self._connect()) as connection:
                rows = connection.execute(
                    "SELECT id, title, topic, summary, note_path, source_url FROM resources "
                    "WHERE instr(lower(id || ' ' || title || ' ' || topic || ' ' || summary), "
                    "lower(?)) > 0 ORDER BY id LIMIT ?",
                    (query.strip(), limit),
                ).fetchall()
            records = [
                Resource.model_validate(dict(zip(COLUMNS, row, strict=True))) for row in rows
            ]
            return {"resources": records, "count": len(records)}
        except (sqlite3.Error, ValidationError):
            raise CatalogError("Catalog lookup is unavailable.") from None

    def get(self, resource_id: str) -> LookupResult:
        if not isinstance(resource_id, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9-]{0,63}", resource_id
        ):
            raise CatalogError("Resource identifier must be a valid public catalog identifier.")
        try:
            with closing(self._connect()) as connection:
                row = connection.execute(
                    "SELECT id, title, topic, summary, note_path, source_url "
                    "FROM resources WHERE id = ?",
                    (resource_id,),
                ).fetchone()
            resource = (
                Resource.model_validate(dict(zip(COLUMNS, row, strict=True))) if row else None
            )
            return {"resource": resource}
        except (sqlite3.Error, ValidationError):
            raise CatalogError("Catalog lookup is unavailable.") from None
