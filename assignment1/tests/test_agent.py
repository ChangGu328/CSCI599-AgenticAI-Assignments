"""Native graph tests with deterministic models; no provider calls are made."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langsmith import get_tracing_context, tracing_context

from app.agent import OUTPUT_TRUNCATED, TRUNCATION_NOTICE, ConversationAgent
from app.checkpoints import PruningInMemorySaver
from app.errors import ServiceError
from app.run_metrics import TurnMetrics


class RecordingModel:
    def __init__(self) -> None:
        self.calls: list[list[BaseMessage]] = []
        self.failure: Exception | None = None
        self.answer = AIMessage(
            content="A deterministic answer.",
            usage_metadata={"input_tokens": 11, "output_tokens": 5, "total_tokens": 16},
            response_metadata={"private_header": "do not checkpoint this"},
        )

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls.append(messages)
        if self.failure is not None:
            raise self.failure
        return self.answer


class BlockingModel(RecordingModel):
    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.block = True

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        result = await super().complete(messages)
        if self.block:
            self.entered.set()
            await self.release.wait()
        return result


async def history(agent: ConversationAgent, session: str) -> list[BaseMessage]:
    config: RunnableConfig = {"configurable": {"thread_id": session}}
    state = await agent.graph.aget_state(config)
    value: list[BaseMessage] = state.values.get("messages", [])
    return value


def human_contents(messages: list[BaseMessage]) -> list[str]:
    return [str(message.content) for message in messages if isinstance(message, HumanMessage)]


@pytest.mark.asyncio
async def test_reusable_native_graph_retains_full_successful_history() -> None:
    model = RecordingModel()
    agent = ConversationAgent(model)
    graph = agent.graph
    saver = agent.checkpointer
    first = await agent.reply("My project is Orion.", "A")
    second = await agent.reply("What did I tell you?", "A")
    assert isinstance(saver, InMemorySaver)
    assert agent.checkpointer is saver and agent.graph is graph
    assert isinstance(model.calls[1][0], SystemMessage)
    assert human_contents(model.calls[1]) == ["My project is Orion.", "What did I tell you?"]
    persisted = await history(agent, "A")
    assert len(persisted) == 4
    assert all(not message.response_metadata for message in persisted)
    assert first.turns == 1 and second.turns == 2
    assert second.input_tokens == 11 and second.output_tokens == 5
    assert second.response == "A deterministic answer."


@pytest.mark.asyncio
async def test_interleaved_sessions_do_not_share_context() -> None:
    model = RecordingModel()
    agent = ConversationAgent(model)
    await agent.reply("Orion belongs to A.", "A")
    await agent.reply("Vega belongs to B.", "B")
    await agent.reply("Recall A.", "A")
    await agent.reply("Recall B.", "B")
    assert human_contents(model.calls[2]) == ["Orion belongs to A.", "Recall A."]
    assert human_contents(model.calls[3]) == ["Vega belongs to B.", "Recall B."]
    assert human_contents(await history(agent, "A")) == ["Orion belongs to A.", "Recall A."]
    assert human_contents(await history(agent, "B")) == ["Vega belongs to B.", "Recall B."]


@pytest.mark.asyncio
async def test_failed_request_is_not_added_to_successful_history() -> None:
    model = RecordingModel()
    agent = ConversationAgent(model)
    await agent.reply("Keep this successful question.", "A")
    model.failure = RuntimeError("PRIVATE_PROVIDER_DETAIL")
    with pytest.raises(ServiceError) as failed:
        await agent.reply("This failed question must not be replayed.", "A")
    assert failed.value.status_code == 502
    assert "PRIVATE_PROVIDER_DETAIL" not in str(failed.value)
    assert human_contents(await history(agent, "A")) == ["Keep this successful question."]
    model.failure = None
    result = await agent.reply("A recovery question.", "A")
    assert human_contents(model.calls[-1]) == [
        "Keep this successful question.",
        "A recovery question.",
    ]
    assert result.turns == 2


@pytest.mark.asyncio
async def test_same_session_is_serialized_without_dropping_prior_turn() -> None:
    model = BlockingModel()
    agent = ConversationAgent(model)
    first = asyncio.create_task(agent.reply("First question.", "A"))
    await model.entered.wait()
    second = asyncio.create_task(agent.reply("Second question.", "A"))
    await asyncio.sleep(0)
    assert len(model.calls) == 1
    model.release.set()
    first_result, second_result = await asyncio.gather(first, second)
    assert first_result.turns == 1 and second_result.turns == 2
    assert human_contents(model.calls[1]) == ["First question.", "Second question."]


@pytest.mark.asyncio
async def test_different_sessions_can_progress_concurrently() -> None:
    model = BlockingModel()
    agent = ConversationAgent(model)
    first = asyncio.create_task(agent.reply("Blocked session A.", "A"))
    await model.entered.wait()
    model.block = False
    second = await asyncio.wait_for(agent.reply("Independent session B.", "B"), timeout=1)
    assert second.turns == 1 and not first.done()
    model.release.set()
    await first
    assert human_contents(model.calls[1]) == ["Independent session B."]


@pytest.mark.asyncio
async def test_concurrency_cap_includes_session_waiters() -> None:
    model = BlockingModel()
    agent = ConversationAgent(model, max_concurrent_requests=2)
    first = asyncio.create_task(agent.reply("First.", "A"))
    await model.entered.wait()
    waiting = asyncio.create_task(agent.reply("Waiting.", "A"))
    await asyncio.sleep(0)
    with pytest.raises(ServiceError) as busy:
        await agent.reply("Rejected before model call.", "B")
    assert busy.value.code == "service_busy" and busy.value.status_code == 503
    assert len(model.calls) == 1
    model.release.set()
    await asyncio.gather(first, waiting)
    await agent.reply("Capacity recovered.", "B")


@pytest.mark.asyncio
async def test_timeout_cleans_up_capacity_and_session_lock() -> None:
    model = BlockingModel()
    agent = ConversationAgent(model, request_timeout_seconds=0.04, max_concurrent_requests=1)
    with pytest.raises(ServiceError) as timed_out:
        await agent.reply("Timed out question.", "A")
    assert timed_out.value.code == "request_timeout" and timed_out.value.status_code == 504
    assert human_contents(await history(agent, "A")) == []
    model.block = False
    result = await agent.reply("Recovered question.", "A")
    assert result.turns == 1
    assert human_contents(model.calls[-1]) == ["Recovered question."]


@pytest.mark.asyncio
async def test_caller_cancellation_releases_capacity_and_lock() -> None:
    model = BlockingModel()
    agent = ConversationAgent(model, max_concurrent_requests=1)
    task = asyncio.create_task(agent.reply("Cancelled question.", "A"))
    await model.entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    model.block = False
    assert (await agent.reply("Recovered.", "A")).turns == 1
    assert human_contents(model.calls[-1]) == ["Recovered."]


@pytest.mark.asyncio
async def test_session_capacity_rejects_new_session_without_erasing_old_memory() -> None:
    model = RecordingModel()
    agent = ConversationAgent(model, max_sessions=1)
    await agent.reply("Retained.", "A")
    with pytest.raises(ServiceError) as capacity:
        await agent.reply("New session denied.", "B")
    assert capacity.value.code == "session_capacity" and capacity.value.status_code == 503
    assert (await agent.reply("Existing session still works.", "A")).turns == 2
    assert human_contents(model.calls[-1]) == ["Retained.", "Existing session still works."]


@pytest.mark.asyncio
async def test_turn_limit_does_not_trim_or_reset_history() -> None:
    model = RecordingModel()
    agent = ConversationAgent(model, max_turns=1)
    await agent.reply("Retained.", "A")
    with pytest.raises(ServiceError) as full:
        await agent.reply("Denied.", "A")
    assert full.value.code == "session_full" and full.value.status_code == 409
    assert len(model.calls) == 1
    assert human_contents(await history(agent, "A")) == ["Retained."]


@pytest.mark.asyncio
async def test_failed_attempt_limit_caps_native_checkpoint_growth() -> None:
    model = RecordingModel()
    model.failure = RuntimeError("PRIVATE_PROVIDER_DETAIL")
    agent = ConversationAgent(model, max_turns=1)
    for _ in range(2):
        with pytest.raises(ServiceError, match="could not be completed"):
            await agent.reply("Failed attempt.", "A")
    config: RunnableConfig = {"configurable": {"thread_id": "A"}}
    before = [entry async for entry in agent.checkpointer.alist(config)]
    with pytest.raises(ServiceError) as exhausted:
        await agent.reply("No more attempts.", "A")
    after = [entry async for entry in agent.checkpointer.alist(config)]
    assert exhausted.value.code == "session_attempt_limit" and exhausted.value.status_code == 409
    assert len(before) == len(after) and len(before) <= 6
    assert len(model.calls) == 2
    assert human_contents(await history(agent, "A")) == []
    assert "PRIVATE_PROVIDER_DETAIL" not in repr(before)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        AIMessage(content="  "),
        AIMessage(content=[]),
        AIMessage(content=[{"type": "image_url", "image_url": {"url": "https://example.test"}}]),
        AIMessage(content="Unsupported.", tool_calls=[{"name": "read", "args": {}, "id": "call1"}]),
        AIMessage(content="Unsupported.", additional_kwargs={"tool_calls": [{"name": "read"}]}),
        AIMessage(content="Unsupported.", additional_kwargs={"function_call": {"name": "read"}}),
        AIMessage(content="Unsupported.", invalid_tool_calls=[{"name": "read", "args": "broken"}]),
    ],
)
async def test_invalid_model_responses_do_not_commit_history(answer: AIMessage) -> None:
    model = RecordingModel()
    model.answer = answer
    agent = ConversationAgent(model)
    with pytest.raises(ServiceError) as invalid:
        await agent.reply("Question.", "A")
    assert invalid.value.code == "invalid_model_response" and invalid.value.status_code == 502
    assert human_contents(await history(agent, "A")) == []


@pytest.mark.asyncio
async def test_text_blocks_and_unavailable_usage_are_supported() -> None:
    model = RecordingModel()
    model.answer = AIMessage(content=[{"type": "text", "text": "A concise "}, "answer."])
    result = await ConversationAgent(model).reply("Question.", "A")
    assert result.response == "A concise answer."
    assert result.input_tokens is None and result.output_tokens is None


@pytest.mark.asyncio
async def test_response_size_limit_fails_without_partial_history() -> None:
    model = RecordingModel()
    agent = ConversationAgent(model, max_response_chars=4)
    with pytest.raises(ServiceError) as oversized:
        await agent.reply("Question.", "A")
    assert oversized.value.code == "response_too_large" and oversized.value.status_code == 502
    assert await history(agent, "A") == []


@pytest.mark.asyncio
async def test_budget_truncated_answer_is_labeled_and_kept_for_follow_up() -> None:
    model = RecordingModel()
    model.answer = AIMessage(
        content="The first part of a long explanation",
        usage_metadata={"input_tokens": 11, "output_tokens": 64, "total_tokens": 75},
        response_metadata={OUTPUT_TRUNCATED: True},
    )
    agent = ConversationAgent(model)
    metrics = TurnMetrics()
    result = await agent.reply("Explain everything in detail.", "A", metrics=metrics)
    assert result.response == f"The first part of a long explanation\n\n{TRUNCATION_NOTICE}"
    assert metrics.output_truncated is True
    model.answer = AIMessage(content="The rest.")
    follow_up = TurnMetrics()
    await agent.reply("Continue.", "A", metrics=follow_up)
    assert follow_up.output_truncated is False
    replayed = [m for m in model.calls[1] if isinstance(m, AIMessage)]
    assert [str(m.content) for m in replayed] == [result.response]
    persisted = await history(agent, "A")
    assert str(persisted[1].content).endswith(TRUNCATION_NOTICE)
    assert all(not message.response_metadata for message in persisted)


@pytest.mark.asyncio
async def test_truncation_notice_counts_toward_the_answer_limit() -> None:
    model = RecordingModel()
    model.answer = AIMessage(content="Partial", response_metadata={OUTPUT_TRUNCATED: True})
    agent = ConversationAgent(model, max_response_chars=len("Partial") + 5)
    with pytest.raises(ServiceError) as oversized:
        await agent.reply("Question.", "A")
    assert oversized.value.code == "response_too_large"
    assert await history(agent, "A") == []


@pytest.mark.asyncio
async def test_sanitized_service_error_retains_provider_classification() -> None:
    model = RecordingModel()
    model.failure = ServiceError("model_rate_limited", 503, "The model is temporarily unavailable.")
    with pytest.raises(ServiceError) as unavailable:
        await ConversationAgent(model).reply("Question.", "A")
    assert unavailable.value.code == "model_rate_limited"
    assert unavailable.value.status_code == 503


@pytest.mark.parametrize(
    "factory",
    [
        lambda: ConversationAgent(RecordingModel(), max_sessions=0),
        lambda: ConversationAgent(RecordingModel(), max_turns=-1),
        lambda: ConversationAgent(RecordingModel(), max_concurrent_requests=0),
        lambda: ConversationAgent(RecordingModel(), max_response_chars=0),
        lambda: ConversationAgent(RecordingModel(), request_timeout_seconds=0),
        lambda: ConversationAgent(RecordingModel(), request_timeout_seconds=float("inf")),
        lambda: ConversationAgent(RecordingModel(), request_timeout_seconds=float("nan")),
        lambda: ConversationAgent(RecordingModel(), session_idle_seconds=0),
        lambda: ConversationAgent(RecordingModel(), session_idle_seconds=float("inf")),
    ],
)
def test_invalid_capacity_configuration_is_rejected(
    factory: Callable[[], ConversationAgent],
) -> None:
    with pytest.raises(ValueError):
        factory()


@pytest.mark.asyncio
async def test_inherited_langsmith_tracing_is_disabled_inside_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TracingModel(RecordingModel):
        async def complete(self, messages: list[BaseMessage]) -> AIMessage:
            assert get_tracing_context()["enabled"] is False
            return await super().complete(messages)

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    agent = ConversationAgent(TracingModel())
    with tracing_context(enabled=True):
        assert (await agent.reply("Keep conversation local.", "A")).turns == 1
        assert get_tracing_context()["enabled"] is True


class Clock:
    """Deterministic monotonic clock for idle-session tests."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def checkpoints(agent: ConversationAgent, session: str) -> list[object]:
    config: RunnableConfig = {"configurable": {"thread_id": session}}
    return [entry async for entry in agent.checkpointer.alist(config)]


def retained_bytes(saver: InMemorySaver, session: str) -> int:
    return sum(len(blob[1]) for key, blob in saver.blobs.items() if key[0] == session)


@pytest.mark.asyncio
async def test_each_session_keeps_only_its_latest_checkpoint() -> None:
    model = RecordingModel()
    model.answer = AIMessage(content="x" * 2000)
    agent = ConversationAgent(model)
    await agent.reply("Other session.", "B")
    sizes = []
    for turn in range(1, 9):
        if turn == 5:
            model.failure = RuntimeError("synthetic provider failure")
            with pytest.raises(ServiceError):
                await agent.reply("Failed question.", "A")
            model.failure = None
        await agent.reply(f"Question {turn}.", "A")
        assert len(await checkpoints(agent, "A")) == 1
        sizes.append(retained_bytes(agent.checkpointer, "A"))
    # Retained memory grows with the history itself, not with every past checkpoint.
    assert sizes[-1] < 10 * sizes[0]
    expected = [f"Question {turn}." for turn in range(1, 9)]
    assert human_contents(await history(agent, "A")) == expected
    assert human_contents(model.calls[-1]) == expected
    assert human_contents(await history(agent, "B")) == ["Other session."]
    assert len(await checkpoints(agent, "B")) == 1


@pytest.mark.asyncio
async def test_prune_contract_strategies() -> None:
    agent = ConversationAgent(RecordingModel())
    await agent.reply("Retained.", "A")
    saver = agent.checkpointer
    assert isinstance(saver, PruningInMemorySaver)
    with pytest.raises(ValueError):
        saver.prune(["A"], strategy="keep_everything")
    await saver.aprune(["A"], strategy="delete")
    assert await checkpoints(agent, "A") == []
    assert retained_bytes(saver, "A") == 0


@pytest.mark.asyncio
async def test_idle_sessions_expire_and_free_capacity() -> None:
    clock = Clock()
    model = RecordingModel()
    agent = ConversationAgent(model, max_sessions=1, session_idle_seconds=60, clock=clock)
    await agent.reply("Remember Orion.", "A")
    clock.now += 59
    with pytest.raises(ServiceError) as capacity:
        await agent.reply("New session.", "B")
    assert capacity.value.code == "session_capacity"
    clock.now += 60
    assert (await agent.reply("New session.", "B")).turns == 1
    assert await checkpoints(agent, "A") == []
    clock.now += 60
    # An expired ID starts a new conversation without its old history.
    assert (await agent.reply("What did I ask?", "A")).turns == 1
    assert human_contents(model.calls[-1]) == ["What did I ask?"]


@pytest.mark.asyncio
async def test_a_session_in_use_is_never_evicted() -> None:
    clock = Clock()
    model = BlockingModel()
    model.block = False
    agent = ConversationAgent(model, session_idle_seconds=60, clock=clock)
    await agent.reply("Remember Orion.", "A")
    model.block = True
    slow = asyncio.create_task(agent.reply("Slow question.", "A"))
    await asyncio.wait_for(model.entered.wait(), timeout=1)
    clock.now += 3600
    model.block = False
    await agent.reply("Other session.", "B")
    model.release.set()
    assert (await slow).turns == 2
    assert human_contents(await history(agent, "A")) == ["Remember Orion.", "Slow question."]
    # The idle clock restarts when the request finishes.
    clock.now += 59
    await agent.reply("Third session.", "C")
    assert len(await checkpoints(agent, "A")) == 1
