"""`RoutedChatModel` connects LCEL chains, including the M2 RAG chain, to the router:
every call is routed, preceded by its route decision, and falls back on failure."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage
from test_graph_doubles import Scenario, ScenarioChatModel, fake_settings, scenario_executor
from test_rag_doubles import KeywordEmbeddings, build_sample_index

from src.agents.routed_model import RoutedChatModel
from src.agents.tools import TOOLS
from src.llm.executor import LLMCallFailed, LLMResult
from src.llm.router import RouteDecision
from src.llm.signals import CallSite, research_signals
from src.rag.chain import build_rag_chain
from src.rag.retriever import open_retriever

QUESTION = "How many spaces per indentation level?"


def routed(scenario: Scenario, log: list[str]) -> RoutedChatModel:
    def on_route(decision: RouteDecision) -> None:
        log.append(f"route:{decision.provider}:{decision.rule_id}")

    def on_result(result: LLMResult) -> None:
        log.append(f"done:{result.route.provider}")

    return RoutedChatModel(
        executor=scenario_executor(scenario, fake_settings()),
        call_site=CallSite.RESEARCH,
        signals=research_signals(["x" * 400]),
        on_route=on_route,
        on_result=on_result,
    )


@pytest.mark.asyncio
async def test_m2_rag_chain_runs_through_the_router(tmp_path: Path) -> None:
    build_sample_index(tmp_path / "index")
    retriever = open_retriever(tmp_path / "index", KeywordEmbeddings())
    log: list[str] = []
    scenario = Scenario(scripts={"rag_chain": ["Use four spaces [S1]. Bad [S9]."]})
    answer = await build_rag_chain(retriever, routed(scenario, log)).ainvoke({"question": QUESTION})
    assert log == ["route:openai:research.grounded", "done:openai"]
    assert answer.status == "cited"
    assert answer.invalid_markers == ["S9"]
    assert answer.citations[0].chunk_id.startswith("pep-0001#")


def test_m2_rag_chain_sync_invoke_also_routes(tmp_path: Path) -> None:
    build_sample_index(tmp_path / "index")
    retriever = open_retriever(tmp_path / "index", KeywordEmbeddings())
    log: list[str] = []
    scenario = Scenario(scripts={"rag_chain": ["Four spaces [S1]."]})
    answer = build_rag_chain(retriever, routed(scenario, log)).invoke({"question": QUESTION})
    assert answer.status == "cited"
    assert log[0] == "route:openai:research.grounded"


@pytest.mark.asyncio
async def test_routed_model_falls_back_and_reports_each_route() -> None:
    log: list[str] = []
    scenario = Scenario(
        scripts={"research": ["ok"]},
        failures={("openai", "research"): RuntimeError("boom")},
    )
    from langchain_core.messages import SystemMessage

    from src.agents.prompts import RESEARCH_PROMPT

    message = await routed(scenario, log).ainvoke(
        [SystemMessage(content=RESEARCH_PROMPT), HumanMessage(content="hi")]
    )
    assert message.text == "ok"
    assert log == [
        "route:openai:research.grounded",
        "route:anthropic:fallback.next_healthy",
        "done:anthropic",
    ]


@pytest.mark.asyncio
async def test_routed_model_passes_bound_tools_to_the_provider() -> None:
    log: list[str] = []
    scenario = Scenario(scripts={"research": ["ok"]})
    from langchain_core.messages import SystemMessage

    from src.agents.prompts import RESEARCH_PROMPT

    model = routed(scenario, log).bind_tools([TOOLS["search_corpus"].as_langchain_tool()])
    await model.ainvoke([SystemMessage(content=RESEARCH_PROMPT), HumanMessage(content="hi")])
    assert scenario.bound["research"] == [["search_corpus"]]


@pytest.mark.asyncio
async def test_routed_model_raises_llm_call_failed_when_every_provider_fails() -> None:
    from langchain_core.messages import SystemMessage

    from src.agents.prompts import RESEARCH_PROMPT

    error = RuntimeError("down")
    scenario = Scenario(
        failures={(p, "research"): error for p in ("openai", "anthropic", "google")}
    )
    with pytest.raises(LLMCallFailed):
        await routed(scenario, []).ainvoke([SystemMessage(content=RESEARCH_PROMPT)])


def test_routed_model_is_a_langchain_chat_model() -> None:
    from langchain_core.language_models.chat_models import BaseChatModel

    model = routed(Scenario(), [])
    assert isinstance(model, BaseChatModel)
    assert not isinstance(model, ScenarioChatModel)
