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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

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
# Failure kind of a metric stopped by the cost guard (not a src.llm.failures kind).
BUDGET_KIND: Final = "budget"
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
    calls: int = 0
    unmetered_calls: int = 0
    max_call_cost_usd: float = 0.0

    @property
    def infrastructure_failures(self) -> dict[str, str]:
        return {m: k for m, k in self.failure_kinds.items() if k in INFRASTRUCTURE_KINDS}

    @property
    def stopped_by_budget(self) -> bool:
        return BUDGET_KIND in self.failure_kinds.values()

    @property
    def metered(self) -> bool:
        """Every call reported usage (a pass with no call at all is not metered)."""
        return self.unmetered_calls == 0 and (self.calls > 0 or self.usage.reported)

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
            "calls": self.calls,
            "unmetered_calls": self.unmetered_calls,
            "max_call_cost_usd": round(self.max_call_cost_usd, 6),
        }


# Called with the pass's running cost after every judge call; False stops the pass.
CostGuard = Callable[[float], bool]


class Scorer(Protocol):
    """Scores one sample with one judge (the real RAGAS judge or a labeled double)."""

    judge: Provider
    model: str

    async def score(
        self,
        question: str,
        response: str,
        contexts: Sequence[str],
        reference: str,
        guard: CostGuard | None = None,
    ) -> JudgeResult: ...


class BudgetStop(Exception):
    """The cost guard refused to let a judge pass continue."""


def judge_cost(judge: Provider, model: str, usage: TokenUsage) -> float:
    """Cost of ONE call from `src/llm/pricing.py`; an unpriced judge cannot run.

    Price each call on its own usage: a summed usage could cross a long-context
    threshold (gpt-6-sol above 272K input tokens) that no single call reached."""
    estimate = estimate_cost(judge, model, usage)
    if estimate is None:
        raise RuntimeError(f"No dated price for judge model {model!r}.")
    return estimate.usd


class JudgeMeter(BaseCallbackHandler):
    """Prices every judge call as it ends and applies the cost guard.

    It raises `BudgetStop` from `on_llm_end` (`raise_error`), so the metric whose
    call crossed the guard fails at once, and every other metric of the pass fails
    at its next call; at most the calls already in flight are spent."""

    raise_error = True
    run_inline = True

    def __init__(self, judge: Provider, model: str, guard: CostGuard | None) -> None:
        super().__init__()
        self.judge = judge
        self.model = model
        self.guard = guard
        self.usage = TokenUsage()
        self.cost = 0.0
        self.calls = 0
        self.unmetered_calls = 0
        self.max_call_cost = 0.0

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        for generations in response.generations:
            for generation in generations:
                self.calls += 1
                message = generation.message if isinstance(generation, ChatGeneration) else None
                metadata = message.usage_metadata if isinstance(message, AIMessage) else None
                if not metadata:
                    self.unmetered_calls += 1
                    continue
                usage = normalize_usage(dict(metadata))
                cost = judge_cost(self.judge, self.model, usage)
                self.usage = self.usage + usage
                self.cost += cost
                self.max_call_cost = max(self.max_call_cost, cost)
        if self.guard is not None and not self.guard(self.cost):
            raise BudgetStop("The cost guard stopped this judge pass.")


class RagasJudge:
    """A real RAGAS judge (paid calls). Build with `build_judges`."""

    def __init__(
        self, judge: Provider, model: str, llm: Any, embedder_factory: Callable[[], Any]
    ) -> None:
        self.judge = judge
        self.model = model
        self.llm = llm
        # A fresh embedder per pass, so concurrent passes never share a token counter.
        self.embedder_factory = embedder_factory

    def _metrics(self, embedder: Any) -> list[Any]:
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.metrics import (
            Faithfulness,
            LLMContextPrecisionWithReference,
            LLMContextRecall,
            ResponseRelevancy,
        )
        from ragas.run_config import RunConfig

        embeddings = LangchainEmbeddingsWrapper(embedder)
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
        self,
        question: str,
        response: str,
        contexts: Sequence[str],
        reference: str,
        guard: CostGuard | None = None,
    ) -> JudgeResult:
        from ragas import SingleTurnSample

        sample = SingleTurnSample(
            user_input=question,
            retrieved_contexts=list(contexts),
            response=response,
            reference=reference,
        )
        meter = JudgeMeter(self.judge, self.model, guard)
        embedder = self.embedder_factory()
        started = time.perf_counter()
        metrics = self._metrics(embedder)

        async def one(metric: Any) -> tuple[str, float, str | None, str | None]:
            try:
                value = await metric.single_turn_ascore(
                    sample, callbacks=[meter], timeout=METRIC_TIMEOUT_SECONDS
                )
                return metric.name, float(value), None, None
            except Exception as error:  # noqa: BLE001 - the NaN rule records every failure
                kind = BUDGET_KIND if _caused_by_budget(error) else classify_exception(error).kind
                return metric.name, math.nan, type(error).__name__, kind

        outcomes = await asyncio.gather(*(one(metric) for metric in metrics))
        embedding_tokens = int(getattr(embedder, "prompt_tokens", 0) or 0)
        return JudgeResult(
            judge=self.judge,
            model=self.model,
            scores={name: value for name, value, _, _ in outcomes},
            errors={name: error for name, _, error, _ in outcomes if error},
            failure_kinds={name: kind for name, _, _, kind in outcomes if kind},
            usage=meter.usage,
            cost_usd=meter.cost + embedding_cost_usd(embedding_tokens),
            embedding_tokens=embedding_tokens,
            seconds=time.perf_counter() - started,
            calls=meter.calls,
            unmetered_calls=meter.unmetered_calls,
            max_call_cost_usd=meter.max_call_cost,
        )


def _caused_by_budget(error: BaseException) -> bool:
    """True when `BudgetStop` is the error or anywhere in its cause chain."""
    seen: BaseException | None = error
    while seen is not None:
        if isinstance(seen, BudgetStop):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def build_judges(settings: Settings) -> list[RagasJudge]:
    """The two pre-registered judges, in report order (Anthropic, then OpenAI)."""
    from ragas.llms import LangchainLLMWrapper

    from src.llm.providers import build_chat_model

    key = settings.openai_api_key
    if key is None:
        raise RuntimeError("OPENAI_API_KEY is needed for the judges' embeddings.")
    embedding_model = settings.openai_embedding_model

    def new_embedder() -> OpenAIEmbedder:
        return OpenAIEmbedder(key, embedding_model)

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
        judges.append(RagasJudge(provider, model, llm, new_embedder))
    return judges


# The provider that normally writes the final answer in each configuration: finalize
# runs on the reasoning tier (OpenAI) when routed, and on the forced provider
# otherwise. Each sample's actual writer is read from its trace (ADR 0065); this
# table only picks the preferred judge when both judges are independent.
EXPECTED_WRITER: Final[Mapping[str, Provider]] = {
    "routed": "openai",
    "forced-openai": "openai",
    "forced-anthropic": "anthropic",
    "forced-google": "google",
}


def primary_judge(configuration: str) -> Provider:
    """The preferred judge of a configuration: not its expected writer's provider."""
    return "openai" if EXPECTED_WRITER[configuration] == "anthropic" else "anthropic"


def cross_provider_judge(configuration: str, writer: str | None) -> Provider:
    """The judge that scores a sample in the headline: the preferred judge, unless the
    sample's actual writer is that judge's provider, then the other judge."""
    preferred = primary_judge(configuration)
    if writer != preferred:
        return preferred
    return next(judge for judge in JUDGE_PROVIDERS if judge != preferred)
