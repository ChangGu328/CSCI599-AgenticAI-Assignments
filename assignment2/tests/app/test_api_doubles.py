"""LABELED TEST DOUBLES and helpers for the M5 API tests. Nothing here is provider,
MCP, or deployment evidence.

- `ApiWorld`: the production app (`create_app`) over M4's labeled doubles
  (`make_world`: scripted chat models, a sample Chroma index, the in-process fake
  Tavily MCP server), with in-process conversation memory.
- `post_chat`: one `POST /api/chat` through httpx's ASGI transport, which collects
  the whole body (good for frame contracts, not for timing).
- `live_server`: the same app under a real uvicorn server on 127.0.0.1 in the test's
  event loop, for timing and disconnect tests over a real socket.
- `SlowStreamModel`: a scripted chat model that streams one word per `word_delay`,
  optionally after `first_delay` seconds of silence, and logs whether it finished
  or was cancelled (`MODEL_LOG`).
- The network guard lives in `tests/app/conftest.py` and applies to every test.

The tests at the bottom check the helpers themselves.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import InMemorySaver
from test_graph_doubles import (
    USAGE,
    Scenario,
    ScenarioChatModel,
    World,
    make_world,
    role_of,
    route,
    tool_call,
)

from src.api.app import create_app
from src.api.runtime import LoadedSettings, Runtime, memory_status
from src.api.sse import parse
from src.llm import LLMExecutor, Timeouts


def corpus_scenario(answer: str = "Functions use snake_case [S1] (style guide).") -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "naming rules", "a corpus question"), route("finish")],
            "research": [
                AIMessage(
                    content="", tool_calls=[tool_call("search_corpus", "c1", query="naming")]
                ),
                "Use snake_case for functions [S1].",
            ],
            "finalize": [answer],
        }
    )


@dataclass
class ApiWorld:
    world: World
    app: Any

    @property
    def scenario(self) -> Scenario:
        return self.world.scenario

    def running(self) -> contextlib.AbstractAsyncContextManager[Any]:
        return self.world.running()


def api_world(
    tmp_path: Path,
    scenario: Scenario,
    *,
    warm_up: bool = False,
    executor: LLMExecutor | None = None,
    graph: Any = None,
    **world_kwargs: Any,
) -> ApiWorld:
    world = make_world(tmp_path, scenario, checkpointer=InMemorySaver(), **world_kwargs)
    if executor is not None:
        world.deps.executor = executor
    runtime = Runtime(world.deps, graph or world.graph, memory_status(world.settings))
    app = create_app(
        loaded=LoadedSettings(world.settings),
        runtime_factory=lambda _: runtime,
        warm_up=warm_up,
    )
    return ApiWorld(world, app)


async def post_chat(app: Any, body: dict[str, Any]) -> tuple[httpx.Response, list[Any]]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        response = await client.post("/api/chat", json=body)
    frames = parse(response.text) if response.status_code == 200 else []
    return response, frames


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.asynccontextmanager
async def live_server(app: Any) -> AsyncIterator[str]:
    """Serve `app` with uvicorn on 127.0.0.1 inside the running event loop."""
    import uvicorn

    port = free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    deadline = time.monotonic() + 10
    while not server.started:
        if task.done() or time.monotonic() > deadline:
            raise RuntimeError("uvicorn did not start")
        await asyncio.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=10)


# (event, role, seconds since the model call started), appended by SlowStreamModel.
MODEL_LOG: list[tuple[str, str, float]] = []


class SlowStreamModel(ScenarioChatModel):
    """LABELED TEST DOUBLE: streams its scripted answer one word per `word_delay`."""

    word_delay: float = 0.05
    first_delay: dict[str, float] = {}
    # Seconds of cleanup after a cancellation, and a callable run after it (both for
    # checking that the session stays held until a cancelled call has stopped).
    cancel_cleanup: float = 0.0
    cancel_hook: Any = None

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        role = role_of(messages)
        message = self.scenario.next(self.provider, messages)
        started = time.monotonic()
        MODEL_LOG.append(("start", role, 0.0))
        try:
            await asyncio.sleep(self.first_delay.get(role, 0.0))
            words = str(message.content).split(" ")
            for index, word in enumerate(words):
                piece = word if index == len(words) - 1 else f"{word} "
                yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
                await asyncio.sleep(self.word_delay)
        except (asyncio.CancelledError, GeneratorExit):
            MODEL_LOG.append(("cancelled", role, time.monotonic() - started))
            if self.cancel_cleanup:
                await asyncio.sleep(self.cancel_cleanup)
            if self.cancel_hook is not None:
                self.cancel_hook()
            raise
        MODEL_LOG.append(("finished", role, time.monotonic() - started))
        yield ChatGenerationChunk(message=AIMessageChunk(content="", usage_metadata=USAGE))  # type: ignore[arg-type]


def slow_executor(
    scenario: Scenario,
    settings: Any,
    word_delay: float,
    first_delay: dict[str, float] | None = None,
    **model_fields: Any,
) -> LLMExecutor:
    models = {
        p: SlowStreamModel(
            provider=p,
            scenario=scenario,
            word_delay=word_delay,
            first_delay=first_delay or {},
            **model_fields,
        )
        for p in ("openai", "anthropic", "google")
    }
    return LLMExecutor(
        settings,
        model_factory=lambda provider: models[provider],
        configured={"openai": True, "anthropic": True, "google": True},
        timeouts=Timeouts(first_output_seconds=30.0, call_seconds=60.0),
    )


# ------------------------------------------------------------------ self-tests


@pytest.mark.asyncio
async def test_post_chat_runs_the_production_app_over_the_doubles(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with api.running():
        response, frames = await post_chat(api.app, {"query": "How are functions named?"})
    assert response.status_code == 200
    assert frames[-1][0] == "done"
    assert "research" in api.scenario.roles()


def test_the_network_guard_blocks_non_loopback_lookups_and_connects() -> None:
    with pytest.raises(OSError, match="blocked"):
        socket.getaddrinfo("fake-tavily.test", 80)
    with pytest.raises(OSError, match="blocked"):
        socket.getaddrinfo("127.0.0.1.example", 80)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(OSError, match="blocked"):
            sock.connect(("192.0.2.1", 80))
    assert socket.getaddrinfo("127.0.0.1", 80)


@pytest.mark.asyncio
async def test_live_server_serves_over_a_real_socket(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with live_server(api.app) as base, httpx.AsyncClient(base_url=base) as client:
        response = await client.get("/health")
    assert response.status_code == 200
