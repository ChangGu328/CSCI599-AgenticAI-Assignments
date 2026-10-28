"""K8 (coordinator's M7 review, ADR 0046): SIGTERM during an open chat stream ends it
with `error` (`server_shutting_down`) then `done`, never a dropped stream.

On SIGTERM uvicorn closes the listener, waits for open responses, cancels them once
its graceful-shutdown timeout passes, and only then runs the lifespan shutdown, so
before the fix an open stream just ended without `error` or `done` (on Cloud Run:
scale-in and revision rollouts). Labeled test doubles only
(`serve_slow_stream_doubles.py`); the server is a real process sent a real signal.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_api_doubles import api_world, corpus_scenario, free_port

from src.api.sse import parse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GRACEFUL_SECONDS = 8.0
EXPECTED_CODE = "server_shutting_down"


def start_server(
    port: int, graceful: float = GRACEFUL_SECONDS, stubborn: float = 0.0
) -> subprocess.Popen[str]:
    script = str(HERE / "serve_slow_stream_doubles.py")
    process = subprocess.Popen(
        [sys.executable, script, str(port), str(graceful), str(stubborn)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    line = process.stdout.readline()
    if "READY" not in line:
        process.kill()
        raise AssertionError(f"server did not start: {line!r} {process.stderr.read()!r}")  # type: ignore[union-attr]
    return process


def test_sigterm_mid_stream_ends_with_error_then_done() -> None:
    port = free_port()
    process = start_server(port)
    raw = ""
    sent_at = 0.0
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            with client.stream(
                "POST", "/api/chat", json={"query": "How are functions named?"}
            ) as response:
                assert response.status_code == 200
                for text in response.iter_text():
                    raw += text
                    if not sent_at and "event: token" in raw:
                        os.kill(process.pid, signal.SIGTERM)
                        sent_at = time.monotonic()
        ended_after = time.monotonic() - sent_at
        exit_code = process.wait(timeout=GRACEFUL_SECONDS + 5)
    finally:
        if process.poll() is None:
            process.kill()
    frames = parse(raw)
    names = [event for event, _ in frames]
    assert sent_at, "a token frame arrived before the signal"
    assert names[-2:] == ["error", "done"], names[-6:]
    error, done = frames[-2][1], frames[-1][1]
    assert error["code"] == EXPECTED_CODE and "restarting" in error["message"]
    assert done["status"] == "error" and names.count("done") == 1
    # The stream ended well inside the graceful timeout, and the server exited (uvicorn
    # re-raises the captured SIGTERM after a clean shutdown, so -15 is a clean exit).
    assert ended_after < 5.0, ended_after
    assert exit_code in (0, -signal.SIGTERM), exit_code


def test_a_turn_that_does_not_stop_still_gets_its_frames_in_a_4_s_graceful_timeout() -> None:
    """ADR 0047: a2-m7's image runs uvicorn with a 4 s graceful-shutdown timeout. Even
    when the cancelled turn does not stop (its model call ignores cancellation for
    6 s), the stream waits only the 3 s cancel bound, then sends error and done and
    ends the response cleanly, before uvicorn would cancel it at 4 s. Before ADR 0047
    the stream then waited up to 5 s more for the turn, past the 4 s timeout."""
    port = free_port()
    process = start_server(port, graceful=4.0, stubborn=6.0)
    raw = ""
    sent_at = 0.0
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            with client.stream(
                "POST", "/api/chat", json={"query": "How are functions named?"}
            ) as response:
                for text in response.iter_text():  # a cut stream raises here
                    raw += text
                    if not sent_at and "event: token" in raw:
                        os.kill(process.pid, signal.SIGTERM)
                        sent_at = time.monotonic()
        ended_after = time.monotonic() - sent_at
        exit_code = process.wait(timeout=15)
    finally:
        if process.poll() is None:
            process.kill()
    frames = parse(raw)
    names = [event for event, _ in frames]
    assert names[-2:] == ["error", "done"], names[-6:]
    assert frames[-2][1]["code"] == EXPECTED_CODE
    # It waited the whole 3 s bound (the turn did not stop), and no longer.
    assert 2.8 < ended_after < 3.8, ended_after
    assert exit_code in (0, -signal.SIGTERM), exit_code


@pytest.mark.asyncio
async def test_a_new_chat_during_shutdown_gets_503(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    api.app.state.holder.get()
    api.app.state.shutdown.begin("test")
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        response = await client.post("/api/chat", json={"query": "How are functions named?"})
    assert response.status_code == 503
    assert response.json()["error"] == EXPECTED_CODE
    assert response.headers["retry-after"] == "5"
    assert api.scenario.calls == []


@pytest.mark.asyncio
async def test_the_notice_ends_an_open_stream_in_process(tmp_path: Path) -> None:
    """The same path without a signal: the notice set while a stream is open."""
    from langchain_core.messages import AIMessage
    from test_api_doubles import live_server, slow_executor
    from test_graph_doubles import Scenario, route, tool_call

    script = Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", "c", query="n")]),
                "Use snake_case [S1].",
            ],
            "finalize": [" ".join(["Use snake_case [S1]."] * 40)],
        }
    )
    api = api_world(tmp_path, script)
    api.world.deps.executor = slow_executor(script, api.world.settings, word_delay=0.2)
    raw = ""
    async with live_server(api.app) as base:
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            async with client.stream("POST", "/api/chat", json={"query": "naming?"}) as response:
                async for text in response.aiter_text():
                    raw += text
                    if "event: token" in raw and not api.app.state.shutdown.is_set:
                        api.app.state.shutdown.begin("test")
    names = [event for event, _ in parse(raw)]
    assert names[-2:] == ["error", "done"], names[-5:]
    data: Any = parse(raw)[-2][1]
    assert data["code"] == EXPECTED_CODE
    await asyncio.sleep(0)
