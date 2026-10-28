"""Whole-document access for the Summary Agent: list PEPs and read one in order.

`get_document` returns every indexed chunk of one PEP in document order (section,
then piece), read from the same Chroma collection that retrieval uses, so each
piece keeps its chunk ID for citations. `list_documents` filters the metadata
database through the read-only SQL connection with bound parameters.

PEPs excluded by the license gate (ADR 0012) have metadata but no text in the
index. Both functions say so plainly instead of treating them as missing.

`DocumentInfo` carries a PEP's header facts from the metadata database, including the
Python versions it targets (its Python-Version header), so the agents can state them:
the PEP text chunks rarely repeat them (held-out suite A, A04-c2 and A08-c1; owner
decision of 2026-10-28T05:31:18Z).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from src.data.sql_tool import SqlToolError, connect_readonly
from src.rag.retriever import RetrievedChunk

MAX_PEP_NUMBER: Final = 9999
DEFAULT_LIST_LIMIT: Final = 25
MAX_LIST_LIMIT: Final = 100


class DocumentError(Exception):
    """A document request could not be served. The message is safe to show.

    `infrastructure` is true when the index or the metadata database itself is
    unavailable (a failure to disclose), false for a request-specific answer such
    as a PEP number that does not exist.
    """

    def __init__(self, message: str, *, infrastructure: bool = False) -> None:
        super().__init__(message)
        self.infrastructure = infrastructure


@dataclass(frozen=True)
class DocumentInfo:
    number: int
    title: str
    status: str
    type: str
    created: str
    license: str
    in_text_corpus: bool
    chunk_count: int | None
    url: str
    # The PEP's Python-Version header values, oldest first (empty when it has none).
    python_versions: tuple[str, ...] = ()

    def facts(self) -> str:
        """The PEP's header facts in one line, for tool output the agents read."""
        line = f"PEP {self.number} ({self.title}): status {self.status}, type {self.type}"
        line += f", created {self.created}"
        if self.python_versions:
            line += f", Python-Version {', '.join(self.python_versions)}"
        return line

    def excluded_notice(self) -> str | None:
        if self.in_text_corpus:
            return None
        return (
            f"PEP {self.number} ({self.title}) is in the metadata database, but its text "
            f"is not in the local licensed corpus (license class: {self.license}), so the "
            "corpus has no chunks of it to cite. Its header facts are available locally; a "
            "public web page about it can still be read and cited as a web source."
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "title": self.title,
            "status": self.status,
            "type": self.type,
            "created": self.created,
            "license": self.license,
            "in_text_corpus": self.in_text_corpus,
            "chunk_count": self.chunk_count,
            "url": self.url,
            "python_versions": list(self.python_versions),
        }


@dataclass(frozen=True)
class Document:
    info: DocumentInfo
    chunks: tuple[RetrievedChunk, ...]

    @property
    def text(self) -> str:
        return "\n\n".join(chunk.text for chunk in self.chunks)


_INFO_COLUMNS = (
    "number, title, status, type, created, license, in_text_corpus, chunk_count, url, "
    "(SELECT group_concat(version, ',') FROM pep_python_versions "
    "WHERE pep_python_versions.pep_number = peps.number)"
)


def _version_key(version: str) -> tuple[tuple[int, str], ...]:
    return tuple((int(part), "") if part.isdigit() else (0, part) for part in version.split("."))


def _versions(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(sorted({v.strip() for v in str(value).split(",") if v.strip()}, key=_version_key))


def _info(row: tuple[Any, ...]) -> DocumentInfo:
    return DocumentInfo(
        number=int(row[0]),
        title=str(row[1]),
        status=str(row[2]),
        type=str(row[3]),
        created=str(row[4]),
        license=str(row[5]),
        in_text_corpus=bool(row[6]),
        chunk_count=int(row[7]) if row[7] is not None else None,
        url=str(row[8]),
        python_versions=_versions(row[9]),
    )


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class DocumentStore:
    """Read whole PEPs from the vector index and their facts from the metadata DB."""

    def __init__(self, collection_opener: Callable[[], Any], db_path: Path) -> None:
        self._open_collection = collection_opener
        self.db_path = db_path

    def _query(self, sql: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        try:
            connection = connect_readonly(self.db_path)
        except SqlToolError as error:
            raise DocumentError(str(error), infrastructure=True) from None
        try:
            return list(connection.execute(sql, params).fetchall())
        except sqlite3.Error as error:
            raise DocumentError(
                f"The metadata query failed ({type(error).__name__}).", infrastructure=True
            ) from None
        finally:
            connection.close()

    def info(self, numbers: list[int]) -> dict[int, DocumentInfo]:
        """Header facts for the given PEP numbers that exist."""
        wanted = sorted({n for n in numbers if 0 <= n <= MAX_PEP_NUMBER})
        if not wanted:
            return {}
        marks = ", ".join("?" * len(wanted))
        rows = self._query(
            f"SELECT {_INFO_COLUMNS} FROM peps WHERE number IN ({marks})", tuple(wanted)
        )
        return {int(row[0]): _info(row) for row in rows}

    def get_document(self, number: int) -> Document:
        """Every indexed chunk of one PEP in order. Raises DocumentError."""
        if not 0 <= number <= MAX_PEP_NUMBER:
            raise DocumentError(f"{number} is not a valid PEP number.")
        info = self.info([number]).get(number)
        if info is None:
            raise DocumentError(f"PEP {number} does not exist at the pinned corpus commit.")
        if not info.in_text_corpus:
            return Document(info=info, chunks=())
        try:
            collection = self._open_collection()
            raw = collection.get(where={"pep": number}, include=["documents", "metadatas"])
        except DocumentError:
            raise
        except Exception as error:  # noqa: BLE001 - any store failure degrades the same way
            name = type(error).__name__
            raise DocumentError(
                f"The text index is unavailable ({name}).", infrastructure=True
            ) from None
        rows = sorted(
            zip(raw["ids"], raw["documents"], raw["metadatas"], strict=True),
            key=lambda item: (
                int((item[2] or {}).get("section_index", 0)),
                int((item[2] or {}).get("chunk_index", 0)),
            ),
        )
        chunks = tuple(
            RetrievedChunk(
                rank=position,
                chunk_id=str(identifier),
                pep_number=int((meta or {}).get("pep", number)),
                title=str((meta or {}).get("title", info.title)),
                section_path=str((meta or {}).get("section_path", "")),
                url=str((meta or {}).get("url", info.url)),
                text=str(text or ""),
                distance=0.0,
            )
            for position, (identifier, text, meta) in enumerate(rows, start=1)
        )
        return Document(info=info, chunks=chunks)

    def list_documents(
        self,
        *,
        status: str | None = None,
        pep_type: str | None = None,
        topic: str | None = None,
        title_contains: str | None = None,
        author_contains: str | None = None,
        created_year_from: int | None = None,
        created_year_to: int | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> tuple[list[DocumentInfo], int]:
        """Matching PEPs (number order) and the total match count."""
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("lower(status) = lower(?)")
            params.append(status)
        if pep_type:
            clauses.append("lower(type) = lower(?)")
            params.append(pep_type)
        if topic:
            clauses.append(
                "number IN (SELECT pep_number FROM pep_topics WHERE lower(topic) = lower(?))"
            )
            params.append(topic)
        if title_contains:
            clauses.append("title LIKE ? ESCAPE '\\'")
            params.append(f"%{_escape_like(title_contains)}%")
        if author_contains:
            clauses.append(
                "number IN (SELECT pep_number FROM pep_authors WHERE name LIKE ? ESCAPE '\\')"
            )
            params.append(f"%{_escape_like(author_contains)}%")
        if created_year_from is not None:
            clauses.append("created_year >= ?")
            params.append(created_year_from)
        if created_year_to is not None:
            clauses.append("created_year <= ?")
            params.append(created_year_to)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        size = max(1, min(int(limit), MAX_LIST_LIMIT))
        total = int(self._query(f"SELECT COUNT(*) FROM peps{where}", tuple(params))[0][0])
        rows = self._query(
            f"SELECT {_INFO_COLUMNS} FROM peps{where} ORDER BY number LIMIT ?",
            (*params, size),
        )
        return [_info(row) for row in rows], total
