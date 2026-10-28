"""The held-out runner (src/eval/heldout.py) before any suite is seen: schema
validation, the hash gate, planning, the per-turn record, the spend guard, and
grading. The suite here is a SYNTHETIC TEST FIXTURE written for these tests, not a
held-out suite; the app runs over labeled doubles and the judge is a labeled fake.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_api_doubles import api_world, corpus_scenario, live_server

from src.eval import heldout

FIXTURE: dict[str, Any] = {
    "suite_id": "fixture-not-held-out",
    "intended_run": "unit tests only",
    "author_inputs": ["synthetic"],
    "cases": [
        {
            "id": "c1",
            "category": "corpus",
            "new_session": True,
            "turns": ["How are functions named?", "And variables?"],
            "criteria": [
                {"id": "c1-a", "turn": 1, "kind": "observable", "check": "done is last"},
                {"id": "c1-b", "turn": 2, "kind": "content", "check": "mentions snake_case"},
            ],
            "rationale": "fixture",
        },
        {
            "id": "c2",
            "category": "small_talk",
            "new_session": True,
            "turns": ["Hello"],
            "criteria": [{"id": "c2-a", "turn": 1, "kind": "observable", "check": "answers"}],
            "rationale": "fixture",
        },
    ],
}


def write_suite(tmp_path: Path, data: dict[str, Any]) -> tuple[Path, str]:
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_hash_gate_and_the_schema(tmp_path: Path) -> None:
    path, digest = write_suite(tmp_path, FIXTURE)
    assert heldout.load_suite(path, digest).suite_id == "fixture-not-held-out"
    with pytest.raises(SystemExit, match="does not match"):
        heldout.load_suite(path, "0" * 64)
    bad = json.loads(json.dumps(FIXTURE))
    bad["cases"][0]["criteria"][0]["turn"] = 3
    path, digest = write_suite(tmp_path, bad)
    with pytest.raises(ValueError, match="names turn 3"):
        heldout.load_suite(path, digest)
    bad = json.loads(json.dumps(FIXTURE))
    bad["cases"][1]["category"] = "made_up"
    path, digest = write_suite(tmp_path, bad)
    with pytest.raises(ValueError, match="unknown category"):
        heldout.load_suite(path, digest)


def test_the_plan_counts_turns_and_estimates_cost(tmp_path: Path) -> None:
    path, digest = write_suite(tmp_path, FIXTURE)
    planned = heldout.plan(heldout.load_suite(path, digest))
    assert (planned["cases"], planned["turns"], planned["multi_turn_cases"]) == (2, 3, 1)
    assert planned["judge_calls"] == 2
    assert planned["estimate_usd"] == round(
        3 * heldout.TURN_ESTIMATE_USD + 2 * heldout.JUDGE_ESTIMATE_USD, 2
    )


class FakeJudge:
    """LABELED TEST DOUBLE: passes every criterion except the IDs it is told to skip."""

    def __init__(self, skip: set[str] | None = None) -> None:
        self.skip = skip or set()
        self.seen: list[str] = []

    async def __call__(self, case: Any, records: list[dict[str, Any]]) -> tuple[Any, float]:
        self.seen.append(heldout.judge_input(case, records))
        verdicts = [
            {"criterion_id": c.id, "verdict": "pass", "reason": "fake"}
            for c in case.criteria
            if c.id not in self.skip
        ]
        return verdicts, 0.01


@pytest.mark.asyncio
async def test_a_run_over_the_doubles_records_each_turn_and_grades(tmp_path: Path) -> None:
    path, digest = write_suite(tmp_path, FIXTURE)
    suite = heldout.load_suite(path, digest)
    api = api_world(tmp_path, corpus_scenario())
    judge = FakeJudge(skip={"c2-a"})
    async with api.running(), live_server(api.app) as base:
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            post, read_health = heldout.http_transport(client)
            result = await heldout.run_suite(suite, post, read_health, judge, max_usd=1.0)
    first = result["cases"][0]
    assert first["run"] == "ran" and len(first["records"]) == 2
    record = first["records"][0]
    assert record["contract"]["done_last_and_once"] is True
    assert record["first_token_s"] is not None and record["done_s"] >= record["first_token_s"]
    assert record["answer"] and record["agents"] == ["research"]
    assert record["citations"] and record["health_after"]["status"] in ("ok", "degraded")
    # One session per case: the second turn sees the first in memory.
    loads = [e for e in first["records"][1]["state_events"] if e["type"] == "state_load"]
    assert loads[0]["status"] == "ok" and loads[0]["messages"] == 2
    assert first["passed"] is True
    second = result["cases"][1]
    assert second["criteria"][0]["verdict"] == "not_judged" and second["passed"] is False
    assert result["passed"] is False and result["summary"]["passed"] == 1
    assert '"turn_records"' in judge.seen[0] and "How are functions named?" in judge.seen[0]


@pytest.mark.asyncio
async def test_the_spend_guard_skips_what_does_not_fit(tmp_path: Path) -> None:
    path, digest = write_suite(tmp_path, FIXTURE)
    suite = heldout.load_suite(path, digest)
    api = api_world(tmp_path, corpus_scenario())
    async with api.running(), live_server(api.app) as base:
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            real_post, read_health = heldout.http_transport(client)

            async def costly_post(body: dict[str, Any]) -> Any:
                # LABELED TEST DOUBLE: each turn reports a fake 0.10 USD model call.
                status, timed = await real_post(body)
                fake = {"type": "llm_call", "total_cost_usd": 0.10}
                return status, [*timed, (0.0, "trace", fake)]

            result = await heldout.run_suite(
                suite, costly_post, read_health, FakeJudge(), max_usd=0.30
            )
    # Turn 1: 0 + 0.15 fits; turn 2: 0.10 + 0.15 fits; then the judge (0.01); the next
    # case: 0.21 + 0.15 does not fit 0.30.
    assert result["skipped"] == ["c2 turn 1"]
    assert result["cases"][0]["run"] == "ran" and result["cases"][1]["run"] == "skipped"
    assert result["spend_usd"]["turns"] >= 0.2
    assert result["passed"] is False


def test_the_judge_prompt_and_provider_are_fixed() -> None:
    assert heldout.JUDGE_PROVIDER == "anthropic"
    assert "Judge every criterion on the records only" in heldout.JUDGE_PROMPT


@pytest.mark.asyncio
async def test_the_model_judge_parses_verdicts_and_prices_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The frozen judge's own path, over a LABELED TEST DOUBLE of the judge model: the
    structured call is made with the fixed prompt and method, its verdicts are kept,
    and its cost comes from the dated price table (the provider's json_schema
    structured output passed live in the M1 probes)."""
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda
    from test_graph_doubles import fake_settings

    from src.llm import providers

    seen: dict[str, Any] = {}

    class JudgeDouble:
        def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
            seen["schema"], seen["kwargs"] = schema, kwargs

            def answer(messages: Any) -> dict[str, Any]:
                seen["messages"] = messages
                parsed = schema(
                    verdicts=[{"criterion_id": "c1-a", "verdict": "pass", "reason": "cited"}]
                )
                raw = AIMessage(
                    content="",
                    usage_metadata={
                        "input_tokens": 2_000,
                        "output_tokens": 300,
                        "total_tokens": 2_300,
                    },
                )
                return {"parsed": parsed, "raw": raw, "parsing_error": None}

            return RunnableLambda(answer)

    def build(settings: Any, provider: str, **kwargs: Any) -> Any:
        seen["provider"] = provider
        return JudgeDouble()

    monkeypatch.setattr(providers, "build_chat_model", build)
    path_fixture = heldout.Suite.model_validate(FIXTURE)
    judge = heldout.model_judge(fake_settings())
    verdicts, cost = await judge(path_fixture.cases[0], [{"turn": 1, "answer": "x"}])
    assert seen["provider"] == "anthropic"
    assert seen["kwargs"]["method"] == providers.STRUCTURED_OUTPUT_METHOD == "json_schema"
    assert seen["kwargs"]["include_raw"] is True
    assert seen["messages"][0].content == heldout.JUDGE_PROMPT
    assert verdicts == [{"criterion_id": "c1-a", "verdict": "pass", "reason": "cited"}]
    assert cost > 0
