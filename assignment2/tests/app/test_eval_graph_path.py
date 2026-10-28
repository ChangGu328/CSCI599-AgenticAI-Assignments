"""M9a evaluator, offline (T-EVAL-01, T-EVAL-05 tooling; ADR 0061).

Every test uses labeled doubles (`eval_doubles.py`, `test_graph_doubles.py`): no
provider, embedding, or Tavily call is made. They check that samples come from the
real graph turn, that the forced-provider override reaches every call site, that the
runner never truncates the frozen set and applies the NaN, failure, refusal, and cost
rules, and that the real RAGAS judge path runs with the pre-registered settings.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
from pathlib import Path
from typing import Any

import pytest
from eval_doubles import (
    FAKE_KEY,
    FakeJudgeChat,
    FakeJudgeEmbeddings,
    FixedScorer,
    corpus_scenario,
    eval_settings,
    frozen_set,
    graph_runtime,
    question,
)

from src.eval import ragas_eval
from src.eval.frozen_set import FrozenSetError
from src.eval.graph_samples import (
    CONFIGURATIONS,
    make_executor,
    run_question,
    scoring_response,
)
from src.eval.judges import (
    INFRASTRUCTURE_KINDS,
    JUDGE_PROVIDERS,
    METRICS,
    RagasJudge,
    build_judges,
    primary_judge,
)
from src.llm.pricing import estimate_cost
from src.llm.usage import TokenUsage

ALL_GOOD = {name: 1.0 for name in METRICS}


def args_for(set_path: Path, record: Path, tmp_path: Path, **extra: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "questions": str(set_path),
        "freeze_record": str(record),
        "env_file": str(tmp_path / "absent.env"),
        "max_usd": 5.0,
        "configurations": None,
        "parallel": False,
        "report": None,
        "samples": str(tmp_path / "samples.json"),
    }
    values.update(extra)
    return argparse.Namespace(**values)


# ------------------------------------------------------------------ graph-path samples


@pytest.mark.asyncio
async def test_sample_comes_from_the_graph_turn_state(tmp_path: Path) -> None:
    graph, deps = graph_runtime(tmp_path, corpus_scenario())("routed")
    sample = await run_question(graph, deps, "routed", question("R01"), guard=None)
    record = sample.record
    assert sample.status == "answered"
    assert sample.answer == "Use four spaces per indentation level [S1]."
    assert sample.response == "Use four spaces per indentation level."
    # Contexts are the texts of every source the turn read, in order.
    assert sample.contexts and all(sample.contexts)
    assert [c["marker"] for c in record["contexts"]][0] == "S1"
    assert record["contexts"][0]["chunk_id"].startswith("pep-0001#")
    assert record["contexts"][0]["text"] == sample.contexts[0]
    assert record["citations"][0]["marker"] == "S1"
    assert record["label_hits"] == {"document_hit": True, "section_hit": True}
    assert record["refusal"] is False and record["final_citation_status"] == "cited"
    providers = {d["provider"] for d in record["route_decisions"]}
    assert providers == {"google", "openai"}  # supervisor fast tier, research and finalize
    assert {d["rule_id"] for d in record["route_decisions"]} >= {
        "supervisor.fast",
        "research.grounded",
        "finalize.integrate",
    }
    assert record["cost_usd"] > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration", ["forced-openai", "forced-anthropic", "forced-google"])
async def test_forced_configuration_routes_every_call_to_one_provider(
    tmp_path: Path, configuration: str
) -> None:
    graph, deps = graph_runtime(tmp_path, corpus_scenario())(configuration)
    sample = await run_question(graph, deps, configuration, question("R01"), guard=None)
    forced = configuration.removeprefix("forced-")
    answered = {
        a["provider"]
        for call in sample.record["llm_calls"]
        for a in call["attempts"]
        if a["outcome"] == "success"
    }
    assert sample.status == "answered" and answered == {forced}
    assert {d["provider"] for d in sample.record["route_decisions"]} == {forced}


def test_forced_executor_is_built_only_in_the_evaluator() -> None:
    settings = eval_settings()
    routed = make_executor(settings, "routed")
    assert routed.configured == {"openai": True, "anthropic": True, "google": True}
    forced = make_executor(settings, "forced-anthropic")
    assert forced.configured == {"openai": False, "anthropic": True, "google": False}
    with pytest.raises(ValueError):
        make_executor(settings, "forced-mistral")
    root = Path(__file__).resolve().parents[2]
    for path in [*root.glob("src/api/*.py"), *root.glob("src/graph/*.py"), root / "main.py"]:
        assert "src.eval" not in path.read_text(encoding="utf-8"), path


def test_scoring_response_drops_notes_markers_and_a_bare_sources_line() -> None:
    answer = "Four spaces [S1][W2].\n\nSources: [S1]\n\nNotes:\n- The web search failed."
    assert scoring_response(answer, system_notes=True) == "Four spaces."
    assert scoring_response("Four spaces [S1, S2].", system_notes=False) == "Four spaces."


def test_a_notes_section_the_model_wrote_is_scored() -> None:
    # Review finding (p3): only the Notes finalize appended may be removed.
    own = "PEP 678 adds add_note() [S1].\n\nNotes:\n- Notes live in __notes__ [S1]."
    assert scoring_response(own, system_notes=False) == (
        "PEP 678 adds add_note().\n\nNotes:\n- Notes live in __notes__."
    )
    both = own + "\n\nNotes:\n- The web search failed."
    assert scoring_response(both, system_notes=True).endswith("Notes live in __notes__.")


@pytest.mark.asyncio
async def test_refusal_is_read_from_the_final_citation_check(tmp_path: Path) -> None:
    graph, deps = graph_runtime(tmp_path, corpus_scenario(refuse=True))("routed")
    sample = await run_question(graph, deps, "routed", question("R01"), guard=None)
    assert sample.record["final_citation_status"] == "not_in_sources"
    assert sample.record["refusal"] is True
    assert sample.status == "answered"  # a refusal is scored, and counted separately


@pytest.mark.asyncio
async def test_a_refusal_with_repaired_markers_still_counts_as_a_refusal(tmp_path: Path) -> None:
    graph, deps = graph_runtime(tmp_path, corpus_scenario(repaired=True))("routed")
    sample = await run_question(graph, deps, "routed", question("R01"), guard=None)
    assert sample.record["final_citation_status"] == "cited"
    assert "Sources: [S1]" in sample.answer
    assert sample.response == "The retrieved PEP sources do not answer this question."
    assert sample.record["refusal"] is True


# ------------------------------------------------------------------ the runner


def test_online_run_covers_every_question_and_configuration(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02", "summary")])
    judges = [
        FixedScorer("anthropic", ALL_GOOD),
        FixedScorer("openai", ALL_GOOD | {"faithfulness": math.nan}),
    ]
    report, samples = ragas_eval.online(
        args_for(set_path, record, tmp_path),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=judges,
        settings=eval_settings(),
    )
    assert report["samples_requested"] == 2
    assert report["passed"] is True and report["complete"] is True
    assert len(samples["samples"]) == 2 * len(CONFIGURATIONS)
    routed = report["summary_by_configuration"]["routed"]
    assert routed["primary_judge"] == "anthropic"
    assert routed["quality"]["anthropic"]["metrics"]["faithfulness"]["mean"] == 1.0
    nan_rule = routed["quality"]["openai"]["metrics"]["faithfulness"]
    assert nan_rule["mean"] is None and nan_rule["n"] == 0
    assert nan_rule["nan_ids"] == ["R01", "R02"] and nan_rule["conservative_mean"] == 0.0
    assert report["summary_by_configuration"]["forced-anthropic"]["primary_judge"] == "openai"
    forced_openai = report["summary_by_configuration"]["forced-openai"]["quality"]
    assert forced_openai["openai"]["self_judged_samples"] == ["R01", "R02"]
    assert forced_openai["anthropic"]["self_judged_samples"] == []
    assert forced_openai["cross_provider"]["chosen_judges"] == {"anthropic": 2}
    assert routed["quality"]["cross_provider"]["metrics"]["faithfulness"]["mean"] == 1.0
    distribution = report["routing_distribution_routed_only"]
    # Per turn: two supervisor calls (Google), two research rounds and finalize (OpenAI).
    assert distribution["first_attempt_by_provider"] == {"google": 4, "openai": 6}
    assert "research.long_context" in distribution["rules_never_fired"]
    # The judges saw exactly the graph's response, contexts, and the frozen reference.
    seen = judges[0].seen[0]
    assert seen[1] == "Use four spaces per indentation level." and seen[2]
    assert seen[3] == "Use four spaces per indentation level."
    text = json.dumps(report) + json.dumps(samples)
    assert text.isascii() and FAKE_KEY not in text
    assert set(report["application_files"]) >= {"main.py", "src/graph/runner.py"}
    # E43 (ADR 0067): evidence is linked on the application set, which leaves out all
    # of src/eval/; the evaluator group holds src/eval/, the M9 files among them.
    assert set(report["evaluator_files"]) >= set(ragas_eval.M9_FILES)
    assert "src/eval/__init__.py" in report["evaluator_files"]
    assert not any(name.startswith("src/eval/") for name in report["application_files"])


def test_online_run_refuses_a_set_that_differs_from_its_freeze_record(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01")])
    set_path.write_text(set_path.read_text(encoding="ascii") + "\n", encoding="ascii")
    with pytest.raises(FrozenSetError):
        ragas_eval.online(
            args_for(set_path, record, tmp_path),
            runtime=graph_runtime(tmp_path, corpus_scenario()),
            judges=[FixedScorer("anthropic", ALL_GOOD)],
            settings=eval_settings(),
        )


def test_cost_cap_stops_work_and_fails_the_run_visibly(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
    report, samples = ragas_eval.online(
        args_for(set_path, record, tmp_path, max_usd=0.04, configurations=["routed"]),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["passed"] is False and report["cap_stops"]
    assert len(samples["samples"]) == 2  # a refused question is still listed
    assert any(
        s.get("failure") == "not run: the cost cap was reached" or s.get("judge_skipped")
        for s in samples["samples"]
    )
    assert report["spent_usd"] <= 0.04


def test_parallel_configurations_share_one_budget(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01")])
    report, samples = ragas_eval.online(
        args_for(set_path, record, tmp_path, parallel=True),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["passed"] is True and report["parallel_configurations"] is True
    assert sorted(s["configuration"] for s in samples["samples"]) == sorted(CONFIGURATIONS)


def test_unmetered_judge_usage_halts_the_run(tmp_path: Path) -> None:
    class Unmetered(FixedScorer):
        async def score(self, *args: Any, **kwargs: Any) -> Any:
            result = await super().score(*args, **kwargs)
            result.usage = TokenUsage()
            result.unmetered_calls = 1  # a call that reported no usage, as JudgeMeter counts it
            return result

    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
    report, samples = ragas_eval.online(
        args_for(set_path, record, tmp_path, configurations=["routed"]),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[Unmetered("anthropic", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["passed"] is False
    assert any("not metered" in stop for stop in report["cap_stops"])
    assert samples["samples"][1]["failure"] == "not run: the run was stopped"


def test_plan_counts_calls_and_prices_without_any_call(tmp_path: Path) -> None:
    questions = [question("R01"), question("R02", "summary")]
    planned = ragas_eval.plan(questions, CONFIGURATIONS)
    assert planned["graph_turns"] == 8 and planned["judge_passes"] == 16
    assert planned["estimated_total_usd"] > 0
    assert "src/llm/pricing.py" in planned["prices"]


# ------------------------------------------------------------------ judges


def test_judges_are_cross_provider_with_the_pre_registered_wrapper_flags() -> None:
    settings = eval_settings()
    judges = build_judges(settings)
    assert [j.judge for j in judges] == list(JUDGE_PROVIDERS) == ["anthropic", "openai"]
    for judge in judges:
        assert judge.model == settings.provider_model(judge.judge)
        assert judge.llm.bypass_temperature is True and judge.llm.bypass_n is True
        assert getattr(judge.llm.langchain_llm, "temperature", None) is None
        assert judge.llm.langchain_llm.max_retries == 4
    assert primary_judge("routed") == "anthropic"
    assert primary_judge("forced-anthropic") == "openai"


def test_judge_cost_uses_the_single_price_table() -> None:
    from src.eval.judges import judge_cost

    usage = TokenUsage(input_tokens=10_000, output_tokens=1_000, reported=True)
    for provider, model in (("openai", "gpt-6-sol"), ("anthropic", "claude-sonnet-5-5")):
        expected = estimate_cost(provider, model, usage)
        assert expected is not None
        assert judge_cost(provider, model, usage) == expected.usd
    for path in (Path(__file__).resolve().parents[2] / "src" / "eval").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "PRICES = " not in text and "class Price" not in text, path


def _fake_judge(fail_on: str | None = None) -> RagasJudge:
    from ragas.llms import LangchainLLMWrapper

    chat = FakeJudgeChat(fail_on=fail_on)
    llm = LangchainLLMWrapper(chat, bypass_temperature=True, bypass_n=True)
    return RagasJudge("openai", "gpt-6-sol", llm, FakeJudgeEmbeddings)


def test_real_ragas_judge_path_scores_all_four_metrics_and_meters_usage() -> None:
    judge = _fake_judge()
    result = asyncio.run(
        judge.score(
            "How many spaces per indentation level?",
            "Use four spaces per indentation level.",
            ["Use four spaces per indentation level.", "Limit lines to 79 characters."],
            "Use four spaces per indentation level.",
        )
    )
    assert set(result.scores) == set(METRICS)
    assert result.scores["faithfulness"] == pytest.approx(0.5)
    assert result.scores["context_recall"] == pytest.approx(1.0)
    assert result.scores["llm_context_precision_with_reference"] == pytest.approx(1.0)
    assert result.scores["answer_relevancy"] == pytest.approx(1.0, abs=1e-6)
    assert not result.errors
    calls = judge.llm.langchain_llm.calls
    # bypass_n: answer relevancy makes three separate generations; precision one per context.
    assert calls.count("Generate a question for the given answer") == 3
    assert calls.count("verify if the context was useful") == 2
    assert result.usage.reported and result.usage.input_tokens == 1000 * len(calls)
    assert result.cost_usd > 0 and result.embedding_tokens > 0


def test_a_failed_metric_is_nan_and_the_others_still_score() -> None:
    judge = _fake_judge(fail_on="classify if the sentence")
    result = asyncio.run(
        judge.score(
            "How many spaces per indentation level?",
            "Use four spaces.",
            ["Use four spaces."],
            "Four spaces.",
        )
    )
    assert math.isnan(result.scores["context_recall"])
    assert "context_recall" in result.errors
    assert math.isfinite(result.scores["faithfulness"])
    assert result.as_record()["scores"]["context_recall"] is None
    assert result.as_record()["nan_metrics"] == ["context_recall"]
    # A judge output that cannot be parsed is not an infrastructure failure.
    assert result.failure_kinds["context_recall"] not in INFRASTRUCTURE_KINDS
    assert not result.infrastructure_failures


class FailingScorer(FixedScorer):
    """LABELED TEST DOUBLE: a judge whose faithfulness metric fails with a given kind."""

    def __init__(self, judge: Any, kind: str) -> None:
        super().__init__(judge, ALL_GOOD | {"faithfulness": math.nan})
        self.kind = kind

    async def score(self, *args: Any, **kwargs: Any) -> Any:
        result = await super().score(*args, **kwargs)
        result.errors = {"faithfulness": "SomeError"}
        result.failure_kinds = {"faithfulness": self.kind}
        return result


def test_a_judge_infrastructure_failure_stops_the_run(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
    report, samples = ragas_eval.online(
        args_for(set_path, record, tmp_path, configurations=["routed"]),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FailingScorer("anthropic", "rate_limit"), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["passed"] is False
    assert any("infrastructure failure" in stop for stop in report["cap_stops"])
    assert samples["samples"][0]["judges"]["anthropic"]["failure_kinds"] == {
        "faithfulness": "rate_limit"
    }
    assert samples["samples"][1]["failure"] == "not run: the run was stopped"


def test_a_judge_output_failure_is_nan_and_the_run_goes_on(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
    report, _ = ragas_eval.online(
        args_for(set_path, record, tmp_path, configurations=["routed"]),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FailingScorer("anthropic", "invalid_output"), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["passed"] is True and not report["cap_stops"]
    faith = report["summary_by_configuration"]["routed"]["quality"]["anthropic"]["metrics"]
    assert faith["faithfulness"]["nan_ids"] == ["R01", "R02"]


def test_judge_passes_are_limited_per_provider_across_configurations(tmp_path: Path) -> None:
    class Counting(FixedScorer):
        active = 0
        peak = 0

        async def score(self, *args: Any, **kwargs: Any) -> Any:
            type(self).active += 1
            type(self).peak = max(type(self).peak, type(self).active)
            await asyncio.sleep(0.05)
            type(self).active -= 1
            return await super().score(*args, **kwargs)

    class CountingAnthropic(Counting):
        pass

    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02")])
    report, _ = ragas_eval.online(
        args_for(set_path, record, tmp_path, parallel=True),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[CountingAnthropic("anthropic", ALL_GOOD), Counting("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    assert report["passed"] is True
    assert 1 <= CountingAnthropic.peak <= ragas_eval.JUDGE_PASSES_PER_PROVIDER
