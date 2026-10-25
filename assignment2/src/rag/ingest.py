"""Build the PEP vector index and the metadata database in one run.

    uv run --frozen python -m src.rag.ingest estimate
    uv run --frozen python -m src.rag.ingest build --report <fresh evidence path>
    uv run --frozen python -m src.rag.ingest build-db   # metadata DB + lexical index only

`estimate` makes no paid call: it verifies the pinned source, chunks it, and
prints the token count and cost estimate. `build` also embeds every chunk with
the configured OpenAI embedding model (paid, bounded by --max-cost-usd), then
writes the Chroma index, the SQLite metadata database, and a generated index
manifest. Each output is written beside its target and moved into place only
when complete.

Credentials come from `Settings` (environment, then the --env-file). Key values
are never printed or written; reports record only whether a key was configured.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.config import ASSIGNMENT_ROOT, Settings
from src.data.metadata_db import build_metadata_db
from src.rag.chunking import Chunk, chunk_documents, ids_digest, texts_digest
from src.rag.corpus import (
    CorpusError,
    VerifiedCorpus,
    admitted_documents,
    files_digest,
    load_verified_corpus,
    verify_chunks,
)
from src.rag.embeddings import EmbeddingError, OpenAIEmbedder, cost_usd, estimate_tokens
from src.rag.parameters import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    COLLECTION_NAME,
    CORPUS_COMMIT,
    DISTANCE_SPACE,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_PRICE_USD_PER_MILLION_TOKENS,
    INDEX_MANIFEST_PATH,
    INGESTION_MAX_COST_USD,
    METADATA_DB_PATH,
    MIN_CORPUS_CHUNKS,
    MIN_CORPUS_DOCUMENTS,
    resolve,
)
from src.rag.store import IndexUnavailable, build_index, open_collection


class IngestionError(RuntimeError):
    """The build cannot proceed. The message is safe to print."""


def display_path(path: Path) -> str:
    """Assignment-relative path for reports; never an absolute local path."""
    try:
        return path.resolve().relative_to(ASSIGNMENT_ROOT.resolve()).as_posix()
    except ValueError:
        return f"<outside the assignment>/{path.name}"


def plan(
    chunk_size: int, chunk_overlap: int, refresh: bool
) -> tuple[VerifiedCorpus, list[Chunk], dict[str, Any]]:
    corpus = load_verified_corpus(refresh=refresh)
    admitted = admitted_documents(corpus.documents)
    chunks = chunk_documents(admitted, chunk_size, chunk_overlap)
    manifest_plan = corpus.manifest["chunking"]
    pinned = (chunk_size, chunk_overlap) == (
        manifest_plan["chunk_size"],
        manifest_plan["chunk_overlap"],
    )
    issues = verify_chunks(chunks, corpus.manifest) if pinned else []
    if issues:
        raise IngestionError(
            "The chunk plan differs from the tracked manifest: " + "; ".join(issues)
        )
    if len(admitted) < MIN_CORPUS_DOCUMENTS or len(chunks) < MIN_CORPUS_CHUNKS:
        raise IngestionError("The corpus is below the size threshold in src/rag/parameters.py.")
    tokens, method = estimate_tokens([chunk.text for chunk in chunks])
    summary = {
        "corpus_commit": CORPUS_COMMIT,
        "files_verified": len(corpus.files),
        "files_sha256": files_digest(corpus.files),
        "documents_admitted": len(admitted),
        "documents_excluded": len(corpus.documents) - len(admitted),
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
        "chunk_plan_matches_tracked_manifest": pinned,
        "chunk_count": len(chunks),
        "chunk_ids_sha256": ids_digest(chunks),
        "chunk_texts_sha256": texts_digest(chunks),
        "chunk_body_chars_max": max(len(chunk.body) for chunk in chunks),
        "embedded_chars": sum(len(chunk.text) for chunk in chunks),
        "estimated_tokens": tokens,
        "estimate_method": method,
        "estimated_cost_usd": round(cost_usd(tokens), 4),
        "price_usd_per_million_tokens": EMBEDDING_PRICE_USD_PER_MILLION_TOKENS,
    }
    return corpus, chunks, summary


def embed_all(embedder: OpenAIEmbedder, chunks: list[Chunk]) -> list[list[float]]:
    vectors: list[list[float]] = []
    texts = [chunk.text for chunk in chunks]
    for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        vectors.extend(embedder.embed_documents(texts[start : start + EMBEDDING_BATCH_SIZE]))
        print(f"embedded {len(vectors)}/{len(texts)} chunks", file=sys.stderr, flush=True)
    return vectors


def corpus_info(
    index_metadata: dict[str, Any], corpus: VerifiedCorpus, summary: dict[str, Any]
) -> dict[str, str]:
    """Rows for the metadata database's corpus_info table."""
    info = {key: str(value) for key, value in index_metadata.items()}
    info.update(
        {
            "documents_in_db": str(len(corpus.documents)),
            "documents_in_text_corpus": str(summary["documents_admitted"]),
            "license_policy": corpus.manifest["license"]["policy"],
        }
    )
    return info


def write_index_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def build_db(args: argparse.Namespace) -> dict[str, Any]:
    """Rebuild only the metadata database and its lexical index (no paid call).

    The chunk plan must equal the one the existing vector index was built from,
    so the lexical and vector indexes always describe the same chunks.
    """
    corpus, chunks, summary = plan(args.chunk_size, args.chunk_overlap, args.refresh)
    settings = Settings(_env_file=args.env_file)  # type: ignore[call-arg]
    chroma_dir = (
        resolve(Path(args.chroma_dir)) if args.chroma_dir else settings.resolved_chroma_dir()
    )
    try:
        metadata = dict(open_collection(chroma_dir).metadata or {})
    except IndexUnavailable as error:
        raise IngestionError(f"No vector index to match: {error}") from None
    if metadata.get("chunk_ids_sha256") != summary["chunk_ids_sha256"]:
        raise IngestionError(
            "The chunk plan differs from the vector index; run `build` to rebuild both."
        )
    db_path = resolve(Path(args.db_path))
    db_counts = build_metadata_db(
        db_path, corpus.documents.values(), chunks, corpus_info(metadata, corpus, summary)
    )
    manifest_path = resolve(Path(args.index_manifest))
    if manifest_path.is_file():
        index_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        index_manifest["metadata_db_rows"] = db_counts
        write_index_manifest(manifest_path, index_manifest)
    return {
        **summary,
        "paid_calls": 0,
        "vector_index_chunk_ids_sha256": metadata.get("chunk_ids_sha256"),
        "metadata_db": display_path(db_path),
        "metadata_db_rows": db_counts,
    }


def build(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    corpus, chunks, summary = plan(args.chunk_size, args.chunk_overlap, args.refresh)
    if summary["estimated_cost_usd"] > args.max_cost_usd:
        raise IngestionError(
            f"Estimated cost {summary['estimated_cost_usd']} USD exceeds the "
            f"{args.max_cost_usd} USD bound; nothing was embedded."
        )
    settings = Settings(_env_file=args.env_file)  # type: ignore[call-arg]
    if settings.openai_api_key is None:
        raise IngestionError("OPENAI_API_KEY is not configured; nothing was embedded.")
    embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
    embed_started = time.perf_counter()
    vectors = embed_all(embedder, chunks)
    embed_seconds = time.perf_counter() - embed_started
    dimension = len(vectors[0])
    if any(len(vector) != dimension for vector in vectors):
        raise IngestionError("Embedding vectors have inconsistent sizes.")
    built_at = datetime.now(UTC).isoformat()
    index_metadata: dict[str, str | int | float | bool] = {
        "embedding_model": embedder.model,
        "embedding_dimension": dimension,
        "distance_space": DISTANCE_SPACE,
        "corpus_commit": CORPUS_COMMIT,
        "chunk_size": args.chunk_size,
        "chunk_overlap": args.chunk_overlap,
        "chunk_count": len(chunks),
        "chunk_ids_sha256": summary["chunk_ids_sha256"],
        "chunk_texts_sha256": summary["chunk_texts_sha256"],
        "built_at_utc": built_at,
    }
    chroma_dir = (
        resolve(Path(args.chroma_dir)) if args.chroma_dir else settings.resolved_chroma_dir()
    )
    db_path = resolve(Path(args.db_path))
    store_started = time.perf_counter()
    build_index(chroma_dir, chunks, vectors, index_metadata)
    store_seconds = time.perf_counter() - store_started
    info = corpus_info(index_metadata, corpus, summary)
    db_counts = build_metadata_db(db_path, corpus.documents.values(), chunks, info)
    index_manifest = {
        **summary,
        **index_metadata,
        "collection": COLLECTION_NAME,
        "chroma_dir": display_path(chroma_dir),
        "metadata_db": display_path(db_path),
        "metadata_db_rows": db_counts,
        "embedding_requests": embedder.requests,
        "embedding_tokens_billed": embedder.prompt_tokens,
        "embedding_cost_usd": round(cost_usd(embedder.prompt_tokens), 4),
    }
    manifest_path = resolve(Path(args.index_manifest))
    write_index_manifest(manifest_path, index_manifest)
    return {
        **index_manifest,
        "index_manifest": display_path(manifest_path),
        "env_file_present": bool(args.env_file and Path(args.env_file).is_file()),
        "credentials_configured": {"openai": True},
        "timings_seconds": {
            "embedding": round(embed_seconds, 2),
            "store": round(store_seconds, 2),
            "total": round(time.perf_counter() - started, 2),
        },
    }


def write_report(path: str | None, report: dict[str, Any]) -> None:
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if path:
        target = Path(path)
        if target.exists():
            raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
        target.write_text(text, encoding="utf-8")
    print(text, end="")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("estimate", "build", "build-db"):
        command = sub.add_parser(name)
        command.add_argument("--chunk-size", type=int, default=CHUNK_SIZE)
        command.add_argument("--chunk-overlap", type=int, default=CHUNK_OVERLAP)
        command.add_argument("--refresh", action="store_true", help="Download a fresh archive.")
        command.add_argument("--report", help="Fresh evidence path to write.")
    for name in ("build", "build-db"):
        command = sub.choices[name]
        command.add_argument("--env-file", default=str(ASSIGNMENT_ROOT / ".env"))
        command.add_argument("--chroma-dir", help="Default: CHROMA_PERSIST_DIR from settings.")
        command.add_argument("--db-path", default=str(METADATA_DB_PATH))
        command.add_argument("--index-manifest", default=str(INDEX_MANIFEST_PATH))
    sub.choices["build"].add_argument("--max-cost-usd", type=float, default=INGESTION_MAX_COST_USD)
    args = parser.parse_args(argv)
    captured = datetime.now(UTC).isoformat()
    try:
        if args.action == "estimate":
            _, _, summary = plan(args.chunk_size, args.chunk_overlap, args.refresh)
            report = {"captured_at_utc": captured, "action": "estimate", "paid_calls": 0, **summary}
        elif args.action == "build-db":
            report = {"captured_at_utc": captured, "action": "build-db", **build_db(args)}
        else:
            report = {"captured_at_utc": captured, "action": "build", **build(args)}
        report["passed"] = True
    except (CorpusError, IngestionError, EmbeddingError) as error:
        report = {
            "captured_at_utc": captured,
            "action": args.action,
            "passed": False,
            "error": str(error),
        }
    write_report(args.report, report)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
