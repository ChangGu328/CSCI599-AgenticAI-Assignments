"""Live retrieval acceptance over paraphrased questions (T-RAG-06).

    uv run --frozen python -m src.rag.retrieval_check \
        --questions evaluation/m2/retrieval_questions.json --report <fresh path>

Each question names one or more target (PEP number, section substring) pairs.
A question is a document hit when any of the top-k chunks comes from a target
PEP, and a section hit when such a chunk's section path contains the target
section text (case-insensitive). The query is embedded with the index's model
(paid, a few hundred tokens per question); ranking is Chroma cosine distance.
Thresholds come from `src/rag/parameters.py` and were fixed before measuring.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langchain_core.embeddings import Embeddings

from src.config import ASSIGNMENT_ROOT, Settings
from src.rag.embeddings import EmbeddingError, OpenAIEmbedder, cost_usd
from src.rag.parameters import (
    METADATA_DB_PATH,
    MIN_DOCUMENT_HIT_RATE,
    MIN_SECTION_HIT_RATE,
    TOP_K,
    resolve,
)
from src.rag.retriever import (
    FusionSettings,
    IndexMismatch,
    RetrievalResult,
    Retriever,
    open_retriever,
)
from src.rag.store import IndexUnavailable, open_collection


def load_questions(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    questions = data["questions"]
    ids = [item["id"] for item in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("Question IDs must be unique.")
    for item in questions:
        if not item.get("question") or not item.get("targets"):
            raise ValueError(f"Question {item.get('id')} needs text and targets.")
    return list(questions)


def score(result: RetrievalResult, targets: list[dict[str, Any]]) -> dict[str, Any]:
    document_rank = section_rank = None
    for chunk in result.chunks:
        for target in targets:
            if chunk.pep_number != int(target["pep"]):
                continue
            document_rank = document_rank or chunk.rank
            section = str(target.get("section") or "").lower()
            if section_rank is None and (not section or section in chunk.section_path.lower()):
                section_rank = chunk.rank
    return {
        "document_hit": document_rank is not None,
        "section_hit": section_rank is not None,
        "first_document_rank": document_rank,
        "first_section_rank": section_rank,
    }


def evaluate(
    retriever: Retriever, questions: list[dict[str, Any]], k: int, mode: str | None = None
) -> dict[str, Any]:
    rows = []
    for item in questions:
        result = retriever.retrieve(
            item["question"], k=k, pep_numbers=item.get("pep_filter") or (), mode=mode
        )
        rows.append(
            {
                "id": item["id"],
                "pep_filter": list(result.pep_filter),
                "targets": item["targets"],
                **score(result, item["targets"]),
                "retrieved": result.chunk_ids,
                "mode": result.mode,
                "lexical_ranks": [chunk.lexical_rank for chunk in result.chunks],
                "vector_ranks": [chunk.vector_rank for chunk in result.chunks],
                "top_similarity": round(result.chunks[0].similarity, 4) if result.chunks else None,
                "retrieval_ms": result.timings_ms,
            }
        )
    unfiltered = [row for row in rows if not row["pep_filter"]]
    filtered = [row for row in rows if row["pep_filter"]]

    def rate(items: list[dict[str, Any]], key: str) -> float:
        return round(sum(1 for row in items if row[key]) / len(items), 4) if items else 0.0

    reciprocal = [
        1 / row["first_section_rank"] if row["first_section_rank"] else 0.0 for row in unfiltered
    ]
    totals = [row["retrieval_ms"]["total"] for row in rows]
    section_rate = rate(unfiltered, "section_hit")
    document_rate = rate(unfiltered, "document_hit")
    filtered_ok = all(
        all(
            chunk_id.startswith(tuple(f"pep-{n:04d}#" for n in row["pep_filter"]))
            for chunk_id in row["retrieved"]
        )
        for row in filtered
    )
    modes = sorted({row["mode"] for row in rows})
    return {
        "k": k,
        "retrieval_modes_used": modes,
        "questions": len(rows),
        "unfiltered_questions": len(unfiltered),
        "filtered_questions": len(filtered),
        "section_hit_rate_at_k": section_rate,
        "document_hit_rate_at_k": document_rate,
        "section_mrr_at_k": round(statistics.mean(reciprocal), 4) if reciprocal else 0.0,
        "filtered_section_hit_rate_at_k": rate(filtered, "section_hit"),
        "filter_respected": filtered_ok,
        "thresholds": {
            "section_hit_rate": MIN_SECTION_HIT_RATE,
            "document_hit_rate": MIN_DOCUMENT_HIT_RATE,
        },
        "passed": section_rate >= MIN_SECTION_HIT_RATE
        and document_rate >= MIN_DOCUMENT_HIT_RATE
        and filtered_ok,
        "latency_ms": {
            "median_total": round(statistics.median(totals), 2) if totals else None,
            "max_total": round(max(totals), 2) if totals else None,
        },
        "results": rows,
    }


class CachingEmbedder(Embeddings):
    """Embed each distinct query once, so a tuning grid pays for one embedding per
    question. Delegates to the real embedder; the model name is unchanged."""

    def __init__(self, inner: OpenAIEmbedder) -> None:
        self.inner = inner
        self.model = inner.model
        self._cache: dict[str, list[float]] = {}

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.inner.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        if text not in self._cache:
            self._cache[text] = self.inner.embed_query(text)
        return self._cache[text]


def tune(
    indexes: dict[str, tuple[Path, Path]],
    questions: list[dict[str, Any]],
    embedder: Embeddings,
    k: int,
) -> dict[str, Any]:
    """ADR 0015 step 6 grid on a development set. Each point runs the production
    retriever; the vector-only rate of each index is reported for comparison."""
    grid = [(n, w) for n in (20, 50) for w in (0.5, 1.0)]
    rows = []
    for label, (chroma_dir, db_path) in indexes.items():
        baseline = open_retriever(chroma_dir, embedder, k=k)
        vector = evaluate(baseline, questions, k, mode="vector")
        rows.append({"index": label, "mode": "vector", **_rates(vector)})
        for candidates, lexical_weight in grid:
            settings = FusionSettings(candidates=candidates, lexical_weight=lexical_weight)
            retriever = open_retriever(
                chroma_dir, embedder, k=k, lexical_db=db_path, fusion=settings
            )
            if retriever.mode != "hybrid":
                raise ValueError(
                    f"{label}: lexical index unavailable ({retriever.lexical_status})."
                )
            result = evaluate(retriever, questions, k)
            rows.append({"index": label, "mode": "hybrid", **settings.as_dict(), **_rates(result)})
    return {"grid": rows}


def _rates(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "section_hit_rate_at_k": result["section_hit_rate_at_k"],
        "document_hit_rate_at_k": result["document_hit_rate_at_k"],
        "section_mrr_at_k": result["section_mrr_at_k"],
        "filter_respected": result["filter_respected"],
        "section_misses": [row["id"] for row in result["results"] if not row["section_hit"]],
    }


def validate_labels(collection: Any, questions: list[dict[str, Any]]) -> list[str]:
    """Labels that match no chunk in the index. Reads metadata only: no query
    embedding, no retrieval, no paid call (ADR 0014 step 6)."""
    paths: dict[int, set[str]] = {}
    total = int(collection.count())
    for offset in range(0, total, 5000):
        batch = collection.get(limit=5000, offset=offset, include=["metadatas"])
        for meta in batch["metadatas"] or []:
            paths.setdefault(int(meta["pep"]), set()).add(str(meta["section_path"]).lower())
    problems = []
    for item in questions:
        for target in item["targets"]:
            pep = int(target["pep"])
            section = str(target.get("section") or "").lower()
            sections = paths.get(pep)
            if not sections:
                problems.append(f"{item['id']}: PEP {pep} has no chunks in the index")
            elif section and not any(section in path for path in sections):
                problems.append(
                    f"{item['id']}: no PEP {pep} chunk has a section path containing "
                    f"{target['section']!r}"
                )
        for number in item.get("pep_filter") or []:
            if int(number) not in paths:
                problems.append(f"{item['id']}: filtered PEP {number} has no chunks in the index")
    return problems


def run_live(
    settings: Settings,
    chroma_dir: Path,
    questions_path: Path,
    k: int,
    lexical_db: Path | None,
    also_vector_only: bool,
) -> dict[str, Any]:
    if settings.openai_api_key is None:
        raise EmbeddingError("OPENAI_API_KEY is not configured.")
    embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
    retriever = open_retriever(chroma_dir, embedder, k=k, lexical_db=lexical_db)
    result: dict[str, Any] = {
        "retriever": {
            "mode": retriever.mode,
            "lexical_status": retriever.lexical_status,
            "fusion": retriever.fusion.as_dict(),
        },
        "index": {
            key: retriever.collection.metadata.get(key)
            for key in (
                "embedding_model",
                "embedding_dimension",
                "chunk_size",
                "chunk_overlap",
                "chunk_count",
                "chunk_ids_sha256",
                "corpus_commit",
            )
        },
    }
    questions = load_questions(questions_path)
    result.update(evaluate(retriever, questions, k))
    if also_vector_only:
        # Information only (ADR 0015): the same questions with the vector path alone.
        vector_only = evaluate(retriever, questions, k, mode="vector")
        result["vector_only_information"] = {
            key: vector_only[key]
            for key in (
                "section_hit_rate_at_k",
                "document_hit_rate_at_k",
                "section_mrr_at_k",
                "filter_respected",
            )
        }
    result["embedding_tokens_billed"] = embedder.prompt_tokens
    result["embedding_cost_usd"] = round(cost_usd(embedder.prompt_tokens), 6)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--questions", required=True)
    parser.add_argument("--env-file", default=str(ASSIGNMENT_ROOT / ".env"))
    parser.add_argument("--chroma-dir")
    parser.add_argument("--k", type=int, default=TOP_K)
    parser.add_argument("--label", default="final index", help="Short ASCII label for the report.")
    parser.add_argument("--report", help="Fresh evidence path to write.")
    parser.add_argument(
        "--lexical-db",
        default=str(METADATA_DB_PATH),
        help="Metadata database with the FTS5 index; 'none' for vector-only.",
    )
    parser.add_argument(
        "--also-vector-only",
        action="store_true",
        help="Also report vector-only rates in the same run (information only).",
    )
    parser.add_argument(
        "--tune",
        action="append",
        default=[],
        metavar="LABEL=CHROMA_DIR,DB_PATH",
        help="Development tuning grid (ADR 0015) over one or more built indexes.",
    )
    parser.add_argument(
        "--validate-labels",
        action="store_true",
        help="Only check that every label matches an indexed chunk (no retrieval, free).",
    )
    args = parser.parse_args(argv)
    if args.report and Path(args.report).exists():
        print("Refusing to overwrite existing evidence; choose a fresh path.", file=sys.stderr)
        return 2
    questions_path = resolve(Path(args.questions))
    settings = Settings(_env_file=args.env_file)  # type: ignore[call-arg]
    report: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": "T-RAG-06 vector similarity retrieval (live query embeddings)",
        "label": args.label,
        "questions_file": questions_path.relative_to(ASSIGNMENT_ROOT).as_posix()
        if questions_path.is_relative_to(ASSIGNMENT_ROOT)
        else questions_path.name,
        "questions_sha256": hashlib.sha256(questions_path.read_bytes()).hexdigest(),
        "env_file_present": Path(args.env_file).is_file(),
    }
    chroma_dir = (
        resolve(Path(args.chroma_dir)) if args.chroma_dir else settings.resolved_chroma_dir()
    )
    try:
        if args.tune:
            if settings.openai_api_key is None:
                raise EmbeddingError("OPENAI_API_KEY is not configured.")
            inner = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
            indexes = {}
            for spec in args.tune:
                label, _, paths = spec.partition("=")
                chroma_text, _, db_text = paths.partition(",")
                indexes[label] = (resolve(Path(chroma_text)), resolve(Path(db_text)))
            report.update(
                {
                    "check": "ADR 0015 hybrid fusion tuning on a development set (not acceptance)",
                    **tune(indexes, load_questions(questions_path), CachingEmbedder(inner), args.k),
                    "embedding_tokens_billed": inner.prompt_tokens,
                    "embedding_cost_usd": round(cost_usd(inner.prompt_tokens), 6),
                    "passed": True,
                }
            )
        elif args.validate_labels:
            problems = validate_labels(open_collection(chroma_dir), load_questions(questions_path))
            report.update(
                {
                    "check": "T-RAG-06 label validation (metadata only; no retrieval)",
                    "label_problems": problems,
                    "passed": not problems,
                }
            )
        else:
            lexical_db = None if args.lexical_db == "none" else resolve(Path(args.lexical_db))
            report.update(
                run_live(
                    settings, chroma_dir, questions_path, args.k, lexical_db, args.also_vector_only
                )
            )
    except (EmbeddingError, IndexUnavailable, IndexMismatch, ValueError, KeyError) as error:
        report.update({"passed": False, "error": f"{type(error).__name__}: {error}"})
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
