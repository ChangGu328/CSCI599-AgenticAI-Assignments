"""Regression tests for the coordinator's audit of M5 head 92fb7f5 (ADR 0036).

Each test names the audit finding it covers. The graph runs over M4's LABELED TEST
DOUBLES; nothing here reaches the network (the guard in conftest.py is on).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from pydantic import SecretStr
from test_api_doubles import (
    MODEL_LOG,
    api_world,
    corpus_scenario,
    live_server,
    post_chat,
    slow_executor,
)
from test_graph_doubles import (
    SENTINEL,
    Scenario,
    fake_settings,
    make_world,
    route,
    scenario_executor,
    tool_call,
)
from test_rag_doubles import build_sample_index

from main import server_address
from src.api.app import _RedactServerLogs, create_app
from src.api.chat import event_stream
from src.api.runtime import BoundedMemorySaver, LoadedSettings, Runtime, load_settings
from src.api.sse import parse
from src.config import Settings
from src.graph.finalize import TOKEN_PIECE_CHARS, token_pieces
from src.llm import LLMExecutor
from src.rag.store import open_collection, read_only_copy
from src.telemetry.redaction import Redactor


def events(frames: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [event for event, _ in frames]


# ------------------------------------------------------------------ A: findings 2, 5, 6


@pytest.mark.asyncio
async def test_a_disconnect_cancels_the_model_call_and_frees_the_session_only_after(
    tmp_path: Path,
) -> None:
    """Over a real socket: the client leaves while the final-answer model is silent
    before its first token. The model call is cancelled (not run to the end), and
    a same-session request right after never overlaps it."""
    scenario = corpus_scenario("abandoned answer [S1].")
    scenario.scripts["finalize"].append("second answer.")
    executor = slow_executor(scenario, fake_settings(), 0.02, first_delay={"finalize": 6.0})
    api = api_world(tmp_path, scenario, executor=executor)
    MODEL_LOG.clear()
    body = {"query": "How are functions named?", "session_id": "session-cancel-01"}
    async with api.running(), live_server(api.app) as base:
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            async with client.stream("POST", "/api/chat", json=body) as response:
                buffer = ""
                async for chunk in response.aiter_text():
                    buffer += chunk
                    if '"call_site":"finalize"' in buffer:
                        break  # the finalize call has started; leave now
            left = time.monotonic()
            gate = api.app.state.gate
            while "session-cancel-01" in gate and time.monotonic() - left < 10:
                await asyncio.sleep(0.02)
            freed_after = time.monotonic() - left
            cancelled = [entry for entry in MODEL_LOG if entry[:2] == ("cancelled", "finalize")]
            # The abandoned call was cancelled before the session was released.
            assert cancelled, MODEL_LOG
            assert freed_after < 6.0
            second = await client.post("/api/chat", json=body)
            assert second.status_code == 200
            assert parse(second.text)[-1][0] == "done"
    finalize = [entry for entry in MODEL_LOG if entry[1] == "finalize"]
    # start (abandoned), cancelled, start (second turn), finished: no overlap.
    assert [entry[0] for entry in finalize] == ["start", "cancelled", "start", "finished"]


@pytest.mark.asyncio
async def test_event_stream_cancels_its_producer_once_under_an_anyio_cancel() -> None:
    """The same property in process: an anyio task-group cancel (level-triggered)
    reaches the source as one cancellation, and the source's cleanup completes."""
    import anyio

    cleaned: list[str] = []

    async def source() -> AsyncIterator[Any]:
        yield ("trace", {"type": "turn_start"})
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            await asyncio.sleep(0.05)  # cleanup that itself awaits, like LangGraph's
            cleaned.append("cleanup finished")
            raise
        yield ("done", {})

    stream = event_stream(source(), Redactor(), turn_id="t", session_id="s")
    async with anyio.create_task_group() as group:

        async def consume() -> None:
            async for _ in stream:
                pass

        group.start_soon(consume)
        await anyio.sleep(0.2)
        group.cancel_scope.cancel()
    assert cleaned == ["cleanup finished"]


# ------------------------------------------------------------------ C: findings 7, 23, 26


@pytest.mark.asyncio
async def test_state_events_report_memory_before_and_after_each_turn(tmp_path: Path) -> None:
    scenario = corpus_scenario()
    scenario.scripts["supervisor"] = [route("finish", reason="direct reply")]
    scenario.scripts["finalize"] = ["Noted."]
    api = api_world(tmp_path, scenario)
    body = {"query": "Hello there", "session_id": "session-state-01"}
    _, first = await post_chat(api.app, body)
    _, second = await post_chat(api.app, body)
    for frames, before, after in ((first, 0, 2), (second, 2, 4)):
        traces = [d for e, d in frames if e == "trace"]
        types = [d["type"] for d in traces]
        assert types[:2] == ["turn_start", "state_load"]
        assert types[-2:] == ["state_save", "turn_end"]
        load, save = traces[1], traces[-2]
        assert load["messages"] == before and save["messages"] == after
        assert save["status"] == "ok" and save["checkpoint_id"]
        assert load["durable"] is False and load["checkpointer"]
    assert [d for e, d in first if e == "trace"][1]["status"] == "empty"


@pytest.mark.asyncio
async def test_a_failing_checkpoint_read_is_reported_and_the_turn_answers_without_memory(
    tmp_path: Path,
) -> None:
    """ADR 0039 (finding D11), as changed by ADR 0040 (M6 degrade path): a store whose
    reads fail is reported in state_load, and the turn answers without memory (until
    ADR 0040 it failed with error then done)."""

    class BrokenReads(BoundedMemorySaver):
        async def aget_tuple(self, config: Any) -> Any:
            raise RuntimeError("store down")

    scenario = corpus_scenario()
    scenario.scripts["supervisor"] = [route("finish", reason="direct reply")]
    scenario.scripts["finalize"] = ["Noted."]
    world = make_world(tmp_path, scenario)
    from src.graph import build_graph

    graph = build_graph(world.deps, checkpointer=BrokenReads())
    runtime = Runtime(world.deps, graph, {"status": "ok"})
    app = create_app(
        loaded=LoadedSettings(world.settings), runtime_factory=lambda _: runtime, warm_up=False
    )
    _, frames = await post_chat(app, {"query": "Hello there"})
    load = next(d for e, d in frames if e == "trace" and d["type"] == "state_load")
    assert load["status"] == "unavailable" and load["error_kind"] == "RuntimeError"
    assert not [d for e, d in frames if e == "error"]
    save = next(d for e, d in frames if e == "trace" and d["type"] == "state_save")
    assert save["status"] == "not_used"
    text = "".join(d.get("text", "") for e, d in frames if e == "token")
    assert "Noted." in text and "Conversation memory could not be read" in text
    assert frames[-1][0] == "done" and frames[-1][1]["status"] == "completed"


# ------------------------------------------------------------------ D: finding 3


def _make_read_only(path: Path) -> None:
    for root, dirs, files in os.walk(path):
        for name in files:
            os.chmod(os.path.join(root, name), stat.S_IRUSR | stat.S_IRGRP)
        for name in dirs:
            os.chmod(os.path.join(root, name), stat.S_IRUSR | stat.S_IXUSR)
    os.chmod(path, stat.S_IRUSR | stat.S_IXUSR)


def _make_writable(path: Path) -> None:
    os.chmod(path, 0o755)
    for root, dirs, files in os.walk(path):
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o755)
        for name in files:
            os.chmod(os.path.join(root, name), 0o644)


def test_a_read_only_index_is_opened_through_a_temporary_copy(tmp_path: Path) -> None:
    index = tmp_path / "index"
    chunks = build_sample_index(index)
    marker = index / "chroma.sqlite3"
    before = marker.stat().st_mtime_ns
    _make_read_only(index)
    try:
        collection = open_collection(index)
        assert collection.count() == len(chunks)
        copy = read_only_copy(index)
        assert copy is not None and copy != index and copy.is_dir()
        assert marker.stat().st_mtime_ns == before  # the original was not written
        open_collection(index)  # a second open reuses the same copy
        assert read_only_copy(index) == copy
    finally:
        _make_writable(index)


@pytest.mark.asyncio
async def test_rag_still_answers_and_health_explains_a_read_only_index(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    _make_read_only(api.world.index_dir)
    try:
        async with api.running():
            _, frames = await post_chat(api.app, {"query": "How are functions named?"})
        assert any(e == "citation" and d.get("chunk_id") for e, d in frames)
        with TestClient(api.app) as client:
            index = client.get("/health").json()["components"]["vector_index"]
        assert index["read_only_copy"] is True and "not writable" in index["note"]
    finally:
        _make_writable(api.world.index_dir)


# ------------------------------------------------------------------ E, 13, 18: validation


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        # JSON with an escaped lone surrogate, as a browser's JSON.stringify can send.
        ('{"query": "bad \\ud800 text"}', "cannot be encoded"),
        ('{"query": "hi", "session_id": "abcdefgh\\n"}', "session_id must be"),
        ('{"query": "hi", "session_id": "abcdefgh\\u0661"}', "session_id must be"),
    ],
)
def test_unencodable_queries_and_bad_session_ids_get_422(
    tmp_path: Path, raw: str, fragment: str
) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        response = client.post(
            "/api/chat", content=raw.encode("ascii"), headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 422
    assert fragment in response.json()["message"]
    assert api.scenario.calls == []  # no provider saw it, so no circuit counted it


def test_a_form_encoded_body_is_told_to_send_json(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        response = client.post(
            "/api/chat",
            content=b"query=hello",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    assert response.status_code == 422
    assert "Content-Type: application/json" in response.json()["message"]


def test_chunk_ids_are_matched_whole_and_ascii(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        assert client.get("/api/chunks/pep-0001%23s01-c01").status_code == 200
        assert client.get("/api/chunks/pep-0001%23s01-c01%0A").status_code == 404
        assert client.get("/api/chunks/pep-000%D9%A1%23s01-c01").status_code == 404


# ------------------------------------------------------------------ F: finding 17


@pytest.mark.asyncio
async def test_a_long_fallback_answer_streams_in_pieces_and_is_never_cut(tmp_path: Path) -> None:
    long_answer = " ".join(f"word{i}" for i in range(6000)) + " [S1]."
    assert len(long_answer) > 30_000
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", "c", query="naming")]),
                long_answer,
            ],
        },
        failures={(p, "finalize"): RuntimeError("down") for p in ("openai", "anthropic", "google")},
    )
    api = api_world(tmp_path, scenario)
    async with api.running():
        _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    tokens = [d["text"] for e, d in frames if e == "token" and not d.get("reset")]
    assert len(tokens) >= 8
    assert max(len(text) for text in tokens) <= TOKEN_PIECE_CHARS
    joined = "".join(tokens)
    assert "chars cut" not in joined
    assert long_answer.removesuffix(" [S1].") in joined
    assert frames[-1][1]["answer_chars"] == len(joined)
    assert frames[-1][1]["answer_status"] == "fallback"


def test_token_pieces_split_at_whitespace_and_keep_every_character() -> None:
    text = ("alpha " * 2000) + ("x" * 9000) + " end"
    pieces = token_pieces(text, 4000)
    assert "".join(pieces) == text
    assert all(len(piece) <= 4000 for piece in pieces)
    assert all(piece.endswith(" ") for piece in pieces[:2])


# ------------------------------------------------------------------ H: critic finding 37


@pytest.mark.asyncio
async def test_a_turn_where_no_provider_answered_ends_with_an_error(tmp_path: Path) -> None:
    settings = fake_settings()
    world_executor = LLMExecutor(
        settings, configured={"openai": False, "anthropic": False, "google": False}
    )
    api = api_world(tmp_path, corpus_scenario(), executor=world_executor)
    _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    errors = [d for e, d in frames if e == "error"]
    assert errors and errors[0]["code"] == "providers_unavailable"
    assert any(e == "token" for e, _ in frames)  # the fallback notice still streams
    assert frames[-1][0] == "done" and frames[-1][1]["status"] == "error"


@pytest.mark.asyncio
async def test_a_fallback_after_some_provider_answered_is_not_an_error(tmp_path: Path) -> None:
    scenario = corpus_scenario()
    scenario.failures = {
        (p, "finalize"): RuntimeError("down") for p in ("openai", "anthropic", "google")
    }
    api = api_world(tmp_path, scenario)
    async with api.running():
        _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    assert "error" not in events(frames)
    assert frames[-1][1]["status"] == "completed" and frames[-1][1]["answer_status"] == "fallback"


# ------------------------------------------------------------------ G, 8, 12, 22, 32, 38: routes


@pytest.mark.asyncio
async def test_head_requests_to_the_page_and_health_answer_200(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with live_server(api.app) as base, httpx.AsyncClient(base_url=base) as client:
        page = await client.head("/")
        health = await client.head("/health")
    assert page.status_code == 200 and page.content == b""
    assert health.status_code == 200 and health.content == b""


def test_health_stays_200_and_valid_json_with_non_finite_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def odd(_: Any) -> dict[str, Any]:
        return {"components": {"tavily_mcp": {"status": "ok", "retry_in_seconds": float("inf")}}}

    monkeypatch.setattr("src.api.health.dependency_status", odd)
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert json.loads(response.text)["components"]["tavily_mcp"]["retry_in_seconds"] is None


def test_a_malformed_tavily_port_keeps_every_health_entry(tmp_path: Path) -> None:
    settings = fake_settings(tavily_mcp_url="http://fake-tavily.test:99999x/mcp/")
    api = api_world(tmp_path, corpus_scenario(), settings=settings)
    with TestClient(api.app) as client:
        components = client.get("/health").json()["components"]
    assert {"providers", "vector_index", "metadata_db", "tavily_mcp"} <= components.keys()
    assert components["tavily_mcp"]["endpoint"] == "http://fake-tavily.test:99999x/mcp/"


def test_static_index_redirects_to_the_page(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        response = client.get("/static/index.html", follow_redirects=False)
        followed = client.get("/static/index.html")
    assert response.status_code == 307 and response.headers["location"] == "../"
    assert followed.status_code == 200 and "content-security-policy" in followed.headers


def test_a_missing_page_directory_gives_404_assets_and_degraded_health(tmp_path: Path) -> None:
    app = create_app(
        loaded=LoadedSettings(fake_settings()), static_dir=tmp_path / "missing", warm_up=False
    )
    with TestClient(app) as client:
        asset = client.get("/static/app.js")
        frontend = client.get("/health").json()["components"]["frontend"]
    assert asset.status_code == 404
    assert frontend["status"] == "degraded" and frontend["missing"] == [
        "index.html",
        "app.js",
        "styles.css",
    ]


def test_openapi_describes_the_chat_route_as_an_event_stream(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        spec = client.get("/openapi.json").json()
    responses = spec["paths"]["/api/chat"]["post"]["responses"]
    assert "text/event-stream" in responses["200"]["content"]
    assert "409" in responses


# ------------------------------------------------------------------ 9: warm-up checks


def test_the_warm_up_checks_the_index_count_and_the_metadata_database(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario(), warm_up=True)
    (api.world.db_path.parent / "index_manifest.json").write_text(
        json.dumps({"chunk_count": 99999}), encoding="utf-8"
    )
    with TestClient(api.app) as client:
        for _ in range(250):
            body = client.get("/health").json()
            if body["warmup"].get("state") == "finished":
                break
            time.sleep(0.02)
    index = body["components"]["vector_index"]
    assert index["status"] == "degraded" and "manifest says 99999" in index["warmup_check"]
    metadata = body["components"]["metadata_db"]
    assert metadata["status"] == "ok" and metadata["warmup_check"].startswith("ok (")


# ------------------------------------------------------------------ 10, 11: entry point, settings


def test_main_binds_safely_for_any_port_value(capsys: pytest.CaptureFixture[str]) -> None:
    """ADR 0039 (finding D40): 0.0.0.0 only on Cloud Run (K_SERVICE) or by HOST."""
    assert server_address({}) == ("127.0.0.1", 8080)
    assert server_address({"PORT": "9000"}) == ("127.0.0.1", 9000)
    assert server_address({"PORT": ""}) == ("127.0.0.1", 8080)
    assert server_address({"PORT": "abc"}) == ("127.0.0.1", 8080)
    assert "not a valid port" in capsys.readouterr().err
    assert server_address({"PORT": "8080", "K_SERVICE": "csci599-a2"}) == ("0.0.0.0", 8080)
    assert "Binding 0.0.0.0" in capsys.readouterr().err
    assert server_address({"PORT": "70000", "HOST": "127.0.0.1"}) == ("127.0.0.1", 8080)


def test_an_unreadable_env_file_keeps_environment_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"# caf\xe9\nGRAPH_HOP_LIMIT=4\n")  # Latin-1, not UTF-8
    monkeypatch.setenv("OPENAI_API_KEY", SENTINEL)
    loaded = load_settings(lambda **kw: Settings(**{"_env_file": env_file, **kw}))
    assert loaded.env_file_unreadable and not loaded.defaults_only
    assert loaded.settings.openai_api_key == SecretStr(SENTINEL)
    app = create_app(loaded=loaded, warm_up=False)
    with TestClient(app) as client:
        configuration = client.get("/health").json()["components"]["configuration"]
    assert configuration["status"] == "degraded" and ".env" in configuration["detail"]


# ------------------------------------------------------------------ 14: access log


def test_the_log_filter_keeps_uvicorn_access_lines_and_redacts_them() -> None:
    from uvicorn.logging import AccessFormatter

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", f"/?api_key=abc123&x={SENTINEL}", "1.1", 404),
        None,
    )
    assert _RedactServerLogs(Redactor([SENTINEL])).filter(record)
    line = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s').format(record)
    assert "404" in line and "GET" in line
    assert SENTINEL not in line and "abc123" not in line


# ------------------------------------------------------------------ 25: bounded memory


@pytest.mark.asyncio
async def test_conversation_memory_keeps_the_most_recent_sessions(tmp_path: Path) -> None:
    scenario = corpus_scenario()
    scenario.scripts["supervisor"] = [route("finish", reason="direct reply")]
    scenario.scripts["finalize"] = ["Noted."]
    world = make_world(tmp_path, scenario)
    from src.graph import build_graph

    saver = BoundedMemorySaver(max_sessions=2)
    runtime = Runtime(world.deps, build_graph(world.deps, checkpointer=saver), {}, saver)
    app = create_app(
        loaded=LoadedSettings(world.settings), runtime_factory=lambda _: runtime, warm_up=False
    )
    for name in ("session-mem-aaa", "session-mem-bbb", "session-mem-ccc"):
        await post_chat(app, {"query": "Hello there", "session_id": name})
    assert saver.sessions == 2 and saver.evicted == 1
    assert "session-mem-aaa" not in saver.storage
    with TestClient(app) as client:
        memory = client.get("/health").json()["components"]["conversation_memory"]
    assert memory["sessions"] == 2 and memory["evicted"] == 1


# ------------------------------------------------------------------ 30, 34, 35: frames


def test_non_finite_numbers_in_a_frame_become_null() -> None:
    async def source() -> AsyncIterator[Any]:
        yield ("trace", {"type": "rag_retrieval", "score": float("nan")})
        yield ("done", {"status": "completed", "elapsed_ms": float("inf")})

    raw = b"".join(
        asyncio.run(_collect(event_stream(source(), Redactor(), turn_id="t", session_id="s")))
    )
    frames = parse(raw.decode())
    assert frames[0][1]["score"] is None and frames[1][1]["elapsed_ms"] is None
    assert b"NaN" not in raw and b"Infinity" not in raw


async def _collect(stream: AsyncIterator[bytes]) -> list[bytes]:
    return [chunk async for chunk in stream]


@pytest.mark.asyncio
async def test_a_frame_that_cannot_be_encoded_becomes_an_error_and_done_still_follows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import src.api.chat as chat

    real = chat.encode
    failing = {"trace", "done"}

    def flaky(event: Any, data: Any, redactor: Any) -> bytes:
        if event in failing:
            failing.discard(event)
            raise TypeError("cannot encode")
        return real(event, data, redactor)

    monkeypatch.setattr(chat, "encode", flaky)

    async def source() -> AsyncIterator[Any]:
        yield ("trace", {"type": "turn_start"})
        yield ("done", {"turn_id": "t", "session_id": "s", "status": "completed"})

    frames = parse(
        b"".join(
            await _collect(event_stream(source(), Redactor(), turn_id="t", session_id="s"))
        ).decode()
    )
    assert events(frames) == ["error", "done"]
    assert frames[0][1]["code"] == "frame_failed"
    assert frames[1][1] == {"turn_id": "t", "session_id": "s", "status": "error"}


@pytest.mark.asyncio
async def test_a_done_frame_built_from_leaky_summary_fields_is_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    leaky = f"http://fake-tavily.test/mcp/?tavilyApiKey={SENTINEL}"

    async def stream_turn(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {
            "kind": "trace",
            "type": "turn_end",
            "seq": 1,
            "providers": [SENTINEL],
            "agents": [leaky],
            "agent_errors": 1,
        }
        yield {"kind": "result", "state": {"answer_status": SENTINEL}}

    monkeypatch.setattr("src.api.chat.stream_turn", stream_turn)
    api = api_world(tmp_path, corpus_scenario())
    world_settings = api.world.settings
    assert world_settings.tavily_api_key is not None
    response, frames = await post_chat(api.app, {"query": "Anything"})
    done = frames[-1]
    assert done[0] == "done"
    assert SENTINEL not in json.dumps(done[1]) and "tavilyApiKey" not in response.text


def test_scenario_executor_double_still_builds() -> None:
    # Guards the double used across these tests against API drift.
    assert isinstance(scenario_executor(Scenario(), fake_settings()), LLMExecutor)
