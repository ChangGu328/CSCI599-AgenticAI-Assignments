"""Labeled test doubles and synthetic PEP fixtures shared by the RAG tests.

Nothing here is provider evidence. `KeywordEmbeddings` is a deterministic
bag-of-words hashing embedder, and `RecordingChatModel` returns a fixed reply
while recording the messages it received. The fixture PEPs are written for the
tests; they are not copied from the corpus.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
import tarfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

PUBLIC_DOMAIN = (
    "This document is placed in the public domain or under the\n"
    "CC0-1.0-Universal license, whichever is more permissive."
)
DIMENSIONS = 64


class KeywordEmbeddings(Embeddings):
    """TEST DOUBLE: hashed bag-of-words vectors, unit length, no network."""

    model = "test-double-keyword-embeddings"

    def __init__(self) -> None:
        self.calls = 0

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * DIMENSIONS
        for word in re.findall(r"[a-z]{3,}", text.lower()):
            bucket = int(hashlib.sha256(word.encode()).hexdigest(), 16) % DIMENSIONS
            vector[bucket] += 1.0
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        self.calls += 1
        return self._vector(text)


class RecordingChatModel(BaseChatModel):
    """TEST DOUBLE: returns `reply` and keeps the last prompt messages."""

    reply: str = "Answer [S1]."
    seen: list[list[BaseMessage]] = []

    @property
    def _llm_type(self) -> str:
        return "test-double-recording-chat-model"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.seen.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply))])


def make_pep(
    number: int,
    title: str,
    sections: Sequence[tuple[str, str]],
    copyright_text: str | None = PUBLIC_DOMAIN,
    status: str = "Final",
    pep_type: str = "Standards Track",
    extra_headers: str = "",
    preamble: str = "",
) -> str:
    """Write a synthetic PEP with underline-style headings."""
    lines = [
        f"PEP: {number}",
        f"Title: {title}",
        "Author: Ada Example <ada@example.org>, Grace Sample <grace at example.org>",
        f"Status: {status}",
        f"Type: {pep_type}",
        "Created: 05-Jul-2001",
    ]
    if extra_headers:
        lines.append(extra_headers.rstrip("\n"))
    text = "\n".join(lines) + "\n\n"
    if preamble:
        text += preamble + "\n\n"
    for heading, body in sections:
        text += f"{heading}\n{'=' * len(heading)}\n\n{body}\n\n"
    if copyright_text is not None:
        text += f"Copyright\n=========\n\n{copyright_text}\n"
    return text


def sample_peps() -> dict[int, str]:
    """A tiny corpus with distinct topics, one excluded by license."""
    return {
        1: make_pep(
            1,
            "Indentation Guide",
            [
                ("Indentation", "Use four spaces per indentation level in every block."),
                ("Line Length", "Limit all lines to a maximum of seventy nine characters."),
            ],
        ),
        2: make_pep(
            2,
            "Async Await Syntax",
            [
                ("Coroutines", "Native coroutines are declared with async def functions."),
                ("Await Expression", "The await expression suspends the coroutine until done."),
            ],
            extra_headers="Python-Version: 3.5\nTopic: Typing\nRequires: 1",
        ),
        3: make_pep(
            3,
            "Wheel Packaging Format",
            [("Archive Layout", "A wheel archive is a zip file with a dist info directory.")],
            extra_headers="Superseded-By: 2\nReplaces: 1",
        ),
        4: make_pep(
            4,
            "Restricted Document",
            [("Body", "Spaces tabs wheels coroutines and everything else.")],
            extra_headers="Python-Version: 2.7",
            copyright_text="This document is licensed under the Open Publication License.",
        ),
    }


def make_archive(peps: dict[int, str], extra: Iterable[tuple[str, bytes]] = ()) -> bytes:
    """Build a .tar.gz shaped like the GitHub archive of python/peps."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        entries = [(f"peps-abc/peps/pep-{n:04d}.rst", t.encode()) for n, t in peps.items()]
        for name, data in [*entries, *extra]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def build_sample_index(path: Path, chunk_size: int = 1200, chunk_overlap: int = 150) -> list[Any]:
    """Parse, chunk, embed with the test double, and store the sample corpus."""
    from src.rag.chunking import chunk_documents, ids_digest, texts_digest
    from src.rag.pep import parse_pep
    from src.rag.store import build_index

    documents = [parse_pep(text) for text in sample_peps().values()]
    chunks = chunk_documents([d for d in documents if d.admitted], chunk_size, chunk_overlap)
    vectors = KeywordEmbeddings().embed_documents([chunk.text for chunk in chunks])
    build_index(
        path,
        chunks,
        vectors,
        {
            "embedding_model": KeywordEmbeddings.model,
            "embedding_dimension": DIMENSIONS,
            "chunk_size": chunk_size,
            "chunk_overlap": chunk_overlap,
            "chunk_count": len(chunks),
            "chunk_ids_sha256": ids_digest(chunks),
            "chunk_texts_sha256": texts_digest(chunks),
            "corpus_commit": "test-fixture",
        },
    )
    return chunks


def build_sample_db(path: Path, chunks: list[Any], digest: str | None = None) -> Path:
    """Metadata DB with the FTS5 lexical index for the sample corpus."""
    from src.data.metadata_db import build_metadata_db
    from src.rag.chunking import ids_digest
    from src.rag.pep import parse_pep

    documents = [parse_pep(text) for text in sample_peps().values()]
    info = {"chunk_ids_sha256": digest or ids_digest(chunks), "corpus_commit": "test-fixture"}
    build_metadata_db(path, documents, chunks, info)
    return path


def test_keyword_embeddings_are_deterministic_unit_vectors() -> None:
    double = KeywordEmbeddings()
    first, second = double.embed_documents(["four spaces", "four spaces"])
    assert first == second
    assert math.isclose(sum(v * v for v in first), 1.0)


def test_recording_model_returns_fixed_reply() -> None:
    model = RecordingChatModel(reply="fixed", seen=[])
    assert model.invoke("hello").content == "fixed"
    assert len(model.seen) == 1
