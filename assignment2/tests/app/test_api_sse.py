"""T-UI-05 (SSE frame contract) and T-UI-06 (incremental streaming, local part).

Frames are `token`, `trace`, `citation`, `error`, and `done`; `done` is always the
last frame and comes exactly once; any failure yields `error` then `done`; tokens
and trace events reach the client while the turn runs, not after it. The graph
runs over M4's LABELED TEST DOUBLES (scripted models, fake Tavily MCP server).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_api_doubles import (
    api_world,
    corpus_scenario,
    live_server,
    no_network,  # noqa: F401 - autouse guard
    post_chat,
    slow_executor,
)
from test_graph_doubles import fake_settings

from src.api.chat import Frame, event_stream
from src.api.sse import FRAME_EVENTS, KEEPALIVE, STREAM_HEADERS, encode, parse
from src.telemetry.redaction import Redactor


def events(frames: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [event for event, _ in frames]


def answer_text(frames: list[tuple[str, dict[str, Any]]]) -> str:
    text = ""
    for event, data in frames:
        if event == "token":
            text = "" if data.get("reset") else text + data["text"]
    return text


# ------------------------------------------------------------------ frame contract


@pytest.mark.asyncio
async def test_a_turn_streams_the_five_frame_types_in_contract_order(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with api.running():
        response, frames = await post_chat(
            api.app, {"query": "How are functions named?", "session_id": "session-contract-1"}
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    for name, value in STREAM_HEADERS.items():
        assert response.headers[name] == value
    assert response.headers["x-session-id"] == "session-contract-1"
    names = events(frames)
    assert set(names) <= set(FRAME_EVENTS)
    assert names[-1] == "done" and names.count("done") == 1
    assert names[0] == "trace" and frames[0][1]["type"] == "turn_start"
    assert names.count("token") >= 3
    assert "citation" in names
    first_citation = names.index("citation")
    assert first_citation > max(i for i, n in enumerate(names) if n == "token")
    turn_end = [d for e, d in frames if e == "trace" and d["type"] == "turn_end"]
    assert len(turn_end) == 1
    done = frames[-1][1]
    assert done["status"] == "completed"
    assert done["session_id"] == "session-contract-1"
    assert done["answer_status"] == "answered"
    assert done["answer_chars"] == len(answer_text(frames))
    assert done["summary"]["agents"] == ["research"]
    assert len(done["summary"]["companies"]) >= 2
    citation = next(d for e, d in frames if e == "citation")
    assert citation["chunk_id"].startswith("pep-") and citation["marker"] == "S1"
    assert {"title", "url", "pep_number", "section_path"} <= citation.keys()
    # Every trace frame carries the M4 envelope, in sequence order.
    seqs = [d["seq"] for e, d in frames if e == "trace"]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    # The final state (sources, messages) is never sent.
    # (state events report a message count, never the messages).
    for _, data in frames:
        assert "state" not in data and "sources" not in data
        assert not isinstance(data.get("messages"), list)
    state = [d for e, d in frames if e == "trace" and d["type"] in ("state_load", "state_save")]
    assert [d["type"] for d in state] == ["state_load", "state_save"]
    assert state[0]["messages"] == 0 and state[1]["messages"] == 2


@pytest.mark.asyncio
async def test_a_session_id_is_created_when_the_client_sends_none(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with api.running():
        response, frames = await post_chat(api.app, {"query": "How are functions named?"})
    created = response.headers["x-session-id"]
    assert len(created) >= 8
    assert frames[-1][1]["session_id"] == created


@pytest.mark.asyncio
async def test_a_graph_failure_becomes_an_error_frame_then_done(tmp_path: Path) -> None:
    class Exploding:
        async def astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
            yield ("custom", {"kind": "trace", "type": "node_start", "seq": 2, "node": "x"})
            raise RuntimeError("graph broke")

    api = api_world(tmp_path, corpus_scenario(), graph=Exploding())
    response, frames = await post_chat(api.app, {"query": "Anything"})
    assert events(frames) == ["trace", "trace", "trace", "error", "trace", "trace", "done"]
    traces = [d["type"] for e, d in frames if e == "trace"]
    assert traces == ["turn_start", "state_load", "node_start", "state_save", "turn_end"]
    assert frames[1][1]["status"] == "none"  # this graph double has no checkpointer
    error = next(d for e, d in frames if e == "error")
    assert "RuntimeError" in error["message"] and "graph broke" not in error["message"]
    assert frames[-1][1]["status"] == "error"


@pytest.mark.asyncio
async def test_a_failure_outside_the_graph_runner_still_ends_with_error_then_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_stream_turn(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"kind": "trace", "type": "turn_start", "seq": 1}
        raise ValueError("runner bug")

    monkeypatch.setattr("src.api.chat.stream_turn", broken_stream_turn)
    api = api_world(tmp_path, corpus_scenario())
    response, frames = await post_chat(api.app, {"query": "Anything"})
    assert events(frames) == ["trace", "error", "done"]
    assert frames[1][1]["code"] == "stream_failed"
    assert frames[2][1]["status"] == "error"


@pytest.mark.asyncio
async def test_a_provider_fallback_reset_reaches_the_client_as_a_token_reset(
    tmp_path: Path,
) -> None:
    scenario = corpus_scenario("Functions use snake_case names in every module [S1].")
    scenario.stream_failures[("openai", "finalize")] = 3
    api = api_world(tmp_path, scenario)
    async with api.running():
        _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    resets = [d for e, d in frames if e == "token" and d.get("reset")]
    assert resets and resets[0]["text"] == ""
    assert answer_text(frames).startswith("Functions use snake_case names")
    assert frames[-1][1]["answer_chars"] == len(answer_text(frames))


# ------------------------------------------------------------------ stream guarantees


async def collect(stream: AsyncIterator[bytes]) -> list[bytes]:
    return [chunk async for chunk in stream]


async def frames_of(items: list[Frame], *, fail: Exception | None = None) -> AsyncIterator[Frame]:
    for item in items:
        yield item
    if fail is not None:
        raise fail


def run_stream(source: AsyncIterator[Frame], **kwargs: Any) -> list[bytes]:
    return asyncio.run(
        collect(event_stream(source, Redactor(), turn_id="t1", session_id="s1", **kwargs))
    )


def decoded(chunks: list[bytes]) -> list[tuple[str, dict[str, Any]]]:
    return parse(b"".join(chunks).decode())


def test_a_source_that_ends_without_done_gets_error_then_done() -> None:
    chunks = run_stream(frames_of([("trace", {"type": "turn_start"})]))
    assert events(decoded(chunks)) == ["trace", "error", "done"]


def test_a_source_that_raises_gets_error_then_done() -> None:
    chunks = run_stream(frames_of([("token", {"text": "a"})], fail=KeyError("x")))
    assert events(decoded(chunks)) == ["token", "error", "done"]


def test_an_error_frame_from_the_source_is_not_repeated() -> None:
    chunks = run_stream(frames_of([("error", {"message": "m"})]))
    assert events(decoded(chunks)) == ["error", "done"]


def test_frames_after_done_are_never_sent() -> None:
    chunks = run_stream(frames_of([("done", {"status": "completed"}), ("token", {"text": "late"})]))
    assert events(decoded(chunks)) == ["done"]


def test_a_quiet_source_gets_keepalive_comments() -> None:
    async def quiet() -> AsyncIterator[Frame]:
        await asyncio.sleep(0.35)
        yield ("done", {"status": "completed"})

    chunks = run_stream(quiet(), keepalive_seconds=0.1)
    assert chunks.count(KEEPALIVE) >= 2
    assert events(decoded(chunks)) == ["done"]


def test_the_outer_time_limit_ends_a_stuck_stream_with_error_then_done() -> None:
    async def stuck() -> AsyncIterator[Frame]:
        yield ("trace", {"type": "turn_start"})
        await asyncio.sleep(30)
        yield ("done", {})

    started = time.monotonic()
    chunks = run_stream(stuck(), keepalive_seconds=0.05, limit_seconds=0.3)
    assert time.monotonic() - started < 5
    frames = decoded(chunks)
    assert events(frames) == ["trace", "error", "done"]
    assert frames[1][1]["code"] == "turn_timeout"


def test_on_close_runs_when_the_stream_ends() -> None:
    closed: list[bool] = []
    run_stream(frames_of([("done", {})]), on_close=lambda: closed.append(True))
    assert closed == [True]


def test_frames_are_one_ascii_data_line_of_json() -> None:
    frame = encode("token", {"text": "line one\nline two \u00e9 \ud800"}, Redactor())
    text = frame.decode("ascii")
    assert text.startswith("event: token\ndata: ") and text.endswith("\n\n")
    assert text.count("\n") == 3
    assert json.loads(text.split("data: ", 1)[1])["text"].startswith("line one\nline two")
    with pytest.raises(ValueError):
        encode("result", {}, Redactor())  # type: ignore[arg-type]


# ------------------------------------------------------------------ incremental delivery


@pytest.mark.asyncio
async def test_tokens_and_trace_events_arrive_while_the_turn_runs(tmp_path: Path) -> None:
    """T-UI-06 (local): frames are timestamped on arrival over a real socket."""
    words = " ".join(f"word{i}" for i in range(24)) + " [S1]."
    scenario = corpus_scenario(words)
    scenario.delays["supervisor"] = 0.4
    settings = fake_settings()
    api = api_world(tmp_path, scenario, executor=slow_executor(scenario, settings, 0.05))
    arrivals: list[tuple[float, str, dict[str, Any]]] = []
    async with api.running(), live_server(api.app) as base:
        async with (
            httpx.AsyncClient(base_url=base, timeout=30) as client,
            client.stream("POST", "/api/chat", json={"query": "How are functions named?"}) as r,
        ):
            assert r.status_code == 200
            started = time.monotonic()
            buffer = ""
            async for chunk in r.aiter_text():
                buffer += chunk
                while "\n\n" in buffer:
                    block, buffer = buffer.split("\n\n", 1)
                    for event, data in parse(block + "\n\n"):
                        arrivals.append((time.monotonic() - started, event, data))
    names = [event for _, event, _ in arrivals]
    assert names[-1] == "done"
    token_times = [t for t, event, data in arrivals if event == "token" and data["text"]]
    done_time = arrivals[-1][0]
    first_trace = arrivals[0][0]
    assert len(token_times) >= 20
    # The first trace event comes before the slow supervisor call ends.
    assert first_trace < 0.3
    # The first token arrives well before done, and tokens are spread out in time.
    assert done_time - token_times[0] >= 0.8
    assert token_times[-1] - token_times[0] >= 0.8


@pytest.mark.asyncio
async def test_a_client_that_leaves_cancels_the_turn_and_frees_its_session(
    tmp_path: Path,
) -> None:
    scenario = corpus_scenario(" ".join(f"w{i}" for i in range(200)))
    scenario.scripts["finalize"].append("Short answer.")
    settings = fake_settings()
    api = api_world(tmp_path, scenario, executor=slow_executor(scenario, settings, 0.05))
    body = {"query": "How are functions named?", "session_id": "session-leaves-1"}
    async with api.running(), live_server(api.app) as base:
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            async with client.stream("POST", "/api/chat", json=body) as r:
                async for chunk in r.aiter_text():
                    if '"kind":"token"' in chunk or "event: token" in chunk:
                        break
            # While the first stream is open, the same session is busy (409).
            gate = api.app.state.gate
            for _ in range(100):
                if "session-leaves-1" not in gate:
                    break
                await asyncio.sleep(0.05)
            assert "session-leaves-1" not in gate
            finalize_calls = api.scenario.roles().count("finalize")
            second = await client.post(
                "/api/chat", json={"query": "Again", "session_id": "session-leaves-1"}
            )
            assert second.status_code == 200
            assert parse(second.text)[-1][0] == "done"
    # The second turn ran one finalize call. That the abandoned call was cancelled
    # (not run to its end) is checked in test_api_audit_fixes.py (audit finding 6).
    assert api.scenario.roles().count("finalize") == finalize_calls + 1


@pytest.mark.asyncio
async def test_a_second_stream_for_a_busy_session_gets_409(tmp_path: Path) -> None:
    scenario = corpus_scenario(" ".join(f"w{i}" for i in range(60)))
    settings = fake_settings()
    api = api_world(tmp_path, scenario, executor=slow_executor(scenario, settings, 0.05))
    body = {"query": "How are functions named?", "session_id": "session-busy-01"}
    async with api.running(), live_server(api.app) as base:
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            async with client.stream("POST", "/api/chat", json=body) as first:
                async for _ in first.aiter_text():
                    break
                busy = await client.post("/api/chat", json=body)
                assert busy.status_code == 409
                assert "Reset" in busy.json()["message"]
                other = await client.post(
                    "/api/chat", json={"query": "hi", "session_id": "session-other-1"}
                )
                assert other.status_code == 200


def test_the_documented_frame_table_matches_the_code() -> None:
    """Drift check for `docs/sections/api-and-frontend.md` (frames and stated bounds)."""
    from src.api.chat import KEEPALIVE_SECONDS, STREAM_GRACE_SECONDS
    from src.api.schemas import MAX_QUERY_CHARS
    from src.config import ASSIGNMENT_ROOT

    doc = (ASSIGNMENT_ROOT / "docs/sections/api-and-frontend.md").read_text(encoding="utf-8")
    table = doc.split("<!-- sse-frames:begin -->")[1].split("<!-- sse-frames:end -->")[0]
    documented = [line.split("|")[1].strip().strip("`") for line in table.strip().splitlines()[2:]]
    assert sorted(documented) == sorted(FRAME_EVENTS) and len(documented) == 5
    assert (
        f"every {KEEPALIVE_SECONDS:g}\n  seconds" in doc
        or f"every {KEEPALIVE_SECONDS:g} seconds" in doc
    )
    assert f"plus {STREAM_GRACE_SECONDS:g} seconds" in doc
    assert f"1 to {MAX_QUERY_CHARS:,} characters" in doc
