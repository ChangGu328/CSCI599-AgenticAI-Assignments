"""Regression tests for the coordinator's review findings on the M9a runner (ADR 0065).

Each finding was reproduced with labeled doubles before the fix; these tests fail on
the reproduced behavior. No provider, embedding, or network call is made.
"""

from __future__ import annotations

import argparse
import asyncio
import math
from pathlib import Path
from typing import Any

import pytest
from eval_doubles import (
    FakeJudgeChat,
    FakeJudgeEmbeddings,
    FixedScorer,
    corpus_scenario,
    eval_settings,
    frozen_set,
    graph_runtime,
    question,
)
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from src.eval import ragas_eval
from src.eval.graph_samples import is_refusal, says_not_in_sources, scoring_response
from src.eval.judges import METRICS, JudgeMeter, RagasJudge, cross_provider_judge, judge_cost
from src.eval.ragas_eval import Budget, History
from src.llm.usage import TokenUsage
from src.rag.citations import NOT_IN_SOURCES

ALL_GOOD = {name: 1.0 for name in METRICS}


def _args(tmp_path: Path, set_path: Path, record: Path, **extra: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "questions": str(set_path),
        "freeze_record": str(record),
        "env_file": str(tmp_path / "absent.env"),
        "max_usd": 5.0,
        "configurations": ["routed"],
        "parallel": False,
        "report": None,
        "samples": str(tmp_path / "samples.json"),
    }
    values.update(extra)
    return argparse.Namespace(**values)


class PricedScorer(FixedScorer):
    """LABELED TEST DOUBLE: a summary pass costs 0.40 USD, any other pass 0.01 USD."""

    def cost_for(self, question: str) -> float:
        return 0.40 if question.startswith("summary:") else 0.01


def _summary_question(qid: str) -> dict[str, Any]:
    item = question(qid, "summary")
    item["question"] = "summary: How many spaces per indentation level?"
    return item


# ------------------------------------------------------------------ F1: the hard cap


def test_budget_admits_against_the_limit_and_guards_running_work() -> None:
    budget = Budget(1.0, margin_usd=0.1)
    assert budget.limit == pytest.approx(0.9)
    first = budget.reserve(0.5, "a")
    assert first is not None
    guard = budget.guard(first, "a")
    assert guard(0.4) and guard(0.85)  # running past its reservation, still within limit
    assert not guard(0.95)  # exposure past the limit: stop
    assert budget.halted and "Stopped a" in budget.stops[0]
    assert budget.reserve(0.01, "b") is None  # nothing new after a stop


def test_budget_refuses_work_whose_projection_would_pass_the_limit() -> None:
    budget = Budget(1.0, margin_usd=0.1)
    token = budget.reserve(0.6, "a")
    assert token is not None
    assert budget.reserve(0.4, "b") is None and budget.halted
    budget.settle(token, 0.2, "a")
    assert budget.spent == pytest.approx(0.2)


def test_default_margin_is_three_dollars_or_a_tenth_of_a_small_cap() -> None:
    assert Budget(45.0).margin == 3.0 and Budget(45.0).limit == 42.0
    assert Budget(0.5).margin == pytest.approx(0.05)


def test_projections_are_typed_and_scale_with_contexts() -> None:
    history = History()
    assert (
        history.pass_projection("openai", "summary", 40)
        == ragas_eval.JUDGE_PASS_ESTIMATE_USD["summary"]
    )
    history.add_pass("openai", "fact", 4, 0.10)  # 0.01 USD per judge call unit
    assert history.pass_projection("openai", "fact", 4) == pytest.approx(0.10)
    # A 66-context summary pass is projected from the per-unit rate, not from a fact pass.
    assert history.pass_projection("openai", "summary", 66) == pytest.approx(0.72)
    history.add_turn("routed", "fact", 0.5)
    assert history.turn_projection("routed", "fact") == 0.5
    assert history.turn_projection("routed", "summary") == ragas_eval.TURN_ESTIMATE_USD["summary"]


def test_an_expensive_summary_pass_is_refused_before_it_starts(tmp_path: Path) -> None:
    # Reproduced: a 0.01 fact pass, then a 0.40 summary pass, cap 0.30 -> 0.82 spent.
    set_path, record = frozen_set(tmp_path, [question("R01"), _summary_question("R02")])
    report, samples = ragas_eval.online(
        _args(tmp_path, set_path, record, max_usd=0.30),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[PricedScorer("anthropic", ALL_GOOD), PricedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["spent_usd"] <= report["cap_usd"] and report["within_cap"] is True
    assert report["passed"] is False and report["cap_stops"]
    assert any("Refused routed R02" in stop for stop in report["cap_stops"])
    assert set(samples["samples"][1]["judge_skipped"]) == {"anthropic", "openai"}


def test_a_pass_that_outruns_its_reservation_is_stopped_and_fails_the_run(
    tmp_path: Path,
) -> None:
    class Expensive(FixedScorer):
        def cost_for(self, question: str) -> float:
            return 0.20

    set_path, record = frozen_set(tmp_path, [question("R01")])
    report, samples = ragas_eval.online(
        _args(tmp_path, set_path, record, max_usd=0.15),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[Expensive("anthropic", ALL_GOOD)],
        settings=eval_settings(),
    )
    judged = samples["samples"][0]["judges"]["anthropic"]
    assert set(judged["failure_kinds"].values()) == {"budget"}
    assert any("limit was reached" in stop for stop in report["cap_stops"])
    # The double charges its whole cost although it was stopped, so spending passes
    # the cap; `passed` must then be false even apart from the stop.
    assert report["within_cap"] is False and report["passed"] is False


def test_judge_meter_stops_a_pass_once_the_guard_refuses() -> None:
    allowed = {"limit": 0.05}
    meter = JudgeMeter("openai", "gpt-6-sol", lambda cost: cost <= allowed["limit"])
    usage = {"input_tokens": 10_000, "output_tokens": 1_000, "total_tokens": 11_000}
    message = AIMessage(content="{}", usage_metadata=usage)  # type: ignore[arg-type]
    result = LLMResult(generations=[[ChatGeneration(message=message)]])
    meter.on_llm_end(result)  # 0.03 USD: allowed
    with pytest.raises(Exception, match="cost guard"):
        meter.on_llm_end(result)  # 0.06 USD: refused
    assert meter.calls == 2 and meter.cost == pytest.approx(0.06)


# ------------------------------------------------------------------ F7: per-call pricing


def test_each_judge_call_is_priced_on_its_own_usage() -> None:
    # Reproduced: 70 calls priced on their summed usage crossed the 272K long-context
    # threshold of gpt-6-sol and cost 1.95 times more than the calls priced one by one.
    meter = JudgeMeter("openai", "gpt-6-sol", None)
    usage = {"input_tokens": 6_000, "output_tokens": 300, "total_tokens": 6_300}
    message = AIMessage(content="{}", usage_metadata=usage)  # type: ignore[arg-type]
    for _ in range(70):
        meter.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))
    one = judge_cost("openai", "gpt-6-sol", TokenUsage(input_tokens=6_000, output_tokens=300))
    assert meter.cost == pytest.approx(one * 70)
    assert meter.usage.input_tokens == 420_000 and meter.max_call_cost == pytest.approx(one)


def test_a_call_without_usage_counts_as_unmetered() -> None:
    meter = JudgeMeter("openai", "gpt-6-sol", None)
    meter.on_llm_end(LLMResult(generations=[[ChatGeneration(message=AIMessage(content="{}"))]]))
    assert meter.calls == 1 and meter.unmetered_calls == 1


# ------------------------------------------------------------------ F2: per-sample writer


def test_a_finalize_fallback_moves_the_headline_to_the_other_judge(tmp_path: Path) -> None:
    scenario = corpus_scenario()
    scenario.failures[("openai", "finalize")] = RuntimeError("scripted failure")
    set_path, record = frozen_set(tmp_path, [question("R01")])
    report, samples = ragas_eval.online(
        _args(tmp_path, set_path, record),
        runtime=graph_runtime(tmp_path, scenario),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    sample = samples["samples"][0]
    assert sample["record"]["answer_writer"] == "anthropic"
    assert sample["judges"]["anthropic"]["self_judged"] is True
    assert sample["judges"]["openai"]["self_judged"] is False
    routed = report["summary_by_configuration"]["routed"]["quality"]
    assert routed["anthropic"]["self_judged_samples"] == ["R01"]
    assert routed["cross_provider"]["chosen_judges"] == {"openai": 1}
    assert cross_provider_judge("routed", "openai") == "anthropic"
    assert cross_provider_judge("routed", "anthropic") == "openai"
    assert cross_provider_judge("forced-google", "google") == "anthropic"


# ------------------------------------------------------------------ F3: outage text


def test_an_outage_turn_is_failed_not_scored_and_stops_the_run(tmp_path: Path) -> None:
    scenario = corpus_scenario()
    for provider in ("openai", "anthropic", "google"):
        for role in ("supervisor", "research", "finalize"):
            scenario.failures[(provider, role)] = RuntimeError("outage")
    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
    report, samples = ragas_eval.online(
        _args(tmp_path, set_path, record),
        runtime=graph_runtime(tmp_path, scenario),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    first = samples["samples"][0]
    assert first["status"] == "failed" and "outage" in first["failure"]
    assert not first.get("judges")
    assert samples["samples"][1]["failure"] == "not run: the run was stopped"
    assert report["passed"] is False and any("outage" in s for s in report["cap_stops"])


# ------------------------------------------------------------------ F4: refusal rule


def test_a_cited_answer_that_declines_one_part_is_not_a_refusal() -> None:
    partial = (
        "Use four spaces per indentation level. "
        + NOT_IN_SOURCES.rstrip(".")
        + " for the tab-width part."
    )
    assert says_not_in_sources(partial) and not is_refusal(partial, "cited")
    assert is_refusal(NOT_IN_SOURCES, "cited")  # a repaired refusal is the sentence alone
    assert is_refusal("Anything.", "not_in_sources")
    repaired = scoring_response(NOT_IN_SOURCES + "\n\nSources: [S1]", system_notes=False)
    assert is_refusal(repaired, "cited")


# ------------------------------------------------------------------ F5: not scored != NaN


def test_a_pass_refused_at_the_cap_is_not_scored_rather_than_nan(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01")])
    report, samples = ragas_eval.online(
        _args(tmp_path, set_path, record, max_usd=0.05),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert samples["samples"][0]["judge_skipped"]
    faith = report["summary_by_configuration"]["routed"]["quality"]["anthropic"]["metrics"][
        "faithfulness"
    ]
    assert faith["nan_ids"] == [] and faith["not_scored_ids"] == ["R01"]
    assert faith["conservative_mean"] == 0.0 and report["passed"] is False


# ------------------------------------------------------------------ F6 and F8: real passes


class CountingChat(FakeJudgeChat):
    """LABELED TEST DOUBLE: counts concurrent calls of one fake judge."""

    active: int = 0
    peak: int = 0

    async def _agenerate(self, messages: Any, stop: Any = None, **kwargs: Any) -> Any:
        type(self).active += 1
        type(self).peak = max(type(self).peak, type(self).active)
        await asyncio.sleep(0.02)
        type(self).active -= 1
        return self._answer(messages)


def _counting_judge() -> RagasJudge:
    from ragas.llms import LangchainLLMWrapper

    llm = LangchainLLMWrapper(CountingChat(), bypass_temperature=True, bypass_n=True)
    return RagasJudge("openai", "gpt-6-sol", llm, FakeJudgeEmbeddings)


def _pass(judge: RagasJudge) -> Any:
    return judge.score("How many spaces?", "Four spaces.", ["Four spaces."], "Four spaces.")


def test_one_real_pass_makes_at_most_six_concurrent_calls() -> None:
    # The documented load per pass (ADR 0065): answer relevance sends its three
    # generations at once, beside one call each for the other three metrics.
    CountingChat.active = CountingChat.peak = 0
    asyncio.run(_pass(_counting_judge()))
    assert CountingChat.peak == 6


def test_concurrent_passes_count_their_own_embedding_tokens() -> None:
    judge = _counting_judge()
    single = asyncio.run(_pass(judge)).embedding_tokens

    async def two() -> Any:
        return await asyncio.gather(_pass(judge), _pass(judge))

    first, second = asyncio.run(two())
    assert single > 0 and first.embedding_tokens == second.embedding_tokens == single
    assert not math.isnan(first.cost_usd)


# ------------------------------------------------------------------ battery floor (ADR 0066)


def test_battery_floor_refuses_new_work_below_the_floor_or_when_unreadable() -> None:
    from src.eval.ragas_eval import BatteryFloor

    readings = iter([(25, "Battery Power"), (19, "Battery Power"), None])
    now = {"t": 0.0}
    floor = BatteryFloor(20, reader=lambda: next(readings), interval=30.0, clock=lambda: now["t"])
    assert floor.refusal() is None
    assert floor.refusal() is None  # cached within the interval: no new reading
    now["t"] = 31.0
    assert "below the 20 percent floor" in str(floor.refusal())
    now["t"] = 62.0
    assert "could not be read" in str(floor.refusal())
    assert [r["percent"] for r in floor.readings] == [25, 19, None]


def test_a_run_below_the_battery_floor_starts_nothing(tmp_path: Path) -> None:
    from src.eval.ragas_eval import BatteryFloor

    set_path, record = frozen_set(tmp_path, [question("R01")])
    report, samples = ragas_eval.online(
        _args(tmp_path, set_path, record),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
        battery=BatteryFloor(20, reader=lambda: (12, "Battery Power")),
    )
    assert samples["samples"][0]["failure"] == "not run: the run was stopped"
    assert report["passed"] is False and "below the 20 percent floor" in report["cap_stops"][0]
    assert report["battery_floor_percent"] == 20 and report["battery_readings"][0]["percent"] == 12
    assert report["spent_usd"] == 0.0


def test_every_finished_sample_is_written_to_the_progress_file_at_once(tmp_path: Path) -> None:
    import json

    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
    args = _args(tmp_path, set_path, record)
    _, samples = ragas_eval.online(
        args,
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    progress = Path(args.samples).with_suffix(".progress.jsonl")
    lines = progress.read_text(encoding="ascii").splitlines()
    assert [json.loads(line)["question_id"] for line in lines] == ["R01", "R02"]
    assert len(lines) == len(samples["samples"])
    with pytest.raises(FileExistsError):
        ragas_eval.progress_file(args)  # an earlier run's progress file is never reused


# ------------------------------------------------------------------ E42: texts outside the state


class _Collection:
    """LABELED TEST DOUBLE: an index lookup by chunk ID."""

    def __init__(self, documents: dict[str, str]) -> None:
        self.documents = documents

    def get(self, ids: list[str], include: list[str]) -> dict[str, list[Any]]:
        found = [i for i in ids if i in self.documents]
        return {"ids": found, "documents": [self.documents[i] for i in found]}


class _Index:
    def __init__(self, documents: dict[str, str]) -> None:
        self.collection = _Collection(documents)

    def get(self) -> _Collection:
        return self.collection


def _deps(documents: dict[str, str], web: dict[str, str]) -> Any:
    from types import SimpleNamespace

    from src.eval.graph_samples import RecordingTavily

    tavily = RecordingTavily(eval_settings())
    tavily.web_texts = dict(web)
    return SimpleNamespace(index=_Index(documents), tools=SimpleNamespace(tavily=tavily))


def test_texts_are_recovered_when_the_state_keeps_none() -> None:
    from src.eval.graph_samples import ContextTexts

    # As a2-m6 stores them (ADR 0044): metadata only, `text` empty.
    sources = [
        {"marker": "S1", "kind": "chunk", "chunk_id": "pep-0008#s01-c01", "text": ""},
        {"marker": "W1", "kind": "web", "url": "https://example.org/a", "text": ""},
    ]
    deps = _deps({"pep-0008#s01-c01": "Use four spaces."}, {"https://example.org/a": "Page."})
    texts, check = ContextTexts(deps).resolve(sources)
    assert texts == ["Use four spaces.", "Page."]
    assert check["state_texts_present"] == 0 and check["recovered"] == 2
    assert check["empty_markers"] == [] and check["mismatched_markers"] == []


def test_an_unrecoverable_or_mismatched_text_is_reported() -> None:
    from src.eval.graph_samples import ContextTexts

    sources = [
        {"marker": "S1", "kind": "chunk", "chunk_id": "pep-0008#gone", "text": ""},
        {"marker": "S2", "kind": "chunk", "chunk_id": "pep-0008#s01-c01", "text": "Other."},
    ]
    texts, check = ContextTexts(_deps({"pep-0008#s01-c01": "Four."}, {})).resolve(sources)
    assert check["empty_markers"] == ["S1"] and check["mismatched_markers"] == ["S2"]
    assert texts == ["", "Four."]


@pytest.mark.asyncio
async def test_recording_tavily_keeps_the_longest_text_per_url(tmp_path: Path) -> None:
    from src.eval.graph_samples import RecordingTavily
    from src.mcp.tavily import McpCallOutcome, WebResult

    class Scripted(RecordingTavily):
        async def _scripted(self, tool_name: str, arguments: Any) -> McpCallOutcome:
            content = "snippet" if tool_name == "tavily_search" else "the extracted page"
            return McpCallOutcome(
                tool=tool_name,
                status="ok",
                results=[WebResult(url="https://example.org/a", title="A", content=content)],
            )

    tavily = Scripted(eval_settings())
    # Route the parent's call through the scripted outcome (no network).
    import src.mcp.tavily as tavily_module

    original = tavily_module.TavilyMCP.call
    tavily_module.TavilyMCP.call = Scripted._scripted  # type: ignore[assignment,method-assign]
    try:
        await tavily.call("tavily_extract", {})
        await tavily.call("tavily_search", {})
    finally:
        tavily_module.TavilyMCP.call = original  # type: ignore[method-assign]
    assert tavily.web_texts == {"https://example.org/a": "the extracted page"}
    tavily.begin_turn()
    assert tavily.web_texts == {}


def test_a_sample_whose_source_text_is_lost_fails_and_stops_the_run(tmp_path: Path) -> None:
    from src.eval import graph_samples

    original = graph_samples.ContextTexts.chunk_texts
    graph_samples.ContextTexts.chunk_texts = lambda self, ids: {}  # type: ignore[method-assign]
    try:
        set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
        # A state that keeps no text, as on the M6 build, with nothing recoverable.
        original_resolve = graph_samples.ContextTexts.resolve

        def no_state_text(self: Any, sources: Any) -> Any:
            return original_resolve(self, [{**s, "text": ""} for s in sources])

        graph_samples.ContextTexts.resolve = no_state_text  # type: ignore[method-assign]
        report, samples = ragas_eval.online(
            _args(tmp_path, set_path, record),
            runtime=graph_runtime(tmp_path, corpus_scenario()),
            judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
            settings=eval_settings(),
        )
    finally:
        graph_samples.ContextTexts.chunk_texts = original  # type: ignore[method-assign]
        graph_samples.ContextTexts.resolve = original_resolve  # type: ignore[method-assign]
    first = samples["samples"][0]
    assert first["status"] == "failed" and "could not be recovered" in first["failure"]
    assert not first.get("judges")
    assert report["passed"] is False
    assert any("could not be recovered" in stop for stop in report["cap_stops"])


@pytest.mark.asyncio
async def test_graph_turn_contexts_equal_the_stored_chunk_documents(tmp_path: Path) -> None:
    from src.eval.graph_samples import run_question

    graph, deps = graph_runtime(tmp_path, corpus_scenario())("routed")
    sample = await run_question(graph, deps, "routed", question("R01"), guard=None)
    check = sample.record["context_check"]
    assert check["sources"] == len(sample.contexts) > 0
    assert check["recovered"] == check["sources"] and check["mismatched_markers"] == []
    ids = [c["chunk_id"] for c in sample.record["contexts"]]
    stored = deps.index.get().get(ids=ids, include=["documents"])["documents"]
    assert sample.contexts == stored


# ------------------------------------------------------------------ E11: parallel turns


def test_parallel_turns_cannot_together_overrun_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import test_graph_doubles

    # Every scripted model call reports 200K input and 20K output tokens: about 0.60 USD
    # on OpenAI and Anthropic, 0.23 USD on Google, so a few turns pass a 2 USD cap.
    monkeypatch.setattr(
        test_graph_doubles,
        "USAGE",
        {"input_tokens": 200_000, "output_tokens": 20_000, "total_tokens": 220_000},
    )
    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02"), question("R03")])
    report, _ = ragas_eval.online(
        _args(tmp_path, set_path, record, max_usd=2.0, configurations=None, parallel=True),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["cap_stops"] and report["passed"] is False
    # Only calls in flight can pass the limit: at most one per configuration.
    in_flight = 4 * report["max_call_cost_usd"]
    assert report["spent_usd"] <= report["limit_usd"] + in_flight
    assert report["passed"] is False or report["spent_usd"] <= report["cap_usd"]


# ------------------------------------------------------------------ E13, E18: records and cap


def test_a_crash_still_leaves_a_failed_report_naming_the_progress_file(tmp_path: Path) -> None:
    import json

    set_path, record = frozen_set(tmp_path, [question("R01")])
    report_path, samples_path = tmp_path / "report.json", tmp_path / "samples.json"
    samples_path.with_suffix(".progress.jsonl").write_text("{}\n", encoding="ascii")
    args = _args(tmp_path, set_path, record, samples=str(samples_path))
    report = ragas_eval.crash_report(args, KeyboardInterrupt())
    assert report["passed"] is False and report["crashed"] == "KeyboardInterrupt"
    assert report["progress_file"] and report["progress_file"].endswith(".progress.jsonl")
    ragas_eval.writable(report_path)  # the probe file is removed again
    assert not list(tmp_path.glob(".*write-probe"))
    assert json.dumps(report).isascii()


@pytest.mark.parametrize("cap", [float("nan"), float("inf"), 0.0, -1.0])
def test_a_cap_that_is_not_a_positive_amount_is_refused(tmp_path: Path, cap: float) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01")])
    with pytest.raises(ValueError, match="finite"):
        ragas_eval.online(
            _args(tmp_path, set_path, record, max_usd=cap),
            runtime=graph_runtime(tmp_path, corpus_scenario()),
            judges=[FixedScorer("anthropic", ALL_GOOD)],
            settings=eval_settings(),
        )


# ------------------------------------------------------------------ E43, E44: linkage and index


def test_evidence_is_linked_on_the_application_set() -> None:
    digests = ragas_eval.source_digests()
    files = set(digests["application_files"])
    assert {"main.py", "uv.lock", "requirements.txt"} <= files
    assert any(name.startswith("data/corpus/") for name in files)
    assert any(name.startswith("static/") for name in files)
    assert not any(name.startswith("src/eval/") for name in files)
    assert not {"Dockerfile", "deploy.sh", ".dockerignore"} & files
    assert set(digests["evaluator_files"]) >= ragas_eval.M9_FILES


def test_a_failing_index_is_refused_before_any_paid_call(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01")])
    with pytest.raises(RuntimeError, match="index failed verification"):
        ragas_eval.online(
            _args(tmp_path, set_path, record),
            runtime=graph_runtime(tmp_path, corpus_scenario()),
            judges=[FixedScorer("anthropic", ALL_GOOD)],
            settings=eval_settings(),
            index_checker=lambda settings: {"passed": False, "issues": ["count differs"]},
        )
    report, _ = ragas_eval.online(
        _args(tmp_path, set_path, record, samples=str(tmp_path / "s2.json")),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
        index_checker=lambda settings: {"passed": True, "manifest": {"chunk_count": 7}},
    )
    assert report["index"]["manifest"]["chunk_count"] == 7


def test_comparison_cells_show_n_and_the_conservative_mean(tmp_path: Path) -> None:
    from src.eval.render import comparison_table

    set_path, record = frozen_set(tmp_path, [question("R01")])
    report, _ = ragas_eval.online(
        _args(tmp_path, set_path, record),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    text = "\n".join(comparison_table(report))
    assert "1.000 (n 1/1; cons. 1.000)" in text
