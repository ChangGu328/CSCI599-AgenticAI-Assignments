"""RAGAS judges and per-sample scoring (ADR 0061 Sections 4 to 6).

Two judges score every sample: OpenAI gpt-6-sol and Anthropic claude-sonnet-5-5,
built with the production factory `src.llm.providers.build_chat_model` and wrapped
in RAGAS `LangchainLLMWrapper` with:

- `bypass_temperature=True`: gpt-6-sol accepts only its default temperature, and
  Anthropic must never receive one (ADR 0007);
- `bypass_n=True`: answer relevancy then makes its three generations as three
  calls instead of asking for `n=3`.

Each metric is scored on its own; an exception after RAGAS's own retries gives NaN
for that metric only, with the error class recorded (the NaN rule). Judge token
usage is metered with a callback per judge pass and priced only with
`src/llm/pricing.py`; judge embeddings are priced with `src/rag/embeddings.py`.

RAGAS is imported only inside functions, after its usage analytics are disabled
(ADR 0016).
"""

from __future__ import annotations

import asyncio
import math
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from langchain_core.callbacks import UsageMetadataCallbackHandler

from src.config import Provider, Settings
from src.llm.failures import classify_exception
from src.llm.pricing import estimate_cost
from src.llm.usage import TokenUsage, normalize_usage
from src.rag.embeddings import OpenAIEmbedder
from src.rag.embeddings import cost_usd as embedding_cost_usd

# RAGAS posts usage analytics unless this opt-out is set before its first import
# (ragas/_analytics.py in ragas 0.4.3). Keep an explicit user choice (ADR 0016).
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")

JUDGE_PROVIDERS: Final[tuple[Provider, ...]] = ("anthropic", "openai")
# Failure kinds (src.llm.failures) that say nothing about the answer being judged: a
# metric that fails this way stops the run instead of adding a NaN (ADR 0064).
INFRASTRUCTURE_KINDS: Final = frozenset(
    {"rate_limit", "server_error", "connection", "timeout", "auth", "not_found", "configuration"}
)
# RAGAS metric name -> the handout's name.
METRICS: Final[dict[str, str]] = {
    "faithfulness": "faithfulness",
    "answer_relevancy": "answer relevance",
    "llm_context_precision_with_reference": "context precision",
    "context_recall": "context recall",
}
JUDGE_CALL_TIMEOUT_SECONDS: Final = 180.0
# SDK retries with backoff for judge calls only (rate limits during the parallel run;
# a judge failure becomes NaN and is never rerun). Graph calls keep production settings.
JUDGE_SDK_MAX_RETRIES: Final = 4
METRIC_TIMEOUT_SECONDS: Final = 600.0
RAGAS_MAX_RETRIES: Final = 2


@dataclass
class JudgeResult:
    """One judge's scores for one sample, with what it cost."""

    judge: Provider
    model: str
    scores: dict[str, float]
    errors: dict[str, str] = field(default_factory=dict)
    failure_kinds: dict[str, str] = field(default_factory=dict)
    usage: TokenUsage = field(default_factory=TokenUsage)
    cost_usd: float = 0.0
    embedding_tokens: int = 0
    seconds: float = 0.0

    @property
    def infrastructure_failures(self) -> dict[str, str]:
        return {m: k for m, k in self.failure_kinds.items() if k in INFRASTRUCTURE_KINDS}

    def as_record(self) -> dict[str, Any]:
        return {
            "judge": self.judge,
            "model": self.model,
            "scores": {
                name: (round(value, 4) if math.isfinite(value) else None)
                for name, value in self.scores.items()
            },
            "nan_metrics": sorted(n for n, v in self.scores.items() if not math.isfinite(v)),
            "errors": dict(self.errors),
            "failure_kinds": dict(self.failure_kinds),
            "usage": self.usage.model_dump(),
            "cost_usd": round(self.cost_usd, 6),
            "embedding_tokens": self.embedding_tokens,
            "seconds": round(self.seconds, 2),
        }


class Scorer(Protocol):
    """Scores one sample with one judge (the real RAGAS judge or a labeled double)."""

    judge: Provider
    model: str

    async def score(
        self, question: str, response: str, contexts: Sequence[str], reference: str
    ) -> JudgeResult: ...


def usage_from(handler: UsageMetadataCallbackHandler) -> TokenUsage:
    """All usage the handler saw, summed over the model names it was keyed by."""
    total = TokenUsage()
    for item in handler.usage_metadata.values():
        total = total + normalize_usage(dict(item))
    return total


def judge_cost(judge: Provider, model: str, usage: TokenUsage) -> float:
    """Judge cost from `src/llm/pricing.py`; an unpriced judge cannot run."""
    estimate = estimate_cost(judge, model, usage)
    if estimate is None:
        raise RuntimeError(f"No dated price for judge model {model!r}.")
    return estimate.usd


class RagasJudge:
    """A real RAGAS judge (paid calls). Build with `build_judges`."""

    def __init__(self, judge: Provider, model: str, llm: Any, embedder: OpenAIEmbedder) -> None:
        self.judge = judge
        self.model = model
        self.llm = llm
        self.embedder = embedder

    def _metrics(self) -> list[Any]:
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.metrics import (
            Faithfulness,
            LLMContextPrecisionWithReference,
            LLMContextRecall,
            ResponseRelevancy,
        )
        from ragas.run_config import RunConfig

        embeddings = LangchainEmbeddingsWrapper(self.embedder)
        metrics = [
            Faithfulness(llm=self.llm),
            ResponseRelevancy(llm=self.llm, embeddings=embeddings),
            LLMContextPrecisionWithReference(llm=self.llm),
            LLMContextRecall(llm=self.llm),
        ]
        config = RunConfig(timeout=int(JUDGE_CALL_TIMEOUT_SECONDS), max_retries=RAGAS_MAX_RETRIES)
        for metric in metrics:
            metric.init(config)
        return metrics

    async def score(
        self, question: str, response: str, contexts: Sequence[str], reference: str
    ) -> JudgeResult:
        from ragas import SingleTurnSample

        sample = SingleTurnSample(
            user_input=question,
            retrieved_contexts=list(contexts),
            response=response,
            reference=reference,
        )
        handler = UsageMetadataCallbackHandler()
        tokens_before = self.embedder.prompt_tokens
        started = time.perf_counter()
        metrics = self._metrics()

        async def one(metric: Any) -> tuple[str, float, str | None, str | None]:
            try:
                value = await metric.single_turn_ascore(
                    sample, callbacks=[handler], timeout=METRIC_TIMEOUT_SECONDS
                )
                return metric.name, float(value), None, None
            except Exception as error:  # noqa: BLE001 - the NaN rule records every failure
                kind = classify_exception(error).kind
                return metric.name, math.nan, type(error).__name__, kind

        outcomes = await asyncio.gather(*(one(metric) for metric in metrics))
        usage = usage_from(handler)
        result = JudgeResult(
            judge=self.judge,
            model=self.model,
            scores={name: value for name, value, _, _ in outcomes},
            errors={name: error for name, _, error, _ in outcomes if error},
            failure_kinds={name: kind for name, _, _, kind in outcomes if kind},
            usage=usage,
            embedding_tokens=self.embedder.prompt_tokens - tokens_before,
            seconds=time.perf_counter() - started,
        )
        result.cost_usd = judge_cost(self.judge, self.model, usage) + embedding_cost_usd(
            result.embedding_tokens
        )
        return result


def build_judges(settings: Settings) -> list[RagasJudge]:
    """The two pre-registered judges, in report order (Anthropic, then OpenAI)."""
    from ragas.llms import LangchainLLMWrapper

    from src.llm.providers import build_chat_model

    if settings.openai_api_key is None:
        raise RuntimeError("OPENAI_API_KEY is needed for the judges' embeddings.")
    judges = []
    for provider in JUDGE_PROVIDERS:
        model = settings.provider_model(provider)
        chat = build_chat_model(
            settings,
            provider,
            model=model,
            timeout_seconds=JUDGE_CALL_TIMEOUT_SECONDS,
            max_retries=JUDGE_SDK_MAX_RETRIES,
        )
        llm = LangchainLLMWrapper(chat, bypass_temperature=True, bypass_n=True)
        embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
        judges.append(RagasJudge(provider, model, llm, embedder))
    return judges


# Which provider writes the final answer in each configuration: finalize runs on the
# reasoning tier (OpenAI) when routed, and on the forced provider otherwise.
ANSWER_WRITER: Final[Mapping[str, Provider]] = {
    "routed": "openai",
    "forced-openai": "openai",
    "forced-anthropic": "anthropic",
    "forced-google": "google",
}


def primary_judge(configuration: str) -> Provider:
    """The judge whose provider did not write the final answer (ADR 0061 Section 4)."""
    return "openai" if ANSWER_WRITER[configuration] == "anthropic" else "anthropic"


def self_judged(configuration: str, judge: Provider) -> bool:
    """True when the judge's provider wrote that configuration's final answers."""
    return ANSWER_WRITER[configuration] == judge
