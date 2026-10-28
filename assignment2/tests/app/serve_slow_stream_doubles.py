"""LABELED TEST DOUBLES: serve the production app with a slowly streaming answer.

Used by `test_m6_sigterm_stream.py` to send a real SIGTERM to a server process while a
chat stream is open (K8, ADRs 0046 and 0047). Every model is a scripted double that
streams one word every 0.2 s; there is no network call beyond 127.0.0.1 and no
credential.

    python tests/app/serve_slow_stream_doubles.py <port> <graceful-timeout-seconds> \\
        [<stubborn-seconds>]

It prints `READY` once the server listens. uvicorn runs as `main.py` runs it in the
container, with the given graceful-shutdown timeout (a2-m7 sets one below Cloud
Run's 10 s grace). With stubborn seconds, a cancelled model call ignores every
cancellation for that long (a turn that does not stop within the shutdown cancel
bound, like a provider call that does not honor cancellation).
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

from langchain_core.messages import AIMessage  # noqa: E402
from test_api_doubles import SlowStreamModel, api_world  # noqa: E402
from test_graph_doubles import Scenario, route, tool_call  # noqa: E402

from src.llm import LLMExecutor, Timeouts  # noqa: E402

LONG_ANSWER = " ".join(["Functions use snake_case [S1]."] * 40)


def scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", "c", query="n")]),
                "Use snake_case [S1].",
            ],
            "finalize": [LONG_ANSWER],
        }
    )


class StubbornStreamModel(SlowStreamModel):
    """LABELED TEST DOUBLE: once cancelled, keeps running for `stubborn_seconds`."""

    stubborn_seconds: float = 0.0

    async def _astream(self, *args: Any, **kwargs: Any) -> Any:
        try:
            async for chunk in super()._astream(*args, **kwargs):
                yield chunk
        except (asyncio.CancelledError, GeneratorExit):
            end = time.monotonic() + self.stubborn_seconds
            while (left := end - time.monotonic()) > 0:
                try:
                    await asyncio.sleep(left)
                except asyncio.CancelledError:
                    continue  # ignores the cancellation, as a stuck call would
            raise


def executor(script: Scenario, settings: Any, stubborn: float) -> LLMExecutor:
    models = {
        p: StubbornStreamModel(
            provider=p, scenario=script, word_delay=0.2, stubborn_seconds=stubborn
        )
        for p in ("openai", "anthropic", "google")
    }
    return LLMExecutor(
        settings,
        model_factory=lambda provider: models[provider],
        configured={"openai": True, "anthropic": True, "google": True},
        timeouts=Timeouts(first_output_seconds=30.0, call_seconds=60.0),
    )


async def main(port: int, graceful: float, stubborn: float = 0.0) -> None:
    import uvicorn

    root = Path(tempfile.mkdtemp(prefix="a2-sigterm-"))
    script = scenario()
    api = api_world(root, script)
    api.world.deps.executor = executor(script, api.world.settings, stubborn)
    config = uvicorn.Config(
        api.app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="on",
        timeout_graceful_shutdown=graceful,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            raise SystemExit("uvicorn did not start")
        await asyncio.sleep(0.05)
    print("READY", flush=True)
    await task


if __name__ == "__main__":
    extra = float(sys.argv[3]) if len(sys.argv) > 3 else 0.0
    asyncio.run(main(int(sys.argv[1]), float(sys.argv[2]), extra))
