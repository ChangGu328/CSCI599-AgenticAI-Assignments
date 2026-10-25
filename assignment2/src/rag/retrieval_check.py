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

from src.config import ASSIGNMENT_ROOT, Settings
from src.rag.embeddings import EmbeddingError, OpenAIEmbedder, cost_usd
from src.rag.parameters import MIN_DOCUMENT_HIT_RATE, MIN_SECTION_HIT_RATE, TOP_K, resolve
from src.rag.retriever import IndexMismatch, RetrievalResult, Retriever, open_retriever
from src.rag.store import IndexUnavailable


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


def evaluate(retriever: Retriever, questions: list[dict[str, Any]], k: int) -> dict[str, Any]:
    rows = []
    for item in questions:
        result = retriever.retrieve(item["question"], k=k, pep_numbers=item.get("pep_filter") or ())
        rows.append(
            {
                "id": item["id"],
                "pep_filter": list(result.pep_filter),
                "targets": item["targets"],
                **score(result, item["targets"]),
                "retrieved": result.chunk_ids,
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
    return {
        "k": k,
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
    try:
        if settings.openai_api_key is None:
            raise EmbeddingError("OPENAI_API_KEY is not configured.")
        embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
        chroma_dir = (
            resolve(Path(args.chroma_dir)) if args.chroma_dir else settings.resolved_chroma_dir()
        )
        retriever = open_retriever(chroma_dir, embedder, k=args.k)
        report["index"] = {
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
        }
        report.update(evaluate(retriever, load_questions(questions_path), args.k))
        report["embedding_tokens_billed"] = embedder.prompt_tokens
        report["embedding_cost_usd"] = round(cost_usd(embedder.prompt_tokens), 6)
    except (EmbeddingError, IndexUnavailable, IndexMismatch, ValueError, KeyError) as error:
        report.update({"passed": False, "error": f"{type(error).__name__}: {error}"})
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
