"""T-DOC-03: the documented RAG values equal the values the code uses."""

from __future__ import annotations

import re
from pathlib import Path

from src.config import DEFAULT_OPENAI_EMBEDDING_MODEL
from src.data.sql_tool import DEFAULT_MAX_ROWS, DEFAULT_TIME_LIMIT_SECONDS
from src.rag import parameters as p
from src.rag.citations import NOT_IN_SOURCES
from src.rag.lexical import FTS_TABLE, FTS_TOKENIZER
from src.rag.pep import ADMITTED_LICENSES

DOC = Path(__file__).resolve().parents[2] / "docs" / "sections" / "rag-pipeline.md"

EXPECTED = {
    "Corpus": p.CORPUS_NAME,
    "Source repository": p.CORPUS_REPOSITORY_URL,
    "Pinned commit": p.CORPUS_COMMIT,
    "Files read": "peps/pep-NNNN.rst",
    "Admitted license classes": ", ".join(sorted(ADMITTED_LICENSES)),
    "Chunk size (characters, body only)": str(p.CHUNK_SIZE),
    "Chunk overlap (characters)": str(p.CHUNK_OVERLAP),
    "Sections not embedded": ", ".join(p.EXCLUDED_SECTION_TITLES),
    "Chunk ID format": "pep-NNNN#sSS-cCC",
    "Embedding model": DEFAULT_OPENAI_EMBEDDING_MODEL,
    "Vector store collection": p.COLLECTION_NAME,
    "Distance": p.DISTANCE_SPACE,
    "Top-k": str(p.TOP_K),
    "Retrieval mode": p.RETRIEVAL_MODE,
    "Fusion method": "weighted reciprocal rank fusion",
    "Candidates per method (N)": str(p.FUSION_CANDIDATES),
    "RRF constant (K)": str(p.RRF_K),
    "Vector weight": str(p.VECTOR_WEIGHT),
    "Lexical weight": str(p.LEXICAL_WEIGHT),
    "Lexical index": f"SQLite FTS5 {FTS_TABLE}, bm25()",
    "FTS5 tokenizer": FTS_TOKENIZER,
    "Minimum admitted documents": str(p.MIN_CORPUS_DOCUMENTS),
    "Minimum chunks": str(p.MIN_CORPUS_CHUNKS),
    "Minimum section hit rate at k": str(p.MIN_SECTION_HIT_RATE),
    "Minimum document hit rate at k": str(p.MIN_DOCUMENT_HIT_RATE),
    "SQL row cap": str(DEFAULT_MAX_ROWS),
    "SQL time limit (seconds)": str(DEFAULT_TIME_LIMIT_SECONDS),
}


def documented_values() -> dict[str, str]:
    text = DOC.read_text(encoding="utf-8")
    section = text.split("## Configuration values", 1)[1].split("\n## ", 1)[0]
    return dict(re.findall(r"^\| ([^|]+?) \| `([^`]*)` \|$", section, re.MULTILINE))


def test_documented_values_match_configuration() -> None:
    assert documented_values() == EXPECTED


def test_document_states_the_citation_rule_and_example_id() -> None:
    text = " ".join(DOC.read_text(encoding="utf-8").split())
    assert NOT_IN_SOURCES in text
    assert "pep-0008#s04-c02" in text
    assert DOC.read_text(encoding="utf-8").isascii()


def test_fusion_defaults_match_the_retriever() -> None:
    from src.rag.retriever import FusionSettings

    settings = FusionSettings()
    assert (settings.candidates, settings.rrf_k) == (p.FUSION_CANDIDATES, p.RRF_K)
    assert (settings.vector_weight, settings.lexical_weight) == (p.VECTOR_WEIGHT, p.LEXICAL_WEIGHT)
