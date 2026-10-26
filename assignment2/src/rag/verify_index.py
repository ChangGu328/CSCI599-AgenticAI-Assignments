"""Check the persisted index against the manifests (T-RAG-02). No network calls.

    uv run --frozen python -m src.rag.verify_index --report <fresh evidence path>

Checks: the collection opens; its chunk count and sorted-ID digest equal the
tracked corpus manifest, the generated index manifest, and the collection
metadata; IDs are unique; the stored vector size equals the recorded embedding
dimension; the distance space is cosine; the configured query embedding model
equals the index model (RAG-09); the metadata database lists the same chunks;
and its FTS5 lexical index (hybrid retrieval, ADR 0015) holds exactly those
chunks and was built for this vector index.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.config import ASSIGNMENT_ROOT, Settings
from src.data.sql_tool import SqlToolError, run_query
from src.rag.corpus import CorpusError, load_manifest
from src.rag.lexical import FTS_TABLE, LexicalIndex
from src.rag.parameters import (
    CORPUS_MANIFEST_PATH,
    DISTANCE_SPACE,
    INDEX_MANIFEST_PATH,
    METADATA_DB_PATH,
    resolve,
)
from src.rag.store import IndexUnavailable, collection_facts, open_collection


def _digest(ids: list[str]) -> str:
    return hashlib.sha256(("\n".join(sorted(ids)) + "\n").encode("utf-8")).hexdigest()


def verify(
    chroma_dir: Path,
    db_path: Path,
    index_manifest_path: Path,
    query_model: str,
    tracked_manifest_path: Path = CORPUS_MANIFEST_PATH,
) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    facts: dict[str, Any] = {}
    issues: list[str] = []
    try:
        tracked = load_manifest(tracked_manifest_path)["chunking"]
        built = json.loads(index_manifest_path.read_text(encoding="utf-8"))
        collection = open_collection(chroma_dir)
        stored = collection_facts(collection)
    except (CorpusError, IndexUnavailable, OSError, ValueError) as error:
        return {"passed": False, "issues": [f"{type(error).__name__}: {error}"], "checks": {}}
    meta = stored["metadata"]
    ids = stored["ids"]
    digest = _digest(ids)
    pinned = (meta.get("chunk_size"), meta.get("chunk_overlap")) == (
        tracked["chunk_size"],
        tracked["chunk_overlap"],
    )
    checks["chunk_params_match_tracked_manifest"] = pinned
    checks["ids_unique"] = len(ids) == len(set(ids))
    checks["count_matches_tracked_manifest"] = stored["count"] == tracked["chunk_count"]
    checks["ids_digest_matches_tracked_manifest"] = digest == tracked["chunk_ids_sha256"]
    checks["count_matches_index_manifest"] = stored["count"] == built.get("chunk_count")
    checks["ids_digest_matches_index_manifest"] = digest == built.get("chunk_ids_sha256")
    checks["ids_digest_matches_collection_metadata"] = digest == meta.get("chunk_ids_sha256")
    checks["texts_digest_recorded_consistently"] = (
        meta.get("chunk_texts_sha256")
        == built.get("chunk_texts_sha256")
        == tracked["chunk_texts_sha256"]
    )
    checks["embedding_model_recorded"] = bool(meta.get("embedding_model"))
    checks["query_model_equals_index_model"] = meta.get("embedding_model") == query_model
    checks["vector_size_equals_recorded_dimension"] = stored["dimension"] > 0 and stored[
        "dimension"
    ] == meta.get("embedding_dimension")
    checks["distance_space_cosine"] = stored["space"] == DISTANCE_SPACE
    try:
        db_ids = [
            row[0] for row in run_query(db_path, "SELECT chunk_id FROM chunks", max_rows=10**6).rows
        ]
        corpus_rows = run_query(
            db_path, "SELECT COUNT(*), SUM(in_text_corpus) FROM peps", max_rows=1
        ).rows[0]
        checks["metadata_db_chunks_match_index"] = _digest(db_ids) == digest and len(db_ids) == len(
            ids
        )
        facts["metadata_db_peps"] = corpus_rows[0]
        facts["metadata_db_peps_in_text_corpus"] = corpus_rows[1]
    except SqlToolError as error:
        checks["metadata_db_chunks_match_index"] = False
        issues.append(f"Metadata database: {error}")
    # Hybrid retrieval (ADR 0015): the lexical index must hold exactly these chunks.
    lexical_status = LexicalIndex(db_path).status(str(meta.get("chunk_ids_sha256") or ""))
    checks["lexical_index_built_for_this_vector_index"] = lexical_status == "ok"
    facts["lexical_index_status"] = lexical_status
    try:
        fts_ids = [
            row[0]
            for row in run_query(db_path, f"SELECT chunk_id FROM {FTS_TABLE}", max_rows=10**6).rows
        ]
        checks["lexical_index_rows_match_index"] = _digest(fts_ids) == digest and len(
            fts_ids
        ) == len(ids)
        facts["lexical_index_rows"] = len(fts_ids)
    except SqlToolError as error:
        checks["lexical_index_rows_match_index"] = False
        issues.append(f"Lexical index: {error}")
    facts.update(
        {
            "chunk_count": stored["count"],
            "chunk_ids_sha256": digest,
            "embedding_model": meta.get("embedding_model"),
            "embedding_dimension": meta.get("embedding_dimension"),
            "stored_vector_size": stored["dimension"],
            "distance_space": stored["space"],
            "corpus_commit": meta.get("corpus_commit"),
            "chunk_size": meta.get("chunk_size"),
            "chunk_overlap": meta.get("chunk_overlap"),
            "built_at_utc": meta.get("built_at_utc"),
            "configured_query_model": query_model,
        }
    )
    issues.extend(name for name, ok in checks.items() if not ok)
    return {"passed": not issues, "checks": checks, "facts": facts, "issues": issues}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--env-file",
        default=str(ASSIGNMENT_ROOT / ".env"),
        help="Read only for CHROMA_PERSIST_DIR and the embedding model name.",
    )
    parser.add_argument("--chroma-dir")
    parser.add_argument("--db-path", default=str(METADATA_DB_PATH))
    parser.add_argument("--index-manifest", default=str(INDEX_MANIFEST_PATH))
    parser.add_argument("--report", help="Fresh evidence path to write.")
    args = parser.parse_args(argv)
    settings = Settings(_env_file=args.env_file)  # type: ignore[call-arg]
    chroma_dir = (
        resolve(Path(args.chroma_dir)) if args.chroma_dir else settings.resolved_chroma_dir()
    )
    result = verify(
        chroma_dir,
        resolve(Path(args.db_path)),
        resolve(Path(args.index_manifest)),
        settings.openai_embedding_model,
    )
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": "T-RAG-02 index integrity (no network or paid calls)",
        **result,
    }
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.report:
        target = Path(args.report)
        if target.exists():
            print("Refusing to overwrite existing evidence; choose a fresh path.", file=sys.stderr)
            return 2
        target.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
