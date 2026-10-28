"""LABELED TEST DOUBLES: serve the production app with a slowly streaming answer.

Used by `test_m6_sigterm_stream.py` to send a real SIGTERM to a server process while a
chat stream is open (K8, ADR 0046). Every model is a scripted double that streams one
word every 0.2 s; there is no network call beyond 127.0.0.1 and no credential.

    python tests/app/serve_slow_stream_doubles.py <port> <graceful-timeout-seconds>

It prints `READY` once the server listens. uvicorn runs as `main.py` runs it in the
container, with the given graceful-shutdown timeout (a2-m7 sets one below Cloud
Run's 10 s grace).
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

from langchain_core.messages import AIMessage  # noqa: E402
from test_api_doubles import api_world, slow_executor  # noqa: E402
from test_graph_doubles import Scenario, route, tool_call  # noqa: E402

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


async def main(port: int, graceful: float) -> None:
    import uvicorn

    root = Path(tempfile.mkdtemp(prefix="a2-sigterm-"))
    script = scenario()
    api = api_world(root, script)
    api.world.deps.executor = slow_executor(script, api.world.settings, word_delay=0.2)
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
    asyncio.run(main(int(sys.argv[1]), float(sys.argv[2])))
