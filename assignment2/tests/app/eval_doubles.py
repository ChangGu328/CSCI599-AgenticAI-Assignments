"""LABELED TEST DOUBLES for the M9a evaluator tests. Nothing here is provider evidence.

- `FakeJudgeChat`: a fake chat model that recognizes each RAGAS 0.4.3 prompt by its
  instruction text and answers with valid JSON for that prompt, with usage metadata
  and a model name, so the real `RagasJudge` path (metrics, callbacks, metering) runs
  without a provider.
- `FakeJudgeEmbeddings`: deterministic keyword-hash embeddings with a token counter,
  standing in for `OpenAIEmbedder` in answer relevancy.
- `FixedScorer`: a judge double that returns preset scores (including NaN), for
  runner and report tests.
- `graph_runtime`: the real graph over the sample corpus with `ScenarioChatModel`
  providers, built through the evaluator's own `make_executor`.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import SecretStr
from test_graph_doubles import (
    FakeTavilyServer,
    Scenario,
    ScenarioChatModel,
    fake_settings,
    route,
    tool_call,
)
from test_rag_doubles import KeywordEmbeddings, build_sample_db, build_sample_index

from src.config import Provider, Settings
from src.eval.graph_samples import RecordingTavily, make_executor
from src.eval.judges import JudgeResult
from src.graph import GraphDeps, build_graph
from src.llm.usage import TokenUsage
from src.rag.citations import NOT_IN_SOURCES
from src.rag.lexical import LexicalIndex
from src.rag.retriever import Retriever
from src.rag.shared_collection import shared_collection

FAKE_KEY = "sentinel-eval-provider-credential-41c9e7"
JUDGE_USAGE = {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100}

_ANSWERS = {
    "analyze the complexity of each sentence": {"statements": ["Use four spaces.", "Tabs no."]},
    "judge the faithfulness of a series of statements": {
        "statements": [
            {"statement": "Use four spaces.", "reason": "stated", "verdict": 1},
            {"statement": "Tabs no.", "reason": "not stated", "verdict": 0},
        ]
    },
    "Generate a question for the given answer": {
        "question": "How many spaces per indentation level?",
        "noncommittal": 0,
    },
    "verify if the context was useful": {"reason": "useful", "verdict": 1},
    "classify if the sentence can be attributed": {
        "classifications": [{"statement": "Four spaces.", "reason": "found", "attributed": 1}]
    },
}


class FakeJudgeChat(BaseChatModel):
    """LABELED TEST DOUBLE: answers each RAGAS prompt kind with valid JSON."""

    calls: list[str] = []
    fail_on: str | None = None

    @property
    def _llm_type(self) -> str:
        return "fake-ragas-judge"

    def _answer(self, messages: list[BaseMessage]) -> ChatResult:
        text = "\n".join(str(m.content) for m in messages)
        for marker, payload in _ANSWERS.items():
            if marker in text:
                self.calls.append(marker)
                if self.fail_on and self.fail_on in marker:
                    content = "not json"
                else:
                    content = json.dumps(payload)
                message = AIMessage(
                    content=content,
                    usage_metadata=dict(JUDGE_USAGE),  # type: ignore[arg-type]
                    response_metadata={"model_name": "fake-judge"},
                )
                return ChatResult(generations=[ChatGeneration(message=message)])
        raise AssertionError("Unknown RAGAS prompt")

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._answer(messages)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._answer(messages)


class FakeJudgeEmbeddings(KeywordEmbeddings):
    """LABELED TEST DOUBLE: keyword-hash embeddings with a token counter."""

    prompt_tokens: int = 0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.prompt_tokens += sum(len(t.split()) for t in texts)
        return super().embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        self.prompt_tokens += len(text.split())
        return super().embed_query(text)


class FixedScorer:
    """LABELED TEST DOUBLE: a judge that returns preset scores and a fixed cost."""

    def __init__(self, judge: Provider, scores: dict[str, float], cost: float = 0.01) -> None:
        self.judge = judge
        self.model = {"openai": "gpt-6-sol", "anthropic": "claude-sonnet-5-5"}.get(judge, judge)
        self.scores = scores
        self.cost = cost
        self.seen: list[tuple[str, str, list[str], str]] = []

    def cost_for(self, question: str) -> float:
        return self.cost

    async def score(
        self, question: str, response: str, contexts: Any, reference: str, guard: Any = None
    ) -> JudgeResult:
        """Spends `cost_for(question)`; a guard that refuses it stops the pass (NaN)."""
        self.seen.append((question, response, list(contexts), reference))
        cost = self.cost_for(question)
        stopped = guard is not None and not guard(cost)
        return JudgeResult(
            judge=self.judge,
            model=self.model,
            scores={m: math.nan for m in self.scores} if stopped else dict(self.scores),
            failure_kinds={m: "budget" for m in self.scores} if stopped else {},
            usage=TokenUsage(input_tokens=10, output_tokens=5, reported=True),
            cost_usd=cost,
            calls=1,
            max_call_cost_usd=cost,
        )


def eval_settings(**overrides: Any) -> Settings:
    """Sample-world settings with fake provider keys (never sent anywhere)."""
    values: dict[str, Any] = {
        "openai_api_key": SecretStr(FAKE_KEY),
        "anthropic_api_key": SecretStr(FAKE_KEY),
        "google_api_key": SecretStr(FAKE_KEY),
    }
    values.update(overrides)
    return fake_settings(**values)


def _supervisor(messages: list[BaseMessage]) -> str:
    text = "\n".join(str(m.content) for m in messages)
    if "(no agent has run yet in this turn)" in text:
        return route("research", "Answer the user's question from the PEP texts.")
    return route("finish", reason="The research result answers the question.")


def _research(answer: str) -> Any:
    def play(messages: list[BaseMessage]) -> AIMessage | str:
        text = "\n".join(str(m.content) for m in messages)
        if '<source id="S1"' in text:
            return answer
        return AIMessage(
            content="", tool_calls=[tool_call("search_corpus", "c1", query="indentation spaces")]
        )

    return play


def corpus_scenario(*, refuse: bool = False, repaired: bool = False) -> Scenario:
    """Every turn: research searches the corpus once, then finalize answers.

    `refuse`: research and finalize both say the sources do not answer (no marker).
    `repaired`: research cites [S1] but finalize refuses without a marker, so the
    citation repair appends "Sources: [S1]" to the refusal."""
    cited = "Use four spaces per indentation level [S1]."
    research = NOT_IN_SOURCES if refuse else cited
    final = NOT_IN_SOURCES if refuse or repaired else cited
    return Scenario(
        scripts={
            "supervisor": [_supervisor],
            "research": [_research(research)],
            "finalize": [lambda messages: final],
        }
    )


def graph_runtime(tmp_path: Path, scenario: Scenario, settings: Settings | None = None) -> Any:
    """A runtime factory for `src.eval.ragas_eval`: the real graph, labeled doubles."""
    index_dir = tmp_path / "index"
    db_path = tmp_path / "peps.sqlite"
    if not index_dir.exists():
        build_sample_db(db_path, build_sample_index(index_dir))
    settings = settings or eval_settings()
    models = {
        p: ScenarioChatModel(provider=p, scenario=scenario)
        for p in ("openai", "anthropic", "google")
    }
    server = FakeTavilyServer()

    def factory(configuration: str) -> tuple[Any, GraphDeps]:
        deps = GraphDeps.from_settings(
            settings,
            executor=make_executor(settings, configuration, model_factory=models.__getitem__),
            # As production does (src/graph/context.py): one shared, locked collection
            # per index, so parallel configurations never open the index at once.
            retriever=lambda: Retriever(
                shared_collection(index_dir).get(),
                KeywordEmbeddings(),
                lexical=LexicalIndex(db_path),
            ),
            tavily=RecordingTavily(settings, http_client_factory=server.client_factory),
            db_path=db_path,
            chroma_dir=index_dir,
        )
        return build_graph(deps), deps

    return factory


def frozen_set(tmp_path: Path, questions: list[dict[str, Any]]) -> tuple[Path, Path]:
    """A small frozen set file and its freeze record."""
    path = tmp_path / "set.json"
    path.write_text(
        json.dumps({"schema_version": 1, "set_type": "m9-ragas-frozen", "questions": questions}),
        encoding="ascii",
    )
    record = tmp_path / "freeze.json"
    record.write_text(
        json.dumps({"questions_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}),
        encoding="ascii",
    )
    return path, record


def question(qid: str, kind: str = "fact", pep: int = 1, section: str = "Indentation") -> dict:
    return {
        "id": qid,
        "question_type": kind,
        "question": "How many spaces per indentation level?",
        "reference": "Use four spaces per indentation level.",
        "sources": [{"pep": pep, "section": section}],
    }


def finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value)
