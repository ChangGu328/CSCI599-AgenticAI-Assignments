"""RAGAS evaluation runner (M2 dry run; M9 extends this canonical file).

    uv run --frozen python -m src.eval.ragas_eval \
        --questions evaluation/m2/dev_ragas_dry_run.json --report <fresh evidence path>

For each question the runner:

1. retrieves the top-k chunks from the persisted index;
2. generates an answer through the M2 LCEL chain with an explicitly chosen chat
   model (evaluation picks the model directly; the router is M3/M4);
3. scores faithfulness, answer relevance, context precision (with reference),
   and context recall with RAGAS.

The judge is the configured OpenAI model, wrapped with
`bypass_temperature=True`, because it accepts only its default temperature.

Cost bound: samples are scored one at a time. Billed tokens are metered from
response usage and priced with the dated table below. The run stops before a
sample whose projected total would exceed `--max-cost-usd`.

Privacy: RAGAS usage analytics are disabled before RAGAS is imported. Model
output text is written only to a local, Git-ignored file under `.artifacts/`,
never to the evidence report. Key values are never printed or written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from src.config import ASSIGNMENT_ROOT, Settings
from src.rag.chain import build_rag_chain
from src.rag.embeddings import OpenAIEmbedder, cost_usd
from src.rag.parameters import METADATA_DB_PATH, TOP_K, resolve
from src.rag.retriever import open_retriever

# RAGAS posts usage analytics to a third party unless this opt-out is set
# (ragas/_analytics.py in ragas 0.4.3, cached on first use). Set it before any
# RAGAS import, keeping an explicit user choice (ADR 0016).
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")

METRIC_NAMES = (
    "faithfulness",
    "answer_relevancy",
    "llm_context_precision_with_reference",
    "context_recall",
)
CALL_TIMEOUT_SECONDS = 120.0
# Evaluation-only output cap for the generator (thinking tokens count toward it).
# Production keeps no hidden output cap; this bounds an explicit evaluation run.
GENERATOR_MAX_OUTPUT_TOKENS = 4096
# Conservative projected cost of the first sample, used only until a sample has
# been metered; afterwards the largest metered sample cost is used.
FIRST_SAMPLE_ESTIMATE_USD = 0.30


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cached_input: float | None
    source: str
    read_on: str
    note: str = ""


# USD per one million tokens, read from the providers' pages on the dates shown.
PRICES = {
    "gpt-6-sol": Price(
        2.00, 10.00, 0.20, "https://developers.openai.com/api/docs/models/gpt-6-sol", "2026-10-25"
    ),
    "gemini-3.8-flash": Price(
        0.75,
        3.75,
        None,
        "https://ai.google.dev/gemini-api/docs/pricing",
        "2026-10-25",
        "Standard paid tier through 2026-12-31; output includes thinking tokens.",
    ),
}


class UnpricedModel(RuntimeError):
    """A model without a dated price cannot be run under a cost bound."""


def price_for(model_name: str) -> tuple[str, Price]:
    name = model_name.removeprefix("models/")
    for key, price in PRICES.items():
        if name == key or name.startswith(key + "-"):
            return key, price
    raise UnpricedModel(f"No dated price for model {model_name!r}.")


def usage_cost(usage: dict[str, Any]) -> float:
    """Cost of `UsageMetadataCallbackHandler.usage_metadata` (model name -> usage)."""
    total = 0.0
    for model_name, item in usage.items():
        _, price = price_for(model_name)
        inputs = int(item.get("input_tokens", 0) or 0)
        outputs = int(item.get("output_tokens", 0) or 0)
        cached = int((item.get("input_token_details") or {}).get("cache_read", 0) or 0)
        cached_rate = price.cached_input if price.cached_input is not None else price.input
        total += (inputs - cached) * price.input + cached * cached_rate + outputs * price.output
    return total / 1_000_000


def plain_usage(usage: dict[str, Any]) -> dict[str, dict[str, int]]:
    out = {}
    for model_name, item in usage.items():
        details = item.get("output_token_details") or {}
        out[model_name.removeprefix("models/")] = {
            "input_tokens": int(item.get("input_tokens", 0) or 0),
            "output_tokens": int(item.get("output_tokens", 0) or 0),
            "reasoning_tokens": int(details.get("reasoning", 0) or 0),
        }
    return out


def make_generator(settings: Settings, provider: str) -> BaseChatModel:
    """Explicit evaluation generator. Anthropic is not offered here (no dated price)."""
    if provider == "google":
        if settings.google_api_key is None:
            raise RuntimeError("GOOGLE_API_KEY is not configured.")
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            api_key=settings.google_api_key.get_secret_value(),
            max_tokens=GENERATOR_MAX_OUTPUT_TOKENS,
            timeout=CALL_TIMEOUT_SECONDS,
            max_retries=1,
        )
    if provider == "openai":
        if settings.openai_api_key is None:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.openai_model,
            api_key=SecretStr(settings.openai_api_key.get_secret_value()),
            max_completion_tokens=GENERATOR_MAX_OUTPUT_TOKENS,
            timeout=CALL_TIMEOUT_SECONDS,
            max_retries=1,
        )
    raise ValueError(f"Unknown generator provider {provider!r}.")


def load_questions(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    questions = data["questions"]
    if len({q["id"] for q in questions}) != len(questions):
        raise ValueError("Question IDs must be unique.")
    for item in questions:
        if not item.get("question") or not item.get("reference"):
            raise ValueError(f"Question {item.get('id')} needs text and a reference answer.")
    return dict(data)


def scrub(text: str, secrets: list[str]) -> str:
    for value in secrets:
        if value:
            text = text.replace(value, "[REDACTED]")
    return text.encode("ascii", errors="backslashreplace").decode("ascii")[:400]


def score_sample(
    question: str,
    reference: str,
    contexts: list[str],
    response: str,
    judge: Any,
    judge_embeddings: Any,
    handler: UsageMetadataCallbackHandler,
) -> dict[str, float]:
    from ragas import EvaluationDataset, SingleTurnSample, evaluate
    from ragas.dataset_schema import EvaluationResult
    from ragas.metrics import (
        Faithfulness,
        LLMContextPrecisionWithReference,
        LLMContextRecall,
        ResponseRelevancy,
    )
    from ragas.run_config import RunConfig

    sample = SingleTurnSample(
        user_input=question,
        retrieved_contexts=contexts,
        response=response,
        reference=reference,
    )
    result = evaluate(
        EvaluationDataset(samples=[sample]),
        metrics=[
            Faithfulness(),
            ResponseRelevancy(),
            LLMContextPrecisionWithReference(),
            LLMContextRecall(),
        ],
        llm=judge,
        embeddings=judge_embeddings,
        callbacks=[handler],
        run_config=RunConfig(timeout=int(CALL_TIMEOUT_SECONDS) * 2, max_retries=2, max_workers=4),
        raise_exceptions=True,
        show_progress=False,
    )
    if not isinstance(result, EvaluationResult):
        raise RuntimeError("RAGAS returned no result.")
    return {name: float(value) for name, value in result.scores[0].items()}


def run(args: argparse.Namespace) -> dict[str, Any]:
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper

    settings = Settings(_env_file=args.env_file)  # type: ignore[call-arg]
    secrets = [
        value.get_secret_value()
        for value in (settings.openai_api_key, settings.google_api_key, settings.anthropic_api_key)
        if value is not None
    ]
    questions_path = resolve(Path(args.questions))
    data = load_questions(questions_path)
    questions = data["questions"][: args.limit]
    if settings.openai_api_key is None:
        raise RuntimeError("OPENAI_API_KEY is not configured.")
    from langchain_openai import ChatOpenAI

    generator = make_generator(settings, args.generator)
    generator_model = settings.gemini_model if args.generator == "google" else settings.openai_model
    for model in (generator_model, settings.openai_model):
        price_for(model)  # refuse unpriced models before any paid call
    embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
    chroma_dir = (
        resolve(Path(args.chroma_dir)) if args.chroma_dir else settings.resolved_chroma_dir()
    )
    lexical_db = None if args.lexical_db == "none" else resolve(Path(args.lexical_db))
    retriever = open_retriever(chroma_dir, embedder, k=args.k, lexical_db=lexical_db)
    chain = build_rag_chain(retriever, generator)
    judge = LangchainLLMWrapper(
        ChatOpenAI(
            model=settings.openai_model,
            api_key=SecretStr(settings.openai_api_key.get_secret_value()),
            timeout=CALL_TIMEOUT_SECONDS,
            max_retries=1,
        ),
        bypass_temperature=True,
    )
    judge_embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
    judge_embeddings = LangchainEmbeddingsWrapper(judge_embedder)

    rows: list[dict[str, Any]] = []
    answers: list[dict[str, Any]] = []
    spent = 0.0
    sample_costs: list[float] = []
    stopped = None
    for item in questions:
        projected = spent + (max(sample_costs) if sample_costs else FIRST_SAMPLE_ESTIMATE_USD)
        if projected > args.max_cost_usd:
            stopped = f"Stopped before {item['id']}: projected {projected:.4f} USD exceeds bound."
            break
        handler = UsageMetadataCallbackHandler()
        tokens_before = embedder.prompt_tokens + judge_embedder.prompt_tokens
        started = time.perf_counter()
        row: dict[str, Any] = {"id": item["id"]}
        try:
            answer = chain.invoke({"question": item["question"]}, config={"callbacks": [handler]})
            generated = time.perf_counter()
            scores = score_sample(
                item["question"],
                item["reference"],
                [chunk.text for chunk in answer.retrieval.chunks],
                answer.answer,
                judge,
                judge_embeddings,
                handler,
            )
            row.update(
                {
                    "retrieved": answer.retrieval.chunk_ids,
                    "citations": [c.chunk_id for c in answer.citations],
                    "citation_status": answer.status,
                    "invalid_markers": answer.invalid_markers,
                    "answer_chars": len(answer.answer),
                    "scores": {name: round(scores.get(name, math.nan), 4) for name in METRIC_NAMES},
                    "seconds": {
                        "rag_chain": round(generated - started, 2),
                        "ragas": round(time.perf_counter() - generated, 2),
                    },
                    "status": "scored",
                }
            )
            answers.append({"id": item["id"], "answer": answer.answer, "raw": answer.raw_answer})
        except Exception as error:  # noqa: BLE001 - a failed sample is recorded, never hidden
            row.update(
                {"status": "failed", "error": scrub(f"{type(error).__name__}: {error}", secrets)}
            )
        usage = dict(handler.usage_metadata)
        embedding_tokens = embedder.prompt_tokens + judge_embedder.prompt_tokens - tokens_before
        cost = usage_cost(usage) + cost_usd(embedding_tokens)
        row.update(
            {
                "usage": plain_usage(usage),
                "embedding_tokens": embedding_tokens,
                "cost_usd": round(cost, 6),
            }
        )
        metered = {price_for(name)[0] for name in row["usage"]}
        if row["status"] == "scored" and not {generator_model, settings.openai_model} <= metered:
            row["status"] = "failed"
            row["error"] = "Model token usage was not metered; the cost bound cannot be enforced."
            rows.append(row)
            stopped = "Stopped: usage metering failed."
            break
        spent += cost
        sample_costs.append(cost)
        rows.append(row)

    scored = [row for row in rows if row["status"] == "scored"]
    means = {
        name: round(sum(row["scores"][name] for row in scored) / len(scored), 4)
        if scored and all(math.isfinite(row["scores"][name]) for row in scored)
        else None
        for name in METRIC_NAMES
    }
    answers_path = ASSIGNMENT_ROOT / ".artifacts" / "m2-ragas-dry-run" / f"{uuid4().hex[:12]}.json"
    answers_path.parent.mkdir(parents=True, exist_ok=True)
    answers_path.write_text(
        json.dumps(answers, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return {
        "questions_file": questions_path.relative_to(ASSIGNMENT_ROOT).as_posix()
        if questions_path.is_relative_to(ASSIGNMENT_ROOT)
        else questions_path.name,
        "questions_sha256": hashlib.sha256(questions_path.read_bytes()).hexdigest(),
        "set_type": data.get("set_type"),
        "k": args.k,
        "retriever": {
            "mode": retriever.mode,
            "lexical_status": retriever.lexical_status,
            "fusion": retriever.fusion.as_dict(),
        },
        "index": {
            key: retriever.collection.metadata.get(key)
            for key in (
                "embedding_model",
                "chunk_size",
                "chunk_overlap",
                "chunk_count",
                "chunk_ids_sha256",
                "corpus_commit",
            )
        },
        "generator": {
            "provider": args.generator,
            "model": generator_model,
            "max_output_tokens": GENERATOR_MAX_OUTPUT_TOKENS,
        },
        "judge": {
            "provider": "openai",
            "model": settings.openai_model,
            "bypass_temperature": True,
            "temperature_sent": False,
        },
        "judge_embeddings": settings.openai_embedding_model,
        "metrics": list(METRIC_NAMES),
        "prices_usd_per_million_tokens": {
            key: {
                "input": p.input,
                "output": p.output,
                "cached_input": p.cached_input,
                "source": p.source,
                "read_on": p.read_on,
                "note": p.note,
            }
            for key, p in PRICES.items()
        },
        "max_cost_usd": args.max_cost_usd,
        "ragas_usage_tracking_disabled": os.environ.get("RAGAS_DO_NOT_TRACK") == "true",
        "samples_requested": len(questions),
        "samples_scored": len(scored),
        "stopped_early": stopped,
        "mean_scores": means,
        "total_cost_usd": round(spent, 6),
        "results": rows,
        "answers_saved_locally": "yes, under .artifacts/ (Git-ignored); not part of this report",
        "passed": len(scored) == len(questions)
        and stopped is None
        and all(value is not None for value in means.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--questions", required=True)
    parser.add_argument("--env-file", default=str(ASSIGNMENT_ROOT / ".env"))
    parser.add_argument("--chroma-dir")
    parser.add_argument(
        "--lexical-db",
        default=str(METADATA_DB_PATH),
        help="Metadata database with the FTS5 index; 'none' for vector-only.",
    )
    parser.add_argument("--generator", choices=["google", "openai"], default="google")
    parser.add_argument("--k", type=int, default=TOP_K)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--max-cost-usd", type=float, default=1.0)
    parser.add_argument("--report", help="Fresh evidence path to write.")
    args = parser.parse_args(argv)
    if args.report and Path(args.report).exists():
        print("Refusing to overwrite existing evidence; choose a fresh path.", file=sys.stderr)
        return 2
    report: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": "M2 RAGAS dry run: the evaluation path works end to end (not M9 results)",
        "env_file_present": Path(args.env_file).is_file(),
    }
    try:
        report.update(run(args))
    except Exception as error:  # noqa: BLE001 - every failure is reported
        report.update({"passed": False, "error": f"{type(error).__name__}"})
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
