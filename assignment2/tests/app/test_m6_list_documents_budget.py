"""Review finding F2 (review of 52d0e8f): list_documents lists as many PEPs as it did
before the Python version was added to each row.

At 52d0e8f every row gained " | Python-Version X.Y" while the text budget stayed at
4,500 characters, so a wide filter such as topic=Typing (49 PEPs) listed only the
oldest 40 and the newest PEPs fell off. Now the suffix is " | Python X.Y" and
list_documents has its own budget of 5,200 characters, still inside the agent's
6,000-character tool-log entry. A labeled document-store double returns 49 rows shaped
like the typing PEPs; no index or database is read.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.agents import tools
from src.agents.tools import ListDocumentsArgs
from src.rag.documents import DocumentInfo


def typing_like_rows(count: int = 49) -> list[DocumentInfo]:
    return [
        DocumentInfo(
            number=480 + n,
            title=f"Typing feature number {n:02d} here",
            status="Final",
            type="Standards Track",
            created="11-Jan-2021",
            license="public-domain",
            in_text_corpus=True,
            chunk_count=12,
            url=f"https://peps.python.org/pep-0{480 + n}/",
            python_versions=("3.12",),
        )
        for n in range(count)
    ]


class Rows:
    """LABELED TEST DOUBLE: a document store whose list_documents returns fixed rows."""

    def list_documents(self, *, limit: int, **filters: Any) -> tuple[list[DocumentInfo], int]:
        rows = typing_like_rows()
        return rows[:limit], len(rows)


class Deps:
    documents = Rows()


@pytest.mark.asyncio
async def test_49_typing_like_rows_with_their_python_version_are_all_listed() -> None:
    out = await tools._list_documents(
        ListDocumentsArgs(topic="Typing", limit=100),
        Deps(),  # type: ignore[arg-type]
        "summary",
    )
    header, *lines = out.summary.splitlines()
    assert header == "list_documents matched 49 PEP(s); 49 of them are listed here."
    assert len(lines) == 49 and all(line.endswith("| Python 3.12") for line in lines)
    # The whole summary, with the call's arguments, fits one tool-log entry.
    assert len(out.summary) + 640 <= 6_000
