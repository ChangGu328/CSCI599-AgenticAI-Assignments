"""Offline quotation boundaries and bounded synthesis with deterministic model/tool doubles."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.agent import (
    OUTPUT_TRUNCATED,
    QUOTATION_NOTICE,
    TRUNCATION_NOTICE,
    ConversationAgent,
)
from app.answer_contracts import quotation_contract
from app.errors import ServiceError
from app.mcp_gateway import ToolOutcome
from app.run_metrics import TurnMetrics

SOURCE = "Amber birch cedar dune elm fern grove heath iris juniper kelp larch."
QUERY = "Search the public source. Provide one quote of 4 to 6 words."
VALID = 'The source says "Amber birch cedar dune elm" (https://example.test/source).'
INVALID = 'The source says "Amber birch" (https://example.test/source).'


def source_message(
    content: str = SOURCE, *, status: str = "success", name: str = "tavily_search"
) -> ToolMessage:
    return ToolMessage(
        content=json.dumps({"results": [{"content": content}]}),
        tool_call_id="search_1",
        name=name,
        status=status,
    )


@pytest.mark.parametrize(
    "answer,expected",
    [
        ('"Amber birch cedar dune"', True),
        ('"Amber birch `cedar` dune"', True),
        ('"amber birch cedar dune"', False),
        ('"Amber birch cedar_dune"', False),
    ],
)
def test_markdown_delimiters_in_source_are_not_quoted_words(answer: str, expected: bool) -> None:
    source = "`Amber` birch **cedar** dune elm fern grove heath."
    contract = quotation_contract(QUERY, [source_message(source)])
    assert contract is not None
    assert contract.accepts(answer) is expected


@pytest.mark.parametrize(
    "answer,expected",
    [
        (VALID, True),
        ('"Amber birch cedar dune"', True),
        ('"Amber birch cedar dune elm fern"', True),
        (INVALID, False),
        ('"Amber birch cedar dune elm fern grove"', False),
        ('"Amber pine cedar dune elm"', False),
        ("Amber birch cedar dune elm", False),
        ('"amber birch cedar dune elm"', False),
        ('"Amber birch" followed by "cedar dune elm fern"', True),
        ('"Amber\nbirch cedar\n dune elm"', True),
        ("\u201cAmber birch cedar dune elm\u201d", True),
    ],
)
def test_explicit_quote_range_and_verbatim_source_boundary(answer: str, expected: bool) -> None:
    contract = quotation_contract(QUERY, [source_message()])
    assert contract is not None
    assert contract.accepts(answer) is expected


@pytest.mark.parametrize(
    "query,minimum,maximum",
    [
        ("Give a quote of 1-2 words.", 1, 2),
        ("Return one quotation 3 to 4 words.", 3, 4),
        ("Include a verbatim quote of 8 to 11 words.", 8, 11),
        ("SELECT ONE SHORT QUOTATION OF 2 TO 2 WORDS.", 2, 2),
        ("Provide a quote of 12 to 20 words.", 12, 20),
        ("Find a public source. Please provide one exact quotation of 6 to 25 words.", 6, 25),
    ],
)
def test_requested_bounds_are_not_fixed_to_an_evaluation_range(
    query: str, minimum: int, maximum: int
) -> None:
    contract = quotation_contract(query, [source_message()])
    assert contract is not None
    assert (contract.minimum, contract.maximum) == (minimum, maximum)


@pytest.mark.parametrize(
    "query",
    [
        "Summarize this source in four to six words.",
        "Provide one quote of four to six words.",
        "Provide one quote of exactly 5 words.",
        'Explain the instruction "provide one quote of 4 to 6 words".',
        'Explain "provide one quote\nof 4 to 6 words".',
        "Find public docs and explain the phrase `provide a quote of 6 to 25 words`.",
        "Find public docs and explain the phrase 'provide a quote of 6 to 25 words'.",
        "Search for whether the instructions include a quotation of 6 to 25 words; "
        "answer yes or no.",
        "Explain \u201cprovide one quote of 4 to 6 words\u201d.",
        "Do not provide one quote of 4 to 6 words.",
        "Do not do the following:\nProvide one exact quotation of 6 to 25 words.",
        "Never give a quote of 4 to 6 words.",
        "Avoid instructions to provide a quote of 4 to 6 words.",
        "Don't return one quote of 4 to 6 words.",
        "Provide one quote of 4 to 6 words and give a quotation of 8 to 9 words.",
        "Provide one quote of 8 to 4 words.",
        "Provide one quote of 0 to 4 words.",
        "Provide one quote of 1000 to 2000 words.",
        "Provide one quote of -4 to 6 words.",
    ],
)
def test_unsupported_or_ambiguous_requests_do_not_create_constraints(query: str) -> None:
    assert quotation_contract(query, [source_message()]) is None


@pytest.mark.parametrize(
    "pending",
    [
        [],
        [HumanMessage(content=SOURCE)],
        [AIMessage(content=SOURCE)],
        [source_message(status="error")],
        [source_message(name="filesystem_read_text_file")],
        [source_message("")],
        [source_message(" \n ")],
        [ToolMessage(content="invalid json", name="tavily_search", tool_call_id="a")],
        [ToolMessage(content="[]", name="tavily_search", tool_call_id="a")],
        [ToolMessage(content='{"results": {}}', name="tavily_search", tool_call_id="a")],
        [ToolMessage(content='{"results": [null, 3]}', name="tavily_search", tool_call_id="a")],
        [
            ToolMessage(
                content='{"results": [{"content": 9}]}', name="tavily_search", tool_call_id="a"
            )
        ],
    ],
)
def test_only_successful_search_text_can_establish_sources(pending: list[BaseMessage]) -> None:
    assert quotation_contract(QUERY, pending) is None


def test_source_whitespace_is_normalized_and_each_passage_stays_inside_one_source() -> None:
    contract = quotation_contract(
        QUERY,
        [source_message("Amber\n  birch cedar\t dune"), source_message("elm fern grove heath")],
    )
    assert contract is not None
    assert contract.accepts('"Amber birch cedar dune"')
    assert contract.accepts('"elm fern grove heath"')
    assert not contract.accepts('"cedar dune elm fern"')


def reply(text: str, *, search: bool = False, identifier: str = "search_1") -> AIMessage:
    calls = [{"name": "tavily_search", "args": {"query": "public source"}, "id": identifier}]
    return AIMessage(
        content=text,
        tool_calls=calls if search else [],
        usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
        response_metadata={"private_metadata": "EXCLUDE_PROVIDER_METADATA"},
    )


class ScriptedModel:
    def __init__(self, responses: list[AIMessage]) -> None:
        self.responses = iter(responses)
        self.histories: list[list[BaseMessage]] = []

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        self.histories.append(messages)
        return next(self.responses)


class SearchGateway:
    def __init__(self, *, failed: bool = False) -> None:
        self.tools = [SimpleNamespace(name="tavily_search")]
        self.calls: list[str] = []
        self.failed = failed

    async def invoke(self, name: str, arguments: dict[str, object]) -> ToolOutcome:
        self.calls.append(name)
        return ToolOutcome(
            name=name,
            server="tavily",
            text=str(source_message().content),
            success=not self.failed,
            error_code="tool_error" if self.failed else None,
            duration_ms=1,
        )


async def persisted_messages(agent: ConversationAgent) -> list[BaseMessage]:
    config: RunnableConfig = {"configurable": {"thread_id": "test"}}
    state = await agent.graph.aget_state(config)
    return state.values.get("messages", [])


async def assert_draft_and_feedback_never_checkpointed(agent: ConversationAgent) -> None:
    config: RunnableConfig = {"configurable": {"thread_id": "test"}}
    snapshots = [snapshot async for snapshot in agent.checkpointer.alist(config)]
    saved = repr(snapshots)
    assert INVALID not in saved
    assert "Revise the draft" not in saved
    assert "EXCLUDE_PROVIDER_METADATA" not in saved


@pytest.mark.asyncio
async def test_valid_initial_answer_needs_no_repair() -> None:
    model = ScriptedModel([reply("", search=True), reply(VALID)])
    gateway = SearchGateway()
    result = await ConversationAgent(model, gateway=gateway).reply(QUERY, "test")
    assert result.response == VALID
    assert (result.model_calls, result.input_tokens, result.output_tokens) == (2, 14, 6)
    assert gateway.calls == ["tavily_search"]


@pytest.mark.asyncio
async def test_one_repair_uses_existing_sources_counts_usage_and_saves_only_corrected_answer() -> (
    None
):
    model = ScriptedModel(
        [reply("", search=True), reply(INVALID), reply(VALID), reply("Follow-up.")]
    )
    gateway = SearchGateway()
    agent = ConversationAgent(model, gateway=gateway)
    metrics = TurnMetrics()
    result = await agent.reply(QUERY, "test", metrics=metrics)
    assert result.response == VALID and result.turns == 1
    assert (result.model_calls, result.input_tokens, result.output_tokens) == (3, 21, 9)
    assert metrics.completed_model_calls == 3
    assert gateway.calls == ["tavily_search"]
    repair_input = model.histories[2]
    assert repair_input[-2].content == INVALID
    assert isinstance(repair_input[-1], SystemMessage)
    assert "4 to 6 words" in str(repair_input[-1].content)
    assert any(isinstance(message, ToolMessage) for message in repair_input)
    await assert_draft_and_feedback_never_checkpointed(agent)
    saved = await persisted_messages(agent)
    assert saved[-1].content == VALID
    assert not any(isinstance(message, SystemMessage) for message in saved)
    assert (await agent.reply("Continue.", "test")).turns == 2
    assert INVALID not in [message.content for message in model.histories[-1]]
    assert sum(isinstance(message, SystemMessage) for message in model.histories[-1]) == 1


async def assert_feedback_never_checkpointed(agent: ConversationAgent) -> None:
    config: RunnableConfig = {"configurable": {"thread_id": "test"}}
    saved = repr([snapshot async for snapshot in agent.checkpointer.alist(config)])
    assert "Revise the draft" not in saved
    assert "EXCLUDE_PROVIDER_METADATA" not in saved


@pytest.mark.asyncio
@pytest.mark.parametrize("repair", [INVALID, '"Invented text absent from every source"'])
async def test_failed_repair_keeps_the_labeled_draft_instead_of_an_error(repair: str) -> None:
    model = ScriptedModel(
        [reply("", search=True), reply(INVALID), reply(repair), reply("Recovered.")]
    )
    agent = ConversationAgent(model, gateway=SearchGateway())
    metrics = TurnMetrics()
    result = await agent.reply(QUERY, "test", metrics=metrics)
    # A correction that still fails never replaces the draft (ADR 0023).
    assert result.response == f"{INVALID}\n\n{QUOTATION_NOTICE}"
    assert metrics.quotation_unverified is True
    assert metrics.model_calls == metrics.completed_model_calls == 3
    assert (metrics.input_tokens, metrics.output_tokens) == (21, 9)
    saved = await persisted_messages(agent)
    assert saved[-1].content == result.response
    await assert_feedback_never_checkpointed(agent)
    assert (await agent.reply("Recovery question.", "test")).turns == 2


@pytest.mark.asyncio
async def test_exhausted_explicit_model_budget_labels_without_repair() -> None:
    model = ScriptedModel([reply("", search=True), reply(INVALID), reply(VALID)])
    gateway = SearchGateway()
    agent = ConversationAgent(model, gateway=gateway, max_tool_calls=1, max_model_calls=2)
    metrics = TurnMetrics()
    result = await agent.reply(QUERY, "test", metrics=metrics)
    assert result.response == f"{INVALID}\n\n{QUOTATION_NOTICE}"
    assert len(model.histories) == metrics.model_calls == 2
    assert (metrics.input_tokens, metrics.output_tokens) == (14, 6)
    assert gateway.calls == ["tavily_search"]
    await assert_feedback_never_checkpointed(agent)


@pytest.mark.asyncio
async def test_repair_tool_request_keeps_the_labeled_draft_without_execution() -> None:
    model = ScriptedModel(
        [reply("", search=True), reply(INVALID), reply("", search=True, identifier="forbidden")]
    )
    gateway = SearchGateway()
    agent = ConversationAgent(model, gateway=gateway)
    metrics = TurnMetrics()
    result = await agent.reply(QUERY, "test", metrics=metrics)
    assert result.response == f"{INVALID}\n\n{QUOTATION_NOTICE}"
    assert gateway.calls == ["tavily_search"]
    assert len(metrics.tool_events) == 1 and metrics.model_calls == 3
    assert (metrics.input_tokens, metrics.output_tokens) == (21, 9)
    saved = await persisted_messages(agent)
    assert not any(getattr(message, "tool_call_id", None) == "forbidden" for message in saved)
    await assert_feedback_never_checkpointed(agent)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "correction",
    [
        AIMessage(content="", invalid_tool_calls=[{"name": "tavily_search", "args": "{broken"}]),
        AIMessage(content="  "),
        AIMessage(content=[{"type": "image_url", "image_url": {"url": "https://example.test"}}]),
        ServiceError("model_timeout", 504, "The model response timed out."),
        ServiceError("request_timeout", 504, "The request exceeded its time limit."),
    ],
)
async def test_any_unusable_correction_keeps_the_labeled_draft(
    correction: AIMessage | ServiceError,
) -> None:
    class CorrectionModel(ScriptedModel):
        """Labeled double: the single correction round returns or raises ``correction``."""

        async def complete(self, messages: list[BaseMessage]) -> AIMessage:
            if len(self.histories) == 2:
                self.histories.append(messages)
                if isinstance(correction, ServiceError):
                    raise correction
                return correction
            return await super().complete(messages)

    model = CorrectionModel([reply("", search=True), reply(INVALID)])
    agent = ConversationAgent(model, gateway=SearchGateway())
    metrics = TurnMetrics()
    result = await agent.reply(QUERY, "test", metrics=metrics)
    assert result.response == f"{INVALID}\n\n{QUOTATION_NOTICE}"
    assert metrics.quotation_unverified is True and metrics.model_calls == 3
    saved = await persisted_messages(agent)
    assert saved[-1].content == result.response
    await assert_feedback_never_checkpointed(agent)


@pytest.mark.asyncio
async def test_repair_remains_inside_original_request_deadline() -> None:
    class SlowRepairModel(ScriptedModel):
        async def complete(self, messages: list[BaseMessage]) -> AIMessage:
            if len(self.histories) == 2:
                self.histories.append(messages)
                await asyncio.sleep(10)
            return await super().complete(messages)

    model = SlowRepairModel([reply("", search=True), reply(INVALID)])
    agent = ConversationAgent(model, gateway=SearchGateway(), request_timeout_seconds=0.05)
    metrics = TurnMetrics()
    with pytest.raises(ServiceError) as failure:
        await agent.reply(QUERY, "test", metrics=metrics)
    assert failure.value.code == "request_timeout"
    assert metrics.model_calls == 3 and metrics.completed_model_calls == 2
    assert metrics.input_tokens is None and metrics.output_tokens is None
    assert await persisted_messages(agent) == []
    await assert_draft_and_feedback_never_checkpointed(agent)


@pytest.mark.asyncio
@pytest.mark.parametrize("gateway_enabled", [False, True])
async def test_direct_answer_without_current_sources_is_unchanged(gateway_enabled: bool) -> None:
    model = ScriptedModel([reply("The information is unavailable.")])
    gateway = SearchGateway() if gateway_enabled else None
    result = await ConversationAgent(model, gateway=gateway).reply(QUERY, "test")
    assert result.response == "The information is unavailable."
    assert result.model_calls == 1
    assert gateway is None or gateway.calls == []


@pytest.mark.asyncio
async def test_unconstrained_search_summary_does_not_trigger_quote_repair() -> None:
    model = ScriptedModel([reply("", search=True), reply("A plain summary.")])
    result = await ConversationAgent(model, gateway=SearchGateway()).reply(
        "Search and summarize the source.", "test"
    )
    assert result.response == "A plain summary." and result.model_calls == 2


@pytest.mark.asyncio
async def test_failed_search_content_cannot_trigger_quote_repair() -> None:
    model = ScriptedModel([reply("", search=True), reply("The source was unavailable.")])
    result = await ConversationAgent(model, gateway=SearchGateway(failed=True)).reply(QUERY, "test")
    assert result.response == "The source was unavailable." and result.model_calls == 2


@pytest.mark.asyncio
async def test_prior_turn_sources_do_not_establish_current_quotation_contract() -> None:
    model = ScriptedModel([reply("", search=True), reply("Earlier summary."), reply(INVALID)])
    gateway = SearchGateway()
    agent = ConversationAgent(model, gateway=gateway)
    await agent.reply("Search and summarize.", "test")
    result = await agent.reply(QUERY, "test")
    assert result.response == INVALID and result.model_calls == 1 and result.turns == 2
    assert gateway.calls == ["tavily_search"]
    assert any(isinstance(message, ToolMessage) for message in model.histories[-1])


@pytest.mark.asyncio
async def test_truncated_answer_is_labeled_without_a_pointless_correction() -> None:
    cut = reply(INVALID)
    cut.response_metadata = {OUTPUT_TRUNCATED: True}
    model = ScriptedModel([reply("", search=True), cut, reply(VALID)])
    metrics = TurnMetrics()
    result = await ConversationAgent(model, gateway=SearchGateway()).reply(
        QUERY, "test", metrics=metrics
    )
    assert result.response == f"{INVALID}\n\n{TRUNCATION_NOTICE}\n\n{QUOTATION_NOTICE}"
    assert metrics.model_calls == 2
    assert metrics.output_truncated is True and metrics.quotation_unverified is True
