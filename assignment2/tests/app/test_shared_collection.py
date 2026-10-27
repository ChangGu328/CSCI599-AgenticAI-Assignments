"""Review finding R1: concurrent document reads and retrieval on a cold start.

chromadb 1.5.9 caches one client system per index path without a lock, so opening the
same index from several threads at once failed in a fresh process (reproduced with
four concurrent `get_document` calls). The service now shares one collection per index
directory, opened once behind a lock. Each check runs in a fresh subprocess, because
the race only shows before the first open in a process."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

from test_rag_doubles import build_sample_db, build_sample_index

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = textwrap.dedent(
    """
    import asyncio, json, sys
    from pathlib import Path
    sys.path[:0] = [{tests!r}, {root!r}]
    from test_rag_doubles import KeywordEmbeddings
    from src.agents.tools import GetDocumentArgs, SearchCorpusArgs, TOOLS
    from src.config import Settings
    from src.graph.context import GraphDeps
    from src.rag.lexical import LexicalIndex
    from src.rag.retriever import Retriever
    from src.rag.shared_collection import shared_collection

    index, db = Path(sys.argv[1]), Path(sys.argv[2])
    handle = shared_collection(index)
    deps = GraphDeps.from_settings(
        Settings.model_construct(),
        retriever=lambda: Retriever(handle.get(), KeywordEmbeddings(), lexical=LexicalIndex(db)),
        db_path=db,
        chroma_dir=index,
    )

    async def main():
        calls = [TOOLS["get_document"].run(GetDocumentArgs(pep_number=n), deps.tools, "summary")
                 for n in (1, 2, 3, 1)]
        calls += [TOOLS["search_corpus"].run(SearchCorpusArgs(query=q), deps.tools, "research")
                  for q in ("indentation", "coroutines")]
        outputs = await asyncio.gather(*calls)
        print(json.dumps([[o.tool, o.status, len(o.chunks)] for o in outputs]))

    asyncio.run(main())
    """
)


def test_concurrent_reads_in_a_fresh_process(tmp_path: Path) -> None:
    index, db = tmp_path / "index", tmp_path / "peps.sqlite"
    build_sample_db(db, build_sample_index(index))
    script = tmp_path / "race.py"
    script.write_text(
        SCRIPT.format(tests=str(ROOT / "tests" / "app"), root=str(ROOT)), encoding="utf-8"
    )
    for _ in range(3):
        done = subprocess.run(
            [sys.executable, str(script), str(index), str(db)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-2000:]
        results = json.loads(done.stdout.strip().splitlines()[-1])
        assert all(status == "ok" for _, status, _ in results), results
        assert [count > 0 for _, _, count in results] == [True] * 6


def test_one_collection_object_per_index_directory(tmp_path: Path) -> None:
    from src.rag.shared_collection import SharedCollection, shared_collection

    opened: list[Path] = []

    def opener(path: Path) -> object:
        opened.append(path)
        return object()

    handle = SharedCollection(tmp_path, opener)
    assert handle.get() is handle.get()
    assert opened == [tmp_path] and handle.state == "ok"
    assert shared_collection(tmp_path) is shared_collection(tmp_path / ".")


def test_a_failed_open_is_retried_and_reported(tmp_path: Path) -> None:
    import pytest

    from src.rag.shared_collection import SharedCollection
    from src.rag.store import IndexUnavailable

    attempts: list[int] = []

    def opener(path: Path) -> object:
        attempts.append(1)
        if len(attempts) == 1:
            raise IndexUnavailable("No index at the configured path (index).")
        return object()

    handle = SharedCollection(tmp_path, opener)
    with pytest.raises(IndexUnavailable):
        handle.get()
    assert handle.state == "failed" and "No index" in handle.detail
    handle.get()
    assert handle.state == "ok" and len(attempts) == 2
